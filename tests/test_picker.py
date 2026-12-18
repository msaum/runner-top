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

        def page(number):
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
