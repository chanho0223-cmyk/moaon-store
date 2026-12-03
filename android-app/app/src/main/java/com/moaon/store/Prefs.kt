package com.moaon.store

import android.content.Context

/** 앱 설정 저장소. 기기 토큰은 서버에서 발급한 1회성 비밀값이다. */
class Prefs(context: Context) {
    private val sp = context.applicationContext.getSharedPreferences("moaon", Context.MODE_PRIVATE)

    var serverUrl: String
        get() = sp.getString("server_url", BuildConfig.MOAON_BASE_URL).orEmpty().trimEnd('/')
        set(value) = sp.edit().putString("server_url", value.trim().trimEnd('/')).apply()

    var deviceToken: String
        get() = sp.getString("device_token", "").orEmpty()
        set(value) = sp.edit().putString("device_token", value.trim()).apply()

    var simSubId: Int
        get() = sp.getInt("sim_sub_id", -1)
        set(value) = sp.edit().putInt("sim_sub_id", value).apply()

    var monitoring: Boolean
        get() = sp.getBoolean("monitoring", false)
        set(value) = sp.edit().putBoolean("monitoring", value).apply()

    var allowDirectSms: Boolean
        get() = sp.getBoolean("allow_direct_sms", false)
        set(value) = sp.edit().putBoolean("allow_direct_sms", value).apply()

    val configured: Boolean
        get() = serverUrl.isNotBlank() && deviceToken.isNotBlank()
}
