# Module 2: ML engine

What it does, why each step is there, and how to run it.

## Run it

```bash
python -m insightos.cleaning --input data/raw            # or the .xlsx file
python -m insightos.features                             # churn snapshots
python -m insightos.models.churn                         # model, metrics, MLflow run
python -m insightos.models.segments                      # RFM segments, latest snapshot
python -m insightos.models.forecast                      # monthly revenue holdout
python -m insightos.models.explain                       # SHAP importance and examples
python -m pytest -q
```

Outputs: `models/` (model file, `metrics_v1.json`, `model_card.md`),
`data/processed/churn_predictions.parquet` and `segments.parquet` (for the SQL module),
`reports/` (plots and JSON reports).

## Steps and the reason for each

**Churn model.** The split is by time, not at random. A random split would
let the model learn from the future. Train on the first three snapshots,
choose the model and threshold on the fourth, and test on the fifth. Each
step is in a sklearn Pipeline, so the imputer and scaler are fitted on
training data only. The baseline rule ("no purchase in 90 days") is reported
beside the model: a model that cannot beat it is not worth shipping.

**Threshold.** Chosen on validation data to maximise F1, not left at 0.5. The default 0.5
is not tied to the business trade-off between missing a churner and spending
a retention call on someone who was staying anyway. Churners are the majority
in this data (56–70% per snapshot), so the threshold choice matters a lot.

**Segments.** RFM (recency, frequency, monetary) on the latest snapshot,
log-transformed because spend is heavily skewed, then KMeans with 4 clusters.
Silhouette scores for 3 to 6 clusters are saved; the scores are modest
(about 0.34), so the segments are a guide, not hard boundaries. Names are
assigned from the cluster centres after clustering.

**Forecast.** Monthly revenue on full months only. The last incomplete month
is dropped. ARIMA(1,0,0) was tested against the same month last year. ARIMA was
far worse on the three-month holdout (MAPE 37% vs 6%), so the seasonal baseline
is used for the forward forecast. With about two years of data, that result is
expected rather than surprising.

**SHAP.** TreeExplainer on the random forest, run on imputed raw features so
the explanations are in real units. The global summary shows which features
move predictions most. Per-customer examples come from repeat buyers, since
one-order customers look alike.

**MLflow.** Each training run logs parameters, test metrics, the baseline and
the model file to a local SQLite store (`mlflow.db`).

## Interview points

- Why the split is by time, and what leakage would look like otherwise.
- Why the threshold is picked on validation data.
- Why the model is compared with a simple rule, and what the honest gain is.
- Why the forecast uses the seasonal baseline, and what that says about the data.
- What SHAP shows and what it does not (it explains the model, not the customer).

## What I'd check first if the numbers look wrong

1. Snapshot cutoffs and the label window (`features.py` raises if the window
   is not fully observed).
2. That the validation and test snapshots are different periods.
3. That no column in `FEATURE_COLUMNS` is computed from data after the cutoff.
