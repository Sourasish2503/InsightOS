"""FastAPI app for the churn model.

Run locally:
    uvicorn insightos.api.main:app --reload
Then open http://127.0.0.1:8000/docs for the interactive docs.

The model directory comes from the INSIGHTOS_MODEL_DIR environment variable
(default `models`). The model is loaded once at startup; if it cannot be
loaded, the app does not start, so a broken container fails its health check
instead of answering with a missing model.
"""
from __future__ import annotations

import os
from contextlib import asynccontextmanager

import sklearn
from fastapi import FastAPI, HTTPException, Request

from insightos.api.schemas import (
    CustomerFeatures,
    ExplainResponse,
    HealthResponse,
    Prediction,
    PredictRequest,
    PredictResponse,
)
from insightos.api.service import ChurnService

TOP_DRIVERS = 3


def create_app(model_dir: str | None = None) -> FastAPI:
    model_dir = model_dir or os.environ.get("INSIGHTOS_MODEL_DIR", "models")

    @asynccontextmanager
    async def lifespan(app: FastAPI):
        app.state.service = ChurnService(model_dir)
        yield

    app = FastAPI(
        title="InsightOS churn API",
        version="1.0.0",
        description="Churn risk for Online Retail II customers: will this customer "
        "make no purchase in the next 90 days?",
        lifespan=lifespan,
    )

    def service(request: Request) -> ChurnService:
        return request.app.state.service

    @app.get("/health", response_model=HealthResponse)
    def health(request: Request):
        s = service(request)
        return HealthResponse(
            status="ok",
            model_version=s.version,
            model_type=s.model_type,
            threshold=s.threshold,
            sklearn_version=sklearn.__version__,
        )

    @app.post("/predict", response_model=PredictResponse)
    def predict(body: PredictRequest, request: Request):
        s = service(request)
        proba = s.predict([c.model_inputs() for c in body.customers])
        preds = [
            Prediction(
                customer_id=c.customer_id,
                churn_probability=round(float(p), 4),
                risk_band=s.risk_band(float(p)),
                flagged=bool(p >= s.threshold),
            )
            for c, p in zip(body.customers, proba)
        ]
        return PredictResponse(model_version=s.version, threshold=s.threshold, predictions=preds)

    @app.post("/explain", response_model=ExplainResponse)
    def explain(body: CustomerFeatures, request: Request):
        s = service(request)
        try:
            e = s.explain(body.model_inputs())
        except NotImplementedError as err:
            raise HTTPException(status_code=501, detail=str(err)) from err
        p = e["churn_probability"]
        contributions = [
            {"feature": c["feature"], "shap_value": round(c["shap_value"], 4)} for c in e["contributions"]
        ]
        return ExplainResponse(
            model_version=s.version,
            customer_id=body.customer_id,
            churn_probability=round(p, 4),
            risk_band=s.risk_band(p),
            base_log_odds=round(e["base_log_odds"], 4),
            log_odds=round(e["log_odds"], 4),
            contributions=contributions,
            top_drivers=[c["feature"] for c in contributions[:TOP_DRIVERS]],
        )

    return app


app = create_app()
