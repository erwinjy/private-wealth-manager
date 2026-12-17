package cn.local.privatewealth.companion

import android.content.Context
import androidx.work.Worker
import androidx.work.WorkerParameters
import org.json.JSONArray
import org.json.JSONObject
import java.net.HttpURLConnection
import java.net.URL
import java.util.UUID

class SyncWorker(context: Context, params: WorkerParameters): Worker(context,params) {
    override fun doWork(): Result {
        val prefs=PairingStore(applicationContext)
        val endpoint=prefs.get("endpoint") ?: return Result.retry()
        val token=prefs.get("token") ?: return Result.retry()
        val queue=OfflineQueue(applicationContext.filesDir)
        return try {
            val uploader: (List<String>) -> Boolean = { lines ->
                val events=JSONArray();lines.forEach{events.put(JSONObject(it))}
                val body=JSONObject().put("device_id",prefs.get("device_id") ?: UUID.randomUUID().toString()).put("events",events).toString().toByteArray()
                val connection=URL(endpoint.trimEnd('/')+"/api/events").openConnection() as HttpURLConnection
                try {
                    connection.requestMethod="POST";connection.doOutput=true;connection.setRequestProperty("Content-Type","application/json");connection.setRequestProperty("X-Upload-Token",token);connection.outputStream.use{it.write(body)}
                    if(connection.responseCode!=200) false else true
                } finally {
                    connection.disconnect()
                }
            }
            val drained=QueueDrain(queue, uploader=uploader, acknowledger={ lines ->
                val acknowledged=lines.map{JSONObject(it).getString("client_event_id")}.toSet()
                queue.acknowledge(acknowledged)
            }).drain()
            if(drained) Result.success() else Result.retry()
        } catch (_:Exception){Result.retry()}
    }
}
