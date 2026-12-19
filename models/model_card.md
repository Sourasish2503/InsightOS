# Model card: churn classifier v1

Artefact: `models/churn_pipeline_v1.joblib` (git-ignored; regenerate with
`python -m insightos.models.churn`). Numbers below come from `models/metrics_v1.json`.

## What it predicts

Whether a customer who bought before a cutoff date will make **no purchase in
the following 90 days**. The model only sees data from before the cutoff.

## Data and split

- UCI Online Retail II, cleaned by `insightos.cleaning` (1,003,434 sales rows, 5,852 customers).
- Five snapshots, 90 days apart: 2010-09-15, 2010-12-14, 2011-03-14, 2011-06-12, 2011-09-10.
- Train: first three snapshots (12,252 rows, churn rate 60.4%).
- Validation: 2011-06-12 (4,951 rows, churn rate 67.7%). Used to choose the model type and the threshold.
- Test: 2011-09-10 (5,256 rows, churn rate 56.5%). Used once, for the final numbers.
- The final model is refitted on train + validation with the same settings and threshold.

## Models compared (validation)

| Model | PR-AUC | ROC-AUC | F1 at chosen threshold | Threshold |
|---|---|---|---|---|
| Logistic regression | 0.885 | 0.813 | 0.848 | 0.28 |
| **Random forest (chosen)** | **0.888** | **0.815** | **0.854** | **0.33** |

The gap is very small. Both models are close, and the random forest was chosen on PR-AUC only.

## Test results (2011-09-10 snapshot)

| | Precision | Recall | F1 | ROC-AUC | PR-AUC |
|---|---|---|---|---|---|
| **Random forest, threshold 0.33** | 0.660 | 0.960 | 0.782 | 0.796 | 0.818 |
| Baseline rule: no purchase in last 90 days | 0.710 | 0.801 | 0.753 | 0.762 | n/a |

The model catches far more churners than the baseline (recall 96% vs 80%), but
its precision is lower (66% vs 71%). It flags 82% of customers as likely to churn,
against an actual churn rate of 56%, so it casts a wide net. Its gain over the
baseline is real but modest: about +0.03 ROC-AUC and +0.03 F1. Whether that is
worth the extra complexity is a business call, not a modelling one.

## Features

`recency_days`, `frequency`, `monetary_total`, `avg_order_value`, `tenure_days`,
`avg_days_between_orders` (imputed with the training median), `orders_last_90d`,
`revenue_last_90d`, `n_products`, `n_cancelled_invoices`, `is_uk`.

What drives predictions (mean absolute SHAP, `reports/shap_importance.csv`):
recency, frequency, monetary total, and average days between orders are the top four.

## Risk bands

- High: probability at or above the threshold (0.33).
- Medium: between half the threshold (0.165) and the threshold.
- Low: below 0.165.

## Known limits

- **One test window.** The test snapshot falls in the pre-Christmas peak, and the churn rate swings
  by season (42% to 70% across snapshots). Results could look different in another period.
- **Only two years of data**, with no marketing spend, demographics or product categories.
  No such fields are invented here.
- **The threshold is tuned for F1.** A business with a different cost of a missed churner
  would want a different threshold.
- **Predictions are not causal.** A high-risk score says who is likely to leave, not which
  retention action will work.
- **Sales without a Customer ID are excluded**, because they cannot be followed over time.
  A customer only enters a snapshot once they have bought before its cutoff.

## Experiment tracking

Runs are logged to a local SQLite MLflow store (`mlflow.db`, git-ignored) under the experiment `insightos-churn`.
