"""Перенос срока карточки перетаскиванием плашки в календаре (версия 2.3, 01.12.26).

Проверки текстовые: живой сценарий (драг мышью, подсветка дня, сохранение) прогнан на стенде
5099 скриптом frontend/workspace/pt_cal_drag_23_test.mjs. Здесь — чтобы правки не потерялись.
"""
from __future__ import annotations

from pathlib import Path
import unittest

PROJECT = Path(__file__).resolve().parent.parent
CAL = PROJECT / "frontend/src/components/CalendarPanel.vue"
APP = PROJECT / "frontend/src/App.vue"


class CalendarDragTests(unittest.TestCase):
    def setUp(self):
        self.cal = CAL.read_text(encoding="utf-8")
        self.app = APP.read_text(encoding="utf-8")

    def test_chip_has_pointer_down_drag(self):
        self.assertIn("@pointerdown=\"onChipDown($event, r, cell.iso)\"", self.cal)
        self.assertIn("function onChipDown(", self.cal)
        self.assertIn("function onChipMove(", self.cal)
        self.assertIn("function onChipUp(", self.cal)

    def test_drag_emits_move_with_id_and_due(self):
        self.assertIn("'move'", self.cal)
        self.assertIn("emit('move', { id: d.id, due: iso })", self.cal)

    def test_click_without_move_still_opens_day(self):
        # Клик после переноса гасится флагом, обычный клик по-прежнему открывает день.
        self.assertIn("function onChipClick(", self.cal)
        self.assertIn("if (suppressClick) { suppressClick = false; return }", self.cal)
        self.assertIn("openDay(iso)", self.cal)

    def test_read_only_blocks_drag(self):
        self.assertIn("readOnly: { type: Boolean, default: false }", self.cal)
        self.assertIn("if (props.readOnly) return", self.cal)
        self.assertIn(':read-only="readOnly"', self.app)

    def test_app_changes_only_due(self):
        self.assertIn("function moveCardDue(payload)", self.app)
        body = self.app.split("function moveCardDue(payload)")[1].split("\nfunction ")[0]
        # Меняется только дата: ни времени напоминания, ни повтора, ни каналов.
        for forbidden in ("remindTime", "repeatMode", "channels", "color ="):
            self.assertNotIn(forbidden, body, f"moveCardDue не должен менять {forbidden}")
        self.assertIn("buildCalendarRows()", body)
        self.assertIn("saveGraph(true)", body)

    def test_empty_cell_and_same_day_cancel(self):
        # Пустая клетка даёт пустой iso, тот же день отсекается сравнением.
        self.assertIn("if (!/^\\d{4}-\\d{2}-\\d{2}$/.test(due)) return", self.app)
        self.assertIn("if (iso && iso !== d.due)", self.cal)

    def test_drag_does_not_select_text(self):
        # Баг Ярослава 01.12.26: при протяжке «выделялись» цифры дат, как текст.
        self.assertIn("user-select: none", self.cal)
        self.assertIn("-webkit-user-select: none", self.cal)
        self.assertIn("sel.removeAllRanges()", self.cal)


if __name__ == "__main__":
    unittest.main()
