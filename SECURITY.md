# Security policy

## Reporting a vulnerability

[Report a vulnerability privately on GitHub](https://github.com/msaum/runner-top/security/advisories/new). Sign in to GitHub and send the report to the repository maintainers. Please keep vulnerability details out of public issues and pull requests.

In the private report, include the affected commit or version, operating system, terminal, installation method, a minimal reproduction with synthetic data, and the impact you observed. If possible, reproduce the problem with `runner-top --demo`.

Never share tokens, authorization headers, environment dumps or `gh auth status` output. Keep private repository names, branch names, workflow titles, runner identifiers and dashboard screenshots out of public issues. Use the offline demo for screenshots.

## Scope and updates

Report issues in the installer, GitHub CLI integration, terminal display or browser links here. For problems in GitHub itself or another dependency, use that project's security reporting process.

Include the result of testing the latest `main` revision if you can do so safely. To update a checkout, run `git pull --ff-only` followed by `./install.sh`.

## Access and privacy

Live monitoring uses the credentials selected by `gh` for github.com. Limit access to the repositories you intend to monitor and grant read access to Actions. Use `-R OWNER/REPO` to skip repository discovery. The dashboard reads workflow and job metadata without downloading job logs. No AWS or Kubernetes credentials are required.

Treat terminal scrollback, redirected output and chart exports as potentially sensitive. Pressing `o` opens a GitHub link in your default browser, which may use a different account.

## Guidance for security reviews

runner-top is a local terminal application that runs with the user's permissions. The main risks are exposing credentials or private CI metadata, letting remote content control the terminal or browser, and installing unintended code.

| Area | What to check |
| --- | --- |
| `runner_top/github.py` and `cli.py` | Check that requests stay read-only and scoped to github.com. Keep credentials, raw headers and diagnostic output out of errors, logs and saved files. |
| `picker.py`, `dashboard.py` and `display.py` in `runner_top/` | Treat repository metadata, job names, branch names and workflow titles as untrusted. Check terminal controls, misleading text direction and links. Opening a browser should require an explicit user action and a validated GitHub Actions URL for the monitored repository. |
| `runner_top/graphics.py` | Check that remote text cannot inject terminal graphics commands. PNG export writes to a user-selected path. |
| `install.sh` and `pyproject.toml` | Review dependency sources, the optional uv bootstrap, executable replacement and temporary files. The installer should leave unrelated commands and shell profiles intact. |

### Reproducing findings

With dependencies installed, run these checks from the checkout. They use synthetic data and require no GitHub login.

```sh
python3 -m unittest discover
python3 runner_top.py --demo --once
```

For automated checks, use mocked GitHub responses and browser calls. Record the affected file and code path, which input a user or contributor controls, the observed effect and a regression test when practical. Keep detailed findings in a private report. Flag discrepancies between these expectations and the code.
