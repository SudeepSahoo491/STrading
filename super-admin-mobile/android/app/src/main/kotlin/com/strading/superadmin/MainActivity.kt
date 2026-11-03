package com.strading.superadmin

import android.app.KeyguardManager
import android.content.Context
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
import java.util.concurrent.Executors

/**
 * The only activity of the STrading Super Admin app. Every screen is protected with FLAG_SECURE
 * from the first frame. One narrow channel reaches the device key, the sealed store and the local
 * app lock. The app lock is a local barrier only: it never proves anything to the server.
 */
class MainActivity : FlutterFragmentActivity() {
    private val io = Executors.newSingleThreadExecutor()
    private val main = Handler(Looper.getMainLooper())
    private val deviceKey = DeviceKey()
    private lateinit var store: SealedStore

    override fun onCreate(savedInstanceState: Bundle?) {
        window.addFlags(WindowManager.LayoutParams.FLAG_SECURE)
        super.onCreate(savedInstanceState)
    }

    override fun configureFlutterEngine(flutterEngine: FlutterEngine) {
        super.configureFlutterEngine(flutterEngine)
        store = SealedStore(applicationContext)
        MethodChannel(flutterEngine.dartExecutor.binaryMessenger, CHANNEL)
            .setMethodCallHandler(::onCall)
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

    private companion object {
        const val CHANNEL = "com.strading.superadmin/security"
    }
}
