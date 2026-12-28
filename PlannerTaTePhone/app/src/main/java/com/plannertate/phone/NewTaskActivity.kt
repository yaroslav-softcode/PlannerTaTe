package com.plannertate.phone

import android.app.DatePickerDialog
import android.app.TimePickerDialog
import android.os.Bundle
import android.view.View
import android.widget.ArrayAdapter
import android.widget.EditText
import android.widget.Spinner
import android.widget.Toast
import androidx.appcompat.app.AppCompatActivity
import com.google.android.material.button.MaterialButton
import com.google.android.material.checkbox.MaterialCheckBox
import org.json.JSONArray
import org.json.JSONObject
import java.util.Calendar

/**
 * Новая запись с телефона: задача или напоминание.
 * Галочка «Напоминание» превращает запись в напоминание и добавляет время —
 * на компьютере такая карточка станет напоминанием с тем же временем,
 * а телефон поставит по ней будильник (расписание считает компьютер).
 */
class NewTaskActivity : AppCompatActivity() {
    private lateinit var store: Store
    private var due = ""          // храним 2026-10-05 — так же, как панель
    private var remind = ""       // храним 21:30 — так же, как панель
    private var remindDue = ""    // дата напоминания (2026-10-05), может отличаться от срока
    private var voiceTitleRu: VoiceInput? = null
    private var voiceTitleEn: VoiceInput? = null
    private var voiceDescRu: VoiceInput? = null
    private var voiceDescEn: VoiceInput? = null

    override fun onCreate(savedInstanceState: Bundle?) {
        Store.applyLang(this)
        super.onCreate(savedInstanceState)
        setContentView(R.layout.activity_new_task)
        store = Store(this)

        val title = findViewById<EditText>(R.id.titleEdit)
        val desc = findViewById<EditText>(R.id.descEdit)
        val spinner = findViewById<Spinner>(R.id.statusSpinner)
        val subsEdit = findViewById<EditText>(R.id.subsEdit)
        val dueEdit = findViewById<EditText>(R.id.dueEdit)
        val chk = findViewById<MaterialCheckBox>(R.id.chkRemind)
        val remindEdit = findViewById<EditText>(R.id.remindEdit)
        val remindDateEdit = findViewById<EditText>(R.id.remindDateEdit)
        val repeatSpinner = findViewById<Spinner>(R.id.repeatSpinner)
        val chkPhone = findViewById<MaterialCheckBox>(R.id.chkPhone)
        val chkPc = findViewById<MaterialCheckBox>(R.id.chkPc)
        val chkTablet = findViewById<MaterialCheckBox>(R.id.chkTablet)
        // Голосовой ввод (28.12.26): у названия и описания свои микрофоны RU и EN.
        voiceTitleRu = VoiceInput(this, title, findViewById(R.id.btnMicTitleRu), findViewById(R.id.icMicTitleRu), "ru").also { it.attach() }
        voiceTitleEn = VoiceInput(this, title, findViewById(R.id.btnMicTitleEn), findViewById(R.id.icMicTitleEn), "en").also { it.attach() }
        voiceDescRu = VoiceInput(this, desc, findViewById(R.id.btnMicDescRu), findViewById(R.id.icMicDescRu), "ru").also { it.attach() }
        voiceDescEn = VoiceInput(this, desc, findViewById(R.id.btnMicDescEn), findViewById(R.id.icMicDescEn), "en").also { it.attach() }

        spinner.adapter = ArrayAdapter(this, android.R.layout.simple_spinner_dropdown_item,
            resources.getStringArray(R.array.status_values))
    // По умолчанию «Ожидает» — так задача и заводится; список же идёт в том же порядке,
    // что на компьютере (— , Готово, В работе, Ожидает, Проблема).
    val statusKeys = resources.getStringArray(R.array.status_keys)
    spinner.setSelection(statusKeys.indexOf("waiting").coerceAtLeast(0), false)

        // Повторение — те же значения, что в панели карточки на компьютере.
        repeatSpinner.adapter = ArrayAdapter(this, android.R.layout.simple_spinner_dropdown_item,
            resources.getStringArray(R.array.repeat_labels))
        // По умолчанию включены ВСЕ ТРИ канала (просьба Ярослава 06.10.26): напоминание придёт
        // и на это устройство, и на компьютер, и на второе стандартное устройство.
        // 29.11.26: «это устройство» — сохранённый id (может быть своим: d3 «Смартфон 2»),
        // а вторая галочка — стандартное устройство ДРУГОГО типа.
        val myDev = store.device
        val otherDev = if (myDev == "tablet") "phone" else "tablet"
        chkPhone.text = getString(R.string.device_label)
        chkTablet.text = getString(if (otherDev == "phone") R.string.device_phone_lbl else R.string.device_tablet_lbl)
        chkPhone.isChecked = true
        chkTablet.isChecked = true
        chkPc.isChecked = true

        val remViews = arrayOf<View>(remindDateEdit, remindEdit, repeatSpinner, chkPhone, chkTablet, chkPc)
        fun setReminderFields(on: Boolean) { for (v in remViews) timeFieldEnabled(v, on) }
        setReminderFields(false)
        chk.setOnCheckedChangeListener { _, on ->
            setReminderFields(on)
            if (on) {
                if (remindDue.isEmpty()) {                       // по умолчанию — срок задачи
                    remindDue = if (due.isNotEmpty()) due else todayISO()
                    remindDateEdit.setText(showDate(remindDue))
                }
                if (remind.isEmpty()) openTimePicker(remindEdit)
            }
        }
        remindEdit.setOnClickListener { if (chk.isChecked) openTimePicker(remindEdit) }
        remindDateEdit.setOnClickListener { if (chk.isChecked) openDatePicker(remindDateEdit, true) }
        dueEdit.setOnClickListener { openDatePicker(dueEdit) }

        // Пришли по плитке «Напоминание» (23.11.26): сразу ставим галочку и время 21:00,
        // чтобы не открывался диалог выбора времени при создании.
        if (intent.getBooleanExtra("reminder", false) && !chk.isChecked) {
            remind = "21:00"
            remindEdit.setText(remind)
            if (remindDue.isEmpty()) {
                remindDue = if (due.isNotEmpty()) due else todayISO()
                remindDateEdit.setText(showDate(remindDue))
            }
            chk.isChecked = true
        }

        findViewById<MaterialButton>(R.id.btnSave).setOnClickListener {
            val t = title.text.toString().trim()
            if (t.isEmpty()) {
                Toast.makeText(this, R.string.fill_title, Toast.LENGTH_SHORT).show()
                return@setOnClickListener
            }
            if (chk.isChecked && due.isEmpty() && remindDue.isEmpty()) {
                Toast.makeText(this, R.string.need_due, Toast.LENGTH_LONG).show()
                return@setOnClickListener
            }
            val o = JSONObject()
            o.put("title", t)
            o.put("description", desc.text.toString().trim())
            o.put("status", statusKeys[spinner.selectedItemPosition])
            o.put("due", due)
            // Устройство (06.10.26): по нему задача на компьютере привязывается к своей панели.
            // 29.11.26: это может быть своё устройство (d3, «Смартфон 2») — отправляем его id.
            o.put("device", myDev)
            // Подзадачи: каждая непустая строка поля — отдельная карточка, привязанная к задаче
            // (ровно как поле «Подзадачи» в панели карточки на компьютере).
            val subs = JSONArray()
            for (line in subsEdit.text.toString().split("\n")) if (line.trim().isNotEmpty()) subs.put(line.trim())
            if (subs.length() > 0) o.put("subtasks", subs)
            if (chk.isChecked) {
                o.put("kind", "notify")
                o.put("remindDate", remindDue.ifEmpty { due })     // своя дата напоминания
                o.put("remindTime", if (remind.isEmpty()) "09:00" else remind)
                // Значения частот берём из ресурса (repeat_values) — там же, где подписи,
                // иначе после добавления «ежегодно» индексы спиннера разъедутся со значениями.
                val repeatValues = resources.getStringArray(R.array.repeat_values)
                o.put("repeatMode", repeatValues[repeatSpinner.selectedItemPosition])
                val ch = JSONArray()                               // куда придёт — компьютер читает сам
                if (chkPhone.isChecked) ch.put(myDev)               // это устройство (29.11.26)
                if (chkTablet.isChecked) ch.put(otherDev)           // второе стандартное устройство
                if (chkPc.isChecked) ch.put("pc")
                if (ch.length() == 0) ch.put(myDev)                 // хотя бы один канал
                o.put("channels", ch)
            }
            store.addTask(o)
            // Будильник своим напоминаниям ставим СРАЗУ, не дожидаясь синхронизации (04.10.26).
            try { Alarms.reschedule(this, store) } catch (e: Exception) { }
            Toast.makeText(this, getString(R.string.saved_to_queue, store.queueCount()), Toast.LENGTH_LONG).show()
            finish()
        }
        findViewById<MaterialButton>(R.id.btnCancel).setOnClickListener { finish() }
    }

    override fun onPause() {
        super.onPause()
        voiceTitleRu?.stopIfBusy()
        voiceTitleEn?.stopIfBusy()
        voiceDescRu?.stopIfBusy()
        voiceDescEn?.stopIfBusy()
    }

    override fun onDestroy() {
        voiceTitleRu?.stopIfBusy()
        voiceTitleEn?.stopIfBusy()
        voiceDescRu?.stopIfBusy()
        voiceDescEn?.stopIfBusy()
        super.onDestroy()
    }

    /** Поля напоминания гаснут, пока галочка «Напоминание» не стоит. */
    private fun timeFieldEnabled(v: View, on: Boolean) {
        v.isEnabled = on
        v.alpha = if (on) 1f else 0.45f
    }

    private fun todayISO(): String {
        val c = Calendar.getInstance()
        return String.format("%04d-%02d-%02d", c.get(Calendar.YEAR), c.get(Calendar.MONTH) + 1, c.get(Calendar.DAY_OF_MONTH))
    }

    /** 2026-10-05 -> 05.10.26 — так показывает панель. */
    private fun showDate(iso: String): String =
        if (iso.length >= 10) "${iso.substring(8, 10)}.${iso.substring(5, 7)}.${iso.substring(2, 4)}" else iso

    private fun openDatePicker(field: EditText, forReminder: Boolean = false) {
        val c = Calendar.getInstance()
        DatePickerDialog(this, { _, y, m, d ->
            val iso = String.format("%04d-%02d-%02d", y, m + 1, d)
            if (forReminder) remindDue = iso else due = iso
            field.setText(String.format("%02d.%02d.%02d", d, m + 1, y % 100))
        }, c.get(Calendar.YEAR), c.get(Calendar.MONTH), c.get(Calendar.DAY_OF_MONTH)).show()
    }

    /** Время показываем в 24-часовом виде — как в панели на компьютере. */
    private fun openTimePicker(field: EditText) {
        val h = remind.takeIf { it.length == 5 }?.substring(0, 2)?.toIntOrNull() ?: 9
        val mi = remind.takeIf { it.length == 5 }?.substring(3)?.toIntOrNull() ?: 0
        TimePickerDialog(this, { _, hh, mm ->
            remind = String.format("%02d:%02d", hh, mm)
            field.setText(remind)
        }, h, mi, true).show()
    }
}
