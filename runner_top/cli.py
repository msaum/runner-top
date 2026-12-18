import argparse
import math
import os
import re
import select
import subprocess
import sys
import termios
import time
import tty
from concurrent.futures import ThreadPoolExecutor
from contextlib import nullcontext

from rich.console import Console
from rich.live import Live

from . import __version__
from .dashboard import View, render
from .github import GitHubCooldown, collect, discover_repo, request_session
from .graphics import Graphics, Image, font, supports_kitty
from .keys import read_key
from .metrics import History, demo
from .models import Snapshot
from .picker import choose_repo
from .titles import tab_title


def retry_status(due, now):
    remaining = max(0, math.ceil(due - now))
    minutes, seconds = divmod(remaining, 60)
    return f"Retry in {minutes}:{seconds:02d}" if remaining else ""


def valid_repo(repo):
    return bool(
        re.fullmatch(r"[A-Za-z0-9_-]+/[A-Za-z0-9_.-]+", repo)
        and repo.split("/")[1] not in (".", "..")
    )


def main():
    p = argparse.ArgumentParser(description="Read-only GitHub Actions monitor")
    p.add_argument("--version", action="version", version=f"runner-top {__version__}")
    p.add_argument(
        "--warn-after",
        type=int,
        default=10,
        metavar="MINUTES",
        help="flag queued jobs at this age (default 10 minutes, 0 disables)",
    )
    p.add_argument("-R", "--repo", help="GitHub OWNER/REPO (skip interactive picker)")
    p.add_argument("--once", action="store_true")
    p.add_argument("--demo", action="store_true")
    mode = p.add_mutually_exclusive_group()
    mode.add_argument(
        "--kitty", action="store_true", help="force Kitty graphics in interactive mode"
    )
    mode.add_argument(
        "--text",
        action="store_true",
        help="use text charts without probing the terminal",
    )
    mode.add_argument("--png", help="save chart snapshot and exit")
    a = p.parse_args()
    if a.warn_after < 0:
        p.error("--warn-after must be nonnegative")
    if a.png == "":
        p.error("--png requires a non-empty file path")
    if a.png:
        a.once = True
    console = Console()
    a.once |= not (console.is_terminal and sys.stdin.isatty())
    if not a.once and console.is_dumb_terminal:
        if a.kitty:
            console = Console(_environ={**os.environ, "TERM": "xterm-256color"})
        else:
            a.once = True
    with nullcontext() if a.once else tab_title(console.file):
        run(p, a, console)


def run(p, a, console):
    if a.repo is None:
        try:
            if a.demo:
                a.repo = ""
            elif a.once:
                a.repo = discover_repo()
            else:
                a.repo = choose_repo(console)
                if not a.repo:
                    return
        except (OSError, RuntimeError, subprocess.TimeoutExpired, ValueError) as exc:
            p.error(f"GitHub discovery failed: {exc}")
    if not (a.demo and not a.repo) and not valid_repo(a.repo):
        p.error("expected OWNER/REPO")
    graphics = None
    if a.png or (not a.once and not a.text and (a.kitty or supports_kitty())):
        try:
            if Image is None or not hasattr(Image, "Resampling"):
                raise ImportError("Pillow 9.1+ required")
            font(14)
            graphics = Graphics()
        except (ImportError, OSError) as exc:
            if a.png or a.kitty:
                hint = (
                    "Rerun ./install.sh"
                    if a.png
                    else "Rerun ./install.sh or use --text"
                )
                p.error(f"Cannot load graphics ({exc}). {hint}.")
    a.graphics = graphics
    while True:
        # Each monitor owns its namespace, cache and executor until it fully exits.
        repo = monitor(p, a, console)
        if not repo:
            return
        a = argparse.Namespace(**{**vars(a), "repo": repo, "job_cache": {}})


def monitor(p, a, console):
    graphics = a.graphics
    history = History(5 if a.demo else 30)
    view = View(repo=a.repo)
    snap = Snapshot(stamp=0)
    error = "Loading GitHub Actions…"
    start = time.time()
    if a.demo:
        for tick in range(-120, 0):
            history.add(start + tick * 5, demo(tick))
    if a.once:
        try:
            snap = demo(0) if a.demo else collect(a)
            history.add(snap.stamp, snap)
            console.print(render(a, view, snap, history.points, console.width, 100000))
        except Exception as exc:
            p.exit(2, f"{p.prog}: error: {exc}\n")
        return
    old = termios.tcgetattr(sys.stdin)
    due = 0
    cooldown = 0
    force = False
    refresh = ""
    future = None
    previous = None
    try:
        tty.setcbreak(sys.stdin)
        while True:
            with (
                ThreadPoolExecutor(1) as pool,
                request_session(),
                Live(
                    console=console,
                    screen=True,
                    auto_refresh=False,
                    redirect_stdout=False,
                ) as live,
            ):
                while True:
                    now = time.monotonic()
                    if future is None and now >= due:
                        future = (
                            pool.submit(demo, int((time.time() - start) // 5))
                            if a.demo
                            else pool.submit(collect, a, force)
                        )
                        refresh = "Refreshing fresh…" if force else "Refreshing…"
                    if future and future.done():
                        # An interrupted manual poll stays fresh if the picker is cancelled.
                        force = False
                        refresh = ""
                        cooldown = 0
                        try:
                            snap = future.result()
                            history.add(snap.stamp, snap)
                            error = ""
                        except Exception as exc:
                            if isinstance(exc, GitHubCooldown):
                                cooldown = now + exc.delay
                                error = f"GitHub HTTP {exc.status}"
                            else:
                                error = str(exc)
                            history.add(time.time(), None)
                        future = None
                        due = (
                            cooldown
                            if cooldown > now
                            else now
                            + (
                                5
                                if a.demo
                                else 60
                                if error
                                else max(30, 4 * min(snap.runs, 60))
                            )
                        )

                    activity = refresh or (retry_status(due, now) if error else "")
                    frame = (
                        console.size,
                        repr(view),
                        snap.stamp,
                        error,
                        activity,
                        int(time.time()),
                    )
                    if frame != previous:
                        panel = render(
                            a,
                            view,
                            snap,
                            history.points,
                            *console.size,
                            error,
                            activity,
                        )
                        live.update(panel, refresh=True)
                        if graphics:
                            graphics.show()
                        previous = frame
                    if select.select([sys.stdin], [], [], 0.2)[0]:
                        key = read_key()
                        if key is None:
                            return
                        action = view.handle(key, snap, console.height)
                        if action == "q":
                            return
                        if action == "R":
                            if a.demo:
                                view.message = (
                                    "Repository switching is unavailable in demo mode"
                                )
                            elif now < cooldown:
                                view.message = (
                                    "Repository switching paused during GitHub cooldown"
                                )
                            else:
                                break
                        if action == "r" and now >= cooldown and not future:
                            due = 0
                            force = True

            # Leaving both contexts cancels gh and joins the old poll before
            # the picker starts. A cancelled picker keeps the current view.
            if graphics:
                graphics.clear()
            if future is not None:
                future = None
                refresh = ""
                due = 0
            previous = None
            try:
                selected = choose_repo(console)
            except GitHubCooldown as exc:
                cooldown = due = time.monotonic() + exc.delay
                error = f"GitHub HTTP {exc.status}"
                continue
            except (OSError, RuntimeError, subprocess.TimeoutExpired, ValueError):
                view.message = "Could not load repositories • check gh auth status"
                continue
            if selected and not valid_repo(selected):
                view.message = "Invalid repository selection"
            elif selected and selected.lower() != a.repo.lower():
                return selected
    finally:
        if graphics:
            graphics.clear()
        termios.tcsetattr(sys.stdin, termios.TCSADRAIN, old)
