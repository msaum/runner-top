import unittest
from unittest.mock import patch

from runner_top import graphics
from runner_top.metrics import History, demo


@unittest.skipIf(graphics.Image is None, "Pillow is optional")
class ChartFontTests(unittest.TestCase):
    def test_render_without_system_font_search(self):
        graphics.font.cache_clear()
        self.addCleanup(graphics.font.cache_clear)
        history = History()
        history.add(0, demo(0))
        with patch("os.walk", return_value=[]):
            self.assertEqual(graphics.font(14).getname()[0], "DejaVu Sans Mono")
            for rows in (6, 12):
                image = graphics.chart(history.points, 80, rows)
                self.assertEqual(image.size, (720, rows * 18))
