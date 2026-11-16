package com.strading.app.security

import android.content.Context
import android.content.pm.PackageManager
import android.os.Build
import android.os.Handler
import android.os.Looper
import android.security.keystore.KeyGenParameterSpec
import android.security.keystore.KeyProperties
import android.security.keystore.StrongBoxUnavailableException
import io.flutter.embedding.engine.FlutterEngine
import io.flutter.plugin.common.MethodCall
import io.flutter.plugin.common.MethodChannel
import java.security.KeyPairGenerator
import java.security.KeyStore
import java.security.PrivateKey
import java.security.Signature
import java.security.spec.ECGenParameterSpec
import java.util.concurrent.Executors

/**
 * The hardware-backed device key (owner decision D-139, Q-064 option C).
 *
 * One EC P-256 signing key lives in the Android Keystore under [ALIAS]. It is generated after
 * installation with the server's attestation challenge, so its certificate chain proves to the
 * backend (never to this app) where the key lives and which app created it; it is never
 * exportable, and every signature happens inside the TEE or StrongBox. StrongBox is tried first
 * and TEE is the fallback; a key the hardware cannot attest is still *generated* here (the
 * platform decides), but the server refuses software-only chains, so it is useless to an
 * attacker and the app then shows "this device can't be verified".
 *
 * Methods (channel `com.strading.app/device_key`):
 * - `generate(challenge: bytes) -> [bytes]`: a new key and its certificate chain (DER, leaf
 *   first). Any previous key is replaced.
 * - `publicKey() -> bytes?`: the key's DER SubjectPublicKeyInfo, or null without a key.
 * - `sign(message: bytes) -> bytes`: ECDSA / SHA-256, DER-encoded.
 * - `delete()`: removes the key (sign-out does not; re-enrolment replaces it).
 */
class DeviceKeyChannel(private val context: Context, engine: FlutterEngine) {
    private val io = Executors.newSingleThreadExecutor()
    private val main = Handler(Looper.getMainLooper())

    init {
        MethodChannel(engine.dartExecutor.binaryMessenger, CHANNEL).setMethodCallHandler(::onCall)
    }

    private fun onCall(call: MethodCall, result: MethodChannel.Result) {
        io.execute {
            val outcome = runCatching {
                when (call.method) {
                    "generate" -> generate(call.argument<ByteArray>("challenge") ?: throw IllegalArgumentException("challenge"))
                    "publicKey" -> publicKey()
                    "sign" -> sign(call.argument<ByteArray>("message") ?: throw IllegalArgumentException("message"))
                    "delete" -> delete()
                    else -> NotImplemented
                }
            }
            main.post {
                outcome.fold(
                    onSuccess = { value -> if (value === NotImplemented) result.notImplemented() else result.success(value) },
                    onFailure = { error ->
                        val code = when (error) {
                            is IllegalArgumentException -> "INVALID"
                            is NoKeyException -> "NO_KEY"
                            else -> "KEYSTORE"
                        }
                        // Never the exception text: it may name internals. The server decides trust.
                        result.error(code, "device key operation failed", null)
                    },
                )
            }
        }
    }

    private fun keyStore(): KeyStore = KeyStore.getInstance(PROVIDER).apply { load(null) }

    private fun generate(challenge: ByteArray): List<ByteArray> {
        require(challenge.size in 16..64) { "challenge" }
        val store = keyStore()
        runCatching { store.deleteEntry(ALIAS) }
        val strongBox = Build.VERSION.SDK_INT >= Build.VERSION_CODES.P &&
            context.packageManager.hasSystemFeature(PackageManager.FEATURE_STRONGBOX_KEYSTORE)
        try {
            generateWith(challenge, strongBox = strongBox)
        } catch (error: StrongBoxUnavailableException) {
            generateWith(challenge, strongBox = false)
        } catch (error: Exception) {
            if (!strongBox) throw error
            // Some devices report StrongBox but fail to use it for attested keys: fall back to the TEE.
            generateWith(challenge, strongBox = false)
        }
        val chain = store.getCertificateChain(ALIAS) ?: throw NoKeyException()
        return chain.map { it.encoded }
    }

    private fun generateWith(challenge: ByteArray, strongBox: Boolean) {
        val builder = KeyGenParameterSpec.Builder(ALIAS, KeyProperties.PURPOSE_SIGN)
            .setAlgorithmParameterSpec(ECGenParameterSpec("secp256r1"))
            .setDigests(KeyProperties.DIGEST_SHA256)
            .setAttestationChallenge(challenge)
        if (strongBox && Build.VERSION.SDK_INT >= Build.VERSION_CODES.P) builder.setIsStrongBoxBacked(true)
        KeyPairGenerator.getInstance(KeyProperties.KEY_ALGORITHM_EC, PROVIDER).apply {
            initialize(builder.build())
            generateKeyPair()
        }
    }

    private fun publicKey(): ByteArray? = keyStore().getCertificate(ALIAS)?.publicKey?.encoded

    private fun sign(message: ByteArray): ByteArray {
        val key = keyStore().getKey(ALIAS, null) as? PrivateKey ?: throw NoKeyException()
        return Signature.getInstance("SHA256withECDSA").run {
            initSign(key)
            update(message)
            sign()
        }
    }

    private fun delete(): Boolean {
        runCatching { keyStore().deleteEntry(ALIAS) }
        return true
    }

    private class NoKeyException : Exception()

    private object NotImplemented

    private companion object {
        const val CHANNEL = "com.strading.app/device_key"
        const val PROVIDER = "AndroidKeyStore"
        const val ALIAS = "strading_device_v1"
    }
}
