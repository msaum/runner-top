import io
import json
import os
import subprocess
import unittest
from unittest.mock import patch

from runner_top.cli import main
from runner_top.titles import tab_title


@patch.dict(os.environ, {}, clear=True)
class TitleTests(unittest.TestCase):
    def test_plain_terminal_untouched(self):
        stream = io.StringIO()
        os.environ["TERM"] = "xterm-256color"
        with tab_title(stream):
            self.assertEqual(stream.getvalue(), "")
        self.assertEqual(stream.getvalue(), "")

    @patch("runner_top.titles._run", return_value=None)
    def test_hc_picker_cancellation(self, run):
        os.environ["HC_TERMINAL_ID"] = "t1"
        stream = io.StringIO()
        with (
            patch("sys.argv", ["runner-top"]),
            patch("sys.stdin.isatty", return_value=True),
            patch("runner_top.cli.Console") as console,
            patch("runner_top.cli.choose_repo", return_value=""),
        ):
            console.return_value.file = stream
            console.return_value.is_dumb_terminal = False
            main()
        self.assertEqual(stream.getvalue(), "\033]2;runner-top\007\033]2;\007")

    @patch("runner_top.cli.run")
    @patch("runner_top.cli.tab_title")
    def test_noninteractive_skips_titles(self, title, run):
        for tty, args in [
            (True, ["--once"]),
            (True, ["--png", "chart.png"]),
            (False, []),
        ]:
            with (
                patch("sys.argv", ["runner-top", *args]),
                patch("sys.stdin.isatty", return_value=tty),
                patch("runner_top.cli.Console"),
            ):
                main()
        title.assert_not_called()

    @patch("runner_top.titles._run")
    def test_herdr_restores_on_interrupt(self, run):
        os.environ.update(HERDR_ENV="1", HERDR_TAB_ID="w1:t3")
        run.side_effect = [
            '{"result":{"tab":{"label":"My tab"}}}',
            "",
            '{"result":{"tab":{"label":"runner-top"}}}',
            "",
        ]
        with self.assertRaises(KeyboardInterrupt), tab_title(io.StringIO()):
            run.assert_called_with("herdr", "tab", "rename", "w1:t3", "runner-top")
            raise KeyboardInterrupt
        run.assert_called_with("herdr", "tab", "rename", "w1:t3", "My tab")

    @patch("runner_top.titles._run")
    def test_screen_respects_manual_rename(self, run):
        os.environ.update(STY="123.test", WINDOW="3")
        run.side_effect = ["old", "", "new"]
        with tab_title(io.StringIO()):
            run.assert_called_with(
                "screen", "-S", "123.test", "-p", "3", "-X", "title", "runner-top"
            )
        self.assertEqual(run.call_count, 3)

    @patch("runner_top.titles._run")
    def test_tmux_targets_own_window_and_escapes_formats(self, run):
        os.environ.update(TMUX="session", TMUX_PANE="%4", HC_TERMINAL_ID="t2")
        run.side_effect = ["@7 0 My #{name}", "", "runner-top", ""]
        stream = io.StringIO()
        with tab_title(stream):
            run.assert_called_with("tmux", "rename-window", "-t", "@7", "runner-top")
        self.assertEqual(stream.getvalue(), "")
        run.assert_called_with("tmux", "rename-window", "-t", "@7", "--", "My ##{name}")

    @patch("runner_top.titles._run")
    def test_tmux_auto_rename(self, run):
        os.environ.update(TMUX="session", TMUX_PANE="%4")
        run.side_effect = ["@7 1 bash", "", "runner-top", ""]
        with tab_title(io.StringIO()):
            pass
        run.assert_called_with(
            "tmux", "set-option", "-w", "-t", "@7", "automatic-rename", "on"
        )

    @patch("runner_top.titles.subprocess.run")
    def test_missing_or_slow_command(self, run):
        os.environ.update(TMUX="session", TMUX_PANE="%4")
        run.side_effect = [FileNotFoundError(), subprocess.TimeoutExpired("tmux", 0.5)]
        for _ in range(2):
            with tab_title(io.StringIO()):
                pass
        self.assertEqual(run.call_count, 2)

    @patch("runner_top.titles._run")
    def test_hc_desktop_uses_own_tab_and_restores_automatic_name(self, run):
        os.environ["HC_TERMINAL_ID"] = "t5"

        def layout(name):
            tab = {"id": "own", "name": name, "terminals": [{"terminal": "t5"}]}
            return json.dumps(
                {
                    "spaces": [
                        {
                            "tabs": [
                                {
                                    "id": "other",
                                    "name": "1",
                                    "terminals": [{"terminal": "t1"}],
                                },
                                tab,
                            ]
                        }
                    ]
                }
            )

        run.side_effect = [layout("2"), "{}", layout("runner-top"), "{}"]
        with tab_title(io.StringIO()):
            self.assertEqual(run.call_args.args[:3], ("herdr-app", "do", "tab.rename"))
            self.assertEqual(
                json.loads(run.call_args.args[3]), {"id": "own", "name": "runner-top"}
            )
        self.assertEqual(json.loads(run.call_args.args[3]), {"id": "own", "name": ""})

    @patch("runner_top.titles._run")
    def test_hc_desktop_preserves_manual_rename(self, run):
        os.environ["HC_TERMINAL_ID"] = "t5"
        layout = '{"spaces":[{"tabs":[{"id":"own","name":"custom","terminals":[{"terminal":"t5"}]}]}]}'
        run.side_effect = [layout, "{}", layout.replace("custom", "edited")]
        with tab_title(io.StringIO()):
            pass
        self.assertEqual(run.call_count, 3)
