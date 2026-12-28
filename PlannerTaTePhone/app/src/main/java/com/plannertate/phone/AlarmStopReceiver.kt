package com.plannertate.phone

import android.content.BroadcastReceiver
import android.content.Context
import android.content.Intent
import androidx.core.app.NotificationManagerCompat

/** «Стоп» из уведомления: замолчать и убрать уведомление. */
class AlarmStopReceiver : BroadcastReceiver() {
    override fun onReceive(ctx: Context, intent: Intent) {
        AlarmSound.stop()
        val nid = intent.getIntExtra("nid", 0)
        if (nid != 0) NotificationManagerCompat.from(ctx).cancel(nid)
    }
}
