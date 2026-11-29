"""Карточки с телефона/планшета появляются рядом со своей плиткой.

Требование Ярослава 29.11.26: пришедший файл даёт карточку РЯДОМ с плиткой устройства
(дальше её двигают руками). Прежний поиск шёл только вниз и при плотном графе увозил
карточку на сотни пикселей.
"""
# backend.py загружается по пути — для статического анализатора его атрибуты «неизвестны».
# pyright: reportAttributeAccessIssue=false, reportOptionalMemberAccess=false, reportArgumentType=false
from __future__ import annotations

import importlib.util
import os
from pathlib import Path
import tempfile
import unittest

PROJECT = Path(__file__).resolve().parent.parent
SCRATCH = Path(os.environ.get("TMPDIR") or "C:/Users/Yar/AppData/Local/hermes/cache/scratch")

_TMP = tempfile.TemporaryDirectory(prefix="device-cards-", dir=SCRATCH if SCRATCH.exists() else None)
os.environ["PLANNERTATE_DATA"] = _TMP.name
_spec = importlib.util.spec_from_file_location("pt_backend_dev", PROJECT / "backend.py")
backend = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(backend)


def card(x, y, w=100, h=56):
    return {"id": 1, "pos": [x, y], "size": [w, h]}


class NearestFreePosTests(unittest.TestCase):
    def test_empty_graph_places_next_to_anchor(self):
        pos = backend._find_nearest_free_pos([], 0, 0, 100, 56)
        self.assertEqual(pos, [0, 0])

    def test_occupied_anchor_moves_to_second_position(self):
        nodes = [card(0, 0)]
        pos = backend._find_nearest_free_pos(nodes, 0, 0, 100, 56)
        self.assertNotEqual(pos, [0, 0])

    def test_result_never_overlaps(self):
        nodes = [card(0, 0), card(0, 70), card(0, -70)]
        pos = backend._find_nearest_free_pos(nodes, 0, 0, 100, 56)
        for n in nodes:
            x, y = n["pos"]; w, h = n["size"]
            px, py = pos
            overlap = not (px + 100 <= x or x + w <= px or py + 56 <= y or y + h <= py)
            self.assertFalse(overlap, "новая карточка наложилась на существующую: %s vs %s" % (pos, n["pos"]))

    def test_prefers_vertical_column(self):
        """При равных вариантах карточка встаёт в колонку (вертикально), а не в сторону."""
        nodes = [card(0, 0)]
        pos = backend._find_nearest_free_pos(nodes, 0, 0, 100, 56)
        self.assertEqual(pos[0], 0, "сдвиг по горизонтали не нужен — рядом снизу/сверху свободно")

    def test_dense_graph_stays_close(self):
        """Плотный граф: карточка остаётся рядом с якорем, а не уезжает на сотни пикселей."""
        nodes = []
        for i in range(6):
            nodes.append(card(0, i * 70))
            nodes.append(card(130, i * 70))
        pos = backend._find_nearest_free_pos(nodes, 0, 0, 100, 56, rings=12)
        dist = ((pos[0]) ** 2 + (pos[1]) ** 2) ** 0.5
        self.assertLess(dist, 600, "карточка уехала слишком далеко от плитки: %s" % (pos,))


if __name__ == "__main__":
    unittest.main(verbosity=2)
