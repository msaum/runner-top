import subprocess
import unittest
from types import SimpleNamespace
from unittest.mock import patch

from runner_top.github import collect
from runner_top.metrics import sample


class PollingTests(unittest.TestCase):
    @patch("runner_top.github.api", return_value={"workflow_runs": []})
    @patch("runner_top.github.pages")
    def test_missing_status_preserves_other_jobs(self, pages, api):
        def response(path, key):
            if "status=queued" in path:
                raise RuntimeError("HTTP 502")
            if "status=waiting" in path:
                raise subprocess.TimeoutExpired("gh", 15)
            if "status=in_progress" in path:
                return [{"id": 1, "name": "Build", "head_branch": "main"}], False
            return [], False

        api.side_effect = lambda path: (
            dict(
                jobs=[dict(id=i, name="Test", status="in_progress") for i in (1, 2)],
                total_count=2,
            )
            if "/jobs?" in path
            else {"workflow_runs": []}
        )
        pages.side_effect = response
        snap = collect(SimpleNamespace(repo="example/project"))
        self.assertEqual(len(snap.jobs), 2)
        self.assertEqual(snap.runs, 1)
        self.assertIn("queued: HTTP 502", snap.notes[0])
        self.assertIn("waiting: timed out", snap.notes[0])
        self.assertTrue(sample(snap)[1])

    @patch("runner_top.github.api", return_value={"workflow_runs": []})
    @patch("runner_top.github.pages", side_effect=RuntimeError("HTTP 503"))
    def test_all_statuses_fail(self, pages, api):
        with self.assertRaisesRegex(RuntimeError, "All run lists unavailable"):
            collect(SimpleNamespace(repo="example/project"))


class CacheTests(unittest.TestCase):
    @patch("runner_top.github.api")
    def test_refresh_cache(self, api):
        runs = [
            dict(id=i, name="CI", head_branch="main", updated_at="first")
            for i in range(9)
        ]

        def response(path):
            if "/jobs?" in path:
                return dict(jobs=[], total_count=0)
            active = runs if "status=in_progress" in path else []
            return dict(workflow_runs=active, total_count=len(active))

        api.side_effect = response
        args = SimpleNamespace(repo="example/project")

        def poll(force=False):
            api.reset_mock()
            collect(args, force)
            return api.call_count

        with patch("runner_top.github.time.monotonic", return_value=0) as clock:
            self.assertEqual(poll(), 14)
            clock.return_value = 36
            self.assertEqual(poll(), 5)
            runs[0]["updated_at"] = "second"
            self.assertEqual(poll(), 6)
            clock.return_value = 80
            self.assertEqual(poll(), 13)
            self.assertEqual(poll(True), 14)

    def test_retry_headers(self):
        from runner_top.github import GitHubCooldown, parse_response

        for headers, expected in [
            ("Retry-After: 120\r\nX-RateLimit-Reset: 400", 120),
            ("X-RateLimit-Reset: 400", 300),
            ("", 60),
        ]:
            with (
                patch("runner_top.github.time.time", return_value=100),
                self.assertRaises(GitHubCooldown) as raised,
            ):
                parse_response(
                    f"HTTP/2.0 429 Too Many Requests\r\n{headers}\r\n\r\n{{}}", "", 1
                )
            self.assertEqual(raised.exception.delay, expected)

    @patch("runner_top.github.run")
    def test_throttle_stops_new_jobs_and_next_poll_recovers(self, run):
        import json

        from runner_top.github import GitHubCooldown

        attempts = []

        def response(*args):
            path = args[-1]
            if "/jobs?" in path:
                attempts.append(path)
                if len(attempts) == 1:
                    raise GitHubCooldown("429", 120)
                return json.dumps(dict(jobs=[], total_count=0))
            runs = (
                [dict(id=i, name="CI", head_branch="main") for i in range(30)]
                if "status=in_progress" in path
                else []
            )
            return json.dumps(dict(workflow_runs=runs, total_count=len(runs)))

        run.side_effect = response
        args = SimpleNamespace(repo="example/project")
        with self.assertRaises(GitHubCooldown):
            collect(args)
        self.assertLessEqual(len(attempts), 4)
        self.assertEqual(collect(args).fetched, 30)

    @patch("runner_top.github.run")
    def test_slowest_concurrent_retry_wins(self, run):
        from threading import Barrier

        from runner_top.github import GitHubCooldown

        ready = Barrier(4, timeout=2)

        def reject(*args):
            ready.wait()
            raise GitHubCooldown("429", 5 if "status=in_progress" in args[-1] else 120)

        run.side_effect = reject
        with self.assertRaises(GitHubCooldown) as raised:
            collect(SimpleNamespace(repo="example/project"))
        self.assertEqual(raised.exception.delay, 120)
