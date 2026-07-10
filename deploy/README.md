# War Room deployment (local Mac via launchd)

Two LaunchAgents run the system. Canonical copies live in `deploy/launchd/`;
installed copies live in `~/Library/LaunchAgents/`.

| Service | What | When (ET) |
|---|---|---|
| `com.warroom.driver` | `daily_driver.py` under `.venv` — idempotent runner that checks the clock + today's artifacts and runs whatever step is due and missing (equity screener, agent pipeline, signal tracker) | checkpoints 06:01 / 06:31 / 08:01 / 10:31 / 12:31 / 17:31 Mon–Fri (weekends filtered by NYSE calendar) |
| `com.warroom.supervisor` | `deploy/supervisor/run_supervisor.sh` — gathers the day's evidence and has Claude (`claude -p`) judge it; macOS notification + report in `outputs/supervisor/` | daily 09:50 (script exits on weekends) |

## Why a checkpoint driver instead of a persistent scheduler

A long-running APScheduler process (`master_scheduler.py`) does NOT survive
laptop sleep: Python's monotonic timers freeze while the Mac sleeps, so jobs
silently never fire (observed 2026-07-10 — process alive all night, zero jobs
run). launchd natively understands sleep/wake and fires a missed
`StartCalendarInterval` once on wake, so the driver gets invoked and its
idempotent step logic self-heals: wake at 10:40 → screener runs, then the
pipeline, in order; wake mid-afternoon → morning steps are safely skipped and
the 17:31 tracker still runs.

`master_scheduler.py` is kept for always-on hosts (Railway) and provides the
job functions the driver imports.

## Install / update

```bash
cp deploy/launchd/*.plist ~/Library/LaunchAgents/
launchctl bootstrap gui/$(id -u) ~/Library/LaunchAgents/com.warroom.driver.plist
launchctl bootstrap gui/$(id -u) ~/Library/LaunchAgents/com.warroom.supervisor.plist
```

Reload after editing a plist:

```bash
launchctl bootout gui/$(id -u)/com.warroom.driver
launchctl bootstrap gui/$(id -u) ~/Library/LaunchAgents/com.warroom.driver.plist
```

## Logs

- Driver + jobs: `~/Library/Logs/warroom-driver.log`
- Supervisor: `~/Library/Logs/warroom-supervisor.log` and `outputs/supervisor/report_YYYY-MM-DD.md`

## Constraints & notes

- **The Mac must be awake (or wake) for checkpoints to fire.** A closed lid on
  battery = deep sleep = nothing runs until the next real wake, at which point
  launchd fires the missed checkpoint and the driver catches up if the step
  windows (screener until 11:45, pipeline until 13:00) haven't expired.
  Best-effort wake: `sudo pmset repeat wakeorpoweron MTWRF 06:00:00` — and keep
  the Mac plugged in; lid-closed battery sleep can still suppress wakes.
- The supervisor discovers `claude` from PATH, `~/.local/bin`, or the desktop
  app bundle. If none work it still saves raw evidence and notifies.
- Moving to Railway later: run `master_scheduler.py` as the worker process and
  drop the launchd pieces; the supervisor can become a scheduled cloud routine
  reading Supabase instead of local logs.
