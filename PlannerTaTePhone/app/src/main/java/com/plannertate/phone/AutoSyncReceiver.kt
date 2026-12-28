package com.plannertate.phone

import android.content.BroadcastReceiver
import android.content.Context
import android.content.Intent

/**
 * Звонок автосинхронизации (07:00, 10:00, 14:00, 17:00, 21:00, 23:00).
 * Приёмник обязан отработать мгновенно (система обрывает его через ~10 секунд), поэтому он
 * только ставит следующий вызов на ближайшее из времён списка и передаёт работу WorkManager.
 */
class AutoSyncReceiver : BroadcastReceiver() {
    override fun onReceive(ctx: Context, intent: Intent) {
        if (intent.action != AutoSync.ACTION) return
        // следующий вызов ставим СРАЗУ: даже если работа не удастся, цепочка не оборвётся
        try { AutoSync.schedule(ctx) } catch (e: Exception) { }
        try { SyncWorker.enqueue(ctx) } catch (e: Exception) { }
    }
}
