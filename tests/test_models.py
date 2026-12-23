import numpy as np
import pandas as pd
import pytest

from insightos.features import FEATURE_COLUMNS
from insightos.models.churn import (
    evaluate,
    evaluate_baseline,
    make_model,
    risk_band,
    select_model,
    snapshot_list,
    split_by_time,
    threshold_for_recall,
)
from insightos.models.explain import global_importance, top_drivers, transformed_inputs
from insightos.models.forecast import (
    HOLDOUT_MONTHS,
    monthly_revenue,
    rolling_origin,
    run as forecast_run,
)
from insightos.models.transforms import LINEAR_DROP, linear_inputs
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


@pytest.mark.parametrize("name", ["logistic_regression", "random_forest"])
def test_pipeline_handles_missing_values_without_error(name):
    snaps = fake_snapshots()
    model = make_model(name).fit(snaps[FEATURE_COLUMNS], snaps["churned"])
    proba = model.predict_proba(snaps[FEATURE_COLUMNS])[:, 1]
    assert np.all((proba >= 0) & (proba <= 1))


def test_linear_inputs_drop_redundant_columns_and_log_counts():
    snaps = fake_snapshots()
    X = linear_inputs(snaps[FEATURE_COLUMNS])
    assert not set(LINEAR_DROP) & set(X.columns)
    assert np.allclose(X["frequency"], np.log1p(snaps["frequency"]))
    assert X["recency_days"].equals(snaps["recency_days"])  # not log-transformed


def test_pipeline_feature_names_match_linear_inputs():
    snaps = fake_snapshots()
    model = make_model("logistic_regression").fit(snaps[FEATURE_COLUMNS], snaps["churned"])
    names = list(transformed_inputs(model, snaps).columns)
    assert names == [c for c in FEATURE_COLUMNS if c not in LINEAR_DROP]


def test_saved_pipeline_loads_in_a_fresh_process(tmp_path):
    """Guards against pickling functions from __main__, which only that process can load."""
    import subprocess
    import sys

    import joblib

    snaps = fake_snapshots()
    model = make_model("logistic_regression").fit(snaps[FEATURE_COLUMNS], snaps["churned"])
    path = tmp_path / "m.joblib"
    joblib.dump(model, path)
    code = f"import joblib; m = joblib.load(r'{path}'); print(type(m).__name__)"
    out = subprocess.run([sys.executable, "-c", code], capture_output=True, text=True)
    assert out.returncode == 0, out.stderr
    assert out.stdout.strip() == "Pipeline"


def test_threshold_for_recall_is_highest_threshold_reaching_target():
    y = np.array([0, 0, 1, 1, 1, 1])
    proba = np.array([0.1, 0.5, 0.4, 0.6, 0.7, 0.9])
    # Recall 0.75 needs three of the four churners: 0.9, 0.7, 0.6 -> threshold 0.6.
    assert threshold_for_recall(y, proba, 0.75) == pytest.approx(0.6)
    # Full recall needs the churner at 0.4.
    assert threshold_for_recall(y, proba, 1.0) == pytest.approx(0.4)


def test_model_selection_never_scores_the_test_snapshot():
    snaps = fake_snapshots()
    test_cutoff = str(pd.to_datetime(snaps["cutoff"]).max().date())
    sel = select_model(snapshot_list(snaps))
    scored = {f["scored_snapshot"] for c in sel["candidates"].values() for f in c["folds"]}
    assert test_cutoff not in scored
    assert sel["chosen"] in sel["candidates"]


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
    assert m["flagged_share"] == 0.5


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
    names = ["a", "b", "c", "d"]
    drivers = top_drivers(np.array([0.01, -0.3, 0.2, 0.05]), names, top=2)
    assert [d["feature"] for d in drivers] == ["b", "c"]
    assert drivers[0]["shap_value"] == -0.3


def test_global_importance_is_sorted_and_non_negative():
    rng = np.random.default_rng(1)
    values = rng.normal(size=(50, len(FEATURE_COLUMNS)))
    imp = global_importance(values, FEATURE_COLUMNS)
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


def test_rolling_origin_scores_every_method_on_the_same_origins():
    series = monthly_revenue(fake_sales(months=30))
    bt = rolling_origin(series)
    n = len(bt["origins"])
    assert n == len(series) - HOLDOUT_MONTHS - 15 + 1
    assert all(len(m["mape_by_origin"]) == n for m in bt["methods"].values())


def test_forecast_picks_the_method_with_lowest_mean_error():
    report = forecast_run(fake_sales(months=30))
    methods = report["rolling_origin"]["methods"]
    best = min(methods, key=lambda k: methods[k]["mean_mape_pct"])
    assert report["chosen_method"] == best == report["next_months"]["method"]


def test_training_run_is_logged_to_mlflow(tmp_path, monkeypatch):
    mlflow = pytest.importorskip("mlflow")
    monkeypatch.chdir(tmp_path)  # MLflow writes its artefact folder here
    from insightos.models.churn import log_to_mlflow, run

    metrics = run(fake_snapshots(rows=200), tmp_path, tmp_path / "predictions.parquet")
    uri = f"sqlite:///{(tmp_path / 'mlflow.db').as_posix()}"
    log_to_mlflow(metrics, tmp_path / "churn_pipeline_v1.joblib", uri)

    logged = mlflow.search_runs(experiment_names=["insightos-churn"])
    assert len(logged) == 1
    assert logged.loc[0, "params.chosen_model"] == metrics["chosen_model"]
    assert logged.loc[0, "metrics.test_pr_auc"] == pytest.approx(metrics["test"]["pr_auc"])
