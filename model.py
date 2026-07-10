"""
model.py — XGBoost Regressor with Optuna Tuning and Time-Decay Weighting.
"""

import json
import numpy as np
import pandas as pd
import shap
import xgboost as xgb
import optuna
from pathlib import Path

# Anchor persisted-median paths to this file's directory so they don't depend on
# the current working directory (matches config.OUTPUT_DIR resolution).
_OUTPUTS = Path(__file__).parent / "outputs"


class DecoupledSharpeModel:
    """
    Lightweight wrapper that predicts forward return and forward volatility
    separately, then composes the final score as return / volatility.
    """

    def __init__(self, return_model, volatility_model):
        self.return_model = return_model
        self.volatility_model = volatility_model
        self.feature_names_in_ = getattr(return_model, "feature_names_in_", None)

    def predict(self, X: pd.DataFrame) -> np.ndarray:
        expected_return = self.return_model.predict(X)
        expected_volatility = np.maximum(self.volatility_model.predict(X), 1e-4)
        return expected_return / (expected_volatility + 1e-4)

    def get_booster(self):
        return self.return_model.get_booster()

def _generate_time_decay_weights(X: pd.DataFrame) -> np.ndarray:
    """
    Gives mathematically higher importance to more recent historical rows.
    """
    dates = X.index.get_level_values("date")
    days_since_start = (dates - dates.min()).days
    max_days = days_since_start.max() if days_since_start.max() > 0 else 1
    
    # Exponential decay function
    weights = np.exp(2.0 * (days_since_start - max_days) / max_days)
    return weights.values

def walk_forward_validate(X: pd.DataFrame, y: pd.Series, train_days: int, test_days: int, embargo_days: int = 0) -> dict:
    """
    Performs walk-forward validation using a rolling date-based window strategy.
    Computes out-of-sample RMSE and Spearman rank Information Coefficient (IC) per fold.

    embargo_days: number of trailing training dates purged before each test window.
    Because the target looks FORWARD_RETURN_DAYS ahead, the last rows of a naive
    train window have labels that overlap the test window (leakage). Set
    embargo_days >= FORWARD_RETURN_DAYS to purge them (see config.EMBARGO_DAYS).
    """
    from sklearn.metrics import mean_squared_error

    all_dates = sorted(X.index.get_level_values("date").unique())
    n_dates = len(all_dates)

    if n_dates < train_days + test_days:
        print(f"[model] Warning: Not enough unique dates ({n_dates}) for full walk-forward validation "
              f"(need >= {train_days + test_days}). Skipping — metrics will be zero.")
        return {"mean_rmse": 0.0, "mean_ic": 0.0, "rolling_rmse_last3": 0.0, "rolling_ic_last3": 0.0}

    fold_rmses = []
    fold_ics = []

    start_idx = train_days

    while start_idx + test_days <= n_dates:
        # Purge the last `embargo_days` training dates so no training label's
        # forward-return horizon overlaps the test window.
        train_end = max(start_idx - embargo_days, start_idx - train_days)
        train_dates = all_dates[start_idx - train_days : train_end]
        test_dates = all_dates[start_idx : start_idx + test_days]

        if not train_dates:
            start_idx += test_days
            continue

        train_mask = X.index.get_level_values("date").isin(train_dates)
        test_mask = X.index.get_level_values("date").isin(test_dates)
        
        X_tr, y_tr = X[train_mask], y[train_mask]
        X_te, y_te = X[test_mask], y[test_mask]
        
        if len(X_tr) > 0 and len(X_te) > 0:
            dates_tr = X_tr.index.get_level_values("date")
            days_since_start = (dates_tr - dates_tr.min()).days
            max_days = days_since_start.max() if days_since_start.max() > 0 else 1
            w_tr = np.exp(2.0 * (days_since_start - max_days) / max_days)
            
            fold_model = xgb.XGBRegressor(
                objective="reg:squarederror",
                n_estimators=150,
                max_depth=5,
                learning_rate=0.05,
                random_state=42
            )
            fold_model.fit(X_tr, y_tr, sample_weight=w_tr)
            
            preds = fold_model.predict(X_te)
            
            # Compute RMSE
            rmse = np.sqrt(mean_squared_error(y_te, preds))
            fold_rmses.append(rmse)
            
            # Compute Spearman IC via pandas to guarantee environment independence
            df_eval = pd.DataFrame({"preds": preds, "actual": y_te.values})
            ic = df_eval["preds"].corr(df_eval["actual"], method="spearman")
            if pd.isna(ic):
                ic = 0.0
            fold_ics.append(ic)
            
        start_idx += test_days
        
    if not fold_rmses:
        return {"mean_rmse": 0.0, "mean_ic": 0.0, "rolling_rmse_last3": 0.0, "rolling_ic_last3": 0.0}
        
    mean_rmse = float(np.mean(fold_rmses))
    mean_ic = float(np.mean(fold_ics))
    
    rolling_rmse_last3 = float(np.mean(fold_rmses[-3:])) if len(fold_rmses) >= 3 else float(np.mean(fold_rmses))
    rolling_ic_last3 = float(np.mean(fold_ics[-3:])) if len(fold_ics) >= 3 else float(np.mean(fold_ics))
    
    print(f"[model] Walk-Forward Validation Complete over {len(fold_rmses)} folds.")
    print(f"        Mean RMSE: {mean_rmse:.4f} | Rolling RMSE (last 3): {rolling_rmse_last3:.4f}")
    print(f"        Mean IC: {mean_ic:.4f} | Rolling IC (last 3): {rolling_ic_last3:.4f}")
    
    return {
        "mean_rmse": mean_rmse,
        "mean_ic": mean_ic,
        "rolling_rmse_last3": rolling_rmse_last3,
        "rolling_ic_last3": rolling_ic_last3
    }

def _train_single_target(X: pd.DataFrame, y: pd.Series, label: str):
    print(f"[model] Optimizing hyperparameters with Optuna...")
    weights = _generate_time_decay_weights(X)

    # Temporal 80/20 split by DATE. X is ordered ticker-major (concatenated
    # per-ticker frames), so a positional `iloc` split put ~80% of *tickers*
    # (all dates, future included) in train and validated on the rest over the
    # SAME dates — leaking the future into hyperparameter selection. Split on the
    # sorted unique dates so validation is strictly out-of-time.
    uniq_dates = np.array(sorted(X.index.get_level_values("date").unique()))
    cut_date   = uniq_dates[int(len(uniq_dates) * 0.8)]
    tr_mask    = np.asarray(X.index.get_level_values("date") < cut_date)
    val_mask   = ~tr_mask

    X_tr, X_val = X[tr_mask], X[val_mask]
    y_tr, y_val = y[tr_mask], y[val_mask]
    w_tr        = weights[tr_mask]

    def objective(trial):
        params = {
            "objective": "reg:squarederror",
            "eval_metric": "rmse",
            "early_stopping_rounds": 15,
            "learning_rate": trial.suggest_float("learning_rate", 0.01, 0.1, log=True),
            "max_depth": trial.suggest_int("max_depth", 3, 8),
            "subsample": trial.suggest_float("subsample", 0.6, 1.0),
            "colsample_bytree": trial.suggest_float("colsample_bytree", 0.6, 1.0),
            "n_estimators": trial.suggest_int("n_estimators", 100, 400),
            "random_state": 42
        }

        model = xgb.XGBRegressor(**params)
        model.fit(
            X_tr, y_tr,
            sample_weight=w_tr,
            eval_set=[(X_val, y_val)],
            verbose=False
        )

        return model.best_score

    # Run Optuna quietly for 15 trials
    optuna.logging.set_verbosity(optuna.logging.WARNING)
    study = optuna.create_study(direction="minimize")
    study.optimize(objective, n_trials=15)
    
    best_params = study.best_params
    print(f"[model] Optuna Best Params ({label}): {best_params}")

    # Train final model on ALL data using the optimal parameters
    print("[model] Training final XGBRegressor with Time-Decay weights...")
    final_model = xgb.XGBRegressor(
        **best_params, 
        objective="reg:squarederror",
        random_state=42
    )
    final_model.fit(X, y, sample_weight=weights)

    return final_model


def train_model(X: pd.DataFrame, y: pd.Series | pd.DataFrame, save_medians: bool = False):
    if isinstance(y, pd.DataFrame) and {"target_return", "target_volatility"}.issubset(y.columns):
        print("[model] Training decoupled return and volatility models...")
        return_model = _train_single_target(X, y["target_return"], "return")
        vol_target = y["target_volatility"].clip(lower=1e-4)
        volatility_model = _train_single_target(X, vol_target, "volatility")
        final_model = DecoupledSharpeModel(return_model, volatility_model)
    else:
        final_model = _train_single_target(X, y, "sharpe")

    if save_medians:
        medians = X.median().to_dict()
        _OUTPUTS.mkdir(parents=True, exist_ok=True)
        with open(_OUTPUTS / "train_medians.json", "w") as f:
            json.dump(medians, f)

    return final_model

def score_tickers(model, X_today: pd.DataFrame, top_n: int, fund_df: pd.DataFrame | None = None) -> pd.DataFrame:
    feature_names = getattr(model, "feature_names_in_", None)
    if feature_names is not None:
        X_input = X_today[list(feature_names)]
    else:
        X_input = X_today

    predictions = model.predict(X_input)

    tickers = X_today.index.get_level_values("ticker")
    results = pd.DataFrame({
        "ticker": tickers,
        "score": predictions,
    })

    if fund_df is not None and "sector" in fund_df.columns:
        results["sector"] = results["ticker"].map(fund_df["sector"].to_dict()).fillna("Unknown")
    else:
        results["sector"] = "Unknown"
    
    # Sort by highest expected Sharpe Ratio
    results = results.sort_values(by="score", ascending=False).head(top_n)
    results["rank"] = range(1, len(results) + 1)
    return results

def explain_top_picks(model, X_today: pd.DataFrame, tickers: list[str]) -> pd.DataFrame:
    X_subset = X_today[X_today.index.get_level_values("ticker").isin(tickers)]
    feature_names_in = getattr(model, "feature_names_in_", None)
    if feature_names_in is not None:
        X_subset = X_subset[list(feature_names_in)]
        
    # ── SHAP/XGBoost 3.1+ Compatibility Patch ────────────────────────────────
    import json
    shap_model = model.return_model if isinstance(model, DecoupledSharpeModel) else model
    booster = shap_model.get_booster()
    original_save_config = booster.save_config
    
    def patched_save_config(*args, **kwargs):
        config_str = original_save_config(*args, **kwargs)
        config = json.loads(config_str)
        try:
            bs = config["learner"]["learner_model_param"]["base_score"]
            if isinstance(bs, str) and bs.startswith("[") and bs.endswith("]"):
                config["learner"]["learner_model_param"]["base_score"] = bs.strip("[]")
        except KeyError:
            pass
        return json.dumps(config)
        
    booster.save_config = patched_save_config
    
    try:
        explainer = shap.TreeExplainer(shap_model)
        shap_values = explainer.shap_values(X_subset)
    finally:
        booster.save_config = original_save_config  # Safely restore the original function
    # ─────────────────────────────────────────────────────────────────────────
    
    # Safely handle XGBoost SHAP formats
    if isinstance(shap_values, list):
        shap_values = shap_values[0]
        
    records = []
    feature_names = X_subset.columns.tolist()
    
    for i, ticker in enumerate(X_subset.index.get_level_values("ticker")):
        sv = shap_values[i]
        
        pos_indices = [idx for idx in range(len(sv)) if sv[idx] > 0]
        neg_indices = [idx for idx in range(len(sv)) if sv[idx] < 0]
        
        pos_indices.sort(key=lambda idx: sv[idx], reverse=True)
        neg_indices.sort(key=lambda idx: sv[idx])
        
        for rank, idx in enumerate(pos_indices[:3], start=1):
            records.append({
                "ticker": ticker, "direction": "positive", "rank": rank,
                "feature": feature_names[idx], "shap_value": float(sv[idx])
            })
            
        for rank, idx in enumerate(neg_indices[:3], start=1):
            records.append({
                "ticker": ticker, "direction": "negative", "rank": rank,
                "feature": feature_names[idx], "shap_value": float(sv[idx])
            })
            
    return pd.DataFrame(records)

def load_model(path: str):
    manifest_path = Path(path)
    try:
        with open(manifest_path) as f:
            manifest = json.load(f)
        if manifest.get("type") == "decoupled_sharpe":
            return_model = xgb.XGBRegressor()
            volatility_model = xgb.XGBRegressor()
            return_model.load_model(str(manifest_path.parent / manifest["return_model"]))
            volatility_model.load_model(str(manifest_path.parent / manifest["volatility_model"]))
            return DecoupledSharpeModel(return_model, volatility_model)
    except Exception:
        pass

    m = xgb.XGBRegressor()
    m.load_model(path)
    return m

def load_train_medians() -> dict:
    try:
        with open(_OUTPUTS / "train_medians.json") as f:
            return json.load(f)
    except Exception:
        return {}

def save_model(model, path: str):
    Path(path).parent.mkdir(parents=True, exist_ok=True)
    if isinstance(model, DecoupledSharpeModel):
        base = Path(path).parent
        return_name = "return_model.ubj"
        volatility_name = "volatility_model.ubj"
        model.return_model.save_model(str(base / return_name))
        model.volatility_model.save_model(str(base / volatility_name))
        with open(path, "w") as f:
            json.dump({
                "type": "decoupled_sharpe",
                "return_model": return_name,
                "volatility_model": volatility_name,
                "score_formula": "expected_return / (expected_volatility + 1e-4)",
            }, f, indent=2)
    else:
        model.save_model(path)
