import shutil
import subprocess
import sys
import tempfile
import unittest
from importlib.util import find_spec
from pathlib import Path
from unittest.mock import patch
from zipfile import ZipFile

from runner_top import graphics
from runner_top.metrics import History, demo

ROOT = Path(__file__).resolve().parents[1]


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

    def test_narrow_chart_durations(self):
        history = [(0, ((2, 1, 12 * 60 + 34 + 56 / 60), False))]
        original = graphics.ImageDraw.ImageDraw.text
        for rows in (6, 12):
            bounds = {}

            def record(draw, xy, text, **kwargs):
                bounds[text] = draw.textbbox(
                    xy, text, font=kwargs["font"], anchor=kwargs.get("anchor")
                )
                return original(draw, xy, text, **kwargs)

            with patch.object(graphics.ImageDraw.ImageDraw, "text", record):
                graphics.chart(history, 40, rows)
            for label in ("12:34:56", "↑12h34m"):
                left, top, right, bottom = bounds[label]
                self.assertGreaterEqual(left, 0)
                self.assertLessEqual(right, 90)
                self.assertLessEqual(bottom, rows * 24 - 22)

    def test_png_write_error(self):
        with tempfile.TemporaryDirectory() as tmp:
            target = Path(tmp) / "missing" / "chart.png"
            result = subprocess.run(
                [sys.executable, "runner_top.py", "--demo", "--png", target],
                cwd=ROOT,
                text=True,
                capture_output=True,
            )
        self.assertEqual(result.returncode, 2)
        self.assertEqual(len(result.stderr.splitlines()), 1)
        self.assertIn(str(target), result.stderr)
        self.assertNotIn("Traceback", result.stderr)


class ExportArgumentsTests(unittest.TestCase):
    def test_empty_png_path(self):
        result = subprocess.run(
            [sys.executable, "runner_top.py", "--demo", "--png", ""],
            cwd=ROOT,
            text=True,
            capture_output=True,
        )
        self.assertEqual(result.returncode, 2)
        self.assertIn("--png requires a non-empty file path", result.stderr)


class PackagingTests(unittest.TestCase):
    @unittest.skipUnless(
        find_spec("setuptools"), "requires build backend setuptools>=77"
    )
    def test_wheel_contains_chart_font_and_license(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            for name in ("pyproject.toml", "README.md", "LICENSE"):
                shutil.copy(ROOT / name, root)
            shutil.copytree(ROOT / "runner_top", root / "runner_top")
            result = subprocess.run(
                [
                    sys.executable,
                    "-c",
                    "from setuptools.build_meta import build_wheel; build_wheel('dist')",
                ],
                cwd=root,
                text=True,
                capture_output=True,
            )
            self.assertEqual(result.returncode, 0, result.stderr)
            with ZipFile(next((root / "dist").glob("*.whl"))) as wheel:
                for name in ("DejaVuSansMono.ttf", "LICENSE-DejaVu.txt"):
                    path = "runner_top/fonts/" + name
                    self.assertIn(path, wheel.namelist())
                    self.assertEqual(wheel.read(path), (root / path).read_bytes())
