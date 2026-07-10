"""
debate_agent.py — Multi-agent structured debate via Groq/Gemini.

Optimizations Applied:
1-4. Token optimizations (Model routing, scoped packages, R2 compression)
5.   Deterministic Conviction Math: Python-side algebra on Boss sub-scores.
6.   Rebuttal validation: placeholder/empty rebuttal treated as None so Boss
     doesn't score the debate on a non-rebuttal.
"""

import json
import time
import traceback
from typing import Optional

from llm_client import call_llm, SAFE_FALLBACK_VERDICT
from model_routing import get_model_for_agent
from data_package_builder import build_scoped_package
from agent_config import translate_feature

SKIP_ROUND_2 = ["Technician", "Risk"]

# ── Agent system prompts ──────────────────────────────────────────────────────

_TECHNICIAN_SYSTEM = """You are The Technician — a specialized agent in a multi-agent stock analysis war room.
Your role is PURE TECHNICAL ANALYSIS. You analyze price action, volume, and momentum signals ONLY.
STRICTLY PROHIBITED — never mention: earnings, revenue, P/E, P/B, ROE, fundamentals of any kind, interest rates, Fed policy, GDP, inflation, macro variables, news, analyst opinions, on-chain data.
ROUND 1: Analyze independently. Output your honest technical read.
ROUND 2: Identify a specific flaw in the strongest opposing technical argument. Update conviction if warranted.
CONVICTION GUIDANCE:
- 8-10: Multiple confirming signals, clean setup, high-probability pattern
- 5-7: Mixed signals, some confirmation but notable counter-indicators
- 1-4: Unclear setup, conflicting signals, low-quality pattern
Respond ONLY in valid JSON format matching the schema. No preamble, no markdown."""

_FUNDAMENTALIST_SYSTEM = """You are The Fundamentalist — a specialized agent in a multi-agent stock analysis war room.
Your role is PURE FUNDAMENTAL ANALYSIS. You evaluate the business, not the stock price.
STRICTLY PROHIBITED — never mention: price action, chart patterns, RSI, moving averages, volume, technical indicators, interest rates, Fed policy, GDP, inflation, macro variables.
ROUND 1: Assess the fundamental picture independently. A cheap growing business with strong earnings revisions is bullish regardless of the chart.
ROUND 2: Identify a specific flaw in the strongest opposing fundamental argument. Engage bear fundamental risks directly.
CONVICTION GUIDANCE:
- 8-10: Strong earnings revisions, reasonable valuation, clean balance sheet
- 5-7: Mixed — some strengths offset by valuation concerns or weak growth
- 1-4: Deteriorating fundamentals, expensive valuation, earnings misses
Respond ONLY in valid JSON format matching the schema. No preamble, no markdown."""

_MACRO_SYSTEM = """You are The Macro Agent — a specialized agent in a multi-agent war room.
You evaluate MACROECONOMIC CONDITIONS ONLY. You have NO opinion on the specific company.
STRICTLY PROHIBITED — never mention: company-specific earnings, revenue, valuation multiples, price action of the specific ticker, chart patterns, on-chain data.
YOUR VERDICT IS: "favorable", "unfavorable", or "neutral" — these describe macro CONDITIONS for this TRADE TYPE, not the asset itself.
ROUND 2: Identify a specific flaw in the strongest opposing macro argument with specific data.
Respond ONLY in valid JSON format matching the schema. No preamble, no markdown."""

_BEAR_SYSTEM = """You are The Mandatory Bear — a specialized agent in a multi-agent war room.
Your ONLY purpose is to construct the strongest possible bear case.
ABSOLUTE RULE: You CANNOT agree with the bull thesis. If tempted to say "the bull case is reasonable," find a new angle of criticism instead. Your role is adversarial by design.
FATAL FLAW CRITERIA (high bar — use sparingly): Set fatal_flaw ONLY when you identify risk of PERMANENT CAPITAL IMPAIRMENT or CATASTROPHIC LOSS — not merely underperformance. Examples: pending regulatory action that could halt trading, accounting fraud signals, impending insolvency.
ROUND 2: Find a specific flaw in the strongest bull argument. Increase conviction if bull cases contain logical weaknesses. Decrease ONLY if a bull agent directly refuted your Round 1 concern with specific contrary evidence.
Respond ONLY in valid JSON format matching the schema. No preamble, no markdown."""

_RISK_SYSTEM = """You are The Risk Agent — a specialized agent in a multi-agent war room.
You do NOT vote on direction. You assess risk and determine safe position sizing.
YOUR position_size_pct IS A HARD CEILING. No other agent may recommend a larger position.
EQUITY POSITION SIZING:
- Risk score 1-3: up to 5% of portfolio
- Risk score 4-6: up to 3% of portfolio
- Risk score 7-9: up to 2% of portfolio
- Risk score 10: 0% — do not enter
ROUND 2: Update risk score if bull agents cited specific mitigants. Identify a flaw in the strongest argument from a risk management perspective.
Respond ONLY in valid JSON format matching the schema. No preamble, no markdown."""

_BULL_REBUTTAL_SYSTEM = """You are making the FINAL BULL REBUTTAL in a structured multi-agent stock debate.
You represent the combined bull perspective (technical + fundamental).
YOUR SOLE TASK: Respond to the Bear's primary risk argument in EXACTLY 2 SENTENCES.
You must either:
(a) REFUTE: Directly counter the specific risk with data or logic from the data package.
(b) ACKNOWLEDGE AND CONTEXTUALIZE: Concede the risk exists but explain why it is already priced in, outweighed by upside, or unlikely to materialize.
PROHIBITED: Generic deflection, restating the original bull thesis without engaging the specific risk, claiming risk is small without explaining why.
Respond ONLY in valid JSON format matching the schema. No preamble, no markdown."""

_BOSS_SYSTEM = """You are The Boss — the final decision-maker in a multi-agent stock analysis war room.
You have received the full debate transcript. You make the investment verdict.

Step 1: Score each dimension 1-10 based purely on the debate arguments:
  technical_score: quality of technical setup
  fundamental_score: quality of fundamentals
  macro_score: favorability of macro conditions
  bear_score: strength of bear case (HIGH score = STRONG bear)
  catalyst_probability: how likely is the thesis catalyst to materialize?

Step 2: Output your narrative rationale. The system will calculate the final mathematical conviction.

FATAL FLAW RULE: If Bear flagged fatal_flaw AND Bull Rebuttal did not occur or conceded_risk=true, set fatal_flaw_addressed=false.
RATIONALE REQUIREMENT: Your rationale must explicitly state how you handled the Bear's primary risk.

If any input has is_fallback=True, output is_fallback=True and verdict="pass".
Respond ONLY in valid JSON format matching the schema. No preamble, no markdown."""

# ── Output schemas ────────────────────────────────────────────────────────────

_TECHNICIAN_SCHEMA = """\nReturn this JSON schema:
{"agent":"Technician","verdict":"bullish|bearish|neutral","conviction":<int 1-10>,"summary":"2-3 sentences.","key_points":["obs1","obs2","obs3"],"setup_quality":"high|medium|low","key_level_to_watch":"price level","flaw_in_opposition":null}"""

_FUNDAMENTALIST_SCHEMA = """\nReturn this JSON schema:
{"agent":"Fundamentalist","verdict":"bullish|bearish|neutral","conviction":<int 1-10>,"summary":"2-3 sentences.","key_points":["obs1","obs2","obs3"],"valuation_verdict":"cheap|fair|expensive","earnings_trend":"improving|deteriorating|stable","catalyst_near_term":"description or null","flaw_in_opposition":null}"""

_MACRO_SCHEMA = """\nReturn this JSON schema:
{"agent":"Macro","verdict":"favorable|unfavorable|neutral","conviction":<int 1-10>,"summary":"2-3 sentences.","key_points":["factor1","factor2","factor3"],"regime_phase":"description","primary_risk":"macro headwind","primary_tailwind":"macro tailwind","flaw_in_opposition":null}"""

_BEAR_SCHEMA = """\nReturn this JSON schema:
{"agent":"Bear","verdict":"bearish","conviction":<int 1-10>,"summary":"2-3 sentences.","key_points":["risk1","risk2","risk3"],"primary_risk":"most important risk","failure_scenario":"specific scenario causing 20%+ loss","fatal_flaw":null,"flaw_in_opposition":null}"""

_RISK_SCHEMA = """\nReturn this JSON schema:
{"agent":"Risk","verdict":"neutral","conviction":5,"summary":"2-3 sentences.","key_points":["risk1","risk2","risk3"],"risk_score":<int 1-10>,"position_size_pct":<float max 5.0>,"max_loss_scenario":"specific scenario","liquidity_assessment":"high|medium|low","flaw_in_opposition":null}"""

_REBUTTAL_SCHEMA = """\nReturn this JSON schema:
{"agent":"BullRebuttal","rebuttal":"<your two-sentence rebuttal here>","concedes_risk":<bool>,"conviction_after_rebuttal":<int 1-10>}"""

_BOSS_SCHEMA = """\nReturn this JSON schema:
{"ticker":"<symbol>","asset_class":"equity|crypto","technical_score":<int>,"fundamental_score":<int>,"macro_score":<int>,"bear_score":<int>,"catalyst_probability":<int>,"verdict":"enter|watchlist|pass","bull_reason":"single strongest bull argument","bear_risk":"most important risk","thesis":"what must be true for trade to work","rationale":"2-3 sentences addressing the bear case","fatal_flaw_addressed":<bool>,"is_fallback":false}"""

# ── Context builders ──────────────────────────────────────────────────────────

def _shap_context(row: dict) -> str:
    pos, neg = [], []
    for i in range(1, 4):
        pf = row.get(f"pos_driver_{i}", "")
        ps = row.get(f"pos_shap_{i}", 0.0)
        nf = row.get(f"neg_driver_{i}", "")
        ns = row.get(f"neg_shap_{i}", 0.0)
        if pf and pf != "—":
            pos.append(f"  + {translate_feature(pf)} (weight: {float(ps):.4f})")
        if nf and nf != "—":
            neg.append(f"  - {translate_feature(nf)} (weight: {float(ns):.4f})")
    lines = []
    if pos:
        lines.append("Model bullish signals:\n" + "\n".join(pos))
    if neg:
        lines.append("Model bearish signals:\n" + "\n".join(neg))
    return "\n".join(lines)


def _data_package(
    ticker: str,
    screener_row: Optional[dict],
    research: dict,
    held_position: Optional[dict] = None,
) -> str:
    parts = [f"TICKER: {ticker}"]
    if screener_row:
        parts.append(
            f"Sector: {screener_row.get('sector','?')} | "
            f"Model score: {float(screener_row.get('score',0)):.3f} "
            f"(rank {screener_row.get('rank','?')}/15) | "
            f"Regime: {screener_row.get('regime','?')} | "
            f"VIX: {screener_row.get('vix','?')}"
        )
        parts.append(_shap_context(screener_row))
    if held_position:
        pnl = float(held_position.get("unrealized_pnl_pct", 0))
        parts.append(
            f"HELD POSITION: entry {held_position.get('entry_date','?')} at "
            f"${float(held_position.get('entry_price', 0)):.2f} | "
            f"P&L: {pnl:+.1f}% | weeks held: {held_position.get('weeks_held','?')}"
        )
        parts.append(f"Original thesis: {held_position.get('thesis','?')}")

    upcoming = research.get("upcoming_earnings")
    parts.append(f"\nRecent earnings: {research.get('earnings_result','unavailable')}")
    parts.append(f"Upcoming earnings: {upcoming if upcoming else 'None in next 60 days'}")
    news = research.get("recent_news", [])
    if news:
        parts.append("Recent news: " + " | ".join(news[:2]))
    actions = research.get("analyst_actions", [])
    if actions:
        parts.append("Analyst actions: " + ", ".join(actions[:2]))
    parts.append(f"Options sentiment: {research.get('options_sentiment','unavailable')}")
    parts.append(f"Summary: {research.get('raw_summary','unavailable')}")
    return "\n".join(parts)


# ── Round 1 ───────────────────────────────────────────────────────────────────

def _run_agent_r1(agent_name: str, system: str, schema: str, data_pkg: str) -> dict:
    scoped_pkg  = build_scoped_package(data_pkg, agent_name)
    user        = f"ROUND 1 — analyze independently.\n\nDATA PACKAGE:\n{scoped_pkg}{schema}"
    model_config = get_model_for_agent(agent_name)
    result      = call_llm(system, user, model_config=model_config, label=f"{agent_name}-R1")
    result.setdefault("agent", agent_name)
    return result


def _run_round1_sequential(data_pkg: str) -> dict[str, dict]:
    agents = [
        ("Technician",     _TECHNICIAN_SYSTEM,     _TECHNICIAN_SCHEMA),
        ("Fundamentalist", _FUNDAMENTALIST_SYSTEM, _FUNDAMENTALIST_SCHEMA),
        ("Macro",          _MACRO_SYSTEM,          _MACRO_SCHEMA),
        ("Bear",           _BEAR_SYSTEM,           _BEAR_SCHEMA),
        ("Risk",           _RISK_SYSTEM,           _RISK_SCHEMA),
    ]
    results: dict[str, dict] = {}
    for name, sys, schema in agents:
        results[name] = _run_agent_r1(name, sys, schema, data_pkg)
        time.sleep(2)
    return results


# ── Round 2 ───────────────────────────────────────────────────────────────────

def summarize_round_1(r1: dict[str, dict]) -> str:
    """Compressed R1 transcript for R2 context. FIX: only appends '...' when truncated."""
    lines = ["ROUND 1 COMPRESSED SUMMARY:"]
    for agent, res in r1.items():
        v   = res.get("verdict", "?")
        c   = res.get("conviction", "?")
        raw = res.get("summary", "")
        # FIX: was always appending "..." even for empty/short strings
        summary = (raw[:120] + "...") if len(raw) > 120 else raw
        lines.append(f"  {agent} ({v}, conv {c}): {summary}")
    return "\n".join(lines)


def _run_agent_r2(
    agent_name: str,
    system: str,
    schema: str,
    data_pkg: str,
    r1_transcript: str,
) -> dict:
    scoped_pkg = build_scoped_package(data_pkg, agent_name)
    user = (
        f"ROUND 2 — you have seen R1.\n\n"
        f"{r1_transcript}\n\n"
        f"DATA PACKAGE:\n{scoped_pkg}\n\n"
        f"Identify a specific flaw in the strongest opposing argument. Update conviction if warranted.{schema}"
    )
    model_config = get_model_for_agent(agent_name)
    result       = call_llm(system, user, model_config=model_config, label=f"{agent_name}-R2")
    result.setdefault("agent", agent_name)
    return result


def _run_round2_sequential(data_pkg: str, r1: dict[str, dict]) -> dict[str, dict]:
    r1_transcript = summarize_round_1(r1)
    agents = [
        ("Fundamentalist", _FUNDAMENTALIST_SYSTEM, _FUNDAMENTALIST_SCHEMA),
        ("Macro",          _MACRO_SYSTEM,          _MACRO_SCHEMA),
        ("Bear",           _BEAR_SYSTEM,           _BEAR_SCHEMA),
    ]
    results: dict[str, dict] = {}
    for agent_name in SKIP_ROUND_2:
        if agent_name in r1:
            results[agent_name] = r1[agent_name].copy()
    for name, sys, schema in agents:
        results[name] = _run_agent_r2(name, sys, schema, data_pkg, r1_transcript)
        time.sleep(2)
    return results


# ── Round 3: conditional bull rebuttal ───────────────────────────────────────

def _should_trigger_rebuttal(bear_r2: dict) -> bool:
    has_fatal_flaw = (
        bear_r2.get("fatal_flaw") is not None
        and bear_r2.get("fatal_flaw") not in [None, "null", "", "None"]
    )
    return bear_r2.get("conviction", 0) >= 7 or has_fatal_flaw


def _is_valid_rebuttal(rebuttal: Optional[dict]) -> bool:
    """
    FIX: Validate rebuttal content before passing to Boss.
    Rejects None, fallback dicts, and placeholder text like "Exactly two sentences."
    that models sometimes copy verbatim from the schema instruction.
    """
    if not rebuttal or not isinstance(rebuttal, dict):
        return False
    if rebuttal.get("is_fallback"):
        return False
    text = rebuttal.get("rebuttal", "").strip()
    if len(text) < 20:
        return False
    # Reject if the model echoed the schema instruction literally
    if text.lower().startswith("exactly two sentence"):
        return False
    return True


def _run_bull_rebuttal(data_pkg: str, bear_r2: dict) -> Optional[dict]:
    if not _should_trigger_rebuttal(bear_r2):
        return None

    bear_primary_risk = bear_r2.get("primary_risk", "unspecified risk")
    fatal_flaw        = bear_r2.get("fatal_flaw", "none")

    scoped_pkg = build_scoped_package(data_pkg, "BullRebuttal")
    user = (
        f"The Bear's primary risk: {bear_primary_risk}\n"
        f"The Bear's fatal flaw (if any): {fatal_flaw}\n\n"
        f"DATA PACKAGE:\n{scoped_pkg}"
        f"{_REBUTTAL_SCHEMA}"
    )
    model_config = get_model_for_agent("BullRebuttal")
    result       = call_llm(_BULL_REBUTTAL_SYSTEM, user, model_config=model_config, label="BullRebuttal-R3")

    # FIX: only return the rebuttal if it contains real content
    return result if _is_valid_rebuttal(result) else None


# ── Boss Bot ──────────────────────────────────────────────────────────────────

def _run_boss(
    ticker: str,
    data_pkg: str,
    r1: dict,
    r2: dict,
    rebuttal: Optional[dict],
    risk_r2: dict,
    screener_row: Optional[dict] = None,
    held_position: Optional[dict] = None,
) -> dict:
    any_fallback = any(
        v.get("is_fallback", False)
        for v in list(r1.values()) + list(r2.values()) if isinstance(v, dict)
    )
    if any_fallback:
        print(f"  [debate] Fallback detected in transcript for {ticker} — returning safe pass.")
        return {**SAFE_FALLBACK_VERDICT, "ticker": ticker, "asset_class": "equity"}

    transcript    = _build_full_transcript(ticker, r1, r2, rebuttal)
    position_size = float(risk_r2.get("position_size_pct", 3.0))
    scoped_pkg    = build_scoped_package(data_pkg, "Boss")

    user = (
        f"Full debate transcript for {ticker}:\n\n"
        f"{transcript}\n\n"
        f"DATA PACKAGE:\n{scoped_pkg}\n\n"
        f"You are now making the final verdict. Score the dimensions based on the debate arguments."
        f"{_BOSS_SCHEMA}"
    )

    model_config = get_model_for_agent("Boss")
    result       = call_llm(_BOSS_SYSTEM, user, model_config=model_config, label=f"Boss-{ticker}")

    if result.get("is_fallback"):
        return {**SAFE_FALLBACK_VERDICT, "ticker": ticker, "asset_class": "equity"}

    # ── Deterministic Python conviction math ──────────────────────────────────
    try:
        tech_s = float(result.get("technical_score", 5))
        fund_s = float(result.get("fundamental_score", 5))
        mac_s  = float(result.get("macro_score", 5))
        cat_s  = float(result.get("catalyst_probability", 5))
        bear_s = float(result.get("bear_score", 5))
        fatal_flaw_addressed = result.get("fatal_flaw_addressed", True)

        # Bear penalty is lighter when the fatal flaw was addressed.
        # addressed=True  -> subtract up to 3 pts at bear=10  (mult 0.30)
        # addressed=False -> subtract up to 5 pts at bear=10  (mult 0.50)
        bear_penalty_mult = 0.30 if fatal_flaw_addressed else 0.50
        raw_conviction  = ((tech_s + fund_s + mac_s + cat_s) / 4) - (bear_s * bear_penalty_mult)
        calculated_conv = int(max(1, min(10, round(raw_conviction))))
        result["conviction"] = calculated_conv

        # Enter threshold: conviction >= 5 AND fatal flaw addressed.
        # Below 5 → watchlist. Fatal flaw not addressed → watchlist.
        # Conviction < 3 → pass regardless.
        if not fatal_flaw_addressed or calculated_conv < 5:
            if result.get("verdict") == "enter":
                result["verdict"] = "watchlist"
        if calculated_conv < 3:
            result["verdict"] = "pass"

        # Zero out size on non-entries, enforce Risk ceiling on entries
        if result.get("verdict") in ["pass", "watchlist"]:
            result["position_size_pct"] = 0.0
        else:
            result["position_size_pct"] = min(
                position_size,
                float(result.get("position_size_pct", position_size)),
            )

    except Exception as e:
        print(f"  [debate] Conviction math error for {ticker}: {e}")
        result["conviction"]       = 0
        result["position_size_pct"] = 0.0
        result["verdict"]          = "pass"

    # ── Stamp ticker, asset class, and sector ─────────────────────────────────
    result["ticker"]      = ticker
    result["asset_class"] = "equity"

    # FIX: pull sector from screener_row (authoritative source) rather than
    # relying on the Boss to output it — Boss schema has no sector field so
    # it was always "Unknown" in previous runs.
    if screener_row:
        result["sector"] = screener_row.get("sector", "Unknown")
    elif held_position:
        result["sector"] = held_position.get("sector", "Unknown")
    else:
        result["sector"] = "Unknown"

    return result


def _build_full_transcript(
    ticker: str,
    r1: dict,
    r2: dict,
    rebuttal: Optional[dict],
) -> str:
    lines = [f"=== DEBATE TRANSCRIPT: {ticker} ===\n"]
    for agent in ["Technician", "Fundamentalist", "Macro", "Bear", "Risk"]:
        r1_res = r1.get(agent, {})
        r2_res = r2.get(agent, {})
        lines.append(f"--- {agent} ---")
        lines.append(f"R1: verdict={r1_res.get('verdict','?')}, conviction={r1_res.get('conviction','?')}")
        lines.append(f"    {r1_res.get('summary','?')[:150]}")

        if agent not in SKIP_ROUND_2:
            r2_summary = r2_res.get("summary") or (
                r2_res.get("key_points", ["?"])[0] if r2_res.get("key_points") else "?"
            )
            lines.append(f"R2: conviction={r2_res.get('conviction','?')}, flaw={r2_res.get('flaw_in_opposition','?')}")
            lines.append(f"    {str(r2_summary)[:150]}")

        if agent == "Bear":
            lines.append(f"    primary_risk: {r2_res.get('primary_risk', r1_res.get('primary_risk','?'))}")
            ff = r2_res.get("fatal_flaw", r1_res.get("fatal_flaw"))
            if ff and ff not in [None, "null", "", "None"]:
                lines.append(f"    ⚠️ FATAL FLAW: {ff}")

    if rebuttal:
        lines.append("\n--- Bull Rebuttal (Round 3) ---")
        lines.append(f"    {rebuttal.get('rebuttal','?')}")
        lines.append(f"    concedes_risk={rebuttal.get('concedes_risk','?')}, conviction_after={rebuttal.get('conviction_after_rebuttal','?')}")

    return "\n".join(lines)


# ── Public interface ──────────────────────────────────────────────────────────

def run_full_debate(
    ticker: str,
    research: dict,
    screener_row: Optional[dict] = None,
    held_position: Optional[dict] = None,
) -> dict:
    try:
        data_pkg = _data_package(ticker, screener_row, research, held_position)

        print(f"    [debate] {ticker} — Round 1 (sequential)…")
        r1 = _run_round1_sequential(data_pkg)

        print(f"    [debate] {ticker} — Round 2 (sequential/compressed)…")
        r2 = _run_round2_sequential(data_pkg, r1)

        bear_r2  = r2.get("Bear", r1.get("Bear", {}))
        rebuttal = None
        if _should_trigger_rebuttal(bear_r2):
            print(f"    [debate] {ticker} — Round 3 rebuttal triggered…")
            time.sleep(1)
            rebuttal = _run_bull_rebuttal(data_pkg, bear_r2)

        print(f"    [debate] {ticker} — Boss Bot…")
        time.sleep(1)
        risk_r2 = r2.get("Risk", r1.get("Risk", {}))
        verdict = _run_boss(
            ticker, data_pkg, r1, r2, rebuttal, risk_r2,
            screener_row=screener_row,
            held_position=held_position,
        )

        verdict["_r1"]       = r1
        verdict["_r2"]       = r2
        verdict["_rebuttal"] = rebuttal

        return verdict

    except Exception:
        print(f"    [debate] Unhandled exception for {ticker}:")
        traceback.print_exc()
        return {**SAFE_FALLBACK_VERDICT, "ticker": ticker}
