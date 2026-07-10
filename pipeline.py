"""
pipeline.py — Orchestrates Equity/Crypto Screeners, AI Debates, and Trade Execution.
"""

import json
import logging
import time
import traceback
from datetime import datetime
from pathlib import Path
import pandas as pd

import broker
import performance
from agent_config import BRIEFS_DIR, SCREENER_OUTPUT_DIR, VERDICTS_DIR
from allocator_agent import allocate
from debate_agent import run_full_debate
from judge_agent import judge_existing_positions
from research_agent import research_ticker
from safety_gate import safety_gate

_SAFETY_CONFIG = {
    "min_conviction":       5,
    "max_position_pct":     5.0,
    "max_crypto_pct":      10.0,
    "max_trades_per_day":   5,
    "max_drawdown_pct":    15.0,
    "min_cash_reserve_pct": 20.0,
}

log = logging.getLogger(__name__)

IGNORE_TICKERS = ["SPY"]

# Must match TOP_N in config.py so Pro users get verdicts for every displayed signal
MAX_EQUITY_CANDIDATES = 10
MAX_CRYPTO_CANDIDATES = 1

_VERDICT_MAP = {"enter": "bullish", "watchlist": "neutral", "pass": "bearish"}


def _upload_verdicts_to_supabase(boss_verdicts: dict, date_str: str) -> None:
    """Push agent debate verdicts to Supabase agent_verdicts table for Pro dashboard."""
    try:
        import os
        from supabase import create_client
        url = os.getenv("SUPABASE_URL")
        key = os.getenv("SUPABASE_SERVICE_ROLE_KEY")
        if not url or not key:
            return
        db = create_client(url, key)

        rows = []
        for ticker, v in boss_verdicts.items():
            # A fallback verdict means the LLM was unavailable — it is an outage
            # marker, not an opinion. Uploading it would render as "bearish" on
            # the Pro dashboard and misrepresent downtime as a signal.
            if v.get("is_fallback"):
                continue
            # Strip internal round data from raw_json to keep payload small
            raw = {k: val for k, val in v.items() if not k.startswith("_")}
            rows.append({
                "date": date_str,
                "ticker": ticker,
                "verdict": _VERDICT_MAP.get(v.get("verdict", "pass"), "neutral"),
                "conviction": v.get("conviction"),
                "bull_thesis": v.get("bull_reason"),
                "bear_thesis": v.get("bear_risk"),
                "boss_summary": v.get("rationale"),
                "raw_json": raw,
            })

        if rows:
            db.table("agent_verdicts").upsert(rows, on_conflict="date,ticker").execute()
            print(f"[pipeline] ✅ Uploaded {len(rows)} agent verdicts to Supabase.")
    except Exception as e:
        print(f"[pipeline] ⚠️  Supabase verdict upload failed (non-fatal): {e}")
def predebate_filter(screener_row: dict) -> bool: return float(screener_row.get("score", 0.0)) >= 0.45


def _read_rolling_ic() -> float:
    """Read the real rolling out-of-sample IC from the last walk-forward validation
    so the portfolio judge is given a truthful model-quality signal (was hardcoded
    to a fake 0.5). Returns 0.0 if the validation log is missing."""
    try:
        from config import VALIDATION_LOG
        with open(VALIDATION_LOG) as f:
            return float(json.load(f).get("rolling_ic_last3", 0.0))
    except Exception:
        return 0.0


def _is_actionable_exit(d: dict, decision: str) -> bool:
    """Deterministic guard on LLM judge output: only act on a SELL/REDUCE that is
    well-formed (right decision, a known ticker, and a non-empty rationale). This
    stops hallucinated or truncated verdicts from liquidating a real position;
    anything malformed is left as an implicit HOLD."""
    if not isinstance(d, dict) or d.get("decision") != decision:
        return False
    if not d.get("ticker") or d["ticker"] in IGNORE_TICKERS:
        return False
    if str(d.get("rationale", "")).strip() == "":
        return False
    if decision == "REDUCE":
        try:
            float(d.get("reduce_pct"))
        except (TypeError, ValueError):
            return False
    return True

def _load_screener_output(date_str: str, is_crypto=False) -> list[dict]:
    prefix = "crypto_screener_" if is_crypto else "screener_"
    path = Path(SCREENER_OUTPUT_DIR) / f"{prefix}{date_str}.csv"
    if not path.exists(): return []
    return pd.read_csv(path).to_dict("records")


def _compute_sector_weights(positions: list[dict], equity: float, screener_rows: list[dict]) -> dict:
    """
    Estimate current equity-sector exposure (% of portfolio) from held positions.
    The broker can't supply sectors, so we map tickers via today's screener rows,
    falling back to the cached fundamentals parquet. Best-effort: unknown sectors
    bucket into "Unknown". Feeds the allocator's 30% sector-concentration cap.
    """
    if equity <= 0:
        return {}
    sector_of: dict[str, str] = {}
    for r in (screener_rows or []):
        tk = r.get("ticker") or r.get("symbol")
        if tk and r.get("sector") and str(r.get("sector")).strip() not in ("", "nan", "Unknown"):
            sector_of[tk] = str(r["sector"])

    missing = [
        p["ticker"] for p in positions
        if p.get("asset_class", "equity") == "equity"
        and p["ticker"] not in sector_of and p["ticker"] not in IGNORE_TICKERS
    ]
    if missing:
        try:
            from config import FUNDAMENTALS_CACHE_PATH
            fdf = pd.read_parquet(FUNDAMENTALS_CACHE_PATH)
            if "sector" in fdf.columns:
                for tk in missing:
                    if tk in fdf.index:
                        s = fdf.loc[tk, "sector"]
                        if isinstance(s, str) and s.strip():
                            sector_of[tk] = s
        except Exception:
            pass

    weights: dict[str, float] = {}
    for p in positions:
        if p.get("asset_class", "equity") != "equity" or p["ticker"] in IGNORE_TICKERS:
            continue
        sec = sector_of.get(p["ticker"], "Unknown")
        weights[sec] = weights.get(sec, 0.0) + float(p["market_value"]) / equity * 100.0
    return weights

def run_pipeline() -> dict:
    try:
        date_str = datetime.now().strftime("%Y-%m-%d")
        print(f"\n{'═'*56}\n  WAR ROOM AGENT — {date_str}\n{'═'*56}\n")

        # 1. LOAD & SAMPLE SCREENERS (Equity + Crypto)
        equity_rows = _load_screener_output(date_str, is_crypto=False)
        crypto_rows = _load_screener_output(date_str, is_crypto=True)

        # Sort by score descending to guarantee deterministic top-N selection
        equity_rows = sorted(equity_rows, key=lambda r: float(r.get("score", 0)), reverse=True)
        crypto_rows = sorted(crypto_rows, key=lambda r: float(r.get("score", 0)), reverse=True)

        regime = str(equity_rows[0].get("regime", "Unknown")) if equity_rows else "Unknown"
        vix = float(equity_rows[0].get("vix", 20.0)) if equity_rows else 20.0

        screener_candidates = []

        # Equity: take top MAX_EQUITY_CANDIDATES by score, filtered for confidence.
        eq_pool = [
            r for r in equity_rows
            if (r.get("ticker") or r.get("symbol")) not in IGNORE_TICKERS
            and predebate_filter(r)
        ][:MAX_EQUITY_CANDIDATES]
        screener_candidates.extend(eq_pool)

        # Crypto: best available candidate (top 1)
        if crypto_rows:
            crypto_pick = dict(crypto_rows[0])
            crypto_pick["asset_class"] = "crypto"
            screener_candidates.append(crypto_pick)

        # 2. LOAD PORTFOLIO
        current_positions = broker.get_open_positions()
        portfolio_state = broker.get_portfolio_state_for_safety_gate()
        spy_pos = next((p for p in current_positions if p["ticker"] == "SPY"), None)
        portfolio_state["spy_value"] = float(spy_pos["market_value"]) if spy_pos else 0.0
        held_tickers = {p["ticker"] for p in current_positions if p["ticker"] not in IGNORE_TICKERS}

        # 3. RESEARCH & DEBATE
        research_pkg, boss_verdicts = {}, {}
        all_tickers = list(dict.fromkeys([r.get("ticker") or r.get("symbol") for r in screener_candidates] + list(held_tickers)))

        print("\n[pipeline] ── DEBATES ──────────────────────────────")
        for t in all_tickers:
            row = next((r for r in screener_candidates if (r.get("ticker") or r.get("symbol")) == t), None)
            pos = next((p for p in current_positions if p["ticker"] == t), None)

            research_pkg[t] = research_ticker(t, row, pos)

            verdict = run_full_debate(t, research_pkg[t], screener_row=row, held_position=pos)
            verdict["asset_class"] = row.get("asset_class", "equity") if row else pos.get("asset_class", "equity") if pos else "equity"
            verdict["regime_at_entry"] = regime
            boss_verdicts[t] = verdict

            performance.log_debate_transcript(
                date_str, t, verdict.get("asset_class", "equity"),
                verdict.get("_r1", {}), verdict.get("_r2", {}),
                verdict.get("_rebuttal"), verdict,
            )
            performance.log_boss_verdict(date_str, t, verdict)
            time.sleep(2)

        # 4. JUDGE & ALLOCATOR
        print("\n[pipeline] ── PORTFOLIO JUDGE & ALLOCATOR ────────────")
        held_debates = [v for k, v in boss_verdicts.items() if k in held_tickers]
        rolling_ic = _read_rolling_ic()
        judge_result = judge_existing_positions(held_debates, current_positions, portfolio_state.get("equity", 0.0), portfolio_state.get("cash", 0.0), regime, vix, rolling_ic, date_str)
        held_decisions_list = judge_result.get("held_decisions", [])
        
        # Populate real sector exposure so the allocator's sector cap counts
        # existing holdings, not just buys made within this run.
        portfolio_state["sector_weights"] = _compute_sector_weights(
            current_positions, portfolio_state.get("equity", 0.0), screener_candidates
        )
        alloc_decisions = allocate(boss_verdicts, portfolio_state, config=None, held_tickers=held_tickers, screener_rows=screener_candidates)

        # 5. EXECUTION
        print("\n[pipeline] ── EXECUTION ─────────────────────────────")
        order_results = []
        trades_this_run = 0
        broker.cancel_all_orders()

        # A. FULL SELLS
        for sell in [d for d in held_decisions_list if _is_actionable_exit(d, "SELL")]:
            t = sell["ticker"]
            pos = next((p for p in current_positions if p["ticker"] == t), None)
            if pos:
                res = broker.close_position(t, pos.get("asset_class", "equity"))
                res.update({"ticker": t, "decision": "SELL"})
                order_results.append(res)
                aclass = pos.get("asset_class", "equity")
                performance.log_execution(
                    date_str, t, aclass, "sell",
                    float(pos["market_value"]), res.get("order_id"),
                )
                # Record the closure so position_outcomes / analytics populate.
                # exit price ≈ current mark (market_value / qty).
                v   = boss_verdicts.get(t, {})
                qty = float(pos.get("qty") or 0.0)
                exit_px = (float(pos["market_value"]) / qty) if qty else float(pos.get("entry_price") or 0.0)
                performance.log_closure(
                    date_str, t, aclass,
                    entry_price=float(pos.get("entry_price") or 0.0),
                    exit_price=exit_px,
                    regime_at_entry=v.get("regime_at_entry", regime),
                    vix_at_entry=vix,
                    conviction_at_entry=int(v.get("conviction", 0) or 0),
                    sector=v.get("sector", ""),
                )
                print(f"  [pipeline] Submitted FULL SELL for {t}")

        # B. REDUCE (Dynamic Profit Taking)
        for red in [d for d in held_decisions_list if _is_actionable_exit(d, "REDUCE")]:
            t = red["ticker"]
            pos = next((p for p in current_positions if p["ticker"] == t), None)
            if pos:
                reduce_pct = min(max(float(red.get("reduce_pct", 50)), 1), 99)
                sell_val = float(pos["market_value"]) * (reduce_pct / 100)
                aclass = pos.get("asset_class", "equity")
                if aclass == "crypto": res = broker.submit_crypto_order(t, "sell", notional_usd=sell_val)
                else: res = broker.submit_equity_order(t, "sell", notional_usd=sell_val)
                res.update({"ticker": t, "decision": "REDUCE", "reduce_pct": reduce_pct})
                order_results.append(res)
                performance.log_execution(
                    date_str, t, aclass, f"reduce_{reduce_pct}pct",
                    sell_val, res.get("order_id"),
                )
                print(f"  [pipeline] Submitted REDUCE ({reduce_pct}%) for {t}")

        time.sleep(3)  # API pacing only. NOTE: pre-open sells are queued to the
                       # market open and do NOT settle here — the buy phase below
                       # cannot rely on freed cash. The SPY-liquidation step tops
                       # up buying power if the account is short.

        # C. LIQUIDATE SPY IF NEEDED
        buys = [d for d in alloc_decisions if d.get("side") == "buy"]
        total_buy_cost = sum(d["notional_usd"] for d in buys)
        mid_state = broker.get_portfolio_state_for_safety_gate()

        # Fail closed: if we cannot read reliable portfolio state, do not submit
        # any buys or macro sweeps this run. Sells (risk-reducing) already ran.
        if not mid_state.get("state_ok"):
            print("  [pipeline] ⚠️  Portfolio state unavailable — skipping all buys and macro sweep (failing closed).")
        else:
            shortfall = (total_buy_cost + (mid_state["equity"] * 0.02)) - mid_state["cash"]

            if buys and shortfall > 10:
                spy_pos_mid = next((p for p in broker.get_open_positions() if p["ticker"] == "SPY"), None)
                if spy_pos_mid:
                    sell_amt = min(shortfall, float(spy_pos_mid["market_value"]))
                    res = broker.submit_equity_order("SPY", "sell", notional_usd=sell_amt)
                    print(f"  [pipeline] Liquidating ${sell_amt:,.0f} SPY for buys.")
                    time.sleep(3)

            # D. BUYS (safety gate enforced before every order)
            # trades_today must include trades already filled today (from the
            # broker) PLUS trades this run — never reset to this run's count.
            base_trades = int(mid_state.get("trades_today", 0))
            equity      = float(mid_state.get("equity", 0.0))
            gate_portfolio = {**mid_state, "trades_today": base_trades + trades_this_run}
            for dec in buys:
                t, aclass = dec["ticker"], dec.get("asset_class", "equity")
                gate = safety_gate(dec, gate_portfolio, _SAFETY_CONFIG)
                if not gate["approved"]:
                    print(f"  [pipeline] BLOCKED {t}: {gate['block_reason']}")
                    performance.log_execution(
                        date_str, t, aclass, "blocked", dec["notional_usd"],
                        block_reason=gate["block_reason"],
                    )
                    continue
                if gate["warnings"]:
                    print(f"  [pipeline] WARN {t}: {gate['warnings']}")

                # Enforce the gate's final size. It may have shrunk the position
                # (Rule 4 position cap / Rule 8 cash-floor protection); honor the
                # smaller of the allocator's liquidity-aware notional and the
                # gate-approved size so we never submit an oversized order.
                gate_notional = round(gate["final_size_pct"] / 100.0 * equity, 2) if equity > 0 else dec["notional_usd"]
                final_notional = min(float(dec["notional_usd"]), gate_notional)
                if final_notional < 1.0:
                    print(f"  [pipeline] SKIPPED {t}: gate-adjusted size negligible (${final_notional:.2f})")
                    continue

                if aclass == "crypto": res = broker.submit_crypto_order(t, "buy", notional_usd=final_notional)
                else: res = broker.submit_equity_order(t, "buy", notional_usd=final_notional)
                res.update({"ticker": t, "decision": "BUY"})
                order_results.append(res)
                performance.log_execution(
                    date_str, t, aclass, "buy", final_notional,
                    res.get("order_id"), warnings=gate["warnings"],
                )
                trades_this_run += 1
                gate_portfolio["trades_today"] = base_trades + trades_this_run
                print(f"  [pipeline] BUY {t} (${final_notional:,.0f})")

            time.sleep(3)

            # E. MACRO SWEEP
            final_state = broker.get_portfolio_state_for_safety_gate()
            if not final_state.get("state_ok"):
                print("  [pipeline] ⚠️  Portfolio state unavailable — skipping macro sweep.")
            else:
                target_buffer = final_state["equity"] * 0.02
                if judge_result.get("reserve_asset", "CASH") == "SPY":
                    sweep_amt = final_state["cash"] - target_buffer
                    if sweep_amt > 10:
                        res = broker.submit_equity_order("SPY", "buy", notional_usd=sweep_amt)
                        print(f"  [pipeline] Swept ${sweep_amt:,.0f} into SPY.")
                elif judge_result.get("reserve_asset", "CASH") == "CASH":
                    if any(p["ticker"] == "SPY" for p in broker.get_open_positions()):
                        broker.close_position("SPY", "equity")
                        print("  [pipeline] Liquidated SPY to cash reserve.")

        # Save outputs locally
        verdict_path = Path(VERDICTS_DIR) / f"verdicts_{date_str}.json"
        with open(verdict_path, "w") as f: json.dump({"date": date_str, "boss_verdicts": boss_verdicts, "allocations": alloc_decisions}, f, indent=2)

        # Upload verdicts to Supabase for Pro dashboard display
        _upload_verdicts_to_supabase(boss_verdicts, date_str)

        print(f"\n{'═'*56}\n  WAR ROOM COMPLETE — {date_str}\n{'═'*56}")

        return {"status": "success"}

    except Exception:
        traceback.print_exc()
        return {"error": "Unhandled exception"}

if __name__ == "__main__":
    run_pipeline()