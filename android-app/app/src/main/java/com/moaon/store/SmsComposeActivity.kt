package com.moaon.store

import android.os.Bundle
import androidx.appcompat.app.AppCompatActivity

/** 알림에서 눌렀을 때 문자 앱 작성창을 열고 바로 닫힌다. */
class SmsComposeActivity : AppCompatActivity() {
    override fun onCreate(savedInstanceState: Bundle?) {
        super.onCreate(savedInstanceState)
        val phone = intent.getStringExtra("phone").orEmpty()
        val body = intent.getStringExtra("body").orEmpty()
        val subId = intent.getIntExtra("subId", -1)
        if (phone.isNotBlank()) {
            SmsSender.openComposer(this, phone, body, subId)
        }
        finish()
    }
}
