"""Transforms used inside saved pipelines.

They live in their own module (not in a script that is run with `python -m`)
so a pickled pipeline refers to `insightos.models.transforms.<name>` and can be
loaded by any other process, such as the API.
"""
from __future__ import annotations

import numpy as np
import pandas as pd

from insightos.features import FEATURE_COLUMNS

# Heavily right-skewed counts and amounts: log1p makes them usable by a linear model.
SKEWED_COLUMNS = [
    "frequency",
    "monetary_total",
    "avg_order_value",
    "orders_last_90d",
    "revenue_last_90d",
    "n_products",
    "n_cancelled_invoices",
]


def log_skewed(X: pd.DataFrame) -> pd.DataFrame:
    """log1p on the skewed columns; other columns pass through unchanged."""
    X = X.copy()
    for c in SKEWED_COLUMNS:
        X[c] = np.log1p(X[c].astype(float).clip(lower=0))
    return X


# Dropped for the linear model only, after a VIF check on the log-transformed
# training inputs (max VIF 1,557 with them, about 10 without):
# * avg_order_value: once logged, monetary_total ~ frequency + avg_order_value.
# * revenue_last_90d: 0.91 correlated with orders_last_90d.
# Backtest ROC-AUC and PR-AUC were unchanged to 3 decimals without them.
LINEAR_DROP = ["avg_order_value", "revenue_last_90d"]


def linear_inputs(X: pd.DataFrame) -> pd.DataFrame:
    """Inputs for the logistic regression: log-transformed, redundant columns removed."""
    return log_skewed(X).drop(columns=LINEAR_DROP)


def linear_feature_names(transformer, input_features):
    """Output names for linear_inputs, so the pipeline can report its feature names."""
    return [c for c in input_features if c not in LINEAR_DROP]


# Friendlier name for the column the imputer adds (1 = customer has only one order).
PRETTY = {"missingindicator_avg_days_between_orders": "one_order_customer"}


def transformed_inputs(pipeline, X: pd.DataFrame) -> pd.DataFrame:
    """Run every pipeline step except the estimator; keep the pipeline's feature names.

    Kept here (not in explain.py) so the API can use it without importing SHAP
    or matplotlib.
    """
    pre = pipeline[:-1]
    Xt = pre.transform(X[FEATURE_COLUMNS])
    names = [PRETTY.get(n, n) for n in pre.get_feature_names_out()]
    return pd.DataFrame(np.asarray(Xt, dtype=float), columns=names)
