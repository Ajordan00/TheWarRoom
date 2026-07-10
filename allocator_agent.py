"""
allocator_agent.py — Agentic Capital Allocator with Deterministic Safety Net.

Uses an LLM to decide optimal portfolio weightings based on the Boss Bot's conviction,
then passes the decisions through a strict Python safety net to enforce liquidity limits,
sector caps, and crypto caps.
"""

import json
import traceback
from typing import Optional

from llm_client import call_llm
from model_routing import get_model_for_agent

# ── Constraints (The Safety Net) ──────────────────────────────────────────────
SECTOR_CAP_PCT      = 30.0
CRYPTO_EXPOSURE_CAP = 10.0
CASH_RESERVE_PCT    = 20.0
MAX_POSITION_PCT    = 5.0
MAX_CRYPTO_POS_PCT  = 2.0
MIN_CONVICTION      = 5
MIN_ORDER_USD       = 10.0

_ALLOCATOR_SYSTEM = """You are the Head of Capital Allocation.
Your job is to determine the exact percentage of total portfolio equity to allocate to new stock/crypto picks.
You will be given:
1. The Total Portfolio Equity.
2. A list of Boss Bot verdicts (only 'enter' signals).
3. Current sector/crypto exposures.

Rules:
1. Max single equity position: 5%.
2. Max single crypto position: 2%.
3. Total crypto cap: 10%.
4. Max sector concentration: 30%.
5. Higher conviction picks should receive heavier weightings.

Output ONLY valid JSON matching this schema:
{
  "allocations": [
    {"ticker": "VRT", "allocation_pct": 4.5, "reason": "High conviction tech play"}
  ]
}"""

def allocate(
    boss_verdicts: dict[str, dict],
    portfolio_state: dict,
    config: Optional[dict] = None,
    held_tickers: Optional[set] = None,
    screener_rows: Optional[list[dict]] = None,
) -> list[dict]:
    
    cfg = config or {}
    held = held_tickers or set()
    decisions: list[dict] = []

    # 1. Calculate Purchasing Power
    portfolio_value = float(portfolio_state.get("portfolio_value", 100_000))
    hard_cash       = float(portfolio_state.get("cash", portfolio_value))
    spy_value       = float(portfolio_state.get("spy_value", 0.0))
    total_liquidity = hard_cash + spy_value

    cash_floor = portfolio_value * (cfg.get("min_cash_reserve_pct", CASH_RESERVE_PCT) / 100)
    spendable  = max(0.0, total_liquidity - cash_floor)

    if spendable < MIN_ORDER_USD:
        return [] # Out of purchasing power

    # 2. Filter Candidates
    buy_candidates = []
    for ticker, verdict in boss_verdicts.items():
        if verdict.get("verdict") == "enter" and not verdict.get("is_fallback") and ticker not in held:
            if int(verdict.get("conviction", 0)) >= cfg.get("min_conviction", MIN_CONVICTION):
                buy_candidates.append(verdict)

    if not buy_candidates:
        return []

    # 3. Call the LLM (The Brain)
    user_prompt = (
        f"PORTFOLIO EQUITY: ${portfolio_value:,.0f}\n"
        f"AVAILABLE LIQUIDITY: ${spendable:,.0f}\n"
        f"CURRENT CRYPTO EXPOSURE: {portfolio_state.get('crypto_exposure_pct', 0)}%\n"
        f"CURRENT SECTOR WEIGHTS: {json.dumps(portfolio_state.get('sector_weights', {}))}\n\n"
        f"NEW APPROVED PICKS:\n{json.dumps(buy_candidates, indent=2)}"
    )

    print("  [allocator] Agent determining optimal allocations...")
    model_config = get_model_for_agent("Boss")
    llm_result = call_llm(_ALLOCATOR_SYSTEM, user_prompt, model_config=model_config, label="AllocatorAgent")
    
    raw_allocs = llm_result.get("allocations", [])

    # 4. The Deterministic Safety Net (The Brakes)
    sector_weights = dict(portfolio_state.get("sector_weights", {}))
    crypto_pct = float(portfolio_state.get("crypto_exposure_pct", 0.0))

    screener_sector = {r.get("ticker", r.get("symbol", "")): r.get("sector", "Unknown") for r in (screener_rows or [])}

    for alloc in raw_allocs:
        ticker = alloc.get("ticker")
        desired_pct = float(alloc.get("allocation_pct", 0))
        verdict = boss_verdicts.get(ticker, {})
        
        if not verdict: continue
        
        asset_class = verdict.get("asset_class", "equity")
        sector = screener_sector.get(ticker) or verdict.get("sector", "Unknown")
        
        # Guardrail: Position Size Caps
        max_allowed_pct = cfg.get("max_crypto_single_position_pct", MAX_CRYPTO_POS_PCT) if asset_class == "crypto" else cfg.get("max_position_pct", MAX_POSITION_PCT)

        # Guardrail: Risk agent's position_size_pct is a HARD CEILING. The Boss
        # verdict already clamped it to the Risk agent's recommendation; the
        # allocator must never size above it (risk_score 10 -> 0% -> skip).
        risk_ceiling = verdict.get("position_size_pct")
        risk_ceiling = float(risk_ceiling) if risk_ceiling is not None else max_allowed_pct

        approved_pct = min(desired_pct, max_allowed_pct, risk_ceiling)

        # Guardrail: Sector & Crypto Caps
        if asset_class == "equity":
            cur_sector = float(sector_weights.get(sector, 0.0))
            if cur_sector + approved_pct > cfg.get("sector_cap_pct", SECTOR_CAP_PCT):
                approved_pct = cfg.get("sector_cap_pct", SECTOR_CAP_PCT) - cur_sector
        elif asset_class == "crypto":
            if crypto_pct + approved_pct > cfg.get("crypto_exposure_cap", CRYPTO_EXPOSURE_CAP):
                approved_pct = cfg.get("crypto_exposure_cap", CRYPTO_EXPOSURE_CAP) - crypto_pct

        if approved_pct <= 0:
            continue

        # Calculate absolute dollars and check liquidity
        notional = (approved_pct / 100.0) * portfolio_value
        notional = min(notional, spendable)

        if notional < cfg.get("min_order_usd", MIN_ORDER_USD):
            continue

        decisions.append({
            "ticker":       ticker,
            "side":         "buy",
            "asset_class":  asset_class,
            "notional_usd": round(notional, 2),
            "size_pct":     round(approved_pct, 2),
            "conviction":   verdict.get("conviction", 0),
            "thesis":       verdict.get("thesis", ""),
            "sector":       sector,
            "llm_reason":   alloc.get("reason", "")
        })

        spendable -= notional
        if asset_class == "crypto":
            crypto_pct += approved_pct
        else:
            sector_weights[sector] = sector_weights.get(sector, 0.0) + approved_pct

    return decisions