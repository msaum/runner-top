import unittest
from unittest.mock import patch

from runner_top.cli import main
from runner_top.picker import Picker


class PickerTests(unittest.TestCase):
    def test_filter_move_and_select(self):
        picker = Picker({"demo/app": "", "org/web-app": "", "org/app-test": ""})
        for char in "ORG app":
            picker.key(char)
        self.assertEqual(picker.matches(), ["org/web-app", "org/app-test"])
        picker.key("\x1b[B")
        self.assertEqual(picker.key("\r"), "org/app-test")
        picker.key("\x1b[A")
        self.assertEqual(picker.key("\r"), "org/web-app")
        picker.key("z")
        self.assertIsNone(picker.key("\r"))
        picker.key("\x15")
        self.assertEqual(picker.key("\r"), "demo/app")
        self.assertEqual(picker.key("\x1b"), "")

    @patch("runner_top.cli.choose_repo", return_value="")
    @patch("runner_top.cli.collect")
    def test_cancel(self, collect, choose):
        with (
            patch("sys.argv", ["runner-top"]),
            patch("runner_top.cli.Console") as console,
            patch("sys.stdin.isatty", return_value=True),
        ):
            console.return_value.is_dumb_terminal = False
            main()
        choose.assert_called_once()
        collect.assert_not_called()

    @patch("runner_top.cli.choose_repo")
    @patch("runner_top.cli.discover_repo", return_value="org/example")
    @patch("runner_top.cli.collect")
    def test_snapshot_does_not_prompt(self, collect, discover, choose):
        from runner_top.models import Snapshot

        collect.return_value = Snapshot()
        with (
            patch("sys.argv", ["runner-top", "--once"]),
            patch("runner_top.cli.Console.print"),
        ):
            main()
        choose.assert_not_called()
        discover.assert_called_once()


class PagingTests(unittest.TestCase):
    def test_paging(self):
        picker = Picker({str(i): "" for i in range(60)})
        picker.key("\x1b[6~", 20)
        self.assertEqual(picker.index, 13)
        picker.key("\x1b[F")
        self.assertEqual(picker.index, 59)
        picker.key("\x1b[H")
        self.assertEqual(picker.index, 0)


class BackgroundPickerTests(unittest.TestCase):
    def test_cancel_during_page_load_discards_late_results(self):
        from queue import SimpleQueue
        from threading import Event, Thread

        from runner_top.picker import load_pages

        stop, blocked, release = Event(), Event(), Event()
        results = SimpleQueue()

        def page(number, budget):
            if number == 2:
                blocked.set()
                release.wait(2)
            return [{"full_name": f"example/repo{number}"}], True

        with patch("runner_top.picker.repo_page", side_effect=page) as fetch:
            thread = Thread(target=load_pages, args=(results, stop), daemon=True)
            thread.start()
            try:
                self.assertTrue(blocked.wait(1))
                self.assertEqual(
                    results.get_nowait()[0][0]["full_name"], "example/repo1"
                )
            finally:
                stop.set()
                release.set()
                thread.join(1)
            self.assertFalse(thread.is_alive())
            self.assertTrue(results.empty())
            self.assertEqual(fetch.call_count, 2)

    def test_picker_cleanup_does_not_cancel_dashboard(self):
        import sys

        from runner_top.github import RequestGroup, request_session, run

        requests = RequestGroup()
        with request_session():
            with request_session(requests):
                requests.cancel()
                with self.assertRaisesRegex(RuntimeError, "cancelled"):
                    run(sys.executable, "-c", "print('never')")
            self.assertEqual(run(sys.executable, "-c", "print('ok')").strip(), "ok")


class PickerDisplayTests(unittest.TestCase):
    def screen(self, picker, width=40, height=12, loading=False, warning=""):
        from rich.console import Console

        console = Console(width=width, height=height)
        with console.capture() as capture:
            console.print(picker.panel(width, height, loading, warning))
        self.assertLessEqual(len(capture.get().splitlines()), height)
        return capture.get()

    def test_narrow_names_remain_distinct_and_selectable(self):
        prefix = "team/cloud-integration-service-client-"
        picker = Picker({prefix + side: "" for side in ("frontend", "backend")})
        screen = self.screen(picker)
        rows = [line for line in screen.splitlines() if "team/" in line]
        self.assertEqual(len(rows), 2)
        self.assertIn("-frontend", rows[0])
        self.assertIn("-backend", rows[1])
        picker.key("\x1b[B")
        self.assertEqual(picker.key("\r"), prefix + "backend")

    def test_loading_and_partial_feedback_under_filter(self):
        picker = Picker(query="api")
        self.assertIn("Loading repositories…", self.screen(picker, loading=True))
        picker.repos.update({f"org/app-{i}": "" for i in range(100)})
        screen = self.screen(picker, loading=True)
        self.assertIn("100 loaded", screen)
        self.assertIn("Loading repositories…", screen)
        picker.repos["org/api"] = ""
        screen = self.screen(picker, warning="Partial list • network error")
        self.assertIn("1/1", screen)
        self.assertIn("101 loaded • partial", screen)
        self.assertIn("network error", screen)
        self.assertEqual(picker.key("\r"), "org/api")

    def test_moving_and_redrawing_reuse_filter_until_page_or_query_changes(self):
        picker = Picker({f"org/repo-{i}": "" for i in range(10000)}, query="Org repo")
        matches = picker.matches()
        picker.key("\x1b[B")
        self.screen(picker)
        self.assertIs(picker.matches(), matches)
        self.assertEqual(picker.key("\r"), "org/repo-1")
        picker.repos["org/repo-extra"] = ""
        self.assertEqual(len(picker.matches()), 10001)
        for char in "-extra":
            picker.key(char)
        self.assertEqual(picker.matches(), ["org/repo-extra"])

    def test_escape_clears_then_cancels(self):
        picker = Picker({"org/first": "", "org/second": ""}, query="org", index=1)
        self.assertIn("Esc clear", self.screen(picker))
        self.assertIsNone(picker.key("\x1b"))
        self.assertEqual((picker.query, picker.index), ("", 0))
        self.assertIn("Esc cancel", self.screen(picker))
        self.assertEqual(picker.key("\x1b"), "")
        picker.key("z")
        self.assertEqual(picker.key("\x04"), "")

    def test_repository_names_fold_once_across_queries_and_pages(self):
        class Name(str):
            calls = 0

            def casefold(self):
                Name.calls += 1
                return super().casefold()

        picker = Picker(
            {Name(f"Org/Project-{i}"): "" for i in range(5000)}, query="ORG project"
        )
        self.assertEqual(len(picker.matches()), 5000)
        picker.matches()
        self.assertEqual(Name.calls, 5000)
        picker.key("-")
        picker.matches()
        picker.repos[Name("Org/Project-new")] = ""
        self.assertEqual(len(picker.matches()), 5001)
        self.assertEqual(Name.calls, 5001)

    def test_long_query_keeps_cursor_and_recent_input_visible(self):
        picker = Picker(query="a" * 40 + "-frontend")
        self.assertIn("-frontend▏", self.screen(picker))

    def test_ignored_key_preserves_selection(self):
        picker = Picker({"org/first": "", "org/second": ""}, query="org", index=1)
        self.assertIsNone(picker.key(""))
        self.assertEqual(picker.key("\r"), "org/second")
