package com.plannertate.phone

import android.os.Build
import android.os.Bundle
import android.os.Handler
import android.os.Looper
import android.view.WindowManager
import android.widget.TextView
import androidx.appcompat.app.AppCompatActivity
import androidx.core.app.NotificationManagerCompat
import com.google.android.material.button.MaterialButton

/**
 * Экран будильника. Открывается сам (всплывающее уведомление на весь экран),
 * показывает задачу, звонит мелодией будильника и молчит после «Стоп».
 * Экран и уведомление живут до нажатия «Стоп» (Ярослав 22.10.26); сам звук срежет
 * себя через минуту — за этим следит AlarmSound, здесь авто-стоп больше не нужен.
 */
class AlarmActivity : AppCompatActivity() {

    override fun onCreate(savedInstanceState: Bundle?) {
        Store.applyLang(this)      // экран будильника тоже говорит на выбранном языке
        if (Build.VERSION.SDK_INT >= 27) {
            setShowWhenLocked(true)
            setTurnScreenOn(true)
        } else {
            @Suppress("DEPRECATION")
            window.addFlags(WindowManager.LayoutParams.FLAG_SHOW_WHEN_LOCKED or
                    WindowManager.LayoutParams.FLAG_TURN_SCREEN_ON)
        }
        window.addFlags(WindowManager.LayoutParams.FLAG_KEEP_SCREEN_ON)
        super.onCreate(savedInstanceState)
        setContentView(R.layout.activity_alarm)

        val title = intent.getStringExtra("title") ?: getString(R.string.remind_label)
        val time = intent.getStringExtra("time") ?: ""
        val desc = intent.getStringExtra("desc") ?: ""
        val nid = intent.getIntExtra("nid", 0)

        findViewById<TextView>(R.id.alarmTitle).text = title
        findViewById<TextView>(R.id.alarmInfo).text =
            listOf(time, desc).filter { it.isNotEmpty() }.joinToString(" · ")

        AlarmSound.start(this)
        findViewById<MaterialButton>(R.id.btnStop).setOnClickListener { stopEverything(nid) }
        // 22.10.26: пяти минутный авто-стоп убран — экран висит до «Стоп»,
        // а звук сам замолкает через минуту (AlarmSound.RING_MS).
    }

    override fun onDestroy() {
        super.onDestroy()
        AlarmSound.stop()
    }

    private fun stopEverything(nid: Int) {
        AlarmSound.stop()
        if (nid != 0) NotificationManagerCompat.from(this).cancel(nid)
        finish()
    }
}
