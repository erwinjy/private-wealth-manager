package cn.local.privatewealth.companion

/**
 * Deterministic queue drain boundary.
 *
 * A batch is acknowledged only after the uploader reports success.  If the
 * process dies after the remote side accepts a batch but before acknowledge,
 * the same client_event_id values are replayed and the server can apply its
 * idempotency contract.
 */
class QueueDrain(
    private val queue: OfflineQueue,
    private val batchSize: Int = 100,
    private val uploader: (List<String>) -> Boolean,
    private val acknowledger: (List<String>) -> Unit = { lines ->
        queue.acknowledge(lines.map { org.json.JSONObject(it).getString("client_event_id") }.toSet())
    },
) {
    fun drain(): Boolean {
        require(batchSize > 0) { "batchSize must be positive" }
        while (true) {
            val lines = queue.peek(batchSize)
            if (lines.isEmpty()) return true
            if (!uploader(lines)) return false
            acknowledger(lines)
        }
    }
}
