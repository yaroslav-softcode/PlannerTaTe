package com.plannertate.phone

import android.content.Context
import androidx.core.app.NotificationManagerCompat

/**
 * Уведомления о неудачной синхронизации убраны (просьба Ярослава 11.10.26):
 * «чтобы по синхронизациям никаких уведомлений не вылазило».
 * Осталась только чистка — она снимает старые «висящие» сообщения,
 * оставшиеся от прежних версий (при открытии приложения и после удачной синхронизации).
 */
object SyncNotice {
    private const val ID = 4711

    /** Снять старое сообщение о сбое, если оно ещё висит. */
    fun clear(ctx: Context) {
        try { NotificationManagerCompat.from(ctx).cancel(ID) } catch (e: Exception) { }
    }
}
