import numpy as np
import pandas as pd
import pytest

from insightos.features import FEATURE_COLUMNS
from insightos.monitoring import drift


class FakeService:
    """Scores by recency only, so the tests need no trained model."""

    threshold = 0.5

    def predict(self, rows):
        return np.array([min(r["recency_days"] / 400, 1.0) for r in rows])


def customers(n=2000, seed=0):
    rng = np.random.default_rng(seed)
    df = pd.DataFrame({c: rng.gamma(2.0, 50.0, n) for c in FEATURE_COLUMNS})
    df["is_uk"] = (rng.random(n) < 0.9).astype(int)
    df["churned"] = (rng.random(n) < 0.5).astype(int)
    return df


def test_psi_is_zero_for_identical_data():
    x = customers()["recency_days"]
    assert drift.psi(x, x) == pytest.approx(0.0)


def test_psi_matches_hand_calculation_for_a_yes_no_input():
    ref = pd.Series([0] * 50 + [1] * 50)
    cur = pd.Series([0] * 20 + [1] * 80)
    expected = (0.2 - 0.5) * np.log(0.2 / 0.5) + (0.8 - 0.5) * np.log(0.8 / 0.5)
    assert drift.psi(ref, cur) == pytest.approx(expected)


def test_psi_sees_values_becoming_missing():
    ref = customers()["recency_days"]
    cur = ref.copy()
    cur.iloc[: len(cur) // 2] = np.nan
    assert drift.psi(ref, cur) > drift.PSI_ALERT


def test_psi_rejects_empty_data():
    with pytest.raises(ValueError):
        drift.psi(pd.Series([1.0]), pd.Series([], dtype=float))


def test_same_population_is_ok():
    report = drift.drift_report(FakeService(), customers(seed=1), customers(seed=2))
    assert report["status"] == "ok"
    assert "performance" in report


def test_shifted_input_and_scores_alert():
    current = customers(seed=2)
    current["recency_days"] += 200
    report = drift.drift_report(FakeService(), customers(seed=1), current)
    assert report["features"]["recency_days"]["status"] == "alert"
    assert report["scores"]["status"] == "alert"
    assert report["status"] == "alert"


def test_tenure_growth_is_reported_but_not_alerted():
    current = customers(seed=2)
    current["tenure_days"] += 500
    report = drift.drift_report(FakeService(), customers(seed=1), current)
    assert report["features"]["tenure_days"]["psi"] > drift.PSI_ALERT
    assert report["status"] == "ok"


def test_missing_column_is_refused():
    with pytest.raises(ValueError, match="recency_days"):
        drift.drift_report(FakeService(), customers(), customers().drop(columns="recency_days"))


def test_simulated_lapse_is_consistent_and_leaves_the_input_alone():
    current = customers()
    before = current.copy()
    out = drift.simulate_lapse(current)
    pd.testing.assert_frame_equal(current, before)
    moved = out["recency_days"] != current["recency_days"]
    assert 0.3 < moved.mean() < 0.5
    assert (out.loc[moved, ["orders_last_90d", "revenue_last_90d"]] == 0).all().all()
    assert "churned" not in out.columns
    with pytest.raises(ValueError):
        drift.simulate_lapse(current, days=30)


def test_html_labels_the_simulation():
    r = drift.drift_report(FakeService(), customers(seed=1), customers(seed=2))
    assert "SIMULATED" in drift.to_html({"current": r, "simulated": r})
