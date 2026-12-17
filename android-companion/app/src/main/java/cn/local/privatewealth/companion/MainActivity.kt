package cn.local.privatewealth.companion

import android.app.Activity
import android.content.Intent
import android.os.Bundle
import android.provider.Settings
import android.widget.*

class MainActivity:Activity() {
    override fun onCreate(state:Bundle?) {
        super.onCreate(state);val store=PairingStore(this)
        val layout=LinearLayout(this);layout.orientation=LinearLayout.VERTICAL;layout.setPadding(40,50,40,40)
        val title=TextView(this);title.text="财富采集助手";title.textSize=26f;layout.addView(title)
        val note=TextView(this);note.text="在 Windows 端打开“手机传图”，复制二维码下方链接并粘贴。通知仅保存在本机离线队列，并在同一 Wi-Fi 下同步。";layout.addView(note)
        val link=EditText(this);link.hint="http://电脑地址:端口/#配对令牌";layout.addView(link)
        val status=TextView(this);status.text=if(store.paired())"已安全配对" else "尚未配对";layout.addView(status)
        val save=Button(this);save.text="保存配对";save.setOnClickListener{try{store.save(link.text.toString());status.text="已安全配对"}catch(_:Exception){status.text="链接无效，请从 Windows 端重新复制"}};layout.addView(save)
        val access=Button(this);access.text="开启通知读取权限";access.setOnClickListener{startActivity(Intent(Settings.ACTION_NOTIFICATION_LISTENER_SETTINGS))};layout.addView(access)
        setContentView(layout)
    }
}
