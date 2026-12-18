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
from .metrics import SERIES, duration, oldest
from .models import Job


def clean(s):
    return "".join(c if c.isprintable() else " " for c in str(s))


def cell(value, width, style=""):
    t = Text(clean(value), style)
    t.truncate(max(1, width), overflow="ellipsis", pad=True)
    return t


RUN, QUEUE, AGE = [c for _, _, c in SERIES]


def failures(snap):
    return [
        r
        for r in snap.done
        if r.get("conclusion") in ("failure", "timed_out", "startup_failure")
    ]


GROUPS = ("target", "group", "workflow")
SORTS = ("age", "state", "name")
HELP = [
    "↑ ↓ / j k    Select job",
    "Enter        Inspect assignment, steps and link",
    "o            Open selected job on GitHub",
    "g            Group by labels, runner group or workflow",
    "s            Sort by age, state or name",
    "f            Filter jobs • Enter applies • Esc cancels",
    "c            Cycle compact, full and hidden charts",
    "x            Recent failures",
    "PgUp / PgDn  Move by page",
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
    last_index: int = 0
    query: str = ""
    editing: bool = False
    original: tuple[str, int | None] = ("", None)
    details: bool = False
    help: bool = False
    scroll: int = 0
    message: str = ""
    recent: bool = False
    saved: Job | None = None
    saved_at: float = 0
    failure_index: int = 0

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

    def position(self, jobs):
        """Follow the job by ID, or keep the same position when it leaves."""
        if not jobs:
            return 0
        index = next(
            (i for i, j in enumerate(jobs) if j.id == self.selected),
            min(self.last_index, len(jobs) - 1),
        )
        if not self.details or jobs[index].id == self.selected:
            self.last_index = index
        return index

    def handle(self, key, snap, height=24):
        self.message = ""
        if self.editing:
            if key in ("\r", "\n"):
                self.editing = False
            elif key == "\x1b":
                self.editing = False
                self.query, self.selected = self.original
            elif key == "\x15":
                self.query = ""
            elif key in ("\x7f", "\b"):
                self.query = self.query[:-1]
            elif key.isprintable():
                self.query += key
            return
        jobs = [j for _, items in self.rows(snap) for j in items]
        pos = self.position(jobs)
        if key == "?":
            self.help = not self.help
            self.scroll = 0
        elif key == "\x1b":
            if self.help:
                self.help = False
            elif self.recent:
                self.recent = False
            elif self.details:
                self.details = False
            else:
                self.query = ""
            self.scroll = 0
        elif key == "x":
            self.recent = not self.recent
            self.help = False
            self.failure_index = 0
        elif key in ("k", "j", "\x1b[A", "\x1b[B", "\x1b[5~", "\x1b[6~"):
            delta = 1 if key in ("j", "\x1b[B", "\x1b[6~") else -1
            if key.endswith("~"):
                delta *= max(1, height // 2)
            if self.help:
                self.scroll = max(0, self.scroll + delta)
            elif self.recent:
                self.failure_index = max(
                    0, min(len(failures(snap)) - 1, self.failure_index + delta)
                )
            elif self.details:
                self.scroll = max(0, self.scroll + delta)
            elif jobs:
                self.last_index = max(0, min(len(jobs) - 1, pos + delta))
                self.selected = jobs[self.last_index].id
        elif (
            key in ("\r", "\n")
            and not (self.help or self.recent)
            and (jobs or self.details)
        ):
            self.details = not self.details
            if self.details:
                self.saved = jobs[pos]
                self.saved_at = snap.stamp
                self.selected = self.saved.id
            self.scroll = 0
        elif key == "g":
            self.group = (self.group + 1) % 3
        elif key == "s":
            self.sort = (self.sort + 1) % 3
        elif key == "f":
            self.original = (self.query, self.selected)
            self.editing = True
            self.details = self.help = self.recent = False
        elif key == "c":
            self.mode = {
                "auto": "full" if height < 30 else "hidden",
                "full": "hidden",
                "hidden": "compact",
                "compact": "full",
            }[self.mode]
        elif key == "o" and not self.help:
            if self.recent:
                failed = failures(snap)
                url = (
                    failed[self.failure_index].get("html_url", "")
                    if self.failure_index < len(failed)
                    else ""
                )
            elif self.details and self.saved:
                url = self.saved.url
            elif jobs:
                url = jobs[pos].url
            else:
                return
            if re.fullmatch(
                r"https://github\.com/[\w.-]+/[\w.-]+/actions/runs/\d+(?:/job/\d+)?",
                url,
            ):
                if not webbrowser.open(url):
                    self.message = "No browser available"
            else:
                self.message = "No GitHub link available"
        elif key in ("q", "r"):
            return key


def details(j, stamp):
    lines = [Text(clean(f"{j.workflow} / {j.name}  •  {j.ref}"), "bold")]
    step = next((n for n, status in j.steps if status == "in_progress"), None)
    lines.append(
        Text(
            clean(
                f"{j.state.replace('in_progress', 'running')}  {duration(j.age(stamp))}  {step or ''}"
            ),
            QUEUE if j.state == "queued" else RUN,
        )
    )
    for label, value in [
        ("Runner", j.runner or "Unassigned"),
        ("Group", j.group),
        ("Labels", j.target),
        ("Hosting", hosting(j)),
    ]:
        lines.append(Text(f"{label:11}", "dim") + Text(clean(value or "—")))
    for name, status in j.steps:
        lines.append(
            Text(
                f"{status:14}",
                {"failure": "red", "success": "green", "in_progress": RUN}.get(
                    status, "dim"
                ),
            )
            + Text(clean(name))
        )
    lines.extend(
        [
            Text(
                f"Runner ID  {j.runner_id or '—'}    Group ID  {j.group_id or '—'}",
                "dim",
            ),
            Text(clean(j.url), "underline"),
        ]
    )
    return lines


def summary(snap, error, w):
    if not snap.stamp:
        return [
            Text(
                "Loading GitHub Actions…"
                if error.startswith("Loading")
                else "No data • " + clean(error),
                "yellow",
            )
        ]
    counts = Counter(j.state for j in snap.jobs)
    age = max(0, int(time.time() - snap.stamp))
    partial = bool(snap.notes)
    status = Text()
    status.append("STALE" if error else "Updated", "bold yellow" if error else "dim")
    status.append(f" {duration(age)} ago", "dim")
    if partial:
        status.append("  PARTIAL*", "bold yellow")
    status.append(f"  {snap.fetched}/{snap.runs} runs", "dim")
    n = len(failures(snap))
    ratio = f"{n}/{len(snap.done)}" if snap.done else "—"
    wait = duration(oldest(snap, "queued")) if counts["queued"] else "—"
    metrics = [
        (ratio, "failed", "red" if n else "default"),
        (counts["queued"], "queued", QUEUE),
        (wait, "oldest", AGE),
        (counts["in_progress"], "running", RUN),
    ]

    def headline(labels):
        line = Text()
        for (value, _, color), label in zip(metrics, labels):
            if line:
                line.append("  ")
            line.append(
                f"{label} {value}"
                if label in ("oldest", "age")
                else f"{value} {label}",
                "bold " + color,
            )
        return line

    summary = headline([m[1] for m in metrics])
    if summary.cell_len > w:
        summary = headline(["fail", "Q", "age", "run"])
    if partial:
        status.append("  Observed", "dim")
    if status.cell_len + 13 <= w:
        status.append("  x failures", "dim")
    extra = "  ".join(f"{counts[k]} {k}" for k in ("waiting", "pending") if counts[k])
    longest = "longest " + duration(oldest(snap, "in_progress"))
    if counts["in_progress"] and summary.cell_len + len(longest) + 2 <= w:
        summary.append("  " + longest, "dim")
    lines = [summary, status]
    if extra:
        if status.cell_len + len(extra) + 2 <= w:
            status.append("  " + extra)
        else:
            lines.append(Text(extra))
    if error:
        lines.append(Text(clean(error), "yellow"))
    if partial:
        lines.append(Text(clean("* " + " • ".join(snap.notes)), "yellow"))
    return lines


def table(v, groups, selected, snap, w, once):
    lines = []
    focus = 0
    headings = []
    rw = min(30, w // 4) if w >= 68 else 0
    refw = min(16, w // 6) if w >= 46 else 0
    nw = max(6, w - 21 - rw - refw)

    def row(state, age, name, ref, runner):
        style = {"running": RUN, "queued": QUEUE}.get(state, "")
        line = (
            cell(state, 9, style)
            + Text(age.rjust(8) + "  ", AGE if state == "queued" else "")
            + cell(name, nw)
        )
        if refw:
            line += Text(" ") + cell(ref, refw - 1, "dim")
        if rw:
            if len(runner) >= rw:
                runner = runner[: rw - 8] + "…" + runner[-6:]
            line += Text(" ") + cell(runner, rw - 1)
        return line

    header = Text("  ") + row("STATE", "AGE", "WORKFLOW / JOB", "REF", "RUNNER")
    for group, items in groups:
        states = Counter(j.state for j in items)
        labels = "  ".join(
            f"{n} {s.replace('in_progress', 'running')}" for s, n in states.items()
        )
        headings.append(len(lines))
        lines.append(Text(clean(group), "bold") + Text("   " + labels, "dim"))
        for j in items:
            chosen = j == selected and not once
            if chosen:
                focus = len(lines)
            name = f"{j.workflow} / {j.name}" if v.group != 2 else j.name
            if len(name) > nw and len(j.workflow) > nw // 2 and v.group != 2:
                name = j.workflow[: max(4, nw // 3)] + "… / " + j.name
            line = Text("› " if chosen else "  ") + row(
                j.state.replace("in_progress", "running"),
                duration(j.age(snap.stamp)),
                name,
                j.ref,
                j.runner or "—",
            )
            if chosen:
                line = Text(line.plain, "bold reverse")
            lines.append(line)
    return header, lines, focus, headings


def render(a, v, snap, history, width, height, error=""):
    w = max(12, width - 4)
    pinned = summary(snap, error, w)
    groups = v.rows(snap)
    jobs = [j for _, items in groups for j in items]
    pos = v.position(jobs)
    selected = jobs[pos] if jobs and jobs[pos].id == v.selected else None
    if selected and v.details:
        v.saved = selected
        v.saved_at = snap.stamp
    if not selected:
        if v.details and v.saved:
            reason = (
                "Job absent from partial results"
                if snap.notes
                else "Selected job left the active list"
            )
            pinned.append(Text(reason + " • last known details", "yellow"))
            selected = v.saved
        else:
            selected = jobs[pos] if jobs else None
            v.selected = selected.id if selected else None
            v.details = False
    if v.editing or v.query:
        pinned.append(
            Text(
                f"Filter {len(jobs)}/{len(snap.jobs)}  "
                + v.query
                + ("▏" if v.editing else ""),
                "cyan",
            )
        )
    if v.message:
        pinned.append(Text(v.message, "yellow"))
    mode = (
        v.mode
        if v.mode != "auto"
        else ("hidden" if height < 20 else "compact" if height < 30 else "full")
    )
    budget = min(
        height - 9 - len(pinned), height // 3 if v.mode == "auto" else height // 2
    )
    charts = not (
        a.once
        or not history
        or v.details
        or v.help
        or v.recent
        or mode == "hidden"
        or width < 45
        or budget < 4
    )
    if a.png or (a.graphics and charts and budget >= 6):
        rows = 18 if a.png else 6 if mode == "compact" else min(24, budget)
        pinned += a.graphics.prepare(history, width, rows, a.png, len(pinned) + 2)
    else:
        if a.graphics and a.graphics.payload:
            a.graphics.clear()
        if charts:
            pinned += graphs(
                history,
                width,
                1
                if mode == "compact"
                else min(3 if v.mode == "auto" else 6, (budget - 1) // 3),
            )
    focus = 0
    headings = []
    failed = failures(snap)
    footer = "↑↓ select  ↵ details  f filter  c charts  r refresh  ? help  q quit"
    if w < 69:
        footer = "↑↓ select  ↵ details  ? help  q quit"
    if v.help:
        lines = [Text(s) for s in HELP]
        footer = "↑↓ scroll  Esc back  q quit"
    elif v.recent:
        pinned.append(Text("Recent failed workflows", "red"))
        v.failure_index = max(0, min(v.failure_index, len(failed) - 1))
        focus = v.failure_index
        lines = [
            Text(
                clean(
                    f"{'›' if i == focus else ' '} #{r['run_number']}  {r['name']}  {r.get('head_branch') or ''}"
                ),
                "reverse" if i == focus else "",
            )
            for i, r in enumerate(failed)
        ] or [Text("No recent failures" if snap.done else "No recent results")]
        footer = "↑↓ select  o open  Esc back  q quit"
    elif v.details and selected:
        lines = []
        for line in details(selected, v.saved_at):
            while line.cell_len > w:
                n = max(1, len(cell(line.plain, w).plain.rstrip("… ")))
                lines.append(line[:n])
                line = line[n:]
            lines.append(line)
        footer = "↑↓ scroll  o open  Esc back  q quit"
    else:
        header, lines, focus, headings = table(v, groups, selected, snap, w, a.once)
        if jobs:
            pinned.append(header)
            if w >= 86:
                footer = f"g {GROUPS[v.group]}  s {SORTS[v.sort]}  " + footer
        else:
            lines = [
                Text(
                    "No matching jobs"
                    if v.query
                    else "No active jobs"
                    if not (error or snap.notes)
                    else "No jobs available",
                    "dim",
                )
            ]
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
    if v.help or (v.details and not v.recent):
        v.scroll = min(v.scroll, max(0, len(lines) - limit))
    else:
        v.scroll = max(0, min(len(lines) - limit, focus - limit // 2))
    visible = lines[v.scroll : v.scroll + limit]
    if headings and v.scroll not in headings and limit > 2:
        visible[0] = lines[max(h for h in headings if h < v.scroll)]
    for line in pinned + visible:
        line.no_wrap = True
        line.overflow = "ellipsis"
    title = ("DEMO  " if a.demo else "") + "RUNNER TOP  " + a.repo
    if v.editing:
        footer = "Enter apply  Ctrl-U clear  Esc cancel"
    return Panel(
        Group(*pinned, *visible),
        title=cell(title, min(w, len(title))),
        subtitle="snapshot" if a.once else cell(footer, min(w, len(footer))),
        border_style="cyan",
    )
