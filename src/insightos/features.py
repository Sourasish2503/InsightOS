"""Time-safe churn features and labels.

For each cutoff date ("snapshot"):

* features use only sales strictly BEFORE the cutoff;
* the label looks only at the next `horizon_days` days:
  churned = 1 if the customer has no sale in [cutoff, cutoff + horizon);
* only customers with at least one purchase before the cutoff are included;
* sales without a Customer ID are ignored (they cannot be tied to a person).

Several snapshots are built one horizon apart so the model can be trained on
earlier snapshots and tested on the latest one. That is a split by time, so
training never sees anything from the test period.

CLI:
    python -m insightos.features
"""
from __future__ import annotations

import argparse
import json
from pathlib import Path

import pandas as pd

HORIZON_DAYS = 90
RECENT_WINDOW_DAYS = 90
FEATURE_COLUMNS = [
    "recency_days",
    "frequency",
    "monetary_total",
    "avg_order_value",
    "tenure_days",
    "avg_days_between_orders",
    "orders_last_90d",
    "revenue_last_90d",
    "n_products",
    "n_cancelled_invoices",
    "is_uk",
]


def default_cutoffs(
    sales: pd.DataFrame, horizon_days: int = HORIZON_DAYS, n: int = 5
) -> list[pd.Timestamp]:
    """Cutoffs one horizon apart; the last one still has a fully observed label window."""
    last = sales["invoice_date"].max().normalize() - pd.Timedelta(days=horizon_days)
    return [last - pd.Timedelta(days=horizon_days * k) for k in range(n - 1, -1, -1)]


def build_snapshot(
    sales: pd.DataFrame,
    cancellations: pd.DataFrame,
    cutoff: str | pd.Timestamp,
    horizon_days: int = HORIZON_DAYS,
) -> pd.DataFrame:
    """Features as of `cutoff` plus the churn label for the next `horizon_days`."""
    cutoff = pd.Timestamp(cutoff)
    end = cutoff + pd.Timedelta(days=horizon_days)

    s = sales.dropna(subset=["customer_id"])
    if end > s["invoice_date"].max():
        raise ValueError(
            f"label window {cutoff.date()}..{end.date()} is not fully observed "
            f"(data ends {s['invoice_date'].max()})"
        )

    past = s[s["invoice_date"] < cutoff]
    future = s[(s["invoice_date"] >= cutoff) & (s["invoice_date"] < end)]

    g = past.groupby("customer_id")
    feat = pd.DataFrame(
        {
            "last_purchase": g["invoice_date"].max(),
            "first_purchase": g["invoice_date"].min(),
            "frequency": g["invoice"].nunique(),
            "monetary_total": g["revenue"].sum(),
            "n_products": g["stock_code"].nunique(),
        }
    )
    one_day = pd.Timedelta(days=1)
    feat["recency_days"] = (cutoff - feat["last_purchase"]) / one_day
    feat["tenure_days"] = (cutoff - feat["first_purchase"]) / one_day
    feat["avg_order_value"] = feat["monetary_total"] / feat["frequency"]
    # NaN for one-order customers; imputed later, fitted on training data only.
    feat["avg_days_between_orders"] = (
        (feat["last_purchase"] - feat["first_purchase"]) / one_day / (feat["frequency"] - 1)
    ).where(feat["frequency"] > 1)

    recent = past[past["invoice_date"] >= cutoff - pd.Timedelta(days=RECENT_WINDOW_DAYS)]
    rg = recent.groupby("customer_id")
    feat["orders_last_90d"] = rg["invoice"].nunique().reindex(feat.index, fill_value=0)
    feat["revenue_last_90d"] = rg["revenue"].sum().reindex(feat.index, fill_value=0.0)

    c = cancellations.dropna(subset=["customer_id"])
    c = c[c["invoice_date"] < cutoff]
    feat["n_cancelled_invoices"] = (
        c.groupby("customer_id")["invoice"].nunique().reindex(feat.index, fill_value=0)
    )

    last_country = past.sort_values("invoice_date").groupby("customer_id")["country"].last()
    feat["is_uk"] = (last_country.reindex(feat.index) == "United Kingdom").astype(int)

    feat["churned"] = (~feat.index.isin(future["customer_id"].unique())).astype(int)
    feat["cutoff"] = cutoff

    out = feat[["cutoff", *FEATURE_COLUMNS, "churned"]].copy()
    out.index = out.index.astype("int64")
    out.index.name = "customer_id"
    return out.reset_index()


def build_snapshots(
    sales: pd.DataFrame,
    cancellations: pd.DataFrame,
    cutoffs: list[pd.Timestamp] | None = None,
    horizon_days: int = HORIZON_DAYS,
) -> pd.DataFrame:
    cutoffs = cutoffs or default_cutoffs(sales, horizon_days)
    return pd.concat(
        [build_snapshot(sales, cancellations, c, horizon_days) for c in cutoffs],
        ignore_index=True,
    )


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--sales", default="data/processed/sales.parquet")
    ap.add_argument("--cancellations", default="data/processed/cancellations.parquet")
    ap.add_argument("--out", default="data/processed/churn_snapshots.parquet")
    ap.add_argument("--report", default="reports/churn_snapshots_report.json")
    ap.add_argument("--horizon-days", type=int, default=HORIZON_DAYS)
    args = ap.parse_args(argv)

    sales = pd.read_parquet(args.sales)
    canc = pd.read_parquet(args.cancellations)
    cutoffs = default_cutoffs(sales, args.horizon_days)
    snaps = build_snapshots(sales, canc, cutoffs, args.horizon_days)

    out = Path(args.out)
    out.parent.mkdir(parents=True, exist_ok=True)
    snaps.to_parquet(out, index=False)

    per_cutoff = snaps.groupby("cutoff")["churned"].agg(customers="size", churn_rate="mean")
    report = {
        "horizon_days": args.horizon_days,
        "test_cutoff": str(cutoffs[-1].date()),
        "snapshots": [
            {
                "cutoff": str(ts.date()),
                "customers": int(row.customers),
                "churn_rate": round(float(row.churn_rate), 4),
            }
            for ts, row in per_cutoff.iterrows()
        ],
    }
    rp = Path(args.report)
    rp.parent.mkdir(parents=True, exist_ok=True)
    rp.write_text(json.dumps(report, indent=2) + "\n")
    print(json.dumps(report, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
