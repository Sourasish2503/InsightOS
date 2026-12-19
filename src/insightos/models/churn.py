"""Churn classifier trained on the earlier snapshots and tested on the latest.

Time-based split (snapshots come from insightos.features, one horizon apart):

* train      = the first three snapshots
* validation = the fourth snapshot: picks the model type and the threshold
* test       = the fifth (latest) snapshot: used once, for the final numbers

After the choice is made, the model is refitted on train + validation with the
same settings and threshold, then scored on the test snapshot.

Everything inside the sklearn Pipeline (imputer, scaler) is fitted on training
data only, so nothing from the test period leaks into the model.

The baseline predicts churn when a customer had no purchase in the 90 days
before the cutoff. A model is only useful if it beats this rule.

CLI:
    python -m insightos.models.churn
"""
from __future__ import annotations

import argparse
import json
from pathlib import Path

import joblib
import numpy as np
import pandas as pd
from sklearn.ensemble import RandomForestClassifier
from sklearn.impute import SimpleImputer
from sklearn.linear_model import LogisticRegression
from sklearn.metrics import (
    average_precision_score,
    f1_score,
    precision_score,
    recall_score,
    roc_auc_score,
)
from sklearn.pipeline import Pipeline
from sklearn.preprocessing import StandardScaler

from insightos.features import FEATURE_COLUMNS

TARGET = "churned"
RANDOM_STATE = 42
MODEL_NAMES = ("logistic_regression", "random_forest")
THRESHOLD_GRID = np.round(np.arange(0.05, 0.96, 0.01), 2)


def make_model(name: str) -> Pipeline:
    if name == "logistic_regression":
        est = LogisticRegression(max_iter=1000, class_weight="balanced")
    elif name == "random_forest":
        est = RandomForestClassifier(
            n_estimators=300,
            min_samples_leaf=20,
            class_weight="balanced_subsample",
            n_jobs=-1,
            random_state=RANDOM_STATE,
        )
    else:
        raise ValueError(f"unknown model: {name}")
    return Pipeline(
        [
            ("impute", SimpleImputer(strategy="median")),
            ("scale", StandardScaler()),
            ("model", est),
        ]
    )


def split_by_time(snaps: pd.DataFrame):
    """Return (train, validation, test) frames, split by snapshot cutoff."""
    snaps = snaps.copy()
    snaps["cutoff"] = pd.to_datetime(snaps["cutoff"])
    cutoffs = sorted(snaps["cutoff"].unique())
    if len(cutoffs) < 5:
        raise ValueError(f"need 5 snapshots, found {len(cutoffs)}")
    train = snaps[snaps["cutoff"].isin(cutoffs[:3])]
    val = snaps[snaps["cutoff"] == cutoffs[3]]
    test = snaps[snaps["cutoff"] == cutoffs[4]]
    return train, val, test


def best_threshold(y: np.ndarray, proba: np.ndarray) -> float:
    """Threshold that maximises F1 on the given (validation) data."""
    scores = [f1_score(y, proba >= t, zero_division=0) for t in THRESHOLD_GRID]
    return float(THRESHOLD_GRID[int(np.argmax(scores))])


def evaluate(y: np.ndarray, proba: np.ndarray, threshold: float) -> dict:
    pred = (proba >= threshold).astype(int)
    return {
        "threshold": round(float(threshold), 2),
        "precision": round(float(precision_score(y, pred, zero_division=0)), 4),
        "recall": round(float(recall_score(y, pred, zero_division=0)), 4),
        "f1": round(float(f1_score(y, pred, zero_division=0)), 4),
        "roc_auc": round(float(roc_auc_score(y, proba)), 4),
        "pr_auc": round(float(average_precision_score(y, proba)), 4),
        "predicted_churn_rate": round(float(pred.mean()), 4),
    }


def evaluate_baseline(test: pd.DataFrame) -> dict:
    """Rule: churned if no purchase in the 90 days before the cutoff (recency > 90)."""
    y = test[TARGET].to_numpy()
    pred = (test["recency_days"] > 90).astype(int).to_numpy()
    return {
        "rule": "recency_days > 90",
        "precision": round(float(precision_score(y, pred, zero_division=0)), 4),
        "recall": round(float(recall_score(y, pred, zero_division=0)), 4),
        "f1": round(float(f1_score(y, pred, zero_division=0)), 4),
        # The rule has no probability, so recency is used as the ranking score.
        "roc_auc": round(float(roc_auc_score(y, test["recency_days"])), 4),
        "predicted_churn_rate": round(float(pred.mean()), 4),
    }


def medium_band_min(threshold: float) -> float:
    """Medium risk starts at half the decision threshold, so the band is never empty."""
    return round(threshold / 2, 4)


def risk_band(p: float, threshold: float) -> str:
    if p >= threshold:
        return "High"
    if p >= medium_band_min(threshold):
        return "Medium"
    return "Low"


def train_and_select(train: pd.DataFrame, val: pd.DataFrame) -> dict:
    """Fit each candidate on train, pick the best on validation PR-AUC, set its threshold."""
    X_tr, y_tr = train[FEATURE_COLUMNS], train[TARGET]
    X_va, y_va = val[FEATURE_COLUMNS], val[TARGET].to_numpy()
    results = {}
    for name in MODEL_NAMES:
        model = make_model(name).fit(X_tr, y_tr)
        proba = model.predict_proba(X_va)[:, 1]
        thr = best_threshold(y_va, proba)
        results[name] = {
            "validation": evaluate(y_va, proba, thr),
            "threshold": thr,
        }
    chosen = max(MODEL_NAMES, key=lambda n: results[n]["validation"]["pr_auc"])
    return {"chosen": chosen, "candidates": results}


def run(snaps: pd.DataFrame, out_dir: Path, pred_path: Path) -> dict:
    train, val, test = split_by_time(snaps)
    selection = train_and_select(train, val)
    chosen = selection["chosen"]
    threshold = selection["candidates"][chosen]["threshold"]

    # Refit on everything before the test snapshot, same settings and threshold.
    trainval = pd.concat([train, val], ignore_index=True)
    final = make_model(chosen).fit(trainval[FEATURE_COLUMNS], trainval[TARGET])

    y_te = test[TARGET].to_numpy()
    proba_te = final.predict_proba(test[FEATURE_COLUMNS])[:, 1]
    test_metrics = evaluate(y_te, proba_te, threshold)
    baseline = evaluate_baseline(test)

    out_dir.mkdir(parents=True, exist_ok=True)
    joblib.dump(final, out_dir / "churn_pipeline_v1.joblib")

    metrics = {
        "model_version": "v1",
        "chosen_model": chosen,
        "features": FEATURE_COLUMNS,
        "threshold": threshold,
        "risk_bands": {"medium_min": medium_band_min(threshold), "high_min": threshold},
        "snapshots": {
            "train": sorted(pd.to_datetime(train["cutoff"]).dt.date.astype(str).unique().tolist()),
            "validation": str(pd.to_datetime(val["cutoff"]).dt.date.iloc[0]),
            "test": str(pd.to_datetime(test["cutoff"]).dt.date.iloc[0]),
        },
        "rows": {"train": len(train), "validation": len(val), "test": len(test)},
        "churn_rate": {
            "train": round(float(train[TARGET].mean()), 4),
            "validation": round(float(val[TARGET].mean()), 4),
            "test": round(float(y_te.mean()), 4),
        },
        "selection": selection,
        "test": test_metrics,
        "baseline_test": baseline,
    }
    (out_dir / "metrics_v1.json").write_text(json.dumps(metrics, indent=2, default=str) + "\n")

    pred = pd.DataFrame(
        {
            "customer_id": test["customer_id"].to_numpy(),
            "cutoff": test["cutoff"].to_numpy(),
            "churn_probability": np.round(proba_te, 4),
            "predicted_churn": (proba_te >= threshold).astype(int),
            "risk_band": [risk_band(p, threshold) for p in proba_te],
            "churned": y_te,
        }
    )
    pred_path.parent.mkdir(parents=True, exist_ok=True)
    pred.to_parquet(pred_path, index=False)
    return metrics


def log_to_mlflow(metrics: dict, model_path: Path, tracking_uri: str) -> None:
    """Record parameters, metrics and the model file in a local MLflow store."""
    import os

    # The sandbox blocks MLflow's telemetry host; telemetry is not needed for tracking.
    os.environ.setdefault("MLFLOW_DISABLE_TELEMETRY", "true")
    import mlflow

    mlflow.set_tracking_uri(tracking_uri)
    mlflow.set_experiment("insightos-churn")
    with mlflow.start_run(run_name=f"{metrics['chosen_model']}-v1"):
        mlflow.log_params(
            {
                "chosen_model": metrics["chosen_model"],
                "threshold": metrics["threshold"],
                "features": len(metrics["features"]),
                "train_snapshots": len(metrics["snapshots"]["train"]),
                "horizon_days": 90,
            }
        )
        mlflow.log_metrics({f"test_{k}": v for k, v in metrics["test"].items() if k != "threshold"})
        mlflow.log_metrics(
            {
                f"baseline_test_{k}": v
                for k, v in metrics["baseline_test"].items()
                if isinstance(v, float)
            }
        )
        mlflow.log_artifact(str(model_path.parent / "metrics_v1.json"))
        mlflow.log_artifact(str(model_path))


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--snapshots", default="data/processed/churn_snapshots.parquet")
    ap.add_argument("--out-dir", default="models")
    ap.add_argument("--predictions", default="data/processed/churn_predictions.parquet")
    ap.add_argument("--mlflow-uri", default="sqlite:///mlflow.db")
    args = ap.parse_args(argv)

    snaps = pd.read_parquet(args.snapshots)
    out_dir = Path(args.out_dir)
    metrics = run(snaps, out_dir, Path(args.predictions))
    log_to_mlflow(metrics, out_dir / "churn_pipeline_v1.joblib", args.mlflow_uri)
    print(json.dumps({k: metrics[k] for k in ("chosen_model", "threshold", "test", "baseline_test")}, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
