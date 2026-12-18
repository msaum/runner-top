import json
import re
import subprocess
import time
from concurrent.futures import ThreadPoolExecutor
from contextlib import contextmanager
from datetime import datetime
from email.parser import Parser
from threading import Event, Lock, local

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
        yield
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

    @contextmanager
    def workers(self):
        # Wait for requests already in flight before choosing the longest delay.
        try:
            with ThreadPoolExecutor(4, initializer=self.attach) as pool:
                yield pool
        except GitHubCooldown:
            self.check()
            raise

    def attach(self):
        _worker.guard = self

    def check(self):
        with self.lock:
            if self.error:
                raise GitHubCooldown(self.error.status, self.error.delay)

    def pause(self, error):
        with self.lock:
            if self.error is None or self.error.delay < error.delay:
                self.error = error


def run(*args):
    requests = getattr(_worker, "requests", _dashboard)
    with requests.lock:
        if requests.stop.is_set():
            raise RuntimeError("GitHub request cancelled")
        child = subprocess.Popen(
            args, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True
        )
        requests.children.add(child)
    try:
        stdout, stderr = child.communicate(timeout=15)
        return parse_response(stdout, stderr, child.returncode)
    finally:
        if child.poll() is None:
            child.kill()
            child.communicate()
        with requests.lock:
            requests.children.discard(child)


def api(path):
    guard = getattr(_worker, "guard", None)
    if guard:
        guard.check()
    try:
        return json.loads(
            run("gh", "api", "--include", "--hostname", "github.com", path)
        )
    except GitHubCooldown as exc:
        if guard:
            guard.pause(exc)
        raise


def repo_page(page):
    repos = api(f"user/repos?sort=pushed&direction=desc&per_page=100&page={page}")
    return [r for r in repos if not r.get("archived") and not r.get("disabled")], len(
        repos
    ) == 100


def discover_repo():
    """Pick the most recently pushed accessible repo with an active workflow."""
    page = 1
    while True:
        repos, more = repo_page(page)
        for repo in repos:
            name = repo["full_name"]
            try:
                number = 1
                while True:
                    result = api(
                        f"repos/{name}/actions/workflows?per_page=100&page={number}"
                    )
                    if any(w["state"] == "active" for w in result["workflows"]):
                        return name
                    if number * 100 >= result["total_count"]:
                        break
                    number += 1
            except GitHubCooldown:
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


def pages(path, key):
    result = []
    for page in range(1, 11):
        data = api(f"{path}{'&' if '?' in path else '?'}per_page=100&page={page}")
        result.extend(data[key])
        if len(result) >= data["total_count"]:
            return result, False
        if len(data[key]) < 100:
            break
    return result, True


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
        recent = workers.submit(api, root + "?per_page=30&status=completed")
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
            active.update((r["id"], r) for r in runs)
        if len(missing) == len(lists):
            raise RuntimeError("All run lists unavailable • " + missing[0])
        if missing:
            notes.insert(0, "Missing " + " • ".join(missing))
        try:
            done = recent.result()["workflow_runs"]
        except GitHubCooldown:
            raise
        except Exception:
            done = []
            notes.append("Recent outcomes unavailable")
        fetched = 0
        if len(active) > 60:
            notes.append("Showing 60 active runs")
        tasks = []
        for workflow in list(active.values())[:60]:
            guard.check()
            key = (
                a.repo,
                workflow["id"],
                workflow.get("updated_at"),
                workflow.get("status"),
                workflow.get("run_attempt"),
            )
            cached = cache.get(key)
            if cached and time.monotonic() - cached[0] < 75:
                fresh[key] = cached
                reused += 1
                jobs.update(cached[1])
                fetched += 1
                continue
            task = workers.submit(pages, f"{root}/{workflow['id']}/jobs", "jobs")
            tasks.append((workflow, key, task))
        for workflow, key, task in tasks:
            try:
                rows, partial = task.result()
                parsed = {
                    j["id"]: job_info(workflow, j)
                    for j in rows
                    if j["status"] != "completed"
                }
                fetched += 1
                jobs.update(parsed)
                if partial:
                    notes.append("Incomplete job list")
                elif key[2]:
                    fresh[key] = (time.monotonic(), parsed)
            except GitHubCooldown:
                raise
            except Exception as exc:
                notes.append(str(exc))
    # Evict runs that left the active list, and never renew an entry on cache hits.
    a.job_cache = fresh
    if active and not fetched:
        raise RuntimeError(notes[-1])
    return Snapshot(
        list(jobs.values()),
        done,
        len(active),
        fetched,
        list(dict.fromkeys(notes)),
        cached_runs=reused,
    )
