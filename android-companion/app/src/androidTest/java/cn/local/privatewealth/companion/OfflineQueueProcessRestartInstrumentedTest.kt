package cn.local.privatewealth.companion

import androidx.test.ext.junit.runners.AndroidJUnit4
import androidx.test.platform.app.InstrumentationRegistry
import org.json.JSONObject
import org.junit.Assert.assertEquals
import org.junit.Assert.assertTrue
import org.junit.FixMethodOrder
import org.junit.Test
import org.junit.runner.RunWith
import org.junit.runners.MethodSorters
import java.io.File

/**
 * Two-phase test also invoked separately by the S00 host runner with an ADB
 * force-stop between phases, proving recovery in a newly started app process.
 */
@RunWith(AndroidJUnit4::class)
@FixMethodOrder(MethodSorters.NAME_ASCENDING)
class OfflineQueueProcessRestartInstrumentedTest {
    private fun directory(): File {
        val context = InstrumentationRegistry.getInstrumentation().targetContext
        return File(context.filesDir, "s00-process-restart")
    }

    private fun ids(lines: List<String>) =
        lines.map { JSONObject(it).getString("client_event_id") }

    @Test
    fun phase1PrepareDurableQueueBeforeHostKill() {
        val directory = directory()
        directory.deleteRecursively()
        val queue = OfflineQueue(directory)
        repeat(101) {
            queue.append(JSONObject().put("client_event_id", "process-restart-$it"))
        }
        assertEquals(100, queue.peek(100).size)
        assertEquals(101, queue.peek(200).size)
    }

    @Test
    fun phase2RecoverInNewProcessAndDrainExactlyOnce() {
        val directory = directory()
        val queue = OfflineQueue(directory)
        assertEquals(101, queue.peek(200).size)
        val uploaded = linkedSetOf<String>()
        val batchSizes = mutableListOf<Int>()
        assertTrue(QueueDrain(queue, uploader = { lines ->
            batchSizes.add(lines.size)
            uploaded.addAll(ids(lines))
            true
        }).drain())
        assertEquals(listOf(100, 1), batchSizes)
        assertEquals(101, uploaded.size)
        assertTrue(queue.peek(100).isEmpty())
        directory.deleteRecursively()
    }
}
