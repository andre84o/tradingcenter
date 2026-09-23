from fastapi import FastAPI

from app.domain.models import LifecycleRequest
from app.services.equity import lifecycle_snapshot

app = FastAPI(
    title="TradingCenter API",
    version="0.1.0",
    description="Backend for market analysis, colony accounting and trade execution.",
)


@app.get("/health")
def health() -> dict[str, str]:
    return {"service": "tradingcenter-api", "status": "ok"}


@app.post("/v1/lifecycle/evaluate")
def evaluate_lifecycle(payload: LifecycleRequest):
    return lifecycle_snapshot(payload)
