"""
master_scheduler.py — Master scheduler for the full War Room system.

Full daily schedule (spec Part 6):
  05:45 AM ET — Crypto data fetch
  06:00 AM ET — Crypto screener → top 3 candidates
  06:30 AM ET — Equity screener (data fetch + scoring)
  08:00 AM ET — War Room agent pipeline (debates + boss + allocator + safety gate)
  08:25 AM ET — Orders submitted (MOO equity at 09:30, GTC crypto immediately)

All jobs use NYSE calendar to skip market holidays.
Any job failing does not prevent subsequent jobs from running.
"""

import sys
import traceback
from datetime import datetime
from pathlib import Path

from apscheduler.schedulers.blocking import BlockingScheduler

sys.path.insert(0, str(Path(__file__).parent.parent))

try:
    import pandas_market_calendars as mcal
    _cal_available = True
except ImportError:
    _cal_available = False
    print("[scheduler] WARNING: pandas-market-calendars not installed.")


def _is_trading_day(date: datetime) -> bool:
    if not _cal_available:
        return True
    try:
        nyse     = mcal.get_calendar("NYSE")
        date_str = date.strftime("%Y-%m-%d")
        schedule = nyse.schedule(start_date=date_str, end_date=date_str)
        return not schedule.empty
    except Exception as e:
        print(f"[scheduler] NYSE calendar check failed: {e} — defaulting to RUN")
        return True


def job_crypto_screener() -> None:
    """06:00 AM — Crypto screener."""
    today = datetime.today()
    try:
        if not _is_trading_day(today):
            return
        if not (Path(__file__).parent / "crypto_screener.py").exists():
            print("[scheduler] Crypto screener module not present; skipping crypto job.")
            return
        print(f"\n[scheduler] ── CRYPTO SCREENER — {today.strftime('%H:%M')} ET ──")
        sys.path.insert(0, str(Path(__file__).parent.parent))
        from crypto_screener import run_crypto_screener
        run_crypto_screener()
        print("[scheduler] Crypto screener complete.")
    except Exception:
        print("[scheduler] Crypto screener job failed:")
        traceback.print_exc()


def job_equity_screener() -> None:
    """06:30 AM — Equity screener."""
    today = datetime.today()
    try:
        if not _is_trading_day(today):
            return
        print(f"\n[scheduler] ── EQUITY SCREENER — {today.strftime('%H:%M')} ET ──")
        from screener import run_screener
        run_screener()
        print("[scheduler] Equity screener complete.")
    except Exception:
        print("[scheduler] Equity screener job failed:")
        traceback.print_exc()


def job_agent_pipeline() -> None:
    """08:00 AM — Full agent pipeline (debates + execution)."""
    today = datetime.today()
    try:
        if not _is_trading_day(today):
            return
        print(f"\n[scheduler] ── AGENT PIPELINE — {today.strftime('%H:%M')} ET ──")
        from pipeline import run_pipeline
        run_pipeline()
        print("[scheduler] Agent pipeline complete.")
    except Exception:
        print("[scheduler] Agent pipeline job failed:")
        traceback.print_exc()


def job_signal_tracker() -> None:
    """17:30 PM — Follow-forward performance for published signals (post-close)."""
    today = datetime.today()
    try:
        if not _is_trading_day(today):
            return
        print(f"\n[scheduler] ── SIGNAL TRACKER — {today.strftime('%H:%M')} ET ──")
        from signal_tracker import run_tracker
        run_tracker()
        print("[scheduler] Signal tracker complete.")
    except Exception:
        print("[scheduler] Signal tracker job failed:")
        traceback.print_exc()


if __name__ == "__main__":
    from apscheduler.executors.pool import ThreadPoolExecutor

    # Laptop-friendly configuration (runs under launchd on a Mac that sleeps):
    # - ONE worker thread: if the Mac wakes mid-morning and several jobs
    #   misfired within grace, they execute sequentially in schedule order
    #   (screener THEN pipeline) instead of concurrently racing each other.
    # - coalesce: multiple missed runs of the same job collapse into one.
    # - Generous misfire_grace_time: a 10 AM wake still runs the 6:30 screener
    #   and the 8:00 pipeline; past the grace window the day is skipped.
    scheduler = BlockingScheduler(
        timezone="US/Eastern",
        executors={"default": ThreadPoolExecutor(1)},
        job_defaults={"coalesce": True, "max_instances": 1},
    )

    scheduler.add_job(
        job_crypto_screener,
        trigger="cron", day_of_week="mon-fri", hour=6, minute=0,
        id="crypto_screener", name="Crypto Screener",
        misfire_grace_time=4 * 3600,
    )
    scheduler.add_job(
        job_equity_screener,
        trigger="cron", day_of_week="mon-fri", hour=6, minute=30,
        id="equity_screener", name="Equity Screener",
        misfire_grace_time=4 * 3600,      # runs on wake until 10:30 ET
    )
    scheduler.add_job(
        job_agent_pipeline,
        trigger="cron", day_of_week="mon-fri", hour=8, minute=0,
        id="agent_pipeline", name="War Room Agent Pipeline",
        misfire_grace_time=4 * 3600,      # runs on wake until 12:00 ET
    )
    scheduler.add_job(
        job_signal_tracker,
        trigger="cron", day_of_week="mon-fri", hour=17, minute=30,
        id="signal_tracker", name="Signal Follow-Forward Tracker",
        misfire_grace_time=6 * 3600,
    )

    print("War Room Master Scheduler started.")
    print("  06:00 AM ET — Crypto screener")
    print("  06:30 AM ET — Equity screener")
    print("  08:00 AM ET — Agent pipeline (debates + MOO orders)")
    print("  05:30 PM ET — Signal follow-forward tracker (track record)")
    print("Press Ctrl+C to stop.\n")

    try:
        scheduler.start()
    except (KeyboardInterrupt, SystemExit):
        print("\n[scheduler] Shutting down.")
        scheduler.shutdown()
