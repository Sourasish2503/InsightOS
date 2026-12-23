"""Drift report: does new customer data still look like the training data?

Compares a "current" set of customers with the reference rows the model was
trained on (every snapshot before the latest one):

* each model input: PSI (Population Stability Index) and the KS statistic
* the model's churn probabilities: the same two numbers
* if the current rows already have the real outcome (`churned`), the model's
  precision, recall and PR-AUC on them, which says whether drift did damage

Alert rules (common PSI rules of thumb, not statistical tests):

* PSI >= 0.25 on an input or on the scores: "alert"
* PSI >= 0.10 or KS >= 0.10: "warn"
* otherwise "ok"

KS p-values are not used: with thousands of rows, tiny harmless differences
are already "significant".

`tenure_days` is reported but never raises the status above "ok". It is counted
from a customer's first purchase, and the data starts in December 2009, so it
grows from one snapshot to the next even when customers behave the same.

The same report is also made for a simulated shift (clearly labelled), to show
the alert firing on a change whose cause is known.

CLI:
    python -m insightos.monitoring.drift
    python -m insightos.monitoring.drift --current new_customers.parquet --fail-on-alert
"""
from __future__ import annotations

import argparse
import html
import json
from pathlib import Path

import numpy as np
import pandas as pd
from scipy.stats import ks_2samp
from sklearn.metrics import average_precision_score, precision_score, recall_score

from insightos.api.service import ChurnService
from insightos.features import FEATURE_COLUMNS, RECENT_WINDOW_DAYS

PSI_WARN = 0.10
PSI_ALERT = 0.25
KS_WARN = 0.10
EXPECTED_TO_GROW = {"tenure_days"}
EMPTY_SHARE = 1e-4  # stands in for an empty bin, so the log stays finite
LEVELS = ("ok", "warn", "alert")


def psi(reference: pd.Series, current: pd.Series, bins: int = 10) -> float:
    """Population Stability Index, with bins cut at the reference quantiles.

    Missing values form their own bin, so a change in how often a value is
    missing also counts as drift.
    """
    ref = reference.to_numpy(dtype=float)
    cur = current.to_numpy(dtype=float)
    if len(ref) == 0 or len(cur) == 0:
        raise ValueError("psi needs at least one reference row and one current row")
    known = ref[~np.isnan(ref)]
    values = np.unique(known)
    if len(values) <= bins:
        # Few distinct values (such as a yes/no input): one bin per value.
        edges = (values[1:] + values[:-1]) / 2
    else:
        edges = np.unique(np.quantile(known, np.linspace(0, 1, bins + 1))[1:-1])

    def shares(x: np.ndarray) -> np.ndarray:
        missing = np.isnan(x)
        counts = np.bincount(np.searchsorted(edges, x[~missing], side="right"), minlength=len(edges) + 1)
        counts = np.append(counts, missing.sum())
        return np.clip(counts / len(x), EMPTY_SHARE, None)

    p, q = shares(ref), shares(cur)
    return float(np.sum((q - p) * np.log(q / p)))


def compare(reference: pd.Series, current: pd.Series) -> dict:
    a, b = reference.dropna(), current.dropna()
    ks = float(ks_2samp(a, b).statistic) if len(a) and len(b) else None
    value = psi(reference, current)
    if value >= PSI_ALERT:
        status = "alert"
    elif value >= PSI_WARN or (ks is not None and ks >= KS_WARN):
        status = "warn"
    else:
        status = "ok"

    def median(s: pd.Series):
        return round(float(s.median()), 4) if len(s) else None

    return {
        "psi": round(value, 4),
        "ks": None if ks is None else round(ks, 4),
        "reference_median": median(a),
        "current_median": median(b),
        "status": status,
    }


def score(service: ChurnService, rows: pd.DataFrame) -> pd.Series:
    return pd.Series(service.predict(rows[FEATURE_COLUMNS].to_dict("records")))


def performance(y: pd.Series, proba: pd.Series, threshold: float) -> dict:
    pred = proba >= threshold
    return {
        "churn_rate": round(float(y.mean()), 4),
        "precision": round(float(precision_score(y, pred, zero_division=0)), 4),
        "recall": round(float(recall_score(y, pred, zero_division=0)), 4),
        "pr_auc": round(float(average_precision_score(y, proba)), 4),
    }


def drift_report(service: ChurnService, reference: pd.DataFrame, current: pd.DataFrame) -> dict:
    missing = [c for c in FEATURE_COLUMNS if c not in current.columns]
    if missing:
        raise ValueError(f"current data lacks columns: {', '.join(missing)}")

    features = {}
    for name in FEATURE_COLUMNS:
        result = compare(reference[name], current[name])
        if name in EXPECTED_TO_GROW:
            result["status"] = "ok"
            result["note"] = "grows with the length of the data history; not alerted"
        features[name] = result

    proba = score(service, current)
    scores = compare(score(service, reference), proba)
    statuses = [f["status"] for f in features.values()] + [scores["status"]]
    report = {
        "status": max(statuses, key=LEVELS.index),
        "reference_rows": len(reference),
        "current_rows": len(current),
        "features": features,
        "scores": scores,
    }
    if "churned" in current.columns and current["churned"].notna().all():
        report["performance"] = performance(current["churned"].astype(int), proba, service.threshold)
    return report


def simulate_lapse(current: pd.DataFrame, share: float = 0.4, days: int = 90, seed: int = 0) -> pd.DataFrame:
    """Synthetic shift: a random `share` of customers stop buying for `days` more days.

    Their recency and tenure grow by `days`, and their last-90-day activity
    becomes zero, which is what the feature builder would produce. The real
    outcome column is dropped, because it does not belong to made-up rows.
    """
    out = current.drop(columns=["churned"], errors="ignore").reset_index(drop=True)
    picked = np.random.default_rng(seed).random(len(out)) < share
    if days < RECENT_WINDOW_DAYS:
        raise ValueError(f"days must be at least {RECENT_WINDOW_DAYS} to empty the recent window")
    out.loc[picked, ["recency_days", "tenure_days"]] += days
    out.loc[picked, ["orders_last_90d", "revenue_last_90d"]] = 0
    return out


def to_html(report: dict) -> str:
    colour = {"ok": "#d9f2d9", "warn": "#fff1c2", "alert": "#f9d0d0"}

    def table(title: str, r: dict) -> str:
        rows = "".join(
            f"<tr style='background:{colour[v['status']]}'><td>{html.escape(n)}</td>"
            f"<td>{v['psi']}</td><td>{v['ks']}</td><td>{v['reference_median']}</td>"
            f"<td>{v['current_median']}</td><td>{v['status']}</td>"
            f"<td>{html.escape(v.get('note', ''))}</td></tr>"
            for n, v in [*r["features"].items(), ("churn probability", r["scores"])]
        )
        perf = ""
        if "performance" in r:
            perf = "<p>Model on these rows: " + ", ".join(f"{k} {v}" for k, v in r["performance"].items()) + "</p>"
        return (
            f"<h2>{html.escape(title)}: {r['status'].upper()}</h2>"
            f"<p>{r['reference_rows']} reference rows, {r['current_rows']} current rows</p>{perf}"
            "<table><tr><th>input</th><th>PSI</th><th>KS</th><th>reference median</th>"
            f"<th>current median</th><th>status</th><th>note</th></tr>{rows}</table>"
        )

    body = table("Current data", report["current"])
    if "simulated" in report:
        body += table("SIMULATED shift (synthetic, not real customers)", report["simulated"])
    return (
        "<!doctype html><meta charset='utf-8'><title>InsightOS drift report</title>"
        "<style>body{font-family:sans-serif}table{border-collapse:collapse}"
        "td,th{border:1px solid #999;padding:4px 8px}</style>"
        f"<h1>InsightOS drift report</h1>{body}\n"
    )


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--snapshots", default="data/processed/churn_snapshots.parquet")
    ap.add_argument("--current", help="parquet with the model inputs; default: the latest snapshot")
    ap.add_argument("--model-dir", default="models")
    ap.add_argument("--report", default="reports/drift_report.json")
    ap.add_argument("--fail-on-alert", action="store_true", help="exit with code 2 if the current data alerts")
    args = ap.parse_args(argv)

    snaps = pd.read_parquet(args.snapshots)
    cutoff = pd.to_datetime(snaps["cutoff"])
    reference = snaps[cutoff < cutoff.max()]
    current = pd.read_parquet(args.current) if args.current else snaps[cutoff == cutoff.max()]

    service = ChurnService(args.model_dir)
    report = {
        "thresholds": {"psi_warn": PSI_WARN, "psi_alert": PSI_ALERT, "ks_warn": KS_WARN},
        "current": drift_report(service, reference, current),
        "simulated": drift_report(service, reference, simulate_lapse(current)),
    }
    report["simulated"]["description"] = "40% of current customers, chosen at random, lapse for 90 more days"

    path = Path(args.report)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(report, indent=2) + "\n")
    path.with_suffix(".html").write_text(to_html(report))

    for name in ("current", "simulated"):
        r = report[name]
        flagged = [n for n, v in r["features"].items() if v["status"] == "alert"]
        print(f"{name}: {r['status'].upper()}  score PSI {r['scores']['psi']}  inputs in alert: {flagged}")
    return 2 if args.fail_on_alert and report["current"]["status"] == "alert" else 0


if __name__ == "__main__":
    raise SystemExit(main())
