# Module 5: drift monitoring

## What it does

A model learns from past customers. If new customers look different, its scores
may stop being reliable. This module compares the current rows with the rows the
model was trained on, and says `ok`, `warn` or `alert`.

## Run it

Needs the built data and the trained model (see the README).

```bash
python -m insightos.monitoring.drift                    # writes reports/drift_report.json and .html
python -m insightos.monitoring.drift --fail-on-alert    # exit code 2 on an alert, for a scheduler
python -m insightos.monitoring.drift --current new.parquet
```

## The two measures, in plain words

- **PSI:** cut the training values into 10 equal-sized groups, then see what share
  of the new values lands in each. 0 means identical shares. From 0.10 is a
  warning and from 0.25 an alert. These are common rules of thumb, not a test.
- **KS statistic:** the largest gap between the two cumulative distributions, from
  0 to 1. From 0.10 it raises a warning. Its p-value is not used, because with
  thousands of rows even tiny differences look "significant".

The same two measures are applied to the model's churn probabilities.

## What the real data showed

Reference: the four training snapshots (17,203 rows). Current: the latest
snapshot (5,256 rows, cutoff 2011-09-10).

| Measure | PSI | Status |
| --- | --- | --- |
| `recency_days` | 0.317 | alert |
| `tenure_days` | 1.084 | reported, not alerted |
| Churn probabilities | 0.169 | warn |

**Why tenure is not alerted.** It counts days since the first purchase. The data
starts in December 2009, so it grows with every snapshot whatever customers do.
This rule was added after seeing the numbers.

**Why recency alerts, and what it means.** Customers are never removed from a
snapshot, so long-quiet ones pile up as the history grows. No customer had been
quiet for over a year in the first snapshot; 18.1% had in the latest. The alert
is real, but much of it comes from how the data is built.

**Did it hurt the model?** The latest snapshot is also the model's test set, so
the report's precision 0.736, recall 0.810 and PR-AUC 0.816 are the model card's
test results, not new evidence. Those results were measured with this shift
present and still beat the baseline rule, so the response is to record it and
keep watching, not to retrain. An alert is a reason to look, not proof that the
model is broken.

## The simulated shift

Synthetic, to show the monitor reacting to a known cause: 40% of current
customers, picked at random, stop buying for 90 more days.

| Measure | Real | Simulated |
| --- | --- | --- |
| `recency_days` PSI | 0.317 | 0.532 |
| `orders_last_90d` PSI | 0.060 | 0.311 |
| Churn probability PSI | 0.169 | 0.247 |

The score PSI stays just under the 0.25 alert line, so here the inputs catch the
shift more clearly than the scores do.

## Not covered

- No scheduler or notification: the command is run by hand or by another tool.
- Real performance can only be checked 90 days later, when the outcome is known.
- A possible improvement is to limit features to a fixed look-back window, so
  they stop growing with the history. That would change Modules 1 and 2.

## Interview points

- Input drift and performance drop are different things; check both.
- Why PSI for alerting and not KS p-values.
- Why one feature is excluded from alerts, and why recency still is not.
