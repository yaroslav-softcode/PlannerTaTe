"""Плашка «доступно обновление» (29.11.26, просьба Ярослава).

При запуске приложение само проверяет GitHub и, если версия новее, показывает полосу внизу
окна: «Доступно обновление 2.3 · 63 МБ» с кнопкой «Обновить» (открывает «О приложении»),
крестиком (скрыть до следующего запуска) и отметкой «больше не напоминать об этом обновлении».
Отметка хранится в папке данных для конкретной версии: следующий релиз снова напомнит о себе.
"""
# pyright: reportMissingImports=false, reportOptionalMemberAccess=false, reportArgumentType=false
from __future__ import annotations

import importlib.util
import json
import os
from pathlib import Path
import sys
import tempfile
import unittest

from flask import Flask

PROJECT = Path(__file__).resolve().parent.parent
SCRATCH = Path(os.environ.get("TMPDIR") or "C:/Users/Yar/AppData/Local/hermes/cache/scratch")
HEADERS = {"X-Plannertate-Client": "1"}


def load_updates():
    spec = importlib.util.spec_from_file_location("pt_updates_banner", PROJECT / "plannertate_updates.py")
    module = importlib.util.module_from_spec(spec)
    # dataclass внутри модуля ищет себя в sys.modules — без регистрации падает
    sys.modules["pt_updates_banner"] = module
    spec.loader.exec_module(module)
    return module


updates = load_updates()


class BannerTests(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory(prefix="upd-banner-", dir=SCRATCH if SCRATCH.exists() else None)
        self.root = Path(self._tmp.name)
        self.manager = updates.UpdateManager(self.root / "data")

    def tearDown(self):
        self._tmp.cleanup()

    def set_available(self, version):
        self.manager._status.update(state="available", available=True, latest_version=version,
                                    download_size=65_883_218)

    def test_newer_version_shows_banner(self):
        self.set_available("2.3")
        data = self.manager.banner()
        self.assertTrue(data["show_banner"])
        self.assertEqual(data["latest_version"], "2.3")
        self.assertEqual(data["muted_version"], "")

    def test_same_version_shows_nothing(self):
        """Версия 2.2 установлена, на GitHub тоже 2.2 — плашки быть не должно."""
        self.manager._status.update(state="current", available=False, latest_version="2.2")
        self.assertFalse(self.manager.banner()["show_banner"])

    def test_mute_hides_only_that_version(self):
        self.set_available("2.3")
        self.manager.mute_version("2.3")
        self.assertFalse(self.manager.banner()["show_banner"])
        self.assertEqual(self.manager.muted_version(), "2.3")
        # Следующая версия снова напоминает о себе
        self.set_available("2.4")
        self.assertTrue(self.manager.banner()["show_banner"])

    def test_mute_is_saved_to_data_dir(self):
        self.manager.mute_version("2.3")
        path = self.manager.prefs_path
        self.assertTrue(path.exists())
        self.assertEqual(path.parent, (self.root / "data").resolve())
        saved = json.loads(path.read_text(encoding="utf-8"))
        self.assertEqual(saved["muted_version"], "2.3")

    def test_mute_rejects_garbage(self):
        for bad in ("", "последняя", "2.3-rc1", None):
            with self.assertRaises(updates.UpdateError):
                self.manager.mute_version(bad)

    def test_ready_state_shows_install_banner(self):
        self.manager._status.update(state="ready", available=True, latest_version="2.3")
        data = self.manager.banner()
        self.assertTrue(data["show_banner"])
        self.assertEqual(data["state"], "ready")

    def test_busy_check_does_not_break_banner(self):
        """Ручная проверка/скачивание в процессе — плашка просто пропускает проверку."""
        def busy():
            raise updates.UpdateError("busy", 409)
        self.manager.check = busy  # type: ignore[method-assign]
        self.manager._status.update(state="checking")
        data = self.manager.banner_check()
        self.assertFalse(data["show_banner"])


class BannerApiTests(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory(prefix="upd-banner-api-", dir=SCRATCH if SCRATCH.exists() else None)
        self.root = Path(self._tmp.name)
        app = Flask(__name__)
        self.manager = updates.register_updates(app, self.root / "data")
        self.client = app.test_client()

    def tearDown(self):
        self._tmp.cleanup()

    def test_banner_endpoint_reports_state(self):
        self.manager._status.update(state="available", available=True, latest_version="2.3",
                                    download_size=65_883_218)
        data = self.client.get("/api/updates/banner").get_json()
        self.assertTrue(data["show_banner"])
        self.assertEqual(data["latest_version"], "2.3")

    def test_mute_endpoint_saves_and_hides(self):
        self.manager._status.update(state="available", available=True, latest_version="2.3")
        # Версия в пути: тело POST guard не пропускает
        data = self.client.post("/api/updates/banner/mute/2.3", headers=HEADERS).get_json()
        self.assertFalse(data["show_banner"])
        self.assertEqual(data["muted_version"], "2.3")
        # Повторный GET после перезапуска сервера тоже молчит
        again = self.client.get("/api/updates/banner").get_json()
        self.assertFalse(again["show_banner"])

    def test_mute_endpoint_rejects_bad_version(self):
        response = self.client.post("/api/updates/banner/mute/abc", headers=HEADERS)
        self.assertEqual(response.status_code, 400)

    def test_mute_endpoint_needs_client_header(self):
        """Без заголовка клиента POST отклоняется (защита от сторонних страниц)."""
        response = self.client.post("/api/updates/banner/mute/2.3")
        self.assertEqual(response.status_code, 403)


class BannerFrontendTests(unittest.TestCase):
    def setUp(self):
        self.app = (PROJECT / "frontend/src/App.vue").read_text(encoding="utf-8")
        self.i18n = (PROJECT / "frontend/src/i18n.js").read_text(encoding="utf-8")
        self.css = (PROJECT / "frontend/src/styles.css").read_text(encoding="utf-8")

    def test_banner_has_three_actions(self):
        self.assertIn('data-testid="update-banner-go"', self.app)
        self.assertIn('data-testid="update-banner-mute"', self.app)
        self.assertIn('data-testid="update-banner-close"', self.app)

    def test_check_runs_after_startup_delay(self):
        self.assertIn("setTimeout(checkUpdateBanner, 5000)", self.app)
        self.assertIn("clearTimeout(updateBannerTimer)", self.app)

    def test_banner_hidden_on_phone_and_under_about(self):
        self.assertIn('!updateBannerHidden && !showAbout && !IS_PHONE', self.app)

    def test_banner_opens_about_window(self):
        body = self.app[self.app.index("function openUpdatesFromBanner"):]
        self.assertIn("showAbout.value = true", body[:200])

    def test_texts_exist_in_both_languages(self):
        for key in ("updBannerText", "updBannerReady", "updBannerMute", "updBannerHide"):
            self.assertEqual(self.i18n.count(key + ":"), 2, key)

    def test_banner_is_positioned_at_bottom_center(self):
        block = self.css[self.css.index(".upd-banner {"):]
        self.assertIn("position: fixed", block[:300])
        self.assertIn("bottom: 18px", block[:300])
        self.assertIn("translateX(-50%)", block[:300])


if __name__ == "__main__":
    unittest.main(verbosity=2)
