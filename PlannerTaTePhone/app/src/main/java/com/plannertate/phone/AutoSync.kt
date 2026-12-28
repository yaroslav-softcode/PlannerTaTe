package com.plannertate.phone

import android.app.AlarmManager
import android.app.PendingIntent
import android.content.Context
import android.content.Intent
import android.os.Build
import java.text.SimpleDateFormat
import java.util.Calendar
import java.util.Date
import java.util.Locale

/**
 * Автоматическая синхронизация с компьютером шесть раз в день: 07:00, 10:00, 14:00, 17:00, 21:00, 23:00.
 *
 * Сделано в два шага, как и будильники напоминаний:
 *   1) AlarmManager ставит ТОЧНЫЙ вызов на ближайшее из времён списка. Вызовы в Android одноразовые,
 *      поэтому после каждого срабатывания ставится следующий — цепочка не рвётся,
 *      пока приложение хоть раз открыто и пока телефон не перезагрузился (перезагрузку
 *      ловит [BootReceiver]).
 *   2) по звонку [AutoSyncReceiver] кладёт работу в WorkManager ([SyncWorker]): приёмник
 *      система обрывает примерно через 10 секунд, а синхронизация качает копию страницы,
 *      поэтому сама работа живёт в WorkManager — у него свой запас времени, wake-lock
 *      и повторы, если компьютер утром выключен.
 *
 * Почему не «периодическая работа» WorkManager: она не умеет попадать на заданный час —
 * окно сдвигается системой на десятки минут. Поэтому точный будильник + работа по звонку.
 */
object AutoSync {
    const val ACTION = "com.plannertate.phone.AUTOSYNC"
    /** Времена автосинхронизации по местным часам телефона. */
    val HOURS = intArrayOf(7, 10, 14, 17, 21, 23)

    /** Постоянный код: тот же PendingIntent заменяет прежний вызов, а не плодит второй. */
    private const val RC = 7071

    private fun fmt() = SimpleDateFormat("dd.MM.yy HH:mm", Locale.getDefault())

    /**
     * Ближайшее срабатывание из списка HOURS (07:00, 10:00, 14:00, 17:00, 21:00, 23:00): сегодняшнее,
     * если оно ещё впереди, иначе завтрашнее. Без «иначе» вызов при запуске приложения после 23:00
     * сработал бы мгновенно.
     */
    fun nextAt(now: Long = System.currentTimeMillis()): Long {
        val c = Calendar.getInstance()
        var best = 0L
        for (h in HOURS) {
            c.timeInMillis = now
            c.set(Calendar.HOUR_OF_DAY, h)
            c.set(Calendar.MINUTE, 0)
            c.set(Calendar.SECOND, 0)
            c.set(Calendar.MILLISECOND, 0)
            if (c.timeInMillis <= now) c.add(Calendar.DAY_OF_YEAR, 1)
            val t = c.timeInMillis
            if (best == 0L || t < best) best = t
        }
        return best
    }

    /** «03.10.26 14:00» — для строки состояния на главном экране. */
    fun nextAtText(): String = fmt().format(Date(nextAt()))

    private fun pending(ctx: Context): PendingIntent =
        PendingIntent.getBroadcast(ctx, RC, Intent(ctx, AutoSyncReceiver::class.java).setAction(ACTION),
            PendingIntent.FLAG_UPDATE_CURRENT or PendingIntent.FLAG_IMMUTABLE)

    private fun canExact(ctx: Context): Boolean {
        if (Build.VERSION.SDK_INT < Build.VERSION_CODES.S) return true
        val am = ctx.getSystemService(Context.ALARM_SERVICE) as AlarmManager
        return am.canScheduleExactAlarms()
    }

    /** Поставить вызов на ближайшее из времён списка HOURS. Зовётся при старте приложения, после перезагрузки
     *  и после каждого срабатывания; повторный вызов просто переносит один и тот же вызов. */
    fun schedule(ctx: Context) {
        val am = ctx.getSystemService(Context.ALARM_SERVICE) as AlarmManager
        val pi = pending(ctx)
        val at = nextAt()
        if (canExact(ctx)) {
            am.setExactAndAllowWhileIdle(AlarmManager.RTC_WAKEUP, at, pi)
        } else {
            // разрешения на точные будильники нет — ставим как получится, синхронизация не срочная
            am.set(AlarmManager.RTC_WAKEUP, at, pi)
        }
    }

    fun cancel(ctx: Context) {
        val am = ctx.getSystemService(Context.ALARM_SERVICE) as AlarmManager
        am.cancel(pending(ctx))
    }
}
