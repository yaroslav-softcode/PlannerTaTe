package com.plannertate.phone

import android.content.Context
import androidx.work.BackoffPolicy
import androidx.work.Constraints
import androidx.work.ExistingWorkPolicy
import androidx.work.NetworkType
import androidx.work.OneTimeWorkRequestBuilder
import androidx.work.WorkManager
import androidx.work.Worker
import androidx.work.WorkerParameters
import java.util.concurrent.TimeUnit

/**
 * Сама автосинхронизация: то же, что делает кнопка «Синхронизировать», но во фоне
 * и без участия Ярослава. Итог записывается в хранилище и виден на главном экране.
 *
 * Работа живёт в WorkManager, а не в приёмнике, потому что приёмнику система даёт ~10 секунд,
 * а тут качается копия страницы. Цепочка вызовов при этом уже поставлена приёмником, так что
 * даже упавшая работа не срывает следующие утра.
 *
 * Компьютер может быть выключен — тогда три повтора с растущей паузой (15 минут и
 * дальше), а потом просто ждём следующего времени синхронизации.
 */
class SyncWorker(ctx: Context, params: WorkerParameters) : Worker(ctx, params) {

    override fun doWork(): Result {
        val store = Store(applicationContext)
        return try {
            Sync.perform(applicationContext, store)   // сеть + пересчёт будильников + запись итога
            // Файлы с компьютера — отдельно от итога синхронизации (06.10.26): кнопка их не ждёт,
            // и фоновая синхронизация забирает их так же тихо.
            try { Sync.pullFiles(applicationContext, store) } catch (e: Exception) { }
            Result.success()
        } catch (e: Exception) {
            // Молча (просьба Ярослава 11.10.26): при неудачной АВТОСИНХРОНИЗАЦИИ никаких
            // сообщений не показываем — только повторы с паузой, дальше ждём следующего времени.
            if (runAttemptCount < 3) Result.retry() else Result.failure()
        }
    }

    companion object {
        private const val NAME = "plannertate_auto_sync"

        fun enqueue(ctx: Context) {
            val request = OneTimeWorkRequestBuilder<SyncWorker>()
                .setConstraints(Constraints.Builder().setRequiredNetworkType(NetworkType.CONNECTED).build())
                .setBackoffCriteria(BackoffPolicy.EXPONENTIAL, 15, TimeUnit.MINUTES)
                .build()
            // KEEP: если синхронизация уже ждёт или идёт — вторую не заводим
            WorkManager.getInstance(ctx).enqueueUniqueWork(NAME, ExistingWorkPolicy.KEEP, request)
        }
    }
}
