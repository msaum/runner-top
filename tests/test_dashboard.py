import unittest
from types import SimpleNamespace
from unittest.mock import patch

from rich.console import Console

from runner_top.dashboard import View, render
from runner_top.github import collect, job_info
from runner_top.hosting import hosting
from runner_top.metrics import History, demo, sample
from runner_top.models import Job, Snapshot


class DashboardTests(unittest.TestCase):
    def test_assignment(self):
        job = job_info(
            dict(name="Run", head_branch="main"),
            dict(
                id=4,
                status="queued",
                name="CI",
                labels=["linux", "self-hosted"],
                runner_group_name="build",
                created_at="2026-01-01T00:00:00Z",
            ),
        )
        self.assertEqual(job.group, "build")
        self.assertEqual(job.target, "linux, self-hosted")
        self.assertFalse(job.runner)
        self.assertEqual(hosting(job), "self-hosted label")
        snap = Snapshot(
            [job, Job(5, "pending", "Run", "CI", "main", created=0)],
            stamp=job.created + 120,
        )
        self.assertEqual(sample(snap), ((0, 1, 2), False))

    def test_poll_gaps(self):
        h = History()
        h.add(100, demo(0))
        h.add(130, demo(1))
        self.assertEqual(len(h.points), 7)
        self.assertIsNone(h.points[1][0][0])

    @patch("runner_top.github.api", return_value={"workflow_runs": []})
    @patch("runner_top.github.pages")
    def test_running_priority(self, pages, api):
        def listing(path, key):
            if "status=queued" in path:
                return [{"id": i} for i in range(65)], False
            if "status=in_progress" in path:
                return [{"id": 100, "name": "Build", "head_branch": "main"}], False
            if "/100/jobs" in path:
                return [dict(id=42, name="Test", status="in_progress")], False
            return [], False

        pages.side_effect = listing
        snap = collect(SimpleNamespace(repo="example/test"))
        self.assertEqual((snap.runs, snap.fetched), (66, 60))
        self.assertEqual(snap.jobs[0].id, 42)
        self.assertTrue(snap.notes)

    def test_controls(self):
        snap = demo(0)
        view = View()
        for key in "gsfWeb\r":
            view.handle(key, snap)
        self.assertEqual((view.group, view.sort), (1, 1))
        self.assertTrue(view.rows(snap))
        self.assertTrue(
            all(j.workflow == "Web" for _, jobs in view.rows(snap) for j in jobs)
        )
        view.handle("\r", snap)
        self.assertTrue(view.details)

    def test_resize(self):
        a = SimpleNamespace(demo=True, repo="", once=False, graphics=None, png=None)
        snap = demo(0)
        v = View()
        for width, height in [(80, 24), (120, 40), (60, 18)]:
            console = Console(width=width, height=height)
            with console.capture() as captured:
                console.print(render(a, v, snap, [sample(snap)], width, height))
            lines = captured.get().splitlines()
            self.assertLessEqual(len(lines), height)
            self.assertIn("RUNNER", lines[0])
            self.assertTrue(any("ci-runner" in line for line in lines))

    def test_selection_removed_and_stale(self):
        a = SimpleNamespace(demo=True, repo="", once=False, graphics=None, png=None)
        snap = demo(0)
        view = View(selected=999, details=True)
        console = Console(width=80, height=24)
        with console.capture() as result:
            console.print(
                render(a, view, snap, [sample(snap)], 80, 24, "API unavailable")
            )
        self.assertIn("STALE", result.get())
        self.assertIn("left the active list", result.get())
        self.assertFalse(view.details)

    @patch("runner_top.dashboard.webbrowser.open")
    def test_open_selected(self, browser):
        snap = demo(0)
        job = snap.jobs[0]
        view = View(selected=job.id)
        job.url = "https://example.org/"
        view.handle("o", snap)
        browser.assert_not_called()
        job.url = "https://github.com/example/project/actions/runs/2/job/3"
        view.handle("o", snap)
        browser.assert_called_once_with(job.url)
