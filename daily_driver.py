"""
daily_driver.py — launchd-driven, idempotent daily job runner.

WHY THIS EXISTS: a persistent APScheduler process (master_scheduler.py) cannot
survive macOS laptop sleep — Python's monotonic timers freeze while the Mac
sleeps, so jobs silently never fire. launchd, by contrast, natively understands
sleep/wake and runs a missed StartCalendarInterval once on wake.

So launchd invokes THIS script at several checkpoint times (06:01, 06:31,
08:01, 10:31, 12:31, 17:31 ET — see deploy/launchd/com.warroom.driver.plist).
Each invocation looks at the wall clock and today's artifacts, runs whatever
step is due-and-missing within its usefulness window, and exits. Every step is
idempotent, so extra invocations are free:

  Step               Due    Latest start  "Already done" check
  equity screener    06:30  11:45         outputs/screener_<today>.csv exists
  agent pipeline     08:00  13:00         boss_verdicts rows for today in SQLite
  signal tracker     17:30  (none)        outputs/.tracker_done_<today> marker

master_scheduler.py remains for always-on hosts (e.g. Railway) and provides the
job functions (with their own trading-day checks and exception handling).
"""

import fcntl
import sqlite3
from datetime import datetime
from pathlib import Path
from zoneinfo import ZoneInfo

BASE = Path(__file__).parent.resolve()
ET   = ZoneInfo("America/New_York")


def log(msg: str) -> None:
    print(f"[driver] {datetime.now(ET):%F %T} {msg}", flush=True)


def _verdicts_today(today: str) -> int:
    try:
        with sqlite3.connect(BASE / "war_room.db") as conn:
            return conn.execute(
                "SELECT COUNT(*) FROM boss_verdicts WHERE run_date = ?", (today,)
            ).fetchone()[0]
    except Exception:
        return 0


def main() -> None:
    # Single-instance lock: a checkpoint firing while a previous invocation is
    # still mid-run (e.g. the screener) must exit immediately, not double-run.
    lock_file = open(BASE / "outputs" / ".daily_driver.lock", "w")
    try:
        fcntl.flock(lock_file, fcntl.LOCK_EX | fcntl.LOCK_NB)
    except BlockingIOError:
        log("another driver instance is running — exiting")
        return

    from master_scheduler import (
        _is_trading_day,
        job_agent_pipeline,
        job_equity_screener,
        job_signal_tracker,
    )

    if not _is_trading_day(datetime.now(ET)):
        log("not a trading day — exiting")
        return

    today    = datetime.now(ET).strftime("%Y-%m-%d")
    csv_path = BASE / "outputs" / f"screener_{today}.csv"

    def due(h: int, m: int) -> datetime:
        return datetime.now(ET).replace(hour=h, minute=m, second=0, microsecond=0)

    # Run every step that is currently due and missing, in order. Re-evaluate
    # after each step: a wake at 10:40 runs screener THEN pipeline in one pass.
    while True:
        now = datetime.now(ET)

        if due(6, 30) <= now < due(11, 45) and not csv_path.exists():
            log("STEP: equity screener")
            job_equity_screener()
            continue

        if due(8, 0) <= now < due(13, 0) and _verdicts_today(today) == 0:
            if not csv_path.exists():
                log("pipeline: no screener CSV today — will manage held positions only")
            log("STEP: agent pipeline")
            job_agent_pipeline()
            continue

        tracker_marker = BASE / "outputs" / f".tracker_done_{today}"
        if now >= due(17, 30) and not tracker_marker.exists():
            log("STEP: signal tracker")
            job_signal_tracker()
            tracker_marker.touch()
            continue

        break

    log("nothing (more) to do — exiting")


if __name__ == "__main__":
    main()
