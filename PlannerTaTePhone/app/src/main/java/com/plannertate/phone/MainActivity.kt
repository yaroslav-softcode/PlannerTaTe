package com.plannertate.phone

import android.Manifest
import android.app.AlertDialog
import android.app.NotificationManager
import android.content.Intent
import android.content.pm.PackageManager
import android.content.res.ColorStateList
import android.net.Uri
import android.os.Build
import android.os.Bundle
import android.os.Handler
import android.os.Looper
import android.provider.Settings
import android.text.SpannableStringBuilder
import android.text.TextUtils
import android.text.style.ForegroundColorSpan
import android.view.Gravity
import android.view.View
import android.view.ViewGroup
import android.widget.AdapterView
import android.widget.ArrayAdapter
import android.widget.Button
import android.widget.LinearLayout
import android.widget.EditText
import android.widget.ImageButton
import android.widget.Spinner
import android.widget.ScrollView
import android.widget.TextView
import android.widget.Toast
import androidx.activity.result.contract.ActivityResultContracts
import androidx.appcompat.app.AppCompatActivity
import com.google.android.material.button.MaterialButton
import java.time.LocalDate
import java.time.temporal.ChronoUnit

class MainActivity : AppCompatActivity() {
    private val MAX_TASK_LINES = 8   // выше — только «и ещё N», иначе список заслонит экран
    private val MAX_FILE_LINES = 5   // то же ограничение для списка файлов с компьютера

    private lateinit var store: Store
    private lateinit var status: TextView
    private lateinit var permHint: TextView
    private lateinit var newList: LinearLayout
    private lateinit var filesList: LinearLayout
    private var alarmsPlanned = 0
    /** Id устройств в том же порядке, что и строки спиннера «Это устройство» (29.11.26). */
    private var devIds: List<String> = emptyList()

    // Тихая проверка новых файлов с компьютера, пока главный экран открыт (06.10.26):
    // файл, отправленный с компьютера, появляется строкой через считаные секунды.
    // С 06.10.26 загрузка идёт тем же путём, что у кнопки (startFileSync): статусы видны сразу.
    private val pollHandler = Handler(Looper.getMainLooper())
    private val pollTick = object : Runnable {
        override fun run() {
            pollHandler.postDelayed(this, 20000)
            if (store.pcUrl.trim().isEmpty()) return
            startFileSync(true)
        }
    }

    override fun onCreate(savedInstanceState: Bundle?) {
        Store.applyLang(this)      // язык — до создания экрана, иначе строки останутся на прежнем
        super.onCreate(savedInstanceState)
        setContentView(R.layout.activity_main)
        store = Store(this)
        status = findViewById(R.id.statusText)
        permHint = findViewById(R.id.permHint)
        newList = findViewById(R.id.newList)
        filesList = findViewById(R.id.filesList)
        Alarms.ensureChannel(this)
        try { SyncNotice.clear(this) } catch (e: Exception) { }   // старую плашку о сбое синхронизации больше не показываем (11.10.26)
        try { AutoSync.schedule(this) } catch (e: Exception) { }   // автосинхронизация: 07:00, 10:00, 14:00, 17:00, 21:00, 23:00
        askNotifications()
        askLegacyStorage()   // Android 8–9: без разрешения файл с компьютера не сохранить в «Загрузки»

        // Кнопка сигнала справа от названия: ТРИ состояния по тапу (09.10.26, просьба Ярослава):
        //   колокольчик — напоминание звучит ОДИН РАЗ звуком уведомления;
        //   зачехлённый колокольчик — тихо (экран будильника всё равно открывается);
        //   будильник — звонит мелодией будильника по кругу, как раньше (состояние по умолчанию).
        // Порядок листания: колокольчик -> тихо -> будильник -> колокольчик... Состояние помним.
        val btnSilence = findViewById<ImageButton>(R.id.btnSilence)
        fun renderSilence() {
            val mode = store.notifyMode
            btnSilence.setImageResource(when (mode) {
                Store.MODE_BELL -> R.drawable.ic_bell
                Store.MODE_MUTED -> R.drawable.ic_bell_off
                else -> R.drawable.ic_alarm
            })
            // Все три состояния — одним акцентным цветом (Ярослав 09.10.26: «значок будильника
            // такого же цвета, как колокольчик»). Различаются только формой значка.
            btnSilence.imageTintList = ColorStateList.valueOf(getColor(R.color.brand_te))
            btnSilence.contentDescription = getString(when (mode) {
                Store.MODE_BELL -> R.string.silence_cd_bell
                Store.MODE_MUTED -> R.string.silence_cd_muted
                else -> R.string.silence_cd_alarm
            })
        }
        renderSilence()
        btnSilence.setOnClickListener {
            store.notifyMode = when (store.notifyMode) {
                Store.MODE_BELL -> Store.MODE_MUTED
                Store.MODE_MUTED -> Store.MODE_ALARM
                else -> Store.MODE_BELL
            }
            renderSilence()
            Toast.makeText(this, when (store.notifyMode) {
                Store.MODE_BELL -> R.string.silence_bell
                Store.MODE_MUTED -> R.string.silence_muted
                else -> R.string.silence_alarm
            }, Toast.LENGTH_SHORT).show()
        }

        // «Звук с компьютера» (10.10.26, просьба Ярослава): тап по динамику включает живую
        // трансляцию звука Windows на телефон; повторный тап — выключает. Сервер берёт звук
        // с колонок (WASAPI loopback) и отдаёт потоком /api/audio/stream.
        val btnPcAudio = findViewById<ImageButton>(R.id.btnPcAudio)
        fun renderPcAudio() {
            btnPcAudio.alpha = if (PcAudio.running) 1.0f else 0.45f
            btnPcAudio.contentDescription = getString(
                if (PcAudio.running) R.string.audio_on else R.string.audio_off)
        }
        renderPcAudio()
        btnPcAudio.setOnClickListener {
            if (PcAudio.running) {
                PcAudio.stop(this)
            } else {
                val base = store.pcUrl.trim().trimEnd('/')
                if (base.isEmpty()) {
                    Toast.makeText(this, R.string.audio_need_pc, Toast.LENGTH_SHORT).show()
                } else {
                    PcAudio.start(this, "$base/api/audio/stream", store.accessKey.trim())
                }
            }
            // состояние сервиса станет видно на следующем кадре
            Handler(Looper.myLooper()!!).postDelayed({ renderPcAudio() }, 400)
        }

        val addr = findViewById<EditText>(R.id.addrEdit)
        addr.setText(store.pcUrl)
        findViewById<MaterialButton>(R.id.btnSaveAddr).setOnClickListener {
            store.pcUrl = addr.text.toString()
            addr.setText(store.pcUrl)
            Toast.makeText(this, R.string.addr_saved, Toast.LENGTH_SHORT).show()
        }

        // Ключ доступа: сервер закрыт для сети, ключ вводится один раз и запоминается (03.10.26)
        val keyEdit = findViewById<EditText>(R.id.keyEdit)
        keyEdit.setText(store.accessKey)
        findViewById<MaterialButton>(R.id.btnSaveKey).setOnClickListener {
            store.accessKey = keyEdit.text.toString()
            keyEdit.setText(store.accessKey)
            Toast.makeText(this, R.string.key_saved, Toast.LENGTH_SHORT).show()
        }

        // Сворачиваемый блок настроек: адрес, поиск, ключ и язык не должны мешать работе
        // (просьба Ярослава 03.10.26). Когда всё заполнено — блок свёрнут, кнопка остаётся внизу.
        val box = findViewById<LinearLayout>(R.id.settingsBox)
        val btnSettings = findViewById<MaterialButton>(R.id.btnSettings)
        fun applyOpen(open: Boolean) {
            box.visibility = if (open) View.VISIBLE else View.GONE
            btnSettings.setText(if (open) R.string.settings_hide else R.string.settings_label)
        }
        btnSettings.setOnClickListener {
            val open = box.visibility != View.VISIBLE
            store.settingsOpen = open
            applyOpen(open)
        }
        applyOpen(store.settingsOpen)

        // Язык приложения: русский или английский. Смена языка пересоздаёт экран (AppCompat).
        val spLang = findViewById<Spinner>(R.id.spLang)
        val langCodes = arrayOf("ru", "en")
        spLang.adapter = ArrayAdapter(this, android.R.layout.simple_spinner_item,
            resources.getStringArray(R.array.lang_names)).apply {
            setDropDownViewResource(android.R.layout.simple_spinner_dropdown_item)
        }
        spLang.setSelection(if (store.lang == "en") 1 else 0, false)
        spLang.onItemSelectedListener = object : AdapterView.OnItemSelectedListener {
            override fun onItemSelected(parent: AdapterView<*>?, view: View?, position: Int, id: Long) {
                val code = langCodes[position]
                if (code == store.lang) return
                store.lang = code
                Store.applyLang(this@MainActivity)
            }
            override fun onNothingSelected(parent: AdapterView<*>?) { }
        }

        // Это телефон или планшет (04.10.26): у напоминаний были три канала, а устройств два —
        // каждое берёт из расписания только «свой». 29.11.26: на компьютере можно добавить
        // СВОИ устройства («Смартфон 2» и т.п.), поэтому список берём с ПК при синхронизации,
        // а не жёстко «Телефон/Планшет». Меняем здесь, ставится также из QR-кода.
        val spDev = findViewById<Spinner>(R.id.spDevice)
        fillDeviceSpinner(spDev)
        refreshDevicesFromPc()          // список с ПК — сразу, не дожидаясь синхронизации
        spDev.onItemSelectedListener = object : AdapterView.OnItemSelectedListener {
            override fun onItemSelected(parent: AdapterView<*>?, view: View?, position: Int, id: Long) {
                val code = devIds.getOrNull(position) ?: return
                if (code == store.device) return
                store.device = code
                alarmsPlanned = try { Alarms.reschedule(this@MainActivity, store) } catch (e: Exception) { alarmsPlanned }
                showStatus()
            }
            override fun onNothingSelected(parent: AdapterView<*>?) { }
        }

        findViewById<View>(R.id.btnPlanner).setOnClickListener {
            startActivity(Intent(this, PlannerActivity::class.java))
        }
        findViewById<View>(R.id.btnNew).setOnClickListener {
            startActivity(Intent(this, NewTaskActivity::class.java))
        }
        // «Hermes» (06.10.26): общение с Hermes прямо в приложении.
        findViewById<View>(R.id.btnHermes).setOnClickListener {
            startActivity(Intent(this, ChatActivity::class.java))
        }
        // «Codex чат» (23.11.26): вторая лента — ответы готовит Codex на компьютере.
        findViewById<View>(R.id.btnCodex).setOnClickListener {
            startActivity(Intent(this, ChatActivity::class.java).putExtra("mode", "codex"))
        }
        // «Отправить файл на компьютер» (06.10.26): системный выбор файлов, отправка на компьютер,
        // затем сразу автосинхронизация — как просил Ярослав.
        val pickFiles = registerForActivityResult(ActivityResultContracts.OpenMultipleDocuments()) { uris ->
            if (uris.isNullOrEmpty()) {
                Toast.makeText(this, R.string.send_files_nothing, Toast.LENGTH_SHORT).show()
            } else {
                sendFilesToPc(uris)
            }
        }
        findViewById<View>(R.id.btnSendFile).setOnClickListener { pickFiles.launch(arrayOf("*/*")) }

        // Адрес компьютера у каждого свой: если он ещё не известен (чистая установка), ищем сами.
        val btnFind = findViewById<Button>(R.id.btnFindPc)
        btnFind.setOnClickListener { findPc() }
        if (store.pcUrl.isBlank()) findPc()

        val btnSync = findViewById<View>(R.id.btnSync)
        btnSync.setOnClickListener {
            btnSync.isEnabled = false
            status.text = getString(R.string.btn_sync) + "…"
            // Файлы с компьютера — сразу и в фоне (06.10.26, просьба Ярослава): строки со
            // статусами появляются с первой секунды, а синхронизация их НЕ ждёт.
            startFileSync(false)
            Thread {
                // Sync.perform — ровно то же, что делает автосинхронизация:
                // сеть → пересчёт будильников → запись итога. Один путь, а не два похожих.
                try {
                    val o = Sync.perform(this, store)
                    if (o.planned >= 0) alarmsPlanned = o.planned
                } catch (e: Exception) {
                    store.lastResult = getString(R.string.sync_failed_prefix, e.message ?: e.javaClass.simpleName)
                }
                runOnUiThread {
                    btnSync.isEnabled = true
                    try { fillDeviceSpinner(findViewById(R.id.spDevice)) } catch (e: Exception) { }
                    showStatus()
                    showNewTasks()   // после отправки очередь опустеет — строки уйдут
                    showFiles()      // и статусы файлов — на самый свежий момент
                }
            }.start()
        }

        applySetupIntent(intent)   // пришли по QR-коду установки — подставим адрес, ключ и устройство
    }

    /**
     * Поиск компьютера в своей сети. Ищем в фоне: перебор адресов занимает секунды, а главный
     * экран в это время остаётся живым. Нашли — адрес подставляется и сохраняется сам.
     */
    private fun findPc() {
        val btnFind = findViewById<Button>(R.id.btnFindPc)
        btnFind.isEnabled = false
        val was = status.text
        status.text = getString(R.string.find_pc_going)
        Thread {
            val found = try { Discovery.findPc() } catch (e: Exception) { null }
            runOnUiThread {
                btnFind.isEnabled = true
                if (found != null) {
                    store.pcUrl = found
                    findViewById<EditText>(R.id.addrEdit).setText(found)
                    Toast.makeText(this, getString(R.string.find_pc_found, found), Toast.LENGTH_LONG).show()
                    showStatus()
                } else {
                    status.text = getString(R.string.find_pc_none)
                    if (was != null) { /* прежний итог синхронизации вернётся при следующем показе */ }
                }
            }
        }.start()
    }

    override fun onResume() {
        super.onResume()
        if (!::store.isInitialized) return
        // страховка: вызовы автосинхронизации должны стоять всегда (после перезагрузки, переустановки и т.п.)
        try { AutoSync.schedule(this) } catch (e: Exception) { }
        val planned = try { Alarms.reschedule(this, store) } catch (e: Exception) { -1 }
        if (planned >= 0) alarmsPlanned = planned
        // Список устройств мог измениться на компьютере («Смартфон 2» добавили/убрали) —
        // обновляем выбор в настройках (29.11.26).
        try { fillDeviceSpinner(findViewById(R.id.spDevice)) } catch (e: Exception) { }
        refreshDevicesFromPc()
        showStatus()
        showNewTasks()   // задача, созданная на соседнем экране, появляется строкой сразу
        showFiles()
        pollHandler.removeCallbacks(pollTick)
        pollHandler.postDelayed(pollTick, 2500)   // тихо подтянем новые файлы с компьютера
    }

    override fun onPause() {
        super.onPause()
        if (::store.isInitialized) pollHandler.removeCallbacks(pollTick)
    }


    /**
     * Строки задач, созданных на телефоне: по одной строке на задачу, свежие сверху.
     * Показываются под кнопкой «Новая задача» — чтобы сразу видеть, что задача появилась.
     * После синхронизации очередь на телефоне очищается, и строки исчезают.
     */
    private fun showNewTasks() {
        newList.removeAllViews()
        val q = store.queue()
        if (q.length() == 0) { newList.visibility = View.GONE; return }
        // Заголовок над строками: сразу видно, что задачи ждут синхронизации (просьба Ярослава 03.10.26)
        val head = TextView(this)
        head.text = getString(R.string.queue_header)
        head.textSize = 12f
        head.setTextColor(getColor(R.color.app_muted))
        head.setPadding(0, 0, 0, dp(2))
        newList.addView(head)
        val shown = minOf(q.length(), MAX_TASK_LINES)
        for (k in 0 until shown) {
            val o = q.optJSONObject(q.length() - 1 - k) ?: continue      // свежие сверху
            val title = o.optString("title").ifEmpty { getString(R.string.no_title) }
            val sb = SpannableStringBuilder()
            val a0 = sb.length
            sb.append("• ").append(title)
            sb.setSpan(ForegroundColorSpan(getColor(R.color.app_text)), a0, sb.length, 0)
            val meta = StringBuilder()
            val due = o.optString("due")
            if (due.length >= 10) meta.append(getString(R.string.meta_due, "")).append(due.substring(8, 10)).append('.')
                .append(due.substring(5, 7)).append('.').append(due.substring(2, 4))
            val nSubs = o.optJSONArray("subtasks")
            if (nSubs != null && nSubs.length() > 0) meta.append(" · ").append(getString(R.string.subs_mark, nSubs.length()))
            if (o.optString("kind") == "notify") {
                val rt = o.optString("remindTime")
                if (rt.isNotEmpty()) meta.append(getString(R.string.meta_remind, rt))
            }
            if (meta.isNotEmpty()) {
                val b0 = sb.length
                sb.append(meta)
                sb.setSpan(ForegroundColorSpan(getColor(R.color.app_muted)), b0, sb.length, 0)
            }
            val tv = TextView(this)
            tv.text = sb
            tv.textSize = 13f
            tv.maxLines = 1
            tv.ellipsize = TextUtils.TruncateAt.END
            tv.setPadding(0, dp(3), 0, dp(3))
            newList.addView(tv)
        }
        if (q.length() > shown) {
            val tv = TextView(this)
            tv.text = getString(R.string.more_tasks, q.length() - shown)
            tv.textSize = 12f
            tv.setTextColor(getColor(R.color.app_muted))
            tv.setPadding(0, dp(3), 0, 0)
            newList.addView(tv)
        }
        newList.visibility = View.VISIBLE
    }

    /** «Отправить файл на компьютер»: файлы уходят на сервер компьютера, затем — автосинхронизация. */
    private fun sendFilesToPc(uris: List<Uri>) {
        val base = store.pcUrl.trim().trimEnd('/')
        if (base.isEmpty()) {
            Toast.makeText(this, R.string.sync_no_pc, Toast.LENGTH_LONG).show()
            return
        }
        Toast.makeText(this, R.string.send_files_going, Toast.LENGTH_SHORT).show()
        Thread {
            var sent = 0
            var lastErr = ""
            for (u in uris) {
                try {
                    if (Sync.uploadFile(this, base, store, u)) sent++
                } catch (e: Exception) {
                    lastErr = e.message ?: e.javaClass.simpleName
                }
            }
            if (sent > 0) {
                try { Sync.perform(this, store) } catch (e: Exception) { }   // сразу синхронизация
            }
            runOnUiThread {
                Toast.makeText(this,
                    if (sent > 0) getString(R.string.send_files_done, sent, uris.size)
                    else getString(R.string.send_files_fail, lastErr),
                    Toast.LENGTH_LONG).show()
                showStatus()
                showFiles()
            }
        }.start()
    }

    /**
     * Файлы с компьютера — сразу и в фоне (06.10.26, просьба Ярослава): на экране мгновенно
     * появляются строки со статусами («Скачивается с компьютера…»), а сама загрузка идёт
     * отдельным потоком и не держит ни кнопку синхронизации, ни интерфейс.
     */
    private fun startFileSync(showToast: Boolean) {
        if (!::store.isInitialized) return
        Thread {
            var got = 0
            try {
                got = Sync.pullFiles(this, store) { runOnUiThread { showFiles() } }
            } catch (e: Exception) { }
            runOnUiThread {
                showFiles()
                if (showToast && got > 0) {
                    Toast.makeText(this, getString(R.string.files_got, got), Toast.LENGTH_SHORT).show()
                }
            }
        }.start()
    }

    /** Строки «Файлы с компьютера»: имя и место на диске; у тех, что ещё едут с компьютера, —
     *  статус загрузки (06.10.26, просьба Ярослава). Тап по готовому: открыть или папка. */
    private fun showFiles() {
        filesList.removeAllViews()
        val idx = Files.loadIndex(this)
        val done = ArrayList<String>()
        val queued = ArrayList<String>()
        val it = idx.keys()
        while (it.hasNext()) {
            val nm = it.next()
            val rec = idx.optJSONObject(nm) ?: continue
            if (rec.optBoolean("hidden")) continue          // скрытые не показываем
            if (rec.optString("state") == "queued") queued.add(nm) else done.add(nm)
        }
        if (done.isEmpty() && queued.isEmpty()) {
            filesList.visibility = View.GONE
            return
        }
        // Кто ещё едет — сверху: статусы должны быть на виду; готовые ниже, свежие первыми.
        queued.sortByDescending { idx.optJSONObject(it)?.optLong("ts") ?: 0L }
        done.sortByDescending { idx.optJSONObject(it)?.optLong("ts") ?: 0L }
        val names = queued + done
        val head = TextView(this)
        head.text = getString(R.string.files_header)
        head.textSize = 12f
        head.setTextColor(getColor(R.color.app_muted))
        head.setPadding(0, dp(6), 0, dp(2))
        filesList.addView(head)
        val shown = minOf(names.size, MAX_FILE_LINES)
        for (k in 0 until shown) {
            val name = names[k]
            val rec = idx.optJSONObject(name)
            val isQueued = rec?.optString("state") == "queued"
            val sb = SpannableStringBuilder()
            val a0 = sb.length
            sb.append("• ").append(name)
            sb.setSpan(ForegroundColorSpan(getColor(R.color.app_text)), a0, sb.length, 0)
            sb.append("\n")
            val b0 = sb.length
            val sub = if (isQueued)
                getString(if (Sync.fileBusy) R.string.file_downloading else R.string.file_waiting_pc)
            else
                rec?.optString("path") ?: Files.displayPath(name)
            sb.append(sub)
            sb.setSpan(ForegroundColorSpan(getColor(R.color.app_muted)), b0, sb.length, 0)
            val tv = TextView(this)
            tv.text = sb
            tv.textSize = 13f
            tv.setPadding(0, dp(4), 0, dp(4))
            if (!isQueued) {
                val path = rec?.optString("path") ?: Files.displayPath(name)
                tv.setOnClickListener { showFileDialog(name, path) }
            }
            val row = LinearLayout(this).apply {
                orientation = LinearLayout.HORIZONTAL
                gravity = Gravity.CENTER_VERTICAL
            }
            row.addView(tv, LinearLayout.LayoutParams(0, ViewGroup.LayoutParams.WRAP_CONTENT, 1f))
            if (!isQueued) {
                // Кнопка «Скрыть» (06.10.26, просьба Ярослава): убирает строку из списка,
                // сам файл остаётся в «Загрузки/PlannerTaTe».
                val btnHide = MaterialButton(this).apply {
                    text = getString(R.string.file_hide)
                    textSize = 12f
                    isAllCaps = false
                    minimumWidth = 0
                    minWidth = 0
                    setPadding(dp(8), dp(2), dp(8), dp(2))
                    setTextColor(getColor(R.color.app_muted))
                    backgroundTintList = ColorStateList.valueOf(android.graphics.Color.TRANSPARENT)
                    setOnClickListener { Files.hide(this@MainActivity, name); showFiles() }
                }
                row.addView(btnHide, LinearLayout.LayoutParams(
                    ViewGroup.LayoutParams.WRAP_CONTENT, ViewGroup.LayoutParams.WRAP_CONTENT))
            }
            filesList.addView(row)
        }
        if (names.size > shown) {
            val tv = TextView(this)
            tv.text = getString(R.string.files_more, names.size - shown)
            tv.textSize = 12f
            tv.setTextColor(getColor(R.color.app_muted))
            tv.setPadding(0, dp(3), 0, 0)
            filesList.addView(tv)
        }
        filesList.visibility = View.VISIBLE
    }

    /** Тап по файлу: сказать, где он лежит, и дать открыть. */
    private fun showFileDialog(name: String, path: String) {
        AlertDialog.Builder(this)
            .setTitle(name)
            .setMessage(getString(R.string.file_where_msg, path))
            .setPositiveButton(R.string.file_open) { _, _ ->
                if (!Files.open(this, name)) {
                    Toast.makeText(this, getString(R.string.file_open_fail, path), Toast.LENGTH_LONG).show()
                }
            }
            .setNeutralButton(R.string.file_open_folder) { _, _ ->
                if (!Files.openFolder(this)) {
                    Toast.makeText(this, getString(R.string.file_folder_fail, path), Toast.LENGTH_LONG).show()
                }
            }
            .setNegativeButton(R.string.file_close, null)
            .show()
    }

    private fun dp(v: Int): Int = (v * resources.displayMetrics.density).toInt()

    /** Разрешение на уведомления (Android 13+). Без него будильники сработают «в пустоту». */
    private fun askNotifications() {
        if (Build.VERSION.SDK_INT >= 33 &&
            checkSelfPermission(Manifest.permission.POST_NOTIFICATIONS) != PackageManager.PERMISSION_GRANTED) {
            requestPermissions(arrayOf(Manifest.permission.POST_NOTIFICATIONS), 1)
        }
    }

    /** Android 8–9 (до 10): для записи в «Загрузки» нужно разрешение; на новых Android не нужно. */
    private fun askLegacyStorage() {
        if (Build.VERSION.SDK_INT < 29 &&
            checkSelfPermission(Manifest.permission.WRITE_EXTERNAL_STORAGE) != PackageManager.PERMISSION_GRANTED) {
            requestPermissions(arrayOf(Manifest.permission.WRITE_EXTERNAL_STORAGE), 2)
        }
    }

    /** На Android 14+ всплывающие уведомления (экран будильника) надо разрешить отдельно. */
    private fun checkFullScreen() {
        if (Build.VERSION.SDK_INT < 34) {
            permHint.visibility = View.GONE
            return
        }
        val nm = getSystemService(NotificationManager::class.java)
        val ok = nm != null && nm.canUseFullScreenIntent()
        permHint.visibility = if (ok) View.GONE else View.VISIBLE
        if (!ok) {
            permHint.text = getString(R.string.perm_full_screen)
            permHint.setOnClickListener {
                try {
                    startActivity(Intent(Settings.ACTION_MANAGE_APP_USE_FULL_SCREEN_INTENT,
                        Uri.parse("package:$packageName")))
                } catch (e: Exception) {
                    startActivity(Intent(Settings.ACTION_APPLICATION_DETAILS_SETTINGS,
                        Uri.parse("package:$packageName")))
                }
            }
        }
    }

    /**
     * Подтянуть список устройств с компьютера в фоне (29.11.26): новые устройства должны
     * появляться в настройках сразу, а не только после полной синхронизации.
     */
    private fun refreshDevicesFromPc() {
        val base = store.pcUrl.trim().trimEnd('/')
        if (base.isEmpty()) return
        Thread {
            val arr = try { Sync.fetchDevices(base, store.accessKey) } catch (e: Exception) { null }
            if (!arr.isNullOrBlank()) store.devicesJson = arr
            runOnUiThread {
                try { fillDeviceSpinner(findViewById(R.id.spDevice)) } catch (e: Exception) { }
            }
        }.start()
    }

    // Список устройств в настройках: с ПК приходят «Смартфон», «Планшет» и свои
    // устройства («Смартфон 2»); выбранного может уже не быть — тогда показываем пометку.
    private fun fillDeviceSpinner(sp: Spinner) {
        val list = store.devices()
        val ids = ArrayList<String>()
        val labels = ArrayList<String>()
        for ((id, name, type) in list) {
            ids.add(id)
            labels.add(name.ifEmpty { getString(if (type == "tablet") R.string.device_tablet_lbl else R.string.device_phone_lbl) })
        }
        if (ids.isEmpty()) {                        // ПК ещё не присылал список — как раньше
            ids.add("phone"); labels.add(getString(R.string.device_phone_lbl))
            ids.add("tablet"); labels.add(getString(R.string.device_tablet_lbl))
        }
        if (!ids.contains(store.device)) {          // устройство убрали на компьютере
            ids.add(store.device)
            labels.add(getString(R.string.dev_missing, store.device))
        }
        devIds = ids
        sp.adapter = ArrayAdapter(this, android.R.layout.simple_spinner_item, labels).apply {
            setDropDownViewResource(android.R.layout.simple_spinner_dropdown_item)
        }
        sp.setSelection(devIds.indexOf(store.device).coerceAtLeast(0), false)
    }

    private fun showStatus() {
        checkFullScreen()
        // SpannableStringBuilder, а не StringBuilder: строку о покрытии будильников нужно
        // подсветить, когда расписание подходит к концу (29.11.26).
        val s = SpannableStringBuilder()
        s.append(if (store.lastSync.isEmpty()) getString(R.string.status_init)
                 else getString(R.string.sync_prefix, store.lastSync))
        if (store.queueCount() > 0) s.append("\n").append(getString(R.string.queue_waiting, store.queueCount()))
        Alarms.nextText(store)?.let { s.append("\n").append(getString(R.string.nearest_prefix, it)) }
        s.append("\n").append(getString(R.string.autosync_line,
            AutoSync.HOURS.joinToString(", ") { String.format("%02d:00", it) }, AutoSync.nextAtText()))
        // До какой даты расписаны будильники. Раньше телефон молча упирался в предел
        // поставленных будильников, и напоминания переставали звонить без всякого сообщения.
        val cover = try { Alarms.coverageUntil(store) } catch (e: Exception) { null }
        if (cover != null) {
            val daysLeft = try {
                ChronoUnit.DAYS.between(LocalDate.now(), LocalDate.parse(cover))
            } catch (e: Exception) { Long.MAX_VALUE }
            val pretty = cover.substring(8, 10) + "." + cover.substring(5, 7) + "." + cover.substring(2, 4)
            s.append("\n")
            val from = s.length
            s.append(getString(if (daysLeft < 7) R.string.alarms_until_soon else R.string.alarms_until, pretty))
            if (daysLeft < 7) s.setSpan(ForegroundColorSpan(getColor(R.color.warn)), from, s.length, 0)
        } else if (store.hasSchedule()) {
            s.append("\n")
            val from = s.length
            s.append(getString(R.string.alarms_none))
            s.setSpan(ForegroundColorSpan(getColor(R.color.warn)), from, s.length, 0)
        }
        if (store.lastResult.isNotEmpty()) s.append("\n").append(store.lastResult)
        status.text = s
    }

    /**
     * QR-код установки открывает приложение ссылкой plannertate://setup?host=..&port=..&key=..&device=..
     * — подставляем адрес компьютера, ключ и тип устройства, чтобы ничего не вводить руками
     * (если приложение ещё не стояло, ключ всё равно придётся ввести: до установки Android ссылку
     * приложению не отдаёт — 04.10.26).
     */
    private fun applySetupIntent(intent: Intent?) {
        val d = intent?.data ?: return
        if (d.scheme != "plannertate" || d.host != "setup") return
        val host = (d.getQueryParameter("host") ?: "").trim()
        if (host.isEmpty()) return
        val port = (d.getQueryParameter("port") ?: "5001").trim().ifEmpty { "5001" }
        val key = (d.getQueryParameter("key") ?: "").trim()
        val dev = d.getQueryParameter("device") ?: "phone"
        store.pcUrl = "http://$host:$port"
        if (key.isNotEmpty()) store.accessKey = key
        // QR может нести и своё устройство (d3, d4, …) — сохраняем id как есть (29.11.26).
        store.device = dev.trim().lowercase().ifEmpty { "phone" }
        findViewById<EditText>(R.id.addrEdit).setText(store.pcUrl)
        findViewById<EditText>(R.id.keyEdit).setText(store.accessKey)
        fillDeviceSpinner(findViewById(R.id.spDevice))
        Toast.makeText(this, R.string.setup_applied, Toast.LENGTH_LONG).show()
    }

    override fun onNewIntent(intent: Intent) {
        super.onNewIntent(intent)
        setIntent(intent)
        if (::store.isInitialized) applySetupIntent(intent)
    }
}
