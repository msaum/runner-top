import io
import unittest
from contextlib import redirect_stderr, redirect_stdout
from types import SimpleNamespace
from unittest.mock import MagicMock, patch

from rich.console import Console

from runner_top import __version__, cli
from runner_top.dashboard import View, queue_warnings, render
from runner_top.metrics import demo


class ReleaseTests(unittest.TestCase):
    def test_version_offline(self):
        output = io.StringIO()
        with (
            patch("sys.argv", ["runner-top", "--version"]),
            redirect_stdout(output),
            self.assertRaises(SystemExit) as exit,
        ):
            cli.main()
        self.assertEqual(exit.exception.code, 0)
        self.assertEqual(output.getvalue().strip(), f"runner-top {__version__}")

    def test_negative_threshold_rejected(self):
        with (
            patch("sys.argv", ["runner-top", "--warn-after", "-1"]),
            redirect_stderr(io.StringIO()),
            self.assertRaises(SystemExit) as exit,
        ):
            cli.main()
        self.assertEqual(exit.exception.code, 2)

    def test_threshold_inclusive_and_known_queued_only(self):
        snap = demo(0)
        queued = [j for j in snap.jobs if j.state == "queued"]
        for job, age in zip(queued, [600, 599, None, 601]):
            job.created = snap.stamp - age if age is not None else None
        self.assertEqual(queue_warnings(snap, 10), {queued[0].id, queued[3].id})
        self.assertFalse(queue_warnings(snap, 0))
        args = SimpleNamespace(
            repo="example/project", demo=False, graphics=None, png=None, once=False
        )
        console = Console(width=90, height=24)
        for view, labels in [
            (View(), ["queued!", "R switch repo", "? warnings (2)"]),
            (View(query="absent"), ["!oldest ≥10:01", "No matching jobs"]),
            (View(help=True), ["2 flagged across repo", "Switch repository"]),
        ]:
            with console.capture() as cap:
                console.print(render(args, view, snap, [], 90, 24))
            for label in labels:
                self.assertIn(label, cap.get())

    def test_narrow_footer_keeps_warning_count(self):
        args = SimpleNamespace(
            repo="sample/app",
            demo=False,
            graphics=None,
            png=None,
            once=False,
            warn_after=1,
        )
        console = Console(width=48, height=18)
        with console.capture() as cap:
            console.print(render(args, View(), demo(0), [], 48, 18))
        self.assertIn("? warnings (2)", cap.get())

    def test_uppercase_switch_only_outside_filter(self):
        view = View()
        snap = demo(0)
        self.assertEqual(view.handle("R", snap), "R")
        self.assertEqual(view.handle("r", snap), "r")
        view.handle("f", snap)
        self.assertIsNone(view.handle("R", snap))
        self.assertEqual(view.query, "R")

    def simulate(self, keys, selection, pending=False):
        frames = []

        def record(a, view, snap, points, *args):
            frames.append(
                (
                    a.repo,
                    view.repo,
                    view.query,
                    snap.stamp,
                    len(points),
                    getattr(a, "job_cache", {}).copy(),
                )
            )

        self.forced = []

        def poll(fn, a, force):
            self.forced.append(force)
            task = MagicMock()
            task.done.return_value = not pending and not force
            task.result.return_value = demo(0)
            a.job_cache = {"repo": a.repo}
            return task

        args = SimpleNamespace(
            repo="one/project", demo=False, once=False, kitty=False, text=True, png=None
        )
        with (
            patch("runner_top.cli.ThreadPoolExecutor") as pool,
            patch("runner_top.cli.Live"),
            patch("runner_top.cli.termios.tcgetattr"),
            patch("runner_top.cli.termios.tcsetattr"),
            patch("runner_top.cli.tty.setcbreak"),
            patch("runner_top.cli.select.select", return_value=([1], [], [])),
            patch("runner_top.cli.read_key", side_effect=keys),
            patch("runner_top.cli.render", side_effect=record),
            patch("runner_top.cli.choose_repo", side_effect=selection),
            patch("runner_top.cli.request_session"),
        ):
            pool.return_value.__enter__.return_value.submit.side_effect = poll
            cli.run(None, args, Console(width=80, height=24))
        return frames

    def test_cancel_error_and_same_repo_keep_filter(self):
        for selection in ("", "ONE/project", "bad/..", RuntimeError("failed")):
            frames = self.simulate(["f", "a", "\r", "R", "q"], [selection])
            self.assertEqual(frames[-1][:3], ("one/project", "one/project", "a"))
            self.assertEqual(frames[-1][3:], frames[0][3:])

    def test_switch_resets_view_and_history(self):
        frames = self.simulate(["f", "a", "\r", "R", "q"], ["two/project"])
        self.assertEqual(frames[-1][:3], ("two/project", "two/project", ""))
        self.assertEqual(frames[-1][4:], (1, {"repo": "two/project"}))

    def test_switch_discards_pending_poll(self):
        frames = self.simulate(["R", "q"], ["two/project"], pending=True)
        self.assertEqual(frames[-1][:5], ("two/project", "two/project", "", 0, 0))

    def test_cancel_retries_interrupted_manual_refresh_without_cache(self):
        self.simulate(["r", "R", "q"], [""])
        self.assertEqual(self.forced, [False, True, True])
