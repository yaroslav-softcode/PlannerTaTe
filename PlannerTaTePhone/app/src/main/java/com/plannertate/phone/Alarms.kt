package com.plannertate.phone

import android.app.AlarmManager
import android.app.NotificationChannel
import android.app.NotificationManager
import android.app.PendingIntent
import android.content.Context
import android.content.Intent
import android.media.AudioAttributes
import android.os.Build
import android.provider.Settings
import org.json.JSONArray
import org.json.JSONObject
import java.text.SimpleDateFormat
import java.time.LocalDate
import java.time.LocalDateTime
import java.time.LocalTime
import java.time.format.DateTimeFormatter
import java.time.temporal.ChronoUnit
import java.util.Locale

/**
 * Будильники телефона по расписанию, которое посчитал компьютер.
 * Телефон частоты не считает сам — это была бы вторая правда рядом с компьютером:
 * он получает готовые даты срабатываний и ставит на них будильники.
 *
 * Ставим через setAlarmClock: система считает это настоящим будильником — он точный,
 * показывается значком в строке состояния и работает даже в режиме экономии.
 */
object Alarms {
    const val CHANNEL = "plannertate_alarms"          // режим «будильник»: мелодия будильника
    const val CHANNEL_BELL = "plannertate_notify"     // режим «колокольчик»: звук уведомления
    private const val OLD_CHANNEL = "plannertate_reminders"   // прежний канал: у него был звук уведомления
    /** Сколько будильников ставим за раз. Было 60 — это обрезало расписание до половины.
     *  Сервер отдаёт 60 дней (4 ежедневных напоминания = ~244 срабатывания), система
     *  спокойно держит такой запас; плашка на главном экране показывает дату покрытия. */
    const val LIMIT = 400
    private const val ACTION = "com.plannertate.phone.ALARM"

    /**
     * Канал «Будильники»: звук — мелодия будильника телефона (не уведомления!),
     * играется на канале «будильник», поэтому слышно даже при тихом звонке.
     */
    fun ensureChannel(ctx: Context) {
        if (Build.VERSION.SDK_INT < Build.VERSION_CODES.O) return
        val nm = ctx.getSystemService(Context.NOTIFICATION_SERVICE) as NotificationManager
        nm.deleteNotificationChannel(OLD_CHANNEL)      // у старого канала звук уведомления — он больше не нужен
        if (nm.getNotificationChannel(CHANNEL) == null) {
            val ch = NotificationChannel(CHANNEL, ctx.getString(R.string.notify_alarms_channel), NotificationManager.IMPORTANCE_HIGH)
            ch.description = ctx.getString(R.string.notify_alarms_desc)
            val sound = Settings.System.DEFAULT_ALARM_ALERT_URI
            if (sound != null) {
                ch.setSound(sound, AudioAttributes.Builder()
                    .setUsage(AudioAttributes.USAGE_ALARM)
                    .setContentType(AudioAttributes.CONTENT_TYPE_SONIFICATION)
                    .build())
            }
            ch.enableVibration(true)
            ch.vibrationPattern = longArrayOf(0, 600, 500, 600, 500)
            nm.createNotificationChannel(ch)
        }
        // Канал «колокольчик» (09.10.26): ЗВУК УВЕДОМЛЕНИЯ, играется один раз — не будильник.
        // Звук канала нельзя менять после создания, поэтому это отдельный id.
        if (nm.getNotificationChannel(CHANNEL_BELL) == null) {
            val chb = NotificationChannel(CHANNEL_BELL, ctx.getString(R.string.notify_bell_channel), NotificationManager.IMPORTANCE_HIGH)
            chb.description = ctx.getString(R.string.notify_bell_desc)
            val ns = Settings.System.DEFAULT_NOTIFICATION_URI
            if (ns != null) {
                chb.setSound(ns, AudioAttributes.Builder()
                    .setUsage(AudioAttributes.USAGE_NOTIFICATION)
                    .setContentType(AudioAttributes.CONTENT_TYPE_SONIFICATION)
                    .build())
            }
            chb.enableVibration(true)
            nm.createNotificationChannel(chb)
        }
    }

    private fun fd() = SimpleDateFormat("yyyy-MM-dd HH:mm", Locale.US)

    private fun pending(ctx: Context, key: Int, title: String, desc: String, time: String): PendingIntent {
        val i = Intent(ctx, AlarmReceiver::class.java)
        i.action = ACTION
        i.putExtra("title", title)
        i.putExtra("desc", desc)
        i.putExtra("time", time)
        return PendingIntent.getBroadcast(ctx, key, i, PendingIntent.FLAG_UPDATE_CURRENT or PendingIntent.FLAG_IMMUTABLE)
    }

    private fun exactAllowed(ctx: Context): Boolean {
        if (Build.VERSION.SDK_INT < Build.VERSION_CODES.S) return true
        val am = ctx.getSystemService(Context.ALARM_SERVICE) as AlarmManager
        return am.canScheduleExactAlarms()
    }

    /** Пересчитать все будильники по сохранённому расписанию. Возвращает число поставленных. */
    fun reschedule(ctx: Context, store: Store): Int {
        ensureChannel(ctx)
        val am = ctx.getSystemService(Context.ALARM_SERVICE) as AlarmManager

        for (k in store.alarmKeys()) am.cancel(pending(ctx, k, "", "", ""))

        val now = System.currentTimeMillis()
        val times = ArrayList<Long>()
        val titles = ArrayList<String>()
        val descs = ArrayList<String>()
        val labels = ArrayList<String>()

        val items: JSONArray = try {
            JSONObject(store.scheduleText()).optJSONArray("items") ?: JSONArray()
        } catch (e: Exception) { JSONArray() }
        val myDev = store.device
        for (i in 0 until items.length()) {
            val it = items.getJSONObject(i)
            if (!hasChannel(it, myDev)) continue    // напоминание чужого устройства (телефон/планшет)
            val title = it.optString("title")
            val desc = it.optString("description")
            val firings = it.optJSONArray("firings") ?: continue
            for (j in 0 until firings.length()) {
                val whenMs = try { fd().parse(firings.getString(j))?.time ?: 0L } catch (e: Exception) { 0L }
                if (whenMs <= now) continue
                times.add(whenMs); titles.add(title); descs.add(desc); labels.add(firings.getString(j))
            }
        }

        // Напоминания, созданные НА ЭТОМ устройстве и ещё не отправленные (лежат в очереди):
        // будильники ставим сразу, не дожидаясь синхронизации (просьба Ярослава 04.10.26).
        // После отправки напоминание попадёт в расписание компьютера и продолжит звонить оттуда.
        val q = store.queue()
        for (i in 0 until q.length()) {
            val it = q.optJSONObject(i) ?: continue
            if (it.optString("kind") != "notify") continue          // простая задача — не будильник
            if (!hasChannel(it, myDev)) continue                      // назначено на другое устройство
            val dateIso = it.optString("remindDate").ifEmpty { it.optString("due") }
            val time = it.optString("remindTime").ifEmpty { "09:00" }
            val rep = it.optString("repeatMode").ifEmpty { "once" }
            val title = it.optString("title")
            val desc = it.optString("description")
            for (f in firingsOf(dateIso, time, rep)) {
                val ms = try { fd().parse(f)?.time ?: 0L } catch (e: Exception) { 0L }
                if (ms <= now) continue
                times.add(ms); titles.add(title); descs.add(desc); labels.add(f)
            }
        }

        val idx = (0 until times.size).sortedBy { times[it] }
        val keys = ArrayList<Int>()
        var placed = 0
        val show = PendingIntent.getActivity(ctx, 0, Intent(ctx, MainActivity::class.java),
            PendingIntent.FLAG_UPDATE_CURRENT or PendingIntent.FLAG_IMMUTABLE)
        for (i in idx) {
            if (placed >= LIMIT) break
            val key = (labels[i] + "|" + titles[i]).hashCode()
            val pi = pending(ctx, key, titles[i], descs[i], labels[i].substring(11))
            if (exactAllowed(ctx)) {
                // настоящий будильник: точный, со значком в строке состояния
                am.setAlarmClock(AlarmManager.AlarmClockInfo(times[i], show), pi)
            } else {
                am.set(AlarmManager.RTC_WAKEUP, times[i], pi)
            }
            keys.add(key)
            placed++
        }
        store.setAlarmKeys(keys)
        return placed
    }

    /** Есть ли у напоминания наш канал. Старое расписание без "channels" считаем своим. */
    private fun hasChannel(it: JSONObject, dev: String): Boolean {
        val ch = it.optJSONArray("channels") ?: return true
        for (i in 0 until ch.length()) if (ch.optString(i) == dev) return true
        return false
    }

    /**
     * Ближайшее срабатывание ЭТОГО устройства — «05.10.26 09:00 · Название», либо null, если
     * напоминаний нет. Считаем по тому же расписанию, что и будильники (04.10.26, просьба Ярослава).
     */
    fun nextText(store: Store): String? {
        val items = try { JSONObject(store.scheduleText()).optJSONArray("items") ?: return null }
                    catch (e: Exception) { return null }
        val now = System.currentTimeMillis()
        var best = 0L; var label = ""; var title = ""
        for (i in 0 until items.length()) {
            val it = items.getJSONObject(i)
            if (!hasChannel(it, store.device)) continue
            val firings = it.optJSONArray("firings") ?: continue
            for (j in 0 until firings.length()) {
                val f = firings.getString(j)
                val ms = try { fd().parse(f)?.time ?: 0L } catch (e: Exception) { 0L }
                if (ms <= now) continue
                if (best == 0L || ms < best) { best = ms; label = f; title = it.optString("title") }
            }
        }
        if (best == 0L) return null
        val pretty = if (label.length >= 16)
            label.substring(8, 10) + "." + label.substring(5, 7) + "." + label.substring(2, 4) + " " + label.substring(11)
        else label
        return if (title.isBlank()) pretty else pretty + " · " + title
    }

    /**
     * До какой даты (ГГГГ-ММ-ДД) расписаны срабатывания ЭТОГО устройства, либо null, если
     * в расписании для него ничего нет. Нужна главному экрану: раньше будильники могли
     * тихо кончиться, и об этом нигде не было сказано (29.11.26).
     */
    fun coverageUntil(store: Store): String? {
        val items = try { JSONObject(store.scheduleText()).optJSONArray("items") ?: return null }
                    catch (e: Exception) { return null }
        var last = ""
        for (i in 0 until items.length()) {
            val it = items.getJSONObject(i)
            if (!hasChannel(it, store.device)) continue
            val firings = it.optJSONArray("firings") ?: continue
            for (j in 0 until firings.length()) {
                val f = firings.getString(j)
                if (f.length >= 10 && f.substring(0, 10) > last) last = f.substring(0, 10)
            }
        }
        return last.ifEmpty { null }
    }

    /**
     * Даты срабатываний напоминания по его дате/времени/повторению — то же правило, что у
     * компьютера (server: _matches_repeat), но посчитанное на устройстве для СВОИХ, ещё не
     * отправленных напоминаний. Возвращает «ГГГГ-ММ-ДД ЧЧ:ММ» в пределах [days] дней.
     */
    private fun firingsOf(dateIso: String, time: String, repeat: String, days: Int = 30, limit: Int = 60): List<String> {
        if (dateIso.length < 10) return emptyList()
        val due = try { LocalDate.parse(dateIso) } catch (e: Exception) { return emptyList() }
        val t = try { LocalTime.parse(time) } catch (e: Exception) { return emptyList() }
        val now = LocalDateTime.now()
        val today = now.toLocalDate()
        val r = repeat.lowercase().ifEmpty { "once" }
        // Ежегодное событие бывает далеко за пределами 30 дней: считаем его на два года вперёд,
        // иначе свежесозданное напоминание «день рождения» не получило бы будильник (29.11.26).
        val horizon = if (r == "yearly") maxOf(days, 740) else days
        val last = today.plusDays(horizon.toLong())
        val fmt = DateTimeFormatter.ofPattern("yyyy-MM-dd HH:mm")
        val out = ArrayList<String>()
        var day = today
        while (!day.isAfter(last)) {
            if (matchesRepeat(due, r, day)) {
                val dt = LocalDateTime.of(day, t)
                if (dt.isAfter(now)) {
                    out.add(dt.format(fmt))
                    if (out.size >= limit) break
                }
            }
            day = day.plusDays(1)
        }
        return out
    }

    /** Попадает ли день в серию напоминания — зеркало серверного _matches_repeat. */
    private fun matchesRepeat(due: LocalDate, r: String, day: LocalDate): Boolean {
        if (day.isBefore(due)) return false
        return when (r) {
            "once", "однократно" -> day == due
            "daily" -> true
            "weekly" -> ChronoUnit.DAYS.between(due, day) % 7 == 0L
            "weekdays" -> day.dayOfWeek.value in 1..5
            "monthly" -> day.dayOfMonth == minOf(due.dayOfMonth, day.lengthOfMonth())
            "yearly" -> day.monthValue == due.monthValue && day.dayOfMonth == minOf(due.dayOfMonth, day.lengthOfMonth())
            else -> day == due
        }
    }
}
