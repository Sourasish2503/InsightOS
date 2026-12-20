import json
import math
from pathlib import Path

import joblib
import numpy as np
import pandas as pd
import pytest
import sklearn.base
from fastapi.testclient import TestClient

from insightos.api.main import create_app
from insightos.api.schemas import MAX_BATCH, CustomerFeatures
from insightos.api.service import ChurnService, ModelLoadError
from insightos.features import FEATURE_COLUMNS
from insightos.models.churn import make_model, medium_band_min
from insightos.models.explain import background_means, transformed_inputs

THRESHOLD = 0.6


def good_customer(**overrides):
    c = {
        "customer_id": 12345,
        "recency_days": 20.5,
        "frequency": 4,
        "monetary_total": 820.0,
        "tenure_days": 300.5,
        "orders_last_90d": 2,
        "revenue_last_90d": 310.0,
        "n_products": 37,
        "n_cancelled_invoices": 1,
        "is_uk": True,
    }
    c.update(overrides)
    return c


def training_rows(n=300, seed=0):
    """Consistent fake customers (they pass the API's checks), with a churn label."""
    rng = np.random.default_rng(seed)
    freq = rng.integers(1, 12, size=n)
    recency = rng.uniform(0, 300, size=n)
    tenure = np.where(freq > 1, recency + rng.uniform(5, 400, size=n), recency)
    monetary = rng.uniform(20, 5000, size=n)
    recent = recency <= 90
    o90 = np.where(recent, np.minimum(freq, rng.integers(1, 4, size=n)), 0)
    r90 = np.where(recent, monetary * rng.uniform(0.1, 1.0, size=n), 0.0)
    df = pd.DataFrame(
        {
            "recency_days": recency,
            "frequency": freq,
            "monetary_total": monetary,
            "avg_order_value": monetary / freq,
            "tenure_days": tenure,
            "avg_days_between_orders": np.where(freq > 1, (tenure - recency) / np.maximum(freq - 1, 1), np.nan),
            "orders_last_90d": o90,
            "revenue_last_90d": r90,
            "n_products": rng.integers(1, 80, size=n),
            "n_cancelled_invoices": rng.integers(0, 3, size=n),
            "is_uk": rng.integers(0, 2, size=n),
        }
    )
    df["churned"] = ((recency > 120) | (rng.random(n) < 0.2)).astype(int)
    return df


def save_artefacts(d: Path, model_name="logistic_regression"):
    df = training_rows()
    pipe = make_model(model_name).fit(df[FEATURE_COLUMNS], df["churned"])
    joblib.dump(pipe, d / "churn_pipeline_v1.joblib")
    metrics = {
        "model_version": "v1",
        "features": FEATURE_COLUMNS,
        "threshold": THRESHOLD,
        "risk_bands": {"medium_min": medium_band_min(THRESHOLD), "high_min": THRESHOLD},
    }
    (d / "metrics_v1.json").write_text(json.dumps(metrics))
    bg = background_means(pipe, df) if model_name == "logistic_regression" else {"features": [], "means": []}
    (d / "explain_background_v1.json").write_text(json.dumps(bg))
    return pipe, df


@pytest.fixture
def model_dir(tmp_path):
    pipe, df = save_artefacts(tmp_path)
    return tmp_path, pipe, df


@pytest.fixture
def client(model_dir):
    with TestClient(create_app(str(model_dir[0]))) as c:
        yield c


# ---- health and predict ----------------------------------------------------

def test_health_reports_model(client):
    r = client.get("/health")
    assert r.status_code == 200
    body = r.json()
    assert body["status"] == "ok" and body["model_version"] == "v1"
    assert body["model_type"] == "LogisticRegression" and body["threshold"] == THRESHOLD


def test_predict_matches_the_pipeline(client, model_dir):
    _, pipe, _ = model_dir
    customers = [good_customer(), good_customer(customer_id=7, frequency=1, tenure_days=20.5, orders_last_90d=1)]
    r = client.post("/predict", json={"customers": customers})
    assert r.status_code == 200
    preds = r.json()["predictions"]
    expected = pipe.predict_proba(
        pd.DataFrame([CustomerFeatures(**c).model_inputs() for c in customers])[FEATURE_COLUMNS].astype(float)
    )[:, 1]
    assert [p["customer_id"] for p in preds] == [12345, 7]
    for p, e in zip(preds, expected):
        assert p["churn_probability"] == pytest.approx(e, abs=1e-4)
        assert p["flagged"] == (e >= THRESHOLD)
        band = "High" if e >= THRESHOLD else "Medium" if e >= THRESHOLD / 2 else "Low"
        assert p["risk_band"] == band


def test_derived_inputs_follow_the_feature_builder():
    m = CustomerFeatures(**good_customer()).model_inputs()
    assert m["avg_order_value"] == pytest.approx(820.0 / 4)
    assert m["avg_days_between_orders"] == pytest.approx((300.5 - 20.5) / 3)
    one = CustomerFeatures(**good_customer(frequency=1, tenure_days=20.5, orders_last_90d=1)).model_inputs()
    assert one["avg_days_between_orders"] is None  # imputed inside the pipeline
    assert one["is_uk"] == 1


def test_batch_limit(client):
    assert client.post("/predict", json={"customers": []}).status_code == 422
    too_many = [good_customer(customer_id=i) for i in range(MAX_BATCH + 1)]
    assert client.post("/predict", json={"customers": too_many}).status_code == 422


@pytest.mark.parametrize(
    "overrides",
    [
        {"recency_days": -1},
        {"frequency": 0},
        {"monetary_total": 0},
        {"n_products": 0},
        {"tenure_days": 10.0},  # first purchase after the last one
        {"orders_last_90d": 5},  # more recent orders than orders in total
        {"recency_days": 120.0, "orders_last_90d": 2},  # no purchase in 90 days, yet recent orders
        {"orders_last_90d": 0, "revenue_last_90d": 0.0},  # bought 20 days ago, yet no recent orders
        {"revenue_last_90d": 900.0},  # more than the total
        {"frequency": 1, "orders_last_90d": 1},  # one order, but first and last purchase differ
        {"recency": 3},  # typo for recency_days: unknown fields are rejected
        {"frequency": "four"},
    ],
)
def test_invalid_inputs_are_rejected(client, overrides):
    r = client.post("/predict", json={"customers": [good_customer(**overrides)]})
    assert r.status_code == 422


def test_missing_field_is_rejected(client):
    c = good_customer()
    del c["monetary_total"]
    assert client.post("/predict", json={"customers": [c]}).status_code == 422


def test_one_order_customer_allows_minutes_between_invoice_lines():
    CustomerFeatures(**good_customer(frequency=1, orders_last_90d=1, tenure_days=20.5 + 9 / 1440))


# ---- explain ---------------------------------------------------------------

def test_explain_adds_up_to_the_prediction(client, model_dir):
    _, pipe, _ = model_dir
    c = good_customer()
    r = client.post("/explain", json=c)
    assert r.status_code == 200
    e = r.json()
    total = e["base_log_odds"] + sum(x["shap_value"] for x in e["contributions"])
    assert total == pytest.approx(e["log_odds"], abs=1e-3)
    assert 1 / (1 + math.exp(-e["log_odds"])) == pytest.approx(e["churn_probability"], abs=1e-4)
    p = client.post("/predict", json={"customers": [c]}).json()["predictions"][0]
    assert p["churn_probability"] == e["churn_probability"]
    sizes = [abs(x["shap_value"]) for x in e["contributions"]]
    assert sizes == sorted(sizes, reverse=True)
    assert e["top_drivers"] == [x["feature"] for x in e["contributions"][:3]]
    assert len(e["contributions"]) == len(pipe[:-1].get_feature_names_out())


def test_explain_matches_shap_library(model_dir):
    shap = pytest.importorskip("shap")
    d, pipe, df = model_dir
    svc = ChurnService(d)
    rows = df[FEATURE_COLUMNS].head(20)
    bg = transformed_inputs(pipe, df)
    expected = shap.LinearExplainer(pipe[-1], shap.maskers.Independent(bg, max_samples=len(bg))).shap_values(
        transformed_inputs(pipe, rows)
    )
    for i, (_, row) in enumerate(rows.iterrows()):
        got = {c["feature"]: c["shap_value"] for c in svc.explain(row.to_dict())["contributions"]}
        np.testing.assert_allclose([got[n] for n in bg.columns], expected[i], atol=1e-9)


def test_explain_refuses_tree_models(tmp_path):
    save_artefacts(tmp_path, "random_forest")
    with TestClient(create_app(str(tmp_path))) as c:
        assert c.post("/predict", json={"customers": [good_customer()]}).status_code == 200
        assert c.post("/explain", json=good_customer()).status_code == 501


# ---- loading ---------------------------------------------------------------

def test_app_does_not_start_without_model_files(tmp_path):
    with pytest.raises(ModelLoadError, match="missing model files"):
        with TestClient(create_app(str(tmp_path))):
            pass


def test_model_saved_by_another_sklearn_version_is_refused(tmp_path, monkeypatch):
    pipe, _ = save_artefacts(tmp_path)
    monkeypatch.setattr(sklearn.base, "__version__", "0.0.1")  # stamp written into the pickle
    joblib.dump(pipe, tmp_path / "churn_pipeline_v1.joblib")
    monkeypatch.undo()
    with pytest.raises(ModelLoadError, match="scikit-learn 0.0.1"):
        ChurnService(tmp_path)


def test_background_from_another_model_is_refused(tmp_path):
    save_artefacts(tmp_path)
    f = tmp_path / "explain_background_v1.json"
    bg = json.loads(f.read_text())
    bg["model_intercept"] += 0.01  # as if the model was retrained and explain not rerun
    f.write_text(json.dumps(bg))
    with pytest.raises(ModelLoadError, match="different model"):
        ChurnService(tmp_path)


# ---- real artefacts (skipped when the data and model are not built) --------

REAL_SNAPSHOTS = Path("data/processed/churn_snapshots.parquet")
REAL_MODEL = Path("models/churn_pipeline_v1.joblib")
REAL_BACKGROUND = Path("models/explain_background_v1.json")


@pytest.mark.skipif(
    not (REAL_SNAPSHOTS.exists() and REAL_MODEL.exists() and REAL_BACKGROUND.exists()),
    reason="real data and model not built",
)
def test_real_rows_pass_validation_and_match_saved_predictions():
    snaps = pd.read_parquet(REAL_SNAPSHOTS)
    fields = [f for f in CustomerFeatures.model_fields if f != "customer_id"]
    rows = [
        CustomerFeatures(**{**{k: r[k] for k in fields}, "is_uk": bool(r["is_uk"])}).model_inputs()
        for r in snaps.to_dict("records")
    ]  # raises if any real row is rejected
    derived = pd.DataFrame(rows)
    np.testing.assert_allclose(derived["avg_order_value"], snaps["avg_order_value"], rtol=1e-12)
    np.testing.assert_allclose(
        derived["avg_days_between_orders"].astype(float), snaps["avg_days_between_orders"], rtol=1e-9
    )

    svc = ChurnService("models")
    cut = pd.to_datetime(snaps["cutoff"])
    test_mask = (cut == cut.max()).to_numpy()
    proba = svc.predict([r for r, m in zip(rows, test_mask) if m])
    saved = pd.read_parquet("data/processed/churn_predictions.parquet")
    # The saved file rounds probabilities to 4 decimals.
    np.testing.assert_allclose(proba, saved["churn_probability"].to_numpy(), rtol=0, atol=5e-5 + 1e-12)
    assert [svc.risk_band(p) for p in proba] == saved["risk_band"].tolist()
