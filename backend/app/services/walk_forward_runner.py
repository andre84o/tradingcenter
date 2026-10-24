from __future__ import annotations

import asyncio
from concurrent.futures import ProcessPoolExecutor
from copy import deepcopy
from datetime import datetime, timedelta, timezone
from decimal import Decimal
from inspect import isawaitable
from multiprocessing import get_context
import os
from pathlib import Path
from typing import Any, Awaitable, Callable
from uuid import UUID

from app.config import Settings, get_settings
from app.domain.models import BacktestMode
from app.services.backtest_fees import backtest_fee_bps
from app.services.backtest import (
    REPLAY_SEMANTICS_LEGACY,
    REPLAY_SEMANTICS_LIVE_ALIGNED,
    REPLAY_SEMANTICS_VERSIONS,
    prepare_multitimeframe_backtest,
    replay_strategy_timeframes,
)
from app.services.backtest_cache import (
    load_prepared_backtest_cache,
    prepared_backtest_fingerprint,
    prepared_cache_path,
    save_prepared_backtest_cache,
)
from app.services.historical_structure_cache import (
    DEFAULT_HISTORICAL_STRUCTURE_INTERVALS,
)
from app.services.knowledge_historical_validation_projection import (
    project_completed_historical_validation_knowledge,
)
from app.services.knowledge_repository import (
    PostgresKnowledgeRepository,
)
from app.services.market_structure import MARKET_STRUCTURE_VERSION
from app.services.repository_factory import (
    create_backtest_repository,
    create_historical_data_repository,
)
from app.services.research_results_repository import (
    ResearchResultsRepositoryError,
)
from app.services.research_entry_gate import (
    compile_research_entry_gate,
    required_timeframes_for_entry_gate,
    validate_research_entry_gate_spec,
)
from app.services.backtest_analysis import build_research_entry_risk_plan
from app.services.strategy_registry import (
    normalize_research_entry_risk,
    normalize_research_exit_policy,
    research_entry_risk_for_genome,
    research_exit_policy_for_genome,
)
from app.services.strategy_registry import (
    get_strategy_definition,
    required_timeframes_for_genome,
    research_evaluation_interval_for_genome,
    research_history_candles_for_genome,
)
from app.services.research_timeframe_synthesis import (
    TIMEFRAME_SYNTHESIS_VERSION,
    load_research_timeframe_candles,
    source_interval_for,
)
from app.services.walk_forward import (
    build_walk_forward_windows,
    evaluate_walk_forward_window,
    summarize_walk_forward,
)


WALK_FORWARD_EXECUTION_VERSION = "walk-forward-execution-v2"

ResultCallback = Callable[
    [dict[str, Any], list[dict[str, Any]]],
    Awaitable[None] | None,
]
OwnershipCheck = Callable[[], Awaitable[None] | None]
Finalizer = Callable[
    [dict[str, Any]],
    Awaitable[None] | None,
]


class WalkForwardExecutionInterrupted(RuntimeError):
    pass


def parse_utc_datetime(value: str | datetime) -> datetime:
    if isinstance(value, datetime):
        parsed = value
    else:
        parsed = datetime.fromisoformat(
            str(value).replace("Z", "+00:00")
        )
    if parsed.tzinfo is None:
        parsed = parsed.replace(tzinfo=timezone.utc)
    return parsed.astimezone(timezone.utc)


def build_walk_forward_execution_protocol(
    settings: Settings,
    *,
    genome: dict[str, Any] | None = None,
) -> dict[str, Any]:
    return {
        "execution_version": WALK_FORWARD_EXECUTION_VERSION,
        "timeframe_synthesis_version": (
            TIMEFRAME_SYNTHESIS_VERSION
        ),
        "market_data_provider": (
            settings.market_data_provider.strip().lower()
        ),
        "base_interval_minutes": 1,
        "evaluation_interval_minutes": (
            research_evaluation_interval_for_genome(
                genome or {},
                default=max(1, settings.intelligence_poll_seconds // 60),
            )
        ),
        "history_candles": research_history_candles_for_genome(
            genome or {},
            default=int(settings.quant_history_candles),
        ),
        "min_candles": int(settings.quant_min_candles),
        "initial_capital_usd": "100",
        "fee_bps": str(backtest_fee_bps(settings)),
        "slippage_bps": str(settings.paper_slippage_bps),
        "max_volume_participation_pct": str(
            settings.research_max_volume_participation_pct
        ),
        "market_structure_version": MARKET_STRUCTURE_VERSION,
        "replay_decision_semantics": REPLAY_SEMANTICS_LIVE_ALIGNED,
    }


def replay_semantics_for_protocol(
    execution_protocol: dict[str, Any],
) -> str:
    """Frozen protocols without the key predate live-aligned replay."""
    semantics = str(
        execution_protocol.get("replay_decision_semantics")
        or REPLAY_SEMANTICS_LEGACY
    )
    if semantics not in REPLAY_SEMANTICS_VERSIONS:
        raise ValueError(
            f"Unsupported replay decision semantics: {semantics}"
        )
    return semantics


def validate_worker_count(
    requested: int,
    *,
    available_cpus: int | None = None,
) -> int:
    if requested < 1:
        raise ValueError("workers must be at least 1")
    available = (
        available_cpus
        if available_cpus is not None
        else (os.cpu_count() or 1)
    )
    if requested > available:
        raise ValueError(
            f"workers={requested} exceeds available CPUs={available}"
        )
    return requested


def sort_results_by_window(
    results: list[dict[str, Any]],
) -> None:
    results.sort(
        key=lambda item: int(
            (item.get("window") or {}).get("index") or 0
        )
    )


def build_feature_profile(
    *,
    genome: dict[str, Any],
    structure_cache_mode: str,
) -> tuple[str, set[int], set[int]]:
    definition = get_strategy_definition(genome)
    strategy_timeframes = set(
        required_timeframes_for_genome(genome)
    )
    lean_trend_pullback = (
        definition.strategy_type == "trend_pullback_v1"
    )
    skip_price_action_intervals = (
        set(strategy_timeframes)
        if lean_trend_pullback
        else set()
    )
    skip_market_structure_intervals = (
        {1}
        if lean_trend_pullback
        else set()
    )
    cache_backed_structure_safe = (
        lean_trend_pullback
        or definition.strategy_type == "weighted_signal_v1"
    )
    if (
        structure_cache_mode == "require"
        and cache_backed_structure_safe
    ):
        # In require mode these intervals are guaranteed to be replaced by
        # exact, versioned point-in-time rows from historical_market_structure.
        # Limit the optimization to strategies whose decision score does not
        # read the raw structure fields before the cache overlay.
        skip_market_structure_intervals |= (
            set(strategy_timeframes)
            & set(DEFAULT_HISTORICAL_STRUCTURE_INTERVALS)
        )
    feature_profile = (
        f"{definition.strategy_type}:"
        "skip_ms="
        + ",".join(
            str(value)
            for value in sorted(
                skip_market_structure_intervals
            )
        )
        + ":skip_pa="
        + ",".join(
            str(value)
            for value in sorted(
                skip_price_action_intervals
            )
        )
    )
    return (
        feature_profile,
        skip_market_structure_intervals,
        skip_price_action_intervals,
    )


async def _maybe_await(value: Any) -> None:
    if isawaitable(value):
        await value


async def mark_research_experiment(
    repository: Any,
    experiment_id: UUID | None,
    *,
    status: str,
    summary: dict[str, Any] | None = None,
    error: BaseException | None = None,
    error_metadata: dict[str, Any] | None = None,
    strict_persistence: bool = False,
) -> None:
    if repository is None or experiment_id is None:
        return
    metadata = error_metadata
    if metadata is None and error is not None:
        metadata = {
            "type": type(error).__name__,
            "message": str(error)[:2000],
        }
    try:
        await repository.mark_experiment_status(
            experiment_id=experiment_id,
            status=status,
            summary=summary,
            error_metadata=metadata,
        )
    except (ResearchResultsRepositoryError, ValueError) as exc:
        if strict_persistence:
            raise
        print(
            "research_persistence_warning="
            f"status:{type(exc).__name__}:{exc}",
            flush=True,
        )


async def persist_research_window(
    repository: Any,
    experiment_id: UUID | None,
    result: dict[str, Any],
    *,
    strict_persistence: bool = False,
) -> None:
    if repository is None or experiment_id is None:
        return
    try:
        await repository.upsert_window(
            experiment_id=experiment_id,
            result=result,
        )
    except (ResearchResultsRepositoryError, ValueError) as exc:
        if strict_persistence:
            raise
        print(
            "research_persistence_warning="
            f"window:{type(exc).__name__}:{exc}",
            flush=True,
        )


async def _evaluate_window_job(
    payload: dict[str, Any],
) -> dict[str, Any]:
    settings = get_settings()
    window = payload["window"]
    symbol = str(payload["symbol"])
    raw_genome = payload.get("genome")
    if not isinstance(raw_genome, dict):
        raise ValueError("walk-forward execution requires a frozen genome")
    genome = deepcopy(raw_genome)
    execution_protocol = dict(payload["execution_protocol"])
    raw_research_exit_policy = payload.get(
        "research_exit_policy"
    )
    raw_research_entry_gate_spec = payload.get(
        "research_entry_gate_spec"
    )
    research_entry_gate_spec = (
        dict(raw_research_entry_gate_spec)
        if isinstance(raw_research_entry_gate_spec, dict)
        else None
    )
    entry_gate = (
        compile_research_entry_gate(research_entry_gate_spec)
        if research_entry_gate_spec is not None
        else None
    )
    research_exit_policy = (
        dict(raw_research_exit_policy)
        if isinstance(raw_research_exit_policy, dict)
        else None
    )
    raw_research_entry_risk = payload.get("research_entry_risk")
    entry_risk_plan = build_research_entry_risk_plan(
        dict(raw_research_entry_risk)
        if isinstance(raw_research_entry_risk, dict)
        else None
    )
    market_data_provider = str(
        execution_protocol["market_data_provider"]
    )
    base_interval = int(
        execution_protocol["base_interval_minutes"]
    )
    evaluation_interval = int(
        execution_protocol["evaluation_interval_minutes"]
    )
    history_candles = int(
        execution_protocol["history_candles"]
    )
    min_candles = int(
        execution_protocol["min_candles"]
    )
    initial_capital_usd = Decimal(
        str(execution_protocol["initial_capital_usd"])
    )
    fee_bps = Decimal(str(execution_protocol["fee_bps"]))
    slippage_bps = Decimal(
        str(execution_protocol["slippage_bps"])
    )
    max_volume_participation_pct = Decimal(
        str(
            execution_protocol.get(
                "max_volume_participation_pct",
                "1",
            )
        )
    )
    market_structure_version = str(
        execution_protocol["market_structure_version"]
    )
    replay_semantics = replay_semantics_for_protocol(
        execution_protocol
    )
    mode = BacktestMode(str(payload["mode"]))
    strategy_timeframes = set(
        int(value)
        for value in payload["strategy_timeframes"]
    )
    gate_timeframes = set(
        int(value)
        for value in payload.get("gate_timeframes", [])
    )
    risk_timeframes = set(
        int(value)
        for value in payload.get("risk_timeframes", [])
    )
    # Base candles drive order fills, execution chronology and stop checks
    # even when the strategy intentionally gives that interval zero weight.
    context_timeframes = (
        strategy_timeframes | gate_timeframes | risk_timeframes
        | {base_interval}
    )
    fetch_timeframes = [
        int(value)
        for value in payload["fetch_timeframes"]
    ]
    skip_market_structure_intervals = set(
        int(value)
        for value in payload[
            "skip_market_structure_intervals"
        ]
    )
    skip_price_action_intervals = set(
        int(value)
        for value in payload[
            "skip_price_action_intervals"
        ]
    )
    benchmark_interval = int(
        payload["benchmark_interval"]
    )
    benchmark_sma_lookback = int(
        payload["benchmark_sma_lookback"]
    )
    structure_cache_mode = str(
        payload["structure_cache_mode"]
    )
    feature_profile = str(payload["feature_profile"])
    prepared_cache_dir = Path(
        str(payload["prepared_cache_dir"])
    )
    rebuild_prepared_cache = bool(
        payload["rebuild_prepared_cache"]
    )

    repository = create_backtest_repository(settings)
    structure_repository = create_historical_data_repository(
        settings
    )
    prefix = f"window={window.index}"

    print(
        f"{prefix} test={window.test_start.isoformat()} -> "
        f"{window.test_end.isoformat()}",
        flush=True,
    )

    candle_sets: dict[int, list[dict]] = {}
    load_starts: dict[int, datetime] = {}
    for interval in fetch_timeframes:
        warmup_bars = max(
            history_candles,
            (
                benchmark_sma_lookback + 5
                if interval == benchmark_interval
                else 0
            ),
        )
        load_start = (
            window.test_start
            - timedelta(
                minutes=interval * (warmup_bars + 2)
            )
        )
        load_starts[interval] = load_start
        loaded = await load_research_timeframe_candles(
            repository=repository,
            exchange=market_data_provider,
            symbol=symbol,
            target_interval_minutes=interval,
            start=load_start,
            end=window.test_end,
        )
        rows = list(loaded["rows"])
        source_interval = int(
            loaded["source_interval_minutes"]
        )
        if not rows:
            source_note = (
                f" synthesized from {source_interval}m"
                if source_interval != interval
                else ""
            )
            raise RuntimeError(
                f"No {interval}m historical candles"
                f"{source_note} for window {window.index}"
            )
        candle_sets[interval] = rows
        print(
            f"{prefix} loaded {interval}m={len(rows)} "
            f"source_interval={source_interval}m "
            f"synthetic={str(source_interval != interval).lower()}",
            flush=True,
        )

    historical_structure_rows: dict[
        int, list[dict]
    ] = {}
    if structure_cache_mode != "off":
        cache_intervals = sorted(
            interval
            for interval in (
                context_timeframes
                & set(DEFAULT_HISTORICAL_STRUCTURE_INTERVALS)
            )
            if source_interval_for(interval) == interval
        )
        for interval in cache_intervals:
            rows = (
                await structure_repository.get_market_structure_between(
                    exchange=market_data_provider,
                    symbol=symbol,
                    interval_minutes=interval,
                    start=load_starts[interval],
                    end=window.test_end,
                    market_structure_version=(
                        market_structure_version
                    ),
                    history_candles=(
                        history_candles
                    ),
                )
            )
            historical_structure_rows[interval] = rows
            print(
                f"{prefix} structure_cache "
                f"{interval}m={len(rows)}",
                flush=True,
            )

    strategy_sets = {
        interval: sorted(
            candle_sets[interval],
            key=lambda item: parse_utc_datetime(
                str(item["open_time"])
            ),
        )
        for interval in context_timeframes
    }
    fingerprint = prepared_backtest_fingerprint(
        symbol=symbol,
        candle_sets=strategy_sets,
        base_interval_minutes=base_interval,
        evaluation_interval_minutes=evaluation_interval,
        history_candles=history_candles,
        min_candles=min_candles,
        evaluation_start=window.test_start,
        evaluation_end=window.test_end,
        profile=feature_profile,
    )
    cache_path = prepared_cache_path(
        cache_dir=prepared_cache_dir,
        symbol=symbol,
        fingerprint=fingerprint,
    )

    prepared = None
    loaded_cache_path = cache_path
    loaded_cache_kind = "hit"
    if not rebuild_prepared_cache:
        prepared = load_prepared_backtest_cache(
            path=cache_path,
            fingerprint=fingerprint,
            ordered_sets=strategy_sets,
        )

        # Before cache-backed structure skipping was generalized, non-pullback
        # strategies used the full feature profile. Those files are still a
        # valid superset, so reuse them instead of throwing away completed work.
        definition = get_strategy_definition(genome)
        legacy_profile = (
            f"{definition.strategy_type}:skip_ms=:skip_pa="
        )
        if (
            prepared is None
            and feature_profile != legacy_profile
            and definition.strategy_type != "trend_pullback_v1"
            and research_entry_gate_spec is None
        ):
            legacy_fingerprint = prepared_backtest_fingerprint(
                symbol=symbol,
                candle_sets=strategy_sets,
                base_interval_minutes=base_interval,
                evaluation_interval_minutes=evaluation_interval,
                history_candles=history_candles,
                min_candles=min_candles,
                evaluation_start=window.test_start,
                evaluation_end=window.test_end,
                profile=legacy_profile,
            )
            legacy_cache_path = prepared_cache_path(
                cache_dir=prepared_cache_dir,
                symbol=symbol,
                fingerprint=legacy_fingerprint,
            )
            prepared = load_prepared_backtest_cache(
                path=legacy_cache_path,
                fingerprint=legacy_fingerprint,
                ordered_sets=strategy_sets,
            )
            if prepared is not None:
                loaded_cache_path = legacy_cache_path
                loaded_cache_kind = "legacy_hit"

    if prepared is not None:
        print(
            f"{prefix} quant_cache={loaded_cache_kind} "
            f"path={loaded_cache_path} "
            f"points={len(prepared.evaluation_points)}",
            flush=True,
        )
    else:
        print(
            f"{prefix} quant_cache="
            f"{'rebuild' if rebuild_prepared_cache else 'miss'} "
            f"profile={feature_profile}",
            flush=True,
        )

        def prepare_progress(update: dict[str, Any]) -> None:
            print(
                f"{prefix} {update['phase']} "
                f"{update['completed']}/{update['total']} "
                f"({update['percent']}%)",
                flush=True,
            )

        prepared = prepare_multitimeframe_backtest(
            candle_sets=strategy_sets,
            symbol=symbol,
            base_interval_minutes=base_interval,
            evaluation_interval_minutes=evaluation_interval,
            history_candles=history_candles,
            min_candles=min_candles,
            evaluation_start=window.test_start,
            evaluation_end=window.test_end,
            progress_callback=prepare_progress,
            progress_every=250,
            skip_market_structure_intervals=(
                skip_market_structure_intervals
            ),
            skip_price_action_intervals=(
                skip_price_action_intervals
            ),
        )
        save_prepared_backtest_cache(
            path=cache_path,
            fingerprint=fingerprint,
            prepared=prepared,
        )
        print(
            f"{prefix} quant_cache=saved path={cache_path}",
            flush=True,
        )

    def replay_progress(update: dict[str, Any]) -> None:
        print(
            f"{prefix} {update['phase']} "
            f"{update['completed']}/{update['total']} "
            f"({update['percent']}%)",
            flush=True,
        )

    result = evaluate_walk_forward_window(
        window=window,
        candle_sets=candle_sets,
        genome=genome,
        symbol=symbol,
        base_interval_minutes=base_interval,
        initial_capital_usd=initial_capital_usd,
        fee_bps=fee_bps,
        slippage_bps=slippage_bps,
        mode=mode,
        evaluation_interval_minutes=evaluation_interval,
        history_candles=history_candles,
        min_candles=min_candles,
        benchmark_interval_minutes=benchmark_interval,
        benchmark_sma_lookback=benchmark_sma_lookback,
        prepared=prepared,
        historical_structure_rows=(
            historical_structure_rows
        ),
        historical_structure_cache_mode=(
            structure_cache_mode
        ),
        progress_callback=replay_progress,
        skip_market_structure_intervals=(
            skip_market_structure_intervals
        ),
        skip_price_action_intervals=(
            skip_price_action_intervals
        ),
        research_exit_policy=research_exit_policy,
        entry_gate=entry_gate,
        entry_risk_plan=entry_risk_plan,
        max_volume_participation_pct=(
            max_volume_participation_pct
        ),
        replay_semantics=replay_semantics,
    )
    return result


def _evaluate_window_job_process(
    payload: dict[str, Any],
) -> dict[str, Any]:
    return asyncio.run(_evaluate_window_job(payload))




async def execute_walk_forward(
    *,
    settings: Settings,
    symbol: str,
    lineage: str,
    genome: dict[str, Any],
    evaluation_start: datetime,
    evaluation_end: datetime,
    train_days: int,
    test_days: int,
    purge_minutes: int,
    embargo_days: int,
    benchmark_interval_minutes: int,
    benchmark_sma_lookback: int,
    structure_cache_mode: str,
    execution_protocol: dict[str, Any] | None = None,
    backtest_mode: BacktestMode | str = BacktestMode.RESEARCH,
    workers: int = 1,
    max_windows: int = 0,
    prepared_cache_dir: str | Path = (
        "/tmp/tradingcenter-prepared-cache"
    ),
    rebuild_prepared_cache: bool = False,
    research_repository: Any = None,
    research_experiment_id: UUID | None = None,
    strict_persistence: bool = False,
    initial_results: list[dict[str, Any]] | None = None,
    on_result: ResultCallback | None = None,
    ownership_check: OwnershipCheck | None = None,
    finalizer: Finalizer | None = None,
    research_exit_policy: dict[str, Any] | None = None,
    research_entry_gate_spec: dict[str, Any] | None = None,
    research_entry_risk: dict[str, Any] | None = None,
    project_knowledge_on_completion: bool = True,
    selection_trial_count: int = 1,
    window_anchor: str = "train",
) -> dict[str, Any]:
    worker_count = validate_worker_count(workers)
    selection_trial_count = max(1, int(selection_trial_count))

    frozen_genome = deepcopy(genome)
    frozen_research_exit_policy = (
        deepcopy(research_exit_policy)
        if isinstance(research_exit_policy, dict)
        else None
    )
    frozen_research_entry_gate_spec = (
        deepcopy(research_entry_gate_spec)
        if isinstance(research_entry_gate_spec, dict)
        else None
    )
    if frozen_research_entry_gate_spec is not None:
        validate_research_entry_gate_spec(
            frozen_research_entry_gate_spec
        )
    # Research-only genome fields: the genome's value is authoritative and
    # an explicit argument may only repeat it (fail closed on a mismatch).
    if frozen_research_exit_policy is not None:
        frozen_research_exit_policy = normalize_research_exit_policy(
            frozen_research_exit_policy
        )
    genome_exit_policy = research_exit_policy_for_genome(frozen_genome)
    if genome_exit_policy is not None:
        if (
            frozen_research_exit_policy is not None
            and frozen_research_exit_policy != genome_exit_policy
        ):
            raise ValueError(
                "research_exit_policy does not match the genome "
                "research_exit_policy"
            )
        frozen_research_exit_policy = genome_exit_policy
    frozen_research_entry_risk = (
        normalize_research_entry_risk(research_entry_risk)
        if research_entry_risk is not None
        else None
    )
    genome_entry_risk = research_entry_risk_for_genome(frozen_genome)
    if genome_entry_risk is not None:
        if (
            frozen_research_entry_risk is not None
            and frozen_research_entry_risk != genome_entry_risk
        ):
            raise ValueError(
                "research_entry_risk does not match the genome "
                "research_entry_risk"
            )
        frozen_research_entry_risk = genome_entry_risk
    definition = get_strategy_definition(frozen_genome)
    mode = (
        backtest_mode
        if isinstance(backtest_mode, BacktestMode)
        else BacktestMode(str(backtest_mode))
    )
    if (
        frozen_research_entry_gate_spec is not None
        and mode != BacktestMode.RESEARCH
    ):
        raise ValueError(
            "research_entry_gate_spec is allowed only in research mode"
        )
    protocol = dict(
        execution_protocol
        or build_walk_forward_execution_protocol(settings)
    )
    if (
        protocol.get("execution_version")
        != WALK_FORWARD_EXECUTION_VERSION
    ):
        raise ValueError(
            "Unsupported walk-forward execution protocol version"
        )
    if (
        protocol.get("timeframe_synthesis_version")
        != TIMEFRAME_SYNTHESIS_VERSION
    ):
        raise ValueError(
            "Unsupported timeframe synthesis protocol version"
        )
    replay_semantics = replay_semantics_for_protocol(protocol)
    if frozen_genome.get("research_history_candles") is not None:
        expected_history = research_history_candles_for_genome(
            frozen_genome,
            default=int(settings.quant_history_candles),
        )
        if int(protocol["history_candles"]) != expected_history:
            raise ValueError(
                "Execution protocol history_candles does not match "
                "the genome research_history_candles"
            )
    if frozen_genome.get("research_evaluation_interval_minutes") is not None:
        expected_interval = research_evaluation_interval_for_genome(
            frozen_genome,
            default=max(1, settings.intelligence_poll_seconds // 60),
        )
        if int(protocol["evaluation_interval_minutes"]) != expected_interval:
            raise ValueError(
                "Execution protocol evaluation_interval_minutes does not "
                "match the genome research_evaluation_interval_minutes"
            )

    start = parse_utc_datetime(evaluation_start)
    end = parse_utc_datetime(evaluation_end)
    windows = build_walk_forward_windows(
        evaluation_start=start,
        evaluation_end=end,
        train_days=train_days,
        test_days=test_days,
        purge_minutes=purge_minutes,
        embargo_minutes=embargo_days * 24 * 60,
        anchor=window_anchor,
    )
    if max_windows > 0:
        windows = windows[:max_windows]
    if not windows:
        raise ValueError(
            "No complete walk-forward windows fit the requested range"
        )

    strategy_timeframes = set(
        replay_strategy_timeframes(frozen_genome, replay_semantics)
    )
    gate_timeframes = set(
        required_timeframes_for_entry_gate(
            frozen_research_entry_gate_spec
        )
    )
    risk_timeframes = (
        {int(frozen_research_entry_risk["atr_timeframe_minutes"])}
        if frozen_research_entry_risk is not None
        else set()
    )
    # Execution protocol always requires base candles for faithful replay.
    # Strategy scoring timeframes alone may omit them (Agent #1: 5/15/60m,
    # while PAPER-aligned walk-forward executes on the 1m base).
    base_interval = int(protocol["base_interval_minutes"])
    context_timeframes = (
        strategy_timeframes | gate_timeframes | risk_timeframes
        | {base_interval}
    )
    fetch_timeframes = sorted(
        context_timeframes
        | {benchmark_interval_minutes}
    )
    (
        feature_profile,
        skip_market_structure_intervals,
        skip_price_action_intervals,
    ) = build_feature_profile(
        genome=frozen_genome,
        structure_cache_mode=structure_cache_mode,
    )
    if frozen_research_entry_gate_spec is not None:
        feature_profile = (
            feature_profile
            + ":entry_gate="
            + str(
                frozen_research_entry_gate_spec[
                    "spec_fingerprint"
                ]
            )
        )

    results = [
        dict(item)
        for item in (initial_results or [])
        if isinstance(item, dict)
    ]
    sort_results_by_window(results)

    await mark_research_experiment(
        research_repository,
        research_experiment_id,
        status="running",
        summary=summarize_walk_forward(
            results,
            selection_trial_count=selection_trial_count,
        ),
        strict_persistence=strict_persistence,
    )
    for stored_result in (
        summarize_walk_forward(
            results,
            selection_trial_count=selection_trial_count,
        ).get("windows")
        or []
    ):
        await persist_research_window(
            research_repository,
            research_experiment_id,
            stored_result,
            strict_persistence=strict_persistence,
        )

    print(
        "AI provider calls=0 "
        "(deterministic walk-forward evaluation only)",
        flush=True,
    )
    print(
        f"strategy_type={definition.strategy_type} "
        f"windows={len(windows)} "
        f"train_days={train_days} "
        f"test_days={test_days} "
        f"purge_minutes={purge_minutes} "
        f"embargo_days={embargo_days} "
        f"structure_cache_mode={structure_cache_mode} "
        f"workers={worker_count}",
        flush=True,
    )

    completed_window_indexes = {
        int(item.get("window", {}).get("index"))
        for item in results
        if isinstance(item.get("window"), dict)
        and item.get("window", {}).get("index") is not None
    }
    pending_windows = [
        window
        for window in windows
        if window.index not in completed_window_indexes
    ]
    for window in windows:
        if window.index in completed_window_indexes:
            print(
                f"window={window.index} checkpoint=hit",
                flush=True,
            )

    def window_payload(window: Any) -> dict[str, Any]:
        return {
            "window": window,
            "symbol": symbol,
            "lineage": lineage,
            "genome": frozen_genome,
            "mode": mode.value,
            "strategy_timeframes": sorted(strategy_timeframes),
            "gate_timeframes": sorted(gate_timeframes),
            "risk_timeframes": sorted(risk_timeframes),
            "fetch_timeframes": fetch_timeframes,
            "skip_market_structure_intervals": sorted(
                skip_market_structure_intervals
            ),
            "skip_price_action_intervals": sorted(
                skip_price_action_intervals
            ),
            "benchmark_interval": benchmark_interval_minutes,
            "benchmark_sma_lookback": benchmark_sma_lookback,
            "structure_cache_mode": structure_cache_mode,
            "feature_profile": feature_profile,
            "prepared_cache_dir": str(prepared_cache_dir),
            "rebuild_prepared_cache": rebuild_prepared_cache,
            "execution_protocol": protocol,
            "research_exit_policy": (
                frozen_research_exit_policy
            ),
            "research_entry_gate_spec": (
                frozen_research_entry_gate_spec
            ),
            "research_entry_risk": frozen_research_entry_risk,
        }

    async def check_ownership() -> None:
        if ownership_check is not None:
            await _maybe_await(ownership_check())

    async def record_result(
        result: dict[str, Any],
    ) -> None:
        results.append(result)
        sort_results_by_window(results)
        await persist_research_window(
            research_repository,
            research_experiment_id,
            result,
            strict_persistence=strict_persistence,
        )
        await mark_research_experiment(
            research_repository,
            research_experiment_id,
            status="running",
            summary=summarize_walk_forward(
                results,
                selection_trial_count=selection_trial_count,
            ),
            strict_persistence=strict_persistence,
        )
        if on_result is not None:
            await _maybe_await(on_result(result, results))
        print(
            f"window={result['window']['index']} "
            "strategy_return="
            f"{result['strategy']['return_pct']}% "
            "buy_hold="
            f"{result['benchmarks']['buy_and_hold']['return_pct']}% "
            "sma="
            f"{result['benchmarks']['sma_trend']['return_pct']}% "
            "regime="
            f"{result['regime']['trend_regime']}",
            flush=True,
        )

    executor: ProcessPoolExecutor | None = None
    try:
        if worker_count == 1:
            for window in pending_windows:
                await check_ownership()
                result = await _evaluate_window_job(
                    window_payload(window)
                )
                await check_ownership()
                await record_result(result)
        elif pending_windows:
            await check_ownership()
            print(
                "parallel_walk_forward="
                f"enabled workers={worker_count} "
                f"pending_windows={len(pending_windows)} "
                f"ownership_check={'enabled' if ownership_check is not None else 'disabled'}",
                flush=True,
            )
            executor = ProcessPoolExecutor(
                max_workers=worker_count,
                mp_context=get_context("spawn"),
            )
            loop = asyncio.get_running_loop()
            futures = [
                loop.run_in_executor(
                    executor,
                    _evaluate_window_job_process,
                    window_payload(window),
                )
                for window in pending_windows
            ]
            for future in asyncio.as_completed(futures):
                result = await future
                await check_ownership()
                await record_result(result)
                await check_ownership()
    except (
        KeyboardInterrupt,
        asyncio.CancelledError,
        WalkForwardExecutionInterrupted,
    ) as exc:
        try:
            await mark_research_experiment(
                research_repository,
                research_experiment_id,
                status="interrupted",
                summary=summarize_walk_forward(
                    results,
                    selection_trial_count=selection_trial_count,
                ),
                error=exc,
                strict_persistence=strict_persistence,
            )
        except Exception:
            pass
        raise
    except BaseException as exc:
        try:
            await mark_research_experiment(
                research_repository,
                research_experiment_id,
                status="failed",
                summary=summarize_walk_forward(
                    results,
                    selection_trial_count=selection_trial_count,
                ),
                error=exc,
                strict_persistence=strict_persistence,
            )
        except Exception:
            pass
        raise
    finally:
        if executor is not None:
            executor.shutdown(
                wait=True,
                cancel_futures=True,
            )

    report = {
        "symbol": symbol,
        "lineage": lineage,
        "strategy_type": definition.strategy_type,
        "mode": mode.value,
        "evaluation_start": start.isoformat(),
        "evaluation_end": end.isoformat(),
        "train_days": train_days,
        "test_days": test_days,
        "purge_minutes": purge_minutes,
        "embargo_days": embargo_days,
        "benchmark_interval_minutes": benchmark_interval_minutes,
        "benchmark_sma_lookback": benchmark_sma_lookback,
        "structure_cache_mode": structure_cache_mode,
        "execution_workers": worker_count,
        "selection_trial_count": selection_trial_count,
        "execution_protocol": protocol,
        "research_exit_policy": (
            frozen_research_exit_policy
        ),
        "research_entry_risk": frozen_research_entry_risk,
        "summary": summarize_walk_forward(
            results,
            selection_trial_count=selection_trial_count,
        ),
    }

    try:
        for labeled_result in (
            report["summary"].get("windows", [])
        ):
            await persist_research_window(
                research_repository,
                research_experiment_id,
                labeled_result,
                strict_persistence=strict_persistence,
            )
        await check_ownership()
        if finalizer is not None:
            await _maybe_await(finalizer(report))
        await mark_research_experiment(
            research_repository,
            research_experiment_id,
            status="completed",
            summary=report["summary"],
            strict_persistence=strict_persistence,
        )
        if (
            project_knowledge_on_completion
            and research_repository is not None
            and research_experiment_id is not None
        ):
            try:
                knowledge_repository = PostgresKnowledgeRepository(
                    database_url=settings.database_url
                )
                projected = (
                    await project_completed_historical_validation_knowledge(
                        research_repository=research_repository,
                        knowledge_repository=knowledge_repository,
                        experiment_id=research_experiment_id,
                    )
                )
                print(
                    "historical_validation_knowledge_projected "
                    f"experiment_id={research_experiment_id} "
                    f"items={projected['knowledge_item_count']} "
                    f"projection_run_id="
                    f"{projected['projection_run_id']} "
                    f"reused={bool(projected.get('reused'))} "
                    "automatic_candidate_creation=false "
                    "automatic_test_start=false "
                    "execution_authority=false",
                    flush=True,
                )
            except Exception as exc:
                print(
                    "historical_validation_knowledge_error "
                    f"experiment_id={research_experiment_id} "
                    f"error={type(exc).__name__}: {exc} "
                    "experiment_result_preserved=true "
                    "repair_path="
                    "backfill_knowledge_historical_validation "
                    "execution_authority=false",
                    flush=True,
                )
    except (
        KeyboardInterrupt,
        asyncio.CancelledError,
        WalkForwardExecutionInterrupted,
    ) as exc:
        try:
            await mark_research_experiment(
                research_repository,
                research_experiment_id,
                status="interrupted",
                summary=report["summary"],
                error=exc,
                strict_persistence=strict_persistence,
            )
        except Exception:
            pass
        raise
    except BaseException as exc:
        try:
            await mark_research_experiment(
                research_repository,
                research_experiment_id,
                status="failed",
                summary=report["summary"],
                error=exc,
                strict_persistence=strict_persistence,
            )
        except Exception:
            pass
        raise

    return report
