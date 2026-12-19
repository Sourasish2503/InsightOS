# InsightOS

An e-commerce analytics project built end to end: data cleaning, churn model,
customer segmentation, revenue forecast, SQL Server star schema with Power BI,
a prediction API, drift monitoring, and a multi-agent LangGraph assistant.

**Status: early. Done so far: repo skeleton, data cleaning, and churn features and labels.** Each module is added as
its own reviewed pull request, and this README is updated only when a module
actually works.

## How this was built

Built with AI coding agents (Claude) under my direction. I review, run and
merge each pull request, and I can explain every module.

## Dataset

UCI Online Retail II. See [docs/data-contract.md](docs/data-contract.md).

```bash
python scripts/download_data.py
pip install -r requirements.txt
python -m insightos.cleaning --input data/raw/online_retail_II.xlsx
python -m insightos.features
pytest
```

## Planned modules

1. Data cleaning, features and churn labels (done)
2. ML engine: churn, segmentation, forecasting, SHAP, MLflow
3. SQL Server star schema and Power BI model
4. FastAPI service and Docker
5. Drift monitoring
6. Multi-agent LangGraph assistant with a read-only SQL guard

## Secrets

Keys go in `.env` (git-ignored). See `.env.example`. Never commit real keys.
