"""Per-command pipe limits and one shared budget per dashboard refresh."""

import os
import selectors
import subprocess
import time
from threading import Lock

RESPONSE_BYTES = 8 * 1024 * 1024
POLL_BYTES = 64 * 1024 * 1024
MAX_JOBS = 5000
MAX_STEPS = 50000
WORKERS = 4


class LimitReached(RuntimeError):
    pass


class PollBudget:
    def __init__(self):
        self.lock = Lock()
        self.bytes = self.jobs = self.steps = 0
        self.reason = ""

    def check(self):
        if self.reason:
            raise LimitReached(self.reason)

    def stop(self, reason):
        with self.lock:
            self.reason = self.reason or reason
            raise LimitReached(self.reason)

    def can_request(self):
        """Only mark an exact fit partial when more work remains."""
        with self.lock:
            if not self.reason:
                if self.bytes >= POLL_BYTES:
                    self.reason = "Poll byte limit reached"
                elif self.jobs >= MAX_JOBS:
                    self.reason = "Job limit reached"
                elif self.steps >= MAX_STEPS:
                    self.reason = "Step limit reached"
            return not self.reason

    def charge(self, size=0, *, jobs=0, steps=0):
        with self.lock:
            self.check()
            if self.bytes + size > POLL_BYTES:
                self.reason = "Poll byte limit reached"
            elif self.jobs + jobs > MAX_JOBS:
                self.reason = "Job limit reached"
            elif self.steps + steps > MAX_STEPS:
                self.reason = "Step limit reached"
            self.check()
            self.bytes += size
            self.jobs += jobs
            self.steps += steps


def read_output(child, budget, timeout=15):
    """Drain both pipes concurrently without ever buffering an unlimited response."""
    deadline = time.monotonic() + timeout
    stdout, stderr = bytearray(), bytearray()
    with selectors.DefaultSelector() as selector:
        selector.register(child.stdout, selectors.EVENT_READ, stdout)
        selector.register(child.stderr, selectors.EVENT_READ, stderr)
        while selector.get_map():
            if budget:
                budget.check()
            remaining = deadline - time.monotonic()
            if remaining <= 0:
                raise subprocess.TimeoutExpired(child.args, timeout)
            for key, _ in selector.select(min(remaining, 0.2)):
                space = RESPONSE_BYTES - len(stdout) - len(stderr)
                chunk = os.read(key.fd, min(65536, space + 1))
                if not chunk:
                    selector.unregister(key.fd)
                    continue
                if budget:
                    budget.charge(len(chunk))
                if len(chunk) > space:
                    if budget:
                        budget.stop("Response byte limit reached")
                    raise LimitReached("Response byte limit reached")
                key.data.extend(chunk)
    child.wait(timeout=max(0, deadline - time.monotonic()))
    return stdout, stderr


class DiscoveryBudget:
    """One serial budget shared by repository and workflow lookups on startup."""

    def __init__(self):
        self.deadline = time.monotonic() + 45
        self.requests = 0
        self.bytes = 0
        self.workflows = 0

    def stop(self, reason):
        raise LimitReached(f"Use -R OWNER/REPO. Discovery incomplete: {reason}")

    def check(self):
        if time.monotonic() >= self.deadline:
            self.stop("time limit reached")

    def begin(self):
        self.check()
        if self.requests >= 100 or self.bytes >= POLL_BYTES:
            self.stop("request or byte limit reached")
        self.requests += 1

    def charge(self, size):
        self.check()
        self.bytes += size
        if self.bytes > POLL_BYTES:
            self.stop("byte limit reached")
