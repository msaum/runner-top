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
            if key == "jobs":
                return [
                    dict(id=i, name="Test", status="in_progress") for i in (1, 2)
                ], False
            return [], False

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
