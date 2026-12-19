import pandas as pd
import pytest

from insightos.features import build_snapshot, default_cutoffs

CUTOFF = pd.Timestamp("2011-01-01")


def sales_frame(rows):
    df = pd.DataFrame(
        rows,
        columns=["invoice", "stock_code", "invoice_date", "revenue", "customer_id", "country"],
    )
    df["invoice_date"] = pd.to_datetime(df["invoice_date"])
    df["customer_id"] = df["customer_id"].astype("Int64")
    return df


def empty_cancellations():
    return sales_frame([]).rename(columns={})


# A: two orders before the cutoff, one inside the window  -> not churned
# B: one order before the cutoff, none in the window       -> churned
# C: first order only inside the window                    -> not in the snapshot
# D: order exactly at the cutoff                           -> window, not history
# E: no customer id                                        -> ignored
ROWS = [
    ["1", "p1", "2010-10-01 10:00", 50.0, 1, "United Kingdom"],
    ["2", "p2", "2010-12-01 10:00", 30.0, 1, "United Kingdom"],
    ["3", "p1", "2011-01-20 10:00", 20.0, 1, "United Kingdom"],
    ["4", "p1", "2010-11-01 10:00", 40.0, 2, "France"],
    ["5", "p1", "2011-01-15 10:00", 10.0, 3, "France"],
    ["6", "p1", "2011-01-01 00:00", 10.0, 4, "France"],
    ["7", "p1", "2010-12-01 10:00", 99.0, None, "France"],
    ["8", "p9", "2011-04-05 10:00", 5.0, 1, "United Kingdom"],  # marks end of observed data
]


def snapshot():
    return build_snapshot(sales_frame(ROWS), empty_cancellations(), CUTOFF, horizon_days=90)


def test_only_customers_with_history_are_included():
    snap = snapshot()
    assert set(snap["customer_id"]) == {1, 2}


def test_labels():
    snap = snapshot().set_index("customer_id")
    assert snap.loc[1, "churned"] == 0
    assert snap.loc[2, "churned"] == 1


def test_features_use_only_the_past():
    a = snapshot().set_index("customer_id").loc[1]
    assert a["frequency"] == 2
    assert a["monetary_total"] == 80.0
    assert a["recency_days"] == pytest.approx(31 - 10 / 24)  # 2010-12-01 10:00 -> 2011-01-01 00:00
    assert a["orders_last_90d"] == 1  # only the 2010-12-01 order is within 90 days before the cutoff
    assert a["is_uk"] == 1


def test_future_data_never_changes_features():
    extra = sales_frame([["9", "p3", "2011-02-10 10:00", 500.0, 1, "United Kingdom"]])
    more = pd.concat([sales_frame(ROWS), extra], ignore_index=True)
    base = snapshot().drop(columns="churned")
    after = build_snapshot(more, empty_cancellations(), CUTOFF, 90).drop(columns="churned")
    pd.testing.assert_frame_equal(base, after)


def test_unobserved_label_window_raises():
    short = sales_frame(ROWS[:-1])  # data ends 2011-01-20, window needs data to 2011-04-01
    with pytest.raises(ValueError):
        build_snapshot(short, empty_cancellations(), CUTOFF, 90)


def test_default_cutoffs_end_one_horizon_before_data_end():
    cuts = default_cutoffs(sales_frame(ROWS), horizon_days=90, n=3)
    assert len(cuts) == 3
    assert cuts[-1] == pd.Timestamp("2011-04-05") - pd.Timedelta(days=90)
    assert cuts[1] - cuts[0] == pd.Timedelta(days=90)
