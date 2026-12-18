import argparse
import os
import re
import select
import subprocess
import sys
import termios
import time
import tty
from concurrent.futures import ThreadPoolExecutor

from rich.console import Console
from rich.live import Live

from .dashboard import View, render
from .github import collect, discover_repo
from .graphics import Graphics, Image, font, supports_kitty
from .metrics import History, demo
from .models import Snapshot
from .picker import choose_repo


def main():
    p = argparse.ArgumentParser(description="Read-only GitHub Actions monitor")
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
    if a.png:
        a.once = True
    console = Console()
    a.once |= not (console.is_terminal and sys.stdin.isatty())
    if not a.once and console.is_dumb_terminal:
        if a.kitty:
            console = Console(_environ={**os.environ, "TERM": "xterm-256color"})
        else:
            a.once = True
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
    if not (a.demo and not a.repo) and (
        not re.fullmatch(r"[A-Za-z0-9_-]+/[A-Za-z0-9_.-]+", a.repo)
        or a.repo.split("/")[1] in (".", "..")
    ):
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
                p.error(f"Graphics require Pillow and DejaVu Sans Mono ({exc})")
    a.graphics = graphics
    history = History()
    view = View()
    snap = Snapshot(stamp=0)
    error = "Loading GitHub Actions…"
    start = time.time()
    if a.demo:
        for tick in range(-120, 0):
            history.add(start + tick * 5, demo(tick))
    if a.once:
        try:
            snap = demo(0) if a.demo else collect(a)
        except Exception as exc:
            p.error(str(exc))
        history.add(snap.stamp, snap)
        console.print(render(a, view, snap, history.points, console.width, 100000))
        return
    old = termios.tcgetattr(sys.stdin)
    due = 0
    future = None
    previous = None
    try:
        tty.setcbreak(sys.stdin)
        with (
            ThreadPoolExecutor(1) as pool,
            Live(
                console=console, screen=True, auto_refresh=False, redirect_stdout=False
            ) as live,
        ):
            while True:
                now = time.monotonic()
                if future is None and now >= due:
                    future = (
                        pool.submit(demo, int((time.time() - start) // 5))
                        if a.demo
                        else pool.submit(collect, a)
                    )
                if future and future.done():
                    try:
                        snap = future.result()
                        history.add(snap.stamp, snap)
                        error = ""
                    except Exception as exc:
                        error = str(exc)
                        history.add(time.time(), None)
                    future = None
                    due = now + (
                        5
                        if a.demo
                        else 60
                        if error
                        else max(30, 4 * min(snap.runs, 60))
                    )
                if not history.points:
                    history.add(time.time(), None)
                frame = (console.size, repr(view), snap.stamp, error, int(time.time()))
                if frame != previous:
                    panel = render(a, view, snap, history.points, *console.size, error)
                    live.update(panel, refresh=True)
                    if graphics:
                        graphics.show()
                    previous = frame
                if select.select([sys.stdin], [], [], 0.2)[0]:
                    raw = os.read(0, 128)
                    if not raw:
                        break
                    for key in re.findall(
                        r"\x1b\[[AB]|.", raw.decode(errors="ignore"), re.S
                    ):
                        action = view.handle(key, snap, console.height)
                        if action == "q":
                            return
                        if action == "r":
                            due = 0
    finally:
        if graphics:
            graphics.clear()
        termios.tcsetattr(sys.stdin, termios.TCSADRAIN, old)
