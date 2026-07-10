"""
agent_config.py — Single source of truth for the War Room agent layer.
Raises ValueError at import if any required env var is missing.
All output directories are created at import time.
"""

import os
from pathlib import Path
from dotenv import load_dotenv

# Load environment variables
load_dotenv(dotenv_path=Path(__file__).parent / ".env")


def _require(key: str) -> str:
    value = os.getenv(key)
    if not value:
        raise ValueError(
            f"Missing required environment variable: '{key}'. "
            f"Please add it to your .env file."
        )
    return value


# ── API Keys ──────────────────────────────────────────────────────────────────
GROQ_API_KEY:       str = _require("GROQ_API_KEY")
ALPACA_API_KEY:     str = _require("ALPACA_API_KEY")
ALPACA_SECRET_KEY:  str = _require("ALPACA_SECRET_KEY")
ALPACA_BASE_URL:    str = os.getenv("ALPACA_BASE_URL", "https://paper-api.alpaca.markets")

# NOTE: model names/providers are routed per-agent in model_routing.py, and all
# LLM calls go through llm_client.py (Groq + Gemini via REST). OpenRouter support
# and the old GROQ_MODEL_*/MAX_TOKENS/MAX_RETRIES constants were removed as dead.


# ── Output Directories (FIXED) ────────────────────────────────────────────────
# Use pathlib.Path consistently so / operator works in pipeline.py

BASE_DIR = Path(__file__).parent.resolve()

BRIEFS_DIR          = BASE_DIR / "outputs" / "briefs"
SCREENER_OUTPUT_DIR = BASE_DIR / "outputs"
VERDICTS_DIR        = BASE_DIR / "outputs" / "verdicts"

# Create directories if they don't exist
BRIEFS_DIR.mkdir(parents=True, exist_ok=True)
SCREENER_OUTPUT_DIR.mkdir(parents=True, exist_ok=True)
VERDICTS_DIR.mkdir(parents=True, exist_ok=True)

# Also expose them as strings for any legacy code that might expect strings
BRIEFS_DIR_STR          = str(BRIEFS_DIR)
SCREENER_OUTPUT_DIR_STR = str(SCREENER_OUTPUT_DIR)
VERDICTS_DIR_STR        = str(VERDICTS_DIR)


# ── Feature translation mapping ───────────────────────────────────────────────
def translate_feature(feature_name: str) -> str:
    mapping = {
        "rsi_14d":              "14-day RSI (momentum oscillator)",
        "price_vol_20d":        "20-day annualised volatility",
        "vol_ratio":            "recent volume vs 60-day average (unusual activity)",
        "sector_rel_return_3m": "3-month return vs sector peers",
        "sector_rel_return_6m": "6-month return vs sector peers",
        "ev_to_ebitda":         "EV/EBITDA valuation multiple",
        "rank_ev_to_ebitda":    "EV/EBITDA rank vs S&P 500 (lower = cheaper)",
        "price_to_book":        "price-to-book ratio",
        "rank_price_to_book":   "price-to-book rank vs S&P 500",
        "revenue_growth":       "year-over-year revenue growth",
        "rank_revenue_growth":  "revenue growth rank vs S&P 500 peers",
        "earnings_surprise":    "most recent EPS beat/miss vs estimates",
        "roe":                  "return on equity",
        "debt_to_equity":       "debt-to-equity ratio",
        "rank_debt_to_equity":  "leverage rank vs S&P 500",
        "sentiment":            "Finnhub weekly news buzz score",
        "vix":                  "CBOE VIX (market fear index)",
        "yield_spread":         "10Y-2Y Treasury yield spread",
        "cpi_yoy":              "CPI year-over-year inflation",
    }
    return mapping.get(feature_name, feature_name)