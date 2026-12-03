package com.moaon.store

import android.content.BroadcastReceiver
import android.content.Context
import android.content.Intent

/** 알림 액션에서 문자 작성창을 여는 보조 리시버. */
class AfterCallReceiver : BroadcastReceiver() {
    override fun onReceive(context: Context, intent: Intent) {
        val compose = Intent(context, SmsComposeActivity::class.java).apply {
            putExtra("phone", intent.getStringExtra("phone"))
            putExtra("body", intent.getStringExtra("body"))
            putExtra("subId", intent.getIntExtra("subId", -1))
            addFlags(Intent.FLAG_ACTIVITY_NEW_TASK)
        }
        try {
            context.startActivity(compose)
        } catch (_: Exception) {
        }
    }
}
