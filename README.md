# runner-top

Watch GitHub Actions jobs for one repository. Requires Python 3.10+, Rich and the GitHub CLI. Optional pixel charts require Pillow 9.1+ and DejaVu Sans Mono.

```sh
gh auth login --hostname github.com
gh auth status
runner-top
runner-top -R OWNER/REPO
```

The dashboard uses the active GitHub CLI credentials through read-only `gh api` calls to github.com. For narrowly scoped access use a fine-grained token with Actions read permission on the selected repository via GH_TOKEN. No organization administration or cloud credentials are needed. The program does not save tokens.

With no repository specified, runner-top checks accessible repositories in descending order of last push and selects the first non-archived, enabled repository with an active Actions workflow. The workflow can be idle. Use `-R OWNER/REPO` to skip discovery. No selection is saved.

## Installation

From the checkout, install dependencies and link the command from a directory on your PATH.

```sh
python3 -m venv .venv
.venv/bin/python -m pip install -r requirements.txt
mkdir -p ~/.local/bin
ln -s "$PWD/runner-top" ~/.local/bin/runner-top
runner-top --demo
```

![Synthetic job history](preview.png)

## Usage

* Run `runner-top --demo` for offline data, `--once` for a text snapshot, or `--png charts.png` to export charts.
* Kitty graphics are detected automatically. Use `--kitty` to force graphics or `--text` for terminal charts.
* Scroll with arrows or j/k, refresh with r, quit with q. A running GitHub request may take time to finish.
* Charts show running jobs, queued jobs and longest active runtime in minutes. Rows show elapsed runtime, assigned runner, PR or branch, workflow and job. Grouping uses the GitHub runner group when available and requested labels otherwise. Waiting and pending jobs are shown separately from the queue.
* Results include all runner types in the repository. GitHub cannot establish the physical host, cloud placement, idle inventory or resource usage from these endpoints.
* Charts sample the latest snapshot every five seconds. GitHub polls start at least 30 seconds after the previous poll completes, increasing to four seconds per active workflow run when busy. The dashboard fetches up to 60 active runs and 1,000 jobs per run. Yellow indicates partial or unavailable data. Short jobs between polls may be missed. The results summary covers up to 30 recently completed workflow runs.
