"""SHAP explanations for the churn model.

Global view: mean absolute SHAP value per feature (which inputs move churn
predictions most), plus a summary plot. Per-customer view: the features that
pushed one customer's churn probability up or down the most.

The random forest's splits do not depend on scaling, so SHAP is computed on
the imputed raw features. That keeps the explanations in real units (days,
pounds) rather than standardised values.

CLI:
    python -m insightos.models.explain
"""
from __future__ import annotations

import argparse
import json
from pathlib import Path

import joblib
import matplotlib

matplotlib.use("Agg")  # no display needed; plots are saved to files

import matplotlib.pyplot as plt  # noqa: E402
import numpy as np  # noqa: E402
import pandas as pd  # noqa: E402
import shap  # noqa: E402

from insightos.features import FEATURE_COLUMNS  # noqa: E402


def _churn_values(explainer, X: pd.DataFrame) -> np.ndarray:
    """SHAP values for the 'churned' class, shape (rows, features)."""
    sv = explainer(X)
    values = np.asarray(sv.values)
    if values.ndim == 3:  # (rows, features, classes): keep the churn class
        values = values[:, :, 1]
    return values


def explain_rows(pipeline, X: pd.DataFrame) -> tuple[np.ndarray, pd.DataFrame]:
    """Return SHAP values and the imputed raw feature rows they were computed on."""
    imputer = pipeline.named_steps["impute"]
    est = pipeline.named_steps["model"]
    Xi = pd.DataFrame(imputer.transform(X[FEATURE_COLUMNS]), columns=FEATURE_COLUMNS)
    explainer = shap.TreeExplainer(est)
    return _churn_values(explainer, Xi), Xi


def global_importance(values: np.ndarray) -> pd.DataFrame:
    imp = pd.DataFrame(
        {"feature": FEATURE_COLUMNS, "mean_abs_shap": np.abs(values).mean(axis=0)}
    )
    return imp.sort_values("mean_abs_shap", ascending=False).reset_index(drop=True)


def top_drivers(values_row: np.ndarray, top: int = 3) -> list[dict]:
    """The features that moved one customer's prediction the most."""
    order = np.argsort(-np.abs(values_row))[:top]
    return [
        {"feature": FEATURE_COLUMNS[i], "shap_value": round(float(values_row[i]), 4)}
        for i in order
    ]


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--model", default="models/churn_pipeline_v1.joblib")
    ap.add_argument("--snapshots", default="data/processed/churn_snapshots.parquet")
    ap.add_argument("--reports", default="reports")
    ap.add_argument("--examples", type=int, default=3)
    args = ap.parse_args(argv)

    pipeline = joblib.load(args.model)
    snaps = pd.read_parquet(args.snapshots)
    test_cutoff = pd.to_datetime(snaps["cutoff"]).max()
    test = snaps[pd.to_datetime(snaps["cutoff"]) == test_cutoff].reset_index(drop=True)

    values, Xi = explain_rows(pipeline, test)
    reports = Path(args.reports)
    reports.mkdir(parents=True, exist_ok=True)

    global_imp = global_importance(values)
    global_imp.to_csv(reports / "shap_importance.csv", index=False)

    plt.figure(figsize=(7, 4))
    shap.summary_plot(values, Xi, feature_names=FEATURE_COLUMNS, show=False, max_display=len(FEATURE_COLUMNS))
    plt.tight_layout()
    plt.savefig(reports / "shap_summary.png", dpi=120)
    plt.close("all")

    proba = pipeline.predict_proba(test[FEATURE_COLUMNS])[:, 1]
    # Examples: the most likely churners among repeat buyers (two or more orders).
    # One-order customers look alike, so they would make dull examples.
    repeat = np.where(test["frequency"].to_numpy() >= 2)[0]
    idx = repeat[np.argsort(-proba[repeat])][: args.examples]
    examples = [
        {
            "customer_id": int(test.loc[i, "customer_id"]),
            "churn_probability": round(float(proba[i]), 4),
            "top_drivers": top_drivers(values[i]),
        }
        for i in idx
    ]
    (reports / "shap_examples.json").write_text(json.dumps(examples, indent=2) + "\n")
    print(global_imp.to_string(index=False))
    print(json.dumps(examples, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
