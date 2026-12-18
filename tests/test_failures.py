import unittest
from types import SimpleNamespace

from rich.console import Console

from runner_top.dashboard import View, failure_table, render, summary
from runner_top.metrics import demo


class FailureTests(unittest.TestCase):
    def setUp(self):
        self.snap = demo(0)
        self.snap.done = [
            dict(
                self.snap.done[-1],
                id=i,
                run_number=12000 + i,
                conclusion=outcome,
                name="Integration tests on Linux",
                head_branch=f"feature/queue-latency-{i}",
                display_title=f"Fix job queue latency on worker {i}",
            )
            for i, outcome in enumerate(("failure", "timed_out", "startup_failure"))
        ]
        self.view = View(repo="example/repo")
        self.view.handle("x", self.snap)

    def screen(self, width=50, height=16):
        console = Console(width=width, height=height)
        args = SimpleNamespace(once=False, demo=True, repo="", graphics=None, png=None)
        with console.capture() as captured:
            console.print(render(args, self.view, self.snap, [], width, height))
        text = captured.get()
        self.assertLessEqual(len(text.splitlines()), height)
        return text

    def test_compact_columns(self):
        for width in (46, 76):
            header, rows = failure_table(self.snap.done, self.snap.stamp, width)
            for line in [header, *rows]:
                self.assertEqual(line.cell_len, width)
            if width == 46:
                self.assertIn("Integration…", rows[0].plain)
            for field in ("BRANCH", "TITLE"):
                self.assertEqual(field in header.plain, width == 76)

    def test_selected_context_tracks_navigation(self):
        for index, key in [(0, None), (1, "j"), (0, "k")]:
            if key:
                self.view.handle(key, self.snap)
            screen = self.screen()
            for field in ("name", "head_branch", "display_title"):
                self.assertIn(self.snap.done[index][field], screen)

    def test_single_run_uses_free_table_rows_for_wrapped_title(self):
        self.snap.done = self.snap.done[:1]
        self.snap.done[0]["display_title"] = "a" * 37 + "remaining title"
        screen = self.screen(height=13)
        self.assertIn("remaining title", screen)
        self.assertIn("› failure", screen)

    def test_long_title_preserves_selected_row(self):
        self.snap.done[0]["display_title"] = "long title " * 100
        self.assertIn("› failure", self.screen())

    def test_inspect_scroll_and_return(self):
        run = self.snap.done[1]
        run["display_title"] = "wrapped " * 50
        run["html_url"] = "https://github.com/example/repo/actions/runs/1"
        for key in ("\x1b[B", "\r"):
            self.view.handle(key, self.snap)
        screen = self.screen()
        self.assertIn("Run #12001  timed_out", screen)
        self.assertIn(run["name"], screen)
        self.assertIn(run["head_branch"], screen)
        for _ in range(5):
            self.view.handle("\x1b[6~", self.snap, 16)
        self.assertIn(run["updated_at"], self.screen())
        self.assertIn("Link", self.screen())
        self.snap.done.insert(0, dict(run, id=100, run_number=999))
        self.view.handle("\x1b", self.snap)
        self.assertIn("↵ details", self.screen())
        self.assertEqual(self.view.failure_id, 1)
        self.assertEqual(self.view.failure_index, 2)
        self.view.handle("\x1b", self.snap)
        self.assertFalse(self.view.recent)

    def test_disappearing_failure_does_not_retarget_link(self):
        from unittest.mock import patch

        url = "https://github.com/example/repo/actions/runs/123"
        self.snap.done[0]["html_url"] = url
        self.view.handle("\r", self.snap)
        self.snap.done.pop(0)
        self.assertIn("last known details", self.screen(80))
        with patch("runner_top.dashboard.webbrowser.open") as browser:
            self.view.handle("o", self.snap)
            browser.assert_called_once_with(url)
        self.view.handle("\r", self.snap)
        self.assertIsNone(self.view.inspected_run)
        self.assertTrue(self.view.recent)

    def test_failure_fraction_counts_only_successes_and_failures(self):
        other = [
            dict(conclusion=value)
            for value in ("cancelled", "skipped", "neutral", None)
        ]
        self.snap.done += other + [dict(conclusion="success")]
        self.assertIn("3/4 failed", summary(self.snap, "", 76)[0].plain)
        self.snap.done = other
        self.assertIn("— failed", summary(self.snap, "", 76)[0].plain)
        self.snap.done.append(dict(conclusion="success"))
        self.assertIn("0/1 failed", summary(self.snap, "", 76)[0].plain)

    def test_failures_hint_is_a_key_and_fits_exactly(self):
        hint = "  [x] failures"
        status = summary(self.snap, "", 76)[1]
        self.assertTrue(status.plain.endswith(hint))
        self.assertIn(hint, summary(self.snap, "", status.cell_len)[1].plain)
        self.assertNotIn(hint, summary(self.snap, "", status.cell_len - 1)[1].plain)
