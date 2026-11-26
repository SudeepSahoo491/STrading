package com.strading.app.media

import android.content.Context
import android.net.Uri
import android.os.Handler
import android.os.Looper
import io.flutter.embedding.engine.FlutterEngine
import io.flutter.plugin.common.EventChannel
import io.flutter.plugin.common.MethodCall
import io.flutter.plugin.common.MethodChannel
import org.json.JSONObject
import java.util.concurrent.Executors

/**
 * The two narrow channels of the protected media store (owner decision D-099):
 *
 * - `com.strading.app/media_store`: write a delivery (begin, files, chunks, verify, commit),
 *   read a whole file for the photo, PDF and SVG viewers, the offline library record, delete
 *   and purge. Work runs on one background thread, in order. Errors carry fixed codes only
 *   (`NO_SPACE`, `MISMATCH`, `TAMPERED`, `INVALID`, `IO`); no path, key or content is ever sent.
 * - `com.strading.app/player`: the native player for video and audio from the store, and
 *   (`createStream`, D-155) for Customer Care tutorial videos from their short-lived link.
 *
 * Nothing here returns a file path, a URI or a way to export the plaintext.
 */
class MediaChannels(private val context: Context, engine: FlutterEngine) {
    private val store = SecureMediaStore(context.noBackupFilesDir, KeystoreSealer())
    private val worker = Executors.newSingleThreadExecutor()
    private val main = Handler(Looper.getMainLooper())
    private val messenger = engine.dartExecutor.binaryMessenger
    private val textures = engine.renderer
    private val players = mutableMapOf<Long, SecurePlayer>()
    private var nextPlayer = 1L

    init {
        MethodChannel(messenger, STORE).setMethodCallHandler(::onStore)
        MethodChannel(messenger, PLAYER).setMethodCallHandler(::onPlayer)
        worker.execute { runCatching { store.cleanupIncomplete() } }
    }

    private fun onStore(call: MethodCall, result: MethodChannel.Result) {
        worker.execute {
            val outcome = runCatching { storeCall(call) }
            main.post {
                outcome.fold(
                    onSuccess = { result.success(channelReply(it)) },
                    onFailure = { result.error(codeOf(it), "protected store", null) },
                )
            }
        }
    }

    private fun storeCall(call: MethodCall): Any? {
        fun str(name: String): String = call.argument<String>(name) ?: throw IllegalArgumentException(name)
        fun long(name: String): Long = (call.argument<Number>(name) ?: throw IllegalArgumentException(name)).toLong()
        fun int(name: String): Int = (call.argument<Number>(name) ?: throw IllegalArgumentException(name)).toInt()
        return when (call.method) {
            "begin" -> store.begin(str("account"), str("licence"), long("totalBytes"))
            "beginFile" -> store.beginFile(str("writer"), int("index"), str("mime"), long("size"), str("sha256"))
            "append" -> store.append(str("writer"), call.argument<ByteArray>("bytes") ?: throw IllegalArgumentException("bytes"))
            "finishFile" -> store.finishFile(str("writer"))
            "commit" -> store.commit(str("writer"), JSONObject(call.argument<Map<String, Any?>>("meta") ?: emptyMap<String, Any?>()))
            "abort" -> store.abort(str("writer"))
            "available" -> store.licences(str("account"), call.argument<List<String>>("licences") ?: emptyList())
            "info" -> store.open(str("account"), str("licence"))?.let { item ->
                mapOf(
                    "files" to item.files.map { mapOf("index" to it.index, "mime" to it.mime, "size" to it.size) },
                    "meta" to item.meta.toString(),
                )
            }
            "readAll" -> store.readAll(str("account"), str("licence"), int("index"))
            "delete" -> store.delete(str("account"), str("licence"))
            "saveLibrary" -> store.saveLibrary(str("account"), str("json"))
            "loadLibrary" -> store.loadLibrary(str("account"))
            "purgeAll" -> {
                main.post { releaseAllPlayers() }
                store.purgeAll()
            }
            else -> throw UnsupportedOperationException(call.method)
        }
    }

    private fun onPlayer(call: MethodCall, result: MethodChannel.Result) {
        when (call.method) {
            "create" -> {
                val account = call.argument<String>("account")
                val licence = call.argument<String>("licence")
                val index = call.argument<Number>("index")?.toInt()
                val video = call.argument<Boolean>("video") ?: false
                if (account == null || licence == null || index == null) {
                    result.error("INVALID", "protected player", null)
                    return
                }
                worker.execute {
                    val item = runCatching { store.open(account, licence) }.getOrNull()
                    val ok = item != null && runCatching { store.reader(item, index).close() }.isSuccess
                    main.post {
                        if (!ok) {
                            result.error("TAMPERED", "protected player", null)
                            return@post
                        }
                        val id = nextPlayer++
                        val producer = if (video) textures.createSurfaceProducer() else null
                        val events = EventChannel(messenger, "$PLAYER/events/$id")
                        players[id] = SecurePlayer(context, { store.reader(item!!, index) }, producer, events)
                        result.success(mapOf("playerId" to id, "textureId" to (producer?.id() ?: -1L)))
                    }
                }
            }
            "createStream" -> {
                // D-155: a tutorial video from its short-lived https link (Cloud Storage only;
                // debug builds also accept the local storage emulator).
                val uri = call.argument<String>("url")?.let { Uri.parse(it) }
                if (uri == null || !streamAllowed(uri)) {
                    result.error("INVALID", "stream player", null)
                    return
                }
                val id = nextPlayer++
                val producer = textures.createSurfaceProducer()
                val events = EventChannel(messenger, "$PLAYER/events/$id")
                players[id] = SecurePlayer(context, null, producer, events, streamUri = uri)
                result.success(mapOf("playerId" to id, "textureId" to producer.id()))
            }
            "play", "pause", "seekTo", "dispose" -> {
                val id = call.argument<Number>("playerId")?.toLong()
                val player = id?.let { players[it] }
                if (player == null) {
                    result.error("INVALID", "protected player", null)
                    return
                }
                when (call.method) {
                    "play" -> player.play()
                    "pause" -> player.pause()
                    "seekTo" -> player.seekTo(call.argument<Number>("ms")?.toLong() ?: 0L)
                    "dispose" -> players.remove(id)?.release()
                }
                result.success(null)
            }
            else -> result.notImplemented()
        }
    }

    private fun streamAllowed(uri: Uri): Boolean {
        val host = uri.host ?: return false
        if (uri.scheme == "https" && host == "storage.googleapis.com") return true
        val debuggable = (context.applicationInfo.flags and android.content.pm.ApplicationInfo.FLAG_DEBUGGABLE) != 0
        return debuggable && uri.scheme == "http" && (host == "10.0.2.2" || host == "127.0.0.1")
    }

    private fun releaseAllPlayers() {
        players.values.forEach { it.release() }
        players.clear()
    }

    private fun codeOf(error: Throwable): String = when (error) {
        is NoSpaceException -> "NO_SPACE"
        is MismatchException -> "MISMATCH"
        is TamperedException -> "TAMPERED"
        is IllegalArgumentException, is IllegalStateException, is UnsupportedOperationException -> "INVALID"
        else -> "IO"
    }

    companion object {
        const val STORE = "com.strading.app/media_store"
        const val PLAYER = "com.strading.app/player"
    }
}

/**
 * The reply value for a store call. A store method without a result returns Kotlin's [Unit],
 * which Flutter's message codec cannot encode (it threw on the main thread and closed the app);
 * the channel's empty result is `null`.
 */
internal fun channelReply(value: Any?): Any? = if (value === Unit) null else value
