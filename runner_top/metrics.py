import math
import time
from collections import deque

from .models import Job, Snapshot, Step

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


class Observations(deque):
    def __init__(self, seconds):
        super().__init__(maxlen=720)
        self.seconds = seconds


class History:
    """Keep actual observations, including failed attempts."""

    def __init__(self, seconds=30):
        self.points = Observations(seconds)

    def add(self, stamp, snapshot):
        point = sample(snapshot) if snapshot else ((None, None, None), True)
        self.points.append((stamp, point))


def window(history, span):
    """Fixed wall-clock buckets. Show peaks, but hold only the last observation."""
    cadence = getattr(history, "seconds", 30)
    end = int(history[-1][0] // cadence)
    slots = {}
    for stamp, (values, partial) in history:
        age = end - int(stamp // cadence)
        if not 0 <= age < span:
            continue
        previous, marker, _ = slots.get(age, (values, "", values))
        peak = tuple(
            max((v for v in pair if v is not None), default=None)
            for pair in zip(previous, values)
        )
        if values[0] is None:
            marker = "!"
        elif partial and not marker:
            marker = "*"
        slots[age] = (peak, marker, values)
    result = []
    for age in range(max(slots), -1, -1):
        if age in slots:
            peak, marker, last = slots[age]
            result.append((peak, marker))
        else:
            result.append((last, "held" if last[0] is not None else ""))
    return result, cadence


def axis_label(age, cadence):
    if not age:
        return "last"
    return "−" + duration(age * cadence)


def demo(tick):
    now = time.time()
    jobs = []
    for i in range(5 + round(3 * math.sin(tick / 6))):
        start = now - 60 - (tick * 5 + i * 77) % 600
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
                start=start,
                steps=(
                    Step("Checkout", "success", start, start + 18),
                    Step("Test", "in_progress", start + 18),
                    Step("Upload", "queued"),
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
        dict(
            conclusion="failure",
            name="Web",
            run_number=42,
            head_branch="main",
            display_title="Update browser tests",
            updated_at=time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime(now - 724)),
        )
    ]
    return Snapshot(jobs, done, len(jobs), len(jobs), stamp=now)
