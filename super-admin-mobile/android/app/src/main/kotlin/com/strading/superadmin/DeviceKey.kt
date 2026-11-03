package com.strading.superadmin

import android.os.Build
import android.security.keystore.KeyGenParameterSpec
import android.security.keystore.KeyInfo
import android.security.keystore.KeyProperties
import android.security.keystore.StrongBoxUnavailableException
import android.util.Base64
import java.security.KeyFactory
import java.security.KeyPairGenerator
import java.security.KeyStore
import java.security.PrivateKey
import java.security.Signature
import java.security.spec.ECGenParameterSpec

/**
 * The device key of the Super Admin app (owner D-105 item 6): a non-exportable P-256 key in the
 * Android Keystore, StrongBox when the phone has it, otherwise the phone's trusted hardware. The
 * private key never leaves the Keystore; the server verifies signatures with the public key.
 * The reported level is a recorded label: the server never treats it as proof.
 */
class DeviceKey(private val alias: String = ALIAS) {
    data class Info(val publicKey: String, val securityLevel: String)

    private fun store(): KeyStore = KeyStore.getInstance(PROVIDER).apply { load(null) }

    fun info(): Info {
        if (!store().containsAlias(alias)) generate()
        val entry = store().getCertificate(alias) ?: throw IllegalStateException("no key")
        val encoded = Base64.encodeToString(entry.publicKey.encoded, Base64.NO_WRAP)
        return Info(encoded, level(privateKey()))
    }

    fun sign(message: ByteArray): String {
        val signature = Signature.getInstance("SHA256withECDSA")
        signature.initSign(privateKey())
        signature.update(message)
        return Base64.encodeToString(signature.sign(), Base64.NO_WRAP)
    }

    fun delete() {
        val keys = store()
        if (keys.containsAlias(alias)) keys.deleteEntry(alias)
    }

    private fun privateKey(): PrivateKey =
        store().getKey(alias, null) as? PrivateKey ?: throw IllegalStateException("no key")

    private fun generate() {
        try {
            create(useStrongBox = true)
        } catch (_: StrongBoxUnavailableException) {
            // Documented fallback (D-106): this phone has no StrongBox.
            create(useStrongBox = false)
        }
    }

    private fun create(useStrongBox: Boolean) {
        val spec = KeyGenParameterSpec.Builder(alias, KeyProperties.PURPOSE_SIGN)
            .setAlgorithmParameterSpec(ECGenParameterSpec("secp256r1"))
            .setDigests(KeyProperties.DIGEST_SHA256)
            .setIsStrongBoxBacked(useStrongBox)
            .build()
        val generator = KeyPairGenerator.getInstance(KeyProperties.KEY_ALGORITHM_EC, PROVIDER)
        generator.initialize(spec)
        generator.generateKeyPair()
    }

    @Suppress("DEPRECATION")
    private fun level(key: PrivateKey): String {
        val info = KeyFactory.getInstance(key.algorithm, PROVIDER)
            .getKeySpec(key, KeyInfo::class.java)
        if (Build.VERSION.SDK_INT >= Build.VERSION_CODES.S) {
            return when (info.securityLevel) {
                KeyProperties.SECURITY_LEVEL_STRONGBOX -> "STRONGBOX"
                KeyProperties.SECURITY_LEVEL_TRUSTED_ENVIRONMENT -> "TEE"
                KeyProperties.SECURITY_LEVEL_SOFTWARE -> "SOFTWARE"
                else -> "UNKNOWN"
            }
        }
        return if (info.isInsideSecureHardware) "TEE" else "SOFTWARE"
    }

    private companion object {
        const val PROVIDER = "AndroidKeyStore"
        const val ALIAS = "strading_super_admin_device_v1"
    }
}
