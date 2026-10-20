package com.strading.app.media

import android.security.keystore.KeyGenParameterSpec
import android.security.keystore.KeyProperties
import java.nio.ByteBuffer
import java.security.KeyStore
import javax.crypto.AEADBadTagException
import javax.crypto.Cipher
import javax.crypto.KeyGenerator
import javax.crypto.SecretKey
import javax.crypto.spec.GCMParameterSpec

/**
 * Seals small records (an item's manifest with its data key, the offline library list) with
 * the protected store's key-encryption key: AES-256-GCM in the Android Keystore, generated on
 * the device, never exportable, with the IV chosen by the Keystore (randomized encryption).
 * Media chunks are sealed with a random per-item data key that exists outside this record only
 * in memory while the item is written, read or played.
 *
 * Deleting the alias ([destroy]) makes every sealed record unreadable; that is part of the
 * sign-out purge (D-099).
 */
interface Sealer {
    fun seal(plain: ByteArray, aad: ByteArray): ByteArray

    /** Throws [TamperedException] when the record was altered, belongs elsewhere or the key is gone. */
    fun open(sealed: ByteArray, aad: ByteArray): ByteArray

    fun destroy()
}

class KeystoreSealer(private val alias: String = ALIAS) : Sealer {
    private fun keyStore(): KeyStore = KeyStore.getInstance(PROVIDER).apply { load(null) }

    private fun key(create: Boolean): SecretKey? {
        val store = keyStore()
        (store.getKey(alias, null) as? SecretKey)?.let { return it }
        if (!create) return null
        val generator = KeyGenerator.getInstance(KeyProperties.KEY_ALGORITHM_AES, PROVIDER)
        generator.init(
            KeyGenParameterSpec.Builder(alias, KeyProperties.PURPOSE_ENCRYPT or KeyProperties.PURPOSE_DECRYPT)
                .setBlockModes(KeyProperties.BLOCK_MODE_GCM)
                .setEncryptionPaddings(KeyProperties.ENCRYPTION_PADDING_NONE)
                .setKeySize(256)
                .setRandomizedEncryptionRequired(true)
                .build(),
        )
        return generator.generateKey()
    }

    override fun seal(plain: ByteArray, aad: ByteArray): ByteArray {
        val cipher = Cipher.getInstance(TRANSFORMATION)
        cipher.init(Cipher.ENCRYPT_MODE, key(create = true))
        cipher.updateAAD(aad)
        val body = cipher.doFinal(plain)
        val iv = cipher.iv
        return ByteBuffer.allocate(1 + iv.size + body.size).put(iv.size.toByte()).put(iv).put(body).array()
    }

    override fun open(sealed: ByteArray, aad: ByteArray): ByteArray {
        val key = key(create = false) ?: throw TamperedException("key unavailable")
        if (sealed.isEmpty()) throw TamperedException("empty record")
        val ivLength = sealed[0].toInt()
        if (ivLength !in 12..16 || sealed.size < 1 + ivLength + 16) throw TamperedException("short record")
        return try {
            val cipher = Cipher.getInstance(TRANSFORMATION)
            cipher.init(Cipher.DECRYPT_MODE, key, GCMParameterSpec(128, sealed, 1, ivLength))
            cipher.updateAAD(aad)
            cipher.doFinal(sealed, 1 + ivLength, sealed.size - 1 - ivLength)
        } catch (error: AEADBadTagException) {
            throw TamperedException("authentication failed")
        } catch (error: java.security.GeneralSecurityException) {
            throw TamperedException("key unusable")
        }
    }

    override fun destroy() {
        runCatching { keyStore().deleteEntry(alias) }
    }

    companion object {
        const val ALIAS = "strading.media.kek.v1"
        const val PROVIDER = "AndroidKeyStore"
        const val TRANSFORMATION = "AES/GCM/NoPadding"
    }
}
