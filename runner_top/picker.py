"""Search accessible repositories without polling Actions for every entry."""

import select
import sys
import termios
import tty
from dataclasses import dataclass, field
from queue import Empty, SimpleQueue
from threading import Thread

from rich.cells import cell_len
from rich.console import Group
from rich.live import Live
from rich.panel import Panel
from rich.text import Text

from .display import clean, middle_ellipsis
from .github import RequestGroup, repo_page, request_session
from .keys import read_key
from .limits import DiscoveryBudget


@dataclass
class Picker:
    repos: dict[str, str] = field(default_factory=dict)
    query: str = ""
    index: int = 0

    _folded: dict[str, str] = field(default_factory=dict, init=False, repr=False)
    _match_key: tuple[str, int] | None = field(default=None, init=False, repr=False)
    _matches: list[str] = field(default_factory=list, init=False, repr=False)

    def matches(self):
        # Pagination only appends names or updates dates. Moving the cursor
        # and redrawing the panel can reuse the current filtered list.
        key = (self.query, len(self.repos))
        if self._match_key != key:
            words = self.query.casefold().split()
            self._matches = []
            for name in self.repos:
                if words:
                    if name not in self._folded:
                        self._folded[name] = name.casefold()
                    folded = self._folded[name]
                    if not all(word in folded for word in words):
                        continue
                self._matches.append(name)
            self._match_key = key
        return self._matches

    def key(self, key, height=24):
        if not key:
            return None
        if key == "\x04" or (key == "\x1b" and not self.query):
            return ""
        if key == "\x1b":
            key = "\x15"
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
        position = f"{self.index + 1 if names else 0}/{len(names)}"
        progress = " • partial" if warning else " • loading…" if loading else ""
        status = f"{position} matches • {len(self.repos)} loaded{progress}"
        if cell_len(status) > width - 4:
            status = f"{position} • {len(self.repos)} loaded{progress}"
        lines = [
            Text("Search  ", "bold cyan")
            + Text(middle_ellipsis(self.query, width - 13) + "▏"),
            Text(status, "dim"),
        ]
        for i, name in enumerate(names[start : start + count], start):
            date = clean(self.repos[name])
            name = clean(name)
            suffix = f"  pushed {date}" if date and width >= cell_len(name) + 27 else ""
            name = middle_ellipsis(name, width - 6)
            chosen = i == self.index
            lines.append(
                Text(
                    ("› " if chosen else "  ") + name + suffix,
                    "bold reverse cyan" if chosen else "",
                )
            )
        if warning:
            lines.append(Text(clean(warning), "yellow"))
        elif not names and loading:
            lines.append(Text("Loading repositories…", "cyan"))
        elif not names:
            lines.append(
                Text("No matches. Backspace to edit or Ctrl-U to clear.", "yellow")
            )
        for line in lines:
            line.no_wrap = True
            line.overflow = "ellipsis"
        escape = "Esc clear" if self.query else "Esc cancel"
        footer = f"↑↓ select   PgUp/PgDn   Enter monitor   {escape}"
        if width < cell_len(footer) + 6:
            footer = f"↑↓ select  Enter open  {escape}"
        return Panel(
            Group(*lines),
            title="RUNNER TOP  /  Choose a repository",
            subtitle=footer,
            border_style="cyan",
        )


def load_pages(results, stop):
    """Fetch serially off the UI thread. Only the UI mutates picker state."""
    budget = DiscoveryBudget()
    page = 1
    while not stop.is_set():
        try:
            entries, more = repo_page(page, budget)
        except Exception as exc:
            results.put(([], False, exc))
            return
        if stop.is_set():
            return
        results.put((entries, more, None))
        if not more:
            return
        page += 1


def _page_worker(results, requests):
    with request_session(requests):
        load_pages(results, requests.stop)


def choose_repo(console):
    picker = Picker()
    warning = ""
    loading = True
    old = termios.tcgetattr(sys.stdin)
    requests = RequestGroup()
    results = SimpleQueue()
    try:
        tty.setcbreak(sys.stdin)
        with Live(console=console, screen=True, auto_refresh=False) as live:
            Thread(target=_page_worker, args=(results, requests), daemon=True).start()
            previous = None
            while True:
                try:
                    entries, loading, error = results.get_nowait()
                except Empty:
                    pass
                else:
                    if error:
                        if not picker.repos:
                            raise error
                        warning = f"Partial list • {error}"
                    for entry in entries:
                        picker.repos[entry["full_name"]] = (
                            entry.get("pushed_at") or ""
                        )[:10]
                    if not loading and not picker.repos:
                        raise RuntimeError(
                            "No repositories available. Check gh auth status or use -R OWNER/REPO."
                        )
                frame = (
                    console.size,
                    picker.query,
                    picker.index,
                    len(picker.repos),
                    loading,
                )
                if frame != previous:
                    live.update(
                        picker.panel(*console.size, loading, warning), refresh=True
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
        requests.cancel()
        termios.tcsetattr(sys.stdin, termios.TCSADRAIN, old)
