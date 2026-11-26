package com.strading.app

import android.Manifest
import android.app.Activity
import android.content.ContentValues
import android.content.ClipData
import android.content.ClipDescription
import android.content.ClipboardManager
import android.content.Context
import android.content.Intent
import android.content.pm.PackageManager
import android.media.MediaScannerConnection
import android.net.Uri
import android.os.Build
import android.os.Environment
import android.os.Handler
import android.os.Looper
import android.os.PersistableBundle
import android.provider.MediaStore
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
 * - `saveImage`: saves the order's payment QR image to Pictures/STrading (D-155).
 * - `openCommunity`: opens the Customer Care Telegram link (https://t.me only, D-155).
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
                "saveImage" -> saveImageCall(
                    call.argument<ByteArray>("bytes"),
                    call.argument<String>("name"),
                    call.argument<String>("mime"),
                    result,
                )
                "openCommunity" -> {
                    // D-155: the Customer Care Telegram button. Only an https link on t.me opens,
                    // in the Telegram app or the browser.
                    val uri = call.argument<String>("url")?.let { Uri.parse(it) }
                    if (uri == null || uri.scheme != "https" || uri.host != "t.me" || uri.query != null) {
                        result.error("INVALID", "not a Telegram link", null)
                    } else {
                        try {
                            startActivity(Intent(Intent.ACTION_VIEW, uri).addCategory(Intent.CATEGORY_BROWSABLE))
                            result.success(true)
                        } catch (error: Exception) {
                            result.success(false)
                        }
                    }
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

    /**
     * D-155 (change request #26): saves the order's payment QR image to Pictures/STrading so the
     * buyer can pick it in a UPI app. PNG or JPEG only, at most 8 MiB, a plain file name. Android
     * 10+ needs no permission (MediaStore); Android 9 and older ask for storage once.
     */
    private fun saveImageCall(bytes: ByteArray?, name: String?, mime: String?, result: MethodChannel.Result) {
        val nameOk = name != null && name.length in 1..60 && name.all { it.isLetterOrDigit() || it == '-' || it == '_' }
        if (bytes == null || bytes.isEmpty() || bytes.size > 8 * 1024 * 1024 || !nameOk ||
            (mime != "image/png" && mime != "image/jpeg")
        ) {
            result.error("INVALID", "not a QR image", null)
            return
        }
        if (Build.VERSION.SDK_INT < Build.VERSION_CODES.Q &&
            checkSelfPermission(Manifest.permission.WRITE_EXTERNAL_STORAGE) != PackageManager.PERMISSION_GRANTED
        ) {
            if (pendingSave != null) {
                result.error("BUSY", "already saving", null)
                return
            }
            pendingSave = PendingSave(result, bytes, name!!, mime!!)
            requestPermissions(arrayOf(Manifest.permission.WRITE_EXTERNAL_STORAGE), SAVE_REQUEST)
            return
        }
        writeImage(bytes, name!!, mime!!, result)
    }

    private fun writeImage(bytes: ByteArray, name: String, mime: String, result: MethodChannel.Result) {
        val main = Handler(Looper.getMainLooper())
        io.execute {
            val saved = runCatching { storeImage(bytes, name, mime) }.getOrDefault(false)
            main.post { result.success(saved) }
        }
    }

    private fun storeImage(bytes: ByteArray, name: String, mime: String): Boolean {
        val file = name + if (mime == "image/png") ".png" else ".jpg"
        if (Build.VERSION.SDK_INT >= Build.VERSION_CODES.Q) {
            val values = ContentValues().apply {
                put(MediaStore.Images.Media.DISPLAY_NAME, file)
                put(MediaStore.Images.Media.MIME_TYPE, mime)
                put(MediaStore.Images.Media.RELATIVE_PATH, Environment.DIRECTORY_PICTURES + "/STrading")
                put(MediaStore.Images.Media.IS_PENDING, 1)
            }
            val uri = contentResolver.insert(MediaStore.Images.Media.EXTERNAL_CONTENT_URI, values) ?: return false
            try {
                val stream = contentResolver.openOutputStream(uri) ?: throw IllegalStateException("no stream")
                stream.use { it.write(bytes) }
            } catch (error: Exception) {
                contentResolver.delete(uri, null, null)
                return false
            }
            values.clear()
            values.put(MediaStore.Images.Media.IS_PENDING, 0)
            contentResolver.update(uri, values, null, null)
            return true
        }
        @Suppress("DEPRECATION")
        val dir = File(Environment.getExternalStoragePublicDirectory(Environment.DIRECTORY_PICTURES), "STrading")
        if (!dir.isDirectory && !dir.mkdirs()) return false
        val target = File(dir, file)
        target.writeBytes(bytes)
        MediaScannerConnection.scanFile(applicationContext, arrayOf(target.absolutePath), arrayOf(mime), null)
        return true
    }

    override fun onRequestPermissionsResult(requestCode: Int, permissions: Array<out String>, grantResults: IntArray) {
        super.onRequestPermissionsResult(requestCode, permissions, grantResults)
        if (requestCode != SAVE_REQUEST) return
        val save = pendingSave ?: return
        pendingSave = null
        if (grantResults.firstOrNull() == PackageManager.PERMISSION_GRANTED) {
            writeImage(save.bytes, save.name, save.mime, save.result)
        } else {
            save.result.success(false)
        }
    }

    private class PendingSave(val result: MethodChannel.Result, val bytes: ByteArray, val name: String, val mime: String)

    private class PendingPick(val result: MethodChannel.Result, val maxBytes: Long)

    private class TooLarge : Exception()

    private var pendingPick: PendingPick? = null
    private var pendingSave: PendingSave? = null
    private val io = Executors.newSingleThreadExecutor()

    private companion object {
        const val CHANNEL = "com.strading.app/platform_security"
        const val FILES_CHANNEL = "com.strading.app/files"
        const val UPDATE_CHANNEL = "com.strading.app/app_update"
        const val PICK_REQUEST = 4101
        const val SAVE_REQUEST = 4102
    }
}
