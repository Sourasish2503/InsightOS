# InsightOS

Which customers of an online retailer are about to stop buying, and what is the
business earning from them? InsightOS answers that from two years of raw
transactions: data cleaning, a churn model, customer segments, a revenue
forecast, a SQL Server star schema, a prediction API and an AI assistant.

**See it:** [try the churn model in your browser](https://portfolio-chi-brown-51.vercel.app/)
or [read the case study](https://portfolio-chi-brown-51.vercel.app/insightos).

**Reading for a role?** [Data analyst](docs/roles/data-analyst.md) ·
[Data scientist](docs/roles/data-scientist.md) ·
[Data engineer](docs/roles/data-engineer.md) ·
[ML / AI engineer](docs/roles/ml-ai-engineer.md)

## Status

| Part | State |
| --- | --- |
| Data cleaning, churn features and labels | Built |
| Churn model, RFM segments, revenue forecast, SHAP, MLflow | Built |
| SQL Server star schema, views, data-quality checks | Built, tested in CI on SQL Server 2022 and 2025 |
| Power BI report | Built in Power BI Desktop, 4 pages; nine totals match SQL Server |
| FastAPI service and Docker image | Built, smoke-tested in CI |
| Drift monitoring (PSI, KS, alerts) | Built |
| LangGraph assistant with a read-only SQL guard and human approval | Built; passed 11 of 12 unseen test questions with a real LLM ([details](docs/module6-assistant.md#evaluation)) |

## Power BI report

Four pages on the SQL Server star schema. Download [InsightOS.pbix](powerbi/InsightOS.pbix)
to open it in Power BI Desktop.

**Sales overview:** revenue, orders, customers and year-on-year growth.

![Sales overview page](docs/powerbi/screenshots/overview.png)

**Products and countries:** top products, cancellations and the largest markets outside the UK.

![Products and countries page](docs/powerbi/screenshots/products-countries.png)

**Customer risk:** risk bands by segment, and the customers most likely to stop buying.

![Customer risk page](docs/powerbi/screenshots/customer-risk.png)

**Data check:** nine totals compared between SQL Server and Power BI.

![Data check page](docs/powerbi/screenshots/data-check.png)

## How it fits together

```mermaid
flowchart LR
    A[UCI Online Retail II] --> B[Cleaning]
    B --> C[Churn snapshots]
    C --> D[Churn model]
    C --> E[RFM segments]
    B --> F[Revenue forecast]
    D --> G[FastAPI: predict, explain]
    D --> J[Drift report]
    C --> J
    B --> H[(SQL Server star schema)]
    D --> H
    E --> H
    H --> I[Power BI report]
    H --> K[LangGraph assistant]
    D --> K
```

## Tech stack

| Part | Tools |
| --- | --- |
| Data and features | Python, pandas, Parquet |
| Models | scikit-learn, statsmodels, SHAP, MLflow |
| Warehouse | SQL Server 2022 and 2025, T-SQL |
| Service | FastAPI, Pydantic, Docker |
| Assistant | LangGraph, Groq (`openai/gpt-oss-120b`), sqlglot |
| Monitoring | PSI and KS statistics, written from scratch |
| Tests | pytest, GitHub Actions |

## Results

All numbers come from the files in [reports/](reports) and
[models/metrics_v1.json](models/metrics_v1.json).

**Data.** 1,067,371 raw rows become 1,003,434 sales rows, 5,852 customers and
39,516 invoices. Duplicates, cancellations, fee lines and invalid rows are
counted separately, and the counts add back up to the input.

**Churn** means no purchase in the 90 days after a cutoff date. Features use only
data from before the cutoff. The model is chosen on earlier time windows and
then scored once on the latest one (5,256 customers).

| | Precision | Recall | F1 | ROC-AUC | PR-AUC |
| --- | --- | --- | --- | --- | --- |
| Logistic regression | 0.736 | 0.810 | 0.771 | 0.795 | 0.816 |
| Baseline: no purchase in the last 90 days | 0.710 | 0.801 | 0.753 | 0.762 | 0.799 |

The gain over the simple rule is modest: a better-ranked call list, not a
breakthrough. Details are in the [model card](models/model_card.md).

**Segments** (KMeans on recency, frequency and spend):

| Segment | Share of customers | Churned in the next 90 days |
| --- | --- | --- |
| Champions | 17% | 15% |
| Loyal | 31% | 49% |
| Needs attention | 20% | 62% |
| Hibernating | 32% | 81% |

**Forecast.** Over seven rolling start months, three months ahead, "same month
last year" had a mean error (MAPE) of 10.1%. It beat a growth-adjusted version
(12.3%) and ARIMA(1,0,0) (15.9%), so it is the method used.

**Drift.** Compared with the training rows, the latest snapshot alerts on
`recency_days` (PSI 0.317), mostly because long-quiet customers pile up as the
history grows. See [drift monitoring](docs/module5-drift.md).

**Assistant.** With `openai/gpt-oss-120b`, 11 of 12 new unseen questions
passed (refusing everything would pass 2), after 10 of 12 on an earlier version. On the 22
questions also used while fixing faults, 21 passed. Both current failures are the same open
fault: it can give the size of a risk band when asked for a segment. The checks look for
expected words, tool use and drafts, so a pass is not proof of a good answer. [Details](docs/module6-assistant.md#evaluation).

**SQL.** 13 control totals, including row counts and revenue, match between
Python and SQL Server.

## Run it

Needs Python 3.13. Run these from the repo root.

```bash
pip install -r requirements-api.txt -r requirements.txt   # API pins first: the model and the container must match
pip install -e .
python scripts/download_data.py                           # UCI Online Retail II
python -m insightos.cleaning --input data/raw/online_retail_II.xlsx
python -m insightos.features
python -m insightos.models.churn                          # trains, saves and logs to MLflow
python -m insightos.models.segments
python -m insightos.models.forecast
python -m insightos.models.explain
python -m insightos.monitoring.drift                      # drift report
pytest
```

On 23 December 2026 these Python steps were run from a fresh clone, starting from
the UCI file, and gave the same numbers as the committed reports.

**API**

```bash
uvicorn insightos.api.main:app
```

Open http://127.0.0.1:8000/docs to try `/health`, `/predict` and `/explain`.
Sample requests are in [examples/](examples).

**Docker** (after training, since the model file is not in Git)

```bash
docker build -t insightos-api .
docker run --rm -p 8000:8000 insightos-api
```

**Assistant** (after training)

```bash
pip install -r requirements-assistant.txt
# copy .env.example to .env and add a free Groq key
python -m insightos.assistant.cli "Which customers are most likely to churn?"
```

Questions about sales also need the SQL Server database below and `INSIGHTOS_SQL_CONN`
in `.env`.

**SQL Server**

```bash
python -m insightos.export_sql
bash scripts/sql_server_check.sh    # Linux with Docker: builds the database and runs the checks
```

On Windows, run [sql/run_all.sql](sql/run_all.sql) in SSMS; the steps are at the
top of that file.

## Read more

- [Data contract](docs/data-contract.md): columns, cleaning rules, churn definition
- [Data cleaning and churn features](docs/module1-data-and-features.md)
- [ML engine](docs/module2-ml-engine.md)
- [SQL Server and Power BI](docs/module3-sql-powerbi.md)
- [API and Docker](docs/module4-api.md)
- [Drift monitoring](docs/module5-drift.md)
- [Assistant](docs/module6-assistant.md)
- [Power BI model spec](docs/powerbi/model-spec.md) and [DAX measures](docs/powerbi/measures.md)

## Limits

- The model is tested on one window, in the pre-Christmas peak.
- Two years of data, with no marketing spend or demographics. None are invented.
- A churn score says who is likely to leave, not which action will keep them.
- Sales later reversed by a cancellation still count in the churn features.
- 22.8% of raw rows have no Customer ID, so customer models cannot use them.
- The API has no authentication or rate limits. Neither it nor the assistant is
  deployed; the browser demo runs a copy of the churn model only.

## What I would do next

- Remove orders that were cancelled soon after from the churn features.
- Limit features to a fixed look-back window, so they stop growing over time.
- Test on more than one time window as more data arrives.
- Run a controlled trial to see whether contacting high-risk customers keeps them.
- Add authentication and deploy the API.

## Data

Chen, D. (2012), *Online Retail II*, UCI Machine Learning Repository,
[doi.org/10.24432/C5CG6D](https://doi.org/10.24432/C5CG6D), CC BY 4.0. The raw file is
downloaded by a script and is not stored here. Customer numbers are the anonymous
IDs from that dataset.

## How this was built

Built with AI coding agents (Claude) under my direction. I review and merge each
pull request.

## Secrets

Keys go in `.env` (git-ignored). See `.env.example`. Never commit real keys.
