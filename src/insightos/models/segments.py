"""Customer segments (RFM + KMeans) on the latest snapshot.

Each customer gets three numbers as of the snapshot cutoff: recency (days since
the last purchase), frequency (number of orders) and monetary (total spend).
They are log-transformed (spend and order counts are heavily skewed), scaled,
and clustered with KMeans. The number of clusters is fixed at 4 so the
segments stay easy to explain; silhouette scores for 3 to 6 clusters are saved
so the choice can be checked.

Segment names come from the cluster centres after clustering, so the names
always match what the clusters actually contain.

CLI:
    python -m insightos.models.segments
"""
from __future__ import annotations

import argparse
import json
from pathlib import Path

import numpy as np
import pandas as pd
from sklearn.cluster import KMeans
from sklearn.metrics import silhouette_score
from sklearn.preprocessing import StandardScaler

RFM_COLUMNS = ["recency_days", "frequency", "monetary_total"]
SEGMENT_ORDER = ["Champions", "Loyal", "Needs attention", "Hibernating"]
RANDOM_STATE = 42
K = 4


def rfm_matrix(df: pd.DataFrame) -> np.ndarray:
    x = pd.DataFrame(
        {
            "recency": df["recency_days"].astype(float),
            "frequency": np.log1p(df["frequency"].astype(float)),
            "monetary": np.log1p(df["monetary_total"].astype(float).clip(lower=0)),
        }
    )
    return StandardScaler().fit_transform(x)


def silhouette_by_k(x: np.ndarray, ks=(3, 4, 5, 6)) -> dict[int, float]:
    out = {}
    for k in ks:
        labels = KMeans(n_clusters=k, n_init=10, random_state=RANDOM_STATE).fit_predict(x)
        out[k] = round(float(silhouette_score(x, labels)), 4)
    return out


def name_segments(centres: pd.DataFrame) -> dict[int, str]:
    """Name the 4 clusters by how recent, frequent and high-spending they are.

    `centres` holds the cluster means in original units (recency, frequency, monetary).
    Score = good recency (low days) + frequency + spend, each ranked within the clusters.
    """
    rank_recency = centres["recency_days"].rank(ascending=False)  # 4 = most recent
    rank_freq = centres["frequency"].rank()
    rank_money = centres["monetary_total"].rank()
    score = rank_recency + rank_freq + rank_money
    order = score.sort_values(ascending=False).index.tolist()
    return {int(cid): SEGMENT_ORDER[i] for i, cid in enumerate(order)}


def segment_customers(snap: pd.DataFrame) -> tuple[pd.DataFrame, dict]:
    """Cluster customers in one snapshot. Returns (assignments, summary)."""
    x = rfm_matrix(snap)
    km = KMeans(n_clusters=K, n_init=10, random_state=RANDOM_STATE).fit(x)
    labels = km.labels_

    centres = snap.assign(cluster=labels).groupby("cluster")[RFM_COLUMNS].mean()
    names = name_segments(centres)

    out = pd.DataFrame(
        {
            "customer_id": snap["customer_id"].to_numpy(),
            "cutoff": snap["cutoff"].to_numpy(),
            "cluster": labels,
            "segment": [names[int(c)] for c in labels],
        }
    )
    summary = {
        "k": K,
        "silhouette_by_k": silhouette_by_k(x),
        "segments": [
            {
                "segment": names[int(cid)],
                "customers": int((labels == cid).sum()),
                "share_of_customers": round(float((labels == cid).mean()), 4),
                "avg_recency_days": round(float(centres.loc[cid, "recency_days"]), 1),
                "avg_frequency": round(float(centres.loc[cid, "frequency"]), 2),
                "avg_monetary_total": round(float(centres.loc[cid, "monetary_total"]), 2),
                "churn_rate_in_next_90_days": round(
                    float(snap.loc[labels == cid, "churned"].mean()), 4
                )
                if "churned" in snap.columns
                else None,
            }
            for cid in sorted(names, key=lambda c: SEGMENT_ORDER.index(names[c]))
        ],
    }
    return out, summary


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--snapshots", default="data/processed/churn_snapshots.parquet")
    ap.add_argument("--out", default="data/processed/segments.parquet")
    ap.add_argument("--report", default="reports/segments_report.json")
    args = ap.parse_args(argv)

    snaps = pd.read_parquet(args.snapshots)
    latest = pd.to_datetime(snaps["cutoff"]).max()
    snap = snaps[pd.to_datetime(snaps["cutoff"]) == latest].reset_index(drop=True)

    assignments, summary = segment_customers(snap)
    summary["cutoff"] = str(pd.Timestamp(latest).date())
    Path(args.out).parent.mkdir(parents=True, exist_ok=True)
    assignments.to_parquet(args.out, index=False)
    Path(args.report).parent.mkdir(parents=True, exist_ok=True)
    Path(args.report).write_text(json.dumps(summary, indent=2) + "\n")
    print(json.dumps(summary, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
