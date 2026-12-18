import tempfile
import unittest
from pathlib import Path
from unittest.mock import Mock

from runner_top.graphics import Graphics, Image, save_png
from runner_top.metrics import History, demo


@unittest.skipIf(Image is None, "Pillow is optional")
class ExportTests(unittest.TestCase):
    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.root = Path(directory.name)
        self.path = self.root / "chart.png"

    def test_export_replaces_link_without_touching_target(self):
        original = self.root / "original"
        original.write_bytes(b"unchanged")
        self.path.symlink_to(original)
        history = History()
        history.add(0, demo(0))
        Graphics().prepare(history.points, 80, 12, str(self.path), 0)
        self.assertEqual(original.read_bytes(), b"unchanged")
        self.assertFalse(self.path.is_symlink())
        self.assertEqual(self.path.stat().st_mode & 0o777, 0o600)
        with Image.open(self.path) as image:
            image.verify()

    def test_create_and_replace(self):
        for color in ("red", "blue"):
            image = Image.new("RGB", (4, 4), color)
            save_png(image, self.path)
            self.assertEqual(self.path.stat().st_mode & 0o777, 0o600)
            with Image.open(self.path) as saved:
                self.assertEqual(saved.tobytes(), image.tobytes())

    def test_failed_encoding_preserves_previous_export(self):
        self.path.write_bytes(b"previous")
        image = Mock()
        image.save.side_effect = OSError("encoding failed")
        with self.assertRaises(OSError):
            save_png(image, self.path)
        self.assertEqual(self.path.read_bytes(), b"previous")
        self.assertEqual(list(self.root.iterdir()), [self.path])

    def test_failed_replace_cleans_up(self):
        self.path.mkdir()
        with self.assertRaises(OSError):
            save_png(Image.new("RGB", (2, 2)), self.path)
        self.assertTrue(self.path.is_dir())
        self.assertEqual(list(self.root.iterdir()), [self.path])
