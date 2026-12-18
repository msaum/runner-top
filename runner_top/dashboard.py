import re
import time
import webbrowser
from collections import Counter, defaultdict
from dataclasses import dataclass

from rich.console import Group
from rich.panel import Panel
from rich.text import Text

from .graphics import graphs
from .hosting import hosting
from .metrics import oldest


def clean(s):
    return "".join(c if c.isprintable() else " " for c in str(s))


def cell(value, width, style=""):
    t = Text(clean(value), style)
    t.truncate(max(1, width), overflow="ellipsis", pad=True)
    return t


def duration(seconds):
    return "—" if seconds is None else f"{seconds // 60}:{seconds % 60:02}"


GROUPS = ("target", "group", "workflow")
SORTS = ("age", "state", "name")
HELP = [
    "↑ ↓ / j k    Select job",
    "Enter        Inspect assignment, steps and link",
    "o            Open selected job on GitHub",
    "g            Group by labels, runner group or workflow",
    "s            Sort by age, state or name",
    "f            Filter jobs • Enter applies • Esc clears",
    "c            Cycle compact, full and hidden charts",
    "r            Poll GitHub",
    "?            Toggle help",
    "q            Quit",
]


@dataclass
class View:
    group: int = 0
    sort: int = 0
    mode: str = "auto"
    selected: int | None = None
    query: str = ""
    editing: bool = False
    details: bool = False
    help: bool = False
    scroll: int = 0
    message: str = ""

    def rows(self, snap):
        groups = defaultdict(list)
        for j in snap.jobs:
            if (
                self.query.casefold()
                not in " ".join(
                    (
                        j.workflow,
                        j.name,
                        j.ref,
                        j.runner,
                        j.target,
                        j.group,
                        j.state,
                        hosting(j),
                    )
                ).casefold()
            ):
                continue
            groups[getattr(j, GROUPS[self.group]) or "Unassigned"].append(j)

        def key(j):
            age = j.age(snap.stamp)
            return (-(age if age is not None else -1), j.state, j.name)[self.sort], j.id

        return [
            (group, sorted(items, key=key)) for group, items in sorted(groups.items())
        ]

    def handle(self, key, snap, height=24):
        self.message = ""
        if self.editing:
            if key in ("\r", "\n"):
                self.editing = False
            elif key == "\x1b":
                self.editing = False
                self.query = ""
            elif key in ("\x7f", "\b"):
                self.query = self.query[:-1]
            elif key.isprintable():
                self.query += key
            return
        jobs = [j for _, items in self.rows(snap) for j in items]
        pos = next((i for i, j in enumerate(jobs) if j.id == self.selected), 0)
        if key == "?":
            self.help = not self.help
            self.scroll = 0
        elif key == "\x1b":
            self.help = self.details = False
            self.query = ""
        elif key in ("k", "j", "\x1b[A", "\x1b[B"):
            delta = 1 if key in ("j", "\x1b[B") else -1
            if self.help or self.details:
                self.scroll = max(0, self.scroll + delta)
            elif jobs:
                self.selected = jobs[max(0, min(len(jobs) - 1, pos + delta))].id
        elif key in ("\r", "\n") and jobs:
            self.details = not self.details
            self.scroll = 0
        elif key == "g":
            self.group = (self.group + 1) % 3
        elif key == "s":
            self.sort = (self.sort + 1) % 3
        elif key == "f":
            self.editing = True
            self.details = self.help = False
        elif key == "c":
            self.mode = {
                "auto": "full" if height < 30 else "hidden",
                "full": "hidden",
                "hidden": "compact",
                "compact": "full",
            }[self.mode]
        elif key == "o" and jobs:
            url = jobs[pos].url
            if re.fullmatch(
                r"https://github\.com/[\w.-]+/[\w.-]+/actions/runs/\d+/job/\d+", url
            ):
                if not webbrowser.open(url):
                    self.message = "No browser available"
            else:
                self.message = "No GitHub link available"
        elif key in ("q", "r"):
            return key


def details(j):
    lines = [Text(clean(f"{j.workflow} / {j.name}  •  {j.ref}"), "bold cyan")]
    for label, value in [
        ("State", j.state),
        ("Labels", j.target),
        ("Hosting", hosting(j)),
        ("Runner", j.runner or "Unassigned"),
        ("Runner ID", j.runner_id),
        ("Group", j.group),
        ("Group ID", j.group_id),
        ("Job URL", j.url),
    ]:
        lines.append(Text(f"{label:11}", "dim") + Text(clean(value or "—")))
    for name, status in j.steps:
        lines.append(
            Text(f"{status:14}", "green" if status == "success" else "cyan")
            + Text(clean(name))
        )
    return lines


def render(a, v, snap, history, width, height, error=""):
    w = max(12, width - 4)
    counts = Counter(j.state for j in snap.jobs)
    age = max(0, int(time.time() - snap.stamp))
    status = "STALE" if error and snap.stamp else "updated"
    freshness = f"{status} {age}s ago" if snap.stamp else "no sample"
    summary = Text(f"{counts['in_progress']} running  ", "bold cyan") + Text(
        f"{counts['queued']} queued  ", "magenta"
    )
    summary.append(
        f"{counts['waiting']} waiting  {counts['pending']} pending  {freshness}",
        "yellow" if error else "",
    )
    failed = [
        r
        for r in snap.done
        if r["conclusion"] in ("failure", "timed_out", "startup_failure")
    ]
    sub = Text(
        f"{snap.fetched}/{snap.runs} runs  •  longest {duration(oldest(snap, 'in_progress'))}  •  oldest Q {duration(oldest(snap, 'queued'))}  •  {len(failed)}/{len(snap.done)} failed",
        "dim",
    )
    pinned = [summary, sub]
    mode = v.mode if v.mode != "auto" else ("compact" if height < 30 else "full")

    groups = v.rows(snap)
    jobs = [j for _, items in groups for j in items]
    selected = next((j for j in jobs if j.id == v.selected), None)
    if not selected:
        if v.details:
            v.message = "Selected job left the active list"
        selected = jobs[0] if jobs else None
        v.selected = selected.id if selected else None
        v.details = False
    use_chart = not (
        v.details or v.help or mode == "hidden" or height < 15 or width < 45
    )
    if a.png or (a.graphics and use_chart and not a.once):
        pinned += a.graphics.prepare(
            history,
            width,
            36 if a.once else (12 if mode == "compact" else height),
            a.png,
        )
    elif a.graphics and a.graphics.payload:
        a.graphics.clear()
    if use_chart and not a.once and not a.graphics:
        pinned += graphs(history, width, 12 if mode == "compact" else height - 2)
    if error or snap.notes:
        pinned.append(
            Text(clean(error or "Partial • " + " • ".join(snap.notes)), "yellow")
        )
    if v.query or v.editing:
        pinned.append(Text("Filter  " + v.query + ("▏" if v.editing else ""), "cyan"))
    if v.message:
        pinned.append(Text(v.message, "yellow"))
    lines = []
    focus = 0
    if v.help:
        lines = [Text(s) for s in HELP] + [Text("Recent failed workflows", "red")]
        lines.extend(
            Text(
                clean(f"#{r['run_number']}  {r['name']}  {r.get('head_branch') or ''}")
            )
            for r in failed
        )
    elif v.details and selected:
        for line in details(selected):
            while line.cell_len > w:
                chunk = cell(line.plain, w)
                n = max(1, len(chunk.plain.rstrip("… ")))
                lines.append(line[:n])
                line = line[n:]
            lines.append(line)
    else:
        rw = max(8, min(30, (w - 18) // 3))
        refw = max(7, min(16, w // 6))

        def row(state, age, runner, ref, name):
            return (
                cell(state, 9)
                + cell(age, 8)
                + cell(
                    runner
                    if len(runner) <= rw
                    else runner[: rw - 7] + "…" + runner[-6:],
                    rw,
                    "magenta",
                )
                + Text(" ")
                + cell(ref, refw, "cyan")
                + Text(" ")
                + Text(clean(name))
            )

        if jobs:
            pinned.append(
                Text("  ") + row("STATE", "AGE", "RUNNER", "REF", "WORKFLOW / JOB")
            )
        for group, items in groups:
            kinds = {hosting(j) for j in items}
            hint = next(iter(kinds)) if len(kinds) == 1 else "mixed / unknown"
            states = Counter(j.state for j in items)
            labels = "  ".join(
                f"{n} {s.replace('in_progress', 'running')}" for s, n in states.items()
            )
            lines.append(Text(clean(f"{group}  •  {labels}  •  {hint}"), "bold cyan"))
            for j in items:
                chosen = j == selected and not a.once
                if chosen:
                    focus = len(lines)
                line = Text("› " if chosen else "  ") + row(
                    j.state.replace("in_progress", "running"),
                    duration(j.age(snap.stamp)),
                    j.runner or "—",
                    j.ref,
                    f"{j.workflow} / {j.name}",
                )
                if chosen:
                    line.stylize("reverse")
                lines.append(line)
        if not jobs:
            lines.append(
                Text(
                    "No matching jobs"
                    if v.query
                    else "No active jobs"
                    if not (error or snap.notes)
                    else "No jobs available",
                    "dim",
                )
            )
        if failed and (a.once or not jobs):
            lines.append(Text("Recent failed workflows", "red"))
            lines.extend(
                Text(
                    clean(
                        f"  #{r['run_number']}  {r['name']}  {r.get('head_branch') or ''}"
                    )
                )
                for r in failed[:5]
            )
    limit = max(1, height - 3 - len(pinned))
    if v.details or v.help:
        v.scroll = min(v.scroll, max(0, len(lines) - limit))
    else:
        v.scroll = max(0, min(len(lines) - limit, focus - limit // 2))
    for line in pinned + lines:
        line.no_wrap = True
        line.overflow = "ellipsis"
    title = ("DEMO  " if a.demo else "") + "RUNNER TOP  " + a.repo
    footer = (
        "snapshot"
        if a.once
        else f"g {GROUPS[v.group]}   s {SORTS[v.sort]}   f filter   ↵ details   ? help   q quit"
    )
    return Panel(
        Group(*pinned, *lines[v.scroll : v.scroll + limit]),
        title=title,
        subtitle=footer,
        border_style="cyan",
    )
