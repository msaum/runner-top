# runner-top

Watch GitHub Actions jobs for one repository. Requires Python 3.10+, Rich and the GitHub CLI. Optional pixel charts require Pillow 9.1+ and DejaVu Sans Mono.

```sh
gh auth login --hostname github.com
gh auth status
runner-top
runner-top -R OWNER/REPO
```

The dashboard uses the active GitHub CLI credentials through read-only `gh api` calls to github.com. For narrowly scoped access use a fine-grained token with Actions read permission on the selected repository via GH_TOKEN. No organization administration or cloud credentials are needed. The program does not save tokens.

Run `runner-top` to choose a repository. Type any part of the owner or repository name to filter, use ↑/↓ to select and press Enter to monitor. Page Up, Page Down, Home and End move through the results. Ctrl-U clears the search and Esc cancels. Enter and Esc work even while more results are loading. The list loads progressively, most recently pushed first. It includes accessible repositories that are neither archived nor disabled, even if they have no workflows. Push dates describe repository activity, not current CI activity.

Use `-R OWNER/REPO` to skip the picker. For `--once`, `--png` and noninteractive output without `-R`, the first repository with an enabled workflow is selected automatically. No selection is saved. Demo mode stays offline.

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

| Key | Action |
| --- | --- |
| ↑ / ↓ or j / k | Select a job or scroll through details |
| Enter | Inspect the selected job, its assignment, steps and GitHub link |
| o | Open the selected job in your browser |
| g | Group by requested labels, assigned group or workflow |
| s | Sort by age, state or name within each group |
| f | Filter the list as you type. Enter applies, Ctrl-U clears, and Esc cancels edits |
| c | Cycle compact, full and hidden charts |
| x | Inspect recent failed workflows. Use o to open one |
| PgUp / PgDn | Move through jobs or details |
| Esc | Close the current view, then clear the filter |
| ? | Show controls |
| r / q | Refresh / quit |

## Reading the dashboard

Press `f` to search across workflow, job, branch or PR, runner, requested labels, group, status and hosting hints. Every word must match, in any order. For example, `running linux` finds running jobs associated with Linux, and `queued build` narrows the queue to build-related jobs.

Press Enter to see the selected job’s steps. Completed steps show elapsed time between start and completion. Running steps show elapsed time at the last poll. A dash means timing is unavailable or the step has not run.

The top two lines describe the entire repository, even while filtering. The first line shows failures among up to 30 recently completed workflow runs, queued jobs, oldest queued age and running jobs. The longest runtime appears when space permits. Check the second line for freshness and active run coverage. Failure counts include timeouts and startup failures. Waiting and pending jobs stay separate from queued jobs.

The charts share a time axis ending at the latest poll. Each column covers a fixed 30 seconds in live mode or five seconds in the demo. Charts plot the highest observed value per interval. Labels show the most recent reading. In compact mode, ↑ marks the peak for the visible window when space permits. Long durations may be abbreviated to hours and minutes. Between polls, muted marks repeat the last reading. A failed poll breaks the trend even if a retry succeeds in the same interval. A dash at the baseline means zero, a dot means missing, ! marks a failed poll and * marks a partial result. The orange chart shows the oldest queued job age. Job age uses the start time for running jobs and creation time otherwise. Queued age may include time spent waiting on dependencies. Times use M:SS or H:MM:SS as of the last successful poll.

Automatic mode hides charts below 20 rows, uses compact charts below 30 rows and keeps larger charts near one third of the screen. Narrow screens prioritize workflow names. Press Enter for the runner and current step. If a job disappears during inspection, its last details stay available until you exit.

The initial grouping uses requested labels. Each group shows its own queued count, oldest queued job age and running count in aligned columns. In a narrow window, Q and run abbreviate queued and running. The counts in the group headers reflect the filter. Repository totals remain unfiltered.

Press `x` to inspect failures by outcome, time since the last workflow update, run number, workflow, branch and title. Ages are relative to the latest snapshot. The selected failure follows the run ID when a new failure arrives. Press `o` to open it in GitHub or Esc to return. The list settings `g`, `s` and `c` are inactive in help, details and failures views.

The selection follows the job ID across refreshes. If the job leaves the list, the cursor stays at the same position or the last available row. Open details to compare them with the assigned runner and group. A self-hosted label describes a request. A question mark indicates a hosting guess based on a conventional label or group name. Custom groups can be ambiguous. The dashboard cannot reliably identify the physical host, cloud provider, idle capacity or utilization. It never fetches logs.

Normal polling waits at least 30 seconds after each collection, increasing to four seconds per active run up to 240 seconds. To reduce API traffic, complete job lists can be reused for up to 75 seconds when a run’s update timestamp, attempt and status stay unchanged. The status line reports how many runs used cached data. Step and job states can lag during that interval. Press `r` to request fresh job lists. GitHub cooldowns also apply to manual refresh.

Up to 60 runs are sampled, prioritizing running workflows, with up to 1,000 jobs per run. Short jobs can be missed. When a status request fails, the dashboard flags the missing status and shows jobs from successful requests. If every status request fails, the dashboard preserves the last snapshot and marks it stale. Quitting cancels outstanding dashboard requests.

## Development

Run `python3 -m unittest discover` for the offline tests. Use a synthetic preview for documentation with `runner-top --demo --png preview.png`.

## License

[BSD 3-Clause](LICENSE).
