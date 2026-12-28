package com.plannertate.phone

import android.content.Intent
import android.net.Uri
import android.os.Bundle
import android.os.Handler
import android.os.Looper
import android.widget.Toast
import androidx.appcompat.app.AppCompatActivity

/**
 * Приём файлов из системного «Поделиться» (23.11.26, просьба Ярослава).
 *
 * Окно прозрачное и без разметки: приложение НЕ открывается — файл сразу уходит на
 * компьютер тем же путём, что и плитка «Файл на компьютер» (Sync.uploadFile + синхронизация).
 * Итог показываем тостом. Если файла нет или адрес ПК не задан — тоже тост, без экрана.
 */
class ShareActivity : AppCompatActivity() {
    override fun onCreate(savedInstanceState: Bundle?) {
        super.onCreate(savedInstanceState)
        val uris = collect(intent)
        if (uris.isEmpty()) {
            Toast.makeText(this, R.string.share_no_file, Toast.LENGTH_LONG).show()
            finish()
            return
        }
        val store = Store(this)
        val base = store.pcUrl.trim().trimEnd('/')
        if (base.isEmpty()) {
            Toast.makeText(this, R.string.sync_no_pc, Toast.LENGTH_LONG).show()
            finish()
            return
        }
        Toast.makeText(this, R.string.send_files_going, Toast.LENGTH_SHORT).show()
        val ctx = this
        Thread {
            var sent = 0
            var lastErr = ""
            for (u in uris) {
                try {
                    if (Sync.uploadFile(ctx, base, store, u)) sent++
                } catch (e: Exception) {
                    lastErr = e.message ?: e.javaClass.simpleName
                }
            }
            if (sent > 0) {
                try { Sync.perform(ctx, store) } catch (e: Exception) { }
            }
            val msg = if (sent > 0) getString(R.string.send_files_done, sent, uris.size)
                      else getString(R.string.send_files_fail, lastErr)
            Handler(Looper.getMainLooper()).post {
                Toast.makeText(ctx, msg, Toast.LENGTH_LONG).show()
                finish()
            }
        }.start()
    }

    /** URI из «Поделиться»: clipData (Android 10+), EXTRA_STREAM (Uri/строка/список). */
    private fun collect(intent: Intent?): ArrayList<Uri> {
        val out = ArrayList<Uri>()
        if (intent == null) return out
        val action = intent.action
        if (action != Intent.ACTION_SEND && action != Intent.ACTION_SEND_MULTIPLE) return out
        fun add(u: Uri?) { if (u != null && u.scheme != null && !out.contains(u)) out.add(u) }
        try {
            intent.clipData?.let { cd -> for (i in 0 until cd.itemCount) add(cd.getItemAt(i).uri) }
        } catch (e: Exception) { }
        @Suppress("DEPRECATION")
        val extra: Any? = intent.getParcelableExtra(Intent.EXTRA_STREAM)
        when (extra) {
            is Uri -> add(extra)
            is String -> add(Uri.parse(extra))
            is ArrayList<*> -> for (o in extra) {
                when (o) { is Uri -> add(o); is String -> add(Uri.parse(o)) }
            }
        }
        try {
            @Suppress("DEPRECATION")
            intent.getParcelableArrayListExtra<Uri>(Intent.EXTRA_STREAM)?.forEach { add(it) }
        } catch (e: Exception) { }
        return out
    }
}
