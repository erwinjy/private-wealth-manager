package cn.local.privatewealth.companion

import androidx.test.ext.junit.runners.AndroidJUnit4
import androidx.test.platform.app.InstrumentationRegistry
import org.json.JSONObject
import org.junit.After
import org.junit.Assert.assertEquals
import org.junit.Assert.assertTrue
import org.junit.Before
import org.junit.Test
import org.junit.runner.RunWith
import java.io.File
import java.util.UUID
import java.util.concurrent.CountDownLatch
import java.util.concurrent.Executors
import java.util.concurrent.TimeUnit

@RunWith(AndroidJUnit4::class)
class OfflineQueueInstrumentedTest {
    private lateinit var directory: File
    private lateinit var queue: OfflineQueue

    @Before
    fun setUp() {
        val context = InstrumentationRegistry.getInstrumentation().targetContext
        directory = File(context.cacheDir, "offline-queue-${UUID.randomUUID()}")
        queue = OfflineQueue(directory)
    }

    @After
    fun tearDown() {
        directory.deleteRecursively()
    }

    private fun record(id: String) = JSONObject().put("client_event_id", id)

    private fun ids(lines: List<String>) =
        lines.map { JSONObject(it).getString("client_event_id") }

    @Test
    fun drains201RecordsAcrossThreeAcknowledgedBatches() {
        repeat(201) { queue.append(record("event-$it")) }
        val first = queue.peek(100)
        assertEquals(100, first.size)
        queue.acknowledge(ids(first).toSet())
        val second = queue.peek(100)
        assertEquals(100, second.size)
        queue.acknowledge(ids(second).toSet())
        val third = queue.peek(100)
        assertEquals(listOf("event-200"), ids(third))
        queue.acknowledge(ids(third).toSet())
        assertTrue(queue.peek(100).isEmpty())
    }

    @Test
    fun drains101RecordsAcrossTwoSuccessfulBatches() {
        repeat(101) { queue.append(record("event-$it")) }
        val batchSizes = mutableListOf<Int>()
        val drain = QueueDrain(queue, uploader = { lines ->
            batchSizes.add(lines.size)
            true
        })

        assertTrue(drain.drain())
        assertEquals(listOf(100, 1), batchSizes)
        assertTrue(queue.peek(100).isEmpty())
    }

    @Test
    fun appendBetweenPeekAndAckIsNeverLost() {
        repeat(101) { queue.append(record("before-$it")) }
        val inFlight = queue.peek(100)
        queue.append(record("arrived-during-upload"))
        queue.acknowledge(ids(inFlight).toSet())
        assertEquals(listOf("before-100", "arrived-during-upload"), ids(queue.peek(100)))
        assertTrue(File(directory, "offline-queue.jsonl").readBytes().last() == '\n'.code.toByte())
    }

    @Test
    fun concurrentAppendsRemainDistinctValidJsonLines() {
        val workers = 8
        val perWorker = 50
        val start = CountDownLatch(1)
        val done = CountDownLatch(workers)
        val executor = Executors.newFixedThreadPool(workers)
        repeat(workers) { worker ->
            executor.execute {
                start.await()
                repeat(perWorker) { queue.append(record("$worker-$it")) }
                done.countDown()
            }
        }
        start.countDown()
        assertTrue(done.await(30, TimeUnit.SECONDS))
        executor.shutdownNow()
        val all = ids(queue.peek(workers * perWorker))
        assertEquals(workers * perWorker, all.size)
        assertEquals(all.size, all.toSet().size)
    }

    @Test
    fun processRestartReplaysUnacknowledgedBatchAndPreservesRemainder() {
        repeat(101) { queue.append(record("restart-$it")) }
        val beforeCrash = ids(queue.peek(100))

        // A new instance over the same durable directory models process start.
        val afterRestart = OfflineQueue(directory)
        assertEquals(beforeCrash, ids(afterRestart.peek(100)))
        afterRestart.acknowledge(beforeCrash.toSet())

        val secondRestart = OfflineQueue(directory)
        assertEquals(listOf("restart-100"), ids(secondRestart.peek(100)))
    }

    @Test
    fun remoteSuccessThenCrashBeforeAckReplaysIdempotentlyWithoutLoss() {
        repeat(201) { queue.append(record("crash-$it")) }
        val acceptedIds = linkedSetOf<String>()
        var firstAttempt = true

        try {
            QueueDrain(queue, uploader = { lines ->
                acceptedIds.addAll(ids(lines))
                if (firstAttempt) {
                    firstAttempt = false
                    throw IllegalStateException("simulated process death after remote commit")
                }
                true
            }).drain()
        } catch (_: IllegalStateException) {
            // Process died before local acknowledge: the durable queue is intact.
        }

        assertEquals(201, ids(OfflineQueue(directory).peek(250)).size)
        val replayedBatches = mutableListOf<List<String>>()
        assertTrue(QueueDrain(OfflineQueue(directory), uploader = { lines ->
            val batchIds = ids(lines)
            replayedBatches.add(batchIds)
            acceptedIds.addAll(batchIds) // server-side client_event_id dedup
            true
        }).drain())

        assertEquals(listOf(100, 100, 1), replayedBatches.map { it.size })
        assertEquals(201, acceptedIds.size)
        assertTrue(OfflineQueue(directory).peek(100).isEmpty())
    }
}
