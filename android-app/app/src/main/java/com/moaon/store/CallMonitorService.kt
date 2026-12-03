package com.moaon.store

import android.Manifest
import android.app.Service
import android.content.Intent
import android.content.pm.PackageManager
import android.content.pm.ServiceInfo
import android.os.Build
import android.os.Handler
import android.os.IBinder
import android.os.Looper
import android.telephony.PhoneStateListener
import android.telephony.TelephonyCallback
import android.telephony.TelephonyManager
import androidx.core.app.ServiceCompat
import androidx.core.content.ContextCompat
import java.text.SimpleDateFormat
import java.util.Date
import java.util.Locale

/**
 * 통화 상태를 감지해 서버에 '통화 사실'만 보낸다.
 * 통화 내용·녹음·주소록은 보내지 않는다. 상대 번호는 CallLog(권한 허용 시)에서 확인한다.
 */
class CallMonitorService : Service() {

    private lateinit var prefs: Prefs
    private var telephonyManager: TelephonyManager? = null
    private var telephonyCallback: TelephonyCallback? = null
    private var phoneStateListener: PhoneStateListener? = null
    private val handler = Handler(Looper.getMainLooper())

    private var callStartAt = 0L
    private var ringing = false
    private var lastNumber = ""

    override fun onCreate() {
        super.onCreate()
        prefs = Prefs(this)
        Notifications.ensureChannels(this)
        val notification = Notifications.monitorNotification(this)
        if (Build.VERSION.SDK_INT >= 34) {
            ServiceCompat.startForeground(
                this, Notifications.ID_MONITOR, notification,
                ServiceInfo.FOREGROUND_SERVICE_TYPE_SPECIAL_USE
            )
        } else {
            startForeground(Notifications.ID_MONITOR, notification)
        }
        if (ContextCompat.checkSelfPermission(this, Manifest.permission.READ_PHONE_STATE)
            != PackageManager.PERMISSION_GRANTED
        ) {
            stopSelf()
            return
        }
        telephonyManager = getSystemService(TelephonyManager::class.java)
        register()
    }

    private fun register() {
        val tm = telephonyManager ?: return
        if (Build.VERSION.SDK_INT >= Build.VERSION_CODES.S) {
            val callback = object : TelephonyCallback(), TelephonyCallback.CallStateListener {
                override fun onCallStateChanged(state: Int) {
                    handleState(state, null)
                }
            }
            telephonyCallback = callback
            try {
                tm.registerTelephonyCallback(ContextCompat.getMainExecutor(this), callback)
            } catch (e: SecurityException) {
                stopSelf()
            }
        } else {
            @Suppress("DEPRECATION")
            val listener = object : PhoneStateListener() {
                @Deprecated("Deprecated in Java")
                override fun onCallStateChanged(state: Int, phoneNumber: String?) {
                    handleState(state, phoneNumber)
                }
            }
            phoneStateListener = listener
            @Suppress("DEPRECATION")
            tm.listen(listener, PhoneStateListener.LISTEN_CALL_STATE)
        }
    }

    private fun handleState(state: Int, number: String?) {
        when (state) {
            TelephonyManager.CALL_STATE_RINGING -> {
                ringing = true
                if (!number.isNullOrBlank()) lastNumber = number
            }
            TelephonyManager.CALL_STATE_OFFHOOK -> {
                if (callStartAt == 0L) callStartAt = System.currentTimeMillis()
                if (!number.isNullOrBlank()) lastNumber = number
            }
            TelephonyManager.CALL_STATE_IDLE -> {
                val ended = callStartAt > 0L || ringing
                if (!ended) return
                val fallbackDuration = if (callStartAt > 0L) {
                    ((System.currentTimeMillis() - callStartAt) / 1000L).toInt().coerceAtLeast(0)
                } else 0
                val log = CallLogReader.lastCall(this)
                val phone = log?.number ?: lastNumber
                val direction = log?.direction ?: if (ringing) "incoming" else "outgoing"
                val duration = log?.durationSec ?: fallbackDuration
                callStartAt = 0L
                ringing = false
                lastNumber = ""
                if (phone.isBlank()) return
                dispatch(phone, direction, duration)
            }
        }
    }

    private fun dispatch(phone: String, direction: String, duration: Int) {
        val occurredAt = SimpleDateFormat("yyyy-MM-dd HH:mm:ss", Locale.KOREA).format(Date())
        val suffix = System.currentTimeMillis().toString()
        Thread {
            val result = DeviceApi.postCall(this, prefs, phone, direction, duration, occurredAt, suffix)
            if (!result.ok) return@Thread
            val json = result.json ?: return@Thread
            val uriComposer = json.optString("composer_uri", "")
            val body = json.optString("body", "")
            val delay = json.optInt("delay_seconds", 0).coerceIn(0, 600)
            if (uriComposer.isNotBlank() && body.isNotBlank()) {
                handler.postDelayed({
                    Notifications.afterCall(this, phone, body, prefs.simSubId)
                }, delay * 1000L)
            }
        }.start()
    }

    override fun onStartCommand(intent: Intent?, flags: Int, startId: Int): Int {
        if (intent?.action == ACTION_STOP) {
            stopSelf()
            return START_NOT_STICKY
        }
        return START_STICKY
    }

    override fun onDestroy() {
        try {
            val tm = telephonyManager
            if (Build.VERSION.SDK_INT >= Build.VERSION_CODES.S) {
                telephonyCallback?.let { tm?.unregisterTelephonyCallback(it) }
            } else {
                @Suppress("DEPRECATION")
                phoneStateListener?.let { tm?.listen(it, PhoneStateListener.LISTEN_NONE) }
            }
        } catch (_: Exception) {
        }
        super.onDestroy()
    }

    override fun onBind(intent: Intent?): IBinder? = null

    companion object {
        const val ACTION_STOP = "com.moaon.store.STOP_MONITOR"
    }
}
