# Model card: churn classifier v1

Artefact: `models/churn_pipeline_v1.joblib` (git-ignored; regenerate with
`python -m insightos.models.churn`). Every number below comes from
`models/metrics_v1.json` and the files in `reports/`.

## What it predicts

Whether a customer who bought before a cutoff date will make **no purchase in
the following 90 days**. The model only sees data from before the cutoff.

## Data

- UCI Online Retail II, cleaned by `insightos.cleaning` (1,003,434 sales rows, 5,852 customers).
- Five snapshots, 90 days apart (S0 to S4): 2010-09-15, 2010-12-14, 2011-03-14, 2011-06-12, 2011-09-10.
- Churn rate per snapshot: 42.5%, 69.8%, 64.8%, 67.7%, 56.5%. It moves with the season.

## How the model was chosen

**Backtest, never touching S4.** Expanding window: train on S0-S1 and score S2,
then train on S0-S2 and score S3. The candidate with the higher mean PR-AUC wins.
One validation snapshot alone was too noisy: on S3 by itself the two models were
0.003 apart.

| Candidate | PR-AUC (S2, S3) | Mean PR-AUC | Mean ROC-AUC |
|---|---|---|---|
| **Logistic regression (chosen)** | 0.847, 0.890 | **0.869** | **0.799** |
| Random forest | 0.829, 0.888 | 0.859 | 0.789 |

Gradient boosting (HistGradientBoosting) and extra derived inputs (recency
divided by the usual gap between orders) were also tried in a scratch
backtest. Neither beat these two, so they were left out.

**Inputs for the logistic regression.** Counts and amounts are log-transformed
(they are heavily skewed). A VIF check on the transformed training inputs found
near-perfect collinearity: once logged, total spend is roughly orders plus
average order value (VIF up to 1,557). `avg_order_value` and `revenue_last_90d`
(0.91 correlated with `orders_last_90d`) were removed. Backtest scores were
unchanged to three decimals, and the largest VIF fell to about 10. The
coefficients can now be read one at a time.

**Threshold.** Chosen on S3 (model trained on S0-S2): the highest threshold
whose recall matches the baseline rule's recall. The model then catches as many
churners as the rule, and is judged on how many wasted calls it saves. Tuning
for F1 instead flagged about 80% of customers, which is not a usable call list.
Threshold: **0.645**.

**Final model.** Refitted on S0-S3 (17,203 rows), scored once on S4 (5,256 rows).

## Test results (S4, 2011-09-10)

| | Precision | Recall | F1 | ROC-AUC | PR-AUC | Flagged |
|---|---|---|---|---|---|---|
| **Logistic regression, threshold 0.645** | **0.736** | **0.810** | **0.771** | **0.795** | **0.816** | 62.1% |
| Baseline rule: no purchase in last 90 days | 0.710 | 0.801 | 0.753 | 0.762 | 0.799 | 63.8% |

The model beats the rule on every measure. It catches slightly more churners
while flagging fewer customers. The gain is modest, about 2.6 points of
precision and 0.03 ROC-AUC, so the honest pitch is "a better-ranked call
list", not "a breakthrough".

The threshold chosen on S3 carried over well: on S4, the threshold that exactly
matches the rule's recall would have been 0.651 (precision 0.739). That figure
uses the test labels and is shown for transparency only; nothing was chosen with it.

Brier score 0.193 (probability accuracy; lower is better).

## What drives the predictions

Odds ratio for a one-standard-deviation increase in each input (`reports/odds_ratios.csv`):

| Input | Odds ratio | Reading |
|---|---|---|
| frequency (log) | 0.59 | More orders, much less likely to churn |
| recency_days | 1.49 | Longer since the last order, more likely to churn |
| monetary_total (log) | 0.75 | Bigger spenders churn less |
| orders_last_90d (log) | 0.85 | Recent activity lowers churn |
| avg_days_between_orders | 1.15 | Customers who buy rarely churn more |
| tenure_days | 1.14 | With orders held equal, a longer history means buying less often |
| n_cancelled_invoices (log) | 0.93 | Small effect; customers who cancel are still engaged |

SHAP (`reports/shap_summary.png`, `reports/shap_importance.csv`) agrees:
recency and frequency are the two biggest drivers, then spend and tenure.

## Risk bands

| Band | Probability | Customers (S4) | Actual churn rate |
|---|---|---|---|
| High | 0.645 and above | 3,265 | 73.6% |
| Medium | 0.323 to 0.645 | 1,300 | 37.5% |
| Low | below 0.323 | 691 | 11.3% |

Medium starts at half the threshold. The actual churn rates fall cleanly from High to Low,
so the bands mean what they say.

## Known limits

- **One test window,** in the pre-Christmas peak. The three-fold backtest
  (ROC-AUC 0.781, 0.817, 0.795) shows the spread to expect.
- **Two years of data,** with no marketing spend, demographics or product categories.
  None are invented here.
- **The threshold copies the rule's recall.** A business that values a missed
  churner differently would pick another threshold from the same model.
- **Predictions are not causal.** A high score says who is likely to leave, not which
  retention action will work.
- **Sales without a Customer ID are excluded,** because they cannot be followed over time.

## Experiment tracking

Runs are logged to a local SQLite MLflow store (`mlflow.db`, git-ignored) under the
experiment `insightos-churn`. Use `--no-mlflow` to skip logging.
