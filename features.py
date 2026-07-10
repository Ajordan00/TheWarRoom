"""
features.py — Feature engineering and Target Redefinition (Forward Sharpe)
"""

import numpy as np
import pandas as pd

from config import REGIME_LABELS

def _wilder_rsi(close: pd.Series, period: int = 14) -> pd.Series:
    delta  = close.diff()
    gain   = delta.clip(lower=0)
    loss   = (-delta).clip(lower=0)
    avg_gain = gain.ewm(alpha=1 / period, min_periods=period, adjust=False).mean()
    avg_loss = loss.ewm(alpha=1 / period, min_periods=period, adjust=False).mean()
    rs  = avg_gain / avg_loss.replace(0, np.nan)
    return 100 - (100 / (1 + rs))

def compute_price_features(price_df: pd.DataFrame, fundamentals_df: pd.DataFrame = None) -> pd.DataFrame:
    feature_frames = []

    # 1. Base technicals
    for ticker, grp in price_df.groupby(level="ticker"):
        df = pd.DataFrame(index=grp.index)
        close = grp["close"]
        
        df["return_1m"] = close.pct_change(21)
        df["return_3m"] = close.pct_change(63)
        df["return_6m"] = close.pct_change(126)
        df["return_12m"] = close.pct_change(252)
        df["return_1m_minus_12m"] = df["return_1m"] - df["return_12m"]
        
        df["price_vol_20d"] = close.pct_change().rolling(20).std() * np.sqrt(252)
        price_vol_252d = close.pct_change().rolling(252, min_periods=126).std() * np.sqrt(252)
        df["vol_ratio"] = df["price_vol_20d"] / price_vol_252d.replace(0, np.nan)
        
        df["rsi_14"] = _wilder_rsi(close, 14)
        
        roll_high = close.rolling(252, min_periods=126).max()
        roll_low  = close.rolling(252, min_periods=126).min()
        df["pct_from_52w_high"] = (close - roll_high) / roll_high
        df["pct_from_52w_low"]  = (close - roll_low) / roll_low
        
        feature_frames.append(df)

    price_feat = pd.concat(feature_frames)

    # 2. Cross-sectional and Industry-Relative Ranks
    print("[features] Computing cross-sectional ranks...")
    rank_cols = ["return_1m", "return_3m", "return_6m", "return_12m", "rsi_14"]
    for col in rank_cols:
        price_feat[f"rank_{col}"] = price_feat.groupby(level="date")[col].rank(pct=True)
    
    # Map to match exact config listing name
    price_feat["rank_rsi"] = price_feat["rank_rsi_14"]

    if fundamentals_df is not None and not fundamentals_df.empty:
        # Add Industry Relative Momentum
        if "industry" in fundamentals_df.columns:
            ind_map = fundamentals_df["industry"].to_dict()
            price_feat["industry"] = price_feat.index.get_level_values("ticker").map(ind_map)
            
            ind_means_3m = price_feat.groupby(["date", "industry"])["return_3m"].transform("mean")
            price_feat["industry_rel_return_3m"] = price_feat["return_3m"] - ind_means_3m
            price_feat = price_feat.drop(columns=["industry"])
            
        # Add Sector Relative Momentum
        if "sector" in fundamentals_df.columns:
            sec_map = fundamentals_df["sector"].to_dict()
            price_feat["sector"] = price_feat.index.get_level_values("ticker").map(sec_map)
            
            sec_means_3m = price_feat.groupby(["date", "sector"])["return_3m"].transform("mean")
            price_feat["sector_rel_return_3m"] = price_feat["return_3m"] - sec_means_3m
            
            sec_means_6m = price_feat.groupby(["date", "sector"])["return_6m"].transform("mean")
            price_feat["sector_rel_return_6m"] = price_feat["return_6m"] - sec_means_6m
            
            price_feat = price_feat.drop(columns=["sector"])

    return price_feat

def build_target(price_df: pd.DataFrame, forward_days: int) -> tuple[pd.DataFrame, list[str]]:
    """
    Decoupled target definition.

    The production score is target_return / (target_volatility + 1e-4), but
    return and volatility are kept as separate training targets to avoid
    exploding labels during quiet volatility regimes.
    """
    close = price_df["close"]
    
    # 1. Forward Return
    forward_return = (close.groupby(level="ticker").shift(-forward_days) - close) / close
    
    # 2. Forward Volatility (Standard Deviation of daily returns over the next N days)
    daily_ret = close.groupby(level="ticker").pct_change()
    forward_vol = daily_ret.groupby(level="ticker", group_keys=False).apply(
        lambda x: x.rolling(forward_days).std().shift(-forward_days)
    )
    # Annualize the volatility
    forward_vol = forward_vol * np.sqrt(252)
    
    # 3. Compatibility Sharpe column for old reports and diagnostics.
    sharpe = forward_return / (forward_vol + 1e-4)
    
    target_df = pd.DataFrame({
        "target_return": forward_return,
        "target_volatility": forward_vol,
        "target": sharpe,
    })
    return target_df, ["target_return", "target_volatility", "target"]

def _compute_regime(macro_dict: dict) -> int:
    """
    Derives a market regime label from macro features using the rule table in config.py.
    VIX threshold takes priority over spread/CPI rules.
    Returns an integer matching REGIME_LABELS keys (0–4).
    """
    vix = macro_dict.get("vix", 0.0) or 0.0
    yield_spread = macro_dict.get("yield_spread", 0.0) or 0.0
    cpi_yoy = macro_dict.get("cpi_yoy", 0.0) or 0.0

    if vix >= 25:
        return 3  # High Volatility
    if yield_spread < 0 and cpi_yoy > 4:
        return 0  # Stagflation
    if yield_spread < 0 and cpi_yoy <= 4:
        return 1  # Recession Risk
    if yield_spread >= 0 and cpi_yoy > 4:
        return 2  # Overheating
    return 4  # Expansion


def _compute_regime_series(macro_df: pd.DataFrame) -> pd.Series:
    """
    Vectorized per-date regime from a macro-history frame. Mirrors _compute_regime:
    VIX >= 25 takes priority over the spread/CPI rules. Returns an int Series
    indexed like macro_df.
    """
    idx    = macro_df.index
    vix    = (macro_df["vix"]          if "vix"          in macro_df else pd.Series(0.0, index=idx)).fillna(0.0)
    spread = (macro_df["yield_spread"] if "yield_spread" in macro_df else pd.Series(0.0, index=idx)).fillna(0.0)
    cpi    = (macro_df["cpi_yoy"]      if "cpi_yoy"      in macro_df else pd.Series(0.0, index=idx)).fillna(0.0)

    regime = pd.Series(4, index=idx)                       # Expansion (default)
    regime[(spread >= 0) & (cpi > 4)] = 2                  # Overheating
    regime[(spread < 0) & (cpi <= 4)] = 1                  # Recession Risk
    regime[(spread < 0) & (cpi > 4)]  = 0                  # Stagflation
    regime[vix >= 25] = 3                                  # High Volatility (priority)
    return regime.astype(int)


def build_full_feature_matrix(price_df, fund_df, macro_dict, forward_days, macro_hist=None):
    from config import TRAINING_FEATURES, LIVE_ONLY_FEATURES

    print("[features] Building price features...")
    price_feat = compute_price_features(price_df, fund_df)

    combined   = price_feat.copy()
    date_level = combined.index.get_level_values("date")

    if macro_hist is not None and not macro_hist.empty:
        # ── Time-varying macro block (join by date) ───────────────────────────
        print("[features] Adding TIME-VARYING macro features (history join)...")
        price_dates = pd.DatetimeIndex(sorted(pd.unique(date_level)))
        macro_daily = (
            macro_hist.sort_index()
            .reindex(macro_hist.index.union(price_dates))
            .ffill()
            .reindex(price_dates)
        )
        for col in macro_daily.columns:
            combined[col] = macro_daily[col].reindex(date_level).to_numpy()

        regime_series = _compute_regime_series(macro_daily)
        combined["regime"] = regime_series.reindex(date_level).to_numpy()

        latest = regime_series.dropna()
        latest_regime = int(latest.iloc[-1]) if not latest.empty else 4
        print(f"[features] Latest regime: {latest_regime} ({REGIME_LABELS.get(latest_regime, 'Unknown')})")
    else:
        # ── Fallback: scalar broadcast (constant columns — legacy behavior) ────
        print("[features] Adding macro features (scalar broadcast fallback — no history)...")
        for k, v in macro_dict.items():
            combined[k] = v
        regime = _compute_regime(macro_dict)
        combined["regime"] = regime
        print(f"[features] Regime computed: {regime} ({REGIME_LABELS.get(regime, 'Unknown')})")
        
    # Build Target
    print("[features] Building Sharpe target...")
    target, _ = build_target(price_df, forward_days)
    
    # Final Matrix (Only keep rows that have a target in history)
    X_full = combined.join(target, how="left")
    
    # X_latest is exactly today (where target is naturally NaN)
    X_latest = X_full.groupby(level="ticker").tail(1).drop(columns=["target"], errors="ignore")
    
    # Join the live-only features into X_latest safely for today's inference
    fund_df_numeric = fund_df.drop(columns=["sector", "industry"], errors="ignore").copy()
    for col in fund_df_numeric.columns:
        if col in LIVE_ONLY_FEATURES and not col.startswith("rank_"):
            fund_df_numeric[f"rank_{col}"] = fund_df_numeric[col].rank(pct=True)
            
    X_latest = X_latest.join(fund_df_numeric, how="left")
    X_latest = X_latest.select_dtypes(include=[np.number])
    
    # Drop rows without decoupled targets (recent days) for the Training Matrix
    X_train_full = X_full.dropna(subset=["target_return", "target_volatility"])
    y = X_train_full[["target_return", "target_volatility", "target"]]
    
    # Filter columns to only include TRAINING_FEATURES to completely eliminate lookahead bias
    existing_train_features = [c for c in TRAINING_FEATURES if c in X_train_full.columns]
    X = X_train_full[existing_train_features].select_dtypes(include=[np.number])

    # Leakage-safe imputation: fill missing values with the SAME-DATE
    # cross-sectional median so no future information reaches earlier rows.
    # A full-history X.median() fallback covers only the rare column that is
    # missing for an entire date (e.g. macro before series coverage).
    X = X.fillna(X.groupby(level="date").transform("median"))
    X = X.fillna(X.median())

    return X, y, X_latest
