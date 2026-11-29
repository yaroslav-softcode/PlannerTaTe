"""Напоминания: правила серии, окно догона и расписание для телефона.

Тесты чистые: граф берётся из словаря, файлы пользователя не читаются и не пишутся.
Данные приложения подменяются пустым временным каталогом через PLANNERTATE_DATA, поэтому
импорт backend.py ничего не создаёт рядом с рабочим PlannerTaTe.
"""
# backend.py загружается по пути и правится в тестах подменой функций — для статического
# анализатора это «неизвестные атрибуты модуля», для unittest всё нормально.
# pyright: reportAttributeAccessIssue=false, reportOptionalMemberAccess=false, reportArgumentType=false
from __future__ import annotations

import datetime as dt
import importlib.util
import os
import tempfile
from pathlib import Path
import unittest

PROJECT = Path(__file__).resolve().parent.parent
SCRATCH = Path(os.environ.get("TMPDIR") or "C:/Users/Yar/AppData/Local/hermes/cache/scratch")

# PLANNERTATE_DATA читается на импорте backend.py — ставим ДО загрузки модуля.
_TMP = tempfile.TemporaryDirectory(prefix="reminders-test-", dir=SCRATCH if SCRATCH.exists() else None)
os.environ["PLANNERTATE_DATA"] = _TMP.name
_spec = importlib.util.spec_from_file_location("pt_backend", PROJECT / "backend.py")
backend = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(backend)


def notify(node_id=1, due="2026-10-15", time="10:00", repeat="daily", channels=("pc",), title="Зарядка"):
    return {"id": node_id, "kind": "notify", "title": title, "description": "",
            "due": due, "remindTime": time, "repeatMode": repeat, "channels": list(channels)}


def at(y, m, d, hh, mm, ss=0):
    return dt.datetime(y, m, d, hh, mm, ss)


class RepeatRuleTests(unittest.TestCase):
    def test_daily_starts_on_due_date(self):
        nodes = [notify()]
        self.assertEqual(backend.due_reminders(nodes, {}, at(2026, 10, 14, 10, 0)), [])
        self.assertEqual(len(backend.due_reminders(nodes, {}, at(2026, 10, 15, 10, 0))), 1)

    def test_daily_still_fires_a_month_and_a_half_later(self):
        """Регресс 29.11.26: ежедневное напоминание от 15.10 обязано звонить и 29.11."""
        nodes = [notify()]
        day = dt.date(2026, 10, 15)
        last = dt.date(2026, 11, 29)
        quiet = []
        while day <= last:
            now = dt.datetime.combine(day, dt.time(10, 0))
            if not backend.due_reminders(nodes, {}, now):
                quiet.append(day.isoformat())
            day += dt.timedelta(days=1)
        self.assertEqual(quiet, [])

    def test_weekly(self):
        nodes = [notify(repeat="weekly")]
        self.assertEqual(len(backend.due_reminders(nodes, {}, at(2026, 10, 22, 10, 0))), 1)   # +7 дней
        self.assertEqual(backend.due_reminders(nodes, {}, at(2026, 10, 17, 10, 0)), [])       # +2 дня

    def test_weekdays_skip_weekend(self):
        nodes = [notify(repeat="weekdays")]
        saturday = dt.date(2026, 10, 17)
        self.assertEqual(saturday.weekday(), 5)               # тест держится на календаре
        self.assertEqual(backend.due_reminders(nodes, {}, at(2026, 10, 17, 10, 0)), [])
        self.assertEqual(len(backend.due_reminders(nodes, {}, at(2026, 10, 19, 10, 0))), 1)   # понедельник

    def test_monthly_and_short_month(self):
        nodes = [notify(due="2026-01-31", repeat="monthly", time="09:00")]
        self.assertEqual(len(backend.due_reminders(nodes, {}, at(2026, 2, 28, 9, 0))), 1)     # 28 — последний день
        self.assertEqual(backend.due_reminders(nodes, {}, at(2026, 2, 27, 9, 0)), [])

    def test_yearly_fires_same_day_month_every_year(self):
        """Ежегодное (29.11.26): тот же день и месяц, год создания не важен."""
        nodes = [notify(due="2026-10-15", repeat="yearly")]
        self.assertEqual(len(backend.due_reminders(nodes, {}, at(2027, 10, 15, 10, 0))), 1)
        self.assertEqual(len(backend.due_reminders(nodes, {}, at(2031, 10, 15, 10, 0))), 1)
        self.assertEqual(backend.due_reminders(nodes, {}, at(2027, 10, 16, 10, 0)), [])
        self.assertEqual(backend.due_reminders(nodes, {}, at(2027, 11, 15, 10, 0)), [])

    def test_yearly_with_past_due_still_sounds_next_year(self):
        nodes = [notify(due="2020-03-05", repeat="yearly", time="10:00")]
        self.assertEqual(len(backend.due_reminders(nodes, {}, at(2027, 3, 5, 10, 0))), 1)
        self.assertEqual(backend.due_reminders(nodes, {}, at(2027, 3, 6, 10, 0)), [])

    def test_yearly_on_feb_29_uses_feb_28_in_common_years(self):
        nodes = [notify(due="2024-02-29", repeat="yearly", time="10:00")]
        self.assertEqual(len(backend.due_reminders(nodes, {}, at(2027, 2, 28, 10, 0))), 1)
        self.assertEqual(len(backend.due_reminders(nodes, {}, at(2028, 2, 29, 10, 0))), 1)
        self.assertEqual(backend.due_reminders(nodes, {}, at(2027, 2, 27, 10, 0)), [])

    def test_once_sounds_only_on_its_day(self):
        nodes = [notify(due="2026-10-15", repeat="once")]
        self.assertEqual(len(backend.due_reminders(nodes, {}, at(2026, 10, 15, 10, 0))), 1)
        self.assertEqual(backend.due_reminders(nodes, {}, at(2026, 10, 16, 10, 0)), [])


class CatchupWindowTests(unittest.TestCase):
    def test_not_earlier_than_its_time(self):
        nodes = [notify()]
        self.assertEqual(backend.due_reminders(nodes, {}, at(2026, 11, 29, 9, 59)), [])

    def test_inside_window_fires_with_late_minutes(self):
        nodes = [notify()]
        rows = backend.due_reminders(nodes, {}, at(2026, 11, 29, 10, 47))
        self.assertEqual(len(rows), 1)
        self.assertEqual(rows[0]["late_minutes"], 47)

    def test_on_time_has_zero_late_minutes(self):
        rows = backend.due_reminders([notify()], {}, at(2026, 11, 29, 10, 0))
        self.assertEqual(rows[0]["late_minutes"], 0)

    def test_three_hours_is_the_edge(self):
        self.assertEqual(backend.CATCHUP_MINUTES, 180)
        self.assertEqual(len(backend.due_reminders([notify()], {}, at(2026, 11, 29, 13, 0))), 1)
        self.assertEqual(backend.due_reminders([notify()], {}, at(2026, 11, 29, 13, 1)), [])

    def test_yesterday_is_not_caught_up(self):
        """Старые дни не вываливаются пачкой: смотрим только сегодняшний день."""
        self.assertEqual(backend.due_reminders([notify()], {}, at(2026, 11, 29, 0, 30)), [])

    def test_already_fired_is_silent(self):
        nodes = [notify(node_id=7)]
        state = {"7": "2026-11-29 10:00"}
        self.assertEqual(backend.due_reminders(nodes, state, at(2026, 11, 29, 10, 3)), [])

    def test_pc_channel_required(self):
        nodes = [notify(channels=("phone", "tablet"))]
        self.assertEqual(backend.due_reminders(nodes, {}, at(2026, 11, 29, 10, 0)), [])
        nodes = [notify(channels=("pc", "phone"))]
        self.assertEqual(len(backend.due_reminders(nodes, {}, at(2026, 11, 29, 10, 0))), 1)

    def test_plain_task_is_ignored(self):
        card = notify()
        card["kind"] = "task"
        self.assertEqual(backend.due_reminders([card], {}, at(2026, 11, 29, 10, 0)), [])


class FireTextTests(unittest.TestCase):
    def test_late_note(self):
        """Догон помечается словами «было в HH:MM» — проверяем сам текст уведомления."""
        shown = []
        orig_toast, orig_load, orig_save = backend._show_toast, backend.load_graph_nodes, backend._save_state
        backend._show_toast = lambda title, msg: (shown.append((title, msg)), (True, ""))[1]
        backend.load_graph_nodes = lambda: [notify(node_id=42)]
        backend._save_state = lambda state: None
        try:
            backend.fire_due_reminders(now=at(2026, 11, 29, 10, 0))
            backend.fire_due_reminders(now=at(2026, 11, 29, 10, 47))
        finally:
            backend._show_toast, backend.load_graph_nodes, backend._save_state = orig_toast, orig_load, orig_save
        self.assertEqual(shown[0][1], "10:00")
        self.assertEqual(shown[1][1], "было в 10:00")

    def test_late_note_keeps_description(self):
        shown = []
        orig_toast, orig_load, orig_save = backend._show_toast, backend.load_graph_nodes, backend._save_state
        card = notify(node_id=43)
        card["description"] = "10 минут"
        backend._show_toast = lambda title, msg: (shown.append(msg), (True, ""))[1]
        backend.load_graph_nodes = lambda: [card]
        backend._save_state = lambda state: None
        try:
            backend.fire_due_reminders(now=at(2026, 11, 29, 11, 0))
        finally:
            backend._show_toast, backend.load_graph_nodes, backend._save_state = orig_toast, orig_load, orig_save
        self.assertEqual(shown, ["было в 10:00 · 10 минут"])


class PhoneScheduleTests(unittest.TestCase):
    def setUp(self):
        self._orig = backend.load_graph_nodes
        backend.load_graph_nodes = lambda: [notify(node_id=5, channels=("pc", "phone", "tablet"))]

    def tearDown(self):
        backend.load_graph_nodes = self._orig

    def test_window_is_sixty_days(self):
        """Телефон больше не упирается в 30 дней: окно расписания — 60."""
        sched = backend.reminder_schedule()
        self.assertEqual(sched["days"], 60)
        firings = sched["items"][0]["firings"]
        first = dt.datetime.strptime(firings[0], "%Y-%m-%d %H:%M")
        last = dt.datetime.strptime(firings[-1], "%Y-%m-%d %H:%M")
        self.assertGreaterEqual((last - first).days, 59)

    def test_limit_per_item_is_generous(self):
        sched = backend.reminder_schedule()
        firings = sched["items"][0]["firings"]
        self.assertGreaterEqual(len(firings), 60)
        self.assertLessEqual(len(firings), 90)

    def test_all_firings_are_in_the_future(self):
        now = dt.datetime.now()
        for item in backend.reminder_schedule()["items"]:
            for f in item["firings"]:
                self.assertGreater(dt.datetime.strptime(f, "%Y-%m-%d %H:%M"), now)

    def test_limits_are_respected(self):
        sched = backend.reminder_schedule(days=10, limit_per_item=5)
        self.assertEqual(len(sched["items"][0]["firings"]), 5)

    def test_device_without_phone_channel_is_skipped(self):
        backend.load_graph_nodes = lambda: [notify(node_id=6, channels=("pc",))]
        self.assertEqual(backend.reminder_schedule()["items"], [])

    def test_phone_can_place_more_alarms_than_before(self):
        """Согласование с телефоном: Alarms.LIMIT в APK поднят с 60 до 400."""
        kt = (PROJECT.parent / "PlannerTaTePhone/app/src/main/java/com/plannertate/phone/Alarms.kt").read_text(encoding="utf-8")
        self.assertIn("const val LIMIT = 400", kt)

    def test_yearly_is_outside_the_phone_window(self):
        """Ежегодное событие может быть дальше 60 дней — оно всё равно попадает в расписание."""
        backend.load_graph_nodes = lambda: [notify(node_id=7, due="2026-12-31", repeat="yearly",
                                                   channels=("pc", "phone"))]
        items = backend.reminder_schedule()["items"]
        self.assertEqual(len(items), 1)
        firings = items[0]["firings"]
        self.assertGreaterEqual(len(firings), 2, "нужны два ближайших срабатывания")
        first = dt.datetime.strptime(firings[0], "%Y-%m-%d %H:%M")
        second = dt.datetime.strptime(firings[1], "%Y-%m-%d %H:%M")
        self.assertGreaterEqual((second - first).days, 365)
        self.assertEqual(first.month, 12)
        self.assertEqual(first.day, 31)


class YearlyUiTests(unittest.TestCase):
    """Проверки фронта и телефона: частота есть в списках, значок — подарок с лентой."""

    def test_frontend_lists_yearly(self):
        i18n = (PROJECT / "frontend/src/i18n.js").read_text(encoding="utf-8")
        self.assertIn("'monthly', 'yearly'", i18n)
        self.assertIn("yearly: 'ежегодно'", i18n)
        self.assertIn("yearly: 'ежегод.'", i18n)

    def test_repeat_icon_knows_yearly(self):
        vue = (PROJECT / "frontend/src/App.vue").read_text(encoding="utf-8")
        self.assertIn("'monthly', 'yearly']", vue)
        self.assertIn("mode === 'yearly'", vue)

    def test_mcp_accepts_yearly(self):
        mcp = (PROJECT / "mcp/plannertate_mcp.py").read_text(encoding="utf-8")
        self.assertIn('"ежегодно": "yearly"', mcp)

    def test_phone_lists_yearly(self):
        phone = PROJECT.parent / "PlannerTaTePhone/app/src/main"
        arrays = (phone / "res/values/arrays.xml").read_text(encoding="utf-8")
        self.assertIn("<item>yearly</item>", arrays)
        self.assertIn("@string/rep_yearly", arrays)
        kt = (phone / "java/com/plannertate/phone/Alarms.kt").read_text(encoding="utf-8")
        self.assertIn('"yearly" -> day.monthValue == due.monthValue', kt)


if __name__ == "__main__":
    unittest.main(verbosity=2)
