# watcher-cog

A scheduled function that watches Google Drive folders and asks api-kaianolevine-com to run the cog that owns a folder when files are in it.

---

## Overview

`watcher-cog` is a scheduled AWS Lambda function. Once a minute it lists each watched Drive folder, each in its own invocation, and asks api-kaianolevine-com for the work that is there. The API claims each file it is told about and enqueues onto the owning cog's queue only when a claim is new, so asking for the same file every minute becomes one job.

**What it does:**
- Lists every watched folder once a minute: one EventBridge rule with a target per folder, so each folder is its own invocation and fails, times out and alarms on its own
- POSTs the owning cog's runs route with what it finds — the files for a sweep cog, one request per file for a `per_file` cog
- Reports to the runs channel when work was queued, and stays silent when every file was already claimed
- Pings Healthchecks.io after every tick in which its folder was checked (one check across every watched folder)
- Gives each ask one 10s attempt, and starts no new ask once one more would not fit inside the function's timeout — the next tick is the retry
- Checks every minute that the public sites are answering (`site-check`, in `src/watcher_cog/sites.py`), and pings one Healthchecks.io check per site that did
- Runs scheduled jobs: an invocation with `{"job": "<name>"}` asks the API for that job's run once and checks no folder. Each job has its own schedule in `mini-app-polis/infra`; `library-backfill` asks deejay-cog for its library job (scan, trash, identify, backfill, sync, duplicates); `library-reconcile` asks deejay-cog to reconcile linked library files with the catalog, settling the owner's approvals; `new-music-sweep` asks deejay-cog for a new-music run naming no file, so a file the music-uploads watcher already claimed (left past a run's cap, or moved back into the input folder) is still taken in; `process-new-files` asks deejay-cog for a set sweep with no new file, so its repair pass, daily re-match, SwingStation publishing and playlist snapshots run even when no set has been uploaded; `api-fault-quiet-sweep` asks the API to close its 502-504 fault Issues whose route has gone quiet (`POST /v1/signals/api-faults/quiet-sweep`)

**What it does not do:**
- Remember anything. There is no seen-set and no baseline: every tick asks for everything present, and the API's dispatch claims make the repeats no-ops
- Process files — that is the responsibility of the cog it triggers
- Write to a queue — the API is the fleet's only producer

---

## How a file becomes one job

```
tick (EventBridge, every minute, one invocation per watcher: {"watcher": name})
└── that watcher (every watcher, for an event that names none)
    ├── drive_client.list_folder(folder)
    ├── api_trigger.fire(api_path, body)   # body names the files
    │     API: claim each file → enqueue if any claim is new → message id
    │     or:  every file already claimed → deduplicated, earlier message id
    └── report to runs if anything was queued
heartbeat.ping()  # only if the tick's folders were checked
```

The API owns the rules, behind its run endpoints:

| Folder | Claim | A file still there later |
|---|---|---|
| Drained inbox (`drained_by_downstream=True`) — the cog moves a file out when done | by file id | Dispatched again after 6 hours, because its job has failed through every retry by then. After 3 dispatches it is given up on and reported once to the errors channel |
| Edited in place (`drained_by_downstream=False`) — live-history's sheets, music-uploads' files | by file id and modifiedTime | Never re-dispatched; the next edit is a new version and a new job |

The retry is the file sitting in the folder: the dead-letter queue never needs redriving. To retry a file that was given up on, fix or move it and clear its claim in api-kaianolevine-com.

---

## Configuration

Watchers are defined in `src/watcher_cog/config.py`. Each `WatcherConfig` maps one Drive folder to one API route.

| Field | Default | Description |
|---|---|---|
| `name` | required | Label used in logs and reports |
| `folder_id` | required | Google Drive folder ID |
| `api_path` | required | API route that enqueues the work; `parameters` is the body |
| `per_file` | `False` | One request per file, adding `drive_file_id`, rather than one request naming every file in `drive_files`. For a cog whose job is one file |
| `drained_by_downstream` | `True` | Whether the cog moves files out when done. `False` claims each version instead of each file |
| `parameters` | `{}` | The request body, e.g. `{"mode": "process-new-files"}` |

Environment: loaded from SSM Parameter Store in Lambda, at cold start and again every tick; from Doppler's `dev` config locally, via `doppler run`. Every variable is listed in [`.env.example`](.env.example).

---

## Running locally

Requires Python 3.14+, [uv](https://github.com/astral-sh/uv) and the
[Doppler CLI](https://docs.doppler.com/docs/install-cli). Secrets come from
this repo's own Doppler `dev` config — nothing reads a `.env` file, and local runs
never use `prd`.

```bash
brew install gnupg dopplerhq/cli/doppler   # once per machine
doppler login                              # once per machine

doppler setup                              # once per clone: reads doppler.yaml
uv sync
uv run check-doppler-keys                  # every required .env.example name is in dev
doppler run -- uv run python -m watcher_cog.main --once
```

Anything that needs secrets runs under `doppler run -- …`; the tests do not.

`--once` runs a single tick. Outside production every trigger and the
heartbeat are suppressed, so a local tick lists the real folders and logs
what it would have asked for without starting any work.

---

## Deployment

The function, its schedule, its error alarm and its deploy role are declared in `mini-app-polis/infra`. This repository owns only the code. CI is the canonical pipeline from `mini-app-polis/.github` (`.github/workflows/ci.yml`): every commit is tested and built into one Lambda zip, and on `main` that zip is released, deployed to the function in the `production` environment and verified. There is no development function, so a commit on `dev` is tested and built, and its deploy and verify stages skip development and say so. A stage that failed is recovered by re-running it in the same run ("Re-run failed jobs"), which deploys the same zip. The handler is `watcher_cog.handler.lambda_handler`.

`python -m watcher_cog.main` without `--once` runs the same tick every minute, for exercising the loop by hand.

---

## Observability

| Signal | Tool | What it covers |
|---|---|---|
| Silence | Healthchecks.io (1-minute period, 5-minute grace) | Nothing is invoking the function, or every folder's tick is failing. Every folder pings the one check, so it cannot see one folder failing |
| A site not answering | Healthchecks.io, one check per site (1-minute period, 2-minute grace) | The site has not answered for about three checks in a row, or the site check has stopped running. It cannot see a database outage: `/health` answers without one |
| Failing ticks | The function's error alarm, declared in `mini-app-polis/infra` → email | Ticks failing over a sustained stretch, from any folder; notifies once on the way into ALARM and once back out |
| Why it failed | Sentry, and the function's log group | Which folder, which request |
| Work started | Runs channel | One report per tick that queued anything |
| Work that never finished | The file is still in its folder; each cog's dead-letter alarm | Dispatched again after 6 hours; given up on after 3 |

Each folder is its own invocation, so one broken or slow folder fails only its own tick and cannot spend the others' time.

### The site check

`SITES` in `src/watcher_cog/sites.py` lists the addresses, each with the slug of its check. The checks themselves are in Healthchecks.io, not in Terraform: a 60-second period and a 120-second grace, in the project whose ping key is `HEALTHCHECKS_PING_KEY`. To watch another site, create its check there with a new slug, then add it to `SITES`. Why Healthchecks.io: [ADR-0006](docs/decisions/ADR-0006-site-check-through-healthchecks.md).

A site that is down is logged as a warning and does not fail the invocation, so it never sets off the function's error alarm.

---

## Project structure

```
src/watcher_cog/
├── __init__.py       # loads SSM secrets at import
├── handler.py        # Lambda entry point: one tick over the named watcher, or one job
├── watcher.py        # one folder: list it, ask for what is there
├── jobs.py           # scheduled jobs: asks made on a schedule, not for a folder
├── sites.py          # the site check: is each public site answering?
├── api_trigger.py    # POST the owning cog's runs route
├── drive_client.py   # Google Drive listing
├── heartbeat.py      # Healthchecks.io pings
├── config.py         # WatcherConfig and the watcher list
└── main.py           # run a tick locally (--once) or every minute
```

---

## Development

```bash
# Run tests
uv run pytest

# Lint
uv run ruff check src tests

# Format
uv run ruff format src tests

# Install pre-commit hooks (run once after cloning)
uv run pre-commit install

# Run pre-commit hooks manually against all files
uv run pre-commit run --all-files
```

---

## License

MIT

