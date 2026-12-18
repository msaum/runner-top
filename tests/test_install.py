import os
import subprocess
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]


class InstallerTests(unittest.TestCase):
    def setUp(self):
        home = tempfile.TemporaryDirectory()
        self.addCleanup(home.cleanup)
        self.home = Path(home.name)
        self.bin = self.home / "tool bin"
        self.bin.mkdir()
        self.env = dict(
            HOME=home.name, PATH=f"{home.name}:{os.defpath}", SHELL="/bin/fish"
        )
        self.script(
            "uv",
            """
case "$2" in
    dir) echo "$HOME/tool bin" ;;
    install) echo "$@" > "$HOME/args" ;;
    *) exit 1 ;;
esac
""",
        )
        self.script("tool bin/runner-top", 'test "$1" = --help')

    def script(self, name, body):
        path = self.home / name
        path.write_text("#!/bin/sh\n" + body + "\n")
        path.chmod(0o755)

    def install(self, parent):
        self.script("ps", "echo " + parent)
        return subprocess.check_output(
            [ROOT / "install.sh"], cwd=self.home, env=self.env, text=True
        )

    def test_install_shows_progress_before_success(self):
        output = self.install("zsh")
        args = (self.home / "args").read_text().split()
        self.assertNotIn("--quiet", args)
        self.assertNotIn("-q", args)
        self.assertLess(output.index("[1/3]"), output.index("[2/3]"))
        self.assertLess(output.index("[2/3]"), output.index("[3/3]"))
        self.assertLess(output.index("[3/3]"), output.index("Installed "))

    def test_uv_failure_is_visible_and_stops_install(self):
        self.script(
            "uv",
            """
if [ "$2" = dir ]; then
    echo "$HOME/tool bin"
else
    echo "download failed" >&2
    exit 17
fi
""",
        )
        result = subprocess.run(
            [ROOT / "install.sh"],
            cwd=self.home,
            env=self.env,
            text=True,
            capture_output=True,
        )
        self.assertEqual(result.returncode, 17)
        self.assertIn("download failed", result.stderr)
        self.assertNotIn("[3/3]", result.stdout)
        self.assertNotIn("Installed ", result.stdout)

    def test_caller_overrides_login_shell(self):
        for shell, rc in [("/bin/zsh", ".zshrc"), ("-bash", ".bashrc")]:
            output = self.install(shell)
            self.assertIn(rc, output)
            self.assertIn(f"export PATH='{self.bin}'", output)
            self.assertFalse((self.home / rc).exists())
        self.assertNotIn("--force", (self.home / "args").read_text())

    def test_fallback_and_shadowed_command(self):
        self.script("runner-top", "exit 1")
        output = self.install("terminal")
        self.assertIn("comes first", output)
        self.assertIn(f"fish_add_path -m '{self.bin}'", output)

    def test_no_advice_when_visible(self):
        self.env["PATH"] = f"{self.bin}:" + self.env["PATH"]
        self.assertNotIn("export PATH", self.install("bash"))

    def test_nushell(self):
        self.assertIn(f"prepend r#'{self.bin}'#)", self.install("nu"))
