package com.strading.app.media

import io.flutter.plugin.common.StandardMethodCodec
import org.junit.Assert.assertArrayEquals
import org.junit.Assert.assertEquals
import org.junit.Assert.assertNull
import org.junit.Assert.assertThrows
import org.junit.Test
import java.nio.ByteBuffer

/**
 * The media store channel's replies, encoded with the codec Flutter uses on the device
 * (the real-device crash of the combined G1–G3 check: a store method without a result replied
 * Kotlin's Unit, and the codec threw on the main thread).
 */
class ChannelReplyTest {
    private val codec = StandardMethodCodec.INSTANCE

    private fun roundTrip(value: Any?): Any? {
        val envelope = codec.encodeSuccessEnvelope(channelReply(value))
        val bytes = ByteArray(envelope.position()).also { envelope.flip(); envelope.get(it) }
        return codec.decodeEnvelope(ByteBuffer.allocateDirect(bytes.size).put(bytes).apply { flip() })
    }

    @Test
    fun theCodecRefusesKotlinUnit() {
        assertThrows(IllegalArgumentException::class.java) { codec.encodeSuccessEnvelope(Unit) }
    }

    @Test
    fun aStoreMethodWithoutResultRepliesNull() {
        // saveLibrary, beginFile, append, finishFile, commit, abort, delete and purgeAll.
        assertNull(roundTrip(Unit))
        assertNull(roundTrip(null))
    }

    @Test
    fun resultsWithAValueAreUnchanged() {
        assertEquals("writer-id", roundTrip("writer-id"))
        assertEquals(listOf("LIC-AAAAAAAAAAAA"), roundTrip(listOf("LIC-AAAAAAAAAAAA")))
        assertEquals(mapOf("meta" to "{}", "size" to 12L), roundTrip(mapOf("meta" to "{}", "size" to 12L)))
        assertArrayEquals(byteArrayOf(1, 2, 3), roundTrip(byteArrayOf(1, 2, 3)) as ByteArray)
    }
}
