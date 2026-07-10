"""
screener.py — Live Execution Pipeline.
Run every weekday morning: fetch recent data → filter → infer → LLM veto → output.
Assumes train.py has already been run to generate the model.
"""

import json
import os
import re
import traceback
from datetime import datetime
from pathlib import Path

import numpy as np
import pandas as pd

from config import (
    FORWARD_RETURN_DAYS,
    HISTORY_YEARS,
    MODEL_PATH,
    OUTPUT_DIR,
    REGIME_LABELS,
    TOP_N,
    VALIDATION_LOG,
)
import data
import features as feat
import model as mdl
import universe
import llm_client  


def _check_confidence_gate() -> None:
    try:
        from config import MAX_CONFIDENCE_RMSE, MIN_CONFIDENCE_IC
        if not Path(VALIDATION_LOG).exists():
            return
        with open(VALIDATION_LOG) as f:
            log = json.load(f)
        rolling_rmse = log.get("rolling_rmse_last3", 0.0)
        rolling_ic = log.get("rolling_ic_last3", 1.0)
        
        if rolling_rmse > MAX_CONFIDENCE_RMSE or rolling_ic < MIN_CONFIDENCE_IC:
            print(f"\n[screener] ⚠️  CONFIDENCE WARNING: Last walk-forward validation showed "
                  f"rolling_rmse_last3={rolling_rmse:.4f} (max threshold={MAX_CONFIDENCE_RMSE}) or "
                  f"rolling_ic_last3={rolling_ic:.4f} (min threshold={MIN_CONFIDENCE_IC}). "
                  f"Model is in a low-signal or high-error regime. Treat today's output with caution.\n")
    except Exception:
        pass


def run_veto_gate(news_dict: dict) -> tuple[list[str], dict[str, str]]:
    if not news_dict:
        return [], {}

    system_prompt = """
    You are an automated risk-management API for a quantitative hedge fund. 
    I will provide you with a JSON dictionary of ticker symbols and their latest news headlines. 
    Your ONLY job is to identify tickers facing immediate, catastrophic, or existential event risk. 
    
    Flag a ticker ONLY if the news explicitly mentions:
    1. Bankruptcy or restructuring
    2. SEC investigations, fraud, or executive indictments
    3. Imminent delisting
    4. Catastrophic FDA rejections or massive product recalls
    
    DO NOT flag a ticker for standard market noise (earnings misses, downgrades, general macro headwinds).
    
    You must respond STRICTLY in valid JSON format matching this schema:
    {
      "vetoed_tickers": [
        {"ticker": "XYZ", "reason": "Brief explanation"}
      ]
    }
    If no tickers meet the catastrophic criteria, return an empty list.
    """
    
    user_prompt = json.dumps(news_dict)
    
    try:
        print("\n[screener] Running Layer 3: LLM Veto Gate (via cross-fallback)...")
        response_dict = llm_client.call_llm(
            system=system_prompt,
            user=user_prompt,
            model_config={"model": "llama-3.3-70b-versatile"},
            label="VetoGate"
        )
        
        # ── LLM Response Safety Check ─────────────────────────────────────────
        if isinstance(response_dict, str):
            clean_str = re.sub(r'```json\n?|\n?```', '', response_dict).strip()
            try:
                response_dict = json.loads(clean_str)
            except json.JSONDecodeError:
                print("[screener] ⚠️ Veto Gate failed to parse JSON string. Proceeding without veto.")
                return [], {}
        
        vetoed_list = response_dict.get("vetoed_tickers", [])
        vetoes = [item.get("ticker") for item in vetoed_list if item.get("ticker")]
        reasons = {
            item.get("ticker"): item.get("reason", "Catastrophic event-risk trigger")
            for item in vetoed_list
            if item.get("ticker")
        }
        
        for v in vetoed_list:
            print(f"  🚨 VETOED: {v.get('ticker')} -> {v.get('reason')}")
            
        return vetoes, reasons
        
    except Exception as e:
        print(f"[screener] ⚠️ Warning: Veto gate API call failed ({e}). Proceeding without veto.")
        return [], {}


# ── Supabase Upload ───────────────────────────────────────────────────────────

def _build_supabase_client():
    """
    Initialise the Supabase client from environment variables.
    Raises clearly if either variable is missing so Railway logs are obvious.
    """
    from supabase import create_client

    url = os.environ.get("SUPABASE_URL")
    key = os.environ.get("SUPABASE_SERVICE_ROLE_KEY")

    if not url or not key:
        raise EnvironmentError(
            "[screener] SUPABASE_URL or SUPABASE_SERVICE_ROLE_KEY env var is not set. "
            "Add both to your Railway / local .env before running."
        )

    return create_client(url, key)


def upload_universe_to_supabase(
    X_today: pd.DataFrame,
    scores_df: pd.DataFrame,        # full scored frame BEFORE top-N slice
    vetoed_tickers: list[str],
    veto_reasons: dict[str, str],   # {ticker: reason} — populated from veto gate
    today_str: str,
    regime_label: str = "Unknown",
    vix_val: float = 0.0,
) -> None:
    """
    Bulk-upsert the entire scored universe into daily_universe_scores.

    - Every ticker that passed Layer 1 (trend filter) gets a row.
    - veto_passed / veto_reason reflect the LLM gate result.
    - SHAP is only available for top candidates; everyone else gets empty lists.
    - Uses upsert so reruns on the same date are safe (idempotent).
    """
    try:
        supabase = _build_supabase_client()
    except EnvironmentError as e:
        print(e)
        print("[screener] ⚠️  Skipping Supabase upload — local CSV still saved.")
        return

    print(f"\n[screener] Step 9: Uploading {len(scores_df)} universe rows to Supabase...")

    # scores_df columns: ticker, score (= predicted_sharpe), rank (present only on
    # the sliced frame — we re-derive percentile_rank from the full frame here).
    n = len(scores_df)
    scores_df = scores_df.copy().reset_index(drop=True)

    # Percentile rank: 1.0 = best score, computed cross-sectionally on the full frame.
    scores_df["percentile_rank"] = (
        scores_df["score"].rank(method="average", ascending=True) / n
    ).round(4)

    vetoed_set = set(vetoed_tickers)

    db_records = []
    for _, row in scores_df.iterrows():
        ticker = str(row["ticker"])
        is_vetoed = ticker in vetoed_set

        raw_sector = row.get("sector")
        sector_str = str(raw_sector) if (raw_sector is not None and str(raw_sector).strip() not in ("", "nan")) else "Unknown"
        db_records.append({
            "eval_date":        today_str,
            "ticker":           ticker,
            "predicted_sharpe": round(float(row["score"]), 5),
            "percentile_rank":  round(float(row["percentile_rank"]), 4),
            "trend_passed":     True,
            "veto_passed":      not is_vetoed,
            "veto_reason":      veto_reasons.get(ticker) if is_vetoed else None,
            "shap_drivers":     {"positive": [], "negative": []},
            "sector":           sector_str,
            "regime":           regime_label,
            "vix":              round(vix_val, 2),
        })

    # Upsert in batches of 500 to stay well under Supabase's default request size limit.
    BATCH_SIZE = 500
    batches = [db_records[i:i + BATCH_SIZE] for i in range(0, len(db_records), BATCH_SIZE)]

    total_uploaded = 0
    for i, batch in enumerate(batches):
        try:
            supabase.table("daily_universe_scores").upsert(batch).execute()
            total_uploaded += len(batch)
            print(f"[screener]   Batch {i+1}/{len(batches)} upserted ({len(batch)} rows)")
        except Exception as e:
            print(f"[screener] ⚠️  Batch {i+1} failed: {e}")

    print(f"[screener] ✅ Universe upload complete — {total_uploaded}/{len(db_records)} rows written.")


def _enrich_shap_in_supabase(
    supabase,
    shap_df: pd.DataFrame,
    tickers: list[str],
    today_str: str,
) -> None:
    """
    After SHAP is computed for top candidates, patch those rows in Supabase
    with the real driver JSON. Called at the end of run_screener so the top
    picks have full attribution data for the Next.js narrative engine.
    """
    if shap_df.empty:
        return

    print(f"[screener] Patching SHAP drivers for {len(tickers)} top candidates...")

    for ticker in tickers:
        pos = (
            shap_df[(shap_df["ticker"] == ticker) & (shap_df["direction"] == "positive")]
            .sort_values("rank")
            .head(3)
        )
        neg = (
            shap_df[(shap_df["ticker"] == ticker) & (shap_df["direction"] == "negative")]
            .sort_values("rank")
            .head(3)
        )

        shap_payload = {
            "positive": [{"feat": r["feature"], "val": round(float(r["shap_value"]), 5)} for _, r in pos.iterrows()],
            "negative": [{"feat": r["feature"], "val": round(float(r["shap_value"]), 5)} for _, r in neg.iterrows()],
        }

        try:
            supabase.table("daily_universe_scores").update(
                {"shap_drivers": shap_payload}
            ).eq("eval_date", today_str).eq("ticker", ticker).execute()
        except Exception as e:
            print(f"[screener] ⚠️  SHAP patch failed for {ticker}: {e}")

    print("[screener] ✅ SHAP patch complete.")


# ─────────────────────────────────────────────────────────────────────────────

def run_screener() -> pd.DataFrame:
    try:
        today_str = datetime.today().strftime("%Y-%m-%d")

        print(f"\n{'═'*56}")
        print(f"  WAR ROOM SCREENER — {today_str}")
        print(f"{'═'*56}\n")

        # ── Pre-Flight Check ──────────────────────────────────────────────────
        model_path = Path(MODEL_PATH)
        if not model_path.exists():
            print(f"[screener] ❌ FATAL ERROR: Model not found at {MODEL_PATH}")
            print("[screener] Please run 'python train.py' to generate the model before screening.")
            return pd.DataFrame()

        _check_confidence_gate()

        # ── Step 1: Universe ──────────────────────────────────────────────────
        tickers = universe.get_sp500_tickers()

        # ── Step 2: Price History ─────────────────────────────────────────────
        price_df = data.fetch_price_history(tickers, HISTORY_YEARS)
        
        # ── Caching Fail-Safe ─────────────────────────────────────────────────
        if price_df.empty:
            print("[screener] ❌ FATAL ERROR: price_df returned empty. Check the date ranges in data.py's yfinance call.")
            return pd.DataFrame()

        price_df = price_df[price_df.index.get_level_values("ticker").isin(tickers)]

        # ── LAYER 1: STRUCTURAL TREND FILTER ──────────────────────────────────
        latest_close = price_df["close"].groupby(level="ticker").last()
        sma_200 = (
            price_df["close"]
            .groupby(level="ticker")
            .apply(lambda s: s.rolling(200, min_periods=100).mean().iloc[-1])
        )

        valid_tickers = latest_close[
            (latest_close > sma_200) & 
            (latest_close > 10.0)
        ].index.tolist()
        
        price_df = price_df[price_df.index.get_level_values("ticker").isin(valid_tickers)]
        print(f"[screener] Layer 1 Filter: {len(valid_tickers)}/{len(tickers)} tickers passed (Uptrend / >200 SMA)")

        # ── Step 3: Fundamentals & Macro (Only for valid_tickers) ─────────────
        fund_df = data.fetch_all_fundamentals(valid_tickers)
        
        # ── Metadata Diagnostic Check ─────────────────────────────────────────
        if "sector" not in fund_df.columns or fund_df["sector"].isna().all():
            print("[screener] ⚠️  WARNING: 'sector' data is missing from fund_df. Fallbacks or metadata mapping needed in data.py.")

        macro = data.fetch_macro_features()
        macro_hist = data.fetch_macro_history(shift_days=30)

        sentiment = data.fetch_sentiment(valid_tickers)
        fund_df["sentiment"] = fund_df.index.map(sentiment).fillna(0.0)

        # ── Step 4: Build Today's Matrix ──────────────────────────────────────
        _, _, X_latest = feat.build_full_feature_matrix(
            price_df, fund_df, macro, FORWARD_RETURN_DAYS, macro_hist=macro_hist
        )

        # ── Step 5: Load Model & Medians ──────────────────────────────────────
        model = mdl.load_model(MODEL_PATH)
        train_medians = mdl.load_train_medians()
        
        X_today = X_latest
        if train_medians:
            median_series = pd.Series(train_medians).reindex(X_today.columns, fill_value=0.0)
            X_today = X_today.replace([np.inf, -np.inf], np.nan).fillna(median_series)
        else:
            X_today = X_today.replace([np.inf, -np.inf], np.nan).fillna(0.0)
            
        print(f"[screener] Scoring {len(X_today)} tickers using today's features.")

        # ── LAYER 2: XGBOOST INFERENCE ────────────────────────────────────────
        # Score the FULL valid universe — needed for Supabase upload.
        # Slice to candidates only AFTER capturing the full frame.
        CANDIDATE_COUNT = max(30, TOP_N * 2)
        full_scores_df  = mdl.score_tickers(model, X_today, len(X_today), fund_df=fund_df)   # <── full universe
        scores_df       = full_scores_df.head(CANDIDATE_COUNT)                                # <── candidates only
        top_candidates  = scores_df["ticker"].tolist()

        # ── LAYER 3: LLM VETO GATE ────────────────────────────────────────────
        news_payload = data.get_recent_headlines_for_screener(top_candidates, days_back=3)
        vetoed_tickers, veto_reasons = run_veto_gate(news_payload)

        # Build reason map from the veto gate response for Supabase logging.
        # run_veto_gate currently returns only tickers; extend it to also return
        # reasons if you want richer audit logs (see note below).
        if vetoed_tickers:
            print(f"[screener] Vetoed ({len(vetoed_tickers)}): {', '.join(vetoed_tickers)}")
            # Reasons are printed inside run_veto_gate; wire them through if needed.
        else:
            print("[screener] Veto Gate: no tickers flagged.")

        clean_candidates = [t for t in top_candidates if t not in vetoed_tickers][:TOP_N]
        print(f"[screener] Veto Gate passed {len(clean_candidates)} clean tickers out of {len(top_candidates)} candidates.")

        scores_df = scores_df[scores_df["ticker"].isin(clean_candidates)].reset_index(drop=True)
        scores_df["rank"] = range(1, len(scores_df) + 1) 

        # ── Step 6: SHAP Explanations ─────────────────────────────────────────
        shap_df = mdl.explain_top_picks(model, X_today, clean_candidates)

        # ── Step 7: Output Assembly ───────────────────────────────────────────
        # Display CURRENT macro to users (the model features in X_today are
        # intentionally lagged for training consistency; showing a ~30-day-old
        # VIX/regime on the dashboard would be misleading).
        from features import _compute_regime
        regime_val   = _compute_regime(macro)
        regime_label = REGIME_LABELS.get(regime_val, "Unknown")
        vix_val      = float(macro.get("vix", 0.0) or 0.0)

        output_rows: list[dict] = []
        for _, row in scores_df.iterrows():
            ticker = row["ticker"]
            
            # Clean up sector handling in case yfinance gave us NaNs
            sector = row.get("sector", "Unknown")
            if pd.isna(sector) or str(sector).strip() == "":
                sector = "Unknown"

            pos = shap_df[(shap_df["ticker"] == ticker) & (shap_df["direction"] == "positive")].sort_values("rank").reset_index(drop=True)
            neg = shap_df[(shap_df["ticker"] == ticker) & (shap_df["direction"] == "negative")].sort_values("rank").reset_index(drop=True)

            def _pos(i: int, col: str, default="—"): return pos.iloc[i][col] if i < len(pos) else default
            def _neg(i: int, col: str, default="—"): return neg.iloc[i][col] if i < len(neg) else default

            output_rows.append({
                "rank":         int(row["rank"]),
                "ticker":       ticker,
                "score":        float(row["score"]),
                "sector":       sector,
                "regime":       regime_label,
                "vix":          round(vix_val, 2),
                "pos_driver_1": _pos(0, "feature"), "pos_shap_1": _pos(0, "shap_value", 0.0),
                "pos_driver_2": _pos(1, "feature"), "pos_shap_2": _pos(1, "shap_value", 0.0),
                "pos_driver_3": _pos(2, "feature"), "pos_shap_3": _pos(2, "shap_value", 0.0),
                "neg_driver_1": _neg(0, "feature"), "neg_shap_1": _neg(0, "shap_value", 0.0),
                "neg_driver_2": _neg(1, "feature"), "neg_shap_2": _neg(1, "shap_value", 0.0),
                "neg_driver_3": _neg(2, "feature"), "neg_shap_3": _neg(2, "shap_value", 0.0),
                "date":         today_str,
            })

        output_df = pd.DataFrame(output_rows)
        csv_path = Path(OUTPUT_DIR) / f"screener_{today_str}.csv"
        output_df.to_csv(csv_path, index=False)
        print(f"\n[screener] Results saved → {csv_path}")

        # ── Step 8: Print Summary ─────────────────────────────────────────────
        print(f"\n{'═'*56}")
        print(f"  WAR ROOM SCREENER — {today_str}")
        print(f"  Regime: {regime_label}  |  VIX: {vix_val:.1f}")
        print(f"{'═'*56}")
        for _, row in output_df.iterrows():
            print(f"\n  #{int(row['rank']):>2} {row['ticker']:<6}  Score: {float(row['score']):.3f}  Sector: {row['sector']}")
            print(f"      Bullish drivers:")
            for p in range(1, 4):
                if row[f"pos_driver_{p}"] != "—":
                    print(f"        ↑ {row[f'pos_driver_{p}']:<30}  shap={float(row[f'pos_shap_{p}']):.4f}")
            print(f"      Bearish drivers:")
            for n in range(1, 4):
                if row[f"neg_driver_{n}"] != "—":
                    print(f"        ↓ {row[f'neg_driver_{n}']:<30}  shap={float(row[f'neg_shap_{n}']):.4f}")
        print(f"\n{'═'*56}\n")

        # ── Step 9: Supabase Universe Upload ──────────────────────────────────
        upload_universe_to_supabase(
            X_today        = X_today,
            scores_df      = full_scores_df,
            vetoed_tickers = vetoed_tickers,
            veto_reasons   = veto_reasons,
            today_str      = today_str,
            regime_label   = regime_label,
            vix_val        = vix_val,
        )

        # ── Step 10: Patch SHAP for top candidates ────────────────────────────
        # Universe rows were written with empty SHAP; now fill in the real values
        # for the tickers that actually matter for the dashboard.
        try:
            supabase_client = _build_supabase_client()
            _enrich_shap_in_supabase(supabase_client, shap_df, clean_candidates, today_str)
        except EnvironmentError:
            pass  # already warned inside _build_supabase_client

        return output_df

    except Exception:
        print("\n[screener] PIPELINE FAILED:")
        traceback.print_exc()
        return pd.DataFrame()


if __name__ == "__main__":
    run_screener()
