package com.strading.app.media

import android.content.Context
import android.net.Uri
import android.os.Handler
import android.os.Looper
import androidx.annotation.OptIn
import androidx.media3.common.C
import androidx.media3.common.MediaItem
import androidx.media3.common.PlaybackException
import androidx.media3.common.Player
import androidx.media3.common.VideoSize
import androidx.media3.common.util.UnstableApi
import androidx.media3.datasource.BaseDataSource
import androidx.media3.datasource.DataSource
import androidx.media3.datasource.DataSpec
import androidx.media3.datasource.DefaultHttpDataSource
import androidx.media3.exoplayer.ExoPlayer
import androidx.media3.exoplayer.source.ProgressiveMediaSource
import io.flutter.plugin.common.EventChannel
import io.flutter.view.TextureRegistry

/**
 * Plays a delivered video or audio file straight from the protected store (owner decision
 * D-099): ExoPlayer reads through [EncryptedChunkDataSource], which authenticates and decrypts
 * only the chunks it needs, in memory, so seeking works and no plaintext file ever exists. The
 * data source has no network component, so playback never leaves the device. There is no
 * casting, no picture-in-picture, no media session and no background service; Flutter pauses
 * playback when the app leaves the foreground.
 */
@OptIn(UnstableApi::class)
class EncryptedChunkDataSource(private val open: () -> ChunkReader, private val uri: Uri) : BaseDataSource(false) {
    private var reader: ChunkReader? = null
    private var position = 0L
    private var remaining = 0L
    private var opened = false

    override fun open(dataSpec: DataSpec): Long {
        transferInitializing(dataSpec)
        val current = try {
            open().also { reader = it }
        } catch (error: TamperedException) {
            throw java.io.IOException("protected media unavailable")
        }
        val length = current.context.plainLength
        if (dataSpec.position > length) throw java.io.EOFException("beyond the end")
        position = dataSpec.position
        remaining = if (dataSpec.length == C.LENGTH_UNSET.toLong()) length - position else minOf(dataSpec.length, length - position)
        opened = true
        transferStarted(dataSpec)
        return remaining
    }

    override fun read(buffer: ByteArray, offset: Int, length: Int): Int {
        if (length == 0) return 0
        if (remaining == 0L) return C.RESULT_END_OF_INPUT
        val wanted = minOf(length.toLong(), remaining).toInt()
        val current = reader ?: return C.RESULT_END_OF_INPUT
        val read = try {
            current.read(position, buffer, offset, wanted)
        } catch (error: TamperedException) {
            throw java.io.IOException("protected media failed authentication")
        }
        if (read < 0) return C.RESULT_END_OF_INPUT
        position += read
        remaining -= read
        bytesTransferred(read)
        return read
    }

    override fun getUri(): Uri = uri

    override fun close() {
        reader?.close()
        reader = null
        if (opened) {
            opened = false
            transferEnded()
        }
    }
}

@OptIn(UnstableApi::class)
class SecurePlayer(
    context: Context,
    private val readers: (() -> ChunkReader)?,
    private val producer: TextureRegistry.SurfaceProducer?,
    private val events: EventChannel,
    /**
     * D-155: a Customer Care tutorial video, streamed from its short-lived https link instead of
     * the protected store. Nothing is cached or saved on the device.
     */
    private val streamUri: Uri? = null,
) {
    private val main = Handler(Looper.getMainLooper())
    private var sink: EventChannel.EventSink? = null
    private val uri = Uri.parse("strading-protected://item")
    val player: ExoPlayer = ExoPlayer.Builder(context).build()

    private val ticker = object : Runnable {
        override fun run() {
            emit()
            main.postDelayed(this, 500)
        }
    }

    init {
        events.setStreamHandler(object : EventChannel.StreamHandler {
            override fun onListen(arguments: Any?, events: EventChannel.EventSink?) {
                sink = events
                emit()
            }

            override fun onCancel(arguments: Any?) {
                sink = null
            }
        })
        producer?.let { surfaceProducer ->
            surfaceProducer.setCallback(object : TextureRegistry.SurfaceProducer.Callback {
                override fun onSurfaceAvailable() {
                    player.setVideoSurface(surfaceProducer.surface)
                }

                override fun onSurfaceCleanup() {
                    player.setVideoSurface(null)
                }
            })
            player.setVideoSurface(surfaceProducer.surface)
        }
        val stream = streamUri
        val open = readers
        if (stream != null) {
            val http = DefaultHttpDataSource.Factory()
                .setAllowCrossProtocolRedirects(false)
                .setConnectTimeoutMs(15_000)
                .setReadTimeoutMs(20_000)
            player.setMediaSource(ProgressiveMediaSource.Factory(http).createMediaSource(MediaItem.fromUri(stream)))
        } else if (open != null) {
            val factory = DataSource.Factory { EncryptedChunkDataSource(open, uri) }
            player.setMediaSource(ProgressiveMediaSource.Factory(factory).createMediaSource(MediaItem.fromUri(uri)))
        }
        player.addListener(object : Player.Listener {
            override fun onPlaybackStateChanged(playbackState: Int) = emit()

            override fun onIsPlayingChanged(isPlaying: Boolean) = emit()

            override fun onVideoSizeChanged(videoSize: VideoSize) {
                if (videoSize.width > 0 && videoSize.height > 0) producer?.setSize(videoSize.width, videoSize.height)
                emit()
            }

            override fun onPlayerError(error: PlaybackException) {
                // A fixed code only: never the file, the key or the path.
                sink?.success(mapOf("event" to "error", "code" to "PLAYBACK_FAILED"))
            }
        })
        player.prepare()
        main.post(ticker)
    }

    private fun emit() {
        val video = player.videoSize
        sink?.success(
            mapOf(
                "event" to "state",
                "state" to when (player.playbackState) {
                    Player.STATE_BUFFERING -> "buffering"
                    Player.STATE_READY -> "ready"
                    Player.STATE_ENDED -> "ended"
                    else -> "idle"
                },
                "playing" to player.isPlaying,
                "position" to player.currentPosition.coerceAtLeast(0),
                "duration" to player.duration.let { if (it == C.TIME_UNSET) 0L else it },
                "width" to video.width,
                "height" to video.height,
            ),
        )
    }

    fun play() = player.play()

    fun pause() = player.pause()

    fun seekTo(ms: Long) = player.seekTo(ms.coerceAtLeast(0))

    fun release() {
        main.removeCallbacks(ticker)
        events.setStreamHandler(null)
        player.release()
        producer?.release()
    }
}
