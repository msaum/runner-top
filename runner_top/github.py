import json
import re
import subprocess
from concurrent.futures import ThreadPoolExecutor
from contextlib import contextmanager
from datetime import datetime
from threading import Lock

from .models import Job, Snapshot

# The CLI has one active UI. Cancel only gh children owned by this process.
_lock = Lock()
_children = set()
_stopping = False


@contextmanager
def request_session():
    global _stopping
    with _lock:
        _stopping = False
    try:
        yield
    finally:
        with _lock:
            _stopping = True
            for child in _children:
                child.kill()


def run(*args):
    with _lock:
        if _stopping:
            raise RuntimeError("GitHub request cancelled")
        child = subprocess.Popen(
            args, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True
        )
        _children.add(child)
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
        with _lock:
            _children.discard(child)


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
        lists = [
            workers.submit(pages, root + "?status=" + s, "workflow_runs")
            for s in ("in_progress", "queued", "waiting", "pending")
        ]
        recent = workers.submit(api, root + "?per_page=30&status=completed")
        for task in lists:
            runs, partial = task.result()
            if partial:
                notes.append("Incomplete run list")
            active.update((r["id"], r) for r in runs)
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
