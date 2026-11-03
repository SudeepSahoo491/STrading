package com.strading.superadmin

import android.content.Context
import android.security.keystore.KeyGenParameterSpec
import android.security.keystore.KeyProperties
import java.io.File
import java.security.KeyStore
import javax.crypto.Cipher
import javax.crypto.KeyGenerator
import javax.crypto.SecretKey
import javax.crypto.spec.GCMParameterSpec

/**
 * Small secrets sealed by a non-exportable AES-256-GCM Keystore key, one file per value in
 * no-backup storage (SECURITY_MODEL §5). The value's name is bound as associated data, so a file
 * copied onto another name fails. This store shares nothing with the consumer app: Android gives
 * each application its own Keystore aliases and its own private directories.
 */
class SealedStore(context: Context, private val alias: String = ALIAS) {
    private val root = File(context.noBackupFilesDir, "sealed").apply { mkdirs() }

    private fun file(name: String): File {
        require(NAME.matches(name)) { "bad name" }
        return File(root, name)
    }

    private fun keys(): KeyStore = KeyStore.getInstance(PROVIDER).apply { load(null) }

    private fun key(): SecretKey {
        (keys().getKey(alias, null) as? SecretKey)?.let { return it }
        val generator = KeyGenerator.getInstance(KeyProperties.KEY_ALGORITHM_AES, PROVIDER)
        generator.init(
            KeyGenParameterSpec.Builder(
                alias,
                KeyProperties.PURPOSE_ENCRYPT or KeyProperties.PURPOSE_DECRYPT,
            )
                .setBlockModes(KeyProperties.BLOCK_MODE_GCM)
                .setEncryptionPaddings(KeyProperties.ENCRYPTION_PADDING_NONE)
                .setKeySize(256)
                .setRandomizedEncryptionRequired(true)
                .build(),
        )
        return generator.generateKey()
    }

    fun put(name: String, value: String) {
        val cipher = Cipher.getInstance(TRANSFORMATION)
        cipher.init(Cipher.ENCRYPT_MODE, key())
        cipher.updateAAD(name.toByteArray())
        val sealed = cipher.doFinal(value.toByteArray())
        val target = file(name)
        val temp = File(root, "$name.tmp")
        temp.writeBytes(SealedRecord.pack(cipher.iv, sealed))
        if (!temp.renameTo(target)) {
            temp.delete()
            throw IllegalStateException("store")
        }
    }

    /** The value, or null when it is absent, damaged or its key is gone (the caller signs in). */
    fun get(name: String): String? {
        val source = file(name)
        if (!source.exists()) return null
        return try {
            val (iv, ciphertext) = SealedRecord.unpack(source.readBytes())
            val cipher = Cipher.getInstance(TRANSFORMATION)
            cipher.init(Cipher.DECRYPT_MODE, key(), GCMParameterSpec(128, iv))
            cipher.updateAAD(name.toByteArray())
            String(cipher.doFinal(ciphertext))
        } catch (_: java.security.GeneralSecurityException) {
            source.delete()
            null
        } catch (_: IllegalArgumentException) {
            source.delete()
            null
        }
    }

    fun delete(name: String) {
        file(name).delete()
    }

    fun names(): List<String> = root.list()?.filter { NAME.matches(it) }.orEmpty()

    fun clear() {
        root.listFiles()?.forEach { it.delete() }
        val keys = keys()
        if (keys.containsAlias(alias)) keys.deleteEntry(alias)
    }

    private companion object {
        const val PROVIDER = "AndroidKeyStore"
        const val ALIAS = "strading_super_admin_seal_v1"
        const val TRANSFORMATION = "AES/GCM/NoPadding"
        val NAME = Regex("^[a-z0-9_.-]{1,64}$")
    }
}
