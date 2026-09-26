from fastapi import APIRouter, Depends, FastAPI, HTTPException

from app.config import get_settings
from app.dependencies.auth import require_authenticated_user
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
from app.services.intelligence_repository import (
    IntelligenceRepositoryError,
    SupabaseIntelligenceRepository,
)
from app.services.paper import PaperTradeError, execute_paper_order
from app.services.quant_repository import (
    QuantRepositoryError,
    SupabaseQuantRepository,
)

app = FastAPI(
    title="TradingCenter API",
    version="0.6.0",
    description="Backend for market analysis, colony accounting and trade execution.",
)

public_api = APIRouter(prefix="/v1")
protected_api = APIRouter(
    prefix="/v1",
    dependencies=[Depends(require_authenticated_user)],
)


@app.get("/health")
def health() -> dict[str, str]:
    return {"service": "tradingcenter-api", "status": "ok"}


@public_api.post("/auth/login", response_model=AuthSession)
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


@protected_api.get("/runtime", response_model=RuntimeStatus)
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


@protected_api.get("/quant/latest")
async def quant_latest(symbol: str = "BTC/USD"):
    settings = get_settings()
    normalized_symbol = symbol.strip().upper()

    if normalized_symbol not in settings.market_data_symbol_list:
        raise HTTPException(status_code=400, detail="Unsupported symbol")

    repository = SupabaseQuantRepository(
        supabase_url=settings.supabase_url,
        secret_key=settings.supabase_secret_key,
    )

    try:
        snapshot = await repository.get_latest_snapshot(
            exchange=settings.market_data_provider.lower(),
            symbol=normalized_symbol,
            interval_minutes=settings.market_data_candle_interval_minutes,
        )
    except QuantRepositoryError as exc:
        raise HTTPException(
            status_code=503,
            detail="Quant data unavailable",
        ) from exc

    if snapshot is None:
        raise HTTPException(status_code=404, detail="No quant snapshot available")

    return snapshot


@protected_api.get("/intelligence/latest")
async def intelligence_latest():
    settings = get_settings()
    repository = SupabaseIntelligenceRepository(
        supabase_url=settings.supabase_url,
        secret_key=settings.supabase_secret_key,
    )

    try:
        result = await repository.get_latest_completed_run()
    except IntelligenceRepositoryError as exc:
        raise HTTPException(
            status_code=503,
            detail="Intelligence data unavailable",
        ) from exc

    if result is None:
        raise HTTPException(
            status_code=404,
            detail="No completed intelligence run available",
        )

    return result


@protected_api.post("/lifecycle/evaluate")
def evaluate_lifecycle(payload: LifecycleRequest):
    return lifecycle_snapshot(payload)


@protected_api.post("/paper/execute")
def paper_execute(payload: PaperOrderRequest):
    settings = get_settings()

    try:
        require_paper_mode(settings.execution_mode)
        return execute_paper_order(payload)
    except ExecutionModeError as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc
    except PaperTradeError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@protected_api.post("/positions/time-exit")
def position_time_exit(payload: TimeExitRequest):
    settings = get_settings()
    return evaluate_time_exit(
        opened_at=payload.opened_at,
        trading_style=payload.trading_style,
        day_max_hold_minutes=settings.day_max_hold_minutes,
        swing_max_hold_minutes=settings.swing_max_hold_minutes,
    )


app.include_router(public_api)
app.include_router(protected_api)
