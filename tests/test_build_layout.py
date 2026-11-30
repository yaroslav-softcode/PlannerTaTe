"""Сборка «папкой» и понятная страница вместо 404 (30.11.26).

Причина: приложение собиралось одним exe и распаковывало интерфейс в %TEMP%\\_MEI…;
чистка временных файлов Windows удаляла папку, сервер продолжал работать и отдавал
пустой 404 — человек видел «страница не найдена» без объяснений. Теперь ресурсы лежат
в папке установки (_internal), а если их всё же нет — отдаётся страница с объяснением.
"""
# pyright: reportAttributeAccessIssue=false, reportOptionalMemberAccess=false, reportArgumentType=false
from __future__ import annotations

from pathlib import Path
import re
import unittest

PROJECT = Path(__file__).resolve().parent.parent


class BuildLayoutTests(unittest.TestCase):
    def setUp(self):
        self.spec = (PROJECT / "PlannerTaTe.spec").read_text(encoding="utf-8")
        self.iss = (PROJECT / "PlannerTaTe.iss").read_text(encoding="utf-8")

    def test_spec_builds_a_folder_not_one_file(self):
        self.assertIn("exclude_binaries=True", self.spec)
        self.assertIn("COLLECT(", self.spec)

    def test_installer_ships_the_whole_folder(self):
        self.assertIn('Source: "dist\\{#AppName}\\*"', self.iss)
        self.assertIn("recursesubdirs", self.iss)
        # Прежняя строка с одним exe больше не нужна
        self.assertNotIn('Source: "dist\\{#AppExe}"; DestDir: "{app}"', self.iss)


class StaleInterfacePageTests(unittest.TestCase):
    """Страница-объяснение вместо пустого 404, когда файлов интерфейса нет."""

    def setUp(self):
        import importlib.util
        import os
        import tempfile
        import sys

        scratch = Path(os.environ.get("TMPDIR") or "C:/Users/Yar/AppData/Local/hermes/cache/scratch")
        self._tmp = tempfile.TemporaryDirectory(prefix="stale-ui-", dir=scratch if scratch.exists() else None)
        os.environ["PLANNERTATE_DATA"] = self._tmp.name
        spec = importlib.util.spec_from_file_location("pt_backend_stale", PROJECT / "backend.py")
        self.backend = importlib.util.module_from_spec(spec)
        sys.modules["pt_backend_stale"] = self.backend
        spec.loader.exec_module(self.backend)

    def tearDown(self):
        self._tmp.cleanup()

    def test_missing_interface_shows_explanation_not_404(self):
        original = self.backend.app.static_folder
        self.backend.app.static_folder = str(Path(self._tmp.name) / "нет-такой-папки")
        try:
            with self.backend.app.test_client() as client:
                response = client.get("/")
            self.assertEqual(response.status_code, 503)
            body = response.get_data(as_text=True)
            self.assertIn("Не удалось показать интерфейс", body)
            self.assertIn("Запустите приложение снова", body)
            self.assertIn("could not load its interface", body)
            self.assertIn("PlannerTaTe", body)
        finally:
            self.backend.app.static_folder = original

    def test_missing_interface_reports_state(self):
        original = self.backend.app.static_folder
        self.backend.app.static_folder = str(Path(self._tmp.name) / "нет-такой-папки")
        try:
            self.assertTrue(self.backend._interface_missing())
        finally:
            self.backend.app.static_folder = original
        self.assertFalse(self.backend._interface_missing())

    def test_message_mentions_data_is_safe(self):
        """Важно успокоить: задачи и настройки не пострадали."""
        self.assertIn("Задачи и настройки при этом целы", self.backend.STALE_HTML)

    def test_explained_in_both_languages(self):
        self.assertTrue(re.search(r"[А-Яа-я]", self.backend.STALE_HTML))
        self.assertIn("temporary folder", self.backend.STALE_HTML)


if __name__ == "__main__":
    unittest.main(verbosity=2)
