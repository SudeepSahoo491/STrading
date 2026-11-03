package com.strading.app.media

import java.io.File
import java.io.RandomAccessFile
import java.nio.ByteBuffer
import java.nio.charset.StandardCharsets
import java.security.MessageDigest
import java.security.SecureRandom
import javax.crypto.AEADBadTagException
import javax.crypto.Cipher
import javax.crypto.SecretKey
import javax.crypto.spec.GCMParameterSpec

/**
 * The authenticated, chunked file format of the protected media store (owner decision D-099).
 *
 * A purchased file is never written in plaintext. It is split into fixed-size chunks, and each
 * chunk is sealed with AES-256-GCM under the item's data key, with a fresh random 96-bit nonce
 * and additional authenticated data that binds the chunk to the account, the licence, the file
 * index, the chunk position, the chunk count, the file length and the chunk size. A chunk that
 * is altered, moved, swapped between files, items or accounts, or a file that is truncated or
 * extended, fails authentication and is never returned. Random access (video and audio seeking)
 * decrypts only the chunks it needs, in memory.
 *
 * Layout: a 32-byte header (magic, version, chunk size, plaintext length, chunk count), then the
 * chunk records `nonce (12) || ciphertext || tag (16)`, every record full size except the last.
 */
class ChunkContext(
    val account: String,
    val licence: String,
    val index: Int,
    val plainLength: Long,
    val chunkSize: Int = DEFAULT_CHUNK,
) {
    init {
        require(account.isNotEmpty() && licence.isNotEmpty()) { "unbound item" }
        require(index >= 1) { "bad file index" }
        require(plainLength >= 0) { "bad length" }
        require(chunkSize in MIN_CHUNK..MAX_CHUNK) { "bad chunk size" }
    }

    val chunkCount: Int = if (plainLength == 0L) 1 else ((plainLength + chunkSize - 1) / chunkSize).toInt()

    fun aad(chunk: Int): ByteArray =
        "STRD|chunk|v$VERSION|$account|$licence|$index|$chunk|$chunkCount|$plainLength|$chunkSize"
            .toByteArray(StandardCharsets.UTF_8)

    fun plainSizeOf(chunk: Int): Int =
        if (chunk < chunkCount - 1) chunkSize else (plainLength - chunk.toLong() * chunkSize).toInt()

    fun recordOffset(chunk: Int): Long = HEADER + chunk.toLong() * (chunkSize + OVERHEAD)

    fun fileLength(): Long = recordOffset(chunkCount - 1) + plainSizeOf(chunkCount - 1) + OVERHEAD

    fun header(): ByteArray = ByteBuffer.allocate(HEADER)
        .put(MAGIC)
        .putInt(VERSION)
        .putInt(chunkSize)
        .putLong(plainLength)
        .putInt(chunkCount)
        .array()

    companion object {
        const val VERSION = 1
        const val DEFAULT_CHUNK = 256 * 1024
        const val MIN_CHUNK = 4 * 1024
        const val MAX_CHUNK = 4 * 1024 * 1024
        const val HEADER = 32
        const val NONCE = 12
        const val TAG = 16
        const val OVERHEAD = NONCE + TAG
        val MAGIC: ByteArray = "STRDMC01".toByteArray(StandardCharsets.US_ASCII)
    }
}

/** The stored data was altered, truncated, belongs elsewhere or the key is wrong. */
class TamperedException(message: String) : Exception(message)

/** The received bytes do not match the server's length or SHA-256 (D-099 delivery check). */
class MismatchException(message: String) : Exception(message)

/**
 * Seals a stream into the chunk format. Bytes are encrypted as soon as a chunk is complete; the
 * SHA-256 of the plaintext is computed on the way and checked in [finish]. The target is written
 * to a `.part` file first and renamed only after every check passed.
 */
class ChunkWriter(
    private val key: SecretKey,
    private val context: ChunkContext,
    private val target: File,
    private val expectedSha256: String,
) {
    private val part = File(target.parentFile, target.name + ".part")
    private val out = RandomAccessFile(part, "rw")
    private val buffer = ByteArray(context.chunkSize)
    private val digest = MessageDigest.getInstance("SHA-256")
    private val random = SecureRandom()
    private var filled = 0
    private var chunk = 0
    private var received = 0L
    private var closed = false

    init {
        require(Regex("^[0-9a-f]{64}$").matches(expectedSha256)) { "bad hash" }
        out.setLength(0)
        out.write(context.header())
    }

    fun write(bytes: ByteArray, offset: Int = 0, length: Int = bytes.size) {
        check(!closed) { "closed" }
        if (received + length > context.plainLength) throw MismatchException("longer than expected")
        var position = offset
        var left = length
        while (left > 0) {
            val take = minOf(left, buffer.size - filled)
            System.arraycopy(bytes, position, buffer, filled, take)
            filled += take
            position += take
            left -= take
            if (filled == buffer.size && chunk < context.chunkCount - 1) seal()
        }
        digest.update(bytes, offset, length)
        received += length
    }

    private fun seal() {
        val nonce = ByteArray(ChunkContext.NONCE).also(random::nextBytes)
        val cipher = Cipher.getInstance(TRANSFORMATION)
        cipher.init(Cipher.ENCRYPT_MODE, key, GCMParameterSpec(ChunkContext.TAG * 8, nonce))
        cipher.updateAAD(context.aad(chunk))
        val sealed = cipher.doFinal(buffer, 0, filled)
        out.seek(context.recordOffset(chunk))
        out.write(nonce)
        out.write(sealed)
        buffer.fill(0, 0, filled)
        filled = 0
        chunk++
    }

    /** Seals the last chunk, checks the length and hash, then publishes the file. */
    fun finish() {
        check(!closed) { "closed" }
        try {
            if (received != context.plainLength) throw MismatchException("shorter than expected")
            seal()
            val actual = digest.digest().joinToString("") { "%02x".format(it) }
            if (!MessageDigest.isEqual(actual.toByteArray(), expectedSha256.toByteArray())) {
                throw MismatchException("hash mismatch")
            }
            out.fd.sync()
            out.close()
            closed = true
            if (!part.renameTo(target)) throw java.io.IOException("rename failed")
        } catch (error: Exception) {
            abort()
            throw error
        }
    }

    fun abort() {
        if (!closed) {
            closed = true
            runCatching { out.close() }
        }
        buffer.fill(0)
        part.delete()
    }

    companion object {
        const val TRANSFORMATION = "AES/GCM/NoPadding"
    }
}

/** Random-access, authenticated reads of one sealed file. Not thread-safe. */
class ChunkReader(private val key: SecretKey, val context: ChunkContext, file: File) : AutoCloseable {
    private val input = RandomAccessFile(file, "r")
    private var cachedChunk = -1
    private var cached = ByteArray(0)

    init {
        try {
            if (input.length() != context.fileLength()) throw TamperedException("unexpected length")
            val header = ByteArray(ChunkContext.HEADER)
            input.readFully(header)
            if (!header.contentEquals(context.header())) throw TamperedException("unexpected header")
        } catch (error: Exception) {
            input.close()
            throw if (error is TamperedException) error else TamperedException("unreadable")
        }
    }

    /** The plaintext of [chunk], authenticated; throws [TamperedException] otherwise. */
    fun chunk(chunk: Int): ByteArray {
        if (chunk == cachedChunk) return cached
        if (chunk < 0 || chunk >= context.chunkCount) throw TamperedException("chunk out of range")
        val size = context.plainSizeOf(chunk)
        val record = ByteArray(ChunkContext.NONCE + size + ChunkContext.TAG)
        input.seek(context.recordOffset(chunk))
        input.readFully(record)
        val cipher = Cipher.getInstance(ChunkWriter.TRANSFORMATION)
        cipher.init(
            Cipher.DECRYPT_MODE,
            key,
            GCMParameterSpec(ChunkContext.TAG * 8, record, 0, ChunkContext.NONCE),
        )
        cipher.updateAAD(context.aad(chunk))
        val plain = try {
            cipher.doFinal(record, ChunkContext.NONCE, record.size - ChunkContext.NONCE)
        } catch (error: AEADBadTagException) {
            throw TamperedException("authentication failed")
        }
        cached.fill(0)
        cachedChunk = chunk
        cached = plain
        return plain
    }

    /** Copies up to [length] plaintext bytes at [position] into [target]; -1 at the end. */
    fun read(position: Long, target: ByteArray, offset: Int, length: Int): Int {
        if (position >= context.plainLength) return -1
        val chunkIndex = (position / context.chunkSize).toInt()
        val within = (position - chunkIndex.toLong() * context.chunkSize).toInt()
        val plain = chunk(chunkIndex)
        val take = minOf(length, plain.size - within)
        System.arraycopy(plain, within, target, offset, take)
        return take
    }

    /** The whole file, for viewers that need it in memory (photos, PDFs, SVG). */
    fun readAll(maxBytes: Long): ByteArray {
        if (context.plainLength > maxBytes) throw TamperedException("too large to open in memory")
        val all = ByteArray(context.plainLength.toInt())
        var position = 0L
        while (position < context.plainLength) {
            val read = read(position, all, position.toInt(), all.size - position.toInt())
            if (read <= 0) break
            position += read
        }
        return all
    }

    override fun close() {
        cached.fill(0)
        input.close()
    }
}
