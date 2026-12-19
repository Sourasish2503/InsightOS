# Module 2: ML engine

What it does, why each step is there, and how to run it.
Full model numbers are in [`models/model_card.md`](../models/model_card.md).

## Run it

```bash
python -m insightos.cleaning --input data/raw            # or the .xlsx file
python -m insightos.features                             # churn snapshots
python -m insightos.models.churn                         # model, metrics, MLflow run
python -m insightos.models.segments                      # RFM segments, latest snapshot
python -m insightos.models.forecast                      # monthly revenue backtest
python -m insightos.models.explain                       # odds ratios, SHAP
python -m pytest -q
```

Outputs: `models/` (model file, `metrics_v1.json`, `model_card.md`),
`data/processed/churn_predictions.parquet` and `segments.parquet` (for the SQL module),
`reports/` (plots and reports).

## Code map

| File | Job |
|---|---|
| `models/transforms.py` | Log transform and VIF-based column drop. Kept in their own module so the saved pipeline loads anywhere. |
| `models/churn.py` | Backtest, model choice, threshold, final fit, predictions, MLflow |
| `models/explain.py` | Odds ratios, SHAP summary, per-customer drivers |
| `models/segments.py` | RFM + KMeans segments |
| `models/forecast.py` | Monthly revenue, rolling-origin comparison of three methods |

## Steps and the reason for each

**Time-based split.** A random split would let the model learn from the future.
The model is chosen by a backtest on earlier snapshots (train S0-S1 → score S2,
train S0-S2 → score S3). The latest snapshot (S4) is scored once, at the end.

**Why a backtest, not one validation set.** On S3 alone, random forest beat
logistic regression by 0.003 PR-AUC. That is noise. Over two folds, logistic
regression wins (0.869 vs 0.859).

**Log transform and VIF.** Spend and order counts are heavily skewed, so they are
log-transformed for the linear model. After logging, total spend ≈ orders + average
order value, so VIF hit 1,557. Dropping `avg_order_value` and `revenue_last_90d`
left accuracy unchanged and brought the largest VIF to about 10. The coefficients
then have sensible signs and can be read one by one.

**Threshold.** Matches the baseline rule's recall on S3. The comparison becomes:
same churners caught, fewer wasted calls. F1 tuning flagged about 80% of customers.

**Baseline.** "No purchase in 90 days" is reported beside every model number. The
model beats it on all metrics on S4, by a modest margin.

**Segments.** RFM on the latest snapshot, logged spend and frequency, KMeans with 4
clusters. Silhouette is about 0.34 for 3 to 6 clusters (3 is slightly higher at 0.358).
Four were kept because, with three, one middle group holds 2,240 customers at 57%
churn. Four splits it into repeat buyers ("Loyal", about 5 orders, 49% churn) and
recent one- or two-order customers ("Needs attention", 62% churn), and those two
need different retention actions. Treat the boundaries as a guide.

**Forecast.** Monthly revenue on full months. Three methods are scored from the
same seven start months (Mar to Sep 2011), each forecasting 3 months ahead:

| Method | Mean MAPE |
|---|---|
| **Same month last year (chosen)** | **10.1%** |
| Same month last year × recent growth | 12.3% |
| ARIMA(1,0,0) | 15.9% |

ARIMA does well in spring but misses the autumn peak badly (37% error from
September). With only two years of data, nothing can learn seasonality better
than copying last year.

**SHAP.** Run on the inputs the logistic regression actually sees, with the
training data as background. For a linear model, SHAP agrees with the
coefficients; the plot shows how far each input moves individual customers.

**MLflow.** Each training run logs parameters, test and baseline metrics, the
backtest scores and the model file to `mlflow.db`.

## Interview points

- Why the split is by time, and what leakage would look like otherwise.
- Why the model was picked on a backtest, not a single validation set.
- How the VIF check changed the inputs, and why accuracy didn't move.
- Why the threshold copies the rule's recall, and what a different business would choose.
- Why the forecast is "same month last year", and why that isn't a failure.
- Bugs caught along the way: a pickled function from `__main__` (the saved model
  only loaded in the process that made it), an empty Medium band, and SHAP silently
  subsampling its background. Each now has a fix, and the first two have tests.

## What to check first if numbers look wrong

1. Snapshot cutoffs and the label window (`features.py` raises if the window
   is not fully observed).
2. That `select_model` never scores the latest snapshot (there is a test).
3. That no input in `FEATURE_COLUMNS` is computed from data after the cutoff.
