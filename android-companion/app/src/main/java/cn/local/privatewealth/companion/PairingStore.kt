package cn.local.privatewealth.companion

import android.content.Context
import androidx.security.crypto.EncryptedSharedPreferences
import androidx.security.crypto.MasterKey
import java.util.UUID

class PairingStore(context:Context) {
    private val key=MasterKey.Builder(context).setKeyScheme(MasterKey.KeyScheme.AES256_GCM).build()
    private val prefs=EncryptedSharedPreferences.create(context,"pairing-secure",key,
        EncryptedSharedPreferences.PrefKeyEncryptionScheme.AES256_SIV,EncryptedSharedPreferences.PrefValueEncryptionScheme.AES256_GCM)
    fun save(link:String) {
        val uri=android.net.Uri.parse(link);require(uri.scheme=="http" && !uri.host.isNullOrBlank() && !uri.fragment.isNullOrBlank())
        prefs.edit().putString("endpoint","http://${uri.host}:${uri.port}").putString("token",uri.fragment)
            .putString("device_id",prefs.getString("device_id",null)?:UUID.randomUUID().toString()).apply()
    }
    fun get(name:String)=prefs.getString(name,null)
    fun paired()=get("endpoint")!=null && get("token")!=null
}
