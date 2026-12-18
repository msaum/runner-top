import math
import time
from collections import deque

from .models import Job, Snapshot

SERIES = (
    ("Running", "", "#35e3dc"),
    ("Queued", "", "#c79aff"),
    ("Oldest Q", "m", "#ff9167"),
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


class History:
    """Only poll results are observations. Empty five-second slots are gaps."""

    def __init__(self):
        self.points = deque(maxlen=720)
        self.tick = None

    def add(self, stamp, snapshot):
        tick = int(stamp // 5)
        point = sample(snapshot) if snapshot else ((None, None, None), True)
        if self.tick == tick:
            self.points[-1] = point
        else:
            if self.tick is not None:
                for _ in range(min(720, tick - self.tick - 1)):
                    self.points.append(((None, None, None), False))
            self.points.append(point)
        self.tick = tick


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
