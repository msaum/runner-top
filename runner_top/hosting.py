import re


def hosting(job):
    labels = {s.lower() for s in job.labels}
    if "self-hosted" in labels:
        return "self-hosted label"
    if job.group.lower() == "github actions" or (
        not job.group
        and any(
            re.fullmatch(r"(ubuntu|windows|macos)-(latest|[0-9.]+)(-arm)?", s)
            for s in labels
        )
    ):
        return "GitHub-hosted?"
    return "unknown"
