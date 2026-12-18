import unittest
from types import SimpleNamespace
from unittest.mock import patch

from rich.console import Console

from runner_top.dashboard import View, render
from runner_top.github import collect, job_info
from runner_top.hosting import hosting
from runner_top.metrics import History, demo, duration, sample, window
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
        h.add(160, None)
        h.add(190, demo(3))
        points, cadence = window(h.points, 30)
        self.assertEqual((len(points), cadence), (4, 30))
        self.assertEqual(points[2], ((None, None, None), "!"))
        self.assertEqual(duration(3724), "1:02:04")

    @patch("runner_top.github.api", return_value={"workflow_runs": []})
    @patch("runner_top.github.pages")
    def test_running_priority(self, pages, api):
        def listing(path, key):
            if "status=queued" in path:
                return [{"id": i} for i in range(65)], False
            if "status=in_progress" in path:
                return [{"id": 100, "name": "Build", "head_branch": "main"}], False
            return [], False

        def jobs(path):
            if "/100/jobs?" in path:
                return dict(
                    jobs=[dict(id=42, name="Test", status="in_progress")], total_count=1
                )
            return dict(jobs=[], workflow_runs=[], total_count=0)

        api.side_effect = jobs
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
                console.print(
                    render(a, v, snap, [(snap.stamp, sample(snap))], width, height)
                )
            lines = captured.get().splitlines()
            self.assertLessEqual(len(lines), height)
            self.assertIn("RUNNER", lines[0])
            self.assertTrue(any("Build / Test" in line for line in lines))
            self.assertEqual(any("ci-runner" in line for line in lines), width >= 72)
            self.assertEqual("s/grid" in captured.get(), height >= 20)

    def test_selection_removed_and_stale(self):
        a = SimpleNamespace(demo=True, repo="", once=False, graphics=None, png=None)
        snap = demo(0)
        view = View(
            selected=999,
            details=True,
            saved=Job(999, "queued", "Test", "Old", "main"),
            saved_at=snap.stamp,
        )
        console = Console(width=80, height=24)
        with console.capture() as result:
            console.print(
                render(
                    a,
                    view,
                    snap,
                    [(snap.stamp, sample(snap))],
                    80,
                    24,
                    "API unavailable",
                )
            )
        self.assertIn("STALE", result.get())
        self.assertIn("left the active list", result.get())
        self.assertTrue(view.details)
        self.assertIn("Test / Old", result.get())

    @patch("runner_top.dashboard.webbrowser.open")
    def test_open_selected(self, browser):
        snap = demo(0)
        job = snap.jobs[0]
        view = View(repo="example/project", selected=job.id)
        job.url = "https://example.org/"
        view.handle("o", snap)
        browser.assert_not_called()
        job.url = "https://github.com/example/project/actions/runs/2/job/3"
        view.handle("o", snap)
        browser.assert_called_once_with(job.url)

    def test_filter_survives_details(self):
        v = View(query="Build")
        snap = demo(0)
        v.handle("\r", snap)
        v.handle("?", snap)
        v.handle("\x1b", snap)
        self.assertTrue(v.details)
        v.handle("\x1b", snap)
        self.assertFalse(v.details)
        self.assertEqual(v.query, "Build")
        v.handle("f", snap)
        v.handle("\x15", snap)
        self.assertEqual(v.query, "")

    def test_partial_and_failure(self):
        a = SimpleNamespace(demo=True, repo="", once=False, graphics=None, png=None)
        snap = demo(0)
        snap.notes = ["Incomplete run list"]
        v = View()
        console = Console(width=60, height=16)
        with console.capture() as cap:
            console.print(render(a, v, snap, [], 60, 16))
        self.assertIn("PARTIAL", cap.get())
        self.assertIn("Observed", cap.get())
        v.handle("x", snap)
        with console.capture() as cap:
            console.print(render(a, v, snap, [], 60, 16))
        self.assertIn("#42", cap.get())

    def test_no_false_zero(self):
        from runner_top.dashboard import summary

        self.assertNotIn(
            "0 running", summary(Snapshot(stamp=0), "offline", 80)[0].plain
        )

    def test_sparse_history(self):
        for seconds in [30, 90, 240]:
            h = History()
            for t in [0, 1, 2, 4, 5]:
                h.add(seconds * t, demo(t))
            data, interval = window(h.points, 60)
            self.assertEqual(interval, 30)
            self.assertEqual(len(data), 5 * seconds // 30 + 1)
            self.assertEqual(data[3 * seconds // 30][1], "held")

    def test_cancel_filter_and_recover_details(self):
        snap = demo(0)
        v = View(selected=0, query="Build")
        for key in "fzzz\x1b":
            v.handle(key, snap)
        self.assertEqual((v.query, v.selected), ("Build", 0))
        v.handle("\r", snap)
        a = SimpleNamespace(demo=True, repo="", once=False, graphics=None, png=None)
        console = Console(width=80, height=24)
        for data, warning in [(Snapshot(notes=["incomplete"]), True), (snap, False)]:
            with console.capture() as cap:
                console.print(render(a, v, data, [], 80, 24))
            self.assertEqual("last known details" in cap.get(), warning)
            self.assertTrue(v.details)

    def test_warning_and_coverage(self):
        from runner_top.dashboard import summary

        snap = demo(0)
        snap.notes = ["Some jobs missing"]
        text = "\n".join(
            line.plain for line in summary(snap, "Network unavailable", 56)
        )
        for marker in ("STALE", "PARTIAL", "Some jobs missing", "Network unavailable"):
            self.assertIn(marker, text)

    def test_sparse_indicators(self):
        from runner_top.graphics import graphs

        h = History()
        snap = demo(0)
        h.add(0, Snapshot())
        h.add(30, None)
        snap.notes = ["Incomplete"]
        h.add(60, snap)
        self.assertTrue(graphs(h.points, 80, 1)[0].plain.endswith("─!*"))

    def test_failure_open(self):
        with patch("runner_top.dashboard.webbrowser.open") as browser:
            snap = demo(0)
            snap.done[-1]["html_url"] = (
                "https://github.com/example/project/actions/runs/1"
            )
            view = View(repo="example/project")
            for key in "xo":
                view.handle(key, snap)
            browser.assert_called_once_with(snap.done[-1]["html_url"])

    def test_selection_tracks_position_after_departure(self):
        a = SimpleNamespace(demo=True, repo="", once=False, graphics=None, png=None)
        snap = demo(0)
        view = View()

        def ordered():
            return [job for _, items in view.rows(snap) for job in items]

        jobs = ordered()
        view.selected = jobs[4].id
        render(a, view, snap, [], 80, 24)
        snap.jobs.remove(jobs[4])
        render(a, view, snap, [], 80, 24)
        self.assertEqual(view.selected, ordered()[4].id)
        view.handle("j", snap)
        self.assertEqual(view.selected, ordered()[5].id)
        snap.jobs.remove(ordered()[5])
        view.handle("j", snap)
        self.assertEqual(view.selected, ordered()[6].id)

    def test_health_precedes_metadata(self):
        from runner_top.dashboard import summary

        for width in [60, 80, 120]:
            snap = demo(0)
            snap.notes = ["Incomplete"]
            headline, status, *_ = summary(snap, "Network unavailable", width - 4)
            self.assertLessEqual(headline.cell_len, width - 4)
            for label in ["1/10 failed", "4 queued", "oldest 1:56", "5 running"]:
                self.assertIn(label, headline.plain)
            self.assertIn("STALE", status.plain)
            self.assertTrue(headline.plain.startswith("PARTIAL*"))

    def test_warnings_do_not_highlight_coverage(self):
        from runner_top.dashboard import summary

        snap = demo(0)
        snap.notes = ["Incomplete"]
        headline, status, *_ = summary(snap, "Unavailable", 56)
        console = Console()
        for word, line in [("STALE", status), ("PARTIAL*", headline)]:
            self.assertTrue(
                line.get_style_at_offset(console, line.plain.index(word)).bold
            )
        for word in ["ago", "runs"]:
            style = status.get_style_at_offset(console, status.plain.index(word))
            self.assertTrue(style.dim)
            self.assertFalse(style.bold)

    def test_peak_survives_poll_change(self):
        from runner_top.graphics import graphs

        h = History()
        for t, n in [(0, 1), (5, 9), (10, 2), (110, 1), (210, 1)]:
            h.add(
                t,
                Snapshot(
                    [
                        Job(i, "queued", "CI", "job", "main", created=0)
                        for i in range(n)
                    ],
                    stamp=t,
                ),
            )
        data, cadence = window(h.points, 60)
        self.assertEqual(cadence, 30)
        self.assertEqual(data[0][0][1], 9)
        self.assertEqual(data[1][0][1], 2)
        self.assertLess(abs((len(data) - 1) * cadence - 205), cadence)
        self.assertIn("Queued 1", graphs(h.points, 80, 2)[2].plain)

    def test_failed_poll_and_immediate_retry(self):
        from runner_top.graphics import graphs

        h = History()
        for t in [0, 30, 60, 90, 95]:
            h.add(t, None if t == 90 else demo(0))
        self.assertEqual(window(h.points, 60)[0][-1][1], "!")
        line = graphs(h.points, 80, 1)[0].plain
        self.assertIn("Running 5", line)
        self.assertTrue(line.endswith("!"))

    def test_queue_columns_stay_aligned_in_sticky_headers(self):
        from runner_top.dashboard import table

        snap = Snapshot(
            [
                Job(
                    i,
                    "queued" if i % 10 <= i // 10 else "in_progress",
                    "Build",
                    "Test",
                    "main",
                    labels=(str(i // 10) + "-very-long-label" * 4,),
                    created=100 - i,
                    start=10,
                )
                for i in range(100)
            ],
            stamp=200,
        )
        view = View(selected=7)
        positions = set()
        for sort in range(3):
            view.sort = sort
            _, lines, _, headings = table(
                view, view.rows(snap), snap.jobs[7], snap, 76, False
            )
            self.assertEqual(len(headings), 10)
            for index in headings:
                line = lines[index].plain
                self.assertEqual(len(line), 76)
                positions.add(
                    (line.index("queued"), line.index("oldest"), line.index("running"))
                )
        self.assertEqual(len(positions), 1)
        console = Console(width=80, height=24)
        a = SimpleNamespace(once=False, demo=True, repo="", graphics=None, png=None)
        with console.capture() as cap:
            console.print(render(a, view, snap, [], 80, 24))
        self.assertIn("0-very-long-label", cap.get())
        self.assertIn("oldest     1:40", cap.get())

    def test_failed_run_columns(self):
        from runner_top.dashboard import failure_table

        r = dict(
            conclusion="timed_out",
            run_number=482,
            name="Build",
            head_branch="main",
            display_title="Fix flaky test",
            updated_at="1970-01-01T00:00:00Z",
        )
        for width in [76, 56]:
            header, rows = failure_table([r], 724, width, 0)
            self.assertEqual(rows[0].cell_len, width)
            self.assertEqual(header.cell_len, width)
            self.assertIn("timed_out", rows[0].plain)
            self.assertIn("12:04", rows[0].plain)
            if width == 76:
                self.assertIn("Fix flaky test", rows[0].plain)
            else:
                self.assertTrue(rows[0].plain.endswith("…"))

    def test_visible_modes_and_modal_shortcuts(self):
        snap = demo(0)
        view = View()
        a = SimpleNamespace(once=False, demo=True, repo="", graphics=None, png=None)
        console = Console(width=80, height=24)
        for keys, labels in [("", "g target  s age"), ("gs", "g group  s state")]:
            for key in keys:
                view.handle(key, snap)
            with console.capture() as cap:
                console.print(render(a, view, snap, [], 80, 24))
            self.assertIn(labels, cap.get())
        for key in ["?", "x", "\r"]:
            view.handle(key, snap)
            for k in "gsc":
                view.handle(k, snap)
            self.assertEqual((view.group, view.sort, view.mode), (1, 1, "auto"))
            view.handle("\x1b", snap)

    def test_failure_selection_tracks_run_id(self):
        runs = [
            dict(
                id=i,
                conclusion="failure",
                html_url=f"https://github.com/example/project/actions/runs/{i}",
            )
            for i in (2, 1)
        ]
        snap = Snapshot(done=runs)
        view = View(repo="example/project")
        view.handle("x", snap)
        view.handle("j", snap)
        runs.insert(0, dict(id=3, conclusion="failure"))
        with patch("runner_top.dashboard.webbrowser.open") as browser:
            view.handle("o", snap)
            browser.assert_called_once_with(runs[2]["html_url"])
        self.assertEqual(view.failure_index, 2)
