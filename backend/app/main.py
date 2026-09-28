import asyncio
import math
from datetime import datetime, timedelta, timezone

from fastapi import APIRouter, Depends, FastAPI, HTTPException

from app.config import get_settings
from app.dependencies.auth import require_authenticated_user
from app.domain.models import (
    AuthSession,
    BacktestRequest,
    LifecycleRequest,
    PaperOrderRequest,
    RuntimeStatus,
    TimeExitRequest,
    UsernameLoginRequest,
)
from app.services.agent_strategy import SEED_AGENT_GENOMES
from app.services.auth import (
    AuthenticationError,
    AuthenticationUnavailable,
    login_with_identifier,
)
from app.services.backtest import run_multitimeframe_backtest
from app.services.backtest_repository import (
    BacktestRepositoryError,
    SupabaseBacktestRepository,
)
from app.services.colony_repository import (
    ColonyRepositoryError,
    SupabaseColonyRepository,
)
from app.services.dashboard_repository import (
    DashboardRepositoryError,
    SupabaseDashboardRepository,
)
from app.services.equity import lifecycle_snapshot
from app.services.execution import ExecutionModeError, require_paper_mode
from app.services.holding import evaluate_time_exit
from app.services.intelligence_repository import (
    IntelligenceRepositoryError,
    SupabaseIntelligenceRepository,
)
from app.services.market_data.kraken import KrakenMarketDataClient, MarketDataError
from app.services.paper import PaperTradeError, execute_paper_order
from app.services.quant_repository import (
    QuantRepositoryError,
    SupabaseQuantRepository,
)
from app.services.strategy_registry import (
    get_research_strategy_genome,
    get_strategy_definition,
    required_timeframes_for_genome,
    scoring_timeframes_for_genome,
)

app = FastAPI(
    title="TradingCenter API",
    version="0.11.0",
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
async def quant_latest(
    symbol: str = "BTC/USD",
    interval_minutes: int = 1,
):
    settings = get_settings()
    normalized_symbol = symbol.strip().upper()

    if normalized_symbol not in settings.market_data_symbol_list:
        raise HTTPException(status_code=400, detail="Unsupported symbol")
    if interval_minutes not in settings.analysis_timeframe_list:
        raise HTTPException(status_code=400, detail="Unsupported timeframe")

    repository = SupabaseQuantRepository(
        supabase_url=settings.supabase_url,
        secret_key=settings.supabase_secret_key,
    )

    try:
        snapshot = await repository.get_latest_snapshot(
            exchange=settings.market_data_provider.lower(),
            symbol=normalized_symbol,
            interval_minutes=interval_minutes,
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


@protected_api.get("/dashboard/overview")
async def dashboard_overview():
    settings = get_settings()
    repository = SupabaseDashboardRepository(
        supabase_url=settings.supabase_url,
        secret_key=settings.supabase_secret_key,
    )
    try:
        return await repository.get_overview()
    except DashboardRepositoryError as exc:
        raise HTTPException(
            status_code=503,
            detail="Dashboard data unavailable",
        ) from exc


@protected_api.post("/backtest/run")
async def backtest_run(payload: BacktestRequest):
    settings = get_settings()
    symbol = payload.symbol.strip().upper()

    if symbol not in settings.market_data_symbol_list:
        raise HTTPException(status_code=400, detail="Unsupported symbol")

    agent_id = payload.agent_id
    lineage = payload.lineage
    genome = None

    if agent_id is not None:
        colony = SupabaseColonyRepository(
            supabase_url=settings.supabase_url,
            secret_key=settings.supabase_secret_key,
        )
        try:
            agent = await colony.get_agent(agent_id)
        except ColonyRepositoryError as exc:
            raise HTTPException(
                status_code=404,
                detail="Agent not found",
            ) from exc
        genome = agent.get("genome") or {}
        lineage = str(agent["lineage"])
    else:
        for candidate in SEED_AGENT_GENOMES:
            if str(candidate["lineage"]) == lineage:
                genome = candidate
                break
        if genome is None:
            genome = get_research_strategy_genome(
                lineage
            )

    if genome is None:
        raise HTTPException(
            status_code=404,
            detail="Unknown lineage",
        )

    definition = get_strategy_definition(genome)
    if (
        definition.research_only
        and payload.mode != BacktestMode.RESEARCH
    ):
        raise HTTPException(
            status_code=400,
            detail=(
                f"{lineage} is research-only; use mode=research"
            ),
        )

    scoring_timeframes = scoring_timeframes_for_genome(
        genome
    )
    timeframes = required_timeframes_for_genome(
        genome
    )
    if not scoring_timeframes:
        scoring_timeframes = tuple(
            settings.quant_timeframe_list
        )
    if not timeframes:
        timeframes = scoring_timeframes

    if any(
        interval not in settings.analysis_timeframe_list
        for interval in timeframes
    ):
        raise HTTPException(
            status_code=400,
            detail="Genome contains unsupported timeframe",
        )
    if payload.interval_minutes not in scoring_timeframes:
        raise HTTPException(
            status_code=400,
            detail="Base timeframe is not weighted by this genome",
        )

    repository = SupabaseBacktestRepository(
        supabase_url=settings.supabase_url,
        secret_key=settings.supabase_secret_key,
    )
    kraken = KrakenMarketDataClient(settings.kraken_api_url)

    async def load_candles(interval: int):
        if payload.history_days > 0:
            history_limit = (
                math.ceil(
                    payload.history_days
                    * 24
                    * 60
                    / interval
                )
                + settings.quant_history_candles
                + 2
            )
            historical = await repository.get_historical_candles(
                exchange=settings.market_data_provider.lower(),
                symbol=symbol,
                interval_minutes=interval,
                limit=history_limit,
            )
            if len(historical) < settings.quant_min_candles:
                raise ValueError(
                    "Historical store has insufficient data for "
                    f"{symbol} {interval}m; import Kraken OHLCVT "
                    "history first"
                )
            return interval, historical

        stored = await repository.get_candles(
            exchange=settings.market_data_provider.lower(),
            symbol=symbol,
            interval_minutes=interval,
            limit=payload.candle_limit,
        )
        if len(stored) >= payload.candle_limit:
            return interval, stored

        fresh = await kraken.fetch_candles(
            symbol,
            interval_minutes=interval,
            limit=payload.candle_limit,
        )
        return interval, fresh

    try:
        loaded = await asyncio.gather(
            *[
                load_candles(interval)
                for interval in timeframes
            ]
        )
        candle_sets = {
            interval: candles
            for interval, candles in loaded
        }

        evaluation_start = None
        evaluation_end = None
        if payload.history_days > 0:
            base_rows = candle_sets[
                payload.interval_minutes
            ]
            last_open = datetime.fromisoformat(
                str(base_rows[-1]["open_time"]).replace(
                    "Z",
                    "+00:00",
                )
            )
            if last_open.tzinfo is None:
                last_open = last_open.replace(
                    tzinfo=timezone.utc
                )
            evaluation_end = (
                last_open
                + timedelta(
                    minutes=payload.interval_minutes
                )
            )
            evaluation_start = (
                evaluation_end
                - timedelta(days=payload.history_days)
            )

        result = run_multitimeframe_backtest(
            candle_sets=candle_sets,
            genome=genome,
            symbol=symbol,
            base_interval_minutes=payload.interval_minutes,
            initial_capital_usd=payload.initial_capital_usd,
            fee_bps=settings.paper_fee_bps,
            slippage_bps=settings.paper_slippage_bps,
            assumed_ai_cost_per_15m_usd=(
                payload.assumed_ai_cost_per_15m_usd
            ),
            evaluation_interval_minutes=max(
                1,
                settings.intelligence_poll_seconds // 60,
            ),
            mode=payload.mode,
            history_candles=settings.quant_history_candles,
            min_candles=settings.quant_min_candles,
            evaluation_start=evaluation_start,
            evaluation_end=evaluation_end,
        )
        backtest_id = await repository.save_run(
            agent_id=agent_id,
            lineage=lineage,
            result=result,
        )
    except (BacktestRepositoryError, MarketDataError, ValueError) as exc:
        raise HTTPException(
            status_code=400,
            detail=str(exc),
        ) from exc

    return {
        "id": str(backtest_id),
        "lineage": lineage,
        **result,
    }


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
