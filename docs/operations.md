# Operations

## Daily timeline (ET, trading days)

| Time | What | Where |
|---|---|---|
| 06:31 | Equity screener: data refresh → scoring → veto → publish | `daily_driver.py` step 1 |
| 08:01 | Agent pipeline: debates → judge → allocate → gate → orders | `daily_driver.py` step 2 |
| 09:50 | Supervisor: evidence → Claude judgment → notification + report | `run_supervisor.sh` |
| 10:31 / 12:31 | Catch-up checkpoints (no-ops when the morning already ran) | `daily_driver.py` |
| 17:31 | Follow-forward tracker updates the published-pick record | `daily_driver.py` step 3 |

Weekly: `python train.py` retrains the model and refreshes
`outputs/validation_log.json` (run on a weekend; ~30–60 min).

## Scheduling model

`launchd` fires `daily_driver.py` at fixed checkpoints
(`deploy/launchd/com.warroom.driver.plist`). The driver is **idempotent**: it
inspects the clock and today's artifacts (screener CSV, boss-verdict rows,
tracker marker) and runs only steps that are due and missing, in order, within
usefulness windows (screener until 11:45, pipeline until 13:00).

This design exists because a persistent in-process scheduler does not survive
macOS sleep — Python's monotonic timers freeze, so jobs silently never fire.
launchd natively fires a missed checkpoint once on wake, and the driver's
step logic turns that single wake-up into an ordered catch-up.

Consequences worth knowing:

- **Lid closed on battery = deep sleep = nothing runs** until the next real
  wake. If the Mac wakes before a window expires, the day self-heals.
  Best effort: keep the Mac on power and schedule a wake
  (`sudo pmset repeat wakeorpoweron MTWRF 06:00:00`).
- A wake after 13:00 skips that day's trading; the 17:31 tracker still runs.
- `master_scheduler.py` (APScheduler) remains the entrypoint for always-on
  hosts (e.g. Railway) and supplies the job functions the driver imports.

## Logs & artifacts

| Path | Contents |
|---|---|
| `~/Library/Logs/warroom-driver.log` | Driver checkpoints + full job output |
| `~/Library/Logs/warroom-supervisor.log` | Supervisor wrapper output |
| `outputs/supervisor/report_<date>.md` | Daily supervisor verdict + evidence |
| `outputs/screener_<date>.csv` | The published picks (the product artifact) |
| `outputs/validation_log.json` | Latest walk-forward metrics (confidence gate input) |
| `war_room.db` | SQLite audit: transcripts, verdicts, executions, outcomes |

## The supervisor

`deploy/supervisor/run_supervisor.sh` gathers the day's evidence
deterministically (driver log, screener CSV presence, SQLite verdicts and
executions, fallback counts, validation gate), pipes it to headless
`claude -p` (Haiku) for judgment, writes the dated report, and posts a macOS
notification headed `STATUS: OK | DEGRADED | DOWN`.

Requires a logged-in Claude Code CLI (`claude` → `/login`, one time). Without
it the supervisor still saves the raw evidence and notifies — it degrades,
never goes silent.

## Failure modes & recovery

| Symptom | Cause | Action |
|---|---|---|
| `STATUS: DOWN — no CSV, no verdicts` | Mac slept through all morning windows | Nothing lost; next trading day catches up. Consider pmset wake. |
| Supabase uploads fail with DNS errors | Free-tier project paused after idle | Restore in the Supabase dashboard; rerun `python signal_tracker.py` to backfill. Daily writes prevent future pausing. |
| `CONFIDENCE WARNING` on screener runs | Rolling out-of-sample IC below 0.02 | Informational by design — the model is in a low-signal regime; weigh output accordingly. |
| LLM 429s in the driver log | Groq/Gemini free-tier rate limits | Cross-fallback usually absorbs it; total failure produces inert fallback verdicts that cannot trade. |
| `BLOCKED <ticker>` lines | Safety gate rule fired | Working as intended; the reason is logged in `execution_log`. |
| Buys skipped: "portfolio state unavailable" | Broker API error → fail-closed | Investigate `broker.py` call that failed; the gate refuses to trade blind. |

## Runbook one-liners

```bash
./deploy/install.sh                          # (re)install launchd services
launchctl list | grep warroom                # are services loaded?
tail -f ~/Library/Logs/warroom-driver.log    # watch a live run
.venv/bin/python daily_driver.py             # manual catch-up (safe: idempotent)
.venv/bin/python signal_tracker.py           # recompute/backfill track record
.venv/bin/python safety_gate.py              # self-test the 9 gate rules
sqlite3 war_room.db "SELECT run_date, ticker, action_taken, block_reason
                     FROM execution_log ORDER BY id DESC LIMIT 20;"
```
