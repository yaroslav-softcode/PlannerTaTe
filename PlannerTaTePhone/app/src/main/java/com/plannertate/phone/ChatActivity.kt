package com.plannertate.phone

import android.net.Uri
import android.os.Bundle
import android.os.Handler
import android.os.Looper
import android.view.Gravity
import android.view.View
import android.widget.EditText
import android.widget.LinearLayout
import android.widget.ScrollView
import android.widget.TextView
import android.widget.Toast
import androidx.activity.result.contract.ActivityResultContracts
import androidx.appcompat.app.AppCompatActivity
import org.json.JSONObject

/**
 * «Hermes» (просьба Ярослава 06.10.26): общение с Hermes прямо из приложения.
 * Сообщение уходит на компьютер (в чат-файл рядом с graph.json), Hermes отвечает туда же —
 * лента подтягивается, пока экран открыт. Ответ приходит, когда компьютер включён.
 */
class ChatActivity : AppCompatActivity() {
    /** Какой чат открыт: «Hermes» (по умолчанию) или «Codex» — по extra "mode" из MainActivity. */
    private val codexMode: Boolean by lazy { intent.getStringExtra("mode") == "codex" }
    private fun chatUrl(): String = if (codexMode) "/api/codex/chat" else "/api/hermes/chat"
    private lateinit var store: Store
    private lateinit var voiceRu: VoiceInput
    private lateinit var voiceEn: VoiceInput
    private lateinit var msgList: LinearLayout
    private lateinit var scroll: ScrollView
    private lateinit var input: EditText
    private var lastId = 0
    private var pollBusy = false
    private var sendBusy = false
    private val handler = Handler(Looper.getMainLooper())
    private val tick = object : Runnable {
        override fun run() {
            handler.postDelayed(this, 4000)
            poll()
        }
    }

    // Приложить файл в чат (06.10.26, просьба Ярослава): системный выбор файла, отправка на компьютер.
    private val pickAttach = registerForActivityResult(ActivityResultContracts.OpenDocument()) { uri ->
        if (uri != null) sendAttach(uri)
    }

    override fun onCreate(savedInstanceState: Bundle?) {
        Store.applyLang(this)          // язык — до создания экрана, как везде
        super.onCreate(savedInstanceState)
        setContentView(R.layout.activity_chat)
        store = Store(this)
        msgList = findViewById(R.id.msgList)
        scroll = findViewById(R.id.chatScroll)
        input = findViewById(R.id.chatInput)
        findViewById<TextView>(R.id.btnBack).setOnClickListener { finish() }
        findViewById<View>(R.id.btnChatSend).setOnClickListener { sendMessage() }
        findViewById<View>(R.id.btnAttach).setOnClickListener { pickAttach.launch(arrayOf("*/*")) }
        // Голосовой ввод (28.12.26): два микрофона — RU и EN (tinyasr на устройстве).
        voiceRu = VoiceInput(this, input, findViewById(R.id.btnMicRu), findViewById(R.id.icMicRu), "ru")
        voiceRu.attach()
        voiceEn = VoiceInput(this, input, findViewById(R.id.btnMicEn), findViewById(R.id.icMicEn), "en")
        voiceEn.attach()
        // Шапка и пустая лента зависят от чата; вложения работают в обоих.
        findViewById<TextView>(R.id.chatTitle)
            .setText(if (codexMode) R.string.chat_title_codex else R.string.chat_title)
        findViewById<TextView>(R.id.chatEmpty)
            .setText(if (codexMode) R.string.chat_empty_codex else R.string.chat_empty)
        findViewById<View>(R.id.btnAttach).visibility = View.VISIBLE
        poll()
    }

    override fun onResume() {
        super.onResume()
        handler.postDelayed(tick, 300)
    }

    override fun onPause() {
        super.onPause()
        handler.removeCallbacks(tick)
        voiceRu.stopIfBusy()
        voiceEn.stopIfBusy()
    }

    override fun onDestroy() {
        voiceRu.stopIfBusy()
        voiceEn.stopIfBusy()
        super.onDestroy()
    }

    /** Отправить сообщение: уходит на компьютер; дальше лента сама покажет и ответ. */
    private fun sendMessage() {
        val text = input.text.toString().trim()
        if (text.isEmpty() || sendBusy) return
        val base = store.pcUrl.trim().trimEnd('/')
        if (base.isEmpty()) {
            Toast.makeText(this, R.string.sync_no_pc, Toast.LENGTH_LONG).show()
            return
        }
        sendBusy = true
        Thread {
            var err: String? = null
            try {
                Sync.postJson(base, chatUrl(),
                    JSONObject().put("text", text).put("device", store.device).toString())
            } catch (e: Exception) {
                err = e.message ?: e.javaClass.simpleName
            }
            runOnUiThread {
                sendBusy = false
                if (err == null) {
                    input.setText("")
                    poll()
                } else {
                    Toast.makeText(this, getString(R.string.chat_send_fail, err), Toast.LENGTH_LONG).show()
                }
            }
        }.start()
    }

    /** Приложить файл: выбрать → отправить на компьютер → лента сама покажет строку файла. */
    private fun sendAttach(uri: Uri) {
        val base = store.pcUrl.trim().trimEnd('/')
        if (base.isEmpty()) {
            Toast.makeText(this, R.string.sync_no_pc, Toast.LENGTH_LONG).show()
            return
        }
        Toast.makeText(this, R.string.chat_attach_going, Toast.LENGTH_SHORT).show()
        Thread {
            var err: String? = null
            try {
                if (!Sync.uploadChatFile(this, base, store, uri,
                        if (codexMode) "/api/codex/attach" else "/api/hermes/attach")) err = ""
            } catch (e: Exception) {
                err = e.message ?: e.javaClass.simpleName
            }
            runOnUiThread {
                if (err == null) {
                    Toast.makeText(this, R.string.chat_attach_done, Toast.LENGTH_SHORT).show()
                    poll()
                } else {
                    Toast.makeText(this, getString(R.string.chat_attach_fail, err), Toast.LENGTH_LONG).show()
                }
            }
        }.start()
    }

    /** Подтянуть новые записи ленты (свои и ответы Hermes) — тихо, раз в несколько секунд. */
    private fun poll() {
        if (pollBusy) return
        val base = store.pcUrl.trim().trimEnd('/')
        if (base.isEmpty()) return
        pollBusy = true
        Thread {
            var items: List<JSONObject> = emptyList()
            try {
                val raw = Sync.text(base, chatUrl() + "?since=" + lastId, 8000)
                val arr = JSONObject(raw).optJSONArray("items")
                if (arr != null) {
                    val l = ArrayList<JSONObject>(arr.length())
                    for (i in 0 until arr.length()) l.add(arr.getJSONObject(i))
                    items = l
                }
            } catch (e: Exception) {
                // компьютер выключен/не в сети — просто подождём следующий круг
            }
            runOnUiThread {
                pollBusy = false
                for (o in items) addBubble(o)
            }
        }.start()
    }

    /** Добавить сообщение в ленту: свои — справа, Hermes — слева. Никаких эмодзи, палитра темы. */
    private fun addBubble(o: JSONObject) {
        val id = o.optInt("id")
        if (id <= lastId) return
        lastId = id
        findViewById<TextView>(R.id.chatEmpty).visibility = View.GONE
        val mine = o.optString("from") == "user"
        val ts = o.optString("ts")
        val time = if (ts.length >= 16) ts.substring(11, 16) else ""

        val tv = TextView(this)
        val fname = o.optString("file_name")
        val body = o.optString("text")
        tv.text = if (fname.isNotEmpty())
            (if (body.isNotEmpty()) body + "\n" else "") + getString(R.string.chat_file_line, fname)
        else body
        // Выделение и копирование сообщения (28.12.26): долгое нажатие — «Копировать» / «Выделить всё».
        tv.setTextIsSelectable(true)
        tv.textSize = 15f
        tv.setTextColor(getColor(if (mine) android.R.color.white else R.color.app_text))
        tv.setBackgroundResource(if (mine) R.drawable.bg_bubble_me else R.drawable.bg_bubble_hermes)
        tv.setPadding(dp(11), dp(7), dp(11), dp(7))
        tv.maxWidth = (resources.displayMetrics.widthPixels * 0.82).toInt()

        val row = LinearLayout(this)
        row.orientation = LinearLayout.VERTICAL
        row.gravity = if (mine) Gravity.END else Gravity.START
        row.setPadding(0, dp(3), 0, dp(3))
        row.addView(tv)
        if (time.isNotEmpty()) {
            val t = TextView(this)
            t.text = time
            t.textSize = 10f
            t.setTextColor(getColor(R.color.app_muted))
            t.setPadding(dp(4), dp(1), dp(4), 0)
            row.addView(t)
        }
        msgList.addView(row)
        scroll.post { scroll.fullScroll(View.FOCUS_DOWN) }
    }

    private fun dp(v: Int): Int = (v * resources.displayMetrics.density).toInt()
}
