import unittest
from types import SimpleNamespace

from rich.console import Console

from runner_top.cli import retry_status
from runner_top.dashboard import View, render, summary
from runner_top.metrics import demo


class HealthTests(unittest.TestCase):
    def test_partial_precedes_all_compact_counts(self):
        snap = demo(0)
        snap.notes = ["Incomplete"]
        headline = summary(snap, "", 46)[0]
        self.assertTrue(headline.plain.startswith("PARTIAL*"))
        self.assertLessEqual(headline.cell_len, 46)
        for label in ("1/10 fail", "4 Q", "age 1:56", "5 run"):
            self.assertIn(label, headline.plain)

    def test_notes_expand_only_when_needed(self):
        snap = demo(0)
        snap.notes = [
            "Job limit reached",
            "Missing pending: timed out",
            "Recent outcomes unavailable",
        ]
        for width in (56, 76):
            warnings = summary(snap, "", width)[2:]
            self.assertEqual([line.plain[2:] for line in warnings], snap.notes)
            self.assertTrue(all(line.cell_len <= width for line in warnings))
        self.assertEqual(summary(snap, "", 120)[2].plain, "* " + " • ".join(snap.notes))
        self.assertIn("+2 more warnings", summary(snap, "", 56, note_limit=1)[-1].plain)

    def test_refresh_preserves_cache_warning_until_replaced(self):
        snap = demo(0)
        snap.cached_runs = 7
        for label in ("Refreshing…", "Refreshing fresh…"):
            lines = summary(snap, "", 46, label)
            self.assertIn(label, lines[1].plain)
            coverage = next(line for line in lines if "7 cached" in line.plain)
            style = coverage.get_style_at_offset(
                Console(), coverage.plain.index("7 cached")
            )
            self.assertEqual(style.color.name, "yellow")
            self.assertFalse(style.dim)
        status = summary(demo(1), "", 46)[1].plain
        self.assertNotIn("Refreshing", status)
        self.assertNotIn("cached", status)

    def test_retry_counts_down_without_zero_or_stale_text(self):
        snap = demo(0)
        for now, expected in [
            (10, "Retry in 2:00"),
            (70, "Retry in 1:00"),
            (129.9, "Retry in 0:01"),
            (130, ""),
        ]:
            activity = retry_status(130, now)
            self.assertEqual(activity, expected)
            status = summary(snap, "GitHub HTTP 429", 56, activity)[1].plain
            self.assertIn("STALE", status)
            self.assertIn(activity, status)
        self.assertNotIn("Retry", summary(snap, "", 56)[1].plain)
        snap.stamp = 0
        self.assertIn(
            "Retry in 1:00",
            summary(snap, "Unavailable", 56, retry_status(70, 10))[0].plain,
        )

    def test_help_reveals_hidden_reasons_on_short_screen(self):
        snap = demo(0)
        snap.notes = [
            "Job limit reached",
            "Missing pending: timed out",
            "Recent outcomes unavailable",
        ]
        args = SimpleNamespace(once=False, demo=True, repo="", graphics=None, png=None)
        view = View()
        console = Console(width=60, height=14)
        for expected in ("+1 more warning • ? all", snap.notes[-1]):
            with console.capture() as cap:
                console.print(
                    render(
                        args, view, snap, [], 60, 14, "GitHub HTTP 429", "Retry in 1:22"
                    )
                )
            self.assertIn(expected, cap.get())
            self.assertLessEqual(len(cap.get().splitlines()), 14)
            view.handle("?", snap)
