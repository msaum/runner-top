"""Offline polling and rendering benchmark. Run with python3 -m benchmarks.poll."""

import argparse
import time
import tracemalloc
from threading import Lock
from types import SimpleNamespace
from unittest.mock import patch

from runner_top.dashboard import View, render
from runner_top.github import collect
from runner_top.limits import MAX_JOBS, MAX_STEPS


def benchmark(runs, steps):
    requests = 0
    lock = Lock()

    def api(path):
        nonlocal requests
        if "/jobs?" not in path:
            active = range(runs) if "status=in_progress" in path else ()
            items = [
                dict(id=i, name="CI", head_branch="main", updated_at="now")
                for i in active
            ]
            return dict(workflow_runs=items, total_count=len(items))
        with lock:
            requests += 1
        start = (
            int(path.split("/")[-2]) * 1000 + (int(path.split("page=")[-1]) - 1) * 100
        )
        return dict(
            total_count=1000,
            jobs=[
                dict(
                    id=i,
                    status="in_progress",
                    name=f"Test {i}",
                    labels=["linux"],
                    steps=[
                        dict(name=f"Step {j}", status="success") for j in range(steps)
                    ],
                )
                for i in range(start, start + 100)
            ],
        )

    args = SimpleNamespace(
        repo="example/project", once=False, demo=True, graphics=None, png=None
    )
    tracemalloc.start()
    start = time.perf_counter()
    with patch("runner_top.github.api", api):
        snapshot = collect(args)
    collected = time.perf_counter()
    render(args, View(), snapshot, [], 80, 24)
    rendered = time.perf_counter()
    peak = tracemalloc.get_traced_memory()[1]
    tracemalloc.stop()
    retained = len(snapshot.jobs)
    step_count = sum(len(j.steps) for j in snapshot.jobs)
    assert retained <= MAX_JOBS and step_count <= MAX_STEPS
    if runs * 1000 > MAX_JOBS or runs * 1000 * steps > MAX_STEPS:
        assert snapshot.notes
    print(
        f"{runs * 1000:,} offered, {requests} job pages, {retained:,} retained, {step_count:,} steps"
    )
    print(
        f"Collect {collected - start:.3f}s, build panel {rendered - collected:.3f}s, peak Python allocations {peak / 1024**2:.1f} MiB"
    )
    print(", ".join(snapshot.notes) or "Complete")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--runs", type=int, choices=range(1, 61), default=60)
    parser.add_argument("--steps", type=int, choices=range(101), default=10)
    args = parser.parse_args()
    benchmark(args.runs, args.steps)
