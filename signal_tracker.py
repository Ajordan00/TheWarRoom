"""
signal_tracker.py — Follow-forward performance tracking for published signals.

The honest SaaS metric: "what happened AFTER we published each pick" —
independent of whether the paper-trading bot acted on it.

For every published signal (top-15 screener output per eval date) this job:
  1. Registers the pick in the Supabase `signals` table (idempotent,
     ignore-duplicates so existing rows/narratives are never overwritten).
  2. Computes realized forward returns at 5d / 21d / 63d trading-day horizons,
     plus SPY over the identical window and the resulting alpha.
  3. Rewrites `signal_performance` rows for those signals (delete-then-insert,
     idempotent against the existing schema — no unique constraint required).

Return convention: CLOSE of the first trading day >= publication date, to
CLOSE of the horizon-end day. Signals publish pre-open (06:30 ET), so this is
what a subscriber acting the same day could roughly replicate. Only matured
horizons are written; recent signals fill in as time passes.

Sources of published picks (union):
  - Local `outputs/screener_YYYY-MM-DD.csv` files (the exact published artifact)
  - Supabase `signals` rows with rank <= TOP_PICKS for dates without a CSV

Run daily after the close (master_scheduler) or manually:  python signal_tracker.py
Safe to re-run any number of times.
"""

import json
import os
import re
from datetime import datetime
from pathlib import Path

import numpy as np
import pandas as pd
from dotenv import load_dotenv

load_dotenv(dotenv_path=Path(__file__).parent / ".env")

OUTPUT_DIR = Path(__file__).parent / "outputs"
HORIZONS   = [5, 21, 63]          # trading days
TOP_PICKS  = 15                   # published picks per day (config.TOP_N)
BENCH      = "SPY"


# ── Pick loading ──────────────────────────────────────────────────────────────

def _shap_json_from_csv_row(row: dict) -> dict:
    payload = {"positive": [], "negative": []}
    for i in (1, 2, 3):
        pf, ps = row.get(f"pos_driver_{i}"), row.get(f"pos_shap_{i}", 0.0)
        nf, ns = row.get(f"neg_driver_{i}"), row.get(f"neg_shap_{i}", 0.0)
        if pf and str(pf) != "—":
            payload["positive"].append({"feat": str(pf), "val": float(ps)})
        if nf and str(nf) != "—":
            payload["negative"].append({"feat": str(nf), "val": float(ns)})
    return payload


def load_local_csv_picks() -> pd.DataFrame:
    """Published top-15 picks from local screener CSVs."""
    frames = []
    for path in sorted(OUTPUT_DIR.glob("screener_*.csv")):
        m = re.search(r"screener_(\d{4}-\d{2}-\d{2})\.csv$", path.name)
        if not m:
            continue
        try:
            df = pd.read_csv(path)
        except Exception:
            continue
        if df.empty or "ticker" not in df.columns:
            continue
        df["date"] = m.group(1)
        frames.append(df)
    if not frames:
        return pd.DataFrame()
    picks = pd.concat(frames, ignore_index=True)
    picks = picks[picks["rank"] <= TOP_PICKS]
    return picks


def _get_supabase():
    url = os.getenv("SUPABASE_URL")
    key = os.getenv("SUPABASE_SERVICE_ROLE_KEY")
    if not url or not key:
        return None
    from supabase import create_client
    return create_client(url, key)


def load_supabase_picks(db, exclude_dates: set[str]) -> pd.DataFrame:
    """Published picks already registered in Supabase `signals` for dates that
    have no local CSV (e.g. days the screener ran on Railway only)."""
    rows, page, page_size = [], 0, 1000
    while True:
        resp = (
            db.table("signals")
            .select("date,ticker,score,rank,sector,regime,vix")
            .lte("rank", TOP_PICKS)
            .order("date", desc=False)
            .range(page * page_size, (page + 1) * page_size - 1)
            .execute()
        )
        batch = resp.data or []
        rows.extend(batch)
        if len(batch) < page_size:
            break
        page += 1
    df = pd.DataFrame(rows)
    if df.empty:
        return df
    return df[~df["date"].astype(str).isin(exclude_dates)]


# ── Price data ────────────────────────────────────────────────────────────────

def fetch_close_prices(tickers: list[str], start: str) -> pd.DataFrame:
    """Adjusted daily closes for tickers + SPY, indexed by trading date."""
    import yfinance as yf

    symbols = sorted(set(tickers) | {BENCH})
    raw = yf.download(symbols, start=start, auto_adjust=True, progress=False, threads=True)
    closes = raw["Close"] if isinstance(raw.columns, pd.MultiIndex) else raw[["Close"]].rename(columns={"Close": symbols[0]})
    closes.index = pd.to_datetime(closes.index)
    return closes.sort_index()


# ── Return computation ────────────────────────────────────────────────────────

def compute_forward_returns(picks: pd.DataFrame, closes: pd.DataFrame) -> pd.DataFrame:
    """One row per (date, ticker, horizon) for every matured horizon."""
    trading_days = closes.index
    records = []

    for _, pick in picks.iterrows():
        ticker   = str(pick["ticker"])
        sig_date = pd.Timestamp(str(pick["date"]))
        if ticker not in closes.columns:
            continue

        # Entry: first trading day on/after publication (handles weekend runs).
        entry_candidates = trading_days[trading_days >= sig_date]
        if len(entry_candidates) == 0:
            continue
        entry_pos = trading_days.get_loc(entry_candidates[0])

        series     = closes[ticker]
        spy_series = closes[BENCH]
        entry_px   = series.iloc[entry_pos]
        spy_entry  = spy_series.iloc[entry_pos]
        if pd.isna(entry_px) or pd.isna(spy_entry) or entry_px <= 0:
            continue

        for horizon in HORIZONS:
            exit_pos = entry_pos + horizon
            if exit_pos >= len(trading_days):
                continue  # not matured yet
            exit_px  = series.iloc[exit_pos]
            spy_exit = spy_series.iloc[exit_pos]
            if pd.isna(exit_px) or pd.isna(spy_exit):
                continue

            realized = float(exit_px / entry_px - 1.0)
            spy_ret  = float(spy_exit / spy_entry - 1.0)

            window = series.iloc[entry_pos:exit_pos + 1].pct_change().dropna()
            sharpe = None
            if len(window) > 1 and window.std() > 0:
                sharpe = float(window.mean() / window.std() * np.sqrt(252))

            records.append({
                "date":            str(pick["date"]),
                "ticker":          ticker,
                "rank":            int(pick.get("rank", 0) or 0),
                "eval_horizon":    horizon,
                "realized_return": round(realized, 6),
                "realized_sharpe": round(sharpe, 4) if sharpe is not None else None,
                "spy_return":      round(spy_ret, 6),
                "alpha":           round(realized - spy_ret, 6),
            })

    return pd.DataFrame(records)


# ── Supabase writes ───────────────────────────────────────────────────────────

def register_signals(db, csv_picks: pd.DataFrame) -> None:
    """Insert historical CSV picks into `signals`. ignore_duplicates so rows
    already present (including any future narrative content) are untouched."""
    if csv_picks.empty:
        return
    rows = []
    for _, r in csv_picks.iterrows():
        rows.append({
            "date":      str(r["date"]),
            "ticker":    str(r["ticker"]),
            "score":     float(r["score"]) if pd.notna(r.get("score")) else None,
            "rank":      int(r["rank"]) if pd.notna(r.get("rank")) else None,
            "sector":    str(r.get("sector")) if pd.notna(r.get("sector")) else None,
            "regime":    str(r.get("regime")) if pd.notna(r.get("regime")) else None,
            "vix":       float(r.get("vix")) if pd.notna(r.get("vix")) else None,
            "shap_json": _shap_json_from_csv_row(r),
        })
    for i in range(0, len(rows), 500):
        db.table("signals").upsert(
            rows[i:i + 500], on_conflict="date,ticker", ignore_duplicates=True
        ).execute()
    print(f"[tracker] Registered {len(rows)} historical picks in signals (existing rows untouched).")


def fetch_signal_ids(db, dates: list[str]) -> dict[tuple[str, str], int]:
    """Map (date, ticker) -> signals.id for the dates we're tracking."""
    ids: dict[tuple[str, str], int] = {}
    for i in range(0, len(dates), 50):
        resp = (
            db.table("signals")
            .select("id,date,ticker")
            .in_("date", dates[i:i + 50])
            .execute()
        )
        for row in resp.data or []:
            ids[(str(row["date"]), str(row["ticker"]))] = row["id"]
    return ids


def write_performance(db, perf: pd.DataFrame, id_map: dict) -> int:
    """Delete-then-insert per signal_id batch — idempotent without needing a
    unique constraint on the existing signal_performance schema."""
    perf = perf.copy()
    perf["signal_id"] = perf.apply(lambda r: id_map.get((r["date"], r["ticker"])), axis=1)
    missing = perf["signal_id"].isna().sum()
    if missing:
        print(f"[tracker] ⚠️  {missing} computed rows have no signals id — skipped.")
    perf = perf.dropna(subset=["signal_id"])
    if perf.empty:
        return 0

    all_ids = sorted({int(v) for v in perf["signal_id"]})
    for i in range(0, len(all_ids), 100):
        db.table("signal_performance").delete().in_("signal_id", all_ids[i:i + 100]).execute()

    payload = [
        {
            "signal_id":       int(r["signal_id"]),
            "eval_horizon":    int(r["eval_horizon"]),
            "realized_return": r["realized_return"],
            "realized_sharpe": r["realized_sharpe"],
            "spy_return":      r["spy_return"],
            "alpha":           r["alpha"],
        }
        for _, r in perf.iterrows()
    ]
    for i in range(0, len(payload), 500):
        db.table("signal_performance").insert(payload[i:i + 500]).execute()
    return len(payload)


# ── Summary ───────────────────────────────────────────────────────────────────

def print_summary(perf: pd.DataFrame) -> None:
    if perf.empty:
        print("[tracker] No matured signals to summarize.")
        return
    print(f"\n{'─'*64}\n  PUBLISHED-SIGNAL TRACK RECORD (close-to-close vs SPY)\n{'─'*64}")
    print(f"  {'Horizon':<9}{'N':>5}{'Hit%':>8}{'AvgRet':>9}{'AvgAlpha':>10}{'Alpha>0':>9}")
    for h in HORIZONS:
        seg = perf[perf["eval_horizon"] == h]
        if seg.empty:
            continue
        print(f"  {str(h)+'d':<9}{len(seg):>5}"
              f"{(seg['realized_return'] > 0).mean():>8.0%}"
              f"{seg['realized_return'].mean():>9.2%}"
              f"{seg['alpha'].mean():>10.2%}"
              f"{(seg['alpha'] > 0).mean():>9.0%}")
    top = perf[perf["rank"] <= 5]
    if not top.empty:
        print(f"\n  Top-5 ranked picks only: avg alpha "
              + "  |  ".join(f"{h}d {top[top['eval_horizon']==h]['alpha'].mean():+.2%}"
                             for h in HORIZONS if not top[top["eval_horizon"] == h].empty))
    print(f"{'─'*64}\n")


# ── Entry point ───────────────────────────────────────────────────────────────

def run_tracker() -> pd.DataFrame:
    print(f"\n{'═'*64}\n  SIGNAL FOLLOW-FORWARD TRACKER — {datetime.today():%Y-%m-%d}\n{'═'*64}")

    csv_picks = load_local_csv_picks()
    csv_dates = set(csv_picks["date"].astype(str)) if not csv_picks.empty else set()
    print(f"[tracker] Local CSVs: {len(csv_picks)} picks across {len(csv_dates)} dates.")

    db = _get_supabase()
    sb_picks = pd.DataFrame()
    if db is not None:
        try:
            sb_picks = load_supabase_picks(db, exclude_dates=csv_dates)
            print(f"[tracker] Supabase-only picks: {len(sb_picks)}.")
        except Exception as e:
            print(f"[tracker] ⚠️  Supabase pick fetch failed ({e}) — continuing with CSVs only.")
    else:
        print("[tracker] Supabase creds missing — computing locally, no upload.")

    cols  = ["date", "ticker", "rank", "score"]
    picks = pd.concat(
        [df[[c for c in cols if c in df.columns]] for df in (csv_picks, sb_picks) if not df.empty],
        ignore_index=True,
    ) if (not csv_picks.empty or not sb_picks.empty) else pd.DataFrame()
    if picks.empty:
        print("[tracker] Nothing to track.")
        return pd.DataFrame()
    picks = picks.drop_duplicates(subset=["date", "ticker"])

    start = (pd.Timestamp(picks["date"].min()) - pd.Timedelta(days=7)).strftime("%Y-%m-%d")
    print(f"[tracker] Fetching prices for {picks['ticker'].nunique()} tickers + SPY since {start}…")
    closes = fetch_close_prices(picks["ticker"].unique().tolist(), start)

    perf = compute_forward_returns(picks, closes)
    print(f"[tracker] Computed {len(perf)} matured (signal, horizon) return rows.")
    print_summary(perf)

    if db is not None and not perf.empty:
        try:
            register_signals(db, csv_picks)
            id_map  = fetch_signal_ids(db, sorted(set(perf["date"])))
            written = write_performance(db, perf, id_map)
            print(f"[tracker] ✅ {written} rows written to signal_performance.")
        except Exception as e:
            print(f"[tracker] ⚠️  Supabase write failed: {e}")

    return perf


if __name__ == "__main__":
    run_tracker()
