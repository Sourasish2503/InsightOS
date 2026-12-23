# InsightOS for a data scientist role

**The question:** which customers will not buy in the next 90 days, and is a
model better than a simple rule?

## Start here

| Skill | Where to look |
| --- | --- |
| Problem definition and leak-free features | [Module 1](../module1-data-and-features.md) |
| Model choice, threshold, explainability | [Module 2](../module2-ml-engine.md) |
| Results and known limits | [Model card](../../models/model_card.md) |
| Drift | [Module 5](../module5-drift.md) |

## Results on the held-out snapshot (5,256 customers)

| | Precision | Recall | ROC-AUC | PR-AUC |
| --- | --- | --- | --- | --- |
| Logistic regression | 0.736 | 0.810 | 0.795 | 0.816 |
| Rule: no purchase in 90 days | 0.710 | 0.801 | 0.762 | 0.799 |

**The gain is modest, and that is the honest result.**

## Decisions worth asking about

- **Logistic regression over random forest.** It won a two-step backtest on
  earlier dates (mean PR-AUC 0.869 against 0.859) and is easier to explain.
- **Two features removed after a VIF check.** The largest VIF fell from 1,557 to
  about 10 and the backtest scores did not change.
- **The threshold matches the rule's recall,** so the comparison is "same
  churners caught, fewer wasted calls".
- **The simplest forecast won.** "Same month last year" had a 10.1% error, against
  15.9% for ARIMA.

## Not claimed

One test window, two years of data, and no experiment on whether contacting a
customer keeps them. The scores predict; they do not show cause.
