package com.moaon.store

import android.Manifest
import android.content.Context
import android.content.pm.PackageManager
import android.telephony.SubscriptionManager
import androidx.core.content.ContextCompat
import org.json.JSONArray
import org.json.JSONObject

/** 듀얼 SIM 회선 목록. READ_PHONE_STATE 권한이 필요하다. */
object Sims {
    data class Info(val subId: Int, val slot: Int, val label: String, val carrier: String)

    fun list(context: Context): List<Info> {
        if (ContextCompat.checkSelfPermission(context, Manifest.permission.READ_PHONE_STATE)
            != PackageManager.PERMISSION_GRANTED
        ) {
            return emptyList()
        }
        return try {
            val manager = context.getSystemService(SubscriptionManager::class.java) ?: return emptyList()
            (manager.activeSubscriptionInfoList ?: emptyList()).map { info ->
                Info(
                    subId = info.subscriptionId,
                    slot = info.simSlotIndex,
                    label = info.displayName?.toString() ?: "SIM ${info.simSlotIndex + 1}",
                    carrier = info.carrierName?.toString() ?: ""
                )
            }
        } catch (e: SecurityException) {
            emptyList()
        }
    }

    fun json(context: Context): String {
        val array = JSONArray()
        list(context).forEach { sim ->
            array.put(JSONObject().apply {
                put("subId", sim.subId)
                put("slot", sim.slot)
                put("label", sim.label)
                put("carrier", sim.carrier)
            })
        }
        return array.toString()
    }
}
