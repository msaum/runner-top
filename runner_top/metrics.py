import math
import time
from collections import deque

from .models import Job, Snapshot

SERIES = (
    ("Running", "", "#35e3dc"),
    ("Queued", "", "#c79aff"),
    ("Oldest", "", "#ff9167"),
)


def series(window, index):
    return [(v[index], partial) for v, partial in window]


def oldest(snapshot, state):
    ages = [j.age(snapshot.stamp) for j in snapshot.jobs if j.state == state]
    if not ages:
        return 0
    return None if None in ages else max(ages)


def sample(snapshot):
    running = sum(j.state == "in_progress" for j in snapshot.jobs)
    queued = sum(j.state == "queued" for j in snapshot.jobs)
    age = oldest(snapshot, "queued")
    return (running, queued, None if age is None else age / 60), bool(snapshot.notes)


def duration(seconds):
    if seconds is None:
        return "—"
    minutes, sec = divmod(int(seconds), 60)
    return (
        f"{minutes // 60}:{minutes % 60:02}:{sec:02}"
        if minutes >= 60
        else f"{minutes}:{sec:02}"
    )


def metric_value(index, value):
    if value is None:
        return "—"
    return duration(round(value * 60)) if index == 2 else str(value)


class History:
    """Keep actual observations, including failed attempts."""

    def __init__(self):
        self.points = deque(maxlen=720)

    def add(self, stamp, snapshot):
        point = sample(snapshot) if snapshot else ((None, None, None), True)
        self.points.append((stamp, point))


def window(history, span):
    """Resample both renderers on the same elapsed-time scale, anchored at the latest poll."""
    from statistics import median

    records = list(history)
    intervals = [b[0] - a[0] for a, b in zip(records, records[1:]) if b[0] > a[0]]
    cadence = max(1, round(median(intervals[-9:]))) if intervals else 30
    end = records[-1][0]
    slots = {}
    for stamp, point in reversed(records):
        age = round((end - stamp) / cadence)
        if 0 <= age < span:
            slots.setdefault(age, point)
    gap = ((None, None, None), False)
    return [slots.get(i, gap) for i in range(max(slots), -1, -1)], cadence


def axis_label(age, cadence):
    if not age:
        return "last"
    return "−" + duration(age * cadence)


def demo(tick):
    now = time.time()
    jobs = []
    for i in range(5 + round(3 * math.sin(tick / 6))):
        jobs.append(
            Job(
                i,
                "in_progress",
                "Web" if i % 2 else "Build",
                "Test",
                f"PR #{100 + i}",
                ("ubuntu-latest",) if i % 2 else ("self-hosted", "linux"),
                f"ci-runner-{i + 1}",
                i + 10,
                "GitHub Actions" if i % 2 else "Build fleet",
                i % 2 + 1,
                start=now - 60 - (tick * 5 + i * 77) % 600,
                steps=(
                    ("Checkout", "success"),
                    ("Test", "in_progress"),
                    ("Upload", "queued"),
                ),
            )
        )
    for i in range(round(2 + 2 * math.cos(tick / 4))):
        jobs.append(
            Job(
                50 + i,
                "queued",
                "Build",
                "Test",
                f"PR #{201 + i}",
                ("self-hosted", "linux"),
                created=now - 20 - (tick * 5 + i * 32) % 300,
            )
        )
    done = [dict(conclusion="success")] * 9 + [
        dict(conclusion="failure", name="Web", run_number=42, head_branch="main")
    ]
    return Snapshot(jobs, done, len(jobs), len(jobs), stamp=now)
