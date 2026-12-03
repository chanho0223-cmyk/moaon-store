package com.moaon.store

import android.content.Context
import org.json.JSONObject
import java.io.BufferedReader
import java.net.HttpURLConnection
import java.net.URL

/** 서버 기기 API 호출. 통화 내용·녹음은 전송하지 않고 통화 사실만 보낸다. */
object DeviceApi {
    data class Result(val ok: Boolean, val json: JSONObject?, val error: String?)

    fun postCall(
        context: Context,
        prefs: Prefs,
        phone: String,
        direction: String,
        durationSec: Int,
        occurredAt: String,
        dedupeSuffix: String
    ): Result {
        val base = prefs.serverUrl
        val token = prefs.deviceToken
        if (base.isBlank() || token.isBlank()) {
            return Result(false, null, "서버 주소 또는 기기 토큰이 없습니다.")
        }
        var connection: HttpURLConnection? = null
        return try {
            val url = URL("$base/api/v1/call-events")
            connection = (url.openConnection() as HttpURLConnection).apply {
                requestMethod = "POST"
                connectTimeout = 8000
                readTimeout = 8000
                doOutput = true
                useCaches = false
                setRequestProperty("Content-Type", "application/json; charset=utf-8")
                setRequestProperty("Authorization", "Bearer $token")
            }
            val payload = JSONObject().apply {
                put("phone", phone)
                put("direction", direction)
                put("duration", durationSec)
                put("occurred_at", occurredAt)
                put("source", "android")
                put("dedupe_suffix", dedupeSuffix)
            }
            connection.outputStream.use { it.write(payload.toString().toByteArray(Charsets.UTF_8)) }
            val code = connection.responseCode
            val stream = if (code in 200..299) connection.inputStream else connection.errorStream
            val text = stream?.bufferedReader()?.use { it.readText() }.orEmpty()
            val json = if (text.isBlank()) null else runCatching { JSONObject(text) }.getOrNull()
            if (code in 200..299) Result(true, json, null)
            else Result(false, json, "HTTP $code ${json?.optString("message").orEmpty()}")
        } catch (e: Exception) {
            Result(false, null, e.message ?: e.javaClass.simpleName)
        } finally {
            connection?.disconnect()
        }
    }
}
