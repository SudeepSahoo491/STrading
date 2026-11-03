package com.strading.superadmin

import java.nio.ByteBuffer

/**
 * The framing of a sealed value: `version || ivLength || iv || ciphertext`. Kept apart from the
 * Keystore so a JVM test can prove that damaged or foreign data is refused, never partly read.
 */
object SealedRecord {
    private const val VERSION: Byte = 1
    private const val MIN_TAG_BYTES = 16

    fun pack(iv: ByteArray, ciphertext: ByteArray): ByteArray =
        ByteBuffer.allocate(2 + iv.size + ciphertext.size)
            .put(VERSION).put(iv.size.toByte()).put(iv).put(ciphertext).array()

    fun unpack(record: ByteArray): Pair<ByteArray, ByteArray> {
        require(record.size >= 2 && record[0] == VERSION) { "not a sealed record" }
        val ivLength = record[1].toInt()
        require(ivLength in 12..16 && record.size >= 2 + ivLength + MIN_TAG_BYTES) { "short record" }
        val iv = record.copyOfRange(2, 2 + ivLength)
        return iv to record.copyOfRange(2 + ivLength, record.size)
    }
}
