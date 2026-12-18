import re
import time
import webbrowser
from collections import Counter, defaultdict
from dataclasses import dataclass
from datetime import datetime

from rich.cells import cell_len, chop_cells, set_cell_size
from rich.console import Group
from rich.panel import Panel
from rich.text import Text

from .display import clean, middle_ellipsis
from .graphics import graphs
from .hosting import hosting
from .metrics import SERIES, duration
from .models import Job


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
    "x            Recent failures • Enter for run details",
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
    failure_id: int | None = None
    inspected_run: dict | None = None
    repo: str = ""

    def failure_position(self, runs, delta=0):
        if not runs:
            self.failure_index = 0
            return 0
        index = next(
            (
                i
                for i, run in enumerate(runs)
                if self.failure_id is not None and run.get("id") == self.failure_id
            ),
            self.failure_index,
        )
        self.failure_index = max(0, min(len(runs) - 1, index + delta))
        self.failure_id = runs[self.failure_index].get("id")
        return self.failure_index

    def rows(self, snap):
        groups = defaultdict(list)
        terms = self.query.casefold().split()
        for j in snap.jobs:
            if terms:
                fields = (
                    j.workflow,
                    j.name,
                    j.ref,
                    j.runner,
                    j.target,
                    j.group,
                    j.state,
                    "running" if j.state == "in_progress" else "",
                    hosting(j),
                )
                haystack = " ".join(fields).casefold()
                if not all(term in haystack for term in terms):
                    continue
            groups[getattr(j, GROUPS[self.group]) or "Unassigned"].append(j)

        sort = SORTS[self.sort]

        def age_key(job):
            age = job.age(snap.stamp)
            return -age if age is not None else 1

        def key(job):
            value = age_key(job) if sort == "age" else getattr(job, sort)
            return value, job.id

        rows = [(group, sorted(items, key=key)) for group, items in groups.items()]
        if sort == "age":
            # Use the oldest visible job, with the group name breaking ties.
            rows.sort(key=lambda row: (age_key(row[1][0]), row[0]))
        else:
            rows.sort(key=lambda row: row[0])
        return rows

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
            elif self.inspected_run:
                self.inspected_run = None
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
            self.failure_id = None
            self.inspected_run = None
            self.scroll = 0
        elif key in ("k", "j", "\x1b[A", "\x1b[B", "\x1b[5~", "\x1b[6~"):
            delta = 1 if key in ("j", "\x1b[B", "\x1b[6~") else -1
            if key.endswith("~"):
                delta *= max(1, height // 2)
            if self.help or self.inspected_run:
                self.scroll = max(0, self.scroll + delta)
            elif self.recent:
                self.failure_position(failures(snap), delta)
            elif self.details:
                self.scroll = max(0, self.scroll + delta)
            elif jobs:
                self.last_index = max(0, min(len(jobs) - 1, pos + delta))
                self.selected = jobs[self.last_index].id
        elif key in ("\r", "\n") and self.recent and not self.help:
            failed = failures(snap)
            if self.inspected_run:
                self.inspected_run = None
            elif failed:
                self.inspected_run = failed[self.failure_position(failed)]
            self.scroll = 0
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
        elif key in ("g", "s", "c") and (self.help or self.details or self.recent):
            return
        elif key == "g":
            self.group = (self.group + 1) % 3
        elif key == "s":
            self.sort = (self.sort + 1) % 3
        elif key == "f":
            self.original = (self.query, self.selected)
            self.editing = True
            self.inspected_run = None
            self.details = self.help = self.recent = False
        elif key == "c":
            self.mode = {
                "auto": "full" if height < 30 else "hidden",
                "full": "hidden",
                "hidden": "compact",
                "compact": "full",
            }[self.mode]
        elif key == "o" and not self.help:
            if self.inspected_run:
                url = self.inspected_run.get("html_url") or ""
            elif self.recent:
                failed = failures(snap)
                self.failure_position(failed)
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
            if (
                self.repo
                and isinstance(url, str)
                and re.fullmatch(
                    rf"https://github\.com/{re.escape(self.repo)}/actions/runs/[0-9]+(?:/job/[0-9]+)?",
                    url,
                    re.ASCII | re.IGNORECASE,
                )
            ):
                if not webbrowser.open(url):
                    self.message = "No browser available"
            else:
                self.message = "No GitHub link available"
        elif key in ("q", "r", "R"):
            return key


def details(j, stamp):
    lines = [Text(clean(f"{j.workflow} / {j.name}  •  {j.ref}"), "bold")]
    step = next((s for s in j.steps if s.status == "in_progress"), None)
    state = "running" if j.state == "in_progress" else j.state
    status = f"{state}  {duration(j.age(stamp))}"
    if step:
        status += f"  {step.name} {duration(step.elapsed(stamp))}"
    lines.append(Text(clean(status), QUEUE if j.state == "queued" else RUN))
    for label, value in [
        ("Runner", j.runner or "Unassigned"),
        ("Group", j.group),
        ("Labels", j.target),
        ("Hosting", hosting(j)),
    ]:
        lines.append(Text(f"{label:11}", "dim") + Text(clean(value or "—")))
    if j.steps:
        lines.append(Text("STEP STATE        TIME  NAME", "dim"))
    for item in j.steps:
        status = item.status
        label = "running" if status == "in_progress" else status
        lines.append(
            Text(
                f"{clean(label):14}",
                {"failure": "red", "success": "green", "in_progress": RUN}.get(
                    status, "dim"
                ),
            )
            + Text(f"{duration(item.elapsed(stamp)):>8}  ")
            + Text(clean(item.name))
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


def age_label(jobs, state, stamp):
    ages = [job.age(stamp) for job in jobs if job.state == state]
    known = max((age for age in ages if age is not None), default=None)
    if known is None:
        return "—"
    return ("≥" if None in ages else "") + duration(known)


def queue_warnings(snap, minutes):
    if not minutes:
        return set()
    return {
        job.id
        for job in snap.jobs
        if job.state == "queued"
        and (age := job.age(snap.stamp)) is not None
        and age >= minutes * 60
    }


def summary(snap, error, w, refresh="", note_limit=None, warnings=0):
    if not snap.stamp:
        return [
            Text(
                "Loading GitHub Actions…"
                if error.startswith("Loading")
                else "No data • " + (refresh + " • " if refresh else "") + clean(error),
                "yellow",
            )
        ]
    counts = Counter(j.state for j in snap.jobs)
    age = max(0, int(time.time() - snap.stamp))
    partial = bool(snap.notes)
    status = Text()
    status.append("STALE" if error else "Updated", "bold yellow" if error else "dim")
    status.append(f" {duration(age)} ago", "dim")
    if refresh:
        status.append("  " + refresh, "cyan")
    coverage = Text()
    if partial:
        coverage.append("Observed ", "dim")
    coverage.append(f"{snap.fetched}/{snap.runs} runs", "dim")
    if snap.cached_runs:
        coverage.append(f"  {snap.cached_runs} cached", "yellow")
    split = status.cell_len + 2 + coverage.cell_len > w
    if not split:
        status.append("  ").append(coverage)
    n = len(failures(snap))
    decided = n + sum(run.get("conclusion") == "success" for run in snap.done)
    ratio = f"{n}/{decided}" if decided else "—"
    wait = age_label(snap.jobs, "queued", snap.stamp)
    metrics = [
        (ratio, "failed", "red" if n else "default"),
        (counts["queued"], "queued", QUEUE),
        (wait, "oldest", "red" if warnings else AGE),
        (counts["in_progress"], "running", RUN),
    ]

    def headline(labels):
        line = Text()
        if partial:
            line.append("PARTIAL*", "bold yellow")
        for (value, _, color), label in zip(metrics, labels):
            if line:
                line.append("  ")
            line.append(
                ("!" if warnings else "") + f"{label} {value}"
                if label in ("oldest", "age")
                else f"{value} {label}",
                "bold " + color,
            )
        return line

    summary = headline([m[1] for m in metrics])
    if summary.cell_len > w:
        summary = headline(["fail", "Q", "age", "run"])
    shortcut = "  [x] failures"
    if status.cell_len + len(shortcut) <= w:
        status.append(shortcut, "dim")
    extra = "  ".join(f"{counts[k]} {k}" for k in ("waiting", "pending") if counts[k])
    longest = "longest " + age_label(snap.jobs, "in_progress", snap.stamp)
    if counts["in_progress"] and summary.cell_len + len(longest) + 2 <= w:
        summary.append("  " + longest, "dim")
    lines = [summary, status]
    if split:
        lines.append(coverage)
    if extra:
        if status.cell_len + len(extra) + 2 <= w:
            status.append("  " + extra)
        else:
            lines.append(Text(extra))
    if error:
        lines.append(Text(clean(error), "yellow"))
    if partial and note_limit != 0:
        notes = [clean(note) for note in snap.notes]
        joined = "* " + " • ".join(notes)
        if cell_len(joined) <= w:
            lines.append(Text(joined, "yellow"))
        else:
            # Keep a burst of warnings from displacing the job table.
            shown = len(notes) if note_limit is None else min(note_limit, len(notes))
            for i, note in enumerate(notes[:shown]):
                lines.append(Text(("* " if i == 0 else "  ") + note, "yellow"))
            hidden = len(notes) - shown
            if hidden:
                noun = "warning" if hidden == 1 else "warnings"
                lines.append(Text(f"  +{hidden} more {noun} • ? all", "yellow"))
    return lines


def group_header(group, items, stamp, width):
    states = Counter(job.state for job in items)
    wait = age_label(items, "queued", stamp)
    queued, running = states["queued"], states["in_progress"]
    compact = width < 66
    stats = Text()
    stats.append(f"{queued:>3} Q" if compact else f"{queued:>3} queued", QUEUE)
    stats.append(" · ", "dim")
    stats.append(f"oldest {wait:>8}", AGE if queued else "dim")
    stats.append(" · ", "dim")
    stats.append(f"{running:>3} run" if compact else f"{running:>3} running", RUN)
    if width < 44:
        stats = Text(f" {queued}Q {wait} {running}R")
    extra = " ".join(
        f"{n} {key}"
        for key, n in sorted(states.items())
        if key not in ("queued", "in_progress")
    )
    room = width - stats.cell_len
    if extra and room > len(extra) + 9:
        return (
            cell(group, room - len(extra) - 2, "bold")
            + Text(" " + extra + " ", "dim")
            + stats
        )
    return cell(group, room, "bold") + stats


def job_title(job, width, show_workflow):
    name = clean(job.name)
    workflow = clean(job.workflow)
    title = f"{workflow} / {name}" if show_workflow else name
    if cell_len(title) <= width:
        return title
    # Keep a short workflow and the distinguishing end of matrix job names.
    if show_workflow and cell_len(name) + 4 < width:
        prefix = width - cell_len(name) - 4
        return set_cell_size(workflow, prefix) + "… / " + name
    return middle_ellipsis(title, width)


def table(v, groups, selected, snap, w, once, warnings=frozenset()):
    lines = []
    focus = 0
    headings = []
    rw = min(30, w // 4) if w >= 68 else 0
    refw = min(16, w // 6) if w >= 46 else 0
    nw = max(6, w - 20 - rw - refw)

    def row(state, age, name, ref, runner):
        style = {"running": RUN, "queued": QUEUE, "queued!": "bold red"}.get(state, "")
        line = (
            cell(state, 9, style)
            + Text(age.rjust(8) + " ", AGE if state == "queued" else "")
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
        headings.append(len(lines))
        lines.append(group_header(group, items, snap.stamp, w))
        for j in items:
            chosen = j == selected and not once
            if chosen:
                focus = len(lines)
            name = job_title(j, nw, v.group != 2)
            line = Text("› " if chosen else "  ") + row(
                "queued!"
                if j.id in warnings
                else j.state.replace("in_progress", "running"),
                duration(j.age(snap.stamp)),
                name,
                j.ref,
                j.runner or "—",
            )
            if chosen:
                line = Text(line.plain, "bold reverse")
            lines.append(line)
    return header, lines, focus, headings


def failure_summary(run, width, expanded=False):
    lines = []
    fields = [
        ("Workflow", "name"),
        ("Branch", "head_branch"),
        ("Title", "display_title"),
    ]
    if expanded:
        fields.extend([("Updated", "updated_at"), ("Link", "html_url")])
    for label, field in fields:
        value = clean(run.get(field) or "—")
        for i, part in enumerate(chop_cells(value, width - 9)):
            prefix = "" if i else label
            lines.append(Text(f"{prefix:9}", "dim") + Text(part))
    return lines


def failure_table(runs, stamp, width, focus=None):
    """Use the completed-run payload; age is relative to the poll."""
    outcome_width = max(9, max((len(r["conclusion"]) for r in runs), default=0))
    number_width = max(
        4, max((len(str(r.get("run_number", "—"))) + 1 for r in runs), default=0)
    )
    age_width = 8
    remaining = width - 2 - outcome_width - number_width - age_width - 5
    compact = remaining < 24
    # Dropping branch and title also frees the two column separators.
    flow_width = max(1, remaining + 2) if compact else min(24, remaining // 3)
    branch_width = min(18, max(4, remaining // 4))
    title_width = max(1, remaining - flow_width - branch_width)

    def row(outcome, age, number, name, branch, title):
        line = (
            cell(outcome, outcome_width)
            + Text(" " + age.rjust(age_width) + " ")
            + cell(number, number_width)
            + Text(" ")
            + cell(name, flow_width)
        )
        if not compact:
            line += Text(" ") + cell(branch, branch_width)
            line += Text(" ") + cell(title, title_width)
        line.truncate(width, overflow="ellipsis")
        return line

    header = Text("  ") + row("OUTCOME", "AGE", "RUN", "WORKFLOW", "BRANCH", "TITLE")
    header.stylize("dim")
    lines = []
    for index, run in enumerate(runs):
        try:
            updated = datetime.fromisoformat(
                run["updated_at"].replace("Z", "+00:00")
            ).timestamp()
            age = duration(max(0, int(stamp - updated)))
        except (KeyError, AttributeError, ValueError):
            age = "—"
        line = Text("› " if focus == index else "  ") + row(
            run["conclusion"],
            age,
            f"#{run.get('run_number', '—')}",
            run.get("name") or "—",
            run.get("head_branch") or "—",
            run.get("display_title") or "—",
        )
        if index == focus:
            line.stylize("bold reverse")
        else:
            line.stylize("red", 2, 2 + outcome_width)
        lines.append(line)
    return header, lines


def render(a, v, snap, history, width, height, error="", refresh=""):
    w = max(12, width - 4)
    note_limit = None if a.once else max(1, height // 5)
    threshold = getattr(a, "warn_after", 10)
    warnings = queue_warnings(snap, threshold)
    pinned = summary(
        snap, error, w, refresh, 0 if v.help else note_limit, len(warnings)
    )
    if not (v.details or v.recent or v.help or a.once):
        modes = f"g {GROUPS[v.group]}  s {SORTS[v.sort]}"
        if len(pinned) > 1 and pinned[1].cell_len + len(modes) + 2 <= w:
            pinned[1].append("  " + modes, "cyan")
        elif pinned[0].cell_len + len(modes) + 2 <= w:
            pinned[0].append("  " + modes, "cyan")
        else:
            pinned.append(Text(modes, "cyan"))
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
    hint = f"? warnings ({len(warnings)})" if warnings else "? help"
    switch = "" if a.demo else "R switch repo  "
    footer = f"{switch}r refresh  {hint}  q quit"
    if cell_len(footer) + 22 <= w:
        footer = "↑↓ select  ↵ details  " + footer
    if cell_len(footer) > w:
        footer = ("" if a.demo else "R repo  ") + f"r refresh  {hint}  q quit"
    if v.help:
        lines = []
        if not a.demo:
            lines.append(Text("R            Switch repository"))
        if threshold:
            lines.append(
                Text(
                    f"Queue ≥{threshold}m • {len(warnings)} flagged across repo",
                    "bold red" if warnings else "dim",
                )
            )
        else:
            lines.append(Text("Queue warnings off", "dim"))
        for note in snap.notes:
            for i, part in enumerate(chop_cells(clean(note), w - 2)):
                lines.append(Text(("* " if i == 0 else "  ") + part, "yellow"))
        lines.extend(Text(s) for s in HELP)
        if warnings:
            lines.append(Text("Queued at last poll • all groups", "bold red"))
            for job in snap.jobs:
                if job.id in warnings:
                    lines.append(
                        Text(
                            f"{duration(job.age(snap.stamp))}  "
                            + job_title(job, max(6, w - 12), True)
                        )
                    )
        footer = "↑↓ scroll  Esc back  q quit"
    elif v.inspected_run:
        run = v.inspected_run
        label = f"Run #{run.get('run_number', '—')}  {run['conclusion']}"
        if run.get("id") is not None and not any(
            r.get("id") == run["id"] for r in failed
        ):
            label += "  • last known details"
        pinned.append(Text(clean(label), "bold red"))
        lines = failure_summary(run, w, expanded=True)
        footer = "↑↓ scroll  o open  Esc back  q quit"
    elif v.recent:
        pinned.append(Text("Recent failed workflows", "red"))
        focus = v.failure_position(failed)
        header, lines = failure_table(failed, snap.stamp, w, focus)
        if lines:
            # Reserve the table header and up to three rows before wrapping details.
            room = max(0, height - len(pinned) - 4 - min(3, len(lines)))
            context = failure_summary(failed[focus], w)
            if len(context) > room and room:
                context[room - 1].truncate(w - 1)
                context[room - 1].append("…")
            pinned.extend(context[:room])
            pinned.append(header)
        else:
            lines = [Text("No recent failures" if snap.done else "No recent results")]
        footer = (
            "↑↓ select  ↵ details  o open  Esc back" if failed else "Esc back  q quit"
        )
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
        header, lines, focus, headings = table(
            v, groups, selected, snap, w, a.once, warnings
        )
        if jobs:
            pinned.append(header)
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
            failure_header, failure_rows = failure_table(failed[:5], snap.stamp, w)
            lines.extend([failure_header, *failure_rows])
    limit = max(1, height - 3 - len(pinned))
    if v.help or v.inspected_run or (v.details and not v.recent):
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
