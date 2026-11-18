package com.strading.app

import android.app.Activity
import android.content.ClipData
import android.content.ClipDescription
import android.content.ClipboardManager
import android.content.Context
import android.content.Intent
import android.net.Uri
import android.os.Build
import android.os.Handler
import android.os.Looper
import android.os.PersistableBundle
import android.provider.OpenableColumns
import android.view.WindowManager
import android.webkit.MimeTypeMap
import com.strading.app.media.MediaChannels
import com.strading.app.security.DeviceKeyChannel
import com.strading.app.security.PlayIntegrityChannel
import io.flutter.embedding.android.FlutterActivity
import io.flutter.embedding.engine.FlutterEngine
import io.flutter.plugin.common.MethodChannel
import java.io.File
import java.util.UUID
import java.util.concurrent.Executors

/**
 * The only activity of the STrading consumer app. It exposes one narrow platform
 * channel for the security features Flutter cannot reach on its own:
 *
 * - `setSecure`: FLAG_SECURE on screens that show Owned Things content, payment
 *   instructions or evidence (D-019, UI_SPEC global rules); it blocks screenshots
 *   and screen recording.
 * - `copySensitive`: copies a value (for example an account number) and marks the
 *   clip as sensitive on Android 13+ so it is hidden from the clipboard preview.
 *
 * A second channel, `com.strading.app/files`, opens the system document picker
 * (Storage Access Framework, no storage permission) for product files, rights
 * evidence and payment QR images (UI_SPEC §7). The chosen file is copied into the
 * app's private cache, up to the caller's size limit, so Flutter can stream it to
 * the signed upload URL; the previous copy is deleted first.
 *
 * The protected media store and its native player (owner decision D-099) live in
 * [MediaChannels]: delivered purchases are kept only as authenticated, Keystore-sealed
 * chunks in app-private, no-backup storage and open offline inside the app.
 *
 * Nothing else is exported; the app has no admin code (PDF §61).
 */
class MainActivity : FlutterActivity() {
    private var media: MediaChannels? = null
    private var deviceKey: DeviceKeyChannel? = null
    private var playIntegrity: PlayIntegrityChannel? = null

    override fun configureFlutterEngine(flutterEngine: FlutterEngine) {
        super.configureFlutterEngine(flutterEngine)
        media = MediaChannels(applicationContext, flutterEngine)
        // D-139: the hardware device key and Play Integrity tokens.
        deviceKey = DeviceKeyChannel(applicationContext, flutterEngine)
        playIntegrity = PlayIntegrityChannel(applicationContext, flutterEngine)
        MethodChannel(flutterEngine.dartExecutor.binaryMessenger, CHANNEL).setMethodCallHandler { call, result ->
            when (call.method) {
                "setSecure" -> {
                    val enabled = call.argument<Boolean>("enabled") ?: false
                    if (enabled) {
                        window.addFlags(WindowManager.LayoutParams.FLAG_SECURE)
                    } else {
                        window.clearFlags(WindowManager.LayoutParams.FLAG_SECURE)
                    }
                    result.success(null)
                }
                "copySensitive" -> {
                    val text = call.argument<String>("text")
                    if (text == null) {
                        result.error("INVALID", "text is required", null)
                    } else {
                        copySensitive(text)
                        result.success(null)
                    }
                }
                else -> result.notImplemented()
            }
        }
        MethodChannel(flutterEngine.dartExecutor.binaryMessenger, FILES_CHANNEL).setMethodCallHandler { call, result ->
            when (call.method) {
                "pickDocument" -> {
                    if (pendingPick != null) {
                        result.error("BUSY", "a picker is already open", null)
                        return@setMethodCallHandler
                    }
                    val types = call.argument<List<String>>("mimeTypes") ?: emptyList()
                    val maxBytes = (call.argument<Number>("maxBytes") ?: 0).toLong()
                    pendingPick = PendingPick(result, maxBytes)
                    val intent = Intent(Intent.ACTION_OPEN_DOCUMENT).apply {
                        addCategory(Intent.CATEGORY_OPENABLE)
                        type = if (types.size == 1) types[0] else "*/*"
                        if (types.size > 1) putExtra(Intent.EXTRA_MIME_TYPES, types.toTypedArray())
                    }
                    try {
                        startActivityForResult(intent, PICK_REQUEST)
                    } catch (error: Exception) {
                        pendingPick = null
                        result.error("UNREADABLE", "no document picker", null)
                    }
                }
                else -> result.notImplemented()
            }
        }
        // Change request #18 (D-146): the installed build number and the website download of
        // a newer build. Only an https address of an .apk file is opened, in the browser;
        // Android itself asks the member to confirm the install.
        MethodChannel(flutterEngine.dartExecutor.binaryMessenger, UPDATE_CHANNEL).setMethodCallHandler { call, result ->
            when (call.method) {
                "versionCode" -> {
                    val info = packageManager.getPackageInfo(packageName, 0)
                    @Suppress("DEPRECATION")
                    val code = if (Build.VERSION.SDK_INT >= Build.VERSION_CODES.P) info.longVersionCode else info.versionCode.toLong()
                    result.success(code)
                }
                "openDownload" -> {
                    val url = call.argument<String>("url")
                    val uri = url?.let { Uri.parse(it) }
                    if (uri == null || uri.scheme != "https" || uri.host.isNullOrEmpty() ||
                        uri.query != null || !(uri.path ?: "").endsWith(".apk")
                    ) {
                        result.error("INVALID", "not an https .apk address", null)
                    } else {
                        try {
                            startActivity(Intent(Intent.ACTION_VIEW, uri).addCategory(Intent.CATEGORY_BROWSABLE))
                            result.success(true)
                        } catch (error: Exception) {
                            result.success(false)
                        }
                    }
                }
                else -> result.notImplemented()
            }
        }
    }

    override fun onActivityResult(requestCode: Int, resultCode: Int, data: Intent?) {
        if (requestCode != PICK_REQUEST) {
            super.onActivityResult(requestCode, resultCode, data)
            return
        }
        val pick = pendingPick ?: return
        pendingPick = null
        val uri = data?.data
        if (resultCode != Activity.RESULT_OK || uri == null) {
            pick.result.success(null)
            return
        }
        val main = Handler(Looper.getMainLooper())
        io.execute {
            val outcome = runCatching { copyToCache(uri, pick.maxBytes) }
            main.post {
                outcome.fold(
                    onSuccess = { pick.result.success(it) },
                    onFailure = {
                        val code = if (it is TooLarge) "TOO_LARGE" else "UNREADABLE"
                        pick.result.error(code, "the file could not be used", null)
                    },
                )
            }
        }
    }

    private fun copyToCache(uri: Uri, maxBytes: Long): Map<String, Any> {
        var name = "file"
        contentResolver.query(uri, arrayOf(OpenableColumns.DISPLAY_NAME), null, null, null)?.use { cursor ->
            if (cursor.moveToFirst() && !cursor.isNull(0)) name = cursor.getString(0)
        }
        val extension = name.substringAfterLast('.', "").lowercase()
        val type = contentResolver.getType(uri)
            ?: MimeTypeMap.getSingleton().getMimeTypeFromExtension(extension)
            ?: "application/octet-stream"
        val dir = File(cacheDir, "picked").apply {
            deleteRecursively()
            mkdirs()
        }
        val target = File(dir, UUID.randomUUID().toString())
        var copied = 0L
        try {
            val input = contentResolver.openInputStream(uri) ?: throw IllegalStateException("unreadable")
            input.use { source ->
                target.outputStream().use { sink ->
                    val buffer = ByteArray(64 * 1024)
                    while (true) {
                        val read = source.read(buffer)
                        if (read < 0) break
                        copied += read
                        if (copied > maxBytes) throw TooLarge()
                        sink.write(buffer, 0, read)
                    }
                }
            }
        } catch (error: Exception) {
            target.delete()
            throw error
        }
        if (copied == 0L) {
            target.delete()
            throw IllegalStateException("empty")
        }
        return mapOf("path" to target.absolutePath, "name" to name, "size" to copied, "mimeType" to type.lowercase())
    }

    private fun copySensitive(text: String) {
        val clipboard = getSystemService(Context.CLIPBOARD_SERVICE) as ClipboardManager
        val clip = ClipData.newPlainText("", text)
        if (Build.VERSION.SDK_INT >= Build.VERSION_CODES.TIRAMISU) {
            clip.description.extras = PersistableBundle().apply {
                putBoolean(ClipDescription.EXTRA_IS_SENSITIVE, true)
            }
        }
        clipboard.setPrimaryClip(clip)
    }

    private class PendingPick(val result: MethodChannel.Result, val maxBytes: Long)

    private class TooLarge : Exception()

    private var pendingPick: PendingPick? = null
    private val io = Executors.newSingleThreadExecutor()

    private companion object {
        const val CHANNEL = "com.strading.app/platform_security"
        const val FILES_CHANNEL = "com.strading.app/files"
        const val UPDATE_CHANNEL = "com.strading.app/app_update"
        const val PICK_REQUEST = 4101
    }
}
