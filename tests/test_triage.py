import unittest

from runner_top.dashboard import View, details, group_header, summary, table
from runner_top.metrics import demo, sample
from runner_top.models import Step


class TriageTests(unittest.TestCase):
    def test_active_step_time_above_long_step_list(self):
        snap = demo(0)
        job = snap.jobs[0]
        job.steps = (Step("Setup", "success"),) * 29 + (job.steps[1],)
        self.assertEqual(details(job, snap.stamp)[1].plain, "running  1:00  Test 0:42")
        job.steps = (Step("Test", "in_progress"),)
        self.assertEqual(details(job, snap.stamp)[1].plain, "running  1:00  Test —")

    def test_job_suffix_and_column_alignment(self):
        snap = demo(0)
        view = View()
        job = snap.jobs[0]

        def selected_row():
            header, lines, focus, _ = table(view, view.rows(snap), job, snap, 76, False)
            self.assertEqual(lines[focus].cell_len, header.cell_len)
            return lines[focus].plain

        before = selected_row()
        job.name = "Integration / Linux / Python 3.13 / Regression tests"
        row = selected_row()
        self.assertIn("Build / …Regression tests", row)
        self.assertEqual(row.index("PR #100"), before.index("PR #100"))
        job.name = "測試" * 24 + " / nightly"
        self.assertIn("nightly", selected_row())
        view.group = 2
        self.assertIn("nightly", selected_row())

    def test_group_age_sort_and_initial_selection(self):
        snap = demo(0)
        snap.jobs = [snap.jobs[0], snap.jobs[4]]
        fast, slow = snap.jobs
        fast.labels = ("build",)
        slow.labels = ("ubuntu-latest",)
        view = View()

        def names():
            return [group for group, _ in view.rows(snap)]

        self.assertEqual(names(), ["ubuntu-latest", "build"])
        view.handle("\r", snap)
        self.assertEqual(view.saved.id, slow.id)
        view.handle("\x1b", snap)
        view.handle("s", snap)
        self.assertEqual(names(), ["build", "ubuntu-latest"])
        jobs = [job for _, items in view.rows(snap) for job in items]
        self.assertEqual(jobs[view.position(jobs)].id, slow.id)
        view.sort = 0
        fast.start = slow.start
        self.assertEqual(names(), ["build", "ubuntu-latest"])
        fast.start = None
        self.assertEqual(names(), ["ubuntu-latest", "build"])

    def test_incomplete_ages_are_lower_bounds(self):
        snap = demo(0)
        snap.jobs = [j for j in snap.jobs if j.state == "queued"][:2]
        first, second = snap.jobs
        first.created = snap.stamp - 600
        second.created = None
        for width in (40, 60, 76):
            header = group_header("pool", snap.jobs, snap.stamp, width)
            self.assertIn("≥10:00", header.plain)
            self.assertEqual(header.cell_len, width)
        self.assertIn("oldest ≥10:00", summary(snap, "", 76)[0].plain)
        self.assertIsNone(sample(snap)[0][2])
        first.created = None
        self.assertIn("oldest —", summary(snap, "", 76)[0].plain)
        first.created = second.created = snap.stamp
        self.assertIn("oldest 0:00", summary(snap, "", 76)[0].plain)
