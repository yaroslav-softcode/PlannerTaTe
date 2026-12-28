package com.plannertate.phone

import android.app.Notification
import android.app.NotificationChannel
import android.app.NotificationManager
import android.app.Service
import android.content.Context
import android.content.Intent
import android.content.pm.ServiceInfo
import android.media.AudioAttributes
import android.media.AudioFormat
import android.media.AudioTrack
import android.net.wifi.WifiManager
import android.os.Build
import android.os.Handler
import android.os.IBinder
import android.os.Looper
import android.widget.Toast
import java.net.HttpURLConnection
import java.net.URL
import kotlin.math.max

/**
 * Живой звук компьютера на телефоне (10.10.26, просьба Ярослава).
 * Кнопка в шапке: телефон открывает /api/audio/stream на компьютере и играет весь звук
 * Windows (сервер берёт его с колонок через WASAPI loopback). Сервис — foreground,
 * чтобы звук не убивался, когда приложение свёрнуто.
 *
 * 11.10.26 (просьба Ярослава — трещало на слабом Wi-Fi): несжатый PCM, КАКОГО БЫЛО,
 * но добавлены две вещи: буфер AudioTrack ~2 с + предзаполнение ~0.6 с перед стартом
 * (сетевые задержки не глушат поток) и Wi-Fi lock (телефон с погасшим экраном не
 * «засыпает» на сети). MP3-сжатие убрано по просьбе Ярослава.
 */
object PcAudio {
    @Volatile var running = false

    fun start(ctx: Context, url: String, key: String) {
        val i = Intent(ctx, PcAudioService::class.java)
        i.putExtra("url", url)
        i.putExtra("key", key)
        ctx.startForegroundService(i)
    }

    fun stop(ctx: Context) {
        ctx.stopService(Intent(ctx, PcAudioService::class.java))
    }
}

class PcAudioService : Service() {
    @Volatile private var alive = true
    private var thread: Thread? = null
    private var wifiLock: WifiManager.WifiLock? = null

    override fun onBind(intent: Intent?): IBinder? = null

    override fun onStartCommand(intent: Intent?, flags: Int, startId: Int): Int {
        val url = intent?.getStringExtra("url") ?: return START_NOT_STICKY
        val key = intent.getStringExtra("key") ?: ""
        val ch = "plannertate_audio"
        val nm = getSystemService(NotificationManager::class.java)
        if (nm.getNotificationChannel(ch) == null) {
            nm.createNotificationChannel(
                NotificationChannel(ch, getString(R.string.audio_notif),
                    NotificationManager.IMPORTANCE_LOW))
        }
        val notif = Notification.Builder(this, ch)
            .setContentTitle(getString(R.string.audio_notif))
            .setSmallIcon(R.drawable.ic_speaker)
            .setOngoing(true)
            .build()
        if (Build.VERSION.SDK_INT >= 29) {
            startForeground(41, notif, ServiceInfo.FOREGROUND_SERVICE_TYPE_MEDIA_PLAYBACK)
        } else {
            startForeground(41, notif)
        }
        acquireWifiLock()
        PcAudio.running = true
        thread = Thread { pump(url, key) }
        thread!!.start()
        return START_NOT_STICKY
    }

    /** Экран погас — Android обычно экономит Wi-Fi; со звуком это провалы и треск. */
    private fun acquireWifiLock() {
        try {
            val wm = getSystemService(Context.WIFI_SERVICE) as WifiManager
            @Suppress("DEPRECATION")
            wifiLock = if (Build.VERSION.SDK_INT >= 29)
                wm.createWifiLock(WifiManager.WIFI_MODE_FULL_LOW_LATENCY, "ptt:audio")
            else
                wm.createWifiLock(WifiManager.WIFI_MODE_FULL_HIGH_PERF, "ptt:audio")
            wifiLock!!.setReferenceCounted(false)
            wifiLock!!.acquire()
        } catch (e: Exception) { }
    }

    /** Читает несжатый PCM (48 кГц стерео 16-bit) и играет. */
    private fun pump(url: String, key: String) {
        var c: HttpURLConnection? = null
        var track: AudioTrack? = null
        try {
            val rate = 48000
            val minBuf = AudioTrack.getMinBufferSize(
                rate, AudioFormat.CHANNEL_OUT_STEREO, AudioFormat.ENCODING_PCM_16BIT)
            track = AudioTrack.Builder()
                .setAudioAttributes(AudioAttributes.Builder()
                    .setUsage(AudioAttributes.USAGE_MEDIA)
                    .setContentType(AudioAttributes.CONTENT_TYPE_MUSIC).build())
                .setAudioFormat(AudioFormat.Builder()
                    .setEncoding(AudioFormat.ENCODING_PCM_16BIT)
                    .setSampleRate(rate)
                    .setChannelMask(AudioFormat.CHANNEL_OUT_STEREO).build())
                .setBufferSizeInBytes(max(minBuf * 8, rate * 8))   // ~2 с PCM — запас на задержки сети (11.10.26; 17.10.26 ×2 по просьбе Ярослава)
                .setTransferMode(AudioTrack.MODE_STREAM)
                .build()
            val conn = URL(url).openConnection() as HttpURLConnection
            c = conn
            conn.requestMethod = "GET"
            conn.connectTimeout = 8000
            conn.readTimeout = 0                 // поток живой — таймаут чтения не нужен
            conn.setRequestProperty("X-Plannertate-Key", key)
            if (conn.responseCode != 200) {
                toast(R.string.audio_err)
                stopSelf()
                return
            }
            val input = conn.inputStream
            val buf = ByteArray(9600)            // 50 мс
            // предзаполнение ~0.6 с ДО старта воспроизведения: сеть успевает набрать запас,
            // первые же кадры не рвутся (11.10.26)
            val preTarget = rate.toLong() * 4 * 6 / 10
            var pre = 0L
            while (alive && pre < preTarget) {
                val n = input.read(buf)
                if (n <= 0) break
                track.write(buf, 0, n)
                pre += n
            }
            track.play()
            while (alive) {
                val n = input.read(buf)
                if (n <= 0) break
                track.write(buf, 0, n)
            }
        } catch (e: Exception) {
            if (alive) toast(R.string.audio_err)
        } finally {
            try { c?.disconnect() } catch (_: Exception) { }
            try { track?.stop() } catch (_: Exception) { }
            try { track?.release() } catch (_: Exception) { }
            try { wifiLock?.release() } catch (_: Exception) { }
            PcAudio.running = false
            stopSelf()
        }
    }

    private fun toast(res: Int) {
        Handler(Looper.getMainLooper()).post {
            Toast.makeText(this, res, Toast.LENGTH_SHORT).show()
        }
    }

    override fun onDestroy() {
        alive = false
        PcAudio.running = false
        try { wifiLock?.release() } catch (_: Exception) { }
        super.onDestroy()
    }
}
