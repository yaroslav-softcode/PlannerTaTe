package com.plannertate.phone

import android.content.Context
import androidx.appcompat.app.AppCompatDelegate
import androidx.core.os.LocaleListCompat
import org.json.JSONArray
import org.json.JSONObject
import java.io.File

/**
 * Всё, что приложение хранит на телефоне:
 *  - адрес компьютера и итог последней синхронизации (SharedPreferences),
 *  - скачанная копия страницы (files/site),
 *  - данные графа (files/graph.json) и расписание напоминаний (files/schedule.json),
 *  - очередь задач, созданных на телефоне (SharedPreferences, ключ queue).
 * Ничего из этого не отправляется никуда, кроме компьютера Ярослава.
 */
class Store(val ctx: Context) {
    private val prefs = ctx.getSharedPreferences("plannertate", Context.MODE_PRIVATE)

    var pcUrl: String
        get() = prefs.getString("pc_url", DEFAULT_PC) ?: DEFAULT_PC
        set(v) { prefs.edit().putString("pc_url", v.trim().trimEnd('/')).apply() }

    /**
     * Ключ доступа к компьютеру (03.10.26). Сервер пускает сеть только с этим ключом:
     * раньше любой в той же сети читал и переписывал граф. Вводится один раз на главном
     * экране, лежит на компьютере в PlannerTaTe/access_key.txt. Храним в верхнем регистре,
     * потому что ключ такой и есть.
     */
    var accessKey: String
        get() = prefs.getString("access_key", "") ?: ""
        set(v) { prefs.edit().putString("access_key", v.trim().uppercase()).apply() }

    /**
     * Это телефон или планшет (04.10.26). У напоминания теперь три канала (ПК / телефон / планшет),
     * а устройств два — телефон берёт из расписания только «phone», планшет только «tablet».
     * Ставится из QR-кода установки, меняется в настройках на главном экране.
     *
     * 29.11.26: на компьютере можно добавить СВОИ устройства (id d3, d4, …, имя и тип —
     * смартфон/планшет). Здесь хранится выбранный id как есть — ограничения «phone/tablet»
     * больше нет, иначе телефон не смог бы стать «Смартфоном 2».
     */
    var device: String
        get() = prefs.getString("device", "phone") ?: "phone"
        set(v) {
            val id = v.trim().lowercase()
            prefs.edit().putString("device", id.ifEmpty { "phone" }).apply()
        }

    /** Список устройств с компьютера: JSON [{"id","type","name"}]. Обновляется синхронизацией. */
    var devicesJson: String
        get() = prefs.getString("devices", "[]") ?: "[]"
        set(v) { prefs.edit().putString("devices", if (v.isBlank()) "[]" else v).apply() }

    /** Разбор списка устройств: пары (id, подпись, тип). Пустой список — ПК ещё не отвечал. */
    fun devices(): List<Triple<String, String, String>> {
        val out = ArrayList<Triple<String, String, String>>()
        try {
            val arr = org.json.JSONArray(devicesJson)
            for (i in 0 until arr.length()) {
                val o = arr.optJSONObject(i) ?: continue
                val id = o.optString("id").trim().lowercase()
                if (id.isEmpty()) continue
                out.add(Triple(id, o.optString("name").trim(), o.optString("type", "phone")))
            }
        } catch (e: Exception) { }
        return out
    }

    /**
     * Режим звука напоминаний (просьба Ярослава 09.10.26): кнопка в шапке листает ТРИ состояния —
     *   MODE_ALARM — звонят мелодией будильника (как раньше, значение по умолчанию);
     *   MODE_BELL  — один раз звуком уведомления (колокольчик);
     *   MODE_MUTED — без звука (зачехлённый колокольчик), экран будильника всё равно открывается.
     * Прежний флаг silent_sound (06.10.26) мигрирует в MODE_MUTED, привычка не теряется.
     */
    var notifyMode: Int
        get() = prefs.getInt("notify_mode",
            if (prefs.getBoolean("silent_sound", false)) MODE_MUTED else MODE_ALARM)
        set(v) { prefs.edit().putInt("notify_mode", v).apply() }

    /**
     * Показывать ли блок настроек (адрес, ключ, язык). По умолчанию он развёрнут только пока
     * что-то не заполнено: у настроенного приложения он свёрнут и не мешает (просьба Ярослава 03.10.26).
     */
    var settingsOpen: Boolean
        get() = prefs.getBoolean("settings_open", pcUrl.isBlank() || accessKey.isBlank())
        set(v) { prefs.edit().putBoolean("settings_open", v).apply() }

    /** Язык приложения: "ru" или "en". По умолчанию — как на телефоне; дальше решает пользователь. */
    var lang: String
        get() = prefs.getString("lang", if (java.util.Locale.getDefault().language == "en") "en" else "ru") ?: "ru"
        set(v) { prefs.edit().putString("lang", if (v == "en") "en" else "ru").apply() }

    /**
     * Тема оформления, снятая с компьютера (03.10.26, просьба Ярослава): приходит при
     * синхронизации, и планировщик открывается в ней. Пусто — ещё ни разу не приходила.
     */
    var theme: String
        get() = prefs.getString("theme", "") ?: ""
        set(v) { prefs.edit().putString("theme", v.trim()).apply() }

    /**
     * Пользователь сам выбрал тему НА ТЕЛЕФОНЕ (05.10.26, просьба Ярослава): тогда тему с
     * компьютера больше не навязываем — выбирать её на телефоне можно спокойно, она останется.
     */
    var themeManual: Boolean
        get() = prefs.getBoolean("theme_manual", false)
        set(v) { prefs.edit().putBoolean("theme_manual", v).apply() }

    /**
     * Какую тему мы САМИ последний раз вписали в страницу планировщика (05.10.26). Нужна, чтобы
     * отличить «пользователь выбрал тему на телефоне» от «страница ещё не получила тему
     * компьютера»: у пользователя страница отличается от этой записи, а не от темы сервера.
     */
    var themeApplied: String
        get() = prefs.getString("theme_applied", "") ?: ""
        set(v) { prefs.edit().putString("theme_applied", v.trim()).apply() }

    /**
     * Настройки «Своей» темы с компьютера (03.10.26, нашёл Ярослав): палитра, шрифт, жирность,
     * заглавные. Храним как есть — строка JSON, её же кладём в память страницы-планировщика.
     */
    var themeCustom: String
        get() = prefs.getString("theme_custom", "") ?: ""
        set(v) { prefs.edit().putString("theme_custom", v).apply() }

    var lastSync: String
        get() = prefs.getString("last_sync", "") ?: ""
        set(v) { prefs.edit().putString("last_sync", v).apply() }

    var lastResult: String
        get() = prefs.getString("last_result", "") ?: ""
        set(v) { prefs.edit().putString("last_result", v).apply() }

    val siteDir: File get() = File(ctx.filesDir, "site")
    val graphFile: File get() = File(ctx.filesDir, "graph.json")
    val scheduleFile: File get() = File(ctx.filesDir, "schedule.json")

    fun queue(): JSONArray = JSONArray(prefs.getString("queue", "[]") ?: "[]")
    fun setQueue(a: JSONArray) { prefs.edit().putString("queue", a.toString()).apply() }
    fun addTask(o: JSONObject) { val a = queue(); a.put(o); setQueue(a) }
    fun queueCount(): Int = queue().length()

    /** Ключи поставленных будильников — чтобы снять прежние перед новым планом. */
    fun alarmKeys(): List<Int> {
        val a = prefs.getString("alarm_keys", "") ?: ""
        if (a.isEmpty()) return emptyList()
        return a.split(",").mapNotNull { it.trim().toIntOrNull() }
    }

    fun setAlarmKeys(keys: List<Int>) {
        prefs.edit().putString("alarm_keys", keys.joinToString(",")).apply()
    }

    fun hasSite(): Boolean = File(siteDir, "index.html").exists()
    fun graphText(): String = if (graphFile.exists()) graphFile.readText() else "{}"
    fun scheduleText(): String = if (scheduleFile.exists()) scheduleFile.readText() else "{\"items\":[]}"
    /** Был ли хоть один удачный обмен с компьютером (файл расписания существует). */
    fun hasSchedule(): Boolean = scheduleFile.exists()

    // Адрес компьютера у каждого пользователя свой (другой вайфай, другой номер), поэтому
    // по умолчанию он пустой: при первом запуске приложение ищет компьютер в сети само.
    // см. Discovery.findPc() и кнопку «Найти компьютер в сети» на главном экране.
    companion object {
        const val DEFAULT_PC = ""     // адрес находит Discovery.findPc()

        /** Три состояния кнопки сигнала в шапке (09.10.26). */
        const val MODE_ALARM = 0   // будильник: зацикленная мелодия будильника (по умолчанию)
        const val MODE_BELL = 1    // колокольчик: один раз звук уведомления
        const val MODE_MUTED = 2   // тихо: ни звука, ни вибрации

        /**
         * Применить выбранный язык. Зовётся В НАЧАЛЕ onCreate каждого экрана: смена языка —
         * это пересоздание экрана, и если применить позже, часть строк останется на старом языке.
         */
        fun applyLang(ctx: Context) {
            val code = Store(ctx).lang
            AppCompatDelegate.setApplicationLocales(LocaleListCompat.forLanguageTags(code))
        }
    }
}
