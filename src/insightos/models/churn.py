"""Churn classifier, chosen by a time-based backtest and tested on the latest snapshot.

Snapshots come from insightos.features, one 90-day horizon apart (S0..S4).

1. Model choice (backtest, expanding window, never touches S4):
     fold A: train S0-S1, score S2
     fold B: train S0-S2, score S3
   The candidate with the higher mean PR-AUC over the two folds wins.
   One validation snapshot alone is too noisy to pick a model.

2. Threshold (fold B only): the highest threshold whose recall on S3 is at
   least the recall of the baseline rule on S3. The model then catches as
   many churners as the rule, and the question becomes whether it wastes
   fewer retention calls (higher precision). Tuning for F1 instead flagged
   about 80% of customers, which is not a usable call list.

3. Final model: refit on S0-S3 with the same settings and threshold, then
   scored once on S4 (the test snapshot).

Baseline rule: churned if no purchase in the 90 days before the cutoff.

Everything inside the sklearn Pipeline (log transform, imputer, scaler) is
fitted on training data only.

CLI:
    python -m insightos.models.churn
"""
from __future__ import annotations

import argparse
import json
import os
from pathlib import Path

import joblib
import numpy as np
import pandas as pd
from sklearn.ensemble import RandomForestClassifier
from sklearn.impute import SimpleImputer
from sklearn.linear_model import LogisticRegression
from sklearn.metrics import (
    average_precision_score,
    brier_score_loss,
    f1_score,
    precision_score,
    recall_score,
    roc_auc_score,
)
from sklearn.pipeline import Pipeline
from sklearn.preprocessing import FunctionTransformer, StandardScaler

from insightos.features import FEATURE_COLUMNS
from insightos.models.transforms import linear_feature_names, linear_inputs

TARGET = "churned"
RANDOM_STATE = 42
MODEL_NAMES = ("logistic_regression", "random_forest")
BASELINE_RECENCY_DAYS = 90

def make_model(name: str) -> Pipeline:
    if name == "logistic_regression":
        # Log transform and VIF-based column drop live in insightos.models.transforms.
        # One-order customers have no gap between orders; the median fills it and
        # `frequency` already tells the model they bought once.
        return Pipeline(
            [
                ("inputs", FunctionTransformer(linear_inputs, feature_names_out=linear_feature_names)),
                ("impute", SimpleImputer(strategy="median")),
                ("scale", StandardScaler()),
                ("model", LogisticRegression(max_iter=2000)),
            ]
        )
    if name == "random_forest":
        # Trees need no log transform, scaling or column drop. The indicator keeps
        # "only one order" visible instead of hiding it behind the imputed median.
        return Pipeline(
            [
                ("impute", SimpleImputer(strategy="median", add_indicator=True)),
                (
                    "model",
                    RandomForestClassifier(
                        n_estimators=300,
                        min_samples_leaf=20,
                        n_jobs=-1,
                        random_state=RANDOM_STATE,
                    ),
                ),
            ]
        )
    raise ValueError(f"unknown model: {name}")


def snapshot_list(snaps: pd.DataFrame) -> list[pd.DataFrame]:
    """Snapshots in time order. Needs at least 5."""
    snaps = snaps.copy()
    snaps["cutoff"] = pd.to_datetime(snaps["cutoff"])
    cutoffs = sorted(snaps["cutoff"].unique())
    if len(cutoffs) < 5:
        raise ValueError(f"need 5 snapshots, found {len(cutoffs)}")
    return [snaps[snaps["cutoff"] == c].reset_index(drop=True) for c in cutoffs]


def split_by_time(snaps: pd.DataFrame):
    """Return (train, validation, test): S0-S2, S3, S4."""
    s = snapshot_list(snaps)
    return pd.concat(s[:3], ignore_index=True), s[3], s[4]


def baseline_pred(df: pd.DataFrame) -> np.ndarray:
    return (df["recency_days"] > BASELINE_RECENCY_DAYS).astype(int).to_numpy()


def threshold_for_recall(y: np.ndarray, proba: np.ndarray, target_recall: float) -> float:
    """Highest threshold whose recall is at least `target_recall`."""
    for t in np.sort(np.unique(np.round(proba, 4)))[::-1]:
        if recall_score(y, proba >= t, zero_division=0) >= target_recall:
            return float(t)
    return float(np.min(proba))


def evaluate(y: np.ndarray, proba: np.ndarray, threshold: float) -> dict:
    pred = (proba >= threshold).astype(int)
    return {
        "threshold": round(float(threshold), 4),
        "precision": round(float(precision_score(y, pred, zero_division=0)), 4),
        "recall": round(float(recall_score(y, pred, zero_division=0)), 4),
        "f1": round(float(f1_score(y, pred, zero_division=0)), 4),
        "roc_auc": round(float(roc_auc_score(y, proba)), 4),
        "pr_auc": round(float(average_precision_score(y, proba)), 4),
        "brier": round(float(brier_score_loss(y, proba)), 4),
        "flagged_share": round(float(pred.mean()), 4),
    }


def evaluate_baseline(df: pd.DataFrame) -> dict:
    y = df[TARGET].to_numpy()
    pred = baseline_pred(df)
    return {
        "rule": f"recency_days > {BASELINE_RECENCY_DAYS}",
        "precision": round(float(precision_score(y, pred, zero_division=0)), 4),
        "recall": round(float(recall_score(y, pred, zero_division=0)), 4),
        "f1": round(float(f1_score(y, pred, zero_division=0)), 4),
        # The rule has no probability, so recency is used as its ranking score.
        "roc_auc": round(float(roc_auc_score(y, df["recency_days"])), 4),
        "pr_auc": round(float(average_precision_score(y, df["recency_days"])), 4),
        "flagged_share": round(float(pred.mean()), 4),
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


def backtest(snaps_list: list[pd.DataFrame], name: str, folds: list[int]) -> list[dict]:
    """Expanding-window backtest: for each k, train on S0..S(k-1), score Sk."""
    out = []
    for k in folds:
        train = pd.concat(snaps_list[:k], ignore_index=True)
        test = snaps_list[k]
        model = make_model(name).fit(train[FEATURE_COLUMNS], train[TARGET])
        proba = model.predict_proba(test[FEATURE_COLUMNS])[:, 1]
        y = test[TARGET].to_numpy()
        out.append(
            {
                "scored_snapshot": str(test["cutoff"].iloc[0].date()),
                "roc_auc": round(float(roc_auc_score(y, proba)), 4),
                "pr_auc": round(float(average_precision_score(y, proba)), 4),
            }
        )
    return out


def select_model(snaps_list: list[pd.DataFrame]) -> dict:
    """Pick the candidate with the best mean PR-AUC on folds S2 and S3 (never S4)."""
    results = {}
    for name in MODEL_NAMES:
        folds = backtest(snaps_list, name, folds=[2, 3])
        results[name] = {
            "folds": folds,
            "mean_pr_auc": round(float(np.mean([f["pr_auc"] for f in folds])), 4),
            "mean_roc_auc": round(float(np.mean([f["roc_auc"] for f in folds])), 4),
        }
    chosen = max(MODEL_NAMES, key=lambda n: results[n]["mean_pr_auc"])
    return {"chosen": chosen, "candidates": results}


def run(snaps: pd.DataFrame, out_dir: Path, pred_path: Path) -> dict:
    s = snaps_list = snapshot_list(snaps)
    selection = select_model(snaps_list)
    chosen = selection["chosen"]

    # Threshold on S3, from the model trained on S0-S2 (fold B).
    fold_train = pd.concat(s[:3], ignore_index=True)
    val = s[3]
    fold_model = make_model(chosen).fit(fold_train[FEATURE_COLUMNS], fold_train[TARGET])
    val_proba = fold_model.predict_proba(val[FEATURE_COLUMNS])[:, 1]
    val_rule = evaluate_baseline(val)
    threshold = threshold_for_recall(val[TARGET].to_numpy(), val_proba, val_rule["recall"])

    # Final model: refit on S0-S3, score S4 once.
    trainval = pd.concat(s[:4], ignore_index=True)
    test = s[4]
    final = make_model(chosen).fit(trainval[FEATURE_COLUMNS], trainval[TARGET])
    y_te = test[TARGET].to_numpy()
    proba_te = final.predict_proba(test[FEATURE_COLUMNS])[:, 1]
    test_metrics = evaluate(y_te, proba_te, threshold)
    baseline = evaluate_baseline(test)

    # Same-recall comparison on test: the threshold that matches the rule's recall on S4.
    # Reported for transparency only; it uses the test labels, so it is never used to choose anything.
    thr_same = threshold_for_recall(y_te, proba_te, baseline["recall"])
    same_recall = evaluate(y_te, proba_te, thr_same)

    out_dir.mkdir(parents=True, exist_ok=True)
    joblib.dump(final, out_dir / "churn_pipeline_v1.joblib")

    metrics = {
        "model_version": "v1",
        "chosen_model": chosen,
        "features": FEATURE_COLUMNS,
        "threshold": round(threshold, 4),
        "threshold_rule": "highest threshold with recall >= baseline recall on the validation snapshot",
        "risk_bands": {"medium_min": medium_band_min(threshold), "high_min": round(threshold, 4)},
        "snapshots": {
            "train": [str(x["cutoff"].iloc[0].date()) for x in s[:3]],
            "validation": str(val["cutoff"].iloc[0].date()),
            "test": str(test["cutoff"].iloc[0].date()),
        },
        "rows": {"train_final": len(trainval), "test": len(test)},
        "churn_rate": {str(x["cutoff"].iloc[0].date()): round(float(x[TARGET].mean()), 4) for x in s},
        "selection": selection,
        "validation": {
            "model": evaluate(val[TARGET].to_numpy(), val_proba, threshold),
            "baseline": val_rule,
        },
        "test": test_metrics,
        "baseline_test": baseline,
        "test_at_baseline_recall": same_recall,
        "backtest_all_folds": {
            n: backtest(snaps_list, n, folds=[2, 3, 4]) for n in MODEL_NAMES
        },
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
                "threshold_rule": "match baseline recall on validation",
                "features": len(metrics["features"]),
                "horizon_days": 90,
            }
        )
        mlflow.log_metrics({f"test_{k}": v for k, v in metrics["test"].items() if k != "threshold"})
        mlflow.log_metrics(
            {f"baseline_test_{k}": v for k, v in metrics["baseline_test"].items() if isinstance(v, float)}
        )
        for name, c in metrics["selection"]["candidates"].items():
            mlflow.log_metric(f"select_{name}_mean_pr_auc", c["mean_pr_auc"])
        mlflow.log_artifact(str(model_path.parent / "metrics_v1.json"))
        mlflow.log_artifact(str(model_path))


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--snapshots", default="data/processed/churn_snapshots.parquet")
    ap.add_argument("--out-dir", default="models")
    ap.add_argument("--predictions", default="data/processed/churn_predictions.parquet")
    ap.add_argument("--mlflow-uri", default="sqlite:///mlflow.db")
    ap.add_argument("--no-mlflow", action="store_true", help="skip experiment logging")
    args = ap.parse_args(argv)

    snaps = pd.read_parquet(args.snapshots)
    out_dir = Path(args.out_dir)
    metrics = run(snaps, out_dir, Path(args.predictions))
    if not args.no_mlflow:
        log_to_mlflow(metrics, out_dir / "churn_pipeline_v1.joblib", args.mlflow_uri)
    keys = ("chosen_model", "threshold", "selection", "test", "baseline_test", "test_at_baseline_recall")
    print(json.dumps({k: metrics[k] for k in keys}, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
