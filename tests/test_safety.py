import unittest

from rich.console import Console

from runner_top.dashboard import details
from runner_top.models import Job
from runner_top.picker import Picker


class DisplayTests(unittest.TestCase):
    def test_controls_are_replaced_only_for_display(self):
        name = "org/one\x1btwo\nthree\u202efour"
        expected = "org/one two three four"
        picker = Picker({name: "2026-01-01"}, query="three")
        console = Console(width=80)
        with console.capture() as output:
            console.print(picker.panel(80, 16, False, "error\nnext"))
        self.assertIn(expected, output.get())
        self.assertIn("error next", output.get())
        self.assertEqual(picker.key("\r"), name)
        job = Job(1, "queued", "CI", name, "main")
        self.assertIn(expected, details(job, 0)[0].plain)

    def test_dashboard_title_is_one_line(self):
        from types import SimpleNamespace

        from runner_top.dashboard import View, render
        from runner_top.metrics import demo

        args = SimpleNamespace(
            repo="org/one\x1btwo\nthree\u202efour",
            demo=False,
            once=False,
            graphics=None,
            png=None,
        )
        console = Console(width=80)
        with console.capture() as output:
            console.print(render(args, View(), demo(0), [], 80, 24))
        self.assertIn("org/one two three four", output.get().splitlines()[0])


class LinkTests(unittest.TestCase):
    def test_only_monitored_repository_links_open(self):
        from unittest.mock import patch

        from runner_top.dashboard import View
        from runner_top.metrics import demo

        snap = demo(0)
        view = View(repo="Example/ci.tools", recent=True)
        run = snap.done[-1]
        base = "https://github.com/example/ci.tools/actions/runs/"
        with patch("runner_top.dashboard.webbrowser.open") as browser:
            for invalid in [
                None,
                1,
                base + "١",
                base + "1?x=y",
                base + "1/../2",
                base.replace("ci.tools", "ci-tools") + "1",
                base.replace("example", "other") + "1",
            ]:
                run["html_url"] = invalid
                view.handle("o", snap)
                self.assertEqual(view.message, "No GitHub link available")
            browser.assert_not_called()
            run["html_url"] = base + "12"
            view.handle("o", snap)
            browser.assert_called_once_with(base + "12")


class DiagnosticTests(unittest.TestCase):
    def test_gh_diagnostics_never_echo_credentials(self):
        from runner_top.github import parse_response

        for secret in (
            'Get "https://x-access-token:ghp_abc@github.com"',
            "Authorization: Bearer fake-secret",
            "gho_test ghu_test ghs_test ghr_test github_pat_test",
            "custom credential " + "A" * 300,
        ):
            with self.subTest(secret=secret[:3]):
                with self.assertRaises(RuntimeError) as error:
                    parse_response("", f"{secret}: HTTP 401", 1)
                self.assertEqual(
                    str(error.exception),
                    "HTTP 401: Authentication failed. Check gh auth status.",
                )

    def test_response_status_wins_over_stderr(self):
        from runner_top.github import parse_response

        with self.assertRaises(RuntimeError) as error:
            parse_response("HTTP/2 404 Not Found\n\n{}", "HTTP 401 ghp_test", 1)
        self.assertIn("HTTP 404", str(error.exception))
        self.assertNotIn("ghp_test", str(error.exception))
        with self.assertRaises(RuntimeError) as error:
            parse_response("", "Bearer something-private", 1)
        self.assertNotIn("something-private", str(error.exception))
