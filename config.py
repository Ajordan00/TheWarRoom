"""
config.py — Single source of truth for all constants and environment variables.
Raises ValueError at import time if any required key is missing.
"""

import os
from pathlib import Path
from dotenv import load_dotenv

load_dotenv()

def _require(key: str) -> str:
    value = os.getenv(key)
    if not value:
        raise ValueError(
            f"Missing required environment variable: '{key}'. "
            f"Please set it in your .env file. See .env.example for reference."
        )
    return value

# ── Required API Keys ─────────────────────────────────────────────────────────
FINNHUB_API_KEY: str = _require("FINNHUB_API_KEY")
FRED_API_KEY: str    = _require("FRED_API_KEY")

# ── Output & Cache Directories ────────────────────────────────────────────────
# Anchored to this file's directory so every component (launchd, Railway, manual
# runs) resolves the same outputs folder regardless of working directory.
_BASE_DIR = Path(__file__).parent.resolve()
OUTPUT_DIR: str = f"{_BASE_DIR / 'outputs'}/"
CACHE_DIR: str  = f"{_BASE_DIR / 'outputs' / 'cache'}/"
Path(OUTPUT_DIR).mkdir(parents=True, exist_ok=True)
Path(CACHE_DIR).mkdir(parents=True, exist_ok=True)

MODEL_PATH: str     = f"{OUTPUT_DIR}model.ubj"
VALIDATION_LOG: str = f"{OUTPUT_DIR}validation_log.json"

# ── Cache paths ───────────────────────────────────────────────────────────────
PRICE_CACHE_PATH:        str = f"{CACHE_DIR}price_history.parquet"
FUNDAMENTALS_CACHE_PATH: str = f"{CACHE_DIR}fundamentals.parquet"
MACRO_CACHE_PATH:        str = f"{CACHE_DIR}macro.json"
SENTIMENT_CACHE_PATH:    str = f"{CACHE_DIR}sentiment.parquet"

# ── Cache freshness thresholds ────────────────────────────────────────────────
FUNDAMENTALS_MAX_AGE_HOURS: int = 24
MACRO_MAX_AGE_HOURS:        int = 4
SENTIMENT_MAX_AGE_HOURS:    int = 12

# ── Data Fetching ─────────────────────────────────────────────────────────────
HISTORY_YEARS: int = 5

# ── Walk-Forward Validation ───────────────────────────────────────────────────
TRAIN_WINDOW_DAYS: int = 504
TEST_WINDOW_DAYS: int  = 63

# ── Target Construction ───────────────────────────────────────────────────────
FORWARD_RETURN_DAYS: int = 60

# ── Screener Output ───────────────────────────────────────────────────────────
TOP_N: int = 15

# ── Model Confidence Gate ─────────────────────────────────────────────────────
MAX_CONFIDENCE_RMSE: float = 2.5   # Flag warning if out-of-sample RMSE exceeds this
MIN_CONFIDENCE_IC: float = 0.02    # Flag warning if out-of-sample Spearman IC falls below this

# ── FRED Series IDs ───────────────────────────────────────────────────────────
FRED_SERIES: dict[str, str] = {
    "fed_funds_rate": "FEDFUNDS",
    "cpi_yoy":        "CPIAUCSL",
    "yield_spread":   "T10Y2Y",
    "wti_crude":      "DCOILWTICO",
    "unemployment":   "UNRATE",
    "vix":            "VIXCLS",
}

# ── Regime Labels ─────────────────────────────────────────────────────────────
# 0 Stagflation     spread<0, CPI>4
# 1 Recession Risk  spread<0, CPI<=4
# 2 Overheating     spread>=0, CPI>4
# 3 High Volatility VIX>=25 (takes priority over Expansion)
# 4 Expansion       everything else
REGIME_LABELS: dict[int, str] = {
    0: "Stagflation",
    1: "Recession Risk",
    2: "Overheating",
    3: "High Volatility",
    4: "Expansion",
}

# ── Embargo & Feature Split ──────────────────────────────────────────────────
# EMBARGO_DAYS must equal FORWARD_RETURN_DAYS + EMBARGO_BUFFER to prevent
# target leakage into the test window.
EMBARGO_BUFFER: int = 5
EMBARGO_DAYS:   int = FORWARD_RETURN_DAYS + EMBARGO_BUFFER   # = 65

# ── Feature split (training-safe vs live-only) ────────────────────────────────
# TRAINING_FEATURES: safe for both historical training and live prediction.
# No look-ahead risk — all derived from price/volume history available at
# the time of each historical row.
TRAINING_FEATURES: list[str] = [
    "pct_from_52w_high",
    "pct_from_52w_low",
    "price_vol_20d",
    "rank_return_1m",
    "rank_return_3m",
    "rank_return_6m",
    "rank_return_12m",
    "rsi_14",
    "vol_ratio",
    "return_1m",
    "return_3m",
    "return_6m",
    "return_12m",
    "return_1m_minus_12m",
    "sector_rel_return_3m",
    "sector_rel_return_6m",
    "rank_rsi",
    # Macro — time-varying FRED history joined by date, uniformly lagged 30
    # calendar days for publication lag (see data.fetch_macro_history).
    "yield_spread",     # T10Y2Y
    "fed_funds_rate",   # FEDFUNDS
    "wti_crude",        # DCOILWTICO
    "unemployment",     # UNRATE
    "cpi_yoy",          # 12-month change derived from CPIAUCSL
    "vix",              # VIXCLS
    "regime",           # derived from the lagged macro block
]

# LIVE_ONLY_FEATURES: joined into X_latest only — never into training rows,
# because yfinance returns TODAY's fundamentals and mapping them onto historical
# dates would be look-ahead bias.
#
# CAVEAT: score_tickers() slices inference input to model.feature_names_in_
# (TRAINING_FEATURES), so a single XGBoost model never sees these columns.
# Using fundamentals at inference requires a second-stage ranker; until one
# exists this list is informational only.
LIVE_ONLY_FEATURES: list[str] = [
    "pe_ratio",
    "ev_to_ebitda",
    "price_to_book",
    "revenue_growth",
    "earnings_surprise",
    "roe",
    "debt_to_equity",
    "sentiment",
    # Ranked versions
    "rank_pe_ratio",
    "rank_ev_to_ebitda",
    "rank_price_to_book",
    "rank_revenue_growth",
    "rank_earnings_surprise",
    "rank_roe",
    "rank_debt_to_equity",
]
