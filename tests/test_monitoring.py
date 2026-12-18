import unittest

from runner_top.dashboard import View, details
from runner_top.github import job_info
from runner_top.graphics import graphs
from runner_top.metrics import History, demo
from runner_top.models import Step


class MonitoringTests(unittest.TestCase):
    def test_filter_terms_span_fields_and_match_display_names(self):
        snap = demo(0)

        def matches(query):
            return [
                job.id for _, items in View(query=query).rows(snap) for job in items
            ]

        self.assertEqual(len(matches("  ")), 9)
        self.assertEqual(sorted(matches("RUNNING")), list(range(5)))
        self.assertEqual(matches("in_progress"), matches("running"))
        self.assertEqual(sorted(matches("queued build")), list(range(50, 54)))
        self.assertEqual(matches("  BUILD   Queued "), matches("queued build"))
        self.assertEqual(matches("Web queued"), [])

    def test_step_duration_uses_snapshot_timestamp(self):
        job = job_info(
            dict(name="CI", head_branch="main"),
            dict(
                id=8,
                status="in_progress",
                name="Build",
                steps=[
                    dict(
                        name="Checkout",
                        status="completed",
                        conclusion="success",
                        started_at="1970-01-01T00:00:00Z",
                        completed_at="1970-01-01T00:00:18Z",
                    ),
                    dict(
                        name="Test",
                        status="in_progress",
                        started_at="1970-01-01T00:00:18Z",
                        completed_at=None,
                    ),
                    dict(name="Upload", status="queued", started_at=None),
                ],
            ),
        )
        lines = [" ".join(line.plain.split()) for line in details(job, 60)]
        self.assertIn("success 0:18 Checkout", lines)
        self.assertIn("running 0:42 Test", lines)
        self.assertIn("queued — Upload", lines)
        self.assertEqual([s.elapsed(90) for s in job.steps], [18, 72, None])
        self.assertIsNone(Step("Skipped", "skipped", 0, 1).elapsed(40))
        self.assertIsNone(Step("Unknown", "failure", 0, None).elapsed(40))

    def test_compact_peaks_keep_plot_width(self):
        h = History()
        for t in range(-120, 1, 6):
            h.add(600 + t * 5, demo(t))
        lines = graphs(h.points, 80, 1)
        self.assertEqual(len(lines), 4)
        for line, expected in zip(
            lines, ["Running 5 ↑8", "Queued 4 ↑4", "Oldest 1:56 ↑4:56"]
        ):
            self.assertEqual(line.cell_len, 76)
            prefix, plot = line.plain.split("│")
            self.assertEqual(len(plot), 58)
            self.assertEqual(prefix.strip(), expected)

    def test_long_queued_age_retains_peak(self):
        for age in [60, 600, 1200]:
            line = graphs([(0, ((5, 4, age), False))], 80, 1)[2]
            self.assertIn("↑", line.plain)
            self.assertEqual(line.cell_len, 76)
            if age == 60:
                self.assertIn("1:00:00↑1:00:00", line.plain)
