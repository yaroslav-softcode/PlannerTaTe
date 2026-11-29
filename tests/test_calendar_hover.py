"""Ховер-превью в календаре: где оно появляется и не дёргает ли окно.

Баг Ярослава 29.11.26: превью всплывало у края окна и меняло прокрутку календаря.
Проверки текстовые — сам вид проверен на живом стенде (порт 5099) скриншотами.
"""
from __future__ import annotations

from pathlib import Path
import unittest

PROJECT = Path(__file__).resolve().parent.parent
CAL = PROJECT / "frontend/src/components/CalendarPanel.vue"


class CalendarHoverTests(unittest.TestCase):
    def setUp(self):
        self.text = CAL.read_text(encoding="utf-8")

    def test_preview_is_teleported_to_body(self):
        """Внутри календаря превью меняло его overflow — отсюда «окно дёргается»."""
        self.assertIn('<Teleport to="body">', self.text)
        self.assertIn("</Teleport>", self.text)

    def test_preview_is_centered_on_the_chip(self):
        self.assertIn("rc.left + rc.width / 2 - pw / 2", self.text)

    def test_first_weeks_below_last_weeks_above(self):
        """Первые три недели — под плашкой, дальше — над ней."""
        self.assertIn("row <= 2 ? rc.bottom + 8 : rc.top - ph - 8", self.text)

    def test_no_old_right_edge_positioning(self):
        self.assertNotIn("rc.right + 8", self.text)

    def test_preview_ignores_pointer(self):
        """Превью не должно перехватывать мышь: иначе клик по плашке не откроет день."""
        self.assertIn("pointer-events: none", self.text)


if __name__ == "__main__":
    unittest.main(verbosity=2)
