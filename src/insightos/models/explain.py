"""Explanations for the churn model: coefficients and SHAP.

Global view: mean absolute SHAP value per input (which inputs move churn
predictions most), a summary plot, and, for logistic regression, the
coefficients as odds ratios per one standard deviation.

Per-customer view: the inputs that pushed one customer's prediction up or
down the most.

SHAP is computed on the inputs the final estimator actually sees (after the
log transform, imputation and scaling), so the names match the pipeline's
own feature names, including the one-order-customer indicator added by the
imputer. For a logistic regression, SHAP values are in log-odds units.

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
from sklearn.linear_model import LogisticRegression  # noqa: E402

from insightos.features import FEATURE_COLUMNS  # noqa: E402
from insightos.models.transforms import PRETTY, transformed_inputs  # noqa: E402,F401

def shap_values(pipeline, X: pd.DataFrame, background: pd.DataFrame) -> tuple[np.ndarray, pd.DataFrame]:
    """SHAP values for the churn class, plus the transformed rows they explain."""
    est = pipeline[-1]
    Xt = transformed_inputs(pipeline, X)
    if isinstance(est, LogisticRegression):
        bg = transformed_inputs(pipeline, background)
        # Use the whole background sample (SHAP would otherwise subsample it to 100 rows).
        masker = shap.maskers.Independent(bg, max_samples=len(bg))
        values = shap.LinearExplainer(est, masker).shap_values(Xt)
    else:
        values = shap.TreeExplainer(est)(Xt).values
    values = np.asarray(values)
    if values.ndim == 3:  # (rows, features, classes): keep the churn class
        values = values[:, :, 1]
    return values, Xt


BACKGROUND_ROWS = 2000


def background_sample(snaps: pd.DataFrame) -> pd.DataFrame:
    """Background for SHAP: a fixed sample of the rows the final model was trained on
    (every snapshot before the test one)."""
    cut = pd.to_datetime(snaps["cutoff"])
    train = snaps[cut < cut.max()]
    return train.sample(n=min(BACKGROUND_ROWS, len(train)), random_state=0)


def background_means(pipeline, background: pd.DataFrame) -> dict:
    """Mean of each transformed input over the background.

    For a linear model with independent inputs, the SHAP value of input i is
    coef_i * (x_i - mean_i), so these means are all the API needs to explain a
    prediction exactly, without shipping SHAP or the training data.
    """
    bg = transformed_inputs(pipeline, background)
    return {
        "features": list(bg.columns),
        "means": [float(v) for v in bg.mean()],
        "rows": len(bg),
        # Fingerprint of the model these means belong to: the API refuses to
        # explain with means saved for a different (retrained) model.
        "model_intercept": float(pipeline[-1].intercept_[0]),
    }


def global_importance(values: np.ndarray, names: list[str]) -> pd.DataFrame:
    imp = pd.DataFrame({"feature": names, "mean_abs_shap": np.abs(values).mean(axis=0)})
    return imp.sort_values("mean_abs_shap", ascending=False).reset_index(drop=True)


def top_drivers(values_row: np.ndarray, names: list[str], top: int = 3) -> list[dict]:
    """The inputs that moved one customer's prediction the most (positive = towards churn)."""
    order = np.argsort(-np.abs(values_row))[:top]
    return [{"feature": names[i], "shap_value": round(float(values_row[i]), 4)} for i in order]


def odds_ratios(pipeline, names: list[str]) -> pd.DataFrame | None:
    """Logistic regression only: odds ratio for a one-standard-deviation increase."""
    est = pipeline[-1]
    if not isinstance(est, LogisticRegression):
        return None
    coef = est.coef_[0]
    out = pd.DataFrame({"feature": names, "coefficient": coef, "odds_ratio_per_sd": np.exp(coef)})
    return out.reindex(out["coefficient"].abs().sort_values(ascending=False).index).reset_index(drop=True)


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--model", default="models/churn_pipeline_v1.joblib")
    ap.add_argument("--snapshots", default="data/processed/churn_snapshots.parquet")
    ap.add_argument("--reports", default="reports")
    ap.add_argument("--examples", type=int, default=3)
    ap.add_argument("--background-out", default="models/explain_background_v1.json")
    args = ap.parse_args(argv)

    pipeline = joblib.load(args.model)
    snaps = pd.read_parquet(args.snapshots)
    cut = pd.to_datetime(snaps["cutoff"])
    test = snaps[cut == cut.max()].reset_index(drop=True)
    background = background_sample(snaps)

    values, Xt = shap_values(pipeline, test, background)
    names = list(Xt.columns)
    reports = Path(args.reports)
    reports.mkdir(parents=True, exist_ok=True)

    if isinstance(pipeline[-1], LogisticRegression):
        Path(args.background_out).write_text(json.dumps(background_means(pipeline, background), indent=2) + "\n")

    imp = global_importance(values, names)
    imp.to_csv(reports / "shap_importance.csv", index=False)
    ors = odds_ratios(pipeline, names)
    if ors is not None:
        ors.round(4).to_csv(reports / "odds_ratios.csv", index=False)

    plt.figure(figsize=(7, 4))
    shap.summary_plot(values, Xt, feature_names=names, show=False, max_display=len(names))
    plt.tight_layout()
    plt.savefig(reports / "shap_summary.png", dpi=120)
    plt.close("all")

    proba = pipeline.predict_proba(test[FEATURE_COLUMNS])[:, 1]
    # Examples: the most likely churners among repeat buyers (two or more orders).
    # One-order customers look alike, so they make dull examples.
    repeat = np.where(test["frequency"].to_numpy() >= 2)[0]
    idx = repeat[np.argsort(-proba[repeat])][: args.examples]
    examples = [
        {
            "customer_id": int(test.loc[i, "customer_id"]),
            "churn_probability": round(float(proba[i]), 4),
            "recency_days": round(float(test.loc[i, "recency_days"]), 1),
            "frequency": int(test.loc[i, "frequency"]),
            "top_drivers": top_drivers(values[i], names),
        }
        for i in idx
    ]
    (reports / "shap_examples.json").write_text(json.dumps(examples, indent=2) + "\n")
    print(imp.to_string(index=False))
    if ors is not None:
        print(ors.round(3).to_string(index=False))
    print(json.dumps(examples, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
