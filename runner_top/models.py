import time
from dataclasses import dataclass, field


@dataclass(frozen=True)
class Step:
    name: str
    status: str
    start: float | None = None
    end: float | None = None

    def elapsed(self, stamp):
        end = stamp if self.status == "in_progress" else self.end
        if (
            self.start is None
            or end is None
            or self.status in ("queued", "pending", "skipped")
        ):
            return None
        return max(0, int(end - self.start))


@dataclass
class Job:
    id: int
    state: str
    workflow: str
    name: str
    ref: str
    labels: tuple[str, ...] = ()
    runner: str = ""
    runner_id: int | None = None
    group: str = ""
    group_id: int | None = None
    created: float | None = None
    start: float | None = None
    url: str = ""
    steps: tuple[Step, ...] = ()

    @property
    def target(self):
        return ", ".join(sorted(self.labels, key=str.lower)) or "No labels"

    def age(self, at):
        since = self.start if self.state == "in_progress" else self.created
        return max(0, int(at - since)) if since is not None else None


@dataclass
class Snapshot:
    jobs: list[Job] = field(default_factory=list)
    done: list[dict] = field(default_factory=list)
    runs: int = 0
    fetched: int = 0
    notes: list[str] = field(default_factory=list)
    stamp: float = field(default_factory=time.time)
    cached_runs: int = 0
