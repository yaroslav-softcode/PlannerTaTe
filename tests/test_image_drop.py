"""Перетаскивание картинки: фон + ссылка только для новой карточки.

Требование Ярослава 29.11.26: картинка, брошенная на ПУСТОЕ место, создаёт карточку с фоном
и ссылкой на исходную фотографию. Если бросить картинку на СУЩЕСТВУЮЩУЮ карточку — она
становится только фоном, без ссылки. Поведение проверено на живом стенде (порт 5099),
здесь — защита от случайного возврата старой логики.
"""
from __future__ import annotations

from pathlib import Path
import re
import unittest

PROJECT = Path(__file__).resolve().parent.parent
APP = PROJECT / "frontend/src/App.vue"


class ImageDropTests(unittest.TestCase):
    def setUp(self):
        self.text = APP.read_text(encoding="utf-8")

    def create_image_card(self):
        start = self.text.index("async function createImageCard")
        end = self.text.index("// --- Видео на холсте", start)
        return self.text[start:end]

    def on_canvas_drop(self):
        start = self.text.index("function onCanvasDrop(ev)")
        end = self.text.index("// Файл, брошенный на панель устройства", start)
        return self.text[start:end]

    def test_new_card_gets_link(self):
        body = self.create_image_card()
        self.assertIn("linkDroppedFileQuiet(node, f)", body)

    def test_existing_card_gets_image_only(self):
        """Дроп картинки на карточку — только фон (attachImage), без поиска ссылки."""
        body = self.on_canvas_drop()
        self.assertIn("if (f.type && f.type.indexOf('image/') === 0) { attachImage(node, f); return }", body)
        self.assertNotIn("linkDroppedFileQuiet", body)

    def test_quiet_link_does_not_open_dialog(self):
        """При дропе нельзя открывать диалог выбора файла — только тихий поиск."""
        start = self.text.index("async function linkDroppedFileQuiet")
        end = self.text.index("const IMG_CARD_W", start)
        body = self.text[start:end]
        self.assertIn("/api/locate_file", body)
        self.assertNotIn("pickFileLink", body)

    def test_link_is_searched_by_name_size_mtime(self):
        """Сервер ищет файл по приметам: имя, размер и дата изменения."""
        start = self.text.index("async function linkDroppedFileQuiet")
        end = self.text.index("const IMG_CARD_W", start)
        body = self.text[start:end]
        self.assertIn("JSON.stringify({ name, size:", body)
        self.assertIn("mtime:", body)


if __name__ == "__main__":
    unittest.main(verbosity=2)
