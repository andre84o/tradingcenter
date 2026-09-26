from fastapi import FastAPI, HTTPException

from app.config import get_settings
from app.domain.models import (
    AuthSession,
    LifecycleRequest,
    PaperOrderRequest,
    RuntimeStatus,
    TimeExitRequest,
    UsernameLoginRequest,
)
from app.services.auth import (
    AuthenticationError,
    AuthenticationUnavailable,
    login_with_identifier,
)
from app.services.equity import lifecycle_snapshot
from app.services.execution import ExecutionModeError, require_paper_mode
from app.services.holding import evaluate_time_exit
from app.services.paper import PaperTradeError, execute_paper_order

app = FastAPI(
    title="TradingCenter API",
    version="0.3.0",
    description="Backend for market analysis, colony accounting and trade execution.",
)


@app.get("/health")
def health() -> dict[str, str]:
    return {"service": "tradingcenter-api", "status": "ok"}


@app.get("/v1/runtime", response_model=RuntimeStatus)
def runtime_status() -> RuntimeStatus:
    settings = get_settings()
    return RuntimeStatus(
        execution_mode=settings.execution_mode,
        exchange_provider=settings.exchange_provider,
        live_trading_enabled=settings.live_trading_enabled,
        live_execution_implemented=False,
        day_max_hold_minutes=settings.day_max_hold_minutes,
        swing_max_hold_minutes=settings.swing_max_hold_minutes,
    )


@app.post("/v1/auth/login", response_model=AuthSession)
async def auth_login(payload: UsernameLoginRequest):
    settings = get_settings()

    try:
        return await login_with_identifier(
            identifier=payload.identifier,
            password=payload.password,
            settings=settings,
        )
    except AuthenticationError as exc:
        raise HTTPException(status_code=401, detail="Invalid login credentials") from exc
    except AuthenticationUnavailable as exc:
        raise HTTPException(status_code=503, detail="Authentication unavailable") from exc


@app.post("/v1/lifecycle/evaluate")
def evaluate_lifecycle(payload: LifecycleRequest):
    return lifecycle_snapshot(payload)


@app.post("/v1/paper/execute")
def paper_execute(payload: PaperOrderRequest):
    settings = get_settings()

    try:
        require_paper_mode(settings.execution_mode)
        return execute_paper_order(payload)
    except ExecutionModeError as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc
    except PaperTradeError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@app.post("/v1/positions/time-exit")
def position_time_exit(payload: TimeExitRequest):
    settings = get_settings()
    return evaluate_time_exit(
        opened_at=payload.opened_at,
        trading_style=payload.trading_style,
        day_max_hold_minutes=settings.day_max_hold_minutes,
        swing_max_hold_minutes=settings.swing_max_hold_minutes,
    )
