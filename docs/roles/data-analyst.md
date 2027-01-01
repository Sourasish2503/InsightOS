# InsightOS for a data analyst role

**The question:** what is an online retailer earning, from whom, and which
customers are going quiet?

## Start here

| Skill | Where to look |
| --- | --- |
| SQL: CTEs, window functions, growth and ranking | [sql/06_views.sql](../../sql/06_views.sql) |
| Data modelling: star schema | [sql/04_core_tables.sql](../../sql/04_core_tables.sql) |
| Data cleaning with counts that add up | [Module 1](../module1-data-and-features.md) |
| Data-quality checks and reconciliation | [Module 3](../module3-sql-powerbi.md) |
| Power BI report, model design and DAX | [report](../../powerbi/InsightOS.pbix), [spec](../powerbi/model-spec.md), [measures](../powerbi/measures.md) |

## Findings

- **Champions are 17% of customers** and churn at 15%. Hibernating customers are
  32% and churn at 81%.
- **Gross revenue can mislead.** One product ranked 4th on gross revenue, but its
  main order was cancelled minutes later and its net revenue is £0.
- **December 2011 has only 9 days of data.** Comparing it with a full December
  shows a 20.8% fall that is not real, so growth is left blank for that month.
- **Python and SQL agree on all 13 control totals,** including £19.6 million of
  revenue.

## Not claimed

No dashboard has been published yet. There is no marketing spend, cost or
profit data, so there are no margin or campaign results.
