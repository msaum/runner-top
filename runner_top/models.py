import time
from dataclasses import dataclass, field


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
    steps: tuple[tuple[str, str], ...] = ()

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
