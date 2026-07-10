"""
train.py — Model Training Pipeline
Run once a week (e.g., Saturday) to retrain the XGBoost Regressor on the latest data.
"""

import json
from datetime import datetime
from config import (
    FORWARD_RETURN_DAYS, HISTORY_YEARS, MODEL_PATH, 
    TRAIN_WINDOW_DAYS, TEST_WINDOW_DAYS, VALIDATION_LOG
)
import data
import features as feat
import model as mdl
import universe

def run_training():
    print(f"\n{'═'*56}")
    print(f"  WAR ROOM MODEL TRAINING — {datetime.today().strftime('%Y-%m-%d')}")
    print(f"{'═'*56}\n")

    # ⚠️ SURVIVORSHIP BIAS: universe.get_sp500_tickers() returns the CURRENT
    # S&P 500 constituents. Training 5y of history on today's membership excludes
    # companies removed from the index, which optimistically inflates the
    # walk-forward metrics below. Treat validation numbers as an upper bound on
    # live performance until a point-in-time membership source is wired in.
    tickers = universe.get_sp500_tickers()

    print("[train] Fetching extensive price history...")
    price_df = data.fetch_price_history(tickers, HISTORY_YEARS)
    price_df = price_df[price_df.index.get_level_values("ticker").isin(tickers)]

    print("[train] Fetching all fundamentals & sentiment...")
    fund_df = data.fetch_all_fundamentals(tickers)
    sentiment = data.fetch_sentiment(tickers)
    fund_df["sentiment"] = fund_df.index.map(sentiment).fillna(0.0)

    print("[train] Fetching macro...")
    macro = data.fetch_macro_features()
    macro_hist = data.fetch_macro_history(shift_days=30)

    print("[train] Building historical feature matrix (Sharpe target)...")
    X, y, _ = feat.build_full_feature_matrix(
        price_df, fund_df, macro, FORWARD_RETURN_DAYS, macro_hist=macro_hist
    )

    from config import EMBARGO_DAYS

    # ── Walk-forward validation on the FULL history ───────────────────────────
    # Previously validation ran on only the last TRAIN_WINDOW_DAYS (504) dates —
    # fewer than train_days + test_days (567) — so it always short-circuited and
    # wrote zeros. Validate on all available history with an embargo so the
    # metrics are real and leakage-free.
    print("[train] Running walk-forward validation on full history (composed Sharpe target)...")
    val_target_full = y["target"] if hasattr(y, "columns") and "target" in y.columns else y
    val_results = mdl.walk_forward_validate(
        X, val_target_full, TRAIN_WINDOW_DAYS, TEST_WINDOW_DAYS, embargo_days=EMBARGO_DAYS
    )
    with open(VALIDATION_LOG, "w") as f:
        json.dump(val_results, f)
    print(f"[train] Validation logs written to {VALIDATION_LOG}")

    # ── Final model trained on the most recent TRAIN_WINDOW_DAYS ───────────────
    all_dates   = sorted(X.index.get_level_values("date").unique())
    train_dates = all_dates[-TRAIN_WINDOW_DAYS:]
    train_mask  = X.index.get_level_values("date").isin(train_dates)

    X_train = X[train_mask]
    y_train = y[train_mask]

    print(f"\n[train] Training final model on {len(train_dates)} days, {X_train.shape[0]} samples…")
    model = mdl.train_model(X_train, y_train, save_medians=True)
    
    mdl.save_model(model, MODEL_PATH)
    print(f"\n[train] ✅ SUCCESS: Model saved → {MODEL_PATH}")
    print(f"{'═'*56}\n")

if __name__ == "__main__":
    run_training()
