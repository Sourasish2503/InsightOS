"""Request and response models for the churn API.

The client sends 9 inputs per customer. The other two model inputs are
derived here, exactly as `insightos.features` builds them, so they can never
disagree with the rest:

* avg_order_value = monetary_total / frequency
* avg_days_between_orders = (tenure_days - recency_days) / (frequency - 1),
  empty for one-order customers (the pipeline imputes it)

Cross-field checks reject inputs that the feature builder could never produce
(for example, more orders in the last 90 days than in total). Every row of the
real snapshots passes these checks (see tests/test_api.py).
"""
from __future__ import annotations

from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, model_validator

from insightos.features import RECENT_WINDOW_DAYS

MAX_BATCH = 1000
# Allowance for rounding when a client sends amounts or days with few decimals.
TOL = 1e-6
# Lines of one invoice can carry different timestamps (up to 9 minutes apart in
# the data), so a one-order customer's tenure can be slightly above recency.
ONE_INVOICE_SPAN_DAYS = 1 / 24


class CustomerFeatures(BaseModel):
    # Unknown fields are an error, so a typo such as "recency" is not silently ignored.
    model_config = ConfigDict(extra="forbid", allow_inf_nan=False)

    customer_id: int | None = Field(None, description="Echoed back; not used by the model.")
    recency_days: float = Field(..., ge=0, description="Days from the last purchase to the cutoff.")
    frequency: int = Field(..., ge=1, description="Number of invoices before the cutoff.")
    monetary_total: float = Field(..., gt=0, description="Total revenue before the cutoff.")
    tenure_days: float = Field(..., ge=0, description="Days from the first purchase to the cutoff.")
    orders_last_90d: int = Field(..., ge=0)
    revenue_last_90d: float = Field(..., ge=0)
    n_products: int = Field(..., ge=1, description="Distinct stock codes bought.")
    n_cancelled_invoices: int = Field(..., ge=0)
    is_uk: bool

    @model_validator(mode="after")
    def check_consistency(self) -> "CustomerFeatures":
        errors = []
        if self.tenure_days + TOL < self.recency_days:
            errors.append("tenure_days must be >= recency_days (first purchase is not after the last)")
        if self.frequency == 1 and self.tenure_days - self.recency_days > ONE_INVOICE_SPAN_DAYS:
            errors.append("with frequency 1, tenure_days must equal recency_days (within 1 hour)")
        if self.orders_last_90d > self.frequency:
            errors.append("orders_last_90d cannot exceed frequency")
        recent = self.recency_days <= RECENT_WINDOW_DAYS
        if recent and self.orders_last_90d == 0:
            errors.append(f"recency_days <= {RECENT_WINDOW_DAYS} means at least one order in the last 90 days")
        if not recent and self.orders_last_90d > 0:
            errors.append(f"recency_days > {RECENT_WINDOW_DAYS} means no orders in the last 90 days")
        if (self.orders_last_90d == 0) != (self.revenue_last_90d == 0):
            errors.append("revenue_last_90d must be 0 exactly when orders_last_90d is 0")
        if self.revenue_last_90d > self.monetary_total * (1 + TOL) + TOL:
            errors.append("revenue_last_90d cannot exceed monetary_total")
        if errors:
            raise ValueError("; ".join(errors))
        return self

    def model_inputs(self) -> dict:
        """All 11 model inputs, with the two derived ones added."""
        row = self.model_dump(exclude={"customer_id"})
        row["is_uk"] = int(self.is_uk)
        row["avg_order_value"] = self.monetary_total / self.frequency
        row["avg_days_between_orders"] = (
            (self.tenure_days - self.recency_days) / (self.frequency - 1) if self.frequency > 1 else None
        )
        return row


class PredictRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    customers: list[CustomerFeatures] = Field(..., min_length=1, max_length=MAX_BATCH)


RiskBand = Literal["High", "Medium", "Low"]


class Prediction(BaseModel):
    customer_id: int | None
    churn_probability: float
    risk_band: RiskBand
    flagged: bool = Field(..., description="True when churn_probability >= the decision threshold.")


class PredictResponse(BaseModel):
    model_version: str
    threshold: float
    predictions: list[Prediction]


class Contribution(BaseModel):
    feature: str
    shap_value: float = Field(..., description="Log-odds pushed towards churn (+) or away from it (-).")


class ExplainResponse(BaseModel):
    model_version: str
    customer_id: int | None
    churn_probability: float
    risk_band: RiskBand
    base_log_odds: float = Field(..., description="Average log-odds over the training background.")
    log_odds: float = Field(..., description="base_log_odds + sum of all shap_value.")
    contributions: list[Contribution] = Field(..., description="Every model input, largest effect first.")
    top_drivers: list[str]


class HealthResponse(BaseModel):
    status: Literal["ok"]
    model_version: str
    model_type: str
    threshold: float
    sklearn_version: str
