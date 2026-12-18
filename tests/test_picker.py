import unittest
from unittest.mock import patch

from runner_top.cli import main
from runner_top.picker import Picker


class PickerTests(unittest.TestCase):
    def test_filter_move_and_select(self):
        picker = Picker({"demo/app": "", "org/web-app": "", "org/app-test": ""})
        for char in "ORG app":
            picker.key(char)
        self.assertEqual(picker.matches(), ["org/web-app", "org/app-test"])
        picker.key("\x1b[B")
        self.assertEqual(picker.key("\r"), "org/app-test")
        picker.key("\x1b[A")
        self.assertEqual(picker.key("\r"), "org/web-app")
        picker.key("z")
        self.assertIsNone(picker.key("\r"))
        picker.key("\x15")
        self.assertEqual(picker.key("\r"), "demo/app")
        self.assertEqual(picker.key("\x1b"), "")

    @patch("runner_top.cli.choose_repo", return_value="")
    @patch("runner_top.cli.collect")
    def test_cancel(self, collect, choose):
        with (
            patch("sys.argv", ["runner-top"]),
            patch("runner_top.cli.Console") as console,
            patch("sys.stdin.isatty", return_value=True),
        ):
            console.return_value.is_dumb_terminal = False
            main()
        choose.assert_called_once()
        collect.assert_not_called()

    @patch("runner_top.cli.choose_repo")
    @patch("runner_top.cli.discover_repo", return_value="org/example")
    @patch("runner_top.cli.collect")
    def test_snapshot_does_not_prompt(self, collect, discover, choose):
        from runner_top.models import Snapshot

        collect.return_value = Snapshot()
        with (
            patch("sys.argv", ["runner-top", "--once"]),
            patch("runner_top.cli.Console.print"),
        ):
            main()
        choose.assert_not_called()
        discover.assert_called_once()


class PagingTests(unittest.TestCase):
    def test_paging(self):
        picker = Picker({str(i): "" for i in range(60)})
        picker.key("\x1b[6~", 20)
        self.assertEqual(picker.index, 13)
        picker.key("\x1b[F")
        self.assertEqual(picker.index, 59)
        picker.key("\x1b[H")
        self.assertEqual(picker.index, 0)
