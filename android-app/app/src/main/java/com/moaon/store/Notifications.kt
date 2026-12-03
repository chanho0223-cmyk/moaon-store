package com.moaon.store

import android.app.Notification
import android.app.NotificationChannel
import android.app.NotificationManager
import android.app.PendingIntent
import android.content.Context
import android.content.Intent
import android.os.Build
import androidx.core.app.NotificationCompat

object Notifications {
    const val CHANNEL_MONITOR = "moaon_monitor"
    const val CHANNEL_AFTER = "moaon_after_call"
    const val ID_MONITOR = 1001
    const val ID_AFTER = 1002

    fun ensureChannels(context: Context) {
        if (Build.VERSION.SDK_INT < Build.VERSION_CODES.O) return
        val manager = context.getSystemService(NotificationManager::class.java) ?: return
        manager.createNotificationChannel(
            NotificationChannel(CHANNEL_MONITOR, "통화 감지", NotificationManager.IMPORTANCE_LOW).apply {
                description = "통화 종료를 감지해 통화 후 안내를 준비합니다."
                setShowBadge(false)
            }
        )
        manager.createNotificationChannel(
            NotificationChannel(CHANNEL_AFTER, "통화 후 안내", NotificationManager.IMPORTANCE_HIGH).apply {
                description = "통화 후 안내 문자 작성창을 열 수 있습니다."
            }
        )
    }

    fun monitorNotification(context: Context): Notification {
        ensureChannels(context)
        val openApp = PendingIntent.getActivity(
            context, 10, Intent(context, MainActivity::class.java),
            PendingIntent.FLAG_IMMUTABLE or PendingIntent.FLAG_UPDATE_CURRENT
        )
        return NotificationCompat.Builder(context, CHANNEL_MONITOR)
            .setSmallIcon(android.R.drawable.ic_menu_call)
            .setContentTitle("모아온 통화 감지 중")
            .setContentText("통화가 끝나면 매장 안내를 준비합니다.")
            .setOngoing(true)
            .setPriority(NotificationCompat.PRIORITY_LOW)
            .setContentIntent(openApp)
            .build()
    }

    fun afterCall(context: Context, phone: String, body: String, subId: Int) {
        ensureChannels(context)
        val intent = Intent(context, SmsComposeActivity::class.java).apply {
            putExtra("phone", phone)
            putExtra("body", body)
            putExtra("subId", subId)
            addFlags(Intent.FLAG_ACTIVITY_NEW_TASK or Intent.FLAG_ACTIVITY_CLEAR_TOP)
        }
        val pending = PendingIntent.getActivity(
            context, phone.hashCode(), intent,
            PendingIntent.FLAG_IMMUTABLE or PendingIntent.FLAG_UPDATE_CURRENT
        )
        val notification = NotificationCompat.Builder(context, CHANNEL_AFTER)
            .setSmallIcon(android.R.drawable.ic_dialog_email)
            .setContentTitle("통화 후 안내를 보낼까요?")
            .setContentText(body.take(80))
            .setStyle(NotificationCompat.BigTextStyle().bigText(body))
            .setPriority(NotificationCompat.PRIORITY_HIGH)
            .setAutoCancel(true)
            .setContentIntent(pending)
            .addAction(0, "문자 앱 열기", pending)
            .build()
        val manager = context.getSystemService(NotificationManager::class.java)
        manager?.notify(ID_AFTER, notification)
    }
}
