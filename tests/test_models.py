import numpy as np
import pandas as pd
import pytest

from insightos.features import FEATURE_COLUMNS
from insightos.models.churn import (
    best_threshold,
    evaluate,
    evaluate_baseline,
    make_model,
    risk_band,
    split_by_time,
)
from insightos.models.explain import global_importance, top_drivers
from insightos.models.forecast import HOLDOUT_MONTHS, monthly_revenue, run as forecast_run
from insightos.models.segments import K, name_segments, rfm_matrix


def fake_snapshots(n_cutoffs=5, rows=40, seed=0):
    rng = np.random.default_rng(seed)
    frames = []
    for k in range(n_cutoffs):
        df = pd.DataFrame({c: rng.normal(size=rows) for c in FEATURE_COLUMNS})
        df["frequency"] = rng.integers(1, 10, size=rows)
        df["recency_days"] = rng.uniform(0, 300, size=rows)
        df["monetary_total"] = rng.uniform(10, 1000, size=rows)
        df["avg_days_between_orders"] = np.where(df["frequency"] > 1, 30.0, np.nan)
        df["churned"] = (df["recency_days"] > 150).astype(int)
        df["customer_id"] = np.arange(rows) + 1000 * k
        df["cutoff"] = pd.Timestamp("2010-09-15") + pd.Timedelta(days=90 * k)
        frames.append(df)
    return pd.concat(frames, ignore_index=True)


def test_split_by_time_uses_earlier_snapshots_for_training():
    snaps = fake_snapshots()
    train, val, test = split_by_time(snaps)
    assert train["cutoff"].max() < val["cutoff"].min() < test["cutoff"].min()
    assert train["cutoff"].nunique() == 3
    assert val["cutoff"].nunique() == 1 and test["cutoff"].nunique() == 1


def test_split_by_time_needs_five_snapshots():
    with pytest.raises(ValueError):
        split_by_time(fake_snapshots(n_cutoffs=4))


def test_pipeline_handles_missing_values_without_error():
    snaps = fake_snapshots()
    model = make_model("logistic_regression").fit(snaps[FEATURE_COLUMNS], snaps["churned"])
    proba = model.predict_proba(snaps[FEATURE_COLUMNS])[:, 1]
    assert np.all((proba >= 0) & (proba <= 1))


def test_best_threshold_maximises_f1_on_validation():
    y = np.array([0, 0, 0, 1, 1, 1])
    proba = np.array([0.1, 0.2, 0.3, 0.6, 0.7, 0.8])
    thr = best_threshold(y, proba)
    assert 0.3 < thr <= 0.6
    assert evaluate(y, proba, thr)["f1"] == 1.0


def test_evaluate_reports_precision_and_recall():
    y = np.array([1, 1, 0, 0])
    proba = np.array([0.9, 0.2, 0.8, 0.1])
    m = evaluate(y, proba, 0.5)
    assert m["precision"] == 0.5  # one of two predicted churners is right
    assert m["recall"] == 0.5  # one of two real churners is found


def test_baseline_flags_customers_without_recent_purchase():
    test = pd.DataFrame(
        {
            "recency_days": [10, 120, 200, 30],
            "churned": [0, 1, 1, 0],
        }
    )
    m = evaluate_baseline(test)
    assert m["precision"] == 1.0 and m["recall"] == 1.0
    assert m["predicted_churn_rate"] == 0.5


def test_risk_bands_follow_threshold():
    assert risk_band(0.9, 0.33) == "High"
    assert risk_band(0.35, 0.33) == "High"
    assert risk_band(0.2, 0.33) == "Medium"  # between half the threshold and the threshold
    assert risk_band(0.1, 0.33) == "Low"
    assert risk_band(0.3, 0.5) == "Medium"
    assert risk_band(0.2, 0.5) == "Low"


def test_segment_names_rank_recent_frequent_big_spenders_first():
    centres = pd.DataFrame(
        {
            "recency_days": [10.0, 60.0, 200.0, 400.0],
            "frequency": [20.0, 6.0, 2.0, 1.0],
            "monetary_total": [9000.0, 1500.0, 400.0, 300.0],
        }
    )
    names = name_segments(centres)
    assert names[0] == "Champions"
    assert names[3] == "Hibernating"
    assert len(set(names.values())) == K


def test_rfm_matrix_is_standardised():
    df = pd.DataFrame(
        {"recency_days": [1.0, 5.0, 9.0], "frequency": [1, 2, 3], "monetary_total": [10.0, 100.0, 1000.0]}
    )
    x = rfm_matrix(df)
    assert x.shape == (3, 3)
    assert np.allclose(x.mean(axis=0), 0, atol=1e-9)


def test_top_drivers_sorted_by_size_of_effect():
    row = np.array([0.01, -0.3, 0.2, 0.0, 0.05, 0.0, 0.0, 0.0, 0.0, 0.0, 0.0])
    drivers = top_drivers(row, top=2)
    assert [d["feature"] for d in drivers] == ["frequency", "monetary_total"]


def test_global_importance_is_sorted_and_non_negative():
    rng = np.random.default_rng(1)
    values = rng.normal(size=(50, len(FEATURE_COLUMNS)))
    imp = global_importance(values)
    assert (imp["mean_abs_shap"] >= 0).all()
    assert imp["mean_abs_shap"].is_monotonic_decreasing


def fake_sales(months=30):
    rows = []
    for m in range(months):
        start = pd.Timestamp("2009-12-01") + pd.DateOffset(months=m)
        for day in range(1, 28, 3):
            rows.append({"invoice_date": start + pd.Timedelta(days=day), "revenue": 100.0 + 10 * (m % 12)})
    # last sale on the 9th of the final month, so that month is incomplete
    rows.append({"invoice_date": start.replace(day=9), "revenue": 1.0})
    return pd.DataFrame(rows)


def test_monthly_revenue_drops_incomplete_last_month():
    sales = fake_sales(months=30)
    series = monthly_revenue(sales)
    assert series.index[-1] < sales["invoice_date"].max().replace(day=1)


def test_seasonal_baseline_repeats_the_year_before():
    sales = fake_sales(months=30)
    report = forecast_run(sales)
    series = monthly_revenue(sales)
    expected = series.iloc[-HOLDOUT_MONTHS - 12 : -12].round(2).tolist()
    assert report["holdout_forecast"]["seasonal_naive"] == expected
