import json
import re
import subprocess
from concurrent.futures import ThreadPoolExecutor
from contextlib import contextmanager
from datetime import datetime
from threading import Event, Lock, local

from .models import Job, Snapshot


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
        if child.returncode:
            raise RuntimeError(
                (stderr.strip() or "command failed").splitlines()[-1][:180]
            )
        return stdout
    finally:
        if child.poll() is None:
            child.kill()
            child.communicate()
        with requests.lock:
            requests.children.discard(child)


def api(path):
    return json.loads(run("gh", "api", "--hostname", "github.com", path))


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

    def timestamp(key):
        value = job.get(key)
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
            (s["name"], s.get("conclusion") or s["status"])
            for s in job.get("steps") or []
        ),
    )


def collect(a):
    root = f"repos/{a.repo}/actions/runs"
    active = {}
    notes = []
    jobs = {}
    with ThreadPoolExecutor(4) as workers:
        lists = {
            status: workers.submit(pages, root + "?status=" + status, "workflow_runs")
            for status in ("in_progress", "queued", "waiting", "pending")
        }
        recent = workers.submit(api, root + "?per_page=30&status=completed")
        missing = []
        for status, task in lists.items():
            try:
                runs, partial = task.result()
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
        except Exception:
            done = []
            notes.append("Recent outcomes unavailable")
        fetched = 0
        if len(active) > 60:
            notes.append("Showing 60 active runs")
        tasks = [
            (r, workers.submit(pages, f"{root}/{r['id']}/jobs", "jobs"))
            for r in list(active.values())[:60]
        ]
        for workflow, task in tasks:
            try:
                rows, partial = task.result()
                fetched += 1
                if partial:
                    notes.append("Incomplete job list")
                for j in rows:
                    if j["status"] != "completed":
                        jobs[j["id"]] = job_info(workflow, j)
            except Exception as exc:
                notes.append(str(exc))
    if active and not fetched:
        raise RuntimeError(notes[-1])
    return Snapshot(
        list(jobs.values()), done, len(active), fetched, list(dict.fromkeys(notes))
    )
