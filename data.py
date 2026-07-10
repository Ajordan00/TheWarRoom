"""
data.py — Data fetching with local Parquet/JSON cache layer.
"""

import json
import time
from datetime import datetime, timedelta
from pathlib import Path

import finnhub
import numpy as np
import pandas as pd
import yfinance as yf
from fredapi import Fred

from config import (
    FINNHUB_API_KEY,
    FRED_API_KEY,
    FRED_SERIES,
    FUNDAMENTALS_CACHE_PATH,
    FUNDAMENTALS_MAX_AGE_HOURS,
    MACRO_CACHE_PATH,
    MACRO_MAX_AGE_HOURS,
    PRICE_CACHE_PATH,
    SENTIMENT_CACHE_PATH,
    SENTIMENT_MAX_AGE_HOURS,
)


def _cache_age_hours(path: str) -> float:
    p = Path(path)
    if not p.exists():
        return float("inf")
    mtime = datetime.fromtimestamp(p.stat().st_mtime)
    return (datetime.now() - mtime).total_seconds() / 3600


def _is_stale(path: str, max_age_hours: int) -> bool:
    return _cache_age_hours(path) > max_age_hours


def _download_price_batch(tickers: list[str], start: str, end: str) -> pd.DataFrame:
    try:
        raw = yf.download(
            tickers, start=start, end=end, group_by="ticker",
            auto_adjust=True, progress=False, threads=True,
        )
    except Exception as e:
        raise RuntimeError(f"yfinance batch download failed: {e}") from e

    records: list[pd.DataFrame] = []
    for ticker in tickers:
        try:
            if isinstance(raw.columns, pd.MultiIndex):
                if ticker not in raw.columns.get_level_values(0):
                    continue
                df = raw[ticker].copy()
            elif len(tickers) == 1:
                # Single-ticker request legitimately returns flat columns.
                df = raw.copy()
            else:
                # Flat frame for a MULTI-ticker request means yfinance collapsed to
                # one surviving ticker — we can't attribute rows to a specific
                # symbol without mislabeling every other ticker's cache. Skip
                # rather than corrupt the cache.
                continue

            df.columns = [c.lower() for c in df.columns]
            required = {"open", "high", "low", "close", "volume"}
            if not required.issubset(df.columns):
                continue

            close_missing_pct = df["close"].isna().mean()
            if close_missing_pct > 0.20:
                continue

            df = df.ffill(limit=5).dropna(subset=["close"])
            df.index = pd.to_datetime(df.index)
            df.index.name = "date"
            df["ticker"] = ticker
            records.append(df.reset_index().set_index(["ticker", "date"]))
        except Exception:
            continue

    if not records:
        return pd.DataFrame()

    result = pd.concat(records)[["open", "high", "low", "close", "volume"]]
    return result.sort_index()


def fetch_price_history(tickers: list[str], years: int) -> pd.DataFrame:
    today      = datetime.today()
    start_full = (today - timedelta(days=years * 365)).strftime("%Y-%m-%d")
    today_str  = today.strftime("%Y-%m-%d")
    cache_path = Path(PRICE_CACHE_PATH)

    if cache_path.exists():
        print(f"[data] Loading price cache from {PRICE_CACHE_PATH}…")
        cached = pd.read_parquet(PRICE_CACHE_PATH)
        cached = cached.reset_index()
        cached["date"] = pd.to_datetime(cached["date"])
        cached = cached.set_index(["ticker", "date"])

        CHUNK_SIZE = 100
        extra_chunks: list[pd.DataFrame] = []

        cached_tickers = set(cached.index.get_level_values("ticker").unique())

        # (a) Backfill FULL history for tickers newly added to the universe. The
        #     date-only top-up below starts from the last cached date, so without
        #     this a new S&P 500 constituent would never receive any history.
        new_tickers = [t for t in tickers if t not in cached_tickers]
        if new_tickers:
            print(f"[data] Backfilling full history for {len(new_tickers)} new tickers…")
            for i in range(0, len(new_tickers), CHUNK_SIZE):
                chunk = new_tickers[i:i + CHUNK_SIZE]
                chunk_df = _download_price_batch(chunk, start_full, today_str)
                if not chunk_df.empty:
                    extra_chunks.append(chunk_df)
                time.sleep(2)

        # (b) Date top-up for tickers already in the cache.
        last_cached_date = cached.index.get_level_values("date").max()
        next_needed      = last_cached_date + timedelta(days=1)
        if next_needed.strftime("%Y-%m-%d") <= today_str:
            print(f"[data] Topping up price cache: {next_needed.date()} → {today_str}…")
            existing = [t for t in tickers if t in cached_tickers]
            for i in range(0, len(existing), CHUNK_SIZE):
                chunk = existing[i:i + CHUNK_SIZE]
                chunk_df = _download_price_batch(chunk, next_needed.strftime("%Y-%m-%d"), today_str)
                if not chunk_df.empty:
                    extra_chunks.append(chunk_df)
                time.sleep(2)

        if extra_chunks:
            topup = pd.concat(extra_chunks)
            combined = pd.concat([cached, topup])
            combined = combined[~combined.index.duplicated(keep="last")].sort_index()
        else:
            combined = cached

        cutoff = pd.Timestamp(today - timedelta(days=years * 365))
        combined = combined[combined.index.get_level_values("date") >= cutoff]

    else:
        print(f"[data] No price cache found — downloading {years}y history. This takes a few minutes…")
        combined = _download_price_batch(tickers, start_full, today_str)
        if combined.empty:
            raise RuntimeError("No valid price data retrieved.")

    valid_tickers: list[str] = []
    for ticker, grp in combined.groupby(level="ticker"):
        if grp["close"].isna().mean() <= 0.20:
            valid_tickers.append(ticker)

    combined = combined[combined.index.get_level_values("ticker").isin(valid_tickers)]
    combined = combined.groupby(level="ticker", group_keys=False).apply(
        lambda g: g.ffill(limit=5).dropna(subset=["close"])
    )

    try:
        combined.to_parquet(PRICE_CACHE_PATH)
        print(f"[data] Price cache saved → {PRICE_CACHE_PATH}")
    except Exception as e:
        print(f"[data] Warning: could not save price cache: {e}")

    return combined


def _compute_earnings_surprise(ticker_obj: yf.Ticker) -> float | None:
    try:
        hist = ticker_obj.earnings_history
        if hist is None or hist.empty:
            return None
        row       = hist.sort_index().iloc[-1]
        actual    = float(row.get("epsActual", float("nan")))
        estimated = float(row.get("epsEstimate", float("nan")))
        if np.isnan(actual) or np.isnan(estimated) or estimated == 0:
            return None
        return (actual - estimated) / abs(estimated)
    except Exception:
        return None

def _fetch_single_fundamental(ticker: str) -> dict:
    _none = {
        "pe_ratio": None, "ev_to_ebitda": None, "price_to_book": None,
        "revenue_growth": None, "earnings_surprise": None,
        "roe": None, "debt_to_equity": None, "sector": None, "industry": None
    }
    try:
        t    = yf.Ticker(ticker)
        info = t.info or {}
        result = {
            "pe_ratio":          info.get("trailingPE"),
            "ev_to_ebitda":      info.get("enterpriseToEbitda"),
            "price_to_book":     info.get("priceToBook"),
            "revenue_growth":    info.get("revenueGrowth"),
            "earnings_surprise": _compute_earnings_surprise(t),
            "roe":               info.get("returnOnEquity"),
            "debt_to_equity":    info.get("debtToEquity"),
            "sector":            info.get("sector"),
            "industry":          info.get("industry"), # Industry added for relative ranking
        }
    except Exception:
        result = _none
    time.sleep(0.1)
    return result

def fetch_all_fundamentals(tickers: list[str]) -> pd.DataFrame:
    cache_path = Path(FUNDAMENTALS_CACHE_PATH)
    stale      = _is_stale(FUNDAMENTALS_CACHE_PATH, FUNDAMENTALS_MAX_AGE_HOURS)

    if not stale and cache_path.exists():
        age_h = _cache_age_hours(FUNDAMENTALS_CACHE_PATH)
        print(f"[data] Loading fundamentals from cache (age: {age_h:.1f}h)…")
        return pd.read_parquet(FUNDAMENTALS_CACHE_PATH)

    print(f"[data] Fetching fundamentals for {len(tickers)} tickers…")
    rows: dict[str, dict] = {}
    for i, ticker in enumerate(tickers, start=1):
        rows[ticker] = _fetch_single_fundamental(ticker)
        if i % 50 == 0:
            print(f"[data] Fetched {i}/{len(tickers)} fundamentals…")

    df = pd.DataFrame.from_dict(rows, orient="index")
    df.index.name = "ticker"

    try:
        df.to_parquet(FUNDAMENTALS_CACHE_PATH)
        print(f"[data] Fundamentals cache saved → {FUNDAMENTALS_CACHE_PATH}")
    except Exception as e:
        print(f"[data] Warning: could not save fundamentals cache: {e}")

    return df


def fetch_macro_features(shift_days: int = 0) -> dict:
    cache_path = Path(MACRO_CACHE_PATH)
    stale      = _is_stale(MACRO_CACHE_PATH, MACRO_MAX_AGE_HOURS)

    # Load the last cache (if any) as last-known-good fallback values.
    prev: dict = {}
    if cache_path.exists():
        try:
            with open(MACRO_CACHE_PATH) as f:
                prev = json.load(f)
        except Exception:
            prev = {}

    if not stale and cache_path.exists():
        return prev

    print("[data] Fetching macro features from FRED…")
    fred   = Fred(api_key=FRED_API_KEY)
    result: dict[str, float] = {}

    def _safe_fetch(key: str, series_id: str, transform=None) -> float:
        try:
            s = fred.get_series(series_id).dropna()
            if shift_days > 0:
                s = s.shift(shift_days).dropna()
            return float(transform(s)) if transform else float(s.iloc[-1])
        except Exception:
            # Fall back to last-known-good rather than 0.0 — a zeroed VIX/spread
            # silently flips the computed regime to "Expansion" during an outage.
            fallback = prev.get(key)
            if fallback is not None:
                print(f"[data] Macro '{key}' fetch failed — using last-known-good ({fallback}).")
                return float(fallback)
            print(f"[data] Macro '{key}' fetch failed and no cached value — defaulting to 0.0.")
            return 0.0

    def _cpi_yoy(s: pd.Series) -> float:
        s = s.dropna().iloc[-13:]
        return (s.iloc[-1] / s.iloc[0] - 1) * 100

    result["fed_funds_rate"] = _safe_fetch("fed_funds_rate", FRED_SERIES["fed_funds_rate"])
    result["cpi_yoy"]        = _safe_fetch("cpi_yoy", FRED_SERIES["cpi_yoy"], _cpi_yoy)
    result["yield_spread"]   = _safe_fetch("yield_spread", FRED_SERIES["yield_spread"])
    result["wti_crude"]      = _safe_fetch("wti_crude", FRED_SERIES["wti_crude"])
    result["unemployment"]   = _safe_fetch("unemployment", FRED_SERIES["unemployment"])
    result["vix"]            = _safe_fetch("vix", FRED_SERIES["vix"])

    try:
        with open(MACRO_CACHE_PATH, "w") as f:
            json.dump(result, f, indent=2)
    except Exception:
        pass

    return result


def fetch_macro_history(shift_days: int = 30) -> pd.DataFrame:
    """
    Fetch FULL-HISTORY macro series from FRED as a daily, per-date DataFrame.

    Each series is forward-filled to daily frequency and lagged by `shift_days`
    CALENDAR days to respect publication lag (no look-ahead). This replaces the
    previous constant-scalar broadcast (which gave XGBoost zero-variance macro
    columns that could never be split on) with a genuine time-varying macro block
    for training. Returns an empty DataFrame on failure so callers can fall back.
    """
    print("[data] Fetching macro HISTORY from FRED (time-varying block)…")
    fred = Fred(api_key=FRED_API_KEY)

    def _series(series_id: str) -> pd.Series:
        s = fred.get_series(series_id)
        s.index = pd.to_datetime(s.index)
        return s.dropna().sort_index()

    try:
        ff      = _series(FRED_SERIES["fed_funds_rate"])
        spread  = _series(FRED_SERIES["yield_spread"])
        wti     = _series(FRED_SERIES["wti_crude"])
        unemp   = _series(FRED_SERIES["unemployment"])
        vix     = _series(FRED_SERIES["vix"])
        cpi_lvl = _series(FRED_SERIES["cpi_yoy"])           # CPIAUCSL index level (monthly)
        cpi_yoy = (cpi_lvl / cpi_lvl.shift(12) - 1.0) * 100.0  # 12-month YoY inflation
    except Exception as e:
        print(f"[data] Macro history fetch failed ({e}); callers will fall back to scalar broadcast.")
        return pd.DataFrame()

    raw = pd.DataFrame({
        "fed_funds_rate": ff,
        "yield_spread":   spread,
        "wti_crude":      wti,
        "unemployment":   unemp,
        "vix":            vix,
        "cpi_yoy":        cpi_yoy,
    })
    if raw.empty:
        return raw

    # Daily grid, forward-filling each series to its last known value.
    daily = raw.sort_index().resample("D").ffill()

    # Publication lag: shift forward so each calendar date only sees macro data
    # that was actually published by then.
    if shift_days > 0:
        daily = daily.shift(shift_days)

    return daily.dropna(how="all")


def fetch_sentiment(tickers: list[str]) -> dict[str, float]:
    cache_path = Path(SENTIMENT_CACHE_PATH)
    stale      = _is_stale(SENTIMENT_CACHE_PATH, SENTIMENT_MAX_AGE_HOURS)

    if not stale and cache_path.exists():
        df = pd.read_parquet(SENTIMENT_CACHE_PATH)
        return df["sentiment"].to_dict()

    print(f"[data] Fetching Finnhub sentiment for {len(tickers)} tickers…")
    client = finnhub.Client(api_key=FINNHUB_API_KEY)
    scores: dict[str, float] = {}

    for i, ticker in enumerate(tickers, start=1):
        try:
            resp  = client.news_sentiment(ticker)
            score = resp.get("buzz", {}).get("weeklyAverage", 0.0) if isinstance(resp, dict) else 0.0
            scores[ticker] = float(score) if score is not None else 0.0
        except Exception:
            scores[ticker] = 0.0
        time.sleep(0.5)

    try:
        df = pd.DataFrame.from_dict(scores, orient="index", columns=["sentiment"])
        df.index.name = "ticker"
        df.to_parquet(SENTIMENT_CACHE_PATH)
    except Exception:
        pass

    return scores

def get_recent_headlines_for_screener(tickers: list[str], days_back: int = 3) -> dict[str, list[str]]:
    client = finnhub.Client(api_key=FINNHUB_API_KEY)
    end_date = datetime.now()
    start_date = end_date - timedelta(days=days_back)
    
    start_str = start_date.strftime("%Y-%m-%d")
    end_str = end_date.strftime("%Y-%m-%d")
    
    news_dict = {}
    
    print(f"[data] Fetching recent headlines for {len(tickers)} candidates (Veto Gate)...")
    for ticker in tickers:
        try:
            news_items = client.company_news(ticker, _from=start_str, to=end_str)
            if news_items:
                headlines = [item.get('headline') for item in news_items[:10] if item.get('headline')]
                if headlines:
                    news_dict[ticker] = headlines
        except Exception:
            pass
        time.sleep(1.1) 
            
    return news_dict