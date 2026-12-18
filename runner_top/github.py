import json
import re
import subprocess
import time
from collections import deque
from concurrent.futures import FIRST_COMPLETED, ThreadPoolExecutor, wait
from contextlib import contextmanager
from datetime import datetime
from email.parser import Parser
from threading import Event, Lock, local

from .limits import WORKERS, DiscoveryBudget, LimitReached, PollBudget, read_output
from .models import Job, Snapshot, Step


class RequestGroup:
    """Own the gh children for one dashboard or picker lifetime."""

    def __init__(self):
        self.lock = Lock()
        self.children = set()
        self.stop = Event()

    def cancel(self):
        with self.lock:
            self.stop.set()
            for child in self.children:
                child.kill()


# Nested dashboard executor threads share a group. The picker can outlive
# its UI briefly, so its worker must never join or cancel the dashboard group.
_dashboard = RequestGroup()
_worker = local()


@contextmanager
def request_session(group=None):
    requests = group or _dashboard
    if group is None:
        requests.stop.clear()
    else:
        _worker.requests = requests
    try:
        yield requests
    finally:
        requests.cancel()
        if group is not None:
            del _worker.requests


class GitHubCooldown(RuntimeError):
    def __init__(self, status, delay):
        self.status = status
        self.delay = delay
        super().__init__(f"GitHub HTTP {status} • retry after {delay}s")


def parse_response(stdout, stderr, code):
    headers, _, body = stdout.replace("\r\n", "\n").partition("\n\n")
    match = re.match(r"HTTP/[^ ]+ ([1-5][0-9]{2})\b", headers)
    if match and match[1] in ("403", "429"):
        fields = Parser().parsestr(headers.partition("\n")[2])
        retry = fields.get("Retry-After", "").strip()
        reset = fields.get("X-RateLimit-Reset", "").strip()
        remaining = fields.get("X-RateLimit-Remaining", "").strip()
        if (
            match[1] == "403"
            and not getattr(_worker, "guard", None)
            and not retry
            and remaining != "0"
            and "rate limit" not in stderr.lower()
        ):
            raise RuntimeError("HTTP 403: GitHub access denied")
        delay = 60
        if retry.isdecimal():
            delay = max(1, int(retry))
        elif reset.isdecimal() and remaining in ("", "0"):
            delay = max(1, int(reset) - int(time.time()))
        raise GitHubCooldown(match[1], delay)
    if code:
        # gh diagnostics can include credentials, headers or private URLs.
        # Keep only a numeric status and locally defined recovery guidance.
        status_match = match or re.search(r"\bHTTP ([1-5][0-9]{2})\b", stderr)
        status = status_match[1] if status_match else ""
        reason = {
            "401": "Authentication failed. Check gh auth status.",
            "403": "GitHub access denied",
            "404": "Not found. Check the repository and access permissions.",
        }.get(status, "GitHub request failed")
        if "rate limit" in stderr.lower():
            reason = "GitHub rate limit reached"
        elif not status:
            reason = "GitHub request failed. Check connectivity and gh auth status."
        raise RuntimeError(f"HTTP {status}: {reason}" if status else reason)
    return body if match else stdout


class PollGuard:
    """Share one cooldown across this poll's workers, including paginated calls."""

    def __init__(self):
        self.lock = Lock()
        self.error = None
        self.budget = PollBudget()

    @contextmanager
    def workers(self):
        # Wait for requests already in flight before choosing the longest delay.
        try:
            with ThreadPoolExecutor(WORKERS, initializer=self.attach) as pool:
                yield pool
        except GitHubCooldown:
            self.check()
            raise

    def attach(self):
        _worker.guard = self
        _worker.transfer = 0

    def check(self):
        with self.lock:
            if self.error:
                raise GitHubCooldown(self.error.status, self.error.delay)

    def pause(self, error):
        with self.lock:
            if self.error is None or self.error.delay < error.delay:
                self.error = error


def run(*args, discovery=None):
    requests = getattr(_worker, "requests", _dashboard)
    with requests.lock:
        if requests.stop.is_set():
            raise RuntimeError("GitHub request cancelled")
        child = subprocess.Popen(args, stdout=subprocess.PIPE, stderr=subprocess.PIPE)
        requests.children.add(child)
    try:
        guard = getattr(_worker, "guard", None)
        try:
            timeout = (
                min(15, max(0, discovery.deadline - time.monotonic()))
                if discovery
                else 15
            )
            stdout, stderr = read_output(
                child, guard.budget if guard else discovery, timeout
            )
        except subprocess.TimeoutExpired:
            if discovery:
                discovery.stop("GitHub request timed out")
            raise
        if guard:
            _worker.transfer += len(stdout) + len(stderr)
        return parse_response(
            stdout.decode(), stderr.decode(errors="replace"), child.returncode
        )
    finally:
        if child.poll() is None:
            child.kill()
        child.wait()
        child.stdout.close()
        child.stderr.close()
        with requests.lock:
            requests.children.discard(child)


def api(path, *, discovery=None):
    guard = getattr(_worker, "guard", None)
    if guard:
        guard.check()
        if not guard.budget.can_request():
            raise LimitReached(guard.budget.reason)
    try:
        command = ("gh", "api", "--include", "--hostname", "github.com", path)
        if discovery:
            response = run(*command, discovery=discovery)
            discovery.check()
            return json.loads(response)
        return json.loads(run(*command))
    except GitHubCooldown as exc:
        if guard:
            guard.pause(exc)
        raise


def repo_page(page, budget):
    if page > 50:
        budget.stop("repository limit reached")
    budget.begin()
    repos = api(
        f"user/repos?sort=pushed&direction=desc&per_page=100&page={page}",
        discovery=budget,
    )
    if len(repos) > 100:
        budget.stop("unexpected repository page size")
    return [r for r in repos if not r.get("archived") and not r.get("disabled")], len(
        repos
    ) == 100


def discover_repo():
    """Pick the most recently pushed accessible repo with an active workflow."""
    budget = DiscoveryBudget()
    page = 1
    while True:
        repos, more = repo_page(page, budget)
        for repo in repos:
            name = repo["full_name"]
            try:
                for number in range(1, 11):
                    if budget.workflows >= 5000:
                        budget.stop("workflow limit reached")
                    budget.begin()
                    result = api(
                        f"repos/{name}/actions/workflows?per_page=100&page={number}",
                        discovery=budget,
                    )
                    rows = result["workflows"]
                    budget.workflows += len(rows)
                    if len(rows) > 100 or budget.workflows > 5000:
                        budget.stop("workflow limit reached")
                    if any(w["state"] == "active" for w in rows):
                        return name
                    if len(rows) < 100 or number * 100 >= result["total_count"]:
                        break
                else:
                    budget.stop("workflow page limit reached")
            except (GitHubCooldown, LimitReached):
                raise
            except RuntimeError as error:
                if "rate limit" in str(error).lower() or not re.search(
                    r"HTTP (403|404)", str(error)
                ):
                    raise
        if not more:
            raise RuntimeError(
                "No accessible active workflows found. Check gh auth status or pass -R OWNER/REPO."
            )
        page += 1


def page_stream(path, key):
    """Yield one page at a time with a flag for a truncated final page."""
    count = 0
    for page in range(1, 11):
        data = api(f"{path}{'&' if '?' in path else '?'}per_page=100&page={page}")
        rows = data[key]
        count += len(rows)
        more = count < data["total_count"]
        truncated = more and (len(rows) < 100 or page == 10)
        yield rows, truncated
        if truncated or not more:
            break
        del data, rows


def pages(path, key):
    """Keep only workflow fields needed for run selection, caching and display."""
    result = []
    fields = (
        "id",
        "name",
        "status",
        "updated_at",
        "run_attempt",
        "head_branch",
        "head_sha",
    )
    for rows, partial in page_stream(path, key):
        for row in rows:
            run = {field: row.get(field) for field in fields}
            if row.get("pull_requests"):
                run["pull_requests"] = [{"number": row["pull_requests"][0]["number"]}]
            result.append(run)
        del rows
    return result, partial


def recent_runs(root):
    fields = (
        "id",
        "name",
        "updated_at",
        "conclusion",
        "run_number",
        "head_branch",
        "display_title",
        "html_url",
    )
    data = api(root + "?per_page=30&status=completed")
    return [
        {key: run[key] for key in fields if key in run}
        for run in data["workflow_runs"][:30]
    ]


def job_info(workflow, job):
    pr = workflow.get("pull_requests") or []
    ref = (
        f"PR #{pr[0]['number']}"
        if pr
        else workflow.get("head_branch") or workflow["head_sha"][:8]
    )
    merge = re.match(r"gh-readonly-queue/.+/pr-(\d+)-", ref)
    if merge:
        ref = f"PR #{merge[1]}"

    def timestamp(key, source=job):
        value = source.get(key)
        return (
            datetime.fromisoformat(value.replace("Z", "+00:00")).timestamp()
            if value
            else None
        )

    return Job(
        id=job["id"],
        state=job["status"],
        workflow=workflow["name"] or "Workflow",
        name=job["name"],
        ref=ref,
        labels=tuple(job.get("labels") or []),
        runner=job.get("runner_name") or "",
        runner_id=job.get("runner_id"),
        group=job.get("runner_group_name") or "",
        group_id=job.get("runner_group_id"),
        created=timestamp("created_at"),
        start=timestamp("started_at"),
        url=job.get("html_url", ""),
        steps=tuple(
            Step(
                s["name"],
                s.get("conclusion") or s["status"],
                timestamp("started_at", s),
                timestamp("completed_at", s),
            )
            for s in job.get("steps") or []
        ),
    )


def load_jobs(root, workflow, cached, budget):
    """Project pages immediately. Never cache a truncated or interrupted run."""
    parsed = {}
    _worker.transfer = 0
    try:
        if cached:
            _, entries, size = cached
            budget.charge(size)
            for job in entries.values():
                budget.charge(jobs=1, steps=len(job.steps))
                parsed[job.id] = job
            return parsed, None, cached

        path = f"{root}/{workflow['id']}/jobs"
        for rows, partial in page_stream(path, "jobs"):
            for row in rows:
                if row["status"] == "completed":
                    continue
                budget.charge(jobs=1, steps=len(row.get("steps") or ()))
                parsed[row["id"]] = job_info(workflow, row)
            del rows
        if partial:
            return parsed, "Incomplete job list", None
        return parsed, None, (time.monotonic(), parsed, _worker.transfer)
    except LimitReached as exc:
        return parsed, str(exc), None


def job_results(workers, guard, root, repo, active, cache):
    """Keep at most one workflow per worker outstanding, in status priority order."""
    pending = {}
    runs = deque(list(active.values())[:60])
    priority = None
    while True:
        guard.check()
        while runs and len(pending) < WORKERS:
            # A slow running workflow must not lose its budget to a queued run.
            if pending and runs[0][0] != priority:
                break
            if not guard.budget.can_request():
                break
            priority, workflow = runs.popleft()
            key = (
                repo,
                workflow["id"],
                workflow.get("updated_at"),
                workflow.get("status"),
                workflow.get("run_attempt"),
            )
            cached = cache.get(key)
            if cached and time.monotonic() - cached[0] >= 75:
                cached = None
            future = workers.submit(load_jobs, root, workflow, cached, guard.budget)
            pending[future] = (key, bool(cached))
        if not pending:
            return
        ready, _ = wait(pending, return_when=FIRST_COMPLETED)
        for future in ready:
            key, reused = pending.pop(future)
            yield key, reused, future


def collect(a, force=False):
    root = f"repos/{a.repo}/actions/runs"
    active = {}
    notes = []
    jobs = {}
    guard = PollGuard()
    cache = {} if force else getattr(a, "job_cache", {})
    fresh = {}
    reused = 0
    with guard.workers() as workers:
        lists = {
            status: workers.submit(pages, root + "?status=" + status, "workflow_runs")
            for status in ("in_progress", "queued", "waiting", "pending")
        }
        recent = workers.submit(recent_runs, root)
        missing = []
        for status, task in lists.items():
            try:
                runs, partial = task.result()
            except GitHubCooldown:
                raise
            except (
                RuntimeError,
                OSError,
                subprocess.TimeoutExpired,
                ValueError,
                KeyError,
            ) as exc:
                reason = (
                    "timed out"
                    if isinstance(exc, subprocess.TimeoutExpired)
                    else str(exc)
                )
                missing.append(f"{status}: {reason}")
                continue
            if partial:
                notes.append(f"Incomplete {status} run list")
            for workflow in runs:
                active.setdefault(workflow["id"], (status, workflow))
        if len(missing) == len(lists):
            raise RuntimeError("All run lists unavailable • " + missing[0])
        if missing:
            notes.insert(0, "Missing " + " • ".join(missing))
        try:
            done = recent.result()
        except GitHubCooldown:
            raise
        except LimitReached as exc:
            done = []
            notes.append(str(exc))
        except Exception:
            done = []
            notes.append("Recent outcomes unavailable")
        fetched = 0
        truncated = False
        if len(active) > 60:
            notes.append("Showing 60 active runs")
        for key, reused_run, task in job_results(
            workers, guard, root, a.repo, active, cache
        ):
            try:
                parsed, warning, entry = task.result()
            except GitHubCooldown:
                raise
            except Exception as exc:
                notes.append(str(exc))
                continue
            jobs.update(parsed)
            if warning:
                truncated = True
                notes.append(warning)
            else:
                fetched += 1
                reused += int(reused_run)
                if key[2]:
                    fresh[key] = entry
        if guard.budget.reason:
            notes.insert(0, guard.budget.reason)
    # Evict runs that left the active list, and never renew an entry on cache hits.
    a.job_cache = fresh
    if active and not fetched and not truncated and not guard.budget.reason:
        raise RuntimeError(notes[-1])
    return Snapshot(
        list(jobs.values()),
        done,
        len(active),
        fetched,
        list(dict.fromkeys(notes)),
        cached_runs=reused,
    )
