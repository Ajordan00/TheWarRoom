"""
performance.py — SQLite-based performance logging and analytics.

Replaces CSV read/write with SQLite (Python stdlib — no install required).
Thread-safe via context manager. All performance data in war_room.db.

Tables:
  screener_runs       — daily screener output snapshots
  debate_transcripts  — per-ticker full debate transcripts
  boss_verdicts       — Boss Bot verdict with all component scores
  execution_log       — every trade attempted (approved or blocked)
  position_outcomes   — P&L for every closed position
"""

import json
import sqlite3
import traceback
from contextlib import contextmanager
from datetime import datetime
from pathlib import Path
from typing import Optional

DB_PATH = str(Path(__file__).parent / "war_room.db")


# ── Connection manager ────────────────────────────────────────────────────────

@contextmanager
def get_db():
    conn = sqlite3.connect(DB_PATH, timeout=10)
    conn.row_factory = sqlite3.Row
    try:
        yield conn
        conn.commit()
    except Exception:
        conn.rollback()
        raise
    finally:
        conn.close()


# ── Schema initialisation ─────────────────────────────────────────────────────

def initialize_db() -> None:
    """
    Create all tables if they don't exist. Safe to call on every startup.

    Also runs self-healing ALTER TABLE migrations for columns added after the
    initial schema was deployed — SQLite raises if the column already exists
    so each migration is wrapped in its own try/except.
    """
    with get_db() as conn:
        conn.executescript("""
        CREATE TABLE IF NOT EXISTS screener_runs (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            run_date TEXT,
            asset_class TEXT,
            regime TEXT,
            top_candidates TEXT,
            full_scores TEXT,
            created_at TEXT DEFAULT (datetime('now'))
        );

        CREATE TABLE IF NOT EXISTS debate_transcripts (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            run_date TEXT,
            ticker TEXT,
            asset_class TEXT,
            round_1 TEXT,
            round_2 TEXT,
            round_3_rebuttal TEXT,
            boss_verdict TEXT,
            consensus_reached INTEGER,
            consensus_direction TEXT,
            created_at TEXT DEFAULT (datetime('now'))
        );

        CREATE TABLE IF NOT EXISTS boss_verdicts (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            run_date TEXT,
            ticker TEXT,
            asset_class TEXT,
            verdict TEXT,
            conviction INTEGER,
            technical_score INTEGER,
            fundamental_score INTEGER,
            onchain_score INTEGER,
            macro_score INTEGER,
            bear_score INTEGER,
            catalyst_probability INTEGER,
            position_size_pct REAL,
            bull_reason TEXT,
            bear_risk TEXT,
            thesis TEXT,
            rationale TEXT,
            fatal_flaw_addressed INTEGER,
            is_fallback INTEGER DEFAULT 0,
            sector TEXT,
            regime_at_entry TEXT,
            created_at TEXT DEFAULT (datetime('now'))
        );

        CREATE TABLE IF NOT EXISTS execution_log (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            run_date TEXT,
            ticker TEXT,
            asset_class TEXT,
            action_taken TEXT,
            notional_usd REAL,
            order_id TEXT,
            block_reason TEXT,
            warnings TEXT,
            created_at TEXT DEFAULT (datetime('now'))
        );

        CREATE TABLE IF NOT EXISTS position_outcomes (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            execution_id INTEGER REFERENCES execution_log(id),
            ticker TEXT,
            asset_class TEXT,
            entry_date TEXT,
            exit_date TEXT,
            entry_price REAL,
            exit_price REAL,
            return_pct REAL,
            holding_days INTEGER,
            exit_reason TEXT,
            spy_return_pct REAL,
            alpha_pct REAL,
            regime_at_entry TEXT,
            vix_at_entry REAL,
            conviction_at_entry INTEGER,
            sector TEXT,
            created_at TEXT DEFAULT (datetime('now'))
        );

        CREATE INDEX IF NOT EXISTS idx_boss_verdicts_date ON boss_verdicts(run_date);
        CREATE INDEX IF NOT EXISTS idx_execution_log_ticker ON execution_log(ticker);
        CREATE INDEX IF NOT EXISTS idx_position_outcomes_ticker ON position_outcomes(ticker);
        """)

    # FIX: self-healing migrations for columns added after initial deployment.
    # boss_verdicts was missing `sector` and `regime_at_entry` — these caused
    # "no such column: b.sector" errors in pipeline.py's enrichment query.
    _run_migrations()

    print(f"[performance] Database initialized: {DB_PATH}")


def _run_migrations() -> None:
    """
    Apply additive schema migrations. Each ALTER TABLE is wrapped individually
    so that already-existing columns don't abort the whole migration block.
    """
    migrations = [
        ("boss_verdicts",   "sector",          "TEXT"),
        ("boss_verdicts",   "regime_at_entry", "TEXT"),
    ]
    with get_db() as conn:
        for table, column, coltype in migrations:
            try:
                conn.execute(f"ALTER TABLE {table} ADD COLUMN {column} {coltype}")
            except sqlite3.OperationalError:
                pass  # Column already exists — safe to ignore


# ── Logging functions ─────────────────────────────────────────────────────────

def log_screener_run(
    run_date: str,
    asset_class: str,
    regime: str,
    top_candidates: list,
    full_scores: list,
) -> None:
    try:
        with get_db() as conn:
            conn.execute(
                "INSERT INTO screener_runs (run_date, asset_class, regime, top_candidates, full_scores) "
                "VALUES (?, ?, ?, ?, ?)",
                (run_date, asset_class, regime,
                 json.dumps(top_candidates), json.dumps(full_scores)),
            )
    except Exception:
        print("[performance] log_screener_run error:")
        traceback.print_exc()


def log_debate_transcript(
    run_date: str,
    ticker: str,
    asset_class: str,
    round_1: dict,
    round_2: dict,
    round_3_rebuttal: Optional[dict],
    boss_verdict: dict,
) -> None:
    try:
        verdict   = boss_verdict.get("verdict", "pass")
        consensus = 1 if verdict == "enter" else 0
        direction = "bullish" if verdict == "enter" else "bearish" if verdict == "pass" else "neutral"
        with get_db() as conn:
            conn.execute(
                "INSERT INTO debate_transcripts "
                "(run_date, ticker, asset_class, round_1, round_2, round_3_rebuttal, "
                "boss_verdict, consensus_reached, consensus_direction) "
                "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)",
                (run_date, ticker, asset_class,
                 json.dumps(round_1), json.dumps(round_2),
                 json.dumps(round_3_rebuttal) if round_3_rebuttal else None,
                 json.dumps(boss_verdict), consensus, direction),
            )
    except Exception:
        print(f"[performance] log_debate_transcript error for {ticker}:")
        traceback.print_exc()


def log_boss_verdict(run_date: str, ticker: str, verdict: dict) -> None:
    # FIX: added sector and regime_at_entry to INSERT so the columns populated
    # going forward (they were missing from the original INSERT statement).
    try:
        with get_db() as conn:
            conn.execute(
                "INSERT INTO boss_verdicts "
                "(run_date, ticker, asset_class, verdict, conviction, "
                "technical_score, fundamental_score, onchain_score, macro_score, "
                "bear_score, catalyst_probability, position_size_pct, "
                "bull_reason, bear_risk, thesis, rationale, "
                "fatal_flaw_addressed, is_fallback, sector, regime_at_entry) "
                "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
                (
                    run_date, ticker,
                    verdict.get("asset_class", "equity"),
                    verdict.get("verdict", "pass"),
                    int(verdict.get("conviction", 0)),
                    int(verdict.get("technical_score", 0)),
                    int(verdict.get("fundamental_score", 0)),
                    int(verdict.get("onchain_score", 0)),
                    int(verdict.get("macro_score", 0)),
                    int(verdict.get("bear_score", 0)),
                    int(verdict.get("catalyst_probability", 0)),
                    float(verdict.get("position_size_pct", 0)),
                    verdict.get("bull_reason", ""),
                    verdict.get("bear_risk", ""),
                    verdict.get("thesis", ""),
                    verdict.get("rationale", ""),
                    1 if verdict.get("fatal_flaw_addressed", False) else 0,
                    1 if verdict.get("is_fallback", False) else 0,
                    verdict.get("sector", ""),
                    verdict.get("regime_at_entry", ""),
                ),
            )
    except Exception:
        print(f"[performance] log_boss_verdict error for {ticker}:")
        traceback.print_exc()


def log_execution(
    run_date: str,
    ticker: str,
    asset_class: str,
    action_taken: str,
    notional_usd: float,
    order_id: Optional[str] = None,
    block_reason: Optional[str] = None,
    warnings: Optional[list] = None,
) -> int:
    """Log an execution attempt. Returns the row id for linking to position_outcomes."""
    try:
        with get_db() as conn:
            cursor = conn.execute(
                "INSERT INTO execution_log "
                "(run_date, ticker, asset_class, action_taken, notional_usd, "
                "order_id, block_reason, warnings) "
                "VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
                (run_date, ticker, asset_class, action_taken, notional_usd,
                 order_id, block_reason,
                 json.dumps(warnings) if warnings else None),
            )
            return cursor.lastrowid
    except Exception:
        print(f"[performance] log_execution error for {ticker}:")
        traceback.print_exc()
        return -1


def log_position_outcome(
    execution_id: int,
    ticker: str,
    asset_class: str,
    entry_date: str,
    exit_date: str,
    entry_price: float,
    exit_price: float,
    exit_reason: str,
    spy_return_pct: float = 0.0,
    regime_at_entry: str = "",
    vix_at_entry: float = 0.0,
    conviction_at_entry: int = 0,
    sector: str = "",
) -> None:
    try:
        # FIX: removed redundant local `from datetime import datetime as dt`
        # — the module-level `datetime` import is used directly here.
        try:
            d1 = datetime.strptime(entry_date, "%Y-%m-%d")
            d2 = datetime.strptime(exit_date,  "%Y-%m-%d")
            holding_days = (d2 - d1).days
        except Exception:
            holding_days = 0

        return_pct = (exit_price / entry_price - 1) * 100 if entry_price > 0 else 0.0
        alpha_pct  = return_pct - spy_return_pct

        with get_db() as conn:
            conn.execute(
                "INSERT INTO position_outcomes "
                "(execution_id, ticker, asset_class, entry_date, exit_date, "
                "entry_price, exit_price, return_pct, holding_days, exit_reason, "
                "spy_return_pct, alpha_pct, regime_at_entry, vix_at_entry, "
                "conviction_at_entry, sector) "
                "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
                (execution_id, ticker, asset_class, entry_date, exit_date,
                 entry_price, exit_price, return_pct, holding_days, exit_reason,
                 spy_return_pct, alpha_pct, regime_at_entry, vix_at_entry,
                 conviction_at_entry, sector),
            )
        print(f"[performance] Logged outcome: {ticker} {return_pct:+.2f}% "
              f"(alpha vs SPY: {alpha_pct:+.2f}%) | {holding_days}d")
    except Exception:
        print(f"[performance] log_position_outcome error for {ticker}:")
        traceback.print_exc()


def log_closure(
    run_date: str,
    ticker: str,
    asset_class: str,
    entry_price: float,
    exit_price: float,
    regime_at_entry: str = "",
    vix_at_entry: float = 0.0,
    conviction_at_entry: int = 0,
    sector: str = "",
    exit_reason: str = "pipeline_sell",
) -> None:
    """
    Record a position closure into position_outcomes so the performance analytics
    actually populate. Looks up the entry date and execution id from the most
    recent successful buy in execution_log (so holding_days and the FK link are
    filled) and computes the SPY benchmark return over the hold window.

    exit_price is the best mark available at close time (e.g. market_value/qty).
    It is an approximation of the eventual market-order fill; a later
    reconciliation job can overwrite it with the actual fill if desired.
    """
    try:
        with get_db() as conn:
            row = conn.execute(
                "SELECT id, run_date FROM execution_log "
                "WHERE ticker = ? AND action_taken = 'buy' "
                "AND order_id IS NOT NULL AND block_reason IS NULL "
                "ORDER BY id DESC LIMIT 1",
                (ticker,),
            ).fetchone()

        execution_id = row["id"] if row else -1
        entry_date   = row["run_date"] if row else run_date

        # Prefer the boss verdict recorded ON the entry date. The caller can only
        # supply values from TODAY's debate about the held ticker, but the
        # by-conviction-band analytics need the conviction/regime/sector as they
        # were when the position was opened.
        with get_db() as conn:
            entry_verdict = conn.execute(
                "SELECT conviction, sector, regime_at_entry FROM boss_verdicts "
                "WHERE ticker = ? AND run_date = ? ORDER BY id DESC LIMIT 1",
                (ticker, entry_date),
            ).fetchone()
        if entry_verdict:
            conviction_at_entry = int(entry_verdict["conviction"] or conviction_at_entry)
            sector              = entry_verdict["sector"] or sector
            regime_at_entry     = entry_verdict["regime_at_entry"] or regime_at_entry

        # get_spy_return returns a fraction; log_position_outcome wants percent.
        spy_return_pct = get_spy_return(entry_date, run_date) * 100.0

        log_position_outcome(
            execution_id=execution_id,
            ticker=ticker,
            asset_class=asset_class,
            entry_date=entry_date,
            exit_date=run_date,
            entry_price=entry_price,
            exit_price=exit_price,
            exit_reason=exit_reason,
            spy_return_pct=spy_return_pct,
            regime_at_entry=regime_at_entry,
            vix_at_entry=vix_at_entry,
            conviction_at_entry=conviction_at_entry,
            sector=sector,
        )
    except Exception:
        print(f"[performance] log_closure error for {ticker}:")
        traceback.print_exc()


# ── Analytics ─────────────────────────────────────────────────────────────────

def generate_performance_report() -> dict:
    """
    Compute full performance metrics from position_outcomes and boss_verdicts.
    Returns a dict. Safe to call with zero closed positions.
    """
    try:
        with get_db() as conn:
            rows = conn.execute(
                "SELECT * FROM position_outcomes ORDER BY exit_date"
            ).fetchall()

        if not rows:
            return {
                "total_trades":  0,
                "note":          "No closed trades yet.",
                "open_positions": _count_open_positions(),
            }

        import statistics
        returns = [r["return_pct"] for r in rows]
        alphas  = [r["alpha_pct"]  for r in rows]
        wins    = [r for r in rows if r["return_pct"] > 0]
        losses  = [r for r in rows if r["return_pct"] <= 0]

        avg_ret  = statistics.mean(returns)
        std_ret  = statistics.stdev(returns) if len(returns) > 1 else 0.0
        avg_hold = statistics.mean([r["holding_days"] for r in rows])
        sharpe   = (avg_ret / std_ret * (252 / max(avg_hold, 1)) ** 0.5) if std_ret > 0 else None

        # Attribution by sector and regime
        by_sector: dict[str, list] = {}
        by_regime:  dict[str, list] = {}

        # FIX: conviction bands corrected to match Boss Bot's 1–10 output scale.
        # Original bands (85-100, 70-84, etc.) assumed a 0-100 scale which meant
        # every trade landed in "0-49", making the breakdown useless.
        by_conviction: dict[str, list] = {"9-10": [], "7-8": [], "5-6": [], "1-4": []}

        for r in rows:
            s = r["sector"] or "Unknown"
            by_sector.setdefault(s, []).append(r["return_pct"])

            reg = r["regime_at_entry"] or "Unknown"
            by_regime.setdefault(reg, []).append(r["return_pct"])

            conv = int(r["conviction_at_entry"] or 0)
            if conv >= 9:
                by_conviction["9-10"].append(r["return_pct"])
            elif conv >= 7:
                by_conviction["7-8"].append(r["return_pct"])
            elif conv >= 5:
                by_conviction["5-6"].append(r["return_pct"])
            else:
                by_conviction["1-4"].append(r["return_pct"])

        def _agg(lst: list) -> Optional[dict]:
            if not lst:
                return None
            return {
                "trades":     len(lst),
                "win_rate":   round(sum(1 for x in lst if x > 0) / len(lst), 4),
                "avg_return": round(statistics.mean(lst), 4),
            }

        return {
            "total_trades":        len(rows),
            "open_positions":      _count_open_positions(),
            "win_rate":            round(len(wins) / len(rows), 4),
            "avg_return":          round(avg_ret, 4),
            "avg_winner":          round(statistics.mean([r["return_pct"] for r in wins]), 4) if wins else 0.0,
            "avg_loser":           round(statistics.mean([r["return_pct"] for r in losses]), 4) if losses else 0.0,
            "best_trade":          f"{max(rows, key=lambda r: r['return_pct'])['ticker']} ({max(returns):+.2f}%)",
            "worst_trade":         f"{min(rows, key=lambda r: r['return_pct'])['ticker']} ({min(returns):+.2f}%)",
            "total_pnl_note":      "See execution_log for dollar P&L",
            "sharpe_ratio":        round(sharpe, 3) if sharpe is not None else None,
            "avg_spy_same_period": round(statistics.mean([r["spy_return_pct"] for r in rows]), 4),
            "avg_alpha":           round(statistics.mean(alphas), 4),
            "by_sector":           {k: _agg(v) for k, v in by_sector.items()},
            "by_regime":           {k: _agg(v) for k, v in by_regime.items()},
            "by_conviction_band":  {k: _agg(v) for k, v in by_conviction.items() if v},
        }
    except Exception:
        print("[performance] generate_performance_report error:")
        traceback.print_exc()
        return {"error": "Performance report failed."}


def _count_open_positions() -> int:
    """Count tickers with more buys than closures (rough proxy for open positions)."""
    try:
        with get_db() as conn:
            result = conn.execute(
                "SELECT COUNT(*) as n FROM execution_log "
                "WHERE action_taken='buy' AND order_id IS NOT NULL AND block_reason IS NULL"
            ).fetchone()
            closed = conn.execute(
                "SELECT COUNT(*) as n FROM position_outcomes"
            ).fetchone()
            return max(0, (result["n"] if result else 0) - (closed["n"] if closed else 0))
    except Exception:
        return 0


def print_performance_report() -> None:
    r = generate_performance_report()
    if "error" in r:
        print(f"[performance] {r['error']}")
        return
    note = r.get("note", "")
    print(f"\n{'─'*56}")
    print(f"  RUNNING PERFORMANCE SUMMARY")
    print(f"{'─'*56}")
    if note:
        print(f"  {note}")
    else:
        print(f"  Closed trades:          {r.get('total_trades', 0):>10}")
        print(f"  Open positions:         {r.get('open_positions', 0):>10}")
        wr = r.get("win_rate")
        print(f"  Win rate:              {f'{wr:.0%}':>10}" if wr is not None else "  Win rate:                   N/A")
        ar = r.get("avg_return")
        print(f"  Avg return/trade:      {f'{ar:+.2f}%':>10}" if ar is not None else "  Avg return:                 N/A")
        sr = r.get("sharpe_ratio")
        print(f"  Sharpe (ann.):         {f'{sr:.2f}':>10}" if sr is not None else "  Sharpe:                     N/A")
        sp = r.get("avg_spy_same_period")
        al = r.get("avg_alpha")
        if sp is not None:
            print(f"  Avg SPY (windows):     {f'{sp:+.2f}%':>10}")
        if al is not None:
            print(f"  Avg alpha vs SPY:      {f'{al:+.2f}%':>10}")
        bands = r.get("by_conviction_band", {})
        if bands:
            print(f"\n  By Conviction Band (1-10 scale):")
            print(f"  {'Band':<10} {'Trades':>6}  {'Win%':>6}  {'Avg Ret':>8}")
            for band in ["9-10", "7-8", "5-6", "1-4"]:
                if band in bands and bands[band]:
                    b = bands[band]
                    print(f"  {band:<10} {b['trades']:>6}  {b['win_rate']:>5.0%}  {b['avg_return']:>+7.2f}%")
    print(f"{'─'*56}\n")


def get_spy_return(entry_date: str, exit_date: str) -> float:
    """
    Returns SPY price return over [entry_date, exit_date] using yfinance.
    Returns 0.0 if dates are invalid or the fetch fails.
    """
    try:
        d1 = datetime.strptime(entry_date, "%Y-%m-%d")
        d2 = datetime.strptime(exit_date,  "%Y-%m-%d")
        if d2 <= d1:
            return 0.0
        import yfinance as yf
        spy = yf.Ticker("SPY").history(start=entry_date, end=exit_date)
        if len(spy) >= 2:
            return float((spy["Close"].iloc[-1] - spy["Close"].iloc[0]) / spy["Close"].iloc[0])
        return 0.0
    except Exception:
        return 0.0


# Initialize on import
initialize_db()
