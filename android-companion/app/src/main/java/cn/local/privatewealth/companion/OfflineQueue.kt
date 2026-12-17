package cn.local.privatewealth.companion

import org.json.JSONObject
import java.io.File
import java.io.FileOutputStream
import java.nio.channels.FileChannel
import java.nio.file.AtomicMoveNotSupportedException
import java.nio.file.Files
import java.nio.file.StandardCopyOption
import java.util.concurrent.ConcurrentHashMap
import java.util.concurrent.locks.ReentrantLock
import kotlin.concurrent.withLock

/** Durable JSONL queue with locked append and atomic acknowledgement. */
class OfflineQueue(private val directory: File) {
    private val queue = File(directory, "offline-queue.jsonl")
    private val lock = File(directory, "offline-queue.lock")
    private val processLock = processLocks.computeIfAbsent(lock.canonicalPath) { ReentrantLock() }

    companion object {
        /** FileChannel rejects overlapping locks in one JVM instead of waiting. */
        private val processLocks = ConcurrentHashMap<String, ReentrantLock>()
    }

    private fun <T> locked(block: () -> T): T = processLock.withLock {
        directory.mkdirs()
        FileOutputStream(lock, true).channel.use { channel ->
            channel.lock().use { block() }
        }
    }

    fun append(record: JSONObject) = locked {
        val bytes = (record.toString() + "\n").toByteArray(Charsets.UTF_8)
        FileOutputStream(queue, true).use { stream ->
            stream.write(bytes)
            stream.flush()
            stream.fd.sync()
        }
    }

    fun peek(limit: Int): List<String> = locked {
        if (!queue.exists()) return@locked emptyList()
        queue.bufferedReader(Charsets.UTF_8).useLines { lines ->
            lines.filter { it.isNotBlank() }.take(limit).map { line ->
                JSONObject(line) // fail closed if an old/corrupt record is encountered
                line
            }.toList()
        }
    }

    fun acknowledge(clientEventIds: Set<String>) = locked {
        if (!queue.exists() || clientEventIds.isEmpty()) return@locked
        val remaining = queue.bufferedReader(Charsets.UTF_8).useLines { lines ->
            lines.filter { it.isNotBlank() }.filter { line ->
                JSONObject(line).getString("client_event_id") !in clientEventIds
            }.toList()
        }
        val temp = File(directory, "offline-queue.${System.nanoTime()}.tmp")
        FileOutputStream(temp).use { stream ->
            remaining.forEach { stream.write((it + "\n").toByteArray(Charsets.UTF_8)) }
            stream.flush()
            stream.fd.sync()
        }
        try {
            Files.move(temp.toPath(), queue.toPath(), StandardCopyOption.ATOMIC_MOVE,
                StandardCopyOption.REPLACE_EXISTING)
        } catch (_: AtomicMoveNotSupportedException) {
            Files.move(temp.toPath(), queue.toPath(), StandardCopyOption.REPLACE_EXISTING)
        }
    }
}
