package com.moaon.store

import android.Manifest
import android.app.Activity
import android.content.Context
import android.content.Intent
import android.content.pm.PackageManager
import android.net.Uri
import android.telephony.SmsManager
import android.widget.Toast
import androidx.core.content.ContextCompat

/**
 * 문자 발송 분기.
 * - 기본: ACTION_SENDTO 로 문자 앱 작성창만 연다. (자동 발송 아님, Play 정책 안전)
 * - 직접 발송: SEND_SMS 권한 + 사용자가 '직접 문자 발송'을 켠 경우에만. (Play 정책 위험)
 */
object SmsSender {

    fun openComposer(activity: Activity, phone: String, body: String, subId: Int): Boolean {
        val normalized = phone.filter { it.isDigit() || it == '+' }
        if (normalized.isBlank()) return false
        return try {
            val intent = Intent(Intent.ACTION_SENDTO, Uri.parse("smsto:$normalized")).apply {
                putExtra("sms_body", body)
                if (subId >= 0) {
                    // 일부 제조사(갤럭시 포함)가 작성창에서 회선을 고를 때 참고하는 값.
                    // 표준 API 가 아니므로 OS 회선 선택창이 뜰 수 있다.
                    putExtra("subscription", subId)
                    putExtra("subscription_id", subId)
                }
                addFlags(Intent.FLAG_ACTIVITY_NEW_TASK)
            }
            activity.startActivity(intent)
            true
        } catch (e: Exception) {
            Toast.makeText(activity, "문자 앱을 열 수 없습니다.", Toast.LENGTH_LONG).show()
            false
        }
    }

    fun canSendDirect(context: Context): Boolean =
        ContextCompat.checkSelfPermission(context, Manifest.permission.SEND_SMS) == PackageManager.PERMISSION_GRANTED

    fun sendDirect(context: Context, phone: String, body: String, subId: Int): Boolean {
        if (!canSendDirect(context)) return false
        val normalized = phone.filter { it.isDigit() || it == '+' }
        if (normalized.isBlank()) return false
        return try {
            val smsManager = if (subId >= 0) {
                SmsManager.getSmsManagerForSubscriptionId(subId)
            } else {
                SmsManager.getDefault()
            }
            smsManager.sendTextMessage(normalized, null, body, null, null)
            true
        } catch (e: Exception) {
            false
        }
    }
}
