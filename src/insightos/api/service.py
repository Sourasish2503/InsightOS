"""Loads the saved churn model and answers predict and explain calls.

No FastAPI code here, so the logic can be tested on its own.

Artefacts read from the model directory (default `models/`):
* churn_pipeline_v1.joblib     the fitted sklearn Pipeline (Module 2)
* metrics_v1.json              threshold, risk bands, feature list, model version
* explain_background_v1.json   mean transformed inputs for SHAP (written by
                               `python -m insightos.models.explain`)

Loading fails loudly if the files are missing, if the installed scikit-learn
differs from the one that saved the model (a pickled model can then give wrong
answers without any error), or if the artefacts disagree with each other.
"""
from __future__ import annotations

import json
import math
import warnings
from pathlib import Path

import joblib
import numpy as np
import pandas as pd
import sklearn
from sklearn.exceptions import InconsistentVersionWarning
from sklearn.linear_model import LogisticRegression

from insightos.features import FEATURE_COLUMNS
from insightos.models.transforms import transformed_inputs


class ModelLoadError(RuntimeError):
    pass


class ChurnService:
    def __init__(self, model_dir: str | Path = "models", version: str = "v1"):
        d = Path(model_dir)
        paths = {
            "model": d / f"churn_pipeline_{version}.joblib",
            "metrics": d / f"metrics_{version}.json",
            "background": d / f"explain_background_{version}.json",
        }
        missing = [str(p) for p in paths.values() if not p.exists()]
        if missing:
            raise ModelLoadError(
                "missing model files: " + ", ".join(missing)
                + ". Train with `python -m insightos.models.churn` and "
                "`python -m insightos.models.explain` first."
            )

        with warnings.catch_warnings():
            warnings.simplefilter("error", InconsistentVersionWarning)
            try:
                self.pipeline = joblib.load(paths["model"])
            except InconsistentVersionWarning as w:
                raise ModelLoadError(
                    f"model was saved with scikit-learn {w.original_sklearn_version} "
                    f"but {sklearn.__version__} is installed; retrain or install the same version"
                ) from w

        self.metrics = json.loads(paths["metrics"].read_text())
        if self.metrics["features"] != FEATURE_COLUMNS:
            raise ModelLoadError("metrics file lists different features from insightos.features")
        self.version = self.metrics["model_version"]
        self.threshold = float(self.metrics["threshold"])
        self.medium_min = float(self.metrics["risk_bands"]["medium_min"])

        est = self.pipeline[-1]
        self.model_type = type(est).__name__
        self.can_explain = isinstance(est, LogisticRegression)
        bg = json.loads(paths["background"].read_text())
        names = list(self.pipeline[:-1].get_feature_names_out())
        if self.can_explain:
            if len(bg["features"]) != len(names):
                raise ModelLoadError("background file does not match the model's inputs")
            if abs(bg.get("model_intercept", float("nan")) - float(est.intercept_[0])) > 1e-9:
                raise ModelLoadError(
                    "background file was made for a different model; "
                    "rerun `python -m insightos.models.explain`"
                )
        self.feature_names = bg["features"]
        self.bg_means = np.asarray(bg["means"], dtype=float)

    def _frame(self, rows: list[dict]) -> pd.DataFrame:
        df = pd.DataFrame(rows)
        df["avg_days_between_orders"] = df["avg_days_between_orders"].astype(float)  # None -> NaN
        return df[FEATURE_COLUMNS]

    def risk_band(self, p: float) -> str:
        if p >= self.threshold:
            return "High"
        if p >= self.medium_min:
            return "Medium"
        return "Low"

    def predict(self, rows: list[dict]) -> np.ndarray:
        return self.pipeline.predict_proba(self._frame(rows))[:, 1]

    def explain(self, row: dict) -> dict:
        """Exact SHAP values for a logistic regression with independent inputs:
        shap_i = coef_i * (x_i - background_mean_i), in log-odds units."""
        if not self.can_explain:
            raise NotImplementedError(f"explain supports logistic regression only, not {self.model_type}")
        est = self.pipeline[-1]
        xt = transformed_inputs(self.pipeline, self._frame([row])).to_numpy()[0]
        coef = est.coef_[0]
        shap = coef * (xt - self.bg_means)
        base = float(est.intercept_[0] + coef @ self.bg_means)
        log_odds = base + float(shap.sum())
        order = np.argsort(-np.abs(shap))
        return {
            "churn_probability": 1 / (1 + math.exp(-log_odds)),
            "base_log_odds": base,
            "log_odds": log_odds,
            "contributions": [
                {"feature": self.feature_names[i], "shap_value": float(shap[i])} for i in order
            ],
        }
