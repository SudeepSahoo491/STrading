package com.strading.superadmin

import android.app.KeyguardManager
import android.content.Context
import android.net.Uri
import android.provider.OpenableColumns
import androidx.activity.result.contract.ActivityResultContracts
import android.os.Bundle
import android.os.Handler
import android.os.Looper
import android.view.WindowManager
import androidx.biometric.BiometricManager
import androidx.biometric.BiometricPrompt
import androidx.core.content.ContextCompat
import io.flutter.embedding.android.FlutterFragmentActivity
import io.flutter.embedding.engine.FlutterEngine
import io.flutter.plugin.common.MethodCall
import io.flutter.plugin.common.MethodChannel
import java.io.File
import java.util.UUID
import java.util.concurrent.Executors

/**
 * The only activity of the STrading Super Admin app. Every screen is protected with FLAG_SECURE
 * from the first frame. One narrow channel reaches the device key, the sealed store and the local
 * app lock. The app lock is a local barrier only: it never proves anything to the server.
 *
 * D-155: a second channel opens the system document picker for one MP4 tutorial video and copies
 * it into the app's private cache, up to the caller's size limit, so Flutter can send it to the
 * short-lived signed upload link. The previous copy is deleted first. No storage permission.
 */
class MainActivity : FlutterFragmentActivity() {
    private val io = Executors.newSingleThreadExecutor()
    private val main = Handler(Looper.getMainLooper())
    private val deviceKey = DeviceKey()
    private lateinit var store: SealedStore
    private var pendingPick: Pair<MethodChannel.Result, Long>? = null
    private val pickVideo = registerForActivityResult(ActivityResultContracts.OpenDocument()) { uri ->
        val pick = pendingPick ?: return@registerForActivityResult
        pendingPick = null
        if (uri == null) {
            pick.first.success(null)
            return@registerForActivityResult
        }
        io.execute {
            val outcome = runCatching { copyVideo(uri, pick.second) }
            main.post {
                outcome.fold(
                    onSuccess = { pick.first.success(it) },
                    onFailure = {
                        val code = if (it is TooLarge) "TOO_LARGE" else "UNREADABLE"
                        pick.first.error(code, "the video could not be used", null)
                    },
                )
            }
        }
    }

    override fun onCreate(savedInstanceState: Bundle?) {
        window.addFlags(WindowManager.LayoutParams.FLAG_SECURE)
        super.onCreate(savedInstanceState)
    }

    override fun configureFlutterEngine(flutterEngine: FlutterEngine) {
        super.configureFlutterEngine(flutterEngine)
        store = SealedStore(applicationContext)
        MethodChannel(flutterEngine.dartExecutor.binaryMessenger, CHANNEL)
            .setMethodCallHandler(::onCall)
        MethodChannel(flutterEngine.dartExecutor.binaryMessenger, FILES_CHANNEL)
            .setMethodCallHandler { call, result ->
                if (call.method != "pickVideo") {
                    result.notImplemented()
                } else if (pendingPick != null) {
                    result.error("BUSY", "a picker is already open", null)
                } else {
                    pendingPick = result to (call.argument<Number>("maxBytes") ?: 0).toLong()
                    try {
                        pickVideo.launch(arrayOf("video/mp4"))
                    } catch (error: Exception) {
                        pendingPick = null
                        result.error("UNREADABLE", "no document picker", null)
                    }
                }
            }
    }

    private fun onCall(call: MethodCall, result: MethodChannel.Result) {
        when (call.method) {
            "deviceSecure" -> result.success(deviceSecure())
            "unlock" -> unlock(result)
            "deviceKey" -> background(result) {
                val info = deviceKey.info()
                mapOf("publicKey" to info.publicKey, "securityLevel" to info.securityLevel)
            }
            "sign" -> background(result) {
                deviceKey.sign(call.argument<ByteArray>("message") ?: ByteArray(0))
            }
            "deleteDeviceKey" -> background(result) { deviceKey.delete(); null }
            "put" -> background(result) {
                store.put(call.argument<String>("name")!!, call.argument<String>("value")!!); null
            }
            "get" -> background(result) { store.get(call.argument<String>("name")!!) }
            "delete" -> background(result) { store.delete(call.argument<String>("name")!!); null }
            "names" -> background(result) { store.names() }
            "clear" -> background(result) { store.clear(); null }
            else -> result.notImplemented()
        }
    }

    private fun background(result: MethodChannel.Result, work: () -> Any?) {
        io.execute {
            val outcome = runCatching(work)
            main.post {
                outcome.fold(
                    onSuccess = { result.success(it) },
                    // Never the exception's text: it could name a key or a path.
                    onFailure = { result.error("SECURITY_STORE", "unavailable", null) },
                )
            }
        }
    }

    private fun deviceSecure(): Boolean =
        (getSystemService(Context.KEYGUARD_SERVICE) as KeyguardManager).isDeviceSecure

    private fun unlock(result: MethodChannel.Result) {
        val authenticators = BiometricManager.Authenticators.BIOMETRIC_STRONG or
            BiometricManager.Authenticators.DEVICE_CREDENTIAL
        val prompt = BiometricPrompt(
            this,
            ContextCompat.getMainExecutor(this),
            object : BiometricPrompt.AuthenticationCallback() {
                override fun onAuthenticationSucceeded(
                    outcome: BiometricPrompt.AuthenticationResult,
                ) = result.success(true)

                override fun onAuthenticationError(code: Int, message: CharSequence) =
                    result.success(false)
            },
        )
        val info = BiometricPrompt.PromptInfo.Builder()
            .setTitle("Unlock STrading Super Admin")
            .setAllowedAuthenticators(authenticators)
            .build()
        prompt.authenticate(info)
    }

    private fun copyVideo(uri: Uri, maxBytes: Long): Map<String, Any> {
        var name = "video.mp4"
        contentResolver.query(uri, arrayOf(OpenableColumns.DISPLAY_NAME), null, null, null)?.use { cursor ->
            if (cursor.moveToFirst() && !cursor.isNull(0)) name = cursor.getString(0)
        }
        val dir = File(cacheDir, "tutorial-upload").apply {
            deleteRecursively()
            mkdirs()
        }
        val target = File(dir, UUID.randomUUID().toString() + ".mp4")
        var copied = 0L
        try {
            val input = contentResolver.openInputStream(uri) ?: throw IllegalStateException("unreadable")
            input.use { source ->
                target.outputStream().use { sink ->
                    val buffer = ByteArray(256 * 1024)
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
        return mapOf("path" to target.absolutePath, "name" to name, "size" to copied)
    }

    private class TooLarge : Exception()

    private companion object {
        const val CHANNEL = "com.strading.superadmin/security"
        const val FILES_CHANNEL = "com.strading.superadmin/files"
    }
}
