import unittest
from queue import SimpleQueue
from threading import Event
from unittest.mock import patch

from runner_top.github import discover_repo
from runner_top.limits import DiscoveryBudget, LimitReached
from runner_top.picker import load_pages


class DiscoveryLimitsTests(unittest.TestCase):
    @patch("runner_top.github.api")
    def test_automatic_discovery_shares_one_request_limit(self, api):
        inventory = [{"full_name": f"org/app{i}"} for i in range(1000)]

        def response(path, **kwargs):
            if path.startswith("user/"):
                start = (int(path.rsplit("=", 1)[1]) - 1) * 100
                return inventory[start : start + 100]
            return {"total_count": 0, "workflows": []}

        api.side_effect = response
        with self.assertRaisesRegex(LimitReached, "-R OWNER/REPO"):
            discover_repo()
        self.assertEqual(api.call_count, 100)

    @patch("runner_top.github.api")
    def test_short_workflow_page_ends_pagination(self, api):
        api.side_effect = [
            [{"full_name": "org/a"}, {"full_name": "org/b"}],
            {"total_count": 9999, "workflows": []},
            {"total_count": 9999, "workflows": [{"state": "active"}]},
        ]
        self.assertEqual(discover_repo(), "org/b")
        self.assertEqual(api.call_count, 3)

    @patch("runner_top.github.api")
    def test_one_repository_page_limit(self, api):
        page = {"total_count": 1001, "workflows": [{"state": "disabled"}] * 100}
        api.side_effect = [[{"full_name": "org/example"}]] + [page] * 10
        with self.assertRaisesRegex(LimitReached, "workflow page"):
            discover_repo()
        self.assertEqual(api.call_count, 11)

    @patch("runner_top.github.api")
    def test_workflow_limit_spans_repositories(self, api):
        page = {"total_count": 1000, "workflows": [{"state": "disabled"}] * 100}
        api.side_effect = [[{"full_name": f"org/app{i}"} for i in range(10)]] + [
            page
        ] * 50
        with self.assertRaisesRegex(LimitReached, "workflow limit"):
            discover_repo()
        self.assertEqual(api.call_count, 51)

    @patch("runner_top.github.api")
    def test_picker_keeps_loaded_pages_and_reports_limit(self, api):
        api.return_value = [{"full_name": f"org/app{i}"} for i in range(100)]
        results = SimpleQueue()
        load_pages(results, Event())
        for _ in range(50):
            entries, more, error = results.get_nowait()
            self.assertEqual(len(entries), 100)
            self.assertTrue(more)
            self.assertIsNone(error)
        entries, more, error = results.get_nowait()
        self.assertFalse(more)
        self.assertIn("-R OWNER/REPO", str(error))
        self.assertEqual(api.call_count, 50)

    def test_budget_checks_time_and_bytes(self):
        with patch("runner_top.limits.time.monotonic", return_value=1) as clock:
            budget = DiscoveryBudget()
            budget.begin()
            clock.return_value = 46
            with self.assertRaisesRegex(LimitReached, "time limit"):
                budget.begin()
        budget = DiscoveryBudget()
        with patch("runner_top.limits.POLL_BYTES", 10):
            budget.charge(9)
            with self.assertRaisesRegex(LimitReached, "byte limit"):
                budget.charge(2)
