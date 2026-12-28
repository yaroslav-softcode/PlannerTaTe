package com.plannertate.phone

import android.content.BroadcastReceiver
import android.content.Context
import android.content.Intent

/** После перезагрузки телефона будильники живут только в памяти — их нужно поставить заново. */
class BootReceiver : BroadcastReceiver() {
    override fun onReceive(ctx: Context, intent: Intent) {
        val a = intent.action ?: return
        if (a == Intent.ACTION_BOOT_COMPLETED || a == "android.intent.action.QUICKBOOT_POWERON") {
            try { Alarms.reschedule(ctx, Store(ctx)) } catch (e: Exception) { }
            // будильники (и вызовы автосинхронизации) живут только в памяти — ставим заново
            try { AutoSync.schedule(ctx) } catch (e: Exception) { }
        }
    }
}
