"""
judge_agent.py — Portfolio manager judge for taking profits and managing macros.
"""

import json
import traceback
from llm_client import call_llm
from model_routing import get_model_for_agent

_PORTFOLIO_JUDGE_SYSTEM = """You are the Portfolio Manager.
Your role:
1. Decide HOLD, SELL, or REDUCE for each currently held tactical position.
   - Use SELL to completely close a broken thesis.
   - Use REDUCE to take partial profits on a stock that has run up significantly.
2. Decide the macro `reserve_asset` ("SPY" or "CASH").

For each position, return the decision, rationale, conviction (1-10, matching the rest of the war room), and IF REDUCE, provide a `reduce_pct` (1-99) indicating what percentage of the position to sell.

JSON format:
{
  "held_decisions": [
    {"ticker": "SYM", "decision": "REDUCE", "reduce_pct": 50, "rationale": "Taking half off the table after a 15% run", "conviction": 7}
  ],
  "reserve_asset": "SPY",
  "is_fallback": false
}"""

def judge_existing_positions(
    held_debates: list[dict], current_positions: list[dict], portfolio_equity: float,
    cash: float, regime: str, vix: float, rolling_auc: float, date: str
) -> dict:
    tactical_positions = [p for p in current_positions if p.get("ticker") != "SPY"]

    try:
        if any(v.get("is_fallback") for v in held_debates if isinstance(v, dict)):
            return {"held_decisions": [{"ticker": p["ticker"], "decision": "HOLD", "conviction": 5} for p in tactical_positions], "reserve_asset": "CASH"}

        user = (
            f"DATE: {date} | REGIME: {regime} | VIX: {vix:.1f} | MODEL IC (rolling OOS): {rolling_auc:.3f}\n"
            f"PORTFOLIO: ${portfolio_equity:,.0f} equity | ${cash:,.0f} cash\n\n"
            f"POSITIONS:\n{json.dumps(tactical_positions, indent=2)}\n\n"
            f"DEBATES:\n{json.dumps([{k: v for k,v in d.items() if not str(k).startswith('_')} for d in held_debates if isinstance(d, dict)], indent=2)}"
        )

        print("  [judge] Evaluating existing portfolio (Hold/Sell/Reduce)...")
        result = call_llm(_PORTFOLIO_JUDGE_SYSTEM, user, model_config=get_model_for_agent("Boss"), label="PortfolioJudge")

        if "reserve_asset" not in result: result["reserve_asset"] = "CASH"
        return result

    except Exception:
        traceback.print_exc()
        return {"held_decisions": [{"ticker": p["ticker"], "decision": "HOLD", "conviction": 5} for p in tactical_positions], "reserve_asset": "CASH", "is_fallback": True}
