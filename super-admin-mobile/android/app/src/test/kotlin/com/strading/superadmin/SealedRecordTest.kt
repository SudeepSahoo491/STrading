package com.strading.superadmin

import org.junit.Assert.assertArrayEquals
import org.junit.Assert.assertThrows
import org.junit.Test

class SealedRecordTest {
    private val iv = ByteArray(12) { 7 }
    private val body = ByteArray(32) { 9 }

    @Test
    fun aRecordRoundTrips() {
        val (readIv, readBody) = SealedRecord.unpack(SealedRecord.pack(iv, body))
        assertArrayEquals(iv, readIv)
        assertArrayEquals(body, readBody)
    }

    @Test
    fun aForeignVersionIsRefused() {
        val record = SealedRecord.pack(iv, body).also { it[0] = 9 }
        assertThrows(IllegalArgumentException::class.java) { SealedRecord.unpack(record) }
    }

    @Test
    fun aTruncatedRecordIsRefused() {
        val record = SealedRecord.pack(iv, body).copyOf(10)
        assertThrows(IllegalArgumentException::class.java) { SealedRecord.unpack(record) }
    }

    @Test
    fun anAbsurdIvLengthIsRefused() {
        val record = SealedRecord.pack(iv, body).also { it[1] = 200.toByte() }
        assertThrows(IllegalArgumentException::class.java) { SealedRecord.unpack(record) }
    }

    @Test
    fun anEmptyRecordIsRefused() {
        assertThrows(IllegalArgumentException::class.java) { SealedRecord.unpack(ByteArray(0)) }
    }
}
