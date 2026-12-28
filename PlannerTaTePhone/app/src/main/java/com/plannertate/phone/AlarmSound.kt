package com.plannertate.phone

import android.content.Context
import android.media.AudioAttributes
import android.media.MediaPlayer
import android.provider.Settings

/**
 * Звонок будильника. Играет мелодию будильника телефона по кругу,
 * на канале «будильник» (USAGE_ALARM) — громкость будильника, а не уведомлений,
 * поэтому слышно даже если звонок приглушён. Останавливается кнопкой «Стоп»,
 * а если её не трогать — замолкает сам через минуту (Ярослав 22.10.26).
 */
object AlarmSound {
    private var player: MediaPlayer? = null

    // Ярослав 22.10.26: звонок играет максимум ОДНУ МИНУТУ. Раньше он зациклен насовсем:
    // уведомление тихо исчезало через 5 минут (setTimeoutAfter), а звонок оставался один
    // «звучать до бесконечности». Теперь уведомление живёт до «Стоп», а звук срежет себя
    // сам по таймеру; раньше нажатый «Стоп» выключает его мгновенно через stop().
    private const val RING_MS = 60_000L

    fun start(ctx: Context) {
        if (player != null) return
        // Кнопка в шапке листает три режима (09.10.26): зацикленный звонок будильника играем
        // ТОЛЬКО в режиме «будильник». В «колокольчике» звук даёт канал (один раз), в «тихо» —
        // молчим. Проверяем ЗДЕСЬ, а не у вызывающих, — так правило одно на все пути.
        if (Store(ctx).notifyMode != Store.MODE_ALARM) return
        val uri = Settings.System.DEFAULT_ALARM_ALERT_URI ?: return
        try {
            val p = MediaPlayer()
            p.setAudioAttributes(
                AudioAttributes.Builder()
                    .setUsage(AudioAttributes.USAGE_ALARM)
                    .setContentType(AudioAttributes.CONTENT_TYPE_SONIFICATION)
                    .build())
            p.setDataSource(ctx.applicationContext, uri)
            p.isLooping = true
            p.setOnPreparedListener { it.start() }
            p.prepareAsync()
            player = p
            // Отложенный стоп вызывает то же stop(): поле уже очищено — второго стопа не
            // происходит, а если пользователь нажал «Стоп» раньше — таймер срабатывает вхолостую.
            android.os.Handler(android.os.Looper.getMainLooper())
                .postDelayed({ stop() }, RING_MS)
        } catch (e: Exception) {
            player = null
        }
    }

    fun stop() {
        val p = player ?: return
        player = null
        try { if (p.isPlaying) p.stop() } catch (e: Exception) { }
        try { p.release() } catch (e: Exception) { }
    }
}
