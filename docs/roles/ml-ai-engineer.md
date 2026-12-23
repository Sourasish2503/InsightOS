# InsightOS for an ML or AI engineer role

**The question:** what does it take to turn a trained model into something other
software can rely on?

## Start here

| Skill | Where to look |
| --- | --- |
| Model service: `/predict`, `/explain`, `/health` | [src/insightos/api](../../src/insightos/api), [Module 4](../module4-api.md) |
| Container built and tested in CI | [Dockerfile](../../Dockerfile), [api.yml](../../.github/workflows/api.yml) |
| Drift monitoring with alerts | [Module 5](../module5-drift.md) |
| Experiment tracking with MLflow | [churn.py](../../src/insightos/models/churn.py) |
| Assistant (LangGraph) | Current state is in the [README](../../README.md#status) |

## Engineering choices

- **The service refuses to start on a mismatch:** missing files, a different
  scikit-learn version, or explanation data from another model. Wrong answers
  without an error are worse than no answers.
- **The API gives the same answers as training.** Tests compare it with the saved
  predictions for all 5,256 test customers.
- **Bad input is rejected with a reason,** including values that contradict each
  other.
- **Explanations need only numpy.** For a logistic regression, SHAP values have an
  exact formula, and a test compares them with the SHAP library.
- **Drift is measured on inputs and on scores.** The latest snapshot raises an
  alert on `recency_days` (PSI 0.317).

## Not claimed

Not deployed to a cloud service. No authentication, rate limits, load testing,
automatic retraining or alert notifications.
