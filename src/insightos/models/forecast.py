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


def seasonal_naive(history: pd.Series, horizon: int) -> np.ndarray:
    """Each future month equals the same month one year before it."""
    if len(history) < 12:
        raise ValueError("seasonal naive needs at least 12 months of history")
    return np.array([history.iloc[len(history) - 12 + i] for i in range(horizon)])


def seasonal_naive_growth(history: pd.Series, horizon: int) -> np.ndarray:
    """Seasonal naive scaled by year-on-year growth of the last 3 months."""
    if len(history) < 15:
        raise ValueError("growth-adjusted seasonal naive needs at least 15 months")
    growth = history.iloc[-3:].sum() / history.iloc[-15:-12].sum()
    return seasonal_naive(history, horizon) * growth


METHODS = {
    "seasonal_naive": seasonal_naive,
    "seasonal_naive_growth": seasonal_naive_growth,
    "arima_1_0_0": arima_forecast,
}


def rolling_origin(series: pd.Series, horizon: int = HOLDOUT_MONTHS, first_origin: int = 15) -> dict:
    """Forecast `horizon` months from every origin that has enough history.

    A single holdout can be lucky. Here every method is scored from the same
    set of start months, and the mean MAPE decides the method.
    """
    origins = list(range(first_origin, len(series) - horizon + 1))
    out = {}
    for name, fn in METHODS.items():
        mapes = []
        for o in origins:
            history, actual = series.iloc[:o], series.iloc[o : o + horizon].to_numpy()
            mapes.append(errors(actual, fn(history, horizon))["mape_pct"])
        out[name] = {"mape_by_origin": mapes, "mean_mape_pct": round(float(np.mean(mapes)), 2)}
    return {
        "origins": [str(series.index[o].date()) for o in origins],
        "horizon_months": horizon,
        "methods": out,
    }


def run(sales: pd.DataFrame) -> dict:
    series = monthly_revenue(sales)
    if len(series) < 12 + HOLDOUT_MONTHS:
        raise ValueError("need at least 15 full months for the seasonal baseline")

    backtest = rolling_origin(series)
    chosen = min(backtest["methods"], key=lambda n: backtest["methods"][n]["mean_mape_pct"])

    # The most recent holdout, kept so the latest months can be checked by eye.
    train, hold = series.iloc[:-HOLDOUT_MONTHS], series.iloc[-HOLDOUT_MONTHS:]
    actual = hold.to_numpy()
    holdout_pred = {n: fn(train, HOLDOUT_MONTHS) for n, fn in METHODS.items()}

    future = METHODS[chosen](series, FORECAST_MONTHS)
    future_index = pd.date_range(series.index[-1] + pd.offsets.MonthBegin(1), periods=FORECAST_MONTHS, freq="MS")

    return {
        "months_used": int(len(series)),
        "first_month": str(series.index[0].date()),
        "last_month": str(series.index[-1].date()),
        "rolling_origin": backtest,
        "chosen_method": chosen,
        "holdout_months": [str(d.date()) for d in hold.index],
        "holdout_actual": [round(float(v), 2) for v in actual],
        "holdout": {n: errors(actual, p) for n, p in holdout_pred.items()},
        "holdout_forecast": {n: [round(float(v), 2) for v in p] for n, p in holdout_pred.items()},
        "next_months": {
            "method": chosen,
            "months": [str(d.date()) for d in future_index],
            "forecast": [round(float(v), 2) for v in future],
        },
        "note": (
            "Only about two years of monthly data, so every origin's forecast leans on a "
            "single earlier year. Treat the forecast as indicative, not as a planning number."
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
