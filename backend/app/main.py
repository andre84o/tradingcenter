import asyncio
import hashlib
import json
import logging
import math
import re
import time
from datetime import date, datetime, timedelta, timezone
from decimal import Decimal
from uuid import UUID, uuid4

from fastapi import APIRouter, Depends, FastAPI, File, Form, Header, HTTPException, Request, UploadFile
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse

from app.config import get_settings
from app.dependencies.auth import require_authenticated_user
from app.services.clock import utc_now
from app.domain.models import (
    AuthSession,
    BacktestMode,
    BacktestRequest,
    LifecycleRequest,
    PaperOrderRequest,
    RuntimeStatus,
    TimeExitRequest,
    UsernameLoginRequest,
    ResearchUrlRequest,
)
from app.domain.challenger import (
    ChallengerDetail,
    ChallengerListResponse,
    ChampionHistoryResponse,
)
from app.domain.evidence_policy import EvidencePolicyEvaluation
from app.domain.learning_analysis import (
    LearningAnalysisDataSource,
    LearningAnalysisDetail,
    LearningAnalysisFindingsResponse,
    LearningAnalysisListResponse,
    LearningEvidenceQuality,
    HistoricalValidationPreflightResponse,
)
from app.domain.research import (
    CapabilityPlanRejectRequest,
    CapabilityRepairApprovalRequest,
    CapabilityRepairRevokeRequest,
    CapabilityRepairRunAuthorizeRequest,
    ResearchExperimentDetail,
    ResearchExperimentListResponse,
    ResearchExplainRequest,
    ResearchHubCardRequest,
    ResearchQueueAddRequest,
    ResearchQueueVariantSymbolRequest,
    ChallengerPromotionRequest,
    StrategyLabRejectRequest,
    ResearchExperimentStatus,
    ResearchExperimentType,
    ResearchExperimentWindowsResponse,
)
from app.services.agent_advisor import build_agent_advisor_report
from app.services.agent_advisor_ai import (
    AdvisorSynthesisError,
    semantic_fingerprint as advisor_semantic_fingerprint,
    synthesize_advisor_report,
)
from app.services.agent_advisor_queue import (
    AdvisorQueueBlocked,
    queue_recommendation_validation,
)
from app.domain.advisor_issues import (
    AdvisorIssueDecisionRequest,
    AdvisorIssueLinkPullRequest,
    AdvisorIssueReopenRequest,
)
from app.services.agent_advisor_issues import (
    ROUTE_CODE as ADVISOR_ROUTE_CODE,
    ROUTE_RESEARCH as ADVISOR_ROUTE_RESEARCH,
    AdvisorIssueError,
    action_for_issue as advisor_action_for_issue,
    build_issue_view as build_advisor_issue_view,
    issue_summary as advisor_issue_summary,
    split_analyses as advisor_split_analyses,
)
from app.services.agent_advisor_issue_ai import (
    AI_USAGE_PURPOSE as ADVISOR_ISSUE_AI_PURPOSE,
    ANALYSIS_PROMPT_VERSION as ADVISOR_ISSUE_ANALYSIS_VERSION,
    run_issue_analysis as run_advisor_issue_analysis,
)
from app.services.agent_advisor_issue_prompt import (
    ISSUE_PROMPT_VERSION as ADVISOR_ISSUE_PROMPT_VERSION,
    build_issue_prompt as build_advisor_issue_prompt,
    prompt_sha256 as advisor_prompt_sha256,
)
from app.services.agent_advisor_issue_repository import (
    PostgresAgentAdvisorIssueRepository,
)
from app.services.agent_advisor_issue_sync import sync_report_issues
from app.services.agent_advisor_repository import (
    AgentAdvisorRepositoryError,
    PostgresAgentAdvisorRepository,
)
from app.ai.budget import AIBudgetBlockedError
from app.services.research_explain import (
    PROMPT_VERSION as EXPLAIN_PROMPT_VERSION,
    ResearchExplainError,
    experiment_payload,
    explain_research_result,
    explanation_response,
    research_hub_card,
    summary_payload,
)
from app.services.research_ai_proposals import PostgresResearchProposalRepository
from app.services.research_hub_queue import (
    HubQueueConflict,
    add_next_step,
    add_profile_test,
    add_profile_tests,
    add_variant_symbol_test,
    batch_of,
    check_rerun_possible,
    delete_test as delete_hub_test_entry,
    parent_entry,
    queue_approved_rerun,
    queue_batches,
    queue_jobs,
    remove_job,
    request_run_now,
    reset_job,
    original_symbols,
    variant_symbols,
)
from app.services.research_validation_batches import (
    batch_analysis_views,
    batch_entries,
    batch_summary,
)
from app.services.operator_deletion import (
    HAS_DEPENDENT_TESTS,
    RESOURCE_RESEARCH_HUB_TEST,
    RESOURCE_RESEARCH_SOURCE,
    RESOURCE_STRATEGY_CANDIDATE,
    DeletionBlocked,
    DeletionNotFound,
    PostgresOperatorDeletionRepository,
    active_hub_candidate_ids,
    decision as deletion_decision,
    deleted_response,
    hub_entry_candidate_ids,
    undecided as deletion_undecided,
)
from app.services.research_queue import (
    Queue as ResearchQueue,
    QueueEntryNotFound,
    QueueError,
    now_iso,
)
from app.services.research_test_profiles import (
    PROFILES_VERSION,
    ResearchProfileError,
    describe_profiles,
    is_lab_profile,
)
from app.services.strategy_lab_proposals import (
    CapabilityCenterBridge,
    PostgresStrategyLabRepository,
    StrategyLabConflict,
    StrategyLabError,
    approve_and_build,
    approve_code_work as strategy_lab_approve_code_work,
    approver_allowed as strategy_lab_approver_allowed,
    build_proposal as strategy_lab_build_proposal,
    lab_profiles_from,
    lab_test_results,
    learning_view as strategy_lab_learning_view,
    proposal_view as strategy_lab_proposal_view,
    reject as strategy_lab_reject,
)
from app.services.research_hub_repository import (
    PostgresResearchHubRepository,
    ResearchHubExperimentNotFound,
    ResearchHubRepositoryError,
)
from app.ai.providers import AIProviderClient, ProviderCallError
from app.services.closed_learning_evolution_repository import (
    ClosedLearningEvolutionRepositoryError,
    PostgresClosedLearningEvolutionRepository,
)
from app.services.strategy_candidate_repository import (
    PostgresStrategyCandidateRepository,
    StrategyCandidateRepositoryError,
)
from app.services.agent_replay import (
    build_decision_timeline,
    build_episode_replay,
    build_live_replay,
    candles_from,
    chart_indicators,
)
from app.services.agent_replay_repository import (
    AgentReplayRepositoryError,
    PostgresAgentReplayRepository,
)
from app.services.agent_plan import (
    AgentPlanRepositoryError,
    PostgresAgentPlanRepository,
    agent_plan_view,
)
from app.services.agent_strategy import SEED_AGENT_GENOMES
from app.services.auth import (
    AuthenticationError,
    AuthenticationUnavailable,
    login_with_identifier,
)
from app.services.backtest import run_multitimeframe_backtest
from app.services.backtest_repository import BacktestRepositoryError
from app.services.backtest_fees import (
    BacktestFeeUnavailable,
    backtest_fee_bps,
    paper_spot_fee_bps,
)
from app.services.challenger_repository import (
    ChallengerRepositoryError,
    PostgresChallengerRepository,
)
from app.services.champion_health_repository import (
    ChampionHealthRepositoryError,
    PostgresChampionHealthRepository,
)
from app.services.colony_repository import ColonyRepositoryError
from app.services.dashboard_repository import DashboardRepositoryError
from app.services.confidence_calibration_repository import (
    ConfidenceCalibrationRepositoryError,
    PostgresConfidenceCalibrationRepository,
)
from app.services.decision_provenance_repository import (
    DecisionProvenanceRepositoryError,
    PostgresDecisionProvenanceRepository,
)
from app.services.capability_analysis import (
    AI_USAGE_PURPOSE as CAPABILITY_ANALYSIS_PURPOSE,
    ANALYSIS_PROMPT_VERSION as CAPABILITY_ANALYSIS_PROMPT_VERSION,
    run_capability_analysis,
)
from app.services.capability_dashboard import (
    attach_repair_state,
    build_capability_dashboard_notices,
    build_capability_dashboard_summary,
)
from app.services.capability_prompt import (
    CAPABILITY_PROMPT_VERSION,
    build_capability_prompt,
)
from app.services.capability_repair import (
    CapabilityRepairError,
    build_repair_job,
    check_repair_approval,
    repair_view,
    running_release_sha,
)
from app.services.capability_repair_repository import (
    PostgresCapabilityRepairRepository,
)
from app.services.capability_repair_worker import repair_agent_enabled
from app.services.capability_repair_oidc import (
    RepairIdentityError,
    verify_repair_run_token,
)
from app.services.equity import lifecycle_snapshot
from app.services.evidence_policy_repository import (
    EvidencePolicyRepositoryError,
    PostgresEvidencePolicyRepository,
)
from app.services.execution import ExecutionModeError, require_paper_mode
from app.services.holding import evaluate_time_exit
from app.services.indicator_stability import (
    analyze_indicator_stability,
)
from app.services.historical_validation_preflight import (
    HistoricalValidationPreflightError,
    run_historical_validation_preflight,
)
from app.services.intelligence_repository import IntelligenceRepositoryError
from app.services.learning_analysis_repository import (
    LearningAnalysisRepositoryError,
    PostgresLearningAnalysisRepository,
)
from app.services.learning_repository import (
    LearningRepositoryError,
    PostgresLearningRepository,
)
from app.services.lifecycle import DEFAULT_MUTATION_RATE
from app.services.lifecycle_v2 import (
    DEATH_CAPITAL_FLOOR_PCT,
    REPRODUCTION_MULTIPLIER,
)
from app.services.market_data.adapter import (
    MarketDataAdapterError,
    create_market_data_adapter,
)
from app.services.market_intelligence_snapshot_repository import (
    MarketIntelligenceSnapshotRepositoryError,
    PostgresMarketIntelligenceSnapshotRepository,
)
from app.services.monitoring import build_paper_monitoring_snapshot
from app.services.portfolio_pnl import (
    PortfolioPeriodError,
    build_portfolio_period_pnl,
    validate_period,
)
from app.services.paper import PaperTradeError, execute_paper_order
from app.services.paper_experiment_repository import (
    PaperExperimentRepositoryError,
    PostgresPaperExperimentRepository,
)
from app.services.repository_factory import (
    create_backtest_repository,
    create_colony_repository,
    create_dashboard_repository,
    create_intelligence_repository,
    create_quant_repository,
    create_research_results_repository,
)
from app.services.quant_repository import QuantRepositoryError
from app.services.research_ingestion import (
    ResearchIngestionError,
    classify_upload,
    DOCUMENT_MIME_TYPES,
    DOCUMENT_UPLOAD_KINDS,
    delete_source_workdir,
    delete_stored_source,
    parse_document,
    read_uploaded_document,
    remove_document_files,
    store_document_files,
    store_uploaded_image,
    store_uploaded_video,
    validate_source_notes,
    validate_youtube_url,
)
from app.services.research_repository import (
    PostgresResearchRepository,
    ResearchRepositoryError,
)
from app.services.research_results_repository import (
    ResearchResultsRepositoryError,
)
from app.services.strategy_lab import (
    hub_batch_verdict,
    passed_order,
    passed_ranking,
    strategy_lab_page,
)
from app.services.strategy_registry import (
    get_research_strategy_genome,
    get_strategy_definition,
    required_timeframes_for_genome,
    scoring_timeframes_for_genome,
)

app = FastAPI(
    title="TradingCenter API",
    version="0.13.0",
    description="Backend for market analysis, colony accounting and trade execution.",
)

_app_settings = get_settings()
if _app_settings.cors_allowed_origin_list:
    app.add_middleware(
        CORSMiddleware,
        allow_origins=_app_settings.cors_allowed_origin_list,
        allow_credentials=True,
        allow_methods=["GET", "POST", "OPTIONS"],
        allow_headers=["Authorization", "Content-Type"],
    )

_logger = logging.getLogger("tradingcenter.api")


def _cors_headers_for(request: Request) -> dict[str, str]:
    """CORS headers for an allowed origin, mirroring CORSMiddleware.

    Starlette builds unhandled-exception responses outside the middleware
    stack, so a 500 would otherwise reach the browser without CORS headers
    and surface only as an opaque "Failed to fetch".
    """

    origin = request.headers.get("origin")
    if not origin or origin not in _app_settings.cors_allowed_origin_list:
        return {}
    return {
        "access-control-allow-origin": origin,
        "access-control-allow-credentials": "true",
        "vary": "Origin",
    }


async def _unhandled_exception_handler(
    request: Request,
    exc: Exception,
) -> JSONResponse:
    _logger.error(
        "unhandled_exception method=%s path=%s error=%s",
        request.method,
        request.url.path,
        exc,
        exc_info=exc,
    )
    return JSONResponse(
        status_code=500,
        content={"detail": "Internal server error"},
        headers=_cors_headers_for(request),
    )


app.add_exception_handler(Exception, _unhandled_exception_handler)


async def _deletion_blocked_handler(request: Request, exc: Exception) -> JSONResponse:
    """docs/deletion.md: 409 {"detail": {"reason": code, "message": ...}}."""
    return JSONResponse(
        status_code=409,
        content={"detail": exc.detail()},
        headers=_cors_headers_for(request),
    )


app.add_exception_handler(DeletionBlocked, _deletion_blocked_handler)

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


@protected_api.get("/market-data/active")
async def active_market_data():
    settings = get_settings()
    return {
        "provider": settings.market_data_provider,
        "symbols": settings.market_data_symbol_list,
        "quote_currencies": sorted({
            symbol.split("/", 1)[1]
            for symbol in settings.market_data_symbol_list
        }),
        "paper_quote_conversion": (
            "usdc-to-usd-guarded-v1"
            if settings.market_data_provider == "okx"
            and settings.okx_paper_cutover_enabled
            else None
        ),
    }


@protected_api.get("/quant/latest")
async def quant_latest(
    symbol: str | None = None,
    interval_minutes: int = 1,
):
    settings = get_settings()
    normalized_symbol = (symbol or settings.market_data_symbol_list[0]).strip().upper()

    if normalized_symbol not in settings.market_data_symbol_list:
        raise HTTPException(status_code=400, detail="Unsupported symbol")
    if interval_minutes not in settings.analysis_timeframe_list:
        raise HTTPException(status_code=400, detail="Unsupported timeframe")

    repository = create_quant_repository(settings)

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


@protected_api.get("/research/indicator-stability")
async def research_indicator_stability(
    symbol: str | None = None,
    interval_minutes: int = 60,
):
    settings = get_settings()
    normalized_symbol = (symbol or settings.market_data_symbol_list[0]).strip().upper()
    if normalized_symbol not in settings.market_data_symbol_list:
        raise HTTPException(status_code=400, detail="Unsupported symbol")
    if interval_minutes not in settings.analysis_timeframe_list:
        raise HTTPException(status_code=400, detail="Unsupported timeframe")

    quant_repository = create_quant_repository(settings)
    colony_repository = create_colony_repository(settings)
    if not hasattr(
        colony_repository,
        "get_feature_history_source_candles",
    ):
        raise HTTPException(
            status_code=503,
            detail="Indicator stability requires point-in-time candle history",
        )

    try:
        latest = await quant_repository.get_latest_snapshot(
            exchange=settings.market_data_provider.lower(),
            symbol=normalized_symbol,
            interval_minutes=interval_minutes,
        )
        if latest is None:
            raise HTTPException(
                status_code=404,
                detail="No quant snapshot available",
            )
        cutoff = latest.get("source_candle_open_time")
        if cutoff is None:
            raise HTTPException(
                status_code=409,
                detail="Latest quant snapshot has no candle anchor",
            )

        candles = await colony_repository.get_feature_history_source_candles(
            exchange=settings.market_data_provider.lower(),
            symbol=normalized_symbol,
            interval_minutes=interval_minutes,
            cutoff_open_time=cutoff,
            limit=1000,
        )
    except HTTPException:
        raise
    except (QuantRepositoryError, ColonyRepositoryError, ValueError) as exc:
        raise HTTPException(
            status_code=503,
            detail="Indicator stability data unavailable",
        ) from exc

    for candle in candles:
        if candle.get("vwap") is None:
            candle["vwap"] = (
                float(candle["high"])
                + float(candle["low"])
                + float(candle["close"])
            ) / 3.0

    return analyze_indicator_stability(
        candles=candles,
        exchange=settings.market_data_provider.lower(),
        symbol=normalized_symbol,
        interval_minutes=interval_minutes,
    )


@protected_api.get("/intelligence/latest")
async def intelligence_latest():
    settings = get_settings()
    repository = create_intelligence_repository(settings)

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


@protected_api.get("/market-intelligence/latest")
async def market_intelligence_latest():
    settings = get_settings()
    if (
        settings.database_backend.strip().lower() != "postgres"
        or not settings.database_url
    ):
        raise HTTPException(
            status_code=409,
            detail="Market intelligence snapshots require PostgreSQL",
        )
    repository = PostgresMarketIntelligenceSnapshotRepository(
        database_url=settings.database_url
    )
    try:
        snapshot = await repository.get_latest(
            max_age_seconds=(
                settings.market_intel_snapshot_max_age_seconds
            )
        )
    except MarketIntelligenceSnapshotRepositoryError as exc:
        raise HTTPException(
            status_code=503,
            detail="Market intelligence snapshot unavailable",
        ) from exc
    if snapshot is None:
        raise HTTPException(
            status_code=404,
            detail="No market intelligence snapshot available",
        )
    return snapshot


@protected_api.get("/dashboard/overview")
async def dashboard_overview():
    settings = get_settings()
    repository = create_dashboard_repository(settings)
    try:
        overview = await repository.get_overview()
        overview["evolution_policy"] = {
            "death_threshold_pct": float(
                DEATH_CAPITAL_FLOOR_PCT * 100
            ),
            "clone_threshold_pct": float(
                REPRODUCTION_MULTIPLIER * 100
            ),
            "mutation_rate_pct": float(DEFAULT_MUTATION_RATE * 100),
            "day_max_hold_minutes": settings.day_max_hold_minutes,
            "swing_max_hold_minutes": settings.swing_max_hold_minutes,
        }
        overview["monitoring"] = (
            await build_paper_monitoring_snapshot(
                settings=settings,
                overview=overview,
            )
        )
        return overview
    except DashboardRepositoryError as exc:
        raise HTTPException(
            status_code=503,
            detail="Dashboard data unavailable",
        ) from exc


@protected_api.get("/portfolio/pnl")
async def portfolio_period_pnl(start: date, end: date):
    """Colony PAPER equity change over a period (dashboard, read-only).

    Uses the persisted start-of-day baselines plus live equity when the
    period ends today. No Risk Guard, PAPER or LIVE effect.
    """

    try:
        validate_period(start, end)
    except PortfolioPeriodError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc
    settings = get_settings()
    colony = create_colony_repository(settings)
    try:
        return await build_portfolio_period_pnl(
            colony=colony,
            start_date=start,
            end_date=end,
            max_daily_loss_pct=Decimal(str(settings.colony_max_daily_loss_pct)),
            max_exposure_pct=Decimal(str(settings.colony_max_total_exposure_pct)),
            exchange=settings.market_data_provider.lower(),
        )
    except ColonyRepositoryError as exc:
        raise HTTPException(
            status_code=503,
            detail="Portfolio history unavailable",
        ) from exc


@protected_api.get("/agent-replay/trades")
async def agent_replay_trades(
    lineage: str | None = None,
    symbol: str | None = None,
    agent_id: UUID | None = None,
    limit: int = 25,
):
    if not 1 <= limit <= 100:
        raise HTTPException(
            status_code=400,
            detail="limit must be between 1 and 100",
        )

    settings = get_settings()
    normalized_symbol = (
        symbol.strip().upper()
        if symbol and symbol.strip()
        else None
    )
    if (
        normalized_symbol is not None
        and normalized_symbol not in settings.market_data_symbol_list
    ):
        raise HTTPException(
            status_code=400,
            detail="Unsupported symbol",
        )

    repository = _require_agent_replay_repository()
    try:
        episodes = await repository.list_closed_episodes(
            lineage=(
                lineage.strip()
                if lineage and lineage.strip()
                else None
            ),
            symbol=normalized_symbol,
            agent_id=agent_id,
            limit=limit,
        )
    except AgentReplayRepositoryError as exc:
        raise HTTPException(
            status_code=503,
            detail="Agent replay episodes unavailable",
        ) from exc
    return {"episodes": episodes}


@protected_api.get("/agent-replay/trades/{episode_id}")
async def agent_replay_trade_detail(
    episode_id: UUID,
    interval_minutes: int = 1,
    padding_minutes: int = 60,
):
    settings = get_settings()
    if interval_minutes not in settings.analysis_timeframe_list:
        raise HTTPException(
            status_code=400,
            detail="Unsupported timeframe",
        )
    if not 0 <= padding_minutes <= 720:
        raise HTTPException(
            status_code=400,
            detail="padding_minutes must be between 0 and 720",
        )

    repository = _require_agent_replay_repository()
    try:
        episode = await repository.get_closed_episode(
            episode_id=episode_id
        )
        if episode is None:
            raise HTTPException(
                status_code=404,
                detail="Replay episode not found",
            )

        start = episode["opened_at"] - timedelta(
            minutes=padding_minutes
        )
        end = episode["closed_at"] + timedelta(
            minutes=padding_minutes + interval_minutes
        )
        candles, decisions = await asyncio.gather(
            repository.get_candles(
                exchange=settings.market_data_provider.lower(),
                symbol=str(episode["symbol"]),
                interval_minutes=interval_minutes,
                start=start,
                end=end,
            ),
            repository.get_decisions(
                agent_id=episode["agent_id"],
                symbol=str(episode["symbol"]),
                start=start,
                end=end,
            ),
        )
    except HTTPException:
        raise
    except AgentReplayRepositoryError as exc:
        raise HTTPException(
            status_code=503,
            detail="Agent replay detail unavailable",
        ) from exc

    return build_episode_replay(
        episode=episode,
        candles=candles,
        decisions=decisions,
        interval_minutes=interval_minutes,
        fee_bps=paper_spot_fee_bps(settings),
        slippage_bps=settings.paper_slippage_bps,
    )


# EMA 200 needs 200 bars; a margin covers gaps in the candle feed.
CHART_INDICATOR_WARMUP_BARS = 260


@protected_api.get("/agent-replay/live")
async def agent_replay_live(
    symbol: str | None = None,
    interval_minutes: int = 1,
    minutes: int = 240,
    executions_only: bool = False,
    indicators: bool = False,
):
    settings = get_settings()
    normalized_symbol = (symbol or settings.market_data_symbol_list[0]).strip().upper()
    if normalized_symbol not in settings.market_data_symbol_list:
        raise HTTPException(
            status_code=400,
            detail="Unsupported symbol",
        )
    if interval_minutes not in settings.analysis_timeframe_list:
        raise HTTPException(
            status_code=400,
            detail="Unsupported timeframe",
        )
    if not 60 <= minutes <= 43200:
        raise HTTPException(
            status_code=400,
            detail="minutes must be between 60 and 43200",
        )
    if (minutes + interval_minutes - 1) // interval_minutes > 12000:
        raise HTTPException(
            status_code=400,
            detail=(
                "Requested range/timeframe is too dense; "
                "use 5m or higher for a 30-day chart"
            ),
        )

    repository = _require_agent_replay_repository()
    end = datetime.now(timezone.utc) + timedelta(
        minutes=interval_minutes
    )
    start = end - timedelta(minutes=minutes)
    # The chart's indicators need their warm-up before the visible window
    # (EMA 200 the longest); those candles are read but not returned.
    candle_start = (
        start - timedelta(minutes=interval_minutes * CHART_INDICATOR_WARMUP_BARS)
        if indicators
        else start
    )
    try:
        candle_query = repository.get_candles(
            exchange=settings.market_data_provider.lower(),
            symbol=normalized_symbol,
            interval_minutes=interval_minutes,
            start=candle_start,
            end=end,
        )
        execution_query = repository.get_recent_executions(
            symbol=normalized_symbol,
            start=start,
            end=end,
        )
        if executions_only:
            candles, executions = await asyncio.gather(
                candle_query, execution_query
            )
            decisions, positions = [], []
        else:
            candles, executions, decisions, positions = await asyncio.gather(
                candle_query,
                execution_query,
                repository.get_recent_decisions(
                    symbol=normalized_symbol,
                    start=start,
                ),
                repository.get_open_positions(
                    symbol=normalized_symbol,
                ),
            )
    except AgentReplayRepositoryError as exc:
        raise HTTPException(
            status_code=503,
            detail="Live agent replay unavailable",
        ) from exc

    chart_indicator_payload = None
    if indicators:
        chart_indicator_payload = chart_indicators(candles, visible_from=start)
        candles = candles_from(candles, start)
    return build_live_replay(
        symbol=normalized_symbol,
        interval_minutes=interval_minutes,
        candles=candles,
        decisions=decisions,
        positions=positions,
        executions=executions,
        indicators=chart_indicator_payload,
    )


@protected_api.get("/risk/correlated-exposure/latest")
async def risk_correlated_exposure_latest():
    repository = _require_agent_replay_repository()
    try:
        row = await repository.get_latest_correlated_exposure()
    except AgentReplayRepositoryError as exc:
        raise HTTPException(
            status_code=503,
            detail="Correlated exposure unavailable",
        ) from exc

    if row is None:
        raise HTTPException(
            status_code=404,
            detail="No correlated exposure evaluated yet",
        )
    return {
        "decision_id": str(row["decision_id"]),
        "symbol": row["symbol"],
        "evaluated_at": row["created_at"],
        "context": row["context"] or {},
        "execution_authority": False,
    }


@protected_api.get("/market-regime/latest")
async def market_regime_latest(symbol: str | None = None):
    settings = get_settings()
    normalized_symbol = (symbol or settings.market_data_symbol_list[0]).strip().upper()
    if normalized_symbol not in settings.market_data_symbol_list:
        raise HTTPException(
            status_code=400,
            detail="Unsupported symbol",
        )

    repository = _require_agent_replay_repository()
    try:
        row = await repository.get_latest_market_regime(
            symbol=normalized_symbol,
        )
    except AgentReplayRepositoryError as exc:
        raise HTTPException(
            status_code=503,
            detail="Market regime unavailable",
        ) from exc

    if row is None:
        raise HTTPException(
            status_code=404,
            detail="No market regime observed for symbol",
        )
    return {
        "symbol": normalized_symbol,
        "decision_id": str(row["decision_id"]),
        "observed_at": row["created_at"],
        "regime": row["regime"] or {},
        "execution_authority": False,
    }


@protected_api.get("/agents/{agent_id}/plan")
async def agent_plan(agent_id: UUID):
    """How an agent trades, explained from the genome it runs, with its
    latest decisions (app.services.agent_plan). Read-only."""
    settings = get_settings()
    if settings.database_backend.strip().lower() != "postgres" or not settings.database_url:
        raise HTTPException(status_code=409, detail="Agent plan requires PostgreSQL")
    repository = PostgresAgentPlanRepository(database_url=settings.database_url)
    try:
        row = await repository.agent_plan(agent_id=agent_id)
    except AgentPlanRepositoryError as exc:
        raise HTTPException(status_code=503, detail="Agent plan unavailable") from exc
    if row is None:
        raise HTTPException(status_code=404, detail="Agent not found")
    return agent_plan_view(row)


@protected_api.get("/agent-replay/timeline")
async def agent_replay_timeline(
    symbol: str | None = None,
    action: str = "all",
    day_start: datetime | None = None,
    agent_id: UUID | None = None,
    limit: int = 200,
):
    settings = get_settings()
    normalized_symbol = (symbol or settings.market_data_symbol_list[0]).strip().upper()
    normalized_action = action.strip().lower()

    if normalized_symbol not in settings.market_data_symbol_list:
        raise HTTPException(
            status_code=400,
            detail="Unsupported symbol",
        )
    if normalized_action not in {"all", "buy", "sell", "hold"}:
        raise HTTPException(
            status_code=400,
            detail="action must be all, buy, sell, or hold",
        )
    if not 1 <= limit <= 500:
        raise HTTPException(
            status_code=400,
            detail="limit must be between 1 and 500",
        )

    if day_start is None:
        start = datetime.now(timezone.utc).replace(
            hour=0,
            minute=0,
            second=0,
            microsecond=0,
        )
    elif day_start.tzinfo is None:
        start = day_start.replace(tzinfo=timezone.utc)
    else:
        start = day_start.astimezone(timezone.utc)

    repository = _require_agent_replay_repository()
    try:
        decisions = await repository.get_timeline_decisions(
            symbol=normalized_symbol,
            start=start,
            action=(
                None
                if normalized_action == "all"
                else normalized_action
            ),
            agent_id=agent_id,
            limit=limit,
        )
    except AgentReplayRepositoryError as exc:
        raise HTTPException(
            status_code=503,
            detail="Decision timeline unavailable",
        ) from exc

    return build_decision_timeline(decisions=decisions)


@protected_api.get("/learning/ai-shadow")
async def learning_ai_shadow():
    settings = get_settings()
    if settings.database_backend.strip().lower() != "postgres":
        raise HTTPException(
            status_code=409,
            detail="AI shadow evaluation requires PostgreSQL",
        )
    try:
        repository = PostgresLearningRepository(
            database_url=settings.database_url
        )
        summary = await repository.get_ai_shadow_summary()
    except (ValueError, LearningRepositoryError) as exc:
        raise HTTPException(
            status_code=503,
            detail="AI shadow evaluation unavailable",
        ) from exc
    return {
        "enabled": settings.learning_enabled,
        "horizons_minutes": settings.learning_horizon_list,
        "summary": summary,
    }


@protected_api.get("/learning/confidence-calibration/latest")
async def learning_confidence_calibration_latest():
    repository = _require_confidence_calibration_repository()
    try:
        run = await repository.get_latest_run()
    except ConfidenceCalibrationRepositoryError as exc:
        raise HTTPException(
            status_code=503,
            detail="Confidence calibration unavailable",
        ) from exc

    if run is None:
        raise HTTPException(
            status_code=404,
            detail="No confidence calibration run yet",
        )
    summary = run.get("summary")
    if not isinstance(summary, dict):
        summary = {}
    return {
        "id": str(run["id"]),
        "created_at": run["created_at"],
        "calibration_version": run["calibration_version"],
        "observation_count": run["observation_count"],
        "minimum_scope_samples": run["minimum_scope_samples"],
        "trained_through_closed_at": run["trained_through_closed_at"],
        "summary_fingerprint": run["summary_fingerprint"],
        "execution_authority": False,
        "global": summary.get("global") or {},
        "scopes": summary.get("scopes") or [],
    }


def _require_agent_replay_repository():
    settings = get_settings()
    if (
        settings.database_backend.strip().lower() != "postgres"
        or not settings.database_url
    ):
        raise HTTPException(
            status_code=409,
            detail="Agent replay requires PostgreSQL",
        )
    try:
        return PostgresAgentReplayRepository(
            database_url=settings.database_url
        )
    except ValueError as exc:
        raise HTTPException(
            status_code=503,
            detail="Agent replay database is unavailable",
        ) from exc


def _require_confidence_calibration_repository():
    settings = get_settings()
    if (
        settings.database_backend.strip().lower() != "postgres"
        or not settings.database_url
    ):
        raise HTTPException(
            status_code=409,
            detail="Confidence calibration requires PostgreSQL",
        )
    try:
        return PostgresConfidenceCalibrationRepository(
            database_url=settings.database_url
        )
    except ValueError as exc:
        raise HTTPException(
            status_code=409,
            detail=str(exc),
        ) from exc


def _require_learning_analysis_repository():
    settings = get_settings()
    if (
        settings.database_backend.strip().lower() != "postgres"
        or not settings.database_url
    ):
        raise HTTPException(
            status_code=409,
            detail="Learning analysis requires PostgreSQL",
        )
    try:
        return PostgresLearningAnalysisRepository(
            database_url=settings.database_url
        )
    except ValueError as exc:
        raise HTTPException(
            status_code=503,
            detail="Learning analysis database is unavailable",
        ) from exc


def _require_champion_health_repository():
    settings = get_settings()
    if (
        settings.database_backend.strip().lower() != "postgres"
        or not settings.database_url
    ):
        raise HTTPException(
            status_code=409,
            detail="Champion Health requires PostgreSQL",
        )
    try:
        return PostgresChampionHealthRepository(
            database_url=settings.database_url
        )
    except ValueError as exc:
        raise HTTPException(
            status_code=503,
            detail="Champion Health database is unavailable",
        ) from exc


def _require_decision_provenance_repository():
    settings = get_settings()
    if (
        settings.database_backend.strip().lower() != "postgres"
        or not settings.database_url
    ):
        raise HTTPException(
            status_code=409,
            detail="Decision provenance requires PostgreSQL",
        )
    try:
        return PostgresDecisionProvenanceRepository(
            database_url=settings.database_url
        )
    except ValueError as exc:
        raise HTTPException(
            status_code=503,
            detail="Decision provenance database is unavailable",
        ) from exc


def _require_evidence_policy_repository():
    settings = get_settings()
    if (
        settings.database_backend.strip().lower() != "postgres"
        or not settings.database_url
    ):
        raise HTTPException(
            status_code=409,
            detail="Evidence policy requires PostgreSQL",
        )
    try:
        return PostgresEvidencePolicyRepository(
            database_url=settings.database_url
        )
    except ValueError as exc:
        raise HTTPException(
            status_code=503,
            detail="Evidence policy database is unavailable",
        ) from exc


@protected_api.get(
    "/learning/preflight/{experiment_id}",
    response_model=HistoricalValidationPreflightResponse,
)
async def learning_historical_validation_preflight(
    experiment_id: UUID,
):
    research_repository = _require_research_results_repository()
    learning_repository = _require_learning_analysis_repository()
    try:
        return await run_historical_validation_preflight(
            experiment_id=experiment_id,
            research_repository=research_repository,
            learning_repository=learning_repository,
        )
    except HistoricalValidationPreflightError as exc:
        raise HTTPException(
            status_code=404,
            detail=str(exc),
        ) from exc
    except (
        ResearchResultsRepositoryError,
        LearningAnalysisRepositoryError,
    ) as exc:
        raise HTTPException(
            status_code=503,
            detail="Historical validation preflight unavailable",
        ) from exc


@protected_api.get(
    "/learning/analyses",
    response_model=LearningAnalysisListResponse,
)
async def learning_analyses(
    lineage: str | None = None,
    symbol: str | None = None,
    data_source: LearningAnalysisDataSource | None = None,
    evidence_quality: LearningEvidenceQuality | None = None,
    limit: int = 50,
):
    if not 1 <= limit <= 200:
        raise HTTPException(
            status_code=400,
            detail="limit must be between 1 and 200",
        )

    repository = _require_learning_analysis_repository()
    try:
        rows = await repository.get_analysis_runs(
            lineage=(
                lineage.strip()
                if lineage and lineage.strip()
                else None
            ),
            symbol=(
                symbol.strip().upper()
                if symbol and symbol.strip()
                else None
            ),
            data_source=(
                data_source.value
                if data_source is not None
                else None
            ),
            evidence_quality=(
                evidence_quality.value
                if evidence_quality is not None
                else None
            ),
            limit=limit,
        )
    except LearningAnalysisRepositoryError as exc:
        raise HTTPException(
            status_code=503,
            detail="Learning analyses unavailable",
        ) from exc
    return {"analyses": rows}


@protected_api.get(
    "/learning/analyses/{run_id}",
    response_model=LearningAnalysisDetail,
)
async def learning_analysis_detail(run_id: UUID):
    repository = _require_learning_analysis_repository()
    try:
        row = await repository.get_analysis_run(run_id=run_id)
    except LearningAnalysisRepositoryError as exc:
        raise HTTPException(
            status_code=503,
            detail="Learning analysis unavailable",
        ) from exc
    if row is None:
        raise HTTPException(
            status_code=404,
            detail="Learning analysis not found",
        )
    return row


@protected_api.get(
    "/learning/analyses/{run_id}/findings",
    response_model=LearningAnalysisFindingsResponse,
)
async def learning_analysis_findings(run_id: UUID):
    repository = _require_learning_analysis_repository()
    try:
        row = await repository.get_analysis_run(run_id=run_id)
        if row is None:
            raise HTTPException(
                status_code=404,
                detail="Learning analysis not found",
            )
        findings = await repository.get_analysis_findings(run_id=run_id)
    except HTTPException:
        raise
    except LearningAnalysisRepositoryError as exc:
        raise HTTPException(
            status_code=503,
            detail="Learning analysis findings unavailable",
        ) from exc
    return {
        "run_id": run_id,
        "findings": findings,
    }


@protected_api.get(
    "/learning/analyses/{run_id}/provenance"
)
async def learning_analysis_provenance(
    run_id: UUID,
    limit: int = 25,
):
    if not 1 <= limit <= 100:
        raise HTTPException(
            status_code=400,
            detail="limit must be between 1 and 100",
        )
    repository = _require_decision_provenance_repository()
    try:
        result = await repository.get_analysis_provenance(
            run_id=run_id,
            limit=limit,
        )
    except DecisionProvenanceRepositoryError as exc:
        raise HTTPException(
            status_code=503,
            detail="Learning provenance unavailable",
        ) from exc
    if result is None:
        raise HTTPException(
            status_code=404,
            detail="Learning analysis not found",
        )
    return result


def _require_agent_advisor_repository():
    settings = get_settings()
    if (
        settings.database_backend.strip().lower() != "postgres"
        or not settings.database_url
    ):
        raise HTTPException(
            status_code=409,
            detail="Agent advisor requires PostgreSQL",
        )
    try:
        return PostgresAgentAdvisorRepository(settings=settings)
    except ValueError as exc:
        raise HTTPException(
            status_code=503,
            detail="Agent advisor database is unavailable",
        ) from exc


def _validate_advisor_windows(decision_hours: int, outcome_days: int) -> None:
    if not 1 <= decision_hours <= 168:
        raise HTTPException(
            status_code=400,
            detail="decision_hours must be between 1 and 168",
        )
    if not 1 <= outcome_days <= 180:
        raise HTTPException(
            status_code=400,
            detail="outcome_days must be between 1 and 180",
        )


async def _build_advisor_report(
    repository,
    *,
    decision_hours: int,
    outcome_days: int,
) -> dict:
    try:
        evidence = await repository.collect_evidence(
            decision_hours=decision_hours,
            outcome_days=outcome_days,
        )
    except AgentAdvisorRepositoryError as exc:
        raise HTTPException(
            status_code=503,
            detail="Agent advisor unavailable",
        ) from exc
    report = build_agent_advisor_report(evidence)
    # Every fresh default-window build observes the issue ledger (best
    # effort: a missing migration or database error never fails the report).
    try:
        issue_repository = _advisor_issue_repository(get_settings())
    except Exception:
        report["issue_ledger"] = {"available": False, "synced": False, "error": "unavailable"}
    else:
        report["issue_ledger"] = await sync_report_issues(
            issue_repository=issue_repository,
            report=report,
            evidence=evidence,
            actor="api-report",
        )
    return report


_ADVISOR_REPORT_CACHE: dict[tuple[int, int], tuple[float, dict]] = {}
_ADVISOR_REPORT_LOCKS: dict[tuple[int, int], asyncio.Lock] = {}


def _invalidate_advisor_report_cache() -> None:
    _ADVISOR_REPORT_CACHE.clear()
    _ADVISOR_REPORT_LOCKS.clear()


async def _cached_advisor_report(
    repository,
    *,
    decision_hours: int,
    outcome_days: int,
    refresh: bool = False,
) -> dict:
    """Serve the deterministic report from a short process-local cache.

    Concurrent callers for the same window share one build (single-flight)
    so a slow report is computed once, and the finished report is kept for
    ADVISOR_REPORT_CACHE_SECONDS. ``refresh`` forces a rebuild. Callers get
    a shallow copy so attaching per-request data never mutates the cache.
    """

    ttl = int(getattr(get_settings(), "advisor_report_cache_seconds", 0) or 0)
    if ttl <= 0:
        return await _build_advisor_report(
            repository,
            decision_hours=decision_hours,
            outcome_days=outcome_days,
        )

    key = (decision_hours, outcome_days)

    def _fresh() -> dict | None:
        hit = _ADVISOR_REPORT_CACHE.get(key)
        if hit is None or time.monotonic() - hit[0] >= ttl:
            return None
        return dict(hit[1])

    if not refresh:
        cached = _fresh()
        if cached is not None:
            return cached

    lock = _ADVISOR_REPORT_LOCKS.setdefault(key, asyncio.Lock())
    async with lock:
        if not refresh:
            cached = _fresh()
            if cached is not None:
                return cached
        report = await _build_advisor_report(
            repository,
            decision_hours=decision_hours,
            outcome_days=outcome_days,
        )
        _ADVISOR_REPORT_CACHE[key] = (time.monotonic(), report)
        return dict(report)


async def _attach_cached_synthesis(repository, report: dict) -> dict:
    """Attach the AI synthesis of this exact diagnosis, if one exists.

    ``ai_synthesis`` is only ever the synthesis whose semantic fingerprint
    equals this report's. The newest synthesis of an earlier diagnosis is
    returned separately as ``ai_synthesis_previous`` so it can never be
    shown as a current conclusion; ``ai_synthesis_stale`` stays for
    compatibility and is true when only such a previous one exists.
    """

    fingerprint = advisor_semantic_fingerprint(report)
    current = None
    previous = None
    try:
        current = await repository.get_ai_synthesis(
            semantic_fingerprint=fingerprint
        )
        if current is None and hasattr(repository, "get_latest_ai_synthesis"):
            latest = await repository.get_latest_ai_synthesis()
            if latest is not None and latest.get("semantic_fingerprint") != fingerprint:
                previous = latest
    except Exception:
        current = None
        previous = None
    report["semantic_fingerprint"] = fingerprint
    report["ai_synthesis"] = current
    report["ai_synthesis_previous"] = previous
    report["ai_synthesis_stale"] = previous is not None
    return report


@protected_api.get("/advisor/report")
async def agent_advisor_report(
    decision_hours: int = 24,
    outcome_days: int = 30,
    refresh: bool = False,
):
    """Deterministic, read-only diagnosis of the PAPER colony.

    ``refresh=true`` bypasses the short report cache (manual dashboard
    refresh); polling reads reuse the last built report.
    """

    _validate_advisor_windows(decision_hours, outcome_days)
    repository = _require_agent_advisor_repository()
    report = await _cached_advisor_report(
        repository,
        decision_hours=decision_hours,
        outcome_days=outcome_days,
        refresh=refresh,
    )
    return await _attach_cached_synthesis(repository, report)


@protected_api.post("/advisor/ai-synthesis")
async def agent_advisor_ai_synthesis(
    decision_hours: int = 24,
    outcome_days: int = 30,
    force_refresh: bool = False,
):
    """Explain and prioritise the deterministic report with the advisor AI role.

    Operator-triggered, cached by the report's semantic fingerprint, budget
    guarded, and without any authority over strategies or execution.
    """

    _validate_advisor_windows(decision_hours, outcome_days)
    settings = get_settings()
    if not settings.advisor_ai_enabled:
        raise HTTPException(
            status_code=409,
            detail="ADVISOR_AI_ENABLED is false",
        )
    repository = _require_agent_advisor_repository()
    report = await _cached_advisor_report(
        repository,
        decision_hours=decision_hours,
        outcome_days=outcome_days,
    )
    try:
        synthesis = await synthesize_advisor_report(
            report=report,
            providers=_advisor_ai_client(settings),
            repository=repository,
            force_refresh=force_refresh,
        )
    except AIBudgetBlockedError as exc:
        raise HTTPException(status_code=429, detail=f"AI budget blocked: {exc}") from exc
    except (ProviderCallError, AdvisorSynthesisError) as exc:
        raise HTTPException(status_code=502, detail=f"AI synthesis failed: {exc}") from exc
    except AgentAdvisorRepositoryError as exc:
        raise HTTPException(status_code=503, detail="Agent advisor unavailable") from exc
    return {
        "semantic_fingerprint": synthesis.get("semantic_fingerprint"),
        "cached": bool(synthesis.get("cached")),
        "provider": synthesis.get("provider"),
        "model": synthesis.get("model"),
        "estimated_cost_usd": synthesis.get("estimated_cost_usd"),
        "synthesis": synthesis.get("synthesis"),
        "validation": synthesis.get("validation"),
        "created_at": synthesis.get("created_at"),
    }


def _advisor_ai_client(settings):
    return AIProviderClient(settings)


def _advisor_queue_repositories(settings):
    return (
        PostgresStrategyCandidateRepository(database_url=settings.database_url),
        PostgresClosedLearningEvolutionRepository(database_url=settings.database_url),
    )


@protected_api.post("/advisor/recommendations/{recommendation_id}/queue-validation")
async def agent_advisor_queue_validation(
    recommendation_id: str,
    decision_hours: int = 24,
    outcome_days: int = 30,
):
    """Hand one advisor recommendation to the existing parameter track.

    Persists a post_trade candidate and a queued parameter_genome evolution
    run; the isolated research runner validates it later. Never changes an
    agent genome, a threshold, Risk Guard, PAPER or LIVE.
    """

    _validate_advisor_windows(decision_hours, outcome_days)
    settings = get_settings()
    if not settings.advisor_validation_queue_enabled:
        raise HTTPException(
            status_code=409,
            detail="ADVISOR_VALIDATION_QUEUE_ENABLED is false",
        )
    repository = _require_agent_advisor_repository()
    report = await _cached_advisor_report(
        repository,
        decision_hours=decision_hours,
        outcome_days=outcome_days,
    )
    recommendation = next(
        (
            item
            for item in report.get("recommendations") or []
            if str(item.get("id")) == recommendation_id
        ),
        None,
    )
    if recommendation is None:
        raise HTTPException(
            status_code=404,
            detail="Recommendation not found in the current report",
        )
    candidate_repository, evolution_repository = _advisor_queue_repositories(settings)
    try:
        queued = await queue_recommendation_validation(
            recommendation=recommendation,
            queue_enabled=settings.advisor_validation_queue_enabled,
            candidate_repository=candidate_repository,
            evolution_repository=evolution_repository,
        )
    except AdvisorQueueBlocked as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc
    except (
        StrategyCandidateRepositoryError,
        ClosedLearningEvolutionRepositoryError,
    ) as exc:
        raise HTTPException(
            status_code=503,
            detail="Validation queue unavailable",
        ) from exc
    # The queued state is part of the next report; do not serve a stale one.
    _invalidate_advisor_report_cache()
    return queued


@protected_api.get("/advisor/hypotheses")
async def agent_advisor_hypotheses():
    """Follow-up ledger and latest inactivity analyses (phase 3), read-only."""

    settings = get_settings()
    repository = _require_agent_advisor_repository()
    try:
        outcomes = await repository.list_hypothesis_outcomes()
        analyses = await repository.list_inactivity_analyses()
    except Exception as exc:
        raise HTTPException(
            status_code=503,
            detail="Agent advisor unavailable",
        ) from exc
    return {
        "hypothesis_outcomes": outcomes,
        "inactivity_analyses": analyses,
        "autonomy": {
            "advisor_auto_hypothesis_enabled": bool(settings.advisor_auto_hypothesis_enabled),
            "advisor_followup_enabled": bool(settings.advisor_followup_enabled),
            "advisor_validation_queue_enabled": bool(settings.advisor_validation_queue_enabled),
            "advisor_auto_hypothesis_interval_hours": int(settings.advisor_auto_hypothesis_interval_hours),
            "advisor_auto_hypothesis_daily_limit": int(settings.advisor_auto_hypothesis_daily_limit),
            "advisor_inactivity_window_days": int(settings.advisor_inactivity_window_days),
        },
    }


def _advisor_issue_repository(settings):
    return PostgresAgentAdvisorIssueRepository(database_url=settings.database_url)


def _advisor_issue_decider(settings, user: dict) -> bool:
    """Only ADVISOR_ISSUE_APPROVER_EMAILS may decide; empty allows no one."""
    return strategy_lab_approver_allowed(user, settings.advisor_issue_approver_email_list)


def _require_advisor_issue_decider(settings, user: dict) -> None:
    if not settings.advisor_issue_approver_email_list:
        raise HTTPException(
            status_code=403,
            detail="No advisor approver is configured (ADVISOR_ISSUE_APPROVER_EMAILS)",
        )
    if not _advisor_issue_decider(settings, user):
        raise HTTPException(status_code=403, detail="Not allowed to decide advisor issues")


def _require_advisor_issue_store(settings):
    if (
        settings.database_backend.strip().lower() != "postgres"
        or not settings.database_url
    ):
        raise HTTPException(status_code=409, detail="Agent advisor requires PostgreSQL")
    return _advisor_issue_repository(settings)


def _valid_issue_id(issue_id: str) -> str:
    try:
        return str(UUID(issue_id))
    except ValueError as exc:
        raise HTTPException(status_code=400, detail="Invalid issue id") from exc


async def _load_advisor_issue(store, issue_id: str) -> dict:
    try:
        issue = await store.get_issue(issue_id=issue_id)
    except Exception as exc:
        raise HTTPException(
            status_code=503,
            detail="Advisor issue ledger unavailable (migration 101)",
        ) from exc
    if issue is None:
        raise HTTPException(status_code=404, detail="Advisor issue not found")
    return issue


async def _advisor_issue_views(store, settings, user, issues: list[dict]) -> list[dict]:
    ids = [str(issue["id"]) for issue in issues]
    analyses = await store.latest_analyses(issue_ids=ids)
    actions = await store.open_actions(issue_ids=ids)
    rejected = await store.rejected_fingerprints(issue_ids=ids)
    can_decide = _advisor_issue_decider(settings, user)
    return [
        build_advisor_issue_view(
            issue,
            analyses=analyses.get(str(issue["id"]), []),
            open_action=actions.get(str(issue["id"])),
            rejected_fingerprints=rejected.get(str(issue["id"]), set()),
            prompt_version=ADVISOR_ISSUE_ANALYSIS_VERSION,
            can_decide=can_decide,
            ai_enabled=bool(settings.advisor_ai_enabled),
        )
        for issue in issues
    ]


@protected_api.get("/advisor/issues")
async def agent_advisor_issues(
    bucket: str = "active",
    limit: int = 200,
    user=Depends(require_authenticated_user),
):
    """Persistent advisor issues (migration 101); read-only, no AI call.

    ``bucket`` is ``active`` (default), ``resolved``, ``superseded`` or
    ``all``. The ledger is observed whenever the API builds a fresh
    default-window report and, with ADVISOR_ISSUE_SYNC_ENABLED, by the
    learning worker.
    """
    if bucket not in {"active", "resolved", "superseded", "all"}:
        raise HTTPException(status_code=400, detail="bucket must be active, resolved, superseded or all")
    if not 1 <= limit <= 500:
        raise HTTPException(status_code=400, detail="limit must be between 1 and 500")
    settings = get_settings()
    store = _require_advisor_issue_store(settings)
    try:
        rows = await store.list_issues(limit=500)
        views = await _advisor_issue_views(store, settings, user, rows)
    except Exception:
        return {
            "available": False,
            "reason": "issue_ledger_unavailable",
            "issues": [],
            "summary": advisor_issue_summary([]),
        }
    selected = [view for view in views if bucket == "all" or view["bucket"] == bucket][:limit]
    return {
        "available": True,
        "issues": selected,
        "summary": advisor_issue_summary(views),
        "permissions": {
            "can_decide": _advisor_issue_decider(settings, user),
            "approvers_configured": bool(settings.advisor_issue_approver_email_list),
            "ai_enabled": bool(settings.advisor_ai_enabled),
            "validation_queue_enabled": bool(settings.advisor_validation_queue_enabled),
            "issue_sync_enabled": bool(settings.advisor_issue_sync_enabled),
            "pull_request_tracking": bool(str(settings.capability_repair_github_token or "").strip()),
        },
    }


@protected_api.get("/advisor/issues/{issue_id}")
async def agent_advisor_issue(issue_id: str, user=Depends(require_authenticated_user)):
    """One issue with its full history: events, analyses and actions."""
    settings = get_settings()
    issue_id = _valid_issue_id(issue_id)
    store = _require_advisor_issue_store(settings)
    issue = await _load_advisor_issue(store, issue_id)
    details = await store.issue_details(issue_id=issue_id)
    view = (await _advisor_issue_views(store, settings, user, [issue]))[0]

    def _iso(value):
        return value.isoformat() if hasattr(value, "isoformat") else value

    return {
        "issue": view,
        "events": [
            {
                "id": event["id"],
                "event_type": event["event_type"],
                "actor": event["actor"],
                "from_status": event.get("from_status"),
                "to_status": event.get("to_status"),
                "action_id": str(event["action_id"]) if event.get("action_id") else None,
                "payload": event.get("payload") or {},
                "created_at": _iso(event.get("created_at")),
            }
            for event in details["events"]
        ],
        "analyses": [
            {
                "id": str(row["id"]),
                "status": row["status"],
                "evidence_fingerprint": row["evidence_fingerprint"],
                "current": row["evidence_fingerprint"] == issue["evidence_fingerprint"]
                and row["prompt_version"] == ADVISOR_ISSUE_ANALYSIS_VERSION,
                "validation": row.get("validation") or {},
                "model": row.get("model"),
                "estimated_cost_usd": row.get("estimated_cost_usd"),
                "created_at": _iso(row.get("created_at")),
            }
            for row in details["analyses"]
        ],
        "actions": [
            {
                "id": str(row["id"]),
                "route": row["route"],
                "status": row["status"],
                "status_reason": row.get("status_reason"),
                "decided_by_email": row.get("decided_by_email"),
                "decided_at": _iso(row.get("decided_at")),
                "pr_number": row.get("pr_number"),
                "pr_url": row.get("pr_url"),
                "evolution_run_id": row.get("evolution_run_id"),
                "result": row.get("result") or {},
            }
            for row in details["actions"]
        ],
    }


@protected_api.get("/advisor/issues/{issue_id}/prompt")
async def agent_advisor_issue_prompt(issue_id: str, user=Depends(require_authenticated_user)):
    """"Generate Prompt": a copyable Claude Code task prompt built
    deterministically from the issue's stored evidence (no AI call)."""
    settings = get_settings()
    issue_id = _valid_issue_id(issue_id)
    store = _require_advisor_issue_store(settings)
    issue = await _load_advisor_issue(store, issue_id)
    details = await store.issue_details(issue_id=issue_id)
    current, _previous = advisor_split_analyses(
        details["analyses"],
        evidence_fingerprint=issue["evidence_fingerprint"],
        prompt_version=ADVISOR_ISSUE_ANALYSIS_VERSION,
    )
    prompt = build_advisor_issue_prompt(
        issue,
        action=advisor_action_for_issue(issue),
        analysis=current,
        actions_history=details["actions"],
    )
    return {
        "issue_id": issue_id,
        "prompt_version": ADVISOR_ISSUE_PROMPT_VERSION,
        "prompt_sha256": advisor_prompt_sha256(prompt),
        "evidence_fingerprint": issue["evidence_fingerprint"],
        "includes_current_ai_analysis": current is not None,
        "prompt": prompt,
    }


@protected_api.post("/advisor/issues/{issue_id}/analyze")
async def agent_advisor_issue_analyze(issue_id: str, user=Depends(require_authenticated_user)):
    """"Analyze with AI": one advisor-role call for one issue.

    Budget guarded and recorded in ai_usage (purpose
    agent_advisor:issue_analysis). A stored valid analysis of the same
    evidence is returned instead of a new call; at most
    ADVISOR_ISSUE_AI_MAX_CALLS_PER_ISSUE_PER_DAY calls per issue.
    """
    settings = get_settings()
    if not settings.advisor_ai_enabled:
        raise HTTPException(status_code=409, detail="ADVISOR_AI_ENABLED is false")
    issue_id = _valid_issue_id(issue_id)
    store = _require_advisor_issue_store(settings)
    issue = await _load_advisor_issue(store, issue_id)
    details = await store.issue_details(issue_id=issue_id)
    current, _previous = advisor_split_analyses(
        details["analyses"],
        evidence_fingerprint=issue["evidence_fingerprint"],
        prompt_version=ADVISOR_ISSUE_ANALYSIS_VERSION,
    )
    if current is not None:
        view = (await _advisor_issue_views(store, settings, user, [issue]))[0]
        return {"issue_id": issue_id, "cached": True, "analysis": view["analysis"]["current"]}
    calls = await store.count_recent_analyses(issue_id=issue_id)
    if calls >= settings.advisor_issue_ai_max_calls_per_issue_per_day:
        raise HTTPException(status_code=429, detail="Daily AI analysis limit for this issue reached")
    actor = f"operator:{user['id']}"
    try:
        await store.begin_analysis(issue_id=issue_id, actor=actor)
    except AdvisorIssueError as exc:
        raise HTTPException(status_code=409, detail=exc.code) from exc
    action = advisor_action_for_issue(issue)
    try:
        validated, result = await run_advisor_issue_analysis(
            issue=issue, action=action, providers=_advisor_ai_client(settings)
        )
    except AIBudgetBlockedError as exc:
        await store.finish_analysis(issue_id=issue_id, actor=actor, analysis=None, error="ai_budget_blocked")
        raise HTTPException(status_code=429, detail=f"AI budget blocked: {exc}") from exc
    except Exception as exc:
        await store.finish_analysis(issue_id=issue_id, actor=actor, analysis=None, error=type(exc).__name__)
        raise HTTPException(status_code=502, detail=f"AI analysis failed: {type(exc).__name__}") from exc
    try:
        await _require_agent_advisor_repository().record_ai_usage(
            result=result, purpose=ADVISOR_ISSUE_AI_PURPOSE
        )
    except Exception:
        pass
    saved = await store.finish_analysis(
        issue_id=issue_id,
        actor=actor,
        analysis={
            **validated,
            "evidence_fingerprint": issue["evidence_fingerprint"],
            "prompt_version": ADVISOR_ISSUE_ANALYSIS_VERSION,
            "requested_by": str(user["id"]),
            "provider": result.provider,
            "model": result.model,
            "input_tokens": result.input_tokens,
            "output_tokens": result.output_tokens,
            "estimated_cost_usd": result.estimated_cost_usd,
        },
        error=(validated.get("validation") or {}).get("error"),
    )
    if validated["status"] != "valid":
        raise HTTPException(
            status_code=502,
            detail="AI analysis did not pass validation and was not used",
        )
    issue = await _load_advisor_issue(store, issue_id)
    view = (await _advisor_issue_views(store, settings, user, [issue]))[0]
    return {"issue_id": issue_id, "cached": False, "analysis": view["analysis"]["current"],
            "analysis_id": str(saved["id"]) if saved else None}


def _checked_advisor_action(issue: dict, request: AdvisorIssueDecisionRequest) -> dict:
    action = advisor_action_for_issue(issue)
    if request.evidence_fingerprint != issue["evidence_fingerprint"]:
        raise HTTPException(status_code=409, detail="stale_evidence")
    if request.action_fingerprint != action["action_fingerprint"]:
        raise HTTPException(status_code=409, detail="stale_action")
    if not action["requires_approval"]:
        raise HTTPException(status_code=409, detail="route_has_no_approvable_action")
    return action


@protected_api.post("/advisor/issues/{issue_id}/approve")
async def agent_advisor_issue_approve(
    issue_id: str,
    request: AdvisorIssueDecisionRequest,
    user=Depends(require_authenticated_user),
):
    """"Approve Fix": approve exactly the shown action of one issue.

    Authorized on the backend (ADVISOR_ISSUE_APPROVER_EMAILS). Idempotent: a
    second click returns the same action. A research action is queued
    through the existing advisor validation queue; a code action records the
    plan and prompt hash and waits for a linked pull request; a service plan
    is recorded for the operator. Nothing here changes PAPER, LIVE, Risk
    Guard, a genome or a Champion, and nothing merges or deploys.
    """
    settings = get_settings()
    _require_advisor_issue_decider(settings, user)
    issue_id = _valid_issue_id(issue_id)
    store = _require_advisor_issue_store(settings)
    issue = await _load_advisor_issue(store, issue_id)
    action = _checked_advisor_action(issue, request)
    if not action["approvable"]:
        raise HTTPException(status_code=409, detail="action_blocked:" + ",".join(action["blockers"]))
    if issue.get("presence") != "observed":
        raise HTTPException(status_code=409, detail="issue_not_currently_observed")
    recommendation = None
    if action["route"] == ADVISOR_ROUTE_RESEARCH:
        if not settings.advisor_validation_queue_enabled:
            raise HTTPException(status_code=409, detail="ADVISOR_VALIDATION_QUEUE_ENABLED is false")
        report = await _cached_advisor_report(
            _require_agent_advisor_repository(), decision_hours=24, outcome_days=30
        )
        recommendation = next(
            (
                item for item in report.get("recommendations") or []
                if str(item.get("id")) == str(action["plan"].get("recommendation_id"))
            ),
            None,
        )
        if recommendation is None:
            raise HTTPException(status_code=409, detail="recommendation_not_in_current_report")
    prompt_hash = None
    if action["route"] == ADVISOR_ROUTE_CODE:
        details = await store.issue_details(issue_id=issue_id)
        current, _previous = advisor_split_analyses(
            details["analyses"],
            evidence_fingerprint=issue["evidence_fingerprint"],
            prompt_version=ADVISOR_ISSUE_ANALYSIS_VERSION,
        )
        prompt_hash = advisor_prompt_sha256(
            build_advisor_issue_prompt(issue, action=action, analysis=current, actions_history=details["actions"])
        )
    try:
        row, created = await store.approve_action(
            issue_id=issue_id,
            evidence_fingerprint=request.evidence_fingerprint,
            action=action,
            prompt_sha256=prompt_hash,
            operator_id=str(user["id"]),
            operator_email=str(user.get("email") or "") or None,
        )
    except AdvisorIssueError as exc:
        raise HTTPException(status_code=409, detail=exc.code) from exc
    actor = f"operator:{user['id']}"
    if created and recommendation is not None:
        candidate_repository, evolution_repository = _advisor_queue_repositories(settings)
        try:
            queued = await queue_recommendation_validation(
                recommendation=recommendation,
                queue_enabled=settings.advisor_validation_queue_enabled,
                candidate_repository=candidate_repository,
                evolution_repository=evolution_repository,
            )
        except AdvisorQueueBlocked as exc:
            await store.update_action(
                action_id=row["id"], actor=actor,
                fields={"status": "failed", "status_reason": "queue_blocked", "result": {"error": str(exc)}},
                event_type="action_failed", issue_status="OPEN",
            )
            raise HTTPException(status_code=409, detail=f"queue_blocked: {exc}") from exc
        except Exception as exc:
            await store.update_action(
                action_id=row["id"], actor=actor,
                fields={"status": "failed", "status_reason": "queue_unavailable",
                        "result": {"error": type(exc).__name__}},
                event_type="action_failed", issue_status="OPEN",
            )
            raise HTTPException(status_code=503, detail="Validation queue unavailable") from exc
        row = await store.update_action(
            action_id=row["id"], actor=actor,
            fields={
                "evolution_run_id": queued.get("evolution_run_id"),
                "candidate_id": queued.get("candidate_id"),
                "status_reason": f"research_{queued.get('status')}",
                "result": {"queue": queued},
            },
            event_type="action_progress",
            issue_status="FIX_PENDING",
        ) or row
        _invalidate_advisor_report_cache()
    view = (await _advisor_issue_views(store, settings, user, [await _load_advisor_issue(store, issue_id)]))[0]
    return {"created": created, "issue": view}


@protected_api.post("/advisor/issues/{issue_id}/reject")
async def agent_advisor_issue_reject(
    issue_id: str,
    request: AdvisorIssueDecisionRequest,
    user=Depends(require_authenticated_user),
):
    """Reject the shown action; the same plan is not offered again."""
    settings = get_settings()
    _require_advisor_issue_decider(settings, user)
    issue_id = _valid_issue_id(issue_id)
    store = _require_advisor_issue_store(settings)
    issue = await _load_advisor_issue(store, issue_id)
    action = _checked_advisor_action(issue, request)
    try:
        await store.reject_action(
            issue_id=issue_id,
            evidence_fingerprint=request.evidence_fingerprint,
            action=action,
            operator_id=str(user["id"]),
            operator_email=str(user.get("email") or "") or None,
            reason=request.reason.strip()[:500] or "operator_rejected",
        )
    except AdvisorIssueError as exc:
        raise HTTPException(status_code=409, detail=exc.code) from exc
    view = (await _advisor_issue_views(store, settings, user, [await _load_advisor_issue(store, issue_id)]))[0]
    return {"issue": view}


@protected_api.post("/advisor/issues/{issue_id}/link-pr")
async def agent_advisor_issue_link_pr(
    issue_id: str,
    request: AdvisorIssueLinkPullRequest,
    user=Depends(require_authenticated_user),
):
    """Link the pull request of an approved code action. Read-only towards
    GitHub: with the Capability Center token the PR is checked to exist and
    target main; it is never merged or approved from here."""
    settings = get_settings()
    _require_advisor_issue_decider(settings, user)
    issue_id = _valid_issue_id(issue_id)
    store = _require_advisor_issue_store(settings)
    await _load_advisor_issue(store, issue_id)
    action = (await store.open_actions(issue_ids=[issue_id])).get(issue_id)
    if action is None or action.get("route") != ADVISOR_ROUTE_CODE:
        raise HTTPException(status_code=409, detail="no_approved_code_action")
    if action.get("pr_number"):
        raise HTTPException(status_code=409, detail="pull_request_already_linked")
    repo = settings.capability_repair_github_repo
    fields = {
        "pr_number": request.pr_number,
        "pr_url": f"https://github.com/{repo}/pull/{request.pr_number}",
        "pr_state": "unverified",
        "status": "executing",
        "status_reason": "pull_request_open",
    }
    if str(settings.capability_repair_github_token or "").strip():
        from app.services.capability_repair_github import CapabilityRepairGithub

        try:
            pull = await CapabilityRepairGithub(
                token=settings.capability_repair_github_token,
                repo=repo,
                workflow=settings.capability_repair_workflow,
            ).get_pull(number=request.pr_number)
        except Exception as exc:
            raise HTTPException(status_code=409, detail="pull_request_not_readable") from exc
        if pull is None or pull.get("base") != "main":
            raise HTTPException(status_code=409, detail="pull_request_must_target_main")
        fields.update({"pr_url": pull.get("html_url"), "pr_state": pull.get("state")})
    await store.update_action(
        action_id=action["id"],
        actor=f"operator:{user['id']}",
        fields=fields,
        event_type="pr_linked",
        issue_status="FIX_IN_PROGRESS",
        payload={"pr_number": request.pr_number, "pr_url": fields["pr_url"], "pr_state": fields["pr_state"]},
    )
    view = (await _advisor_issue_views(store, settings, user, [await _load_advisor_issue(store, issue_id)]))[0]
    return {"issue": view}


@protected_api.post("/advisor/issues/{issue_id}/reopen")
async def agent_advisor_issue_reopen(
    issue_id: str,
    request: AdvisorIssueReopenRequest,
    user=Depends(require_authenticated_user),
):
    """Reopen a resolved or superseded issue by hand; history is kept."""
    settings = get_settings()
    _require_advisor_issue_decider(settings, user)
    issue_id = _valid_issue_id(issue_id)
    store = _require_advisor_issue_store(settings)
    await _load_advisor_issue(store, issue_id)
    try:
        await store.reopen(
            issue_id=issue_id,
            operator_id=str(user["id"]),
            reason=request.reason.strip()[:500] or "operator_reopened",
        )
    except AdvisorIssueError as exc:
        raise HTTPException(status_code=409, detail=exc.code) from exc
    view = (await _advisor_issue_views(store, settings, user, [await _load_advisor_issue(store, issue_id)]))[0]
    return {"issue": view}


@protected_api.get("/champion-health/current")
async def champion_health_current():
    repository = _require_champion_health_repository()
    try:
        return await repository.get_current_health()
    except ChampionHealthRepositoryError as exc:
        raise HTTPException(
            status_code=503,
            detail="Champion Health unavailable",
        ) from exc


@protected_api.get(
    "/decision-provenance/{decision_id}"
)
async def decision_provenance(
    decision_id: UUID,
):
    repository = _require_decision_provenance_repository()
    try:
        result = await repository.get_decision_provenance(
            decision_id=decision_id
        )
    except DecisionProvenanceRepositoryError as exc:
        raise HTTPException(
            status_code=503,
            detail="Decision provenance unavailable",
        ) from exc
    if result is None:
        raise HTTPException(
            status_code=404,
            detail="Decision not found",
        )
    return result


@protected_api.get(
    "/learning/analyses/{run_id}/evidence-policy",
    response_model=EvidencePolicyEvaluation,
)
async def learning_analysis_evidence_policy(run_id: UUID):
    repository = _require_evidence_policy_repository()
    try:
        row = await repository.get_latest_evaluation(
            learning_analysis_run_id=run_id
        )
    except EvidencePolicyRepositoryError as exc:
        raise HTTPException(
            status_code=503,
            detail="Evidence policy evaluation unavailable",
        ) from exc
    if row is None:
        raise HTTPException(
            status_code=404,
            detail="Evidence policy evaluation not found",
        )
    return row


def _require_challenger_repository():
    settings = get_settings()
    if (
        settings.database_backend.strip().lower() != "postgres"
        or not settings.database_url
    ):
        raise HTTPException(
            status_code=409,
            detail="Challenger Registry requires PostgreSQL",
        )
    try:
        return PostgresChallengerRepository(
            database_url=settings.database_url
        )
    except ValueError as exc:
        raise HTTPException(
            status_code=503,
            detail="Challenger Registry database is unavailable",
        ) from exc


def _require_paper_experiment_repository():
    settings = get_settings()
    if (
        settings.database_backend.strip().lower() != "postgres"
        or not settings.database_url
    ):
        raise HTTPException(
            status_code=409,
            detail="PAPER experiments require PostgreSQL",
        )
    try:
        return PostgresPaperExperimentRepository(
            database_url=settings.database_url
        )
    except ValueError as exc:
        raise HTTPException(
            status_code=503,
            detail="PAPER experiment database is unavailable",
        ) from exc


def _require_research_results_repository():
    settings = get_settings()
    if (
        settings.database_backend.strip().lower() != "postgres"
        or not settings.database_url
    ):
        raise HTTPException(
            status_code=409,
            detail="Research results require PostgreSQL",
        )
    try:
        return create_research_results_repository(settings)
    except ValueError as exc:
        raise HTTPException(
            status_code=503,
            detail="Research results database is unavailable",
        ) from exc


@protected_api.get("/research/paper-experiments")
async def research_paper_experiments(
    limit: int = 50,
):
    if not 1 <= limit <= 200:
        raise HTTPException(
            status_code=400,
            detail="limit must be between 1 and 200",
        )
    repository = _require_paper_experiment_repository()
    try:
        experiments = await repository.list_experiments(
            limit=limit
        )
    except PaperExperimentRepositoryError as exc:
        raise HTTPException(
            status_code=503,
            detail="PAPER experiments unavailable",
        ) from exc
    return {"experiments": experiments}


@protected_api.get(
    "/research/paper-experiments/{experiment_id}"
)
async def research_paper_experiment_detail(
    experiment_id: UUID,
):
    repository = _require_paper_experiment_repository()
    try:
        experiment = await repository.get_experiment(
            experiment_id=experiment_id
        )
    except PaperExperimentRepositoryError as exc:
        raise HTTPException(
            status_code=503,
            detail="PAPER experiment unavailable",
        ) from exc
    if experiment is None:
        raise HTTPException(
            status_code=404,
            detail="PAPER experiment not found",
        )
    return experiment


@protected_api.get(
    "/research/challengers",
    response_model=ChallengerListResponse,
)
async def research_challengers(
    lineage: str | None = None,
    limit: int = 100,
):
    if not 1 <= limit <= 200:
        raise HTTPException(
            status_code=400,
            detail="limit must be between 1 and 200",
        )
    repository = _require_challenger_repository()
    try:
        rows = await repository.list_challengers(
            lineage=(
                lineage.strip()
                if lineage and lineage.strip()
                else None
            ),
            limit=limit,
        )
    except ChallengerRepositoryError as exc:
        raise HTTPException(
            status_code=503,
            detail="Challenger Registry unavailable",
        ) from exc
    return {"challengers": rows}


@protected_api.get(
    "/research/challengers/{challenger_id}",
    response_model=ChallengerDetail,
)
async def research_challenger_detail(
    challenger_id: UUID,
):
    repository = _require_challenger_repository()
    try:
        row = await repository.get_challenger(
            challenger_id=challenger_id
        )
    except ChallengerRepositoryError as exc:
        raise HTTPException(
            status_code=503,
            detail="Challenger detail unavailable",
        ) from exc
    if row is None:
        raise HTTPException(
            status_code=404,
            detail="Challenger not found",
        )
    return row


@protected_api.get(
    "/research/champion-history",
    response_model=ChampionHistoryResponse,
)
async def research_champion_history(
    limit: int = 100,
):
    if not 1 <= limit <= 200:
        raise HTTPException(
            status_code=400,
            detail="limit must be between 1 and 200",
        )
    repository = _require_challenger_repository()
    try:
        rows = await repository.list_champion_history(
            limit=limit
        )
    except ChallengerRepositoryError as exc:
        raise HTTPException(
            status_code=503,
            detail="Champion history unavailable",
        ) from exc
    return {"history": rows}


@protected_api.get(
    "/research/experiments",
    response_model=ResearchExperimentListResponse,
)
async def research_experiments(
    lineage: str | None = None,
    symbol: str | None = None,
    experiment_type: ResearchExperimentType | None = None,
    exclude_experiment_type: ResearchExperimentType | None = None,
    status: ResearchExperimentStatus | None = None,
    limit: int = 50,
    offset: int = 0,
):
    if not 1 <= limit <= 200:
        raise HTTPException(
            status_code=400,
            detail="limit must be between 1 and 200",
        )
    if offset < 0:
        raise HTTPException(
            status_code=400,
            detail="offset must be zero or greater",
        )

    repository = _require_research_results_repository()
    try:
        rows = await repository.get_experiments(
            lineage=(
                lineage.strip()
                if lineage and lineage.strip()
                else None
            ),
            symbol=(
                symbol.strip().upper()
                if symbol and symbol.strip()
                else None
            ),
            experiment_type=(
                experiment_type.value
                if experiment_type is not None
                else None
            ),
            exclude_experiment_type=(
                exclude_experiment_type.value
                if exclude_experiment_type is not None
                else None
            ),
            status=(
                status.value
                if status is not None
                else None
            ),
            limit=limit,
            offset=offset,
        )
    except ResearchResultsRepositoryError as exc:
        raise HTTPException(
            status_code=503,
            detail="Research experiments unavailable",
        ) from exc
    return {"experiments": rows}


@protected_api.get(
    "/research/experiments/{experiment_id}",
    response_model=ResearchExperimentDetail,
)
async def research_experiment_detail(
    experiment_id: UUID,
):
    repository = _require_research_results_repository()
    try:
        row = await repository.get_experiment(
            experiment_id=experiment_id
        )
    except ResearchResultsRepositoryError as exc:
        raise HTTPException(
            status_code=503,
            detail="Research experiment unavailable",
        ) from exc
    if row is None:
        raise HTTPException(
            status_code=404,
            detail="Research experiment not found",
        )
    return row


@protected_api.get(
    "/research/experiments/{experiment_id}/windows",
    response_model=ResearchExperimentWindowsResponse,
)
async def research_experiment_windows(
    experiment_id: UUID,
):
    repository = _require_research_results_repository()
    try:
        experiment = await repository.get_experiment(
            experiment_id=experiment_id
        )
        if experiment is None:
            raise HTTPException(
                status_code=404,
                detail="Research experiment not found",
            )
        rows = await repository.get_experiment_windows(
            experiment_id=experiment_id
        )
    except HTTPException:
        raise
    except ResearchResultsRepositoryError as exc:
        raise HTTPException(
            status_code=503,
            detail="Research experiment windows unavailable",
        ) from exc
    return {
        "experiment_id": experiment_id,
        "windows": rows,
    }


@protected_api.get("/research/experiments/{experiment_id}/robustness")
async def research_experiment_robustness(
    experiment_id: UUID,
):
    """Stored Volatility Intelligence and Monte Carlo stress reports of one
    experiment (and the BTC/ETH joint report that covers it), newest per
    kind (docs/research-robustness.md).

    Read-only: the reports are computed offline by the Test-Robot or
    scripts/run_research_robustness.py, never in this request. Research
    only; a simulated path is never evidence.
    """
    from app.services.research_robustness import (
        PostgresResearchRobustnessRepository,
        report_view,
    )

    settings = get_settings()
    if (
        settings.database_backend.strip().lower() != "postgres"
        or not settings.database_url
    ):
        raise HTTPException(
            status_code=409,
            detail="Research robustness reports require PostgreSQL",
        )
    try:
        rows = await PostgresResearchRobustnessRepository(
            database_url=settings.database_url
        ).latest_reports(experiment_ids=[str(experiment_id)])
    except Exception as exc:
        raise HTTPException(
            status_code=503,
            detail="Research robustness reports unavailable",
        ) from exc
    return {
        "experiment_id": str(experiment_id),
        "reports": [report_view(row) for row in rows],
        "authority": {
            "research_only": True,
            "simulated_observations_are_evidence": False,
            "decision_effect": "none",
        },
    }


def _lab_symbol_offers(payload: dict, entries: list[dict]) -> dict:
    """Strategy Lab's offer of a batch's missing symbol tests: the Research
    Hub's "Testa på <symbol>" for a variant and "Starta test" on a symbol an
    original lacks. Best-effort: an entry it cannot read offers nothing
    rather than hiding the strategy's Research Hub outcomes (the POSTs
    re-check)."""
    try:
        return {
            "variant_symbols": variant_symbols(payload, entries[0]),
            "original_symbols": original_symbols(payload, entries[0]),
        }
    except Exception:
        return {}


@protected_api.get("/research/strategies")
async def research_strategies(
    include_untested: bool = False,
    limit: int = 20,
    offset: int = 0,
    archived: bool = False,
    without_strategy: bool = False,
    passed: bool = False,
):
    """Strategy Lab: one entry per strategy (candidate) with its origin,
    every saved test run, its reusability status and its Research Hub tests.

    ``passed``: "Klarar kraven (BTC + ETH)", only strategies whose newest
    Research Hub generation passed on both symbols (``passed_ranking``),
    ordered by the weaker symbol's development window Sharpe.

    Read-only. Server-paginated by strategy; one request returns every run
    and window of the page (no per-run requests). The Test-Robot queue is
    read best-effort: when it is unreadable the entries say so instead of
    claiming there is no Research Hub test.
    """
    if not 1 <= limit <= 100:
        raise HTTPException(
            status_code=400,
            detail="limit must be between 1 and 100",
        )
    if offset < 0:
        raise HTTPException(
            status_code=400,
            detail="offset must be zero or greater",
        )
    repository = _require_research_results_repository()
    try:
        queue_payload = _research_queue(get_settings()).load()
        jobs = queue_jobs(queue_payload)
    except Exception:
        queue_payload, jobs = None, None
    hub_batches = None
    if queue_payload is not None:
        try:
            hub_batches = [
                hub_batch_verdict(
                    batch_summary(entries),
                    **_lab_symbol_offers(queue_payload, entries),
                )
                for entries in batch_entries(queue_payload).values()
            ]
        except Exception:
            hub_batches = None
    ranking = None
    if passed:
        if hub_batches is None:
            # Without the queue nobody can say what passed: fail closed.
            raise HTTPException(status_code=503, detail="Research queue unavailable")
        ranking = passed_ranking(hub_batches)
    try:
        raw = await repository.get_strategy_lab_page(
            include_untested=include_untested,
            # "Klarar kraven" is short: read it whole, then sort and page here.
            limit=100 if passed else limit,
            offset=0 if passed else offset,
            archived=archived,
            without_strategy=without_strategy,
            candidate_ids=sorted(ranking) if passed else None,
        ) if not passed or ranking else {"identities": [], "total": 0}
    except ResearchResultsRepositoryError as exc:
        raise HTTPException(
            status_code=503,
            detail="Strategy Lab unavailable",
        ) from exc
    page = strategy_lab_page(
        raw, queue_jobs=jobs, limit=limit, offset=offset, hub_batches=hub_batches,
        queue_entries=(queue_payload or {}).get("entries") or [],
    )
    if ranking is not None:
        ordered = passed_order(page["strategies"], ranking)
        page.update(
            total=len(ordered),
            has_more=offset + limit < len(ordered),
            strategies=ordered[offset:offset + limit],
        )
    await _add_strategy_deletions(page["strategies"], queue_payload)
    await _add_futures_validations(page["strategies"])
    return page


async def _add_futures_validations(strategies: list[dict]) -> None:
    """OKX FUTURES research validations (migration 113) per candidate,
    newest first, labelled ``market = okx:FUTURES``. Research evidence only:
    they never change a strategy's status, origin or Challenger path. When
    the table cannot be read the field is ``None`` (unknown), never ``[]``."""
    ids = [s["candidate_id"] for s in strategies if s.get("candidate_id")]
    settings = get_settings()
    grouped: dict | None = {}
    if ids:
        if not settings.database_url:
            grouped = None
        else:
            from app.services.postgres_repositories import (
                PostgresFuturesResearchRepository,
            )

            try:
                grouped = await PostgresFuturesResearchRepository(
                    database_url=settings.database_url
                ).list_for_candidates(ids)
            except Exception:
                grouped = None
    for strategy in strategies:
        candidate_id = strategy.get("candidate_id")
        if not candidate_id:
            strategy["futures_validations"] = []
        elif grouped is None:
            strategy["futures_validations"] = None
        else:
            strategy["futures_validations"] = [
                {**row, "market": "okx:FUTURES",
                 "research_only": True}
                for row in grouped.get(str(candidate_id), [])
            ]


@protected_api.post("/research/strategies/{candidate_id}/archive")
async def research_strategy_archive(
    candidate_id: UUID,
    user=Depends(require_authenticated_user),
):
    """Strategy Lab "Arkivera": hide a strategy that does not work from the
    library; nothing is deleted and "Återställ" undoes it
    (app.services.strategy_archive). 409 with the reason when refused."""
    from app.services.strategy_archive import ArchiveRefused, PostgresStrategyArchive

    settings = get_settings()
    if not settings.database_url:
        raise HTTPException(status_code=503, detail="Archiving needs PostgreSQL")
    try:
        queue_payload = _research_queue(settings).load()
    except Exception:
        queue_payload = None
    if queue_payload is None:
        # Without the queue an active test cannot be ruled out: fail closed.
        raise HTTPException(status_code=503, detail="Research queue unavailable")
    from app.services.full_candidate_validation import KIND as FULL_VALIDATION_KIND

    active = _active_hub_candidates(queue_payload) or set()
    active |= {
        str(e.get("candidate_id")) for e in queue_payload.get("entries") or []
        if e.get("kind") == FULL_VALIDATION_KIND and e.get("status") in ("pending", "running")
    }
    try:
        return await PostgresStrategyArchive(database_url=settings.database_url).archive(
            candidate_id=candidate_id,
            actor=str(user.get("email") or user.get("id")),
            active_test_candidates=active,
        )
    except LookupError as exc:
        raise HTTPException(status_code=404, detail="Strategy not found") from exc
    except ArchiveRefused as exc:
        raise HTTPException(status_code=409, detail={"reason": exc.reason}) from exc


@protected_api.post("/research/strategies/{candidate_id}/unarchive")
async def research_strategy_unarchive(
    candidate_id: UUID,
    user=Depends(require_authenticated_user),
):
    """Strategy Lab "Återställ": back to the status it had before archiving."""
    from app.services.strategy_archive import ArchiveRefused, PostgresStrategyArchive

    settings = get_settings()
    if not settings.database_url:
        raise HTTPException(status_code=503, detail="Archiving needs PostgreSQL")
    try:
        return await PostgresStrategyArchive(database_url=settings.database_url).unarchive(
            candidate_id=candidate_id, actor=str(user.get("email") or user.get("id")),
        )
    except LookupError as exc:
        raise HTTPException(status_code=404, detail="Strategy not found") from exc
    except ArchiveRefused as exc:
        raise HTTPException(status_code=409, detail={"reason": exc.reason}) from exc


@protected_api.get("/research/strategy-ideas")
async def research_strategy_ideas(limit: int = 100, offset: int = 0):
    """Strategy Lab "Idéer från forskning": candidates never tested (mostly
    rules extracted from research sources), with their source and why they
    are not tested. Read-only; kept out of the strategy library so it only
    lists tested strategies."""
    if not 1 <= limit <= 200:
        raise HTTPException(status_code=400, detail="limit must be between 1 and 200")
    if offset < 0:
        raise HTTPException(status_code=400, detail="offset must be zero or greater")
    repository = _require_research_results_repository()
    try:
        raw = await repository.get_strategy_ideas(limit=limit, offset=offset)
    except ResearchResultsRepositoryError as exc:
        raise HTTPException(status_code=503, detail="Strategy ideas unavailable") from exc
    ideas = [
        {
            **idea,
            "id": str(idea["id"]),
            "candidate_id": str(idea["id"]),
            "source_id": str(idea["source_id"]) if idea.get("source_id") else None,
            "required_features": [
                str(f) for f in (idea.get("required_features") or []) if f
            ] if isinstance(idea.get("required_features"), list) else [],
        }
        for idea in raw["ideas"]
    ]
    try:
        queue_payload = _research_queue(get_settings()).load()
    except Exception:
        queue_payload = None
    await _add_strategy_deletions(ideas, queue_payload)
    return {
        "total": raw["total"],
        "limit": limit,
        "offset": offset,
        "has_more": offset + len(ideas) < raw["total"],
        "ideas": ideas,
    }


def _operator_deletion_repository(settings):
    return PostgresOperatorDeletionRepository(database_url=settings.database_url)


def _require_operator_deletions():
    settings = get_settings()
    if (
        settings.database_backend.strip().lower() != "postgres"
        or not settings.database_url
    ):
        raise HTTPException(status_code=503, detail="Deleting needs PostgreSQL")
    return settings, _operator_deletion_repository(settings)


def _active_hub_candidates(queue_payload) -> set[str] | None:
    if queue_payload is None:
        return None
    return active_hub_candidate_ids(queue_payload.get("entries") or [])


async def _add_strategy_deletions(strategies: list[dict], queue_payload) -> None:
    """docs/deletion.md: a library item is a candidate (``id`` = candidate
    id). A ``lineage:<lineage>`` item (experiments without a candidate:
    baselines and runs of earlier deleted candidates) is never deletable
    here (``has_dependent_tests``)."""
    ids = [s["candidate_id"] for s in strategies if s.get("candidate_id")]
    decisions: dict | None = {}
    if ids:
        settings = get_settings()
        try:
            decisions = await _operator_deletion_repository(settings).candidate_deletions(
                candidate_ids=ids,
                active_hub_candidates=_active_hub_candidates(queue_payload),
            )
        except Exception:
            decisions = None
    for strategy in strategies:
        candidate_id = strategy.get("candidate_id")
        if not candidate_id:
            strategy["deletion"] = deletion_decision(HAS_DEPENDENT_TESTS)
        elif decisions is None or candidate_id not in decisions:
            strategy["deletion"] = deletion_undecided()
        else:
            strategy["deletion"] = decisions[candidate_id]


@protected_api.post("/research/strategies/{strategy_id}/delete")
async def research_strategy_delete(
    strategy_id: str,
    user=Depends(require_authenticated_user),
):
    """Delete one Strategy Lab library strategy: the candidate and its
    research experiments (docs/deletion.md). Re-checked in the deleting
    transaction; 409 with the reason when it is protected."""
    if strategy_id.startswith("lineage:"):
        raise DeletionBlocked(
            HAS_DEPENDENT_TESTS,
            "Runs without a strategy (baselines) are not deleted here.",
        )
    try:
        candidate_id = UUID(strategy_id)
    except ValueError as exc:
        raise HTTPException(status_code=404, detail="Strategy not found") from exc
    settings, repository = _require_operator_deletions()
    try:
        queue_payload = _research_queue(settings).load()
    except Exception:
        queue_payload = None
    try:
        await repository.delete_strategy_candidate(
            candidate_id=candidate_id,
            deleted_by=UUID(str(user["id"])),
            active_hub_candidates=_active_hub_candidates(queue_payload),
        )
    except DeletionNotFound as exc:
        raise HTTPException(status_code=404, detail="Strategy not found") from exc
    except (DeletionBlocked, HTTPException):
        raise
    except Exception as exc:
        raise HTTPException(status_code=503, detail="Strategy delete unavailable") from exc
    return deleted_response(RESOURCE_STRATEGY_CANDIDATE, str(candidate_id))


# Research Hub → full candidate validation → Challenger (operator decisions
# 2026-10-24; app.services.full_candidate_validation). The API only queues a
# validation and calls the existing operator Challenger path; the Test-Robot
# runs the validation, and no gate is lowered.


def _challenger_approver(settings, user: dict) -> None:
    if not settings.challenger_approver_email_list:
        raise HTTPException(
            status_code=403,
            detail="No Challenger approver is configured (CHALLENGER_APPROVER_EMAILS)",
        )
    if not strategy_lab_approver_allowed(user, settings.challenger_approver_email_list):
        raise HTTPException(status_code=403, detail="Not allowed to promote strategies")


async def _strategy_candidate_row(settings, candidate_id: UUID) -> dict:
    from app.services.research_repository import PostgresResearchRepository

    if not settings.database_url:
        raise HTTPException(status_code=503, detail="Promotion needs PostgreSQL")
    row = await PostgresResearchRepository(
        database_url=settings.database_url
    ).get_strategy_candidate(candidate_id=candidate_id)
    if row is None:
        raise HTTPException(status_code=404, detail="Strategy not found")
    return row


def _promotion_fingerprint(row: dict) -> str:
    """What the operator saw: status and validation of the candidate."""
    payload = {
        "id": str(row["id"]),
        "status": row.get("status"),
        "updated_at": str(row.get("updated_at")),
        "validation_summary": row.get("validation_summary"),
    }
    return hashlib.sha256(
        json.dumps(payload, sort_keys=True, default=str).encode("utf-8")
    ).hexdigest()


@protected_api.post("/research/strategies/{candidate_id}/full-validation")
async def research_strategy_full_validation(
    candidate_id: UUID,
    user=Depends(require_authenticated_user),
):
    """"Kör full validering": queue one full candidate validation of a
    strategy whose newest Research Hub generation passed on BTC/USD and
    ETH/USD. Only queues; the Test-Robot runs it (409 with the reasons
    when it is not offered)."""
    from app.services.full_candidate_validation import (
        candidate_batches,
        full_validation_entry,
        full_validation_refusals,
    )
    from app.services.paper_activation import paper_runtime_compatibility
    from app.services.research_hub_queue import add_full_validation

    settings = get_settings()
    _challenger_approver(settings, user)
    row = await _strategy_candidate_row(settings, candidate_id)
    queue = _research_queue(settings)
    try:
        payload = queue.load()
        summaries = [batch_summary(entries) for entries in batch_entries(payload).values()]
    except (QueueError, OSError) as exc:
        raise HTTPException(status_code=503, detail="Research queue unavailable") from exc
    batches = candidate_batches(summaries, str(candidate_id))
    genome = row.get("genome") if isinstance(row.get("genome"), dict) else {}
    refusals = full_validation_refusals(
        candidate=row,
        batches=batches,
        entries=payload.get("entries") or [],
        paper_compatibility=paper_runtime_compatibility(
            genome=genome, strategy_type=str(row.get("strategy_type") or "")
        ) if genome else (False, ["no_genome_snapshot"]),
    )
    if refusals:
        raise HTTPException(status_code=409, detail={"refusals": refusals})
    entry = full_validation_entry(
        candidate_id=str(candidate_id),
        batches=batches,
        existing_ids={e["id"] for e in payload.get("entries") or []},
        start=settings.research_validation_start_date,
        end=settings.research_validation_end_date,
        requested_by=str(user.get("email") or user.get("id")),
        now=now_iso(),
    )
    try:
        added = add_full_validation(queue, entry)
    except HubQueueConflict as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc
    except (QueueError, OSError) as exc:
        raise HTTPException(status_code=503, detail="Research queue unavailable") from exc
    return {"entry": added, "queued_by": "next research orchestrator run"}


@protected_api.get("/research/strategies/{candidate_id}/challenger-preview")
async def research_strategy_challenger_preview(
    candidate_id: UUID,
    user=Depends(require_authenticated_user),
):
    """Read-only: whether the strategy may be promoted to Challenger now
    (``manual_promotion_refusals``), its validation context and the
    evidence fingerprint the promotion must repeat."""
    from app.services.operator_manual_challenger import (
        OperatorManualChallengerError,
        PostgresOperatorManualChallengerService,
    )

    settings = get_settings()
    row = await _strategy_candidate_row(settings, candidate_id)
    try:
        plan = await PostgresOperatorManualChallengerService(
            database_url=settings.database_url
        ).plan(candidate_id=candidate_id)
    except OperatorManualChallengerError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    summary = row.get("validation_summary") if isinstance(row.get("validation_summary"), dict) else {}
    return {
        **plan,
        "validation_context": summary.get("validation_context"),
        "evidence_fingerprint": _promotion_fingerprint(row),
        "can_promote": strategy_lab_approver_allowed(user, settings.challenger_approver_email_list),
    }


@protected_api.post("/research/strategies/{candidate_id}/promote-challenger")
async def research_strategy_promote_challenger(
    candidate_id: UUID,
    request: ChallengerPromotionRequest,
    user=Depends(require_authenticated_user),
):
    """"Befordra till Challenger": the existing operator path
    (``operator_manual_challenger``) for exactly the preview the operator
    approved (409 when the candidate changed or is refused)."""
    from app.services.operator_manual_challenger import (
        OperatorManualChallengerError,
        PostgresOperatorManualChallengerService,
    )

    settings = get_settings()
    _challenger_approver(settings, user)
    row = await _strategy_candidate_row(settings, candidate_id)
    if _promotion_fingerprint(row) != request.evidence_fingerprint:
        raise HTTPException(status_code=409, detail="The strategy changed since the preview")
    service = PostgresOperatorManualChallengerService(database_url=settings.database_url)
    plan = await service.plan(candidate_id=candidate_id)
    if not plan["allowed"]:
        raise HTTPException(status_code=409, detail={"refusals": plan["refusals"]})
    try:
        result = await service.promote(
            candidate_id=candidate_id,
            operator_id=str(user.get("email") or user.get("id")),
            motivation=request.motivation,
            operator_approved=True,
        )
    except OperatorManualChallengerError as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc
    return {"promoted": True, "result": result}


@protected_api.post("/research/explain")
async def research_explain(request: ResearchExplainRequest):
    """Research Hub: explain one strategy test in plain Swedish with AI.

    Operator-triggered, one research_explain (DeepSeek Flash) call, budget
    guarded and recorded in ai_usage. An experiment's answer is stored per
    experiment version and prompt version and served from there next time.
    No authority over candidates, strategies, PAPER or LIVE.
    """

    if request.experiment_id is None and request.summary is None:
        raise HTTPException(
            status_code=422,
            detail="experiment_id or summary is required",
        )
    settings = get_settings()
    if not settings.research_explain_ai_enabled:
        raise HTTPException(
            status_code=409,
            detail="RESEARCH_EXPLAIN_AI_ENABLED is false",
        )
    hub = None
    experiment_version = None
    if request.experiment_id is not None:
        repository = _require_research_results_repository()
        hub = _research_hub_repository(settings)
        try:
            experiment = await repository.get_experiment(
                experiment_id=request.experiment_id
            )
            if experiment is None:
                raise HTTPException(
                    status_code=404,
                    detail="Research experiment not found",
                )
            experiment_version = str(experiment.get("updated_at") or "")
            stored = await hub.get_explanation(
                experiment_id=request.experiment_id,
                experiment_version=experiment_version,
                prompt_version=EXPLAIN_PROMPT_VERSION,
            )
            if stored is not None:
                return {
                    "experiment_id": str(request.experiment_id),
                    **explanation_response(stored, cached=True),
                }
            windows = await repository.get_experiment_windows(
                experiment_id=request.experiment_id
            )
        except HTTPException:
            raise
        except (ResearchResultsRepositoryError, ResearchHubRepositoryError) as exc:
            raise HTTPException(
                status_code=503,
                detail="Research experiment unavailable",
            ) from exc
        payload = experiment_payload(dict(experiment), [dict(w) for w in windows])
    else:
        try:
            payload = summary_payload(request.summary or {})
        except ResearchExplainError as exc:
            raise HTTPException(status_code=413, detail=str(exc)) from exc
    try:
        explained = await explain_research_result(
            payload=payload,
            providers=_research_explain_ai_client(settings),
            database_url=(
                settings.database_url
                if settings.database_backend.strip().lower() == "postgres"
                else None
            ),
        )
    except AIBudgetBlockedError as exc:
        raise HTTPException(status_code=429, detail=f"AI budget blocked: {exc}") from exc
    except (ProviderCallError, ResearchExplainError) as exc:
        raise HTTPException(status_code=502, detail=f"AI explanation failed: {exc}") from exc
    if hub is None:
        return {
            "experiment_id": None,
            **explanation_response(
                {**explained, "created_at": utc_now()}, cached=False
            ),
        }
    try:
        row = await hub.save_explanation(
            experiment_id=request.experiment_id,
            experiment_version=experiment_version,
            prompt_version=EXPLAIN_PROMPT_VERSION,
            **explained,
        )
    except ResearchHubRepositoryError as exc:
        raise HTTPException(
            status_code=503,
            detail="Research explanation could not be stored",
        ) from exc
    return {
        "experiment_id": str(request.experiment_id),
        **explanation_response(row, cached=False),
    }


@protected_api.get("/research/hub/cards")
async def research_hub_cards():
    """The research tests the operator added to the Research Hub."""
    _require_research_results_repository()
    hub = _research_hub_repository(get_settings())
    try:
        rows = await hub.list_cards()
    except ResearchHubRepositoryError as exc:
        raise HTTPException(
            status_code=503, detail="Research Hub unavailable"
        ) from exc
    return {"cards": [research_hub_card(row) for row in rows]}


@protected_api.post("/research/hub/cards")
async def research_hub_add_card(
    request: ResearchHubCardRequest,
    user: dict = Depends(require_authenticated_user),
):
    """Add one existing research experiment as a card (idempotent)."""
    _require_research_results_repository()
    hub = _research_hub_repository(get_settings())
    try:
        added = await hub.add_card(
            experiment_id=request.experiment_id,
            added_by=str(user.get("id")) if user.get("id") else None,
        )
    except ResearchHubExperimentNotFound as exc:
        raise HTTPException(
            status_code=404, detail="Research experiment not found"
        ) from exc
    except ResearchHubRepositoryError as exc:
        raise HTTPException(
            status_code=503, detail="Research Hub unavailable"
        ) from exc
    return {"experiment_id": str(request.experiment_id), "added": added}


@protected_api.delete("/research/hub/cards/{experiment_id}")
async def research_hub_remove_card(experiment_id: UUID):
    """Remove a card; the experiment and its stored explanations stay."""
    _require_research_results_repository()
    hub = _research_hub_repository(get_settings())
    try:
        removed = await hub.remove_card(experiment_id=experiment_id)
    except ResearchHubRepositoryError as exc:
        raise HTTPException(
            status_code=503, detail="Research Hub unavailable"
        ) from exc
    return {"experiment_id": str(experiment_id), "removed": removed}


def _research_hub_repository(settings):
    return PostgresResearchHubRepository(database_url=settings.database_url)


@protected_api.post("/research/proposals/{proposal_id}/approve")
async def research_proposal_approve(
    proposal_id: UUID,
    user: dict = Depends(require_authenticated_user),
):
    """Approve one Test-Robot AI proposal ("Godkänn förslag och kör igen").

    A Research Validation v2 batch proposal starts the next generation: a
    derived, frozen version on the development blocks (refused with 409
    while the batch is unfinished, another generation of the lineage still
    waits or runs, or the same version was already tested). For a profile test the rerun (the approved change on the profile's next
    test step) is appended to the queue at once and the nightly robot runs
    it; on the last step there is nothing to rerun (409). A free-form
    operator entry, or a queue the API could not write, is queued by the
    next robot run instead. Nothing runs from the API, and nothing changes a
    frozen spec, PAPER or LIVE.
    """
    _require_research_results_repository()
    settings = get_settings()
    repository = _research_proposal_repository(settings)
    queue = _research_queue(settings)
    try:
        existing = await repository.get(proposal_id=proposal_id)
    except Exception as exc:
        raise HTTPException(
            status_code=503, detail="Research proposals unavailable"
        ) from exc
    if existing is None:
        raise HTTPException(status_code=404, detail="Proposal not found")
    if existing["status"] != "proposed":
        raise HTTPException(
            status_code=409,
            detail=f"Proposal is {existing['status']}, not proposed",
        )
    try:
        payload = queue.load()
        parent = parent_entry(queue, str(existing.get("queue_entry_id") or ""))
        check_rerun_possible(parent, payload, existing)
    except HubQueueConflict as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc
    except (QueueError, OSError):
        # Unreadable queue: approve anyway, the nightly run queues it.
        parent = None
    try:
        approved = await repository.approve(
            proposal_id=proposal_id,
            approved_by=str(user.get("id")) if user.get("id") else None,
        )
    except Exception as exc:
        raise HTTPException(
            status_code=503, detail="Research proposals unavailable"
        ) from exc
    if approved is None:
        raise HTTPException(status_code=409, detail="Proposal is no longer proposed")
    response = {
        "id": str(approved["id"]),
        "status": approved["status"],
        "approved_at": approved["approved_at"].isoformat(),
        "rerun_entry_id": None,
        "queued_by": "next research orchestrator run (nightly)",
    }
    if parent is None or not parent.get("profile"):
        return response
    try:
        entry_id = queue_approved_rerun(queue, approved)
        await repository.mark_queued(proposal_id=proposal_id, rerun_entry_id=entry_id)
    except (QueueError, ResearchProfileError, HubQueueConflict, OSError) as exc:
        # Approved stays approved; the nightly run queues it instead.
        return {**response, "queue_error": str(exc)[:300]}
    return {
        **response,
        "status": "queued",
        "rerun_entry_id": entry_id,
        "queued_by": "research hub (runs in the next nightly robot run)",
    }


@protected_api.post("/research/proposals/{proposal_id}/decline")
async def research_proposal_decline(
    proposal_id: UUID,
    user: dict = Depends(require_authenticated_user),
):
    """Decline one Test-Robot AI proposal: it stays stored as declined and
    nothing is queued. The same version is never offered again."""
    _require_research_results_repository()
    repository = _research_proposal_repository(get_settings())
    try:
        declined = await repository.decline(
            proposal_id=proposal_id,
            declined_by=str(user.get("id")) if user.get("id") else None,
        )
        existing = None if declined else await repository.get(proposal_id=proposal_id)
    except Exception as exc:
        raise HTTPException(
            status_code=503, detail="Research proposals unavailable"
        ) from exc
    if declined is None:
        if existing is None:
            raise HTTPException(status_code=404, detail="Proposal not found")
        raise HTTPException(
            status_code=409, detail=f"Proposal is {existing['status']}, not proposed"
        )
    return {"id": str(declined["id"]), "status": declined["status"]}


def _research_queue(settings):
    return ResearchQueue(settings.research_orchestrator_queue_path)


async def _strategy_lab_profiles(settings) -> dict | None:
    """Built Strategy Lab strategies as Research Hub profiles; None when
    the database cannot be read (the fixed profiles still work)."""
    if not settings.database_url:
        return None
    try:
        rows = await _strategy_lab_repository(settings).list(
            statuses=["ready_for_test"], limit=200
        )
    except Exception:
        return None
    archived: set[str] = set()
    if settings.database_backend.strip().lower() == "postgres":
        from app.services.strategy_archive import PostgresStrategyArchive

        ids = sorted({
            str(c.get("candidate_id"))
            for row in rows for c in (row.get("build") or {}).get("candidates") or []
            if c.get("candidate_id")
        })
        try:
            archived = await PostgresStrategyArchive(
                database_url=settings.database_url
            ).hidden_ids(ids)
        except Exception:
            archived = set()  # unknown: show them, as before
    return lab_profiles_from(rows, archived=archived)


@protected_api.get("/research/profiles")
async def research_profiles():
    """The research test profiles: strategy, timeframe and test steps are
    owned by the backend; the Research Hub only picks profile and symbol.
    Every built Strategy Lab strategy is a profile too (no hand-written
    profile per strategy)."""
    lab = await _strategy_lab_profiles(get_settings())
    return {
        "version": PROFILES_VERSION,
        "profiles": describe_profiles(lab),
        "strategy_lab_available": lab is not None,
    }


@protected_api.get("/research/queue")
async def research_queue_jobs():
    """The Test-Robot queue as Research Hub job cards (newest first)."""
    settings = get_settings()
    try:
        payload = _research_queue(settings).load()
    except (QueueError, OSError) as exc:
        raise HTTPException(
            status_code=503, detail="Research queue unavailable"
        ) from exc
    entries = payload.get("entries") or []
    proposals: dict = {}
    names: dict = {}
    if settings.database_url:
        try:
            proposals = await _research_proposal_repository(settings).for_entries(
                entry_ids=[e["id"] for e in entries]
            )
        except Exception:
            proposals = {}
        try:
            names = await _research_hub_repository(settings).strategy_names(
                candidate_ids=[
                    str(
                        (e.get("result") or {}).get("candidate_id")
                        or e.get("candidate_id")
                        or ""
                    )
                    for e in entries
                ]
            )
        except Exception:
            names = {}
    provenance, chains = await _lab_evidence_context(settings)
    protections = None
    if settings.database_url:
        try:
            protections = await _operator_deletion_repository(settings).candidate_protections(
                candidate_ids=[c for e in entries for c in hub_entry_candidate_ids(e)]
            )
            # A candidate that no longer exists protects nothing.
            for e in entries:
                for c in hub_entry_candidate_ids(e):
                    protections.setdefault(c, None)
        except Exception:
            protections = None
    jobs = queue_jobs(
        payload, proposals=proposals, names=names, provenance=provenance,
        chains=chains, protections=protections,
    )
    batch_proposals: dict = {}
    batch_ids = sorted({e["batch_id"] for e in entries if e.get("batch_id")})
    if settings.database_url and batch_ids:
        try:
            batch_proposals = await _research_proposal_repository(settings).for_batches(
                batch_ids=batch_ids
            )
        except Exception:
            batch_proposals = {}
    try:
        batches = queue_batches(payload, jobs=jobs, proposals=batch_proposals, settings=settings)
    except Exception:
        # A malformed batch never hides the job cards.
        batches = []
    for batch in batches:
        name = names.get(str(batch.get("candidate_id") or "")) or {}
        batch["strategy_full_name"] = name.get("full_name")
        batch["strategy_number"] = name.get("strategy_number")
        batch["strategy_status"] = name.get("status")
    return {"jobs": jobs, "batches": batches}


async def _lab_evidence_context(settings, rows=None):
    """Strategy Lab provenance and chains for the evidence status of every
    test (research_evidence_status). Empty when the database is down: every
    holdout result is then HOLDOUT_INDEPENDENCE_UNVERIFIED."""
    from app.services.research_evidence_status import lab_chains, lab_provenance

    if not settings.database_url:
        return {}, {}
    try:
        repository = _strategy_lab_repository(settings)
        rows = rows if rows is not None else await repository.list(limit=500)
        runs = await repository.runs_by_ids(
            run_ids=[r.get("discovery_run_id") for r in rows]
        )
    except Exception:
        return {}, {}
    provenance = {
        str(r["id"]): lab_provenance(r, runs.get(str(r.get("discovery_run_id") or "")))
        for r in rows
    }
    return provenance, lab_chains(rows)


@protected_api.post("/research/queue")
async def research_queue_add(request: ResearchQueueAddRequest):
    """"Starta test": append a validation batch of a profile for BTC/USD and
    ETH/USD (or the one ``symbol`` an older client sends)
    (Research Validation v2: every block, the holdout last unless the
    strategy chain already looked at it). Only queue entries are written;
    the nightly Test-Robot runs them block by block."""
    settings = get_settings()
    lab = None
    if is_lab_profile(request.profile):
        lab = await _strategy_lab_profiles(settings)
        if lab is None:
            raise HTTPException(status_code=503, detail="Strategy Lab unavailable")
    _, chains = await _lab_evidence_context(settings)
    try:
        if request.symbol is None:
            # BTC/USD and ETH/USD together, one test (operator decision).
            result = add_profile_tests(
                _research_queue(settings),
                profile=request.profile,
                lab_profiles=lab,
                chains=chains,
            )
        else:
            one = add_profile_test(
                _research_queue(settings),
                profile=request.profile,
                symbol=request.symbol,
                lab_profiles=lab,
                chains=chains,
            )
            result = {"entries": [one], "skipped": [], "missing_symbols": []}
    except HubQueueConflict as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc
    except ResearchProfileError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    except (QueueError, OSError) as exc:
        raise HTTPException(
            status_code=503, detail="Research queue unavailable"
        ) from exc
    return {
        "entry": result["entries"][0],
        "entries": result["entries"],
        "skipped": result["skipped"],
        "missing_symbols": result["missing_symbols"],
        "queued_by": "next research orchestrator run (nightly)",
    }


@protected_api.post("/research/queue/batches/{batch_id}/test-on-symbol")
async def research_queue_variant_symbol(
    batch_id: str,
    request: ResearchQueueVariantSymbolRequest,
    user=Depends(require_authenticated_user),
):
    """Research Hub "Testa på <symbol>": queue an approved variant
    (generation 1+) on another standard symbol, as a child of that symbol's
    original test, on the development blocks only, so the same derived
    candidate can pass on BTC/USD and ETH/USD. Only queue entries are
    written; the Test-Robot runs them. 409 with the reason when it is not
    possible (not a variant, already tested there, the original not tested
    there yet, or another test of it waits or runs)."""
    settings = get_settings()
    try:
        entry = add_variant_symbol_test(
            _research_queue(settings), batch_id=batch_id, symbol=request.symbol
        )
    except HubQueueConflict as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc
    except ResearchProfileError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    except (QueueError, OSError) as exc:
        raise HTTPException(status_code=503, detail="Research queue unavailable") from exc
    return {"entry": entry, "queued_by": "next research orchestrator run (nightly)"}


@protected_api.post("/research/queue/lineages/{lineage_root}/archive")
async def research_queue_lineage_archive(
    lineage_root: str,
    user=Depends(require_authenticated_user),
):
    """Research Hub "Arkivera": hide one test card (a lineage's batches);
    nothing is deleted and "Återställ" undoes it. 409 while a block waits or
    runs."""
    return _lineage_archive(lineage_root, archive=True, user=user)


@protected_api.post("/research/queue/lineages/{lineage_root}/unarchive")
async def research_queue_lineage_unarchive(
    lineage_root: str,
    user=Depends(require_authenticated_user),
):
    """Research Hub "Återställ": show an archived test card again."""
    return _lineage_archive(lineage_root, archive=False, user=user)


@protected_api.post("/research/queue/{entry_id}/archive")
async def research_queue_chain_archive(
    entry_id: str,
    user=Depends(require_authenticated_user),
):
    """Research Hub "Arkivera" on an older test card (a chain of step
    jobs); nothing is deleted. 409 while a step waits or runs."""
    return _chain_archive(entry_id, archive=True, user=user)


@protected_api.post("/research/queue/{entry_id}/unarchive")
async def research_queue_chain_unarchive(
    entry_id: str,
    user=Depends(require_authenticated_user),
):
    return _chain_archive(entry_id, archive=False, user=user)


def _chain_archive(entry_id: str, *, archive: bool, user: dict):
    from app.services.research_hub_queue import archive_chain

    settings = get_settings()
    try:
        return archive_chain(
            _research_queue(settings), entry_id, archive=archive,
            actor=str(user.get("email") or user.get("id")),
        )
    except QueueEntryNotFound as exc:
        raise HTTPException(status_code=404, detail="Test not found") from exc
    except HubQueueConflict as exc:
        raise HTTPException(status_code=409, detail={"reason": str(exc).split(":")[0]}) from exc
    except (QueueError, OSError) as exc:
        raise HTTPException(status_code=503, detail="Research queue unavailable") from exc


def _lineage_archive(lineage_root: str, *, archive: bool, user: dict):
    from app.services.research_hub_queue import archive_lineage

    settings = get_settings()
    try:
        return archive_lineage(
            _research_queue(settings), lineage_root, archive=archive,
            actor=str(user.get("email") or user.get("id")),
        )
    except QueueEntryNotFound as exc:
        raise HTTPException(status_code=404, detail="Test not found") from exc
    except HubQueueConflict as exc:
        raise HTTPException(status_code=409, detail={"reason": str(exc).split(":")[0]}) from exc
    except (QueueError, OSError) as exc:
        raise HTTPException(status_code=503, detail="Research queue unavailable") from exc


def _queue_job_change(change, entry_id: str):
    settings = get_settings()
    try:
        return change(_research_queue(settings), entry_id)
    except QueueEntryNotFound as exc:
        raise HTTPException(status_code=404, detail="Queue job not found") from exc
    except HubQueueConflict as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc
    except (QueueError, OSError) as exc:
        raise HTTPException(
            status_code=503, detail="Research queue unavailable"
        ) from exc


@protected_api.post("/research/queue/{entry_id}/reset")
async def research_queue_reset(entry_id: str):
    """"Kör igen": a failed or skipped_insufficient_data job back to
    pending; the nightly robot runs it. Nothing runs from the API."""
    entry = _queue_job_change(reset_job, entry_id)
    return {"entry": entry, "queued_by": "next research orchestrator run (nightly)"}


@protected_api.post("/research/queue/{entry_id}/run-now")
async def research_queue_run_now(entry_id: str):
    """"Kör nu": mark a pending job and write the run-now request file. The
    API runs nothing; the systemd path unit starts the Test-Robot for the
    requested jobs (tradingcenter-research-orchestrator-now.service)."""
    entry = _queue_job_change(request_run_now, entry_id)
    return {"entry": entry, "queued_by": "research orchestrator run-now request"}


@protected_api.post("/research/queue/{entry_id}/next-step")
async def research_queue_next_step(entry_id: str):
    """"Testa nästa period": a finished Strategy Lab test's unchanged frozen
    spec on the next test step (the last step is its holdout). Only a queue
    entry is written; the nightly robot or "Kör nu" runs it."""
    entry = _queue_job_change(add_next_step, entry_id)
    return {"entry": entry, "queued_by": "next research orchestrator run (nightly)"}


@protected_api.delete("/research/queue/{entry_id}")
async def research_queue_remove(entry_id: str):
    """"Ta bort": remove a pending, failed or skipped_insufficient_data job.
    Running, completed and rejected jobs stay as the test record."""
    removed = _queue_job_change(remove_job, entry_id)
    return {"removed": removed["id"], "status": removed["status"]}


@protected_api.post("/research/queue/{entry_id}/delete")
async def research_queue_delete(
    entry_id: str,
    user=Depends(require_authenticated_user),
):
    """Operator deletion of one Research Hub test (docs/deletion.md):
    pending, failed and skipped_insufficient_data as "Ta bort", and a
    completed or rejected test when no later step depends on it and its
    candidate is not protected. Only the queue entry goes; no candidate or
    experiment row is deleted. Re-checked under the queue lock with the
    candidates locked in the audit transaction."""
    settings, repository = _require_operator_deletions()
    queue = _research_queue(settings)
    try:
        payload = queue.load()
    except (QueueError, OSError) as exc:
        raise HTTPException(status_code=503, detail="Research queue unavailable") from exc
    entry = next((e for e in payload.get("entries") or [] if e["id"] == entry_id), None)
    if entry is None:
        raise HTTPException(status_code=404, detail="Queue job not found")
    try:
        group = batch_of(payload, entry) if entry.get("batch_id") else [entry]
        await repository.delete_hub_test(
            entry_id=entry_id,
            candidate_ids=sorted({c for e in group for c in hub_entry_candidate_ids(e)}),
            deleted_by=UUID(str(user["id"])),
            remove=lambda protections: delete_hub_test_entry(queue, entry_id, protections),
        )
    except QueueEntryNotFound as exc:
        raise HTTPException(status_code=404, detail="Queue job not found") from exc
    except (DeletionBlocked, HTTPException):
        raise
    except (QueueError, OSError) as exc:
        raise HTTPException(status_code=503, detail="Research queue unavailable") from exc
    except Exception as exc:
        raise HTTPException(status_code=503, detail="Research Hub delete unavailable") from exc
    return deleted_response(RESOURCE_RESEARCH_HUB_TEST, entry_id)


def _strategy_lab_repository(settings):
    return PostgresStrategyLabRepository(database_url=settings.database_url)


def _strategy_lab_required():
    settings = get_settings()
    if settings.database_backend != "postgres" or not settings.database_url:
        raise HTTPException(status_code=503, detail="Strategy Lab needs PostgreSQL")
    return settings


def _strategy_lab_approver(settings, user: dict) -> None:
    """Decisions are the operator's: only STRATEGY_LAB_APPROVER_EMAILS."""
    if not settings.strategy_lab_approver_email_list:
        raise HTTPException(
            status_code=403,
            detail="No Strategy Lab approver is configured (STRATEGY_LAB_APPROVER_EMAILS)",
        )
    if not strategy_lab_approver_allowed(user, settings.strategy_lab_approver_email_list):
        raise HTTPException(status_code=403, detail="Not allowed to decide Strategy Lab proposals")


def _strategy_lab_builder(settings):
    from app.services.research_repository import PostgresResearchRepository

    candidates = PostgresStrategyCandidateRepository(database_url=settings.database_url)

    async def data_check(symbols, timeframes):
        from app.services.strategy_lab_discovery import testable_symbols_by_timeframe

        return await testable_symbols_by_timeframe(
            database_url=settings.database_url,
            exchange=settings.market_data_provider.lower(),
            symbols=symbols,
            timeframes=timeframes,
        )

    return {
        "candidate_repository": candidates,
        "capability_center": CapabilityCenterBridge(
            research_repository=PostgresResearchRepository(database_url=settings.database_url),
            candidate_repository=candidates,
            settings=settings,
        ),
        "data_check": data_check,
    }


def _strategy_lab_run_view(row: dict) -> dict:
    return {
        "id": str(row["id"]),
        "status": row["status"],
        "trigger": row["trigger"],
        "skip_reason": row.get("skip_reason"),
        "budget_stopped": str(row.get("skip_reason") or "").startswith("strategy_lab_budget"),
        "error": row.get("error"),
        "ai_calls": row.get("ai_calls"),
        "model": row.get("model"),
        "estimated_cost_usd": str(row.get("estimated_cost_usd") or 0),
        "proposals_created": row.get("proposals_created"),
        "duplicates": row.get("duplicates"),
        "invalid": row.get("invalid"),
        "rejected_items": row.get("rejected_items") or [],
        "abstain_reason": row.get("abstain_reason"),
        "lessons": row.get("lessons") or [],
        "evidence_summary": row.get("evidence_summary") or {},
        "started_at": row["started_at"].isoformat() if row.get("started_at") else None,
        "finished_at": row["finished_at"].isoformat() if row.get("finished_at") else None,
    }


@protected_api.get("/strategy-lab/proposals")
async def strategy_lab_proposals(
    user: dict = Depends(require_authenticated_user),
):
    """Strategy Lab: AI proposals by status, their builds and their Research
    Hub tests, plus the discovery state (flag, last runs, cost today).
    Read-only."""
    settings = _strategy_lab_required()
    repository = _strategy_lab_repository(settings)
    try:
        rows = await repository.list(limit=200)
        runs = await repository.last_runs(limit=5)
        cost_today = await repository.ai_cost_today(purpose_prefix="strategy_lab:")
        budget_used = await repository.ai_budget_used_today(purpose_prefix="strategy_lab:")
    except Exception as exc:
        raise HTTPException(status_code=503, detail="Strategy Lab unavailable") from exc
    provenance, chains = await _lab_evidence_context(settings, rows)
    try:
        queue_payload = _research_queue(settings).load()
        jobs = queue_jobs(queue_payload, provenance=provenance, chains=chains)
    except Exception:
        queue_payload, jobs = None, None
    # CVaR, liquidity stress and regime analysis per validation batch, shown
    # once the batch's planned blocks are finished (development blocks only).
    lab_analyses: dict = {}
    if queue_payload is not None:
        try:
            for item in batch_analysis_views(queue_payload, settings=settings, lab_only=True):
                item.pop("added_order", None)
                lab_analyses.setdefault(str(item.get("strategy_lab_proposal_id")), []).append(item)
        except Exception:
            lab_analyses = {}
    try:
        learned = await repository.learnings(limit=2000)
    except Exception:
        learned = []
    latest_learning: dict = {}
    for row in sorted(learned, key=lambda r: r["created_at"]):
        latest_learning[row["queue_entry_id"]] = strategy_lab_learning_view(row)
    tests = lab_test_results(
        jobs or [],
        min_trades=settings.research_challenger_min_trades,
        solid_trades=settings.research_challenger_symbol_min_trades,
        learnings=latest_learning,
    )
    can_decide = strategy_lab_approver_allowed(user, settings.strategy_lab_approver_email_list)
    proposals = []
    for row in rows:
        view = strategy_lab_proposal_view(row, can_decide=can_decide)
        view["tests"] = tests.get(view["id"], {"tests": [], "finished": 0, "positive": 0})
        view["tests"]["validation_analyses"] = sorted(
            lab_analyses.get(view["id"], []),
            key=lambda item: (item["generation"], item["batch_id"]),
        )
        proposals.append(view)
    completed = next((r for r in runs if r["status"] == "completed"), None)
    return {
        "proposals": proposals,
        "research_hub_available": jobs is not None,
        "can_decide": can_decide,
        "approvers_configured": bool(settings.strategy_lab_approver_email_list),
        "discovery": {
            "enabled": settings.strategy_lab_discovery_enabled,
            "interval_hours": settings.strategy_lab_discovery_interval_hours,
            "max_proposals_per_run": settings.strategy_lab_max_proposals_per_run,
            "max_open_proposals": settings.strategy_lab_max_open_proposals,
            "daily_cost_limit_usd": str(settings.strategy_lab_daily_cost_limit_usd),
            "cost_today_usd": str(cost_today),
            # Recorded cost plus open and unsettled call reservations: what
            # the next call's reservation is checked against.
            "budget_used_today_usd": str(budget_used),
            "runs": [_strategy_lab_run_view(r) for r in runs],
            "lessons": (completed or {}).get("lessons") or [],
            "knowledge_sources_allowed": bool(settings.strategy_lab_knowledge_owner_id_list),
        },
        "autopilot": {
            "enabled": settings.strategy_lab_autopilot_enabled,
            "max_builds_per_run": settings.strategy_lab_autopilot_max_builds_per_run,
            "max_pending_tests": settings.strategy_lab_autopilot_max_pending_tests,
            "max_retries": settings.strategy_lab_autopilot_max_retries,
        },
    }


@protected_api.get("/strategy-lab/proposals/{proposal_id}")
async def strategy_lab_proposal_detail(
    proposal_id: UUID,
    user: dict = Depends(require_authenticated_user),
):
    """One proposal with its audit trail (every decision and build step)."""
    settings = _strategy_lab_required()
    repository = _strategy_lab_repository(settings)
    try:
        row = await repository.get(proposal_id=proposal_id)
        events = await repository.events(proposal_id=proposal_id) if row else []
    except Exception as exc:
        raise HTTPException(status_code=503, detail="Strategy Lab unavailable") from exc
    if row is None:
        raise HTTPException(status_code=404, detail="Proposal not found")
    can_decide = strategy_lab_approver_allowed(user, settings.strategy_lab_approver_email_list)
    return {
        **strategy_lab_proposal_view(row, can_decide=can_decide),
        "events": [
            {
                "event_type": e["event_type"],
                "from_status": e["from_status"],
                "to_status": e["to_status"],
                "actor": e["actor"],
                "detail": e["detail"],
                "created_at": e["created_at"].isoformat(),
            }
            for e in events
        ],
    }


async def _strategy_lab_decision(proposal_id: UUID, user: dict, action):
    settings = _strategy_lab_required()
    _strategy_lab_approver(settings, user)
    repository = _strategy_lab_repository(settings)
    try:
        row = await action(settings, repository)
    except StrategyLabConflict as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc
    except StrategyLabError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    except HTTPException:
        raise
    except Exception as exc:
        raise HTTPException(status_code=503, detail="Strategy Lab unavailable") from exc
    return strategy_lab_proposal_view(row, can_decide=True)


@protected_api.post("/strategy-lab/proposals/{proposal_id}/approve")
async def strategy_lab_approve(
    proposal_id: UUID,
    user: dict = Depends(require_authenticated_user),
):
    """"Approve & Build": record the operator's approval once, then build
    frozen research candidates with the existing rules engine and register
    them for the Research Hub. Starts no test, deploys nothing, no PAPER or
    LIVE authority. A repeated click returns the proposal unchanged."""

    async def action(settings, repository):
        builder = _strategy_lab_builder(settings)
        return await approve_and_build(
            repository=repository,
            proposal_id=proposal_id,
            user=user,
            **builder,
        )

    return await _strategy_lab_decision(proposal_id, user, action)


@protected_api.post("/strategy-lab/proposals/{proposal_id}/reject")
async def strategy_lab_reject_proposal(
    proposal_id: UUID,
    request: StrategyLabRejectRequest,
    user: dict = Depends(require_authenticated_user),
):
    """"Reject": the proposal stays as the record of the idea."""

    async def action(settings, repository):
        return await strategy_lab_reject(
            repository=repository, proposal_id=proposal_id, user=user, reason=request.reason,
        )

    return await _strategy_lab_decision(proposal_id, user, action)


@protected_api.post("/strategy-lab/proposals/{proposal_id}/retry-build")
async def strategy_lab_retry_build(
    proposal_id: UUID,
    user: dict = Depends(require_authenticated_user),
):
    """Build again after a failure or after the missing capability shipped."""

    async def action(settings, repository):
        current = await repository.get(proposal_id=proposal_id)
        if current is None:
            raise StrategyLabError("proposal not found")
        if current["status"] not in ("build_failed", "needs_capability", "code_work_approved"):
            raise StrategyLabConflict(f"proposal is {current['status']}; nothing to rebuild")
        return await strategy_lab_build_proposal(
            repository=repository,
            proposal_id=proposal_id,
            actor="operator",
            **_strategy_lab_builder(settings),
        )

    return await _strategy_lab_decision(proposal_id, user, action)


@protected_api.post("/strategy-lab/proposals/{proposal_id}/approve-code-work")
async def strategy_lab_code_work(
    proposal_id: UUID,
    user: dict = Depends(require_authenticated_user),
):
    """Record the operator's approval to build the missing capability. No
    code is written, merged or deployed by this: the stored prompt goes to
    Claude Code by hand."""

    async def action(settings, repository):
        return await strategy_lab_approve_code_work(
            repository=repository, proposal_id=proposal_id, user=user,
        )

    return await _strategy_lab_decision(proposal_id, user, action)


def _research_proposal_repository(settings):
    return PostgresResearchProposalRepository(database_url=settings.database_url)


def _research_explain_ai_client(settings):
    return AIProviderClient(settings)


def _require_research_repository():
    settings = get_settings()
    if not settings.research_learning_enabled:
        raise HTTPException(
            status_code=409,
            detail="Research Learning is not enabled",
        )
    if not settings.database_url:
        raise HTTPException(
            status_code=503,
            detail="Research database is unavailable",
        )
    return (
        settings,
        PostgresResearchRepository(
            database_url=settings.database_url
        ),
    )


_CAPABILITY_ISSUE_ID = re.compile(r"^issue:[0-9a-f]{16}$")


def _capability_repair_repository(settings):
    return PostgresCapabilityRepairRepository(database_url=settings.database_url)


def _capability_repair_settings(settings) -> dict:
    return {
        "analysis_enabled": bool(settings.capability_diagnosis_ai_enabled),
        "agent_enabled": repair_agent_enabled(settings),
        "budget_usd": float(settings.capability_repair_budget_usd),
        "max_analyses_per_issue_per_day": int(
            settings.capability_diagnosis_max_calls_per_issue_per_day
        ),
    }


async def _capability_issues(user, settings, *, limit: int = 200):
    """The current Capability Center issues of the user, with the stored
    analyses and repair jobs attached. ``repair_available`` is false when
    migration 094 is not applied (the diagnosis still works)."""
    repository = PostgresResearchRepository(database_url=settings.database_url)
    try:
        rows = await repository.list_capability_dashboard_rows(
            owner_user_id=UUID(str(user["id"])),
            limit=limit,
        )
    except ResearchRepositoryError as exc:
        raise HTTPException(
            status_code=503,
            detail="Capability status unavailable",
        ) from exc
    issues = build_capability_dashboard_notices(
        rows,
        max_reextraction_attempts=settings.research_max_reextraction_attempts,
    )
    repair = _capability_repair_settings(settings)
    analyses: dict = {}
    jobs: dict = {}
    repair_available = True
    try:
        store = _capability_repair_repository(settings)
        analyses = await store.latest_analyses(
            evidence_fingerprints=sorted(
                {issue["evidence_fingerprint"] for issue in issues}
            ),
            prompt_version=CAPABILITY_ANALYSIS_PROMPT_VERSION,
        )
        jobs = await store.latest_jobs(
            issue_ids=[issue["id"] for issue in issues]
        )
    except Exception:
        repair_available = False
    attach_repair_state(
        issues,
        analyses=analyses,
        jobs=jobs,
        agent_enabled=repair["agent_enabled"] and repair_available,
        budget_usd=repair["budget_usd"],
    )
    return issues, {**repair, "available": repair_available}


async def _capability_issue(issue_id: str, user, settings):
    if not _CAPABILITY_ISSUE_ID.match(issue_id):
        raise HTTPException(status_code=400, detail="Invalid issue id")
    issues, repair = await _capability_issues(user, settings)
    for issue in issues:
        if issue["id"] == issue_id:
            return issue, repair
    raise HTTPException(status_code=404, detail="Capability issue not found")


def _require_capability_research(settings) -> None:
    if not settings.research_learning_enabled:
        raise HTTPException(
            status_code=409,
            detail="Research Learning is not enabled",
        )


@protected_api.get("/research/capability-notices")
async def research_capability_notices(
    limit: int = 100,
    user=Depends(require_authenticated_user),
):
    """Capability Center: issues (feature + diagnosed cause) with every
    affected candidate as a traceable case. Read-only; no AI call."""
    if not 1 <= limit <= 200:
        raise HTTPException(
            status_code=400,
            detail="limit must be between 1 and 200",
        )

    settings = get_settings()
    if not settings.research_learning_enabled:
        return {
            "enabled": False,
            "notices": [],
            "summary": build_capability_dashboard_summary([]),
        }

    notices, repair = await _capability_issues(user, settings, limit=limit)
    return {
        "enabled": True,
        "notices": notices,
        "summary": build_capability_dashboard_summary(notices),
        "repair": repair,
    }


@protected_api.get("/research/capability-notices/{issue_id}")
async def research_capability_issue(
    issue_id: str,
    user=Depends(require_authenticated_user),
):
    """One issue with its repair jobs and append-only repair history."""
    settings = get_settings()
    _require_capability_research(settings)
    issue, repair = await _capability_issue(issue_id, user, settings)
    jobs: list = []
    events: list = []
    if repair["available"]:
        store = _capability_repair_repository(settings)
        try:
            jobs = await store.jobs_for_issue(issue_id=issue_id)
            events = await store.events_for_issue(issue_id=issue_id)
        except Exception:
            jobs, events = [], []
    return {
        "issue": issue,
        "repair": repair,
        "repair_jobs": [repair_view(job) for job in jobs],
        "events": [
            {
                "id": event["id"],
                "event_type": event["event_type"],
                "actor": event["actor"],
                "job_id": str(event["job_id"]) if event.get("job_id") else None,
                "payload": event.get("payload") or {},
                "created_at": event["created_at"].isoformat()
                if hasattr(event.get("created_at"), "isoformat")
                else event.get("created_at"),
            }
            for event in events
        ],
    }


@protected_api.get("/research/capability-notices/{issue_id}/prompt")
async def research_capability_prompt(
    issue_id: str,
    user=Depends(require_authenticated_user),
):
    """"Generera prompt": a copyable ChatGPT/Claude Code task prompt built
    deterministically from the issue's stored evidence (no AI call)."""
    settings = get_settings()
    _require_capability_research(settings)
    issue, repair = await _capability_issue(issue_id, user, settings)
    jobs: list = []
    if repair["available"]:
        try:
            jobs = await _capability_repair_repository(settings).jobs_for_issue(
                issue_id=issue_id
            )
        except Exception:
            jobs = []
    return {
        "issue_id": issue_id,
        "prompt_version": CAPABILITY_PROMPT_VERSION,
        "prompt": build_capability_prompt(
            issue,
            analysis=issue.get("analysis"),
            repair_jobs=[repair_view(job) for job in jobs],
        ),
    }


@protected_api.post("/research/capability-notices/{issue_id}/analyze")
async def research_capability_analyze(
    issue_id: str,
    user=Depends(require_authenticated_user),
):
    """"Analysera med AI": one capability_diagnosis call, budget guarded and
    recorded in ai_usage. A stored analysis for the same evidence is
    returned instead of a new call; at most
    CAPABILITY_DIAGNOSIS_MAX_CALLS_PER_ISSUE_PER_DAY calls per issue."""
    settings = get_settings()
    _require_capability_research(settings)
    if not settings.capability_diagnosis_ai_enabled:
        raise HTTPException(
            status_code=409,
            detail="CAPABILITY_DIAGNOSIS_AI_ENABLED is false",
        )
    issue, repair = await _capability_issue(issue_id, user, settings)
    if not repair["available"]:
        raise HTTPException(
            status_code=503,
            detail="Capability analyses unavailable (migration 094)",
        )
    if issue.get("analysis"):
        return {"issue_id": issue_id, "cached": True, "analysis": issue["analysis"]}
    if issue["problem"]["class"] == "resolved":
        raise HTTPException(status_code=409, detail="Issue is resolved")
    store = _capability_repair_repository(settings)
    calls = await store.count_recent_analyses(issue_id=issue_id)
    if calls >= settings.capability_diagnosis_max_calls_per_issue_per_day:
        raise HTTPException(
            status_code=429,
            detail="Daily AI analysis limit for this issue reached",
        )
    try:
        analysis, result = await run_capability_analysis(
            issue=issue,
            providers=_research_explain_ai_client(settings),
        )
    except AIBudgetBlockedError as exc:
        raise HTTPException(status_code=429, detail=f"AI budget blocked: {exc}") from exc
    except ProviderCallError as exc:
        raise HTTPException(status_code=502, detail=f"AI analysis failed: {exc}") from exc
    await _record_research_ai_usage(settings, result, CAPABILITY_ANALYSIS_PURPOSE)
    row = await store.save_analysis(
        issue=issue,
        analysis=analysis,
        prompt_version=CAPABILITY_ANALYSIS_PROMPT_VERSION,
        trigger="operator",
        requested_by=str(user["id"]),
        provider=result.provider,
        model=result.model,
        input_tokens=result.input_tokens,
        output_tokens=result.output_tokens,
        estimated_cost_usd=result.estimated_cost_usd,
    )
    if row["status"] != "valid":
        raise HTTPException(
            status_code=502,
            detail="AI analysis did not pass validation and was not used",
        )
    issue, _ = await _capability_issue(issue_id, user, settings)
    return {"issue_id": issue_id, "cached": False, "analysis": issue.get("analysis")}


@protected_api.post("/research/capability-notices/{issue_id}/repair")
async def research_capability_repair_approve(
    issue_id: str,
    request: CapabilityRepairApprovalRequest,
    user=Depends(require_authenticated_user),
):
    """"Godkänn AI-fix": approve exactly one current analysis plan.

    Creates one repair job bound to the issue, evidence, plan, base commit,
    scope, budget and operator. A second click returns the same job. The
    research worker dispatches it to GitHub Actions; the result is a draft
    pull request. This approves neither a merge nor a deployment."""
    settings = get_settings()
    _require_capability_research(settings)
    issue, repair = await _capability_issue(issue_id, user, settings)
    if not repair["available"]:
        raise HTTPException(status_code=503, detail="Capability repair unavailable (migration 094)")
    store = _capability_repair_repository(settings)
    open_job = await store.open_job(issue_id=issue_id)
    if open_job is not None:
        return {"created": False, "repair": repair_view(open_job)}
    analysis = await store.get_analysis(analysis_id=request.analysis_id)
    if analysis is not None and analysis.get("issue_id") != issue_id and (
        analysis.get("evidence_fingerprint") != issue["evidence_fingerprint"]
    ):
        analysis = None
    try:
        check_repair_approval(
            issue=issue,
            analysis=analysis,
            assessment=issue.get("assessment"),
            evidence_fingerprint=request.evidence_fingerprint,
            plan_fingerprint=request.plan_fingerprint,
            agent_enabled=repair["agent_enabled"],
        )
        job = build_repair_job(
            issue=issue,
            analysis=analysis,
            operator_id=str(user["id"]),
            base_commit=running_release_sha(),
            budget_usd=settings.capability_repair_budget_usd,
        )
    except CapabilityRepairError as exc:
        raise HTTPException(status_code=409, detail=exc.code) from exc
    row, created = await store.create_job(job=job)
    return {"created": created, "repair": repair_view(row)}


@protected_api.post("/research/capability-notices/{issue_id}/repair/revoke")
async def research_capability_repair_revoke(
    issue_id: str,
    request: CapabilityRepairRevokeRequest,
    user=Depends(require_authenticated_user),
):
    """"Återkalla godkännandet": cancel the issue's approved, dispatched or
    running repair before it opened a pull request. The API refuses every
    workflow run for it afterwards (start and pull request), also a re-run
    or a replay of its signed manifest."""
    settings = get_settings()
    _require_capability_research(settings)
    _, repair = await _capability_issue(issue_id, user, settings)
    if not repair["available"]:
        raise HTTPException(status_code=503, detail="Capability repair unavailable (migration 094)")
    row = await _capability_repair_repository(settings).revoke_job(
        issue_id=issue_id,
        operator_id=str(user["id"]),
        reason=request.reason.strip()[:500] or "operator_revoked",
    )
    if row is None:
        raise HTTPException(status_code=409, detail="No approved repair to revoke")
    return {"repair": repair_view(row)}


@protected_api.post("/research/capability-notices/{issue_id}/repair/allow-restart")
async def research_capability_repair_allow_restart(
    issue_id: str,
    user=Depends(require_authenticated_user),
):
    """Allow one re-run of the repair's interrupted workflow run (GitHub
    "Re-run"). Single use, one more attempt, at most three in all; only
    before a pull request exists. Nothing is started from here."""
    settings = get_settings()
    _require_capability_research(settings)
    _, repair = await _capability_issue(issue_id, user, settings)
    if not repair["available"]:
        raise HTTPException(status_code=503, detail="Capability repair unavailable (migration 094)")
    row = await _capability_repair_repository(settings).allow_restart(
        issue_id=issue_id, operator_id=str(user["id"])
    )
    if row is None:
        raise HTTPException(status_code=409, detail="No running repair that may be restarted")
    return {"repair": repair_view(row)}


@public_api.post("/capability-repair/authorize-run")
async def capability_repair_authorize_run(
    payload: CapabilityRepairRunAuthorizeRequest,
    authorization: str | None = Header(default=None),
):
    """Called by the capability-repair-agent workflow, never by a person.

    The caller proves with its GitHub OIDC token that it is this
    repository's repair workflow run from main in the capability-repair
    environment; the run id and attempt come from that token. The API then
    decides with the job row locked whether the run may start (``start``:
    the manifest of the current dispatch, one run per dispatch, job still
    open) or open its pull request (``publish``: still the bound run and
    still running). Every decision is recorded; the answer is a code only.
    """
    settings = get_settings()
    if not repair_agent_enabled(settings) or settings.database_backend != "postgres":
        raise HTTPException(status_code=403, detail="repair_agent_disabled")
    token = ""
    if authorization and authorization.lower().startswith("bearer "):
        token = authorization[7:].strip()
    try:
        identity = await asyncio.to_thread(
            verify_repair_run_token,
            token,
            repository=settings.capability_repair_github_repo,
            workflow=settings.capability_repair_workflow,
            audience=settings.capability_repair_oidc_audience,
        )
    except RepairIdentityError as exc:
        raise HTTPException(status_code=401, detail=exc.code) from exc
    try:
        allowed, reason = await _capability_repair_repository(settings).authorize_run(
            job_id=payload.job_id,
            run_id=identity.run_id,
            run_attempt=identity.run_attempt,
            manifest_sha256=payload.manifest_sha256,
            phase=payload.phase,
            actor=f"github-run:{identity.run_id}/{identity.run_attempt}",
        )
    except Exception as exc:
        raise HTTPException(status_code=503, detail="authorization_unavailable") from exc
    if not allowed:
        raise HTTPException(status_code=403, detail=reason)
    return {"authorized": True, "reason": reason, "run_id": identity.run_id,
            "run_attempt": identity.run_attempt}


@protected_api.post("/research/capability-notices/{issue_id}/reject-plan")
async def research_capability_plan_reject(
    issue_id: str,
    request: CapabilityPlanRejectRequest,
    user=Depends(require_authenticated_user),
):
    """Reject the AI repair plan; the issue falls back to the prompt."""
    settings = get_settings()
    _require_capability_research(settings)
    issue, repair = await _capability_issue(issue_id, user, settings)
    if not repair["available"]:
        raise HTTPException(status_code=503, detail="Capability repair unavailable (migration 094)")
    row = await _capability_repair_repository(settings).reject_plan(
        analysis_id=request.analysis_id,
        issue_id=issue_id,
        evidence_fingerprint=issue["evidence_fingerprint"],
        operator_id=str(user["id"]),
        reason=request.reason.strip()[:500] or "operator_rejected",
    )
    if row is None:
        raise HTTPException(status_code=409, detail="Plan is not open for a decision")
    return {"issue_id": issue_id, "plan_decision": "rejected"}


async def _record_research_ai_usage(settings, result, purpose: str) -> None:
    if settings.database_backend.strip().lower() != "postgres":
        return
    from app.services.research_explain import _record_usage

    await _record_usage(settings.database_url, result, purpose)


@protected_api.get("/research/jobs")
async def research_jobs(
    limit: int = 20,
    user=Depends(require_authenticated_user),
):
    settings = get_settings()
    if not settings.research_learning_enabled:
        return {"enabled": False, "jobs": []}
    if not 1 <= limit <= 100:
        raise HTTPException(
            status_code=400,
            detail="limit must be between 1 and 100",
        )

    repository = PostgresResearchRepository(
        database_url=settings.database_url
    )
    try:
        jobs = await repository.list_jobs(
            owner_user_id=UUID(str(user["id"])),
            limit=limit,
        )
    except ResearchRepositoryError as exc:
        raise HTTPException(
            status_code=503,
            detail="Research jobs unavailable",
        ) from exc
    try:
        decisions = await _operator_deletion_repository(settings).source_deletions(
            owner_user_id=UUID(str(user["id"])),
            source_ids=[job["source_id"] for job in jobs],
        )
    except Exception:
        decisions = {}
    for job in jobs:
        job["deletion"] = decisions.get(str(job["source_id"])) or deletion_undecided()
    return {"enabled": True, "jobs": jobs}


def _remove_source_files(data_dir: str, source_id: UUID, storage_key: str | None) -> None:
    """Files of a deleted source, after its rows were committed away:
    the stored original and every work area (uploads, downloads, audio,
    frames, tmp). Best effort; a file left behind is logged."""
    if storage_key:
        try:
            delete_stored_source(data_dir=data_dir, storage_key=storage_key)
        except Exception as exc:
            _logger.warning("research_source_delete_file source=%s error=%s", source_id, exc)
    for area in ("uploads", "downloads", "audio", "frames", "tmp"):
        try:
            delete_source_workdir(data_dir=data_dir, source_id=source_id, area=area)
        except Exception as exc:
            _logger.warning(
                "research_source_delete_dir source=%s area=%s error=%s", source_id, area, exc
            )


@protected_api.post("/research/sources/{source_id}/delete")
async def research_source_delete(
    source_id: UUID,
    user=Depends(require_authenticated_user),
):
    """Delete one research source (Research-inläsning) with its jobs,
    segments, frames, analyses, its deletable candidates and their
    experiments, then its files (docs/deletion.md). Owner only; 409 with
    the reason when it is running or a strategy from it is protected."""
    settings, repository = _require_operator_deletions()
    try:
        summary = await repository.delete_research_source(
            owner_user_id=UUID(str(user["id"])),
            source_id=source_id,
            deleted_by=UUID(str(user["id"])),
        )
    except DeletionNotFound as exc:
        raise HTTPException(status_code=404, detail="Research source not found") from exc
    except (DeletionBlocked, HTTPException):
        raise
    except Exception as exc:
        raise HTTPException(status_code=503, detail="Research source delete unavailable") from exc
    # Only after the commit: a refused or failed delete keeps every file.
    await asyncio.to_thread(
        _remove_source_files, settings.research_data_dir, source_id, summary.get("storage_key")
    )
    return deleted_response(RESOURCE_RESEARCH_SOURCE, str(source_id))


@protected_api.get("/research/jobs/{job_id}")
async def research_job(
    job_id: UUID,
    user=Depends(require_authenticated_user),
):
    _, repository = _require_research_repository()
    try:
        job = await repository.get_job(
            owner_user_id=UUID(str(user["id"])),
            job_id=job_id,
        )
    except ResearchRepositoryError as exc:
        raise HTTPException(
            status_code=503,
            detail="Research job unavailable",
        ) from exc
    if job is None:
        raise HTTPException(
            status_code=404,
            detail="Research job not found",
        )
    return job


@protected_api.post("/research/sources/url")
async def research_source_url(
    payload: ResearchUrlRequest,
    user=Depends(require_authenticated_user),
):
    _, repository = _require_research_repository()
    try:
        source_url = validate_youtube_url(payload.url)
        return await repository.create_url_source(
            owner_user_id=UUID(str(user["id"])),
            source_url=source_url,
        )
    except ResearchIngestionError as exc:
        raise HTTPException(
            status_code=400,
            detail=str(exc),
        ) from exc
    except ResearchRepositoryError as exc:
        raise HTTPException(
            status_code=503,
            detail="Unable to queue research source",
        ) from exc


async def _research_document_upload(
    *,
    settings,
    repository,
    upload: UploadFile,
    document_kind: str,
    source_id: UUID,
    owner_user_id: UUID,
    manual_text: str,
):
    """Store a PDF/EPUB as one `document` source.

    Order: bounded read -> sha256 duplicate check (no parse, nothing stored)
    -> parse in a thread (rejections leave no rows) -> source row -> files
    -> one transaction with sections, figures and the job stage. Files are
    removed again on any failure after they were written.
    """
    document_bytes = await read_uploaded_document(
        upload=upload,
        max_bytes=settings.research_max_document_upload_bytes,
    )
    content_sha256 = hashlib.sha256(document_bytes).hexdigest()
    duplicate = await repository.find_duplicate_source(
        owner_user_id=owner_user_id,
        content_sha256=content_sha256,
    )
    if duplicate is not None:
        return {**duplicate, "duplicate_of": str(duplicate["source"]["id"])}

    parsed = await asyncio.to_thread(
        parse_document,
        document_kind,
        document_bytes,
        section_max_chars=settings.research_document_section_max_chars,
        max_images=settings.research_document_max_images,
        image_min_pixels=settings.research_document_image_min_pixels,
        max_uncompressed_bytes=settings.research_max_document_upload_bytes,
    )
    mime_type = DOCUMENT_MIME_TYPES[document_kind]
    created = await repository.create_document_source(
        source_id=source_id,
        owner_user_id=owner_user_id,
        original_filename=str(
            upload.filename or f"document.{document_kind}"
        )[:500],
        mime_type=mime_type,
        content_sha256=content_sha256,
        manual_text=manual_text,
    )
    if created.get("duplicate_of"):
        # A concurrent upload of the same file won the race.
        return created

    try:
        storage_key, figure_keys = await asyncio.to_thread(
            store_document_files,
            data_dir=settings.research_data_dir,
            source_id=source_id,
            kind=document_kind,
            data=document_bytes,
            figures=parsed.figures,
        )
        return await repository.complete_document_source(
            source_id=source_id,
            storage_key=storage_key,
            content_sha256=content_sha256,
            size_bytes=len(document_bytes),
            mime_type=mime_type,
            title=parsed.title,
            document_metadata=parsed.document_metadata(),
            sections=[
                {
                    "segment_index": section.segment_index,
                    "transcript": section.text,
                    "metadata": section.segment_metadata(parsed.format),
                }
                for section in parsed.sections
            ],
            figures=[
                {
                    "frame_index": figure.figure_index,
                    "storage_key": key,
                    "metadata": figure.frame_metadata(),
                }
                for figure, key in zip(parsed.figures, figure_keys)
            ],
        )
    except BaseException:
        try:
            await asyncio.to_thread(
                remove_document_files,
                data_dir=settings.research_data_dir,
                source_id=source_id,
            )
        except Exception:
            pass
        raise


@protected_api.post("/research/sources/upload")
async def research_source_upload(
    file: UploadFile | None = File(None),
    notes: str | None = Form(None),
    user=Depends(require_authenticated_user),
):
    settings, repository = _require_research_repository()
    source_id = uuid4()
    owner_user_id = UUID(str(user["id"]))
    stored = None

    try:
        manual_text = validate_source_notes(
            notes,
            max_chars=(
                settings.research_max_source_text_chars
            ),
        )
        if file is None and not manual_text:
            raise ResearchIngestionError(
                "Provide a video, image, text PDF, EPUB, or strategy text"
            )

        upload_kind = (
            "text"
            if file is None
            else classify_upload(
                file.filename,
                file.content_type,
            )
        )
        if file is not None and upload_kind in DOCUMENT_UPLOAD_KINDS:
            # A whole PDF/EPUB book: one `document` source with the stored
            # original, full-text sections and figures (no character cap;
            # docs/research-document-books.md). No AI call here.
            return await _research_document_upload(
                settings=settings,
                repository=repository,
                upload=file,
                document_kind=upload_kind,
                source_id=source_id,
                owner_user_id=owner_user_id,
                manual_text=manual_text,
            )

        if file is None:
            original_filename = "strategy-notes.txt"
            mime_type = "text/plain"
            source_type = "text"
            job_type = "multimodal_learning"
        else:
            original_filename = str(
                file.filename
                or (
                    "image"
                    if upload_kind == "image"
                    else "video"
                )
            )[:500]
            mime_type = file.content_type
            source_type = (
                "image"
                if upload_kind == "image"
                else "upload"
            )
            job_type = (
                "multimodal_learning"
                if upload_kind == "image"
                else "video_learning"
            )

        await repository.create_upload_source(
            source_id=source_id,
            owner_user_id=owner_user_id,
            original_filename=original_filename,
            mime_type=mime_type,
            source_type=source_type,
            job_type=job_type,
            manual_text=manual_text,
        )

        if upload_kind == "text":
            encoded = manual_text.encode("utf-8")
            return await repository.complete_text_source(
                source_id=source_id,
                manual_text=manual_text,
                content_sha256=hashlib.sha256(
                    encoded
                ).hexdigest(),
                size_bytes=len(encoded),
            )

        if file is None:
            raise ResearchIngestionError(
                "Research upload file is missing"
            )

        if upload_kind == "image":
            stored = await store_uploaded_image(
                upload=file,
                data_dir=settings.research_data_dir,
                source_id=source_id,
                max_bytes=(
                    settings.research_max_image_upload_bytes
                ),
            )
            return await repository.complete_image_upload(
                source_id=source_id,
                storage_key=stored.storage_key,
                content_sha256=stored.content_sha256,
                size_bytes=stored.size_bytes,
                manual_text=manual_text,
            )

        stored = await store_uploaded_video(
            upload=file,
            data_dir=settings.research_data_dir,
            source_id=source_id,
            max_bytes=settings.research_max_upload_bytes,
        )
        return await repository.complete_upload(
            source_id=source_id,
            storage_key=stored.storage_key,
            content_sha256=stored.content_sha256,
            size_bytes=stored.size_bytes,
        )
    except ResearchIngestionError as exc:
        try:
            await repository.mark_upload_failed(
                source_id=source_id,
                error=str(exc),
            )
        except Exception:
            pass
        raise HTTPException(
            status_code=400,
            detail=str(exc),
        ) from exc
    except ResearchRepositoryError as exc:
        if stored is not None:
            try:
                delete_stored_source(
                    data_dir=settings.research_data_dir,
                    storage_key=stored.storage_key,
                )
            except Exception:
                pass
        try:
            await repository.mark_upload_failed(
                source_id=source_id,
                error=str(exc),
            )
        except Exception:
            pass
        raise HTTPException(
            status_code=503,
            detail="Unable to store research source",
        ) from exc
    except Exception as exc:
        if stored is not None:
            try:
                delete_stored_source(
                    data_dir=settings.research_data_dir,
                    storage_key=stored.storage_key,
                )
            except Exception:
                pass
        try:
            await repository.mark_upload_failed(
                source_id=source_id,
                error=f"{type(exc).__name__}: {exc}",
            )
        except Exception:
            pass
        raise HTTPException(
            status_code=500,
            detail="Research upload failed",
        ) from exc


@protected_api.post("/backtest/run")
async def backtest_run(payload: BacktestRequest):
    settings = get_settings()
    symbol = payload.symbol.strip().upper()

    if symbol not in settings.market_data_symbol_list:
        raise HTTPException(status_code=400, detail="Unsupported symbol")
    try:
        fee_bps = backtest_fee_bps(settings)
    except BacktestFeeUnavailable as exc:
        raise HTTPException(status_code=409, detail=exc.reason_code) from exc

    agent_id = payload.agent_id
    lineage = payload.lineage
    genome = None

    if agent_id is not None:
        colony = create_colony_repository(settings)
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

    repository = create_backtest_repository(settings)
    market_data = create_market_data_adapter(settings)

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

        fresh = await market_data.fetch_candles(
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
            # Research fee (OKX futures taker on Kraken history), the same
            # owner as candidate validation: app.services.backtest_fees.
            fee_bps=fee_bps,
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
    except (BacktestRepositoryError, MarketDataAdapterError, ValueError) as exc:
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
