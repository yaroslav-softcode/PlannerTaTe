package com.plannertate.phone

import android.app.PendingIntent
import android.content.BroadcastReceiver
import android.content.Context
import android.content.Intent
import androidx.core.app.NotificationCompat
import androidx.core.app.NotificationManagerCompat

/**
 * Сработал будильник. Показываем уведомление, которое:
 *  - звенит мелодией будильника (канал «Будильники»),
 *  - открывает экран будильника само, даже если телефон заблокирован,
 *  - не исчезает, пока не нажмут «Стоп».
 * Плюс сразу продлеваем план: список срабатываний на телефоне скользящий.
 */
class AlarmReceiver : BroadcastReceiver() {
    override fun onReceive(ctx: Context, intent: Intent) {
        val title = intent.getStringExtra("title") ?: return
        val desc = intent.getStringExtra("desc") ?: ""
        val time = intent.getStringExtra("time") ?: ""
        Alarms.ensureChannel(ctx)
        val nid = (time + title).hashCode()

        val screen = PendingIntent.getActivity(ctx, nid,
            Intent(ctx, AlarmActivity::class.java).apply {
                putExtra("title", title); putExtra("desc", desc); putExtra("time", time); putExtra("nid", nid)
                addFlags(Intent.FLAG_ACTIVITY_NEW_TASK or Intent.FLAG_ACTIVITY_CLEAR_TOP)
            }, PendingIntent.FLAG_UPDATE_CURRENT or PendingIntent.FLAG_IMMUTABLE)

        val stop = PendingIntent.getBroadcast(ctx, nid,
            Intent(ctx, AlarmStopReceiver::class.java).apply { putExtra("nid", nid) },
            PendingIntent.FLAG_UPDATE_CURRENT or PendingIntent.FLAG_IMMUTABLE)

        val body = if (desc.isNotEmpty()) "$time · $desc" else time
        // Три состояния кнопки в шапке (09.10.26): будильник / колокольчик / тихо.
        // «Тихо» — setSilent глушит и звук, и вибрацию ЭТОГО уведомления; канал при этом любой.
        // «Колокольчик» — канал со звуком уведомления: он играется ОДИН РАЗ, без зацикленного звонка.
        val mode = Store(ctx).notifyMode
        val channel = if (mode == Store.MODE_BELL) Alarms.CHANNEL_BELL else Alarms.CHANNEL
        val n = NotificationCompat.Builder(ctx, channel)
            .setSmallIcon(android.R.drawable.ic_popup_reminder)
            .setContentTitle("⏰ " + title)
            .setContentText(body)
            .setStyle(NotificationCompat.BigTextStyle().bigText(body))
            .setPriority(NotificationCompat.PRIORITY_MAX)
            .setCategory(NotificationCompat.CATEGORY_ALARM)
            .setOngoing(true)
            .setAutoCancel(false)
            .setVisibility(NotificationCompat.VISIBILITY_PUBLIC)
            .setSilent(mode == Store.MODE_MUTED)
            .setFullScreenIntent(screen, true)
            .setContentIntent(screen)
            .addAction(0, ctx.getString(R.string.stop_alarm), stop)
            // Ярослав 22.10.26: убран setTimeoutAfter(5 мин): из-за него уведомление пропадало
            // через пять минут, а зацикленный звук оставался один. Уведомление теперь висит до
            // «Стоп», а звук ограничен одной минутой (см. AlarmSound.RING_MS).
            .build()

        try { NotificationManagerCompat.from(ctx).notify(nid, n) } catch (e: Exception) { }
        // Зацикленный звонок будильника — только в режиме «будильник»; в «колокольчике»
        // звук канала играет один раз, в «тихо» — молчим (AlarmSound и сам проверяет режим).
        try { AlarmSound.start(ctx) } catch (e: Exception) { }
        try { Alarms.reschedule(ctx, Store(ctx)) } catch (e: Exception) { }
    }
}
