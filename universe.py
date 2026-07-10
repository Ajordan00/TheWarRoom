"""
universe.py — Fetches and caches the S&P 500 constituent ticker list.

─── SURVIVORSHIP BIAS WARNING ────────────────────────────────────────────────
This module fetches the CURRENT S&P 500 from Wikipedia.
Companies removed from the index before today are absent from training data.
Consequence: all historical AUC and validation metrics are optimistically inflated.
Mitigation: use this module for LIVE SCREENING ONLY. Do not treat historical
validation metrics as reliable estimates of live performance.
──────────────────────────────────────────────────────────────────────────────
"""

import functools
from io import StringIO

import pandas as pd
import requests

# Explicit flag — only valid use is live daily screening
LIVE_SCREENING_ONLY = True


def get_universe() -> list[str]:
    """
    Entry point that enforces the live-only contract.
    Raises NotImplementedError if called with a historical request.
    """
    if LIVE_SCREENING_ONLY:
        return _fetch_current_sp500_wikipedia()
    else:
        raise NotImplementedError(
            "Point-in-time universe not configured. "
            "Set LIVE_SCREENING_ONLY=True or provide a historical membership CSV. "
            "Note: using current constituents for historical training creates "
            "survivorship bias that inflates all AUC metrics."
        )


@functools.lru_cache(maxsize=1)
def _fetch_current_sp500_wikipedia() -> list[str]:
    """
    Scrape the current S&P 500 from Wikipedia.
    Cached in memory for the session.
    """
    url = "https://en.wikipedia.org/wiki/List_of_S%26P_500_companies"
    try:
        response = requests.get(
            url,
            headers={"User-Agent": "Mozilla/5.0"},
            timeout=10,
        )
        response.raise_for_status()
        tables = pd.read_html(StringIO(response.text))
    except Exception as e:
        raise RuntimeError(f"Failed to fetch S&P 500 ticker list: {e}") from e

    sp500_table = tables[0]
    if "Symbol" not in sp500_table.columns:
        raise ValueError("Could not find 'Symbol' column in the S&P 500 table.")

    tickers: list[str] = (
        sp500_table["Symbol"]
        .astype(str)
        .str.strip()
        .str.replace(".", "-", regex=False)
        .sort_values()
        .tolist()
    )
    print(f"[universe] Loaded {len(tickers)} S&P 500 tickers (live screening only — survivorship bias applies to training metrics).")
    return tickers


# Backwards-compatible alias used throughout the screener
def get_sp500_tickers() -> list[str]:
    return get_universe()
