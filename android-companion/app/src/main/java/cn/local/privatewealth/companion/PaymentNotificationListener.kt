package cn.local.privatewealth.companion

import android.service.notification.NotificationListenerService
import android.service.notification.StatusBarNotification
import androidx.work.*
import org.json.JSONObject
import java.security.MessageDigest
import java.time.OffsetDateTime

class PaymentNotificationListener : NotificationListenerService() {
    private val providers=mapOf("com.eg.android.AlipayGphone" to "ALIPAY_NOTIFICATION","com.tencent.mm" to "WECHAT_NOTIFICATION")
    override fun onNotificationPosted(sbn: StatusBarNotification) {
        val provider=providers[sbn.packageName] ?: if (sbn.packageName.contains("bank",true)) "BANK_NOTIFICATION" else return
        val extras=sbn.notification.extras
        val text=listOf(extras.getCharSequence("android.title"),extras.getCharSequence("android.text"),extras.getCharSequence("android.bigText")).filterNotNull().joinToString("\n").take(100000)
        if (text.isBlank()) return
        val id=MessageDigest.getInstance("SHA-256").digest("${sbn.packageName}|${sbn.key}|${sbn.postTime}|$text".toByteArray()).joinToString(""){"%02x".format(it)}
        val payload=JSONObject().put("scope","personal").put("provider",provider).put("message_id",id)
            .put("text",text).put("received_at",OffsetDateTime.now().toString())
        OfflineQueue(filesDir).append(JSONObject().put("client_event_id",id).put("payload",payload))
        WorkManager.getInstance(this).enqueueUniqueWork("wealth-sync",ExistingWorkPolicy.APPEND_OR_REPLACE,
            OneTimeWorkRequestBuilder<SyncWorker>().setConstraints(Constraints.Builder().setRequiredNetworkType(NetworkType.UNMETERED).build()).build())
    }
}
