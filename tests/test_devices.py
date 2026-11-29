"""Пользовательские устройства уведомлений (29.11.26).

ПК: каналы больше не жёсткие (pc/phone/tablet) — можно добавить своё устройство с именем
(«Смартфон 2»), тип задаёт значок. «Смартфон» и «Планшет» остаются и удалению не подлежат.
Телефон выбирает своё устройство из списка, который приезжает с ПК при синхронизации.
"""
# backend.py загружается по пути — для статического анализатора его атрибуты «неизвестны».
# pyright: reportAttributeAccessIssue=false, reportOptionalMemberAccess=false, reportArgumentType=false
from __future__ import annotations

import importlib.util
import json
import os
from pathlib import Path
import tempfile
import unittest

PROJECT = Path(__file__).resolve().parent.parent
SCRATCH = Path(os.environ.get("TMPDIR") or "C:/Users/Yar/AppData/Local/hermes/cache/scratch")

_TMP = tempfile.TemporaryDirectory(prefix="devices-test-", dir=SCRATCH if SCRATCH.exists() else None)
os.environ["PLANNERTATE_DATA"] = _TMP.name
_spec = importlib.util.spec_from_file_location("pt_backend_devices", PROJECT / "backend.py")
backend = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(backend)


def dev_node(dev, dtype=None, name=None):
    n = {"id": 1, "kind": "device", "device": dev, "pos": [0, 0], "size": [56, 56]}
    if dtype:
        n["deviceType"] = dtype
    if name:
        n["deviceName"] = name
    return n


def notify(channels, node_id=5):
    return {"id": node_id, "kind": "notify", "title": "Тест", "due": "2026-11-29",
            "remindTime": "10:00", "repeatMode": "daily", "channels": channels}


class DeviceIdTests(unittest.TestCase):
    def test_new_device_ids(self):
        """Ограничения на количество устройств нет: id от d3 до d999 (29.11.26)."""
        for good in ("d3", "d4", "d10", "d99", "d100", "d999"):
            self.assertTrue(backend._is_new_device(good), good)
        for bad in ("phone", "tablet", "home", "d2", "d1000", "", "dx"):
            self.assertFalse(backend._is_new_device(bad), bad)

    def test_id_ranges_do_not_collide(self):
        ranges = [backend._device_id_base(x) for x in ("phone", "tablet", "d3", "d4", "d10")]
        self.assertEqual(ranges, [10000000, 11000000, 13000000, 13100000, 13700000])
        self.assertEqual(len(set(ranges)), len(ranges))

    def test_channel_check(self):
        self.assertTrue(backend._is_device_channel("phone"))
        self.assertTrue(backend._is_device_channel("tablet"))
        self.assertTrue(backend._is_device_channel("d3"))
        self.assertFalse(backend._is_device_channel("pc"))
        self.assertFalse(backend._is_device_channel("telegram"))

    def test_tiles_list(self):
        nodes = [dev_node("home"), dev_node("phone"), dev_node("tablet", "tablet"),
                 dev_node("d3", "phone", "Смартфон 2")]
        tiles = backend._device_tiles(nodes)
        self.assertEqual([t["id"] for t in tiles], ["phone", "tablet", "d3"])
        self.assertEqual(tiles[-1]["name"], "Смартфон 2")
        self.assertEqual(tiles[-1]["type"], "phone")


class ScheduleWithCustomDeviceTests(unittest.TestCase):
    def setUp(self):
        self._orig = backend.load_graph_nodes

    def tearDown(self):
        backend.load_graph_nodes = self._orig

    def test_schedule_includes_custom_device_channel(self):
        backend.load_graph_nodes = lambda: [dev_node("d3", "phone", "Смартфон 2"), notify(["d3"])]
        items = backend.reminder_schedule()["items"]
        self.assertEqual(len(items), 1)
        self.assertEqual(items[0]["channels"], ["d3"])

    def test_reminder_without_device_channel_is_skipped(self):
        backend.load_graph_nodes = lambda: [dev_node("d3", "phone", "Смартфон 2"), notify(["pc"])]
        self.assertEqual(backend.reminder_schedule()["items"], [])

    def test_devices_endpoint_lists_custom_devices(self):
        backend.load_graph_nodes = lambda: [dev_node("phone"), dev_node("d3", "tablet", "Планшет 2")]
        with backend.app.test_client() as c:
            data = c.get("/api/devices").get_json()
        ids = [d["id"] for d in data["devices"]]
        self.assertEqual(ids, ["phone", "d3"])
        self.assertEqual(data["devices"][1]["name"], "Планшет 2")
        self.assertEqual(data["devices"][1]["type"], "tablet")


class FrontendDeviceTests(unittest.TestCase):
    def setUp(self):
        self.app = (PROJECT / "frontend/src/App.vue").read_text(encoding="utf-8")
        self.panel = (PROJECT / "frontend/src/components/ReminderPanel.vue").read_text(encoding="utf-8")

    def test_custom_device_fields_are_saved(self):
        for key in ("deviceType", "deviceName"):
            self.assertIn("o.%s" % key, self.app)

    def test_standard_devices_cannot_be_removed(self):
        start = self.app.index("function removeDevice(id)")
        body = self.app[start:start + 400]
        self.assertIn("NEW_DEVICE_RE.test(dev)", body)
        self.assertIn("devKeepStandard", body)

    def test_channel_list_has_five_row_scroll(self):
        """В панели напоминания видно 5 устройств, остальные — прокруткой."""
        self.assertIn("rem-chk-list", self.panel)
        self.assertIn("max-height: 136px", self.panel)
        self.assertIn("overflow-y: auto", self.panel)

    def test_add_button_present(self):
        self.assertIn("rem-add", self.panel)
        self.assertIn("add-device", self.panel)


class PhoneDeviceTests(unittest.TestCase):
    def setUp(self):
        self.main = (PROJECT.parent / "PlannerTaTePhone/app/src/main/java/com/plannertate/phone/MainActivity.kt").read_text(encoding="utf-8")
        self.store = (PROJECT.parent / "PlannerTaTePhone/app/src/main/java/com/plannertate/phone/Store.kt").read_text(encoding="utf-8")
        self.sync = (PROJECT.parent / "PlannerTaTePhone/app/src/main/java/com/plannertate/phone/Sync.kt").read_text(encoding="utf-8")

    def test_phone_keeps_any_device_id(self):
        self.assertNotIn('if (v == "tablet") "tablet" else "phone"', self.store)

    def test_phone_fetches_devices_on_sync(self):
        self.assertIn("/api/devices", self.sync)

    def test_phone_spinner_is_built_from_computer_list(self):
        self.assertIn("fillDeviceSpinner", self.main)
        self.assertIn("dev_missing", self.main)


if __name__ == "__main__":
    unittest.main(verbosity=2)
