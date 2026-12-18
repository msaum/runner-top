import subprocess
import sys
import unittest
from threading import Barrier, Event
from types import SimpleNamespace
from unittest.mock import patch

from runner_top import limits
from runner_top.dashboard import summary
from runner_top.github import PollGuard, collect, request_session, run


class PipeTests(unittest.TestCase):
    def test_exact_response_and_combined_stream_limit(self):
        with request_session() as group, patch.object(limits, "RESPONSE_BYTES", 16):
            self.assertEqual(
                run(sys.executable, "-c", "print('a'*15)"), "a" * 15 + "\n"
            )
            with self.assertRaisesRegex(limits.LimitReached, "Response byte"):
                run(
                    sys.executable,
                    "-c",
                    "import sys;print('abc');print('x'*12,file=sys.stderr)",
                )
            self.assertFalse(group.children)
            self.assertEqual(run(sys.executable, "-c", "print('ok')"), "ok\n")

    def test_concurrent_streams_share_byte_limit(self):
        guard = PollGuard()
        ready = Barrier(4, timeout=5)

        def fetch():
            ready.wait()
            return run(sys.executable, "-c", "print('a'*31)")

        with (
            request_session() as group,
            patch.object(limits, "POLL_BYTES", 100),
            guard.workers() as workers,
        ):
            tasks = [workers.submit(fetch) for _ in range(4)]
            errors = [task.exception() for task in tasks]
        self.assertTrue(any(isinstance(e, limits.LimitReached) for e in errors))
        self.assertLessEqual(guard.budget.bytes, 100)
        self.assertFalse(group.children)

    def test_timeout_with_silent_process(self):
        with subprocess.Popen(
            [sys.executable, "-c", "import time; time.sleep(5)"],
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
        ) as child:
            try:
                with self.assertRaises(subprocess.TimeoutExpired):
                    limits.read_output(child, None, timeout=0.1)
            finally:
                child.kill()


class PollTests(unittest.TestCase):
    def setUp(self):
        self.args = SimpleNamespace(repo="example/project")
        self.runs = 1
        self.count = 1000
        self.steps = 4
        self.paths = []

    def api(self, path):
        if "/jobs?" not in path:
            runs = (
                [
                    dict(id=i, name="CI", head_branch="main", updated_at="now")
                    for i in range(self.runs)
                ]
                if "status=in_progress" in path
                else []
            )
            return dict(workflow_runs=runs, total_count=len(runs))
        self.paths.append(path)
        start = (int(path.split("page=")[-1]) - 1) * 100
        number = int(path.split("/")[-2])
        rows = [
            dict(
                id=number * 1000 + i,
                name="Build",
                status="in_progress",
                steps=[dict(name="Test", status="success") for _ in range(self.steps)],
            )
            for i in range(start, min(self.count, start + 100))
        ]
        return dict(total_count=self.count, jobs=rows)

    def poll(self):
        with patch("runner_top.github.api", self.api):
            return collect(self.args)

    def test_rolling_window_stops_on_job_limit(self):
        self.runs = 60
        with patch.object(limits, "MAX_JOBS", 125):
            snap = self.poll()
        self.assertIn("Job limit reached", snap.notes)
        self.assertEqual(len(snap.jobs), 125)
        self.assertIn("PARTIAL", summary(snap, "", 100)[1].plain)
        self.assertLessEqual(len(self.paths), 5)
        self.assertFalse(self.args.job_cache)

    def test_oversized_steps_do_not_get_materialized(self):
        with patch.object(limits, "MAX_STEPS", 11):
            snap = self.poll()
        self.assertIn("Step limit reached", snap.notes)
        self.assertEqual(sum(len(job.steps) for job in snap.jobs), 8)
        self.assertEqual(len(self.paths), 1)
        self.assertFalse(self.args.job_cache)

    def test_cache_hits_cannot_bypass_budget(self):
        self.count = 3
        self.assertFalse(self.poll().notes)
        with patch.object(limits, "MAX_STEPS", 8):
            snap = self.poll()
        self.assertEqual(len(snap.jobs), 2)
        self.assertEqual(len(self.paths), 1)
        self.assertIn("Step limit reached", snap.notes)
        self.assertFalse(self.args.job_cache)
        self.assertEqual(len(self.poll().jobs), 3)

    def test_exact_fit_is_complete(self):
        self.count = 2
        with patch.object(limits, "MAX_JOBS", 2), patch.object(limits, "MAX_STEPS", 8):
            self.assertFalse(self.poll().notes)
            self.assertEqual(self.poll().cached_runs, 1)

    def test_cache_charges_original_response_size(self):
        self.count = 3
        self.poll()
        key, (stamp, jobs, _) = next(iter(self.args.job_cache.items()))
        self.args.job_cache[key] = (stamp, jobs, limits.POLL_BYTES + 1)
        snap = self.poll()
        self.assertIn("Poll byte limit reached", snap.notes)
        self.assertFalse(snap.jobs)
        self.assertFalse(self.args.job_cache)

    def test_oversized_page_stops_further_work_and_keeps_previous_page(self):
        from concurrent.futures import wait

        self.runs = 4
        self.count = 100
        original = self.api
        released = Event()

        def release_after_first_completion(*args, **kwargs):
            result = wait(*args, **kwargs)
            released.set()
            return result

        def response(path):
            if "status=queued" in path:
                return dict(
                    workflow_runs=[dict(id=10, name="CI", head_branch="main")],
                    total_count=1,
                )
            if "/0/jobs?" in path:
                if path.endswith("page=2"):
                    if not released.wait(3):
                        raise RuntimeError("no other worker finished")
                    run(sys.executable, "-c", "print('x'*100)")
                return dict(original(path), total_count=101)
            return original(path)

        with (
            patch.object(limits, "RESPONSE_BYTES", 32),
            request_session(),
            patch("runner_top.github.wait", release_after_first_completion),
            patch("runner_top.github.api", response),
        ):
            snap = collect(self.args)
        self.assertTrue(released.is_set())
        self.assertGreaterEqual(len(snap.jobs), 200)
        self.assertTrue(set(range(100)).issubset(job.id for job in snap.jobs))
        self.assertFalse(any("/10/jobs?" in path for path in self.paths))
        self.assertIn("Response byte limit reached", snap.notes)
        self.assertIn("PARTIAL", summary(snap, "", 80)[1].plain)
        self.assertFalse(any(key[1] == 0 for key in self.args.job_cache))
