package com.strading.app.media

import org.junit.Assert.assertArrayEquals
import org.junit.Assert.assertEquals
import org.junit.Assert.assertFalse
import org.junit.Assert.assertThrows
import org.junit.Assert.assertTrue
import org.junit.Rule
import org.junit.Test
import org.junit.rules.TemporaryFolder
import java.io.File
import java.io.RandomAccessFile
import java.security.MessageDigest
import java.security.SecureRandom
import javax.crypto.spec.SecretKeySpec

/** The authenticated chunk format of the protected store (D-099), on the JVM. */
class ChunkFormatTest {
    @get:Rule
    val folder = TemporaryFolder()

    private val random = SecureRandom()
    private val key = SecretKeySpec(ByteArray(32).also(random::nextBytes), "AES")

    private fun sha(bytes: ByteArray) = MessageDigest.getInstance("SHA-256").digest(bytes).joinToString("") { "%02x".format(it) }

    private fun sealed(plain: ByteArray, chunk: Int = 4096, account: String = "USR-AAAAAAAAAAAA"): Pair<File, ChunkContext> {
        val context = ChunkContext(account, "LIC-AAAAAAAAAAAA", 1, plain.size.toLong(), chunk)
        val target = File(folder.root, "file-1.enc")
        val writer = ChunkWriter(key, context, target, sha(plain))
        var position = 0
        while (position < plain.size) { // uneven pieces, as from the network
            val take = minOf(1000 + random.nextInt(3000), plain.size - position)
            writer.write(plain, position, take)
            position += take
        }
        writer.finish()
        return target to context
    }

    @Test
    fun roundTripAndRandomAccess() {
        val plain = ByteArray(50_000).also(random::nextBytes)
        val (file, context) = sealed(plain)
        assertFalse(File(file.parentFile, file.name + ".part").exists())
        ChunkReader(key, context, file).use { reader ->
            assertArrayEquals(plain, reader.readAll(1L shl 20))
            val buffer = ByteArray(300)
            for (position in listOf(0L, 4095L, 4096L, 12_345L, 49_900L)) {
                val read = reader.read(position, buffer, 0, buffer.size)
                assertTrue(read > 0)
                assertArrayEquals(plain.copyOfRange(position.toInt(), position.toInt() + read), buffer.copyOf(read))
            }
            assertEquals(-1, reader.read(50_000L, buffer, 0, 10))
        }
    }

    @Test
    fun noPlaintextIsWritten() {
        val plain = ByteArray(20_000) { 'A'.code.toByte() } // highly recognizable
        val (file, _) = sealed(plain)
        val stored = file.readBytes()
        val run = ByteArray(64) { 'A'.code.toByte() }
        assertFalse(stored.toList().windowed(64, 64).any { it.toByteArray().contentEquals(run) })
    }

    @Test
    fun emptyAndExactChunkFiles() {
        for (size in listOf(0, 4096, 8192)) {
            val plain = ByteArray(size).also(random::nextBytes)
            val (file, context) = sealed(plain)
            ChunkReader(key, context, file).use { assertArrayEquals(plain, it.readAll(1L shl 20)) }
            file.delete()
        }
    }

    @Test
    fun alteredDataFailsClosed() {
        val plain = ByteArray(20_000).also(random::nextBytes)
        val (file, context) = sealed(plain)
        RandomAccessFile(file, "rw").use { raf ->
            raf.seek(context.recordOffset(2) + 20)
            val b = raf.read()
            raf.seek(context.recordOffset(2) + 20)
            raf.write(b xor 0x01)
        }
        ChunkReader(key, context, file).use { reader ->
            reader.chunk(0) // untouched chunks still authenticate
            assertThrows(TamperedException::class.java) { reader.chunk(2) }
        }
    }

    @Test
    fun anotherAccountOrKeyCannotRead() {
        val plain = ByteArray(10_000).also(random::nextBytes)
        val (file, context) = sealed(plain)
        val other = ChunkContext("USR-BBBBBBBBBBBB", context.licence, 1, context.plainLength, context.chunkSize)
        ChunkReader(key, other, file).use { assertThrows(TamperedException::class.java) { it.chunk(0) } }
        val wrongKey = SecretKeySpec(ByteArray(32).also(random::nextBytes), "AES")
        ChunkReader(wrongKey, context, file).use { assertThrows(TamperedException::class.java) { it.chunk(0) } }
    }

    @Test
    fun swappedChunksAndTruncationFailClosed() {
        val plain = ByteArray(12_288).also(random::nextBytes)
        val (file, context) = sealed(plain)
        val bytes = file.readBytes()
        val record = context.chunkSize + ChunkContext.OVERHEAD
        val swapped = bytes.copyOf()
        System.arraycopy(bytes, ChunkContext.HEADER, swapped, ChunkContext.HEADER + record, record)
        System.arraycopy(bytes, ChunkContext.HEADER + record, swapped, ChunkContext.HEADER, record)
        file.writeBytes(swapped)
        ChunkReader(key, context, file).use { assertThrows(TamperedException::class.java) { it.chunk(0) } }
        file.writeBytes(bytes.copyOf(bytes.size - 5))
        assertThrows(TamperedException::class.java) { ChunkReader(key, context, file) }
    }

    @Test
    fun aWrongHashOrLengthNeverPublishes() {
        val plain = ByteArray(9_000).also(random::nextBytes)
        val context = ChunkContext("USR-AAAAAAAAAAAA", "LIC-AAAAAAAAAAAA", 1, plain.size.toLong(), 4096)
        val target = File(folder.root, "bad.enc")
        val wrong = ChunkWriter(key, context, target, sha(ByteArray(9_000)))
        wrong.write(plain)
        assertThrows(MismatchException::class.java) { wrong.finish() }
        assertFalse(target.exists())
        assertFalse(File(folder.root, "bad.enc.part").exists())

        val short = ChunkWriter(key, context, target, sha(plain))
        short.write(plain, 0, 100)
        assertThrows(MismatchException::class.java) { short.finish() }
        val long = ChunkWriter(key, context, target, sha(plain))
        long.write(plain)
        assertThrows(MismatchException::class.java) { long.write(byteArrayOf(1)) }
        long.abort()
        assertFalse(target.exists())
    }
}
