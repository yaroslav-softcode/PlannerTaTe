package com.plannertate.phone

import android.Manifest
import android.content.pm.PackageManager
import android.media.AudioFormat
import android.media.AudioRecord
import android.media.MediaRecorder
import android.os.Handler
import android.os.Looper
import android.view.View
import android.widget.EditText
import android.widget.ImageView
import android.widget.Toast
import androidx.activity.result.contract.ActivityResultContracts
import androidx.appcompat.app.AppCompatActivity
import androidx.core.content.ContextCompat
import org.json.JSONArray

/**
 * Голосовой ввод в поле EditText (просьба Ярослава 28.12.26): свой значок-микрофон на каждый язык —
 * RU и EN (модель en-ru-uk понимает три, uk без кнопки). Нажал — слушает (значок красный),
 * текст с пунктуацией появляется в поле по мере речи; повторное нажатие — стоп, текст остаётся
 * в поле, его можно поправить и отправить/сохранить. Распознавание — tinyasr на устройстве.
 */
class VoiceInput(
    private val activity: AppCompatActivity,
    private val target: EditText,
    private val button: View,
    private val icon: ImageView,
    private val lang: String = "ru",
) {
    private var busy = false          // поток живёт: готовится, пишет или завершает проход
    @Volatile private var stopRequested = false
    private var base = ""
    private val committed = StringBuilder()
    private val partial = StringBuilder()
    private val ui = Handler(Looper.getMainLooper())

    private val permLauncher =
        activity.registerForActivityResult(ActivityResultContracts.RequestPermission()) { granted ->
            if (granted) start() else toastText(activity.getString(R.string.speech_need_perm))
        }

    fun attach() {
        button.setOnClickListener { toggle() }
    }

    /** Остановить запись, если экран закрывают. */
    fun stopIfBusy() {
        if (busy) stopRequested = true
    }

    private fun toggle() {
        if (!busy) ask() else stopRequested = true
    }

    private fun ask() {
        val ok = ContextCompat.checkSelfPermission(activity, Manifest.permission.RECORD_AUDIO) ==
            PackageManager.PERMISSION_GRANTED
        if (ok) start() else permLauncher.launch(Manifest.permission.RECORD_AUDIO)
    }

    private fun start() {
        if (busy) return
        busy = true
        stopRequested = false
        Active.stopOthers(this)
        val cur = target.text.toString()
        base = if (cur.isNotEmpty() && !cur.endsWith(" ") && !cur.endsWith("\n")) "$cur " else cur
        committed.setLength(0)
        partial.setLength(0)
        setMic(STATE_BUSY)
        if (!TinyAsr.isLoaded()) toastText(activity.getString(R.string.speech_preparing))

        Thread({
            var session = 0L
            try {
                val m = TinyAsr.ensureModels(activity)
                session = TinyAsr.nativeSessionNew(m, lang)
                if (session == 0L) throw IllegalStateException(TinyAsr.nativeLastError())

                val minBuf = AudioRecord.getMinBufferSize(
                    16000, AudioFormat.CHANNEL_IN_MONO, AudioFormat.ENCODING_PCM_16BIT)
                val rec = AudioRecord(
                    MediaRecorder.AudioSource.VOICE_RECOGNITION, 16000,
                    AudioFormat.CHANNEL_IN_MONO, AudioFormat.ENCODING_PCM_16BIT,
                    maxOf(minBuf, 12800))
                if (rec.state != AudioRecord.STATE_INITIALIZED) {
                    rec.release()
                    throw IllegalStateException(activity.getString(R.string.speech_no_mic))
                }
                rec.startRecording()
                ui.post { if (busy) setMic(STATE_REC) }
                val buf = ShortArray(3200)       // 200 мс
                val fbuf = FloatArray(3200)
                while (!stopRequested) {
                    val n = rec.read(buf, 0, buf.size)
                    if (n <= 0) continue
                    for (i in 0 until n) fbuf[i] = buf[i] / 32768f
                    applyEvents(TinyAsr.nativeSessionPush(session, fbuf, n))
                }
                try { rec.stop() } catch (e: Exception) { }
                rec.release()
                applyEvents(TinyAsr.nativeSessionFinish(session))
            } catch (e: Exception) {
                val msg = e.message ?: e.javaClass.simpleName
                toastText(activity.getString(R.string.speech_prepare_fail, msg))
            } finally {
                if (session != 0L) TinyAsr.nativeSessionFree(session)
                ui.post {
                    busy = false
                    setMic(STATE_IDLE)
                }
            }
        }, "voice-input-$lang").start()
    }

    private fun applyEvents(json: String) {
        if (json.isEmpty() || json == "[]") return
        var changed = false
        try {
            val arr = JSONArray(json)
            for (i in 0 until arr.length()) {
                val o = arr.optJSONObject(i) ?: continue
                when (o.optString("type")) {
                    "commit" -> {
                        appendWords(committed, o.optJSONArray("words"))
                        partial.setLength(0)
                        changed = true
                    }
                    "replace" -> {
                        committed.setLength(0)
                        appendWords(committed, o.optJSONArray("words"))
                        partial.setLength(0)
                        changed = true
                    }
                    "partial" -> {
                        partial.setLength(0)
                        appendWords(partial, o.optJSONArray("open"))
                        val tail = StringBuilder()
                        appendWords(tail, o.optJSONArray("tail"))
                        if (tail.isNotEmpty()) {
                            if (partial.isNotEmpty()) partial.append(' ')
                            partial.append(tail)
                        }
                        changed = true
                    }
                }
            }
        } catch (e: Exception) {
            return
        }
        if (changed) {
            val rec = StringBuilder()
            rec.append(committed)
            if (partial.isNotEmpty()) {
                if (rec.isNotEmpty() && !committed.endsWith(" ")) rec.append(' ')
                rec.append(partial)
            }
            val text = base + rec.toString()
            ui.post { showText(text) }
        }
    }

    private fun appendWords(sb: StringBuilder, arr: JSONArray?) {
        if (arr == null) return
        for (i in 0 until arr.length()) {
            val o = arr.optJSONObject(i) ?: continue
            val t = o.optString("text")
            if (t.isEmpty()) continue
            if (sb.isNotEmpty() && !o.optBoolean("join", false)) sb.append(' ')
            sb.append(t)
        }
    }

    private fun showText(text: String) {
        target.setText(text)
        target.setSelection(text.length)
    }

    private fun setMic(state: Int) {
        val color = activity.getColor(if (state == STATE_REC) R.color.warn else R.color.brand_te)
        button.alpha = if (state == STATE_BUSY) 0.55f else 1f
        icon.setColorFilter(color)
    }

    private fun toastText(text: String) {
        ui.post { Toast.makeText(activity, text, Toast.LENGTH_LONG).show() }
    }

    /** Один микрофон на экран: второй VoiceInput останавливает предыдущий. */
    private object Active {
        private var current: VoiceInput? = null
        fun stopOthers(v: VoiceInput) {
            current?.let { if (it !== v) it.stopRequested = true }
            current = v
        }
    }

    companion object {
        private const val STATE_IDLE = 0
        private const val STATE_REC = 1
        private const val STATE_BUSY = 2
    }
}
