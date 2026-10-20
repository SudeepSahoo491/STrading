package com.strading.app.media

import android.os.StatFs
import android.util.Base64
import org.json.JSONArray
import org.json.JSONObject
import java.io.File
import java.io.IOException
import java.nio.charset.StandardCharsets
import java.security.MessageDigest
import java.security.SecureRandom
import java.util.UUID
import java.util.concurrent.ConcurrentHashMap
import javax.crypto.SecretKey
import javax.crypto.spec.SecretKeySpec

/**
 * The protected, app-private store of delivered purchases (owner decision D-099).
 *
 * - Location: a folder under `noBackupFilesDir` (never backed up; app backup is also off), never
 *   in shared storage, Downloads, the ordinary cache or a content URI; nothing is exported.
 * - One folder per account and licence; every file is in [ChunkFormat]'s authenticated chunks
 *   under a random per-item data key. The item's manifest (its files, their SHA-256 and the
 *   data key) is sealed by the Keystore key ([Sealer]) and bound to the account and licence.
 * - An item exists only once its manifest is written, after every file was received, verified
 *   against the server's SHA-256 and published: an interrupted delivery leaves a temporary folder
 *   that is never readable and is removed at the next start.
 * - A wrong account, an altered or truncated file, a missing key or a damaged manifest fail
 *   closed: nothing is returned, and the item is removed.
 * - The offline library (titles and types) is a separate sealed record per account.
 * - [purgeAll] (sign-out, ended session) deletes every item and the key itself.
 */
class SecureMediaStore(private val baseDir: File, private val sealer: Sealer) {
    private val root = File(baseDir, ROOT)
    private val writers = ConcurrentHashMap<String, Writer>()
    private val random = SecureRandom()

    class FileSpec(val index: Int, val mime: String, val size: Long, val sha256: String)

    class Item(val account: String, val licence: String, val key: SecretKey, val files: List<FileSpec>, val meta: JSONObject) {
        fun file(index: Int): FileSpec = files.firstOrNull { it.index == index } ?: throw TamperedException("no such file")
    }

    private class Writer(
        val account: String,
        val licence: String,
        val dir: File,
        val key: SecretKey,
        val keyBytes: ByteArray,
        val files: MutableList<FileSpec> = mutableListOf(),
        var current: ChunkWriter? = null,
        var currentSpec: FileSpec? = null,
    )

    init {
        root.mkdirs()
    }

    // ---- writing a delivery -------------------------------------------------------------

    /** Starts a delivery; returns a writer handle. Fails with [IOException] when storage is short. */
    fun begin(account: String, licence: String, totalBytes: Long): String {
        requireIds(account, licence)
        val free = StatFs(root.path).availableBytes
        if (free < totalBytes + totalBytes / 20 + RESERVE) throw NoSpaceException()
        val keyBytes = ByteArray(32).also(random::nextBytes)
        val id = UUID.randomUUID().toString()
        val dir = File(root, itemName(account, licence) + TEMP + id).apply { mkdirs() }
        writers[id] = Writer(account, licence, dir, SecretKeySpec(keyBytes, "AES"), keyBytes)
        return id
    }

    fun beginFile(id: String, index: Int, mime: String, size: Long, sha256: String) {
        val writer = writer(id)
        check(writer.current == null) { "a file is open" }
        require(writer.files.none { it.index == index }) { "file already written" }
        require(mime.length in 1..100) { "bad type" }
        val spec = FileSpec(index, mime, size, sha256)
        writer.current = ChunkWriter(
            writer.key,
            ChunkContext(writer.account, writer.licence, index, size),
            File(writer.dir, fileName(index)),
            sha256,
        )
        writer.currentSpec = spec
    }

    fun append(id: String, bytes: ByteArray) {
        val writer = writer(id)
        val current = writer.current ?: throw IllegalStateException("no open file")
        try {
            current.write(bytes)
        } catch (error: IOException) {
            current.abort()
            writer.current = null
            throw if (isNoSpace(error)) NoSpaceException() else error
        } catch (error: MismatchException) {
            writer.current = null
            current.abort()
            throw error
        }
    }

    /** Verifies the length and SHA-256 of the file just received and publishes it. */
    fun finishFile(id: String) {
        val writer = writer(id)
        val current = writer.current ?: throw IllegalStateException("no open file")
        val spec = writer.currentSpec!!
        writer.current = null
        writer.currentSpec = null
        try {
            current.finish()
        } catch (error: IOException) {
            throw if (isNoSpace(error)) NoSpaceException() else error
        }
        writer.files.add(spec)
    }

    /** Seals the manifest and makes the item visible, replacing an older copy atomically. */
    fun commit(id: String, meta: JSONObject) {
        val writer = writers.remove(id) ?: throw IllegalStateException("unknown writer")
        try {
            check(writer.current == null) { "a file is still open" }
            check(writer.files.isNotEmpty()) { "nothing received" }
            val manifest = JSONObject()
                .put("v", 1)
                .put("account", writer.account)
                .put("licence", writer.licence)
                .put("dek", Base64.encodeToString(writer.keyBytes, Base64.NO_WRAP))
                .put("files", JSONArray(writer.files.sortedBy { it.index }.map {
                    JSONObject().put("index", it.index).put("mime", it.mime).put("size", it.size).put("sha256", it.sha256)
                }))
                .put("meta", meta)
            val sealed = sealer.seal(manifest.toString().toByteArray(StandardCharsets.UTF_8), manifestAad(writer.account, writer.licence))
            File(writer.dir, MANIFEST).writeBytes(sealed)
            val target = File(root, itemName(writer.account, writer.licence))
            val old = File(root, target.name + OLD + UUID.randomUUID())
            if (target.exists() && !target.renameTo(old)) throw IOException("cannot replace")
            if (!writer.dir.renameTo(target)) throw IOException("cannot publish")
            old.deleteRecursively()
        } catch (error: Exception) {
            writer.dir.deleteRecursively()
            throw error
        } finally {
            writer.keyBytes.fill(0)
        }
    }

    fun abort(id: String) {
        val writer = writers.remove(id) ?: return
        writer.current?.abort()
        writer.keyBytes.fill(0)
        writer.dir.deleteRecursively()
    }

    // ---- reading ------------------------------------------------------------------------

    /** The complete, verified item, or null when it is absent; a damaged item is removed. */
    fun open(account: String, licence: String): Item? {
        requireIds(account, licence)
        val dir = File(root, itemName(account, licence))
        val manifestFile = File(dir, MANIFEST)
        if (!manifestFile.isFile) return null
        return try {
            val json = JSONObject(String(sealer.open(manifestFile.readBytes(), manifestAad(account, licence)), StandardCharsets.UTF_8))
            if (json.getInt("v") != 1 || json.getString("account") != account || json.getString("licence") != licence) {
                throw TamperedException("manifest bound elsewhere")
            }
            val files = json.getJSONArray("files").let { array ->
                (0 until array.length()).map { i ->
                    val f = array.getJSONObject(i)
                    FileSpec(f.getInt("index"), f.getString("mime"), f.getLong("size"), f.getString("sha256"))
                }
            }
            val key = SecretKeySpec(Base64.decode(json.getString("dek"), Base64.NO_WRAP), "AES")
            for (file in files) {
                if (!File(dir, fileName(file.index)).isFile) throw TamperedException("file missing")
            }
            Item(account, licence, key, files, json.getJSONObject("meta"))
        } catch (error: Exception) {
            dir.deleteRecursively() // fail closed: an unreadable item is never offered again
            null
        }
    }

    fun reader(item: Item, index: Int): ChunkReader {
        val spec = item.file(index)
        val file = File(File(root, itemName(item.account, item.licence)), fileName(index))
        return ChunkReader(item.key, ChunkContext(item.account, item.licence, index, spec.size), file)
    }

    /** The whole file in memory (photos, PDFs, SVG), authenticated chunk by chunk. */
    fun readAll(account: String, licence: String, index: Int): ByteArray {
        val item = open(account, licence) ?: throw TamperedException("not on this device")
        try {
            reader(item, index).use { return it.readAll(MAX_IN_MEMORY) }
        } catch (error: TamperedException) {
            delete(account, licence)
            throw error
        }
    }

    fun has(account: String, licence: String): Boolean = open(account, licence) != null

    fun delete(account: String, licence: String) {
        requireIds(account, licence)
        File(root, itemName(account, licence)).deleteRecursively()
    }

    /** Licences with a complete item for [account]. */
    fun licences(account: String, candidates: List<String>): List<String> =
        candidates.filter { has(account, it) }

    // ---- offline library ----------------------------------------------------------------

    fun saveLibrary(account: String, json: String) {
        requireIds(account, "library")
        val sealed = sealer.seal(json.toByteArray(StandardCharsets.UTF_8), libraryAad(account))
        val target = File(root, LIBRARY + hash(account))
        val part = File(root, target.name + ".part")
        part.writeBytes(sealed)
        if (!part.renameTo(target)) {
            part.delete()
            throw IOException("cannot save library")
        }
    }

    fun loadLibrary(account: String): String? {
        requireIds(account, "library")
        val file = File(root, LIBRARY + hash(account))
        if (!file.isFile) return null
        return try {
            String(sealer.open(file.readBytes(), libraryAad(account)), StandardCharsets.UTF_8)
        } catch (error: TamperedException) {
            file.delete()
            null
        }
    }

    // ---- housekeeping -------------------------------------------------------------------

    /** Removes interrupted deliveries and half-replaced items (never complete ones). */
    fun cleanupIncomplete() {
        root.listFiles()?.forEach { file ->
            if (file.isDirectory && (file.name.contains(TEMP) || file.name.contains(OLD))) file.deleteRecursively()
            if (file.isFile && file.name.endsWith(".part")) file.delete()
        }
    }

    /** Sign-out or an ended session: every item, the library and the key itself. */
    fun purgeAll() {
        writers.keys.toList().forEach(::abort)
        root.deleteRecursively()
        sealer.destroy()
        root.mkdirs()
    }

    // ---- helpers ------------------------------------------------------------------------

    private fun writer(id: String): Writer = writers[id] ?: throw IllegalStateException("unknown writer")

    private fun requireIds(account: String, licence: String) {
        require(ID.matches(account) && (ID.matches(licence) || licence == "library")) { "bad id" }
    }

    private fun isNoSpace(error: IOException): Boolean = error.message?.contains("ENOSPC") == true ||
        error.message?.contains("No space", ignoreCase = true) == true

    companion object {
        const val ROOT = "owned_media"
        const val MANIFEST = "item.manifest"
        const val LIBRARY = "library-"
        const val TEMP = ".tmp-"
        const val OLD = ".old-"
        const val RESERVE = 16L * 1024 * 1024
        const val MAX_IN_MEMORY = 64L * 1024 * 1024
        val ID = Regex("^[A-Za-z]{3,4}-[0-9A-Za-z]{12}$")

        fun fileName(index: Int) = "file-$index.enc"

        fun hash(value: String): String = MessageDigest.getInstance("SHA-256")
            .digest(value.toByteArray(StandardCharsets.UTF_8)).joinToString("") { "%02x".format(it) }.take(32)

        fun itemName(account: String, licence: String) = "item-" + hash("$account|$licence")

        fun manifestAad(account: String, licence: String) =
            "STRD|manifest|v1|$account|$licence".toByteArray(StandardCharsets.UTF_8)

        fun libraryAad(account: String) = "STRD|library|v1|$account".toByteArray(StandardCharsets.UTF_8)
    }
}

class NoSpaceException : IOException("not enough storage")
