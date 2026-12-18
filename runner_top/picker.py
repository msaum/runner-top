"""Search accessible repositories without polling Actions for every entry."""

import select
import sys
import termios
import tty
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass, field

from rich.console import Group
from rich.live import Live
from rich.panel import Panel
from rich.text import Text

from .github import repo_page, request_session
from .keys import read_key


@dataclass
class Picker:
    repos: dict[str, str] = field(default_factory=dict)
    query: str = ""
    index: int = 0

    def matches(self):
        words = self.query.lower().split()
        return [name for name in self.repos if all(w in name.lower() for w in words)]

    def key(self, key, height=24):
        if key in ("\x1b", "\x04"):
            return ""
        if key in ("\r", "\n"):
            names = self.matches()
            return names[self.index] if names else None
        page = max(1, height - 7)
        moves = {
            "\x1b[A": -1,
            "\x1b[B": 1,
            "\x10": -1,
            "\x0e": 1,
            "\x1b[5~": -page,
            "\x1b[6~": page,
            "\x1b[H": -len(self.repos),
            "\x1b[F": len(self.repos),
        }
        if key in moves:
            self.index = max(0, min(len(self.matches()) - 1, self.index + moves[key]))
        elif key in ("\x7f", "\b", "\x15") or key.isprintable():
            self.index = 0
            if key == "\x15":
                self.query = ""
            elif key in ("\x7f", "\b"):
                self.query = self.query[:-1]
            else:
                self.query += key

    def panel(self, width, height, loading, warning):
        names = self.matches()
        count = max(1, height - 7)
        start = max(0, min(self.index - count // 2, len(names) - count))
        status = f"{self.index + 1 if names else 0}/{len(names)} matches" + (
            "  •  loading…" if loading else ""
        )
        lines = [
            Text("Search  ", "bold cyan") + Text(self.query + "▏"),
            Text(status, "dim"),
        ]
        for i, name in enumerate(names[start : start + count], start):
            date = self.repos[name]
            suffix = f"  pushed {date}" if date and width >= len(name) + 27 else ""
            chosen = i == self.index
            lines.append(
                Text(
                    ("› " if chosen else "  ") + name + suffix,
                    "bold reverse cyan" if chosen else "",
                )
            )
        if warning:
            lines.append(Text(warning, "yellow"))
        elif not names and not loading:
            lines.append(
                Text("No matches. Backspace to edit or Ctrl-U to clear.", "yellow")
            )
        for line in lines:
            line.no_wrap = True
            line.overflow = "ellipsis"
        return Panel(
            Group(*lines),
            title="RUNNER TOP  /  Choose a repository",
            subtitle="↑↓ select   PgUp/PgDn   Enter monitor   Esc cancel",
            border_style="cyan",
        )


def choose_repo(console):
    picker = Picker()
    warning = ""
    page = 1
    old = termios.tcgetattr(sys.stdin)
    pool = ThreadPoolExecutor(1)
    try:
        tty.setcbreak(sys.stdin)
        with (
            request_session(),
            Live(console=console, screen=True, auto_refresh=False) as live,
        ):
            future = pool.submit(repo_page, page)
            previous = None
            while True:
                if future and future.done():
                    try:
                        entries, more = future.result()
                    except Exception as exc:
                        if not picker.repos:
                            raise
                        warning = f"Partial list • {exc}"
                        more = False
                    else:
                        for entry in entries:
                            picker.repos[entry["full_name"]] = (
                                entry.get("pushed_at") or ""
                            )[:10]
                    page += 1
                    future = pool.submit(repo_page, page) if more else None
                    if not future and not picker.repos:
                        raise RuntimeError(
                            "No repositories available. Check gh auth status or use -R OWNER/REPO."
                        )
                frame = console.size, picker.query, picker.index, page
                if frame != previous:
                    live.update(
                        picker.panel(*console.size, bool(future), warning), refresh=True
                    )
                    previous = frame
                if not select.select([sys.stdin], [], [], 0.1)[0]:
                    continue
                key = read_key()
                if key is None:
                    return ""
                result = picker.key(key, console.height)
                if result is not None:
                    return result
    finally:
        termios.tcsetattr(sys.stdin, termios.TCSADRAIN, old)
        pool.shutdown(wait=True, cancel_futures=True)
