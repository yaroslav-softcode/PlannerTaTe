package com.plannertate.phone

import android.content.Context
import android.net.Uri
import org.json.JSONArray
import org.json.JSONObject
import java.io.File
import java.net.HttpURLConnection
import java.net.URL
import java.text.SimpleDateFormat
import java.util.Date
import java.util.HashSet
import java.util.Locale

/**
 * Одна синхронизация с компьютером. Что делает по порядку:
 *   1) скачивает свежую копию страницы (index.html + все assets, на которые он ссылается);
 *   2) скачивает данные графа и расписание напоминаний;
 *   3) отправляет на компьютер задачи, созданные на телефоне (и стирает только отправленные);
 *   4) если что-то уехало — перечитывает данные, чтобы новая задача появилась и в офлайн-копии.
 * Частоты напоминаний НЕ пересчитываются на телефоне: компьютер присылает готовые даты
 * срабатываний, телефон только ставит по ним будильники (одна правда, а не две).
 */
object Sync {
    /** Ключ доступа текущей синхронизации — берётся из настроек в run(). */
    private var key: String = ""

    /** Контекст текущей синхронизации: нужен, чтобы тексты ошибок брались из ресурсов (ru/en). */
    private var ctxRef: Context? = null

    private fun s(id: Int, vararg a: Any): String = ctxRef?.getString(id, *a) ?: ""

    private fun open(url: String, method: String, timeout: Int): HttpURLConnection {
        val c = URL(url).openConnection() as HttpURLConnection
        c.requestMethod = method
        c.connectTimeout = timeout
        c.readTimeout = timeout
        c.instanceFollowRedirects = true
        // Ключ доступа: сервер закрыт для сети, свой компьютер он узнаёт сам (03.10.26)
        c.setRequestProperty("X-Plannertate-Key", key)
        return c
    }

    private fun body(c: HttpURLConnection): String {
        val code = c.responseCode
        val s = (if (code in 200..299) c.inputStream else c.errorStream)?.readBytes()?.toString(Charsets.UTF_8) ?: ""
        if (code == 401) throw RuntimeException(s(R.string.sync_need_key))
        if (code !in 200..299) throw RuntimeException(s(R.string.sync_pc_answer, code))
        return s
    }

    fun text(base: String, path: String, timeout: Int = 8000): String {
        val c = open(base + path, "GET", timeout)
        try { return body(c) } finally { c.disconnect() }
    }

    /**
     * Быстро забрать список устройств с компьютера (29.11.26). Нужно, чтобы новые устройства
     * («Смартфон 2» и т.п.) появлялись в настройках сразу, без полной синхронизации.
     * Возвращает JSON-массив устройств либо null.
     */
    fun fetchDevices(base: String, accessKey: String): String? {
        key = accessKey
        return try {
            val j = JSONObject(text(base.trimEnd('/'), "/api/devices", 6000))
            j.optJSONArray("devices")?.toString()
        } catch (e: Exception) { null }
    }

    fun bytes(base: String, path: String, timeout: Int = 25000): ByteArray {
        val c = open(base + path, "GET", timeout)
        try {
            if (c.responseCode !in 200..299) throw RuntimeException(s(R.string.sync_file_fail, c.responseCode))
            return c.inputStream.readBytes()
        } finally { c.disconnect() }
    }

    fun postJson(base: String, path: String, json: String, timeout: Int = 12000): String {
        val c = open(base + path, "POST", timeout)
        try {
            c.doOutput = true
            c.setRequestProperty("Content-Type", "application/json; charset=utf-8")
            c.outputStream.use { it.write(json.toByteArray(Charsets.UTF_8)) }
            return body(c)
        } finally { c.disconnect() }
    }

    fun run(ctx: Context, store: Store): String {
        ctxRef = ctx
        val base = store.pcUrl.trim().trimEnd('/')
        if (base.isEmpty()) throw RuntimeException(s(R.string.sync_no_pc))
        key = store.accessKey          // введён один раз на главном экране
        val siteDir = store.siteDir.also { it.mkdirs() }

        // 1) копия страницы
        val index = text(base, "/")
        File(siteDir, "index.html").writeText(index)
        var files = 1
        for (rel in Regex("assets/[A-Za-z0-9._-]+").findAll(index).map { it.value }.toSet()) {
            val f = File(siteDir, rel)
            f.parentFile?.mkdirs()
            f.writeBytes(bytes(base, "/$rel"))
            files++
        }

        // 2) данные и расписание
        store.graphFile.writeText(text(base, "/api/load"))
        // Картинки карточек (07.10.26): в графе теперь ссылки /images/<хэш>.jpg, а не data-URL.
        // Забираем их к себе, иначе офлайн-копия рисовала бы пустые карточки.
        pullImages(base, siteDir, store)
        val schedule = JSONObject(text(base, "/api/reminders/export"))
        store.scheduleFile.writeText(schedule.toString())
        // Список устройств с компьютера (29.11.26): «Смартфон», «Планшет» и СВОИ устройства,
        // добавленные на ПК. Сервер прежней сборки такого адреса не знает — не падаем.
        try {
            val dv = JSONObject(text(base, "/api/devices", 5000))
            val arr = dv.optJSONArray("devices")
            if (arr != null) store.devicesJson = arr.toString()
        } catch (e: Exception) { }
        // Тема, выбранная на компьютере (03.10.26): телефону её иначе не видно. Сервер прежней
        // сборки такого адреса не знает — тогда просто остаётся прежняя тема, и синхронизация
        // из-за этого не падает.
        try {
            val ui = JSONObject(text(base, "/api/ui_state", 5000))
            val th = ui.optString("theme").trim()
            // Если тему выбрали НА ТЕЛЕФОНЕ — тема компьютера её больше не заменяет (05.10.26).
            if (th.isNotEmpty() && !store.themeManual) store.theme = th
            // Настройки «Своей» темы: без них на телефоне она открывалась пустой
            val cu = ui.optJSONObject("custom")
            if (cu != null && cu.length() > 0) store.themeCustom = cu.toString()
        } catch (e: Exception) { }
        val items = schedule.optJSONArray("items")
        // Пишем, сколько напоминаний придёт ИМЕННО на это устройство (телефон/планшет),
        // а не всего в расписании (04.10.26).
        var myReminders = 0
        if (items != null) {
            val dev = store.device
            for (i in 0 until items.length()) {
                val ch = items.getJSONObject(i).optJSONArray("channels")
                if (ch == null) { myReminders++; continue }
                for (j in 0 until ch.length()) if (ch.optString(j) == dev) { myReminders++; break }
            }
        }

        // Файлы с компьютера тут НЕ качаются (06.10.26, просьба Ярослава): их забирает
        // отдельный фоновый поток со статусами на экране (startFileSync в MainActivity),
        // чтобы кнопка «Синхронизировать» не ждала большие файлы.

        // 3) отправить накопленное (не отправленное остаётся в телефоне)
        val q = store.queue()
        val left = JSONArray()
        var sent = 0
        for (i in 0 until q.length()) {
            val t = q.getJSONObject(i)
            try { postJson(base, "/api/task/add", t.toString()); sent++ } catch (e: Exception) { left.put(t) }
        }
        store.setQueue(left)
        if (sent > 0) {
            store.graphFile.writeText(text(base, "/api/load"))
            // И расписание: только что отправленное напоминание должно сразу попасть в будильники,
            // а не ждать следующей синхронизации (04.10.26).
            store.scheduleFile.writeText(text(base, "/api/reminders/export"))
        }

        return s(R.string.sync_result, files, myReminders, sent, left.length())
    }

    /**
     * Скачать картинки карточек, на которые ссылается граф (07.10.26): в графе лежат
     * ссылки /images/<хэш>.jpg, а сами файлы живут в папке blobs на компьютере. Кладём их
     * в siteDir/images — WebView раздаёт их по тому же пути. Уже скачанное не трогаем
     * (имя файла = хэш содержимого, повторная загрузка бессмысленна).
     */
    private fun pullImages(base: String, siteDir: File, store: Store) {
        try {
            val graph = JSONObject(store.graphText())
            val nodes = graph.optJSONArray("nodes") ?: return
            val dir = File(siteDir, "images").also { it.mkdirs() }
            val want = HashSet<String>()
            for (i in 0 until nodes.length()) {
                val img = nodes.getJSONObject(i).optString("image")
                if (img.startsWith("/images/")) want.add(img.substringAfterLast('/'))
            }
            for (nm in want) {
                if (!nm.matches(Regex("[0-9a-f]{8,64}\\.(jpg|png|gif|webp)"))) continue
                val f = File(dir, nm)
                if (f.exists()) continue
                try { f.writeBytes(bytes(base, "/images/" + nm)) } catch (e: Exception) { }
            }
        } catch (e: Exception) { }
    }

    /** Имя файла из системного выбора (SAF): как файл называется для человека. */
    fun pickedName(ctx: Context, uri: Uri): String {
        try {
            ctx.contentResolver.query(uri,
                arrayOf(android.provider.OpenableColumns.DISPLAY_NAME), null, null, null)?.use { c ->
                if (c.moveToFirst()) {
                    val n = c.getString(0)
                    if (!n.isNullOrBlank()) return n
                }
            }
        } catch (e: Exception) { }
        return uri.lastPathSegment?.substringAfterLast('/') ?: "file"
    }

    /**
     * Отправить один файл на компьютер — то же, что перетаскивание файла на плитку устройства
     * в веб-панели, только в обратную сторону. true — компьютер принял.
     */
    fun uploadFile(ctx: Context, base: String, store: Store, uri: Uri): Boolean {
        ctxRef = ctx
        key = store.accessKey
        val name = pickedName(ctx, uri)
            .replace("\"", "_").replace("\r", "").replace("\n", "").ifBlank { "file" }
        val c = open(base.trimEnd('/') + "/api/device/upload?device=" + store.device, "POST", 60000)
        try {
            val boundary = "----plannertate" + System.currentTimeMillis()
            c.doOutput = true
            c.setRequestProperty("Content-Type", "multipart/form-data; boundary=" + boundary)
            c.outputStream.use { out ->
                out.write(("--" + boundary + "\r\n").toByteArray(Charsets.UTF_8))
                out.write(("Content-Disposition: form-data; name=\"file\"; filename=\"" + name + "\"\r\n")
                    .toByteArray(Charsets.UTF_8))
                out.write("Content-Type: application/octet-stream\r\n\r\n".toByteArray(Charsets.UTF_8))
                ctx.contentResolver.openInputStream(uri)?.use { it.copyTo(out) }
                    ?: throw RuntimeException("не прочитать файл")
                out.write("\r\n".toByteArray(Charsets.UTF_8))
                out.write(("--" + boundary + "--\r\n").toByteArray(Charsets.UTF_8))
            }
            val resp = body(c)
            return resp.contains("\"status\": \"ok\"") || resp.contains("\"status\":\"ok\"")
        } finally {
            c.disconnect()
        }
    }

    /**
     * Отправить файл В ЧАТ с Hermes (06.10.26, просьба Ярослава): файл ложится на компьютер
     * (папка hermes_files рядом с graph.json), а в ленте чата появляется строка «Файл: имя».
     */
    fun uploadChatFile(ctx: Context, base: String, store: Store, uri: Uri,
                       endpoint: String = "/api/hermes/attach"): Boolean {
        ctxRef = ctx
        key = store.accessKey
        val name = pickedName(ctx, uri)
            .replace("\"", "_").replace("\r", "").replace("\n", "").ifBlank { "file" }
        val c = open(base.trimEnd('/') + endpoint, "POST", 60000)
        try {
            val boundary = "----plannertate" + System.currentTimeMillis()
            c.doOutput = true
            c.setRequestProperty("Content-Type", "multipart/form-data; boundary=" + boundary)
            c.outputStream.use { out ->
                out.write(("--" + boundary + "\r\n").toByteArray(Charsets.UTF_8))
                out.write(("Content-Disposition: form-data; name=\"device\"\r\n\r\n" + store.device + "\r\n")
                    .toByteArray(Charsets.UTF_8))
                out.write(("--" + boundary + "\r\n").toByteArray(Charsets.UTF_8))
                out.write(("Content-Disposition: form-data; name=\"file\"; filename=\"" + name + "\"\r\n")
                    .toByteArray(Charsets.UTF_8))
                out.write("Content-Type: application/octet-stream\r\n\r\n".toByteArray(Charsets.UTF_8))
                ctx.contentResolver.openInputStream(uri)?.use { it.copyTo(out) }
                    ?: throw RuntimeException("не прочитать файл")
                out.write("\r\n".toByteArray(Charsets.UTF_8))
                out.write(("--" + boundary + "--\r\n").toByteArray(Charsets.UTF_8))
            }
            val resp = body(c)
            return resp.contains("\"status\": \"ok\"") || resp.contains("\"status\":\"ok\"")
        } finally {
            c.disconnect()
        }
    }

    /** Идёт ли сейчас загрузка файлов — для строк-статусов на экране (06.10.26). */
    @Volatile
    var fileBusy: Boolean = false
        private set

    /**
     * Забрать с компьютера новые файлы — ОТДЕЛЬНО от основной синхронизации (06.10.26, просьба
     * Ярослава: «чтобы сразу показывала статусы, а загрузка шла в фоне»). Вызывать в фоновом
     * потоке. onUpdate зовётся сразу после получения списка и после каждого файла — экран по нему
     * перерисовывает статусы. Новые файлы сперва помечаются «Скачивается…» (ФАЙЛ ЕЩЁ НЕ СКАЧАН),
     * поэтому повторная загрузка не начнётся дважды. Возвращает число новых принятых файлов.
     */
    fun pullFiles(ctx: Context, store: Store, onUpdate: (() -> Unit)? = null): Int {
        if (fileBusy) return 0                       // две загрузки разом не нужны
        fileBusy = true
        try {
            ctxRef = ctx
            val base = store.pcUrl.trim().trimEnd('/')
            if (base.isEmpty()) return 0
            key = store.accessKey
            val listing = JSONObject(text(base, "/api/device/files?device=" + store.device, 8000))
            val items = listing.optJSONArray("items") ?: return 0
            val todo = ArrayList<String>()
            val onPc = HashSet<String>()
            for (i in 0 until items.length()) {
                val nm = items.getJSONObject(i).optString("name")
                if (nm.isEmpty()) continue
                onPc.add(nm)
                if (Files.has(ctx, nm)) continue
                Files.markQueued(ctx, nm)            // строка на экране сразу покажет «Скачивается…»
                todo.add(nm)
            }
            try { Files.pruneQueued(ctx, onPc) } catch (e: Exception) { }
            onUpdate?.invoke()
            var got = 0
            for (nm in todo) {
                try {
                    val data = bytes(base, "/api/device/file/get?device=" + store.device
                        + "&name=" + Uri.encode(nm))
                    val uri = Files.saveIncoming(ctx, nm, data) ?: continue
                    Files.remember(ctx, nm, data.size.toLong(), Files.displayPath(nm), uri.toString())
                    got++
                } catch (e: Exception) {
                    // не получилось — пометка осталась, статус скажет «Ждёт связи…»,
                    // и файл заберём при следующей синхронизации
                }
                onUpdate?.invoke()
            }
            return got
        } finally {
            fileBusy = false
            onUpdate?.invoke()                       // «Скачивается…» → готово / ждёт связи
        }
    }

    /** Итог одной синхронизации: текст для экрана и число поставленных будильников. */
    data class Outcome(val msg: String, val planned: Int)

    /**
     * Полная синхронизация: сеть, пересчёт будильников, запись итога. Общая для кнопки
     * «Синхронизировать» и автосинхронизации — чтобы два пути не разъехались.
     */
    fun perform(ctx: Context, store: Store): Outcome {
        val msg = try {
            run(ctx, store)
        } catch (e: Exception) {
            // Никаких уведомлений о сбое (просьба Ярослава 11.10.26): просто пробрасываем —
            // вызывающий решает, что писать в строку состояния (кнопка пишет, автосинхронизация молчит).
            throw e
        }
        try { SyncNotice.clear(ctx) } catch (t: Exception) { }   // удалось — старое сообщение снимаем
        val planned = try { Alarms.reschedule(ctx, store) } catch (e: Exception) { -1 }
        store.lastSync = SimpleDateFormat("dd.MM.yy HH:mm", Locale.getDefault()).format(Date())
        store.lastResult = msg
        return Outcome(msg, planned)
    }
}
