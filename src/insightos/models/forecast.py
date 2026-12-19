"""Monthly revenue forecast with a held-out final stretch.

* Revenue is summed per calendar month from the cleaned sales table.
* The last month in the data is dropped if it is incomplete (Dec 2011 ends on
  the 9th), so every month used is a full month.
* The last `HOLDOUT_MONTHS` months are held out. The model is fitted on the
  earlier months and scored on the held-out ones.
* The result is compared with a seasonal naive baseline (same month last year).
  With only about two years of data, that baseline is hard to beat, so it is
  always reported next to the model.

CLI:
    python -m insightos.models.forecast
"""
from __future__ import annotations

import argparse
import json
import warnings
from pathlib import Path

import numpy as np
import pandas as pd
from statsmodels.tsa.arima.model import ARIMA

HOLDOUT_MONTHS = 3
FORECAST_MONTHS = 3


def monthly_revenue(sales: pd.DataFrame) -> pd.Series:
    """Revenue per full calendar month, indexed by month start."""
    s = sales.copy()
    s["invoice_date"] = pd.to_datetime(s["invoice_date"])
    monthly = s.set_index("invoice_date")["revenue"].resample("MS").sum()
    last_day = s["invoice_date"].max()
    # Drop the final month if the data stops before its last day.
    if last_day.normalize() < (last_day + pd.offsets.MonthEnd(0)).normalize():
        monthly = monthly.iloc[:-1]
    return monthly.astype(float)


def arima_forecast(train: pd.Series, horizon: int) -> np.ndarray:
    with warnings.catch_warnings():
        warnings.simplefilter("ignore")
        fit = ARIMA(train.to_numpy(), order=(1, 0, 0), trend="c").fit()
    return np.asarray(fit.forecast(steps=horizon))


def errors(actual: np.ndarray, pred: np.ndarray) -> dict:
    err = actual - pred
    return {
        "mae": round(float(np.mean(np.abs(err))), 2),
        "mape_pct": round(float(np.mean(np.abs(err) / actual) * 100), 2),
    }


def run(sales: pd.DataFrame) -> dict:
    series = monthly_revenue(sales)
    train, hold = series.iloc[:-HOLDOUT_MONTHS], series.iloc[-HOLDOUT_MONTHS:]
    actual = hold.to_numpy()

    # Seasonal naive: each held-out month equals the same month one year earlier.
    # Those months are in the training part, so this needs at least 12 + HOLDOUT_MONTHS months.
    if len(series) < 12 + HOLDOUT_MONTHS:
        raise ValueError("need at least 15 full months for the seasonal baseline")
    naive_pred = np.array(
        [series.iloc[len(series) - HOLDOUT_MONTHS - 12 + i] for i in range(HOLDOUT_MONTHS)]
    )
    arima_pred = arima_forecast(train, HOLDOUT_MONTHS)

    # Look-ahead uses whichever method had the lower holdout MAPE.
    chosen = "seasonal_naive" if errors(actual, naive_pred)["mape_pct"] <= errors(actual, arima_pred)["mape_pct"] else "arima_1_0_0"
    if chosen == "seasonal_naive":
        future = np.array([series.iloc[len(series) - 12 + i] for i in range(FORECAST_MONTHS)])
    else:
        future = arima_forecast(series, FORECAST_MONTHS)
    future_index = pd.date_range(series.index[-1] + pd.offsets.MonthBegin(1), periods=FORECAST_MONTHS, freq="MS")

    return {
        "months_used": int(len(series)),
        "first_month": str(series.index[0].date()),
        "last_month": str(series.index[-1].date()),
        "holdout_months": [str(d.date()) for d in hold.index],
        "holdout_actual": [round(float(v), 2) for v in actual],
        "holdout": {
            "arima_1_0_0": errors(actual, arima_pred),
            "seasonal_naive": errors(actual, naive_pred),
        },
        "holdout_forecast": {
            "arima_1_0_0": [round(float(v), 2) for v in arima_pred],
            "seasonal_naive": [round(float(v), 2) for v in naive_pred],
        },
        "next_months": {
            "method": chosen,
            "months": [str(d.date()) for d in future_index],
            "forecast": [round(float(v), 2) for v in future],
        },
        "note": (
            "Only about two years of monthly data. Treat the forecast as indicative, "
            "not as a planning number."
        ),
    }


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--sales", default="data/processed/sales.parquet")
    ap.add_argument("--report", default="reports/forecast_report.json")
    args = ap.parse_args(argv)

    report = run(pd.read_parquet(args.sales))
    Path(args.report).parent.mkdir(parents=True, exist_ok=True)
    Path(args.report).write_text(json.dumps(report, indent=2) + "\n")
    print(json.dumps(report, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
