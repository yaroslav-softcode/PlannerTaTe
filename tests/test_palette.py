"""Палитра цветов карточек: состав, порядок и согласованность подписей RU/EN.

Чистые текстовые проверки фронта и MCP: ни браузера, ни данных пользователя.
"""
from __future__ import annotations

import ast
import re
from pathlib import Path
import unittest

PROJECT = Path(__file__).resolve().parent.parent
I18N = PROJECT / "frontend/src/i18n.js"
MCP = PROJECT / "mcp/plannertate_mcp.py"


def ru_colors():
    """Пары «название → hex» из NODE_COLORS в i18n.js (порядок сохраняется)."""
    text = I18N.read_text(encoding="utf-8")
    block = text.split("export const NODE_COLORS = {", 1)[1].split("}", 1)[0]
    return re.findall(r"'([^']+)':\s*'(#[0-9a-fA-F]{6})'", block)


def en_colors():
    text = I18N.read_text(encoding="utf-8")
    block = text.split("export const COLOR_NAMES_EN = [", 1)[1].split("]", 1)[0]
    return re.findall(r"'([^']+)'", block)


class PaletteTests(unittest.TestCase):
    def test_three_new_colors_present(self):
        """29.11.26: добавлены розовый, голубой, лаймовый."""
        colors = dict(ru_colors())
        self.assertEqual(colors.get("Розовый"), "#f18cab")
        self.assertEqual(colors.get("Голубой"), "#4fa8e8")
        self.assertEqual(colors.get("Лаймовый"), "#9ccb4a")

    def test_grey_removed(self):
        self.assertNotIn("Серый", dict(ru_colors()))
        self.assertNotIn("Grey", en_colors())

    def test_eleven_colors_after_change(self):
        """8 было, серый убран (−1), четыре добавлено (розовый, голубой, лаймовый, бежевый)."""
        self.assertEqual(len(ru_colors()), 11)

    def test_ru_and_en_lists_match(self):
        """COLOR_NAMES_EN обязан совпадать по длине и порядку с COLOR_NAMES, иначе подписи съедут."""
        self.assertEqual(len(ru_colors()), len(en_colors()))

    def test_hexes_are_unique(self):
        hexes = [h for _, h in ru_colors()]
        self.assertEqual(len(hexes), len(set(hexes)), "цвета не должны повторяться")

    def test_every_color_is_hex6(self):
        for name, hexv in ru_colors():
            self.assertRegex(hexv, r"^#[0-9a-f]{6}$", name)

    def test_mcp_knows_new_colors_and_not_grey(self):
        text = MCP.read_text(encoding="utf-8")
        tree = ast.parse(text)
        colors = None
        for node in tree.body:
            if isinstance(node, ast.Assign) and getattr(node.targets[0], "id", "") == "NODE_COLORS":
                colors = ast.literal_eval(node.value)
        self.assertIsNotNone(colors)
        assert colors is not None
        for name, hexv in (("розовый", "#f18cab"), ("голубой", "#4fa8e8"),
                           ("лаймовый", "#9ccb4a"), ("бежевый", "#d8c3a5")):
            self.assertEqual(colors.get(name), hexv)
        self.assertNotIn("серый", colors)


if __name__ == "__main__":
    unittest.main(verbosity=2)
