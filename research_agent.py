"""
research_agent.py — Pure yfinance data gathering. No LLM calls, no API costs.

Fetches structured qualitative context for each ticker using yfinance:
  - Recent earnings result (beat/miss/in-line)
  - Upcoming earnings date
  - Recent news headlines
  - Analyst recommendation changes
  - Options put/call ratio (sentiment proxy)
  - Basic sector/description context

Handles two modes:
  1. Screener candidate  — new ticker from today's screener output
  2. Held position       — existing holding being reevaluated

Both return the same dict schema so the rest of the pipeline is uniform.
"""

import time
import traceback
from datetime import datetime, timedelta
from typing import Optional

import numpy as np
import yfinance as yf


def _safe_float(val, default=0.0) -> float:
    try:
        return float(val)
    except (TypeError, ValueError):
        return default


def _fetch_earnings_result(ticker_obj: yf.Ticker) -> str:
    """Get most recent earnings beat/miss from earnings_history."""
    try:
        hist = ticker_obj.earnings_history
        if hist is None or hist.empty:
            return "unavailable"
        row = hist.sort_index().iloc[-1]
        actual    = _safe_float(row.get("epsActual"))
        estimated = _safe_float(row.get("epsEstimate"))
        surprise  = _safe_float(row.get("epsDifference"))
        pct       = _safe_float(row.get("surprisePercent"))
        date_str  = str(row.name.date()) if hasattr(row.name, "date") else "unknown date"
        if estimated == 0:
            return f"EPS actual ${actual:.2f} on {date_str}"
        verdict = "beat" if surprise > 0 else ("missed" if surprise < 0 else "in-line")
        return (
            f"{verdict.upper()} estimates on {date_str}: "
            f"EPS ${actual:.2f} vs est. ${estimated:.2f} "
            f"({pct:+.1f}%)"
        )
    except Exception as e:
        return f"unavailable ({e})"


def _fetch_upcoming_earnings(ticker_obj: yf.Ticker) -> Optional[str]:
    """Return next earnings date as YYYY-MM-DD if within 60 days, else None."""
    try:
        cal = ticker_obj.calendar
        if cal is None:
            return None
        # calendar can be a dict or a DataFrame depending on yfinance version
        if isinstance(cal, dict):
            date_val = cal.get("Earnings Date") or cal.get("earningsDate")
        else:
            # DataFrame: look for 'Earnings Date' row/column
            if hasattr(cal, "loc"):
                try:
                    date_val = cal.loc["Earnings Date"].values[0] if "Earnings Date" in cal.index else None
                except Exception:
                    date_val = None
            else:
                date_val = None

        if date_val is None:
            return None

        # Handle list or single value
        if isinstance(date_val, (list, np.ndarray)):
            date_val = date_val[0] if len(date_val) > 0 else None
        if date_val is None:
            return None

        if hasattr(date_val, "date"):
            earnings_date = date_val.date()
        else:
            earnings_date = datetime.strptime(str(date_val)[:10], "%Y-%m-%d").date()

        days_away = (earnings_date - datetime.today().date()).days
        if 0 <= days_away <= 60:
            return str(earnings_date)
        return None
    except Exception:
        return None


def _fetch_news(ticker_obj: yf.Ticker, n: int = 3) -> list[str]:
    """Return up to n recent news headlines with dates."""
    try:
        news = ticker_obj.news or []
        results = []
        for item in news[:n]:
            content = item.get("content", item)
            title   = content.get("title", "") if isinstance(content, dict) else str(content)[:80]
            pub     = content.get("pubDate", "") if isinstance(content, dict) else ""
            date_str = pub[:10] if pub else "recent"
            if title:
                results.append(f"[{date_str}] {title}")
        return results
    except Exception:
        return []


def _fetch_analyst_actions(ticker_obj: yf.Ticker) -> list[str]:
    """Return recent analyst rating changes (last 2 weeks)."""
    try:
        recs = ticker_obj.recommendations
        if recs is None or recs.empty:
            return []
        # Filter to last 14 days
        cutoff = datetime.today() - timedelta(days=14)
        if hasattr(recs.index, "tz_localize"):
            try:
                recs.index = recs.index.tz_localize(None)
            except Exception:
                pass
        recent = recs[recs.index >= cutoff]
        if recent.empty:
            return []
        results = []
        for idx, row in recent.iterrows():
            firm   = row.get("Firm", row.get("firm", "Unknown firm"))
            action = row.get("To Grade", row.get("toGrade", ""))
            from_g = row.get("From Grade", row.get("fromGrade", ""))
            date_s = str(idx)[:10]
            if from_g and from_g != action:
                results.append(f"{firm}: {from_g} → {action} ({date_s})")
            elif action:
                results.append(f"{firm}: {action} ({date_s})")
        return results[:4]
    except Exception:
        return []


def _fetch_options_sentiment(ticker_obj: yf.Ticker) -> str:
    """Compute put/call volume ratio from nearest expiry as sentiment proxy."""
    try:
        exps = ticker_obj.options
        if not exps:
            return "unavailable"
        chain = ticker_obj.option_chain(exps[0])
        call_vol = _safe_float(chain.calls["volume"].sum())
        put_vol  = _safe_float(chain.puts["volume"].sum())
        if call_vol == 0:
            return "unavailable"
        ratio = put_vol / call_vol
        if ratio > 1.3:
            sentiment = "bearish (elevated put buying)"
        elif ratio < 0.7:
            sentiment = "bullish (elevated call buying)"
        else:
            sentiment = "neutral"
        return f"P/C ratio {ratio:.2f} — options market is {sentiment} (expiry {exps[0]})"
    except Exception:
        return "unavailable"


def _fallback_result(ticker: str) -> dict:
    return {
        "ticker":              ticker,
        "earnings_result":     "unavailable",
        "upcoming_earnings":   None,
        "recent_news":         [],
        "analyst_actions":     [],
        "options_sentiment":   "unavailable",
        "sector_macro_context": "unavailable",
        "raw_summary":         "Research unavailable — proceeding with quantitative signals only.",
    }


def research_ticker(
    ticker: str,
    screener_row: Optional[dict] = None,
    held_position: Optional[dict] = None,
) -> dict:
    """
    Gather qualitative context for a ticker using yfinance (100% free).

    Pass screener_row for new candidates, held_position for existing positions.
    Both return the same dict schema.
    Always returns — never raises.
    """
    try:
        t = yf.Ticker(ticker)

        earnings_result   = _fetch_earnings_result(t)
        upcoming_earnings = _fetch_upcoming_earnings(t)
        recent_news       = _fetch_news(t, n=3)
        analyst_actions   = _fetch_analyst_actions(t)
        options_sentiment = _fetch_options_sentiment(t)

        # Sector context from info (already cached from screener fundamentals)
        sector = (
            screener_row.get("sector") if screener_row
            else held_position.get("sector", "Unknown") if held_position
            else "Unknown"
        )

        # Build a concise raw summary
        summary_parts = []
        if earnings_result != "unavailable":
            summary_parts.append(f"Most recent earnings: {earnings_result}.")
        if upcoming_earnings:
            summary_parts.append(f"Earnings due {upcoming_earnings} — event risk within hold window.")
        if recent_news:
            summary_parts.append(f"Latest headline: {recent_news[0]}.")
        if analyst_actions:
            summary_parts.append(f"Recent analyst action: {analyst_actions[0]}.")
        raw_summary = " ".join(summary_parts) if summary_parts else (
            "No material recent news found via yfinance."
        )

        return {
            "ticker":              ticker,
            "earnings_result":     earnings_result,
            "upcoming_earnings":   upcoming_earnings,
            "recent_news":         recent_news,
            "analyst_actions":     analyst_actions,
            "options_sentiment":   options_sentiment,
            "sector_macro_context": f"Sector: {sector}",
            "raw_summary":         raw_summary,
        }

    except Exception:
        print(f"    [research] Unhandled exception for {ticker}:")
        traceback.print_exc()
        return _fallback_result(ticker)
