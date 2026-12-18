import os
import shutil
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
        self.script("uname", "echo Linux")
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
        self.script(
            "tool bin/runner-top",
            """
if [ "$1" = --help ]; then exit 0; fi
[ "$1" = --demo ] && [ "$2" = --png ] || exit 2
echo "$3" > "$HOME/preview-path"
echo png > "$3"
""",
        )

    def script(self, name, body):
        path = self.home / name
        path.write_text("#!/bin/sh\n" + body + "\n")
        path.chmod(0o755)

    def install(self, parent):
        self.script("ps", "echo " + parent)
        return subprocess.check_output(
            [ROOT / "install.sh"], cwd=self.home, env=self.env, text=True
        )

    def test_readme_installs_before_github_login(self):
        guide = (ROOT / "README.md").read_text()
        self.assertLess(guide.index("./install.sh"), guide.index("gh auth login"))
        first_example = guide.split("```sh", 1)[1].split("```", 1)[0]
        self.assertIn("./install.sh", first_example)
        self.assertIn("runner-top --demo", first_example)

    def test_install_shows_progress_before_success(self):
        output = self.install("zsh")
        args = (self.home / "args").read_text().split()
        self.assertFalse(
            Path((self.home / "preview-path").read_text().strip()).exists()
        )
        self.assertNotIn("--quiet", args)
        self.assertNotIn("-q", args)
        self.assertLess(output.index("[1/3]"), output.index("[2/3]"))
        self.assertLess(output.index("[2/3]"), output.index("[3/3]"))
        self.assertLess(output.index("[3/3]"), output.index("Installed "))

    def test_silent_verification_failure(self):
        self.script("tool bin/runner-top", "exit 17")
        result = subprocess.run(
            [ROOT / "install.sh"],
            cwd=self.home,
            env=self.env,
            text=True,
            capture_output=True,
        )
        self.assertEqual(result.returncode, 17)
        self.assertIn("Verification failed", result.stderr)
        self.assertIn(str(self.bin / "runner-top"), result.stderr)
        self.assertNotIn("Installed ", result.stdout)

    def test_graphics_verification_failure(self):
        for action, status in [("exit 19", 19), (': > "$3"', 1), ("exit 0", 1)]:
            with self.subTest(action=action):
                self.script(
                    "tool bin/runner-top",
                    'if [ "$1" = --help ]; then exit 0; fi\n' + action,
                )
                result = subprocess.run(
                    [ROOT / "install.sh"],
                    cwd=self.home,
                    env=self.env,
                    text=True,
                    capture_output=True,
                )
                self.assertEqual(result.returncode, status)
                self.assertIn("Verification failed", result.stderr)
                self.assertNotIn("Installed ", result.stdout)

    def test_uv_bootstrap_failures(self):
        (self.home / "uv").unlink()
        self.env["PATH"] = str(self.home)
        for tool in ("awk", "dirname", "mktemp", "sh", "rm", "rmdir"):
            (self.home / tool).symlink_to(shutil.which(tool))
        self.script("ps", "echo bash")
        self.script(
            "curl",
            """
echo "$@" > "$HOME/curl-args"
for arg do output=$arg; done
case "$MODE" in
    http) exit 22 ;;
    redirect) exit 1 ;;
    empty) : > "$output" ;;
    missing) echo 'exit 0' > "$output" ;;
esac
""",
        )
        for mode, reason in [
            ("http", "Could not download"),
            ("redirect", "Could not download"),
            ("empty", "empty"),
            ("missing", "did not create an executable"),
        ]:
            with self.subTest(mode=mode):
                result = subprocess.run(
                    [ROOT / "install.sh", "--install-uv"],
                    cwd=self.home,
                    env=dict(self.env, MODE=mode),
                    text=True,
                    capture_output=True,
                )
                self.assertNotEqual(result.returncode, 0)
                self.assertIn(reason, result.stderr)
                self.assertNotIn("[2/3]", result.stdout)
                self.assertNotIn("Installed ", result.stdout)
                args = (self.home / "curl-args").read_text()
                self.assertIn("--proto =https --proto-redir =https", args)
                self.assertIn("--tlsv1.2 -fL --max-time 120", args)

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

    def test_bash_startup_file(self):
        for system, rc in [("Darwin", ".bash_profile"), ("Linux", ".bashrc")]:
            self.script("uname", "echo " + system)
            self.assertIn(str(self.home / rc), self.install("-bash"))
            self.assertFalse((self.home / rc).exists())
        self.script("uname", "echo Darwin")
        (self.home / ".profile").touch()
        self.assertIn(str(self.home / ".profile"), self.install("-bash"))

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
