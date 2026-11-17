package com.strading.app.security

import android.content.Context
import com.google.android.play.core.integrity.IntegrityManagerFactory
import com.google.android.play.core.integrity.StandardIntegrityException
import com.google.android.play.core.integrity.StandardIntegrityManager
import com.google.android.play.core.integrity.StandardIntegrityManager.PrepareIntegrityTokenRequest
import com.google.android.play.core.integrity.StandardIntegrityManager.StandardIntegrityTokenProvider
import com.google.android.play.core.integrity.StandardIntegrityManager.StandardIntegrityTokenRequest
import com.google.android.play.core.integrity.model.StandardIntegrityErrorCode
import io.flutter.embedding.engine.FlutterEngine
import io.flutter.plugin.common.MethodCall
import io.flutter.plugin.common.MethodChannel

/**
 * Play Integrity standard requests (D-139), Cloud-Console path: the token provider is prepared
 * with the Google Cloud project number and each protected request asks for a token bound to
 * its request hash. The token is opaque to the app; only the backend decodes it.
 *
 * Methods (channel `com.strading.app/play_integrity`):
 * - `prepare(cloudProjectNumber: long)`: warms the provider (idempotent; re-run after
 *   `PROVIDER_INVALID`).
 * - `token(requestHash: string) -> string`.
 *
 * Errors are reported as stable codes so Dart can tell a transient condition (`NETWORK`,
 * `TOO_MANY_REQUESTS`, `PLAY_SERVICES`, `PROVIDER_INVALID`) from a hard failure (`FAILED`).
 */
class PlayIntegrityChannel(private val context: Context, engine: FlutterEngine) {
    private var manager: StandardIntegrityManager? = null
    private var provider: StandardIntegrityTokenProvider? = null

    init {
        MethodChannel(engine.dartExecutor.binaryMessenger, CHANNEL).setMethodCallHandler(::onCall)
    }

    private fun onCall(call: MethodCall, result: MethodChannel.Result) {
        when (call.method) {
            "prepare" -> {
                val number = (call.argument<Number>("cloudProjectNumber") ?: return result.error("INVALID", "cloudProjectNumber", null)).toLong()
                val manager = this.manager ?: IntegrityManagerFactory.createStandard(context).also { this.manager = it }
                manager.prepareIntegrityToken(PrepareIntegrityTokenRequest.builder().setCloudProjectNumber(number).build())
                    .addOnSuccessListener { provider = it; result.success(true) }
                    .addOnFailureListener { result.error(code(it), "integrity provider unavailable", null) }
            }
            "token" -> {
                val hash = call.argument<String>("requestHash") ?: return result.error("INVALID", "requestHash", null)
                val provider = this.provider ?: return result.error("NOT_PREPARED", "prepare first", null)
                provider.request(StandardIntegrityTokenRequest.builder().setRequestHash(hash).build())
                    .addOnSuccessListener { result.success(it.token()) }
                    .addOnFailureListener {
                        if (code(it) == "PROVIDER_INVALID") this.provider = null
                        result.error(code(it), "integrity token unavailable", null)
                    }
            }
            else -> result.notImplemented()
        }
    }

    private fun code(error: Throwable): String {
        val code = (error as? StandardIntegrityException)?.errorCode ?: return "FAILED"
        return when (code) {
            StandardIntegrityErrorCode.NETWORK_ERROR -> "NETWORK"
            StandardIntegrityErrorCode.TOO_MANY_REQUESTS -> "TOO_MANY_REQUESTS"
            StandardIntegrityErrorCode.PLAY_SERVICES_NOT_FOUND,
            StandardIntegrityErrorCode.PLAY_SERVICES_VERSION_OUTDATED,
            StandardIntegrityErrorCode.PLAY_STORE_NOT_FOUND,
            StandardIntegrityErrorCode.PLAY_STORE_VERSION_OUTDATED,
            -> "PLAY_SERVICES"
            StandardIntegrityErrorCode.INTEGRITY_TOKEN_PROVIDER_INVALID -> "PROVIDER_INVALID"
            StandardIntegrityErrorCode.CLOUD_PROJECT_NUMBER_IS_INVALID -> "PROJECT_INVALID"
            StandardIntegrityErrorCode.API_NOT_AVAILABLE -> "API_NOT_AVAILABLE"
            else -> "FAILED"
        }
    }

    private companion object {
        const val CHANNEL = "com.strading.app/play_integrity"
    }
}
