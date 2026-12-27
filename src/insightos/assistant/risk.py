"""Churn scores for the latest snapshot, from the saved model.

The snapshot is historical (the data ends in December 2011), so "now" for the
assistant means the latest cutoff date.
"""
from __future__ import annotations

from pathlib import Path

import pandas as pd

from insightos.api.service import ChurnService
from insightos.features import FEATURE_COLUMNS

REVENUE_ASSUMPTION = (
    "revenue_at_risk is an estimate, not a model output: churn probability x the "
    "customer's average 90-day spend over their history; money is in pounds sterling"
)
MAX_LISTED = 25


class RiskTable:
    def __init__(self, service: ChurnService, snapshots: pd.DataFrame):
        self.service = service
        latest = snapshots["cutoff"].max()
        # the real outcome ('churned') is dropped so no tool can leak it
        rows = snapshots[snapshots["cutoff"] == latest].drop(columns=["churned"], errors="ignore")
        self.cutoff = str(pd.Timestamp(latest).date())
        self.rows = rows.set_index("customer_id", drop=False)
        p = service.predict(self.rows[FEATURE_COLUMNS].to_dict("records"))
        spend_90d = self.rows["monetary_total"] / self.rows["tenure_days"].clip(lower=90) * 90
        self.scores = pd.DataFrame(
            {"probability": p, "revenue_at_risk": p * spend_90d.to_numpy()}, index=self.rows.index
        )

    @classmethod
    def load(cls, model_dir="models", snapshots="data/processed/churn_snapshots.parquet"):
        if not Path(snapshots).exists():
            raise FileNotFoundError(f"{snapshots} not found: run `python -m insightos.features`")
        return cls(ChurnService(model_dir), pd.read_parquet(snapshots))

    def __contains__(self, customer_id: int) -> bool:
        return customer_id in self.scores.index

    def _summary(self, cid: int) -> dict:
        p = float(self.scores.at[cid, "probability"])
        return {
            "customer_id": int(cid),
            "churn_probability": round(p, 4),
            "risk_band": self.service.risk_band(p),
            "revenue_at_risk": round(float(self.scores.at[cid, "revenue_at_risk"]), 2),
            "recency_days": round(float(self.rows.at[cid, "recency_days"])),
            "orders": int(self.rows.at[cid, "frequency"]),
            "total_spend": round(float(self.rows.at[cid, "monetary_total"]), 2),
        }

    def top(self, limit: int = 10, sort_by: str = "probability") -> dict:
        if sort_by not in ("probability", "revenue_at_risk"):
            raise ValueError("sort_by must be 'probability' or 'revenue_at_risk'")
        ids = self.scores[sort_by].sort_values(ascending=False).head(max(1, min(limit, MAX_LISTED))).index
        bands = self.scores["probability"].map(self.service.risk_band).value_counts()
        return {
            "as_of": self.cutoff,
            "customers_scored": len(self.scores),
            "band_counts": {k: int(v) for k, v in bands.items()},
            "band_limits": {
                "High": f"probability {self.service.threshold:.3f} and above",
                "Medium": f"probability {self.service.medium_min:.3f} to {self.service.threshold:.3f}",
                "Low": f"probability below {self.service.medium_min:.3f}",
            },
            "note": f"lists {len(ids)} of {len(self.scores)} customers (at most {MAX_LISTED}); "
                    "band_counts and band_limits cover all of them",
            "assumption": REVENUE_ASSUMPTION,
            "customers": [self._summary(i) for i in ids],
        }

    def customer(self, customer_id: int) -> dict:
        if customer_id not in self:
            # a finding, not a failure: the lookup worked and there is no such customer
            return {"as_of": self.cutoff, "customer_id": int(customer_id), "found": False,
                    "note": f"customer {customer_id} is not in the {self.cutoff} snapshot, so there is no churn score"}
        out = {"as_of": self.cutoff, "assumption": REVENUE_ASSUMPTION, **self._summary(customer_id)}
        if self.service.can_explain:
            row = self.rows.loc[[customer_id], FEATURE_COLUMNS].to_dict("records")[0]
            out["top_drivers_log_odds"] = self.service.explain(row)["contributions"][:4]
        return out
