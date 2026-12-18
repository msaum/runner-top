# runner-top

[![CI](https://github.com/msaum/runner-top/actions/workflows/ci.yml/badge.svg)](https://github.com/msaum/runner-top/actions/workflows/ci.yml) [![Release](https://img.shields.io/github/v/release/msaum/runner-top)](https://github.com/msaum/runner-top/releases/latest) [![License](https://img.shields.io/badge/license-BSD--3--Clause-blue)](LICENSE)

Watch running and queued GitHub Actions jobs for one repository. Try the offline demo before connecting GitHub.

## Installation

From the root of a Linux or macOS checkout, run the following commands for a first install in the default location. The `--install-uv` flag allows the script to download and run [Astral’s standalone installer](https://docs.astral.sh/uv/getting-started/installation/) with curl if uv is missing. If you manage uv yourself, use `./install.sh` instead.

```sh
./install.sh --install-uv
~/.local/bin/runner-top --demo
```

Press `q` to quit. The demo uses synthetic data and needs no GitHub credentials. The installer runs without sudo and leaves your shell configuration alone.

Interactive sessions name the current Herdr tab, hc terminal, tmux window or GNU Screen window `runner-top`. On exit, runner-top tries to restore the previous name or automatic naming. With Herdr Desktop open locally, runner-top uses `herdr-app` to rename the tab containing its hc terminal. It also clears the hc terminal title on exit so the shell can set it again. Ordinary terminals, redirected output, `--once` and `--png` are unaffected.

### What to expect

1. **Check for uv.** If you see “everything’s installed!” here, uv is ready. Keep the terminal open for the next two steps.
2. **Install runner-top.** [uv](https://docs.astral.sh/uv/concepts/tools/) sets up an isolated environment with Python 3.10 or newer, Rich and Pillow. The first download can take several minutes. Interactive terminals show uv’s progress.
3. **Verify the command.** The installer runs `--help` and renders a temporary PNG with the bundled font. It deletes the preview and prints the installed path on success. This check needs no GitHub access. If you use a custom uv tool directory, use the printed path for the demo.

The default command directory is [`~/.local/bin`](https://specifications.freedesktop.org/basedir/latest/). If `runner-top` is missing from your PATH or another copy comes first, follow the printed instructions for your shell. The installer checks the calling shell and falls back to `$SHELL`. It replaces a legacy symlink to this checkout’s launcher.

### Update or uninstall

Run `git pull --ff-only` and then `./install.sh` in the checkout to update the installed copy. It runs independently of the checkout. To remove it, run `uv tool uninstall runner-top`.

## Connect GitHub

See the [security policy](SECURITY.md) for access guidance and how to report a vulnerability.

Install the [GitHub CLI](https://cli.github.com/) for live monitoring. If you are already signed in, skip the login command.

```sh
gh auth login --hostname github.com
gh auth status
runner-top
```

The dashboard uses the active GitHub CLI credentials through read-only `gh api` calls to github.com. For narrowly scoped access use a fine-grained token with Actions read permission on the selected repository via GH_TOKEN. No organization administration or cloud credentials are needed. The program does not save tokens.

Run `runner-top` to choose a repository. Type words from the owner or repository name in any order. Use ↑/↓, Page Up, Page Down, Home or End to select a match and Enter to monitor it. Esc clears the search first and closes the picker when the search is empty. Ctrl-U clears the search. Ctrl-D cancels immediately.

Repositories load in the background, most recently pushed first. The picker shows how many repositories have loaded, even when none match yet. A partial list means loading stopped early. You can select a loaded repository at any time. Long names keep their beginning and ending on narrow screens. The list includes accessible repositories that are neither archived nor disabled, even if they have no workflows. Push dates describe repository activity, not current CI activity.

Use `runner-top -R OWNER/REPO` to skip the picker. For `--once`, `--png` and noninteractive output without `-R`, the first repository with an enabled workflow is selected automatically. No selection is saved. Demo mode stays offline.

Discovery stops after 45 seconds, 100 requests, 64 MiB of responses or 5,000 repository records. Automatic workflow checks also stop at 5,000 workflows overall or 10 pages per repository. If the list is partial, choose a loaded repository or pass `-R OWNER/REPO` to bypass discovery.

![Synthetic job history](preview.png)

## Usage

Press **R** to switch repositories while monitoring. Polling pauses while the picker is open. Cancel with Ctrl-D or press Esc with an empty search to keep your current view. Choosing a different repository clears the history, filter, selection and cached jobs. Switching is unavailable in the offline demo and during a GitHub cooldown.

Queued jobs are flagged at 10 minutes by default. Set a whole number of minutes with `--warn-after 5`, or use `--warn-after 0` to disable warnings. Try `runner-top --demo --warn-after 1` to see an example. Look for `queued!` in the job list and `!oldest` (or `!age`) in the headline. Press `?` for the threshold, count and list of flagged jobs across the repository, including jobs hidden by the filter. Warnings use known creation times at the last successful poll. Time spent waiting for dependencies can count toward the threshold.

* Run `runner-top --version` to check the installed version.
* Run `runner-top --demo` for offline data, `--once` for a text snapshot, or `--png charts.png` to export charts. The export writes a private file (mode `0600`) and atomically replaces the destination entry, including an existing symlink. Choose a trusted directory.
* Kitty graphics are detected automatically. Kitty charts and PNG exports use a bundled font on macOS and Linux. Use `--kitty` to force graphics or `--text` for terminal charts.

| Key | Action |
| --- | --- |
| ↑ / ↓ or j / k | Select a job or scroll through details |
| Enter | Inspect the selected job, its assignment, steps and GitHub link |
| o | Open the selected job in your browser |
| g | Group by requested labels, assigned group or workflow |
| s | Sort by age, state or name. Age also puts the oldest group first. |
| f | Filter the list as you type. Enter applies, Ctrl-U clears, and Esc cancels edits |
| c | Cycle compact, full and hidden charts |
| x | List recent failures. Enter shows run details. Use o to open on GitHub |
| PgUp / PgDn | Move through jobs or details |
| Esc | Close the current view, then clear the filter |
| ? | Show controls |
| R | Switch repositories |
| r / q | Refresh / quit |

## Reading the dashboard

Press `f` to search across workflow, job, branch or PR, runner, requested labels, group, status and hosting hints. Every word must match, in any order. For example, `running linux` finds running jobs associated with Linux, and `queued build` narrows the queue to build-related jobs.

Long job names keep their ending so you can distinguish matrix jobs. Press Enter to see the full name and steps. The status line shows the job runtime alongside the active step and its elapsed time. Completed steps show elapsed time between start and completion. Running steps show elapsed time at the last poll. A dash means timing is unavailable or the step has not run.

The top two lines describe the entire repository, even while filtering. The first line shows failures among up to 30 recently completed workflow runs, queued jobs, oldest queued age and running jobs. The longest runtime appears when space permits. If only some timestamps are available, ≥ marks the longest known age in the headline and group headers. A dash means no age is available. The chart leaves the oldest age missing when it cannot establish an exact value. Check the second line for freshness and active run coverage. The failure fraction counts failures, timeouts and startup failures against those outcomes plus successes. Cancelled, skipped and other outcomes are excluded. A dash means no run in the sample had a counted outcome. Waiting and pending jobs stay separate from queued jobs.

The charts share a time axis ending at the latest poll. Each column covers a fixed 30 seconds in live mode or five seconds in the demo. Charts plot the highest observed value per interval. Labels show the most recent reading. In compact mode, ↑ marks the peak for the visible window when space permits. Long durations may be abbreviated to hours and minutes. Between polls, muted marks repeat the last reading. A failed poll breaks the trend even if a retry succeeds in the same interval. A dash at the baseline means zero, a dot means missing, ! marks a failed poll and * marks a partial result. The orange chart shows the oldest queued job age. Job age uses the start time for running jobs and creation time otherwise. Queued age may include time spent waiting on dependencies. Times use M:SS or H:MM:SS as of the last successful poll.

Automatic mode hides charts below 20 rows, uses compact charts below 30 rows and keeps larger charts near one third of the screen. Narrow screens prioritize workflow names. Press Enter for the runner and current step. If a job disappears during inspection, its last details stay available until you exit.

The initial grouping uses requested labels. Age sorting puts the group with the oldest matching job first. Ties use the group name, and groups with no known ages come last. State and name sorting list groups alphabetically. Each group shows its own queued count, oldest queued job age and running count in aligned columns. In a narrow window, Q and run abbreviate queued and running. The counts in the group headers reflect the filter. Repository totals remain unfiltered.

Press `x` to inspect failures by outcome, time since the last workflow update, run number, workflow, branch and title. Ages are relative to the latest snapshot. The selected run’s workflow, branch and title appear above the table when space permits. Narrow tables prioritize the workflow name. Press `Enter` for scrollable details, including the update timestamp and GitHub link. Press `o` to open the run on GitHub. `Esc` returns to the list, where the selection follows the run ID as new failures arrive. The list settings `g`, `s` and `c` are inactive in help, details and failures views.

The selection follows the job ID across refreshes. If the job leaves the list, the cursor stays at the same position or the last available row. Open details to compare them with the assigned runner and group. A self-hosted label describes a request. A question mark indicates a hosting guess based on a conventional label or group name. Custom groups can be ambiguous. The dashboard cannot reliably identify the physical host, cloud provider, idle capacity or utilization. It never fetches logs.

Normal polling waits at least 30 seconds after each collection, increasing to four seconds per active run up to 240 seconds. To reduce API traffic, complete job lists can be reused for up to 75 seconds when a run’s update timestamp, attempt and status stay unchanged. The status line highlights the number of cached runs in yellow. Step and job states can lag during that interval. Press `r` to request fresh job lists. The status shows `Refreshing…` during automatic polls and `Refreshing fresh…` during manual refreshes. After a failed poll, a countdown shows when polling will resume. Pressing `r` can retry early unless GitHub imposed a cooldown.

Up to 60 runs are sampled, prioritizing running workflows, with up to 1,000 jobs per run. Four workers fetch job pages and keep only active job details. Each GitHub CLI response is limited to 8 MiB across both output streams. A dashboard poll allows 64 MiB in total, 5,000 active jobs and 50,000 steps. Reused job lists count against these limits using their original response size. These are data limits, not a process memory ceiling.

When a limit cuts a poll short, the dashboard places `PARTIAL*` before the counts and lists the reasons below. Press `?` to scroll through all warnings for the current snapshot without triggering a new poll. Totals can undercount activity. Short jobs can be missed. When a status request fails, the dashboard flags the missing status and shows jobs from successful requests. If every status request fails, the dashboard preserves the last snapshot and marks it stale. Quitting cancels outstanding dashboard requests.

## Development

Run `python3 -m unittest discover` for the offline tests. Use `python3 -m benchmarks.poll` to measure synthetic polling and chart-free panel construction with up to 60,000 offered jobs. This measures Python allocations with mock API pages, excluding network and subprocess overhead. Use a synthetic preview for documentation with `runner-top --demo --png preview.png`.

## License

[BSD 3-Clause](LICENSE). The bundled [DejaVu Sans Mono 2.37](https://github.com/dejavu-fonts/dejavu-fonts/releases/tag/version_2_37) font has its [own license](runner_top/fonts/LICENSE-DejaVu.txt).
