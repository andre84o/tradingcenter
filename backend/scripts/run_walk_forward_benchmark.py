import argparse
import asyncio
from concurrent.futures import ProcessPoolExecutor
import json
from multiprocessing import get_context
import os
from datetime import datetime, timedelta, timezone
from decimal import Decimal
from pathlib import Path
from typing import Any
from uuid import UUID

from app.config import get_settings
from app.services.repository_factory import create_historical_data_repository
from app.services.repository_factory import create_backtest_repository
from app.services.repository_factory import create_research_results_repository
from app.domain.models import BacktestMode
from app.services.agent_strategy import SEED_AGENT_GENOMES
from app.services.backtest import (
    prepare_multitimeframe_backtest,
)
from app.services.backtest_cache import (
    load_prepared_backtest_cache,
    prepared_backtest_fingerprint,
    prepared_cache_path,
    save_prepared_backtest_cache,
)
from app.services.backtest_repository import (
    SupabaseBacktestRepository,
)
from app.services.historical_data import (
    SupabaseHistoricalDataRepository,
)
from app.services.historical_structure_cache import (
    DEFAULT_HISTORICAL_STRUCTURE_INTERVALS,
)
from app.services.market_structure import (
    MARKET_STRUCTURE_VERSION,
)
from app.services.research_results_repository import (
    ResearchResultsRepositoryError,
)
from app.services.strategy_registry import (
    get_research_strategy_genome,
    get_strategy_definition,
    required_timeframes_for_genome,
)
from app.services.walk_forward import (
    build_walk_forward_windows,
    evaluate_walk_forward_window,
    summarize_walk_forward,
)


def _date(value: str) -> datetime:
    parsed = datetime.fromisoformat(
        value.replace("Z", "+00:00")
    )
    if parsed.tzinfo is None:
        parsed = parsed.replace(tzinfo=timezone.utc)
    return parsed.astimezone(timezone.utc)


def _resolve_genome(lineage: str) -> dict:
    for candidate in SEED_AGENT_GENOMES:
        if str(candidate["lineage"]) == lineage:
            return candidate
    research = get_research_strategy_genome(lineage)
    if research is not None:
        return research
    raise SystemExit(f"Unknown lineage: {lineage}")


def _write_json_atomic(
    path: Path,
    payload: dict[str, Any],
) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary = path.with_suffix(path.suffix + ".tmp")
    try:
        temporary.write_text(
            json.dumps(
                payload,
                indent=2,
                sort_keys=True,
            )
            + "\n",
            encoding="utf-8",
        )
        os.replace(temporary, path)
    finally:
        if temporary.exists():
            temporary.unlink()


async def _mark_research_experiment(
    repository: Any,
    experiment_id: UUID | None,
    *,
    status: str,
    summary: dict[str, Any] | None = None,
    error: BaseException | None = None,
) -> None:
    if repository is None or experiment_id is None:
        return
    error_metadata = None
    if error is not None:
        error_metadata = {
            "type": type(error).__name__,
            "message": str(error)[:2000],
        }
    try:
        await repository.mark_experiment_status(
            experiment_id=experiment_id,
            status=status,
            summary=summary,
            error_metadata=error_metadata,
        )
    except (ResearchResultsRepositoryError, ValueError) as exc:
        print(
            "research_persistence_warning="
            f"status:{type(exc).__name__}:{exc}",
            flush=True,
        )


async def _persist_research_window(
    repository: Any,
    experiment_id: UUID | None,
    result: dict[str, Any],
) -> None:
    if repository is None or experiment_id is None:
        return
    try:
        await repository.upsert_window(
            experiment_id=experiment_id,
            result=result,
        )
    except (ResearchResultsRepositoryError, ValueError) as exc:
        print(
            "research_persistence_warning="
            f"window:{type(exc).__name__}:{exc}",
            flush=True,
        )



def _validate_worker_count(
    requested: int,
    *,
    available_cpus: int | None = None,
) -> int:
    if requested < 1:
        raise SystemExit("--workers must be at least 1")
    available = (
        available_cpus
        if available_cpus is not None
        else (os.cpu_count() or 1)
    )
    if requested > available:
        raise SystemExit(
            f"--workers={requested} exceeds available CPUs={available}"
        )
    return requested


def _sort_results_by_window(
    results: list[dict[str, Any]],
) -> None:
    results.sort(
        key=lambda item: int(
            (item.get("window") or {}).get("index") or 0
        )
    )


async def _evaluate_window_job(
    payload: dict[str, Any],
) -> dict[str, Any]:
    worker_count = _validate_worker_count(args.workers)
    settings = get_settings()
    window = payload["window"]
    symbol = str(payload["symbol"])
    genome = _resolve_genome(str(payload["lineage"]))
    mode = BacktestMode(str(payload["mode"]))
    strategy_timeframes = set(
        int(value)
        for value in payload["strategy_timeframes"]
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
    evaluation_interval = int(
        payload["evaluation_interval"]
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
            settings.quant_history_candles,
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
        rows = await repository.get_historical_candles_between(
            exchange=settings.market_data_provider.lower(),
            symbol=symbol,
            interval_minutes=interval,
            start=load_start,
            end=window.test_end,
        )
        if not rows:
            raise RuntimeError(
                f"No {interval}m historical candles for "
                f"window {window.index}"
            )
        candle_sets[interval] = rows
        print(
            f"{prefix} loaded {interval}m={len(rows)}",
            flush=True,
        )

    historical_structure_rows: dict[
        int, list[dict]
    ] = {}
    if structure_cache_mode != "off":
        cache_intervals = sorted(
            strategy_timeframes
            & set(DEFAULT_HISTORICAL_STRUCTURE_INTERVALS)
        )
        for interval in cache_intervals:
            rows = (
                await structure_repository.get_market_structure_between(
                    exchange=settings.market_data_provider.lower(),
                    symbol=symbol,
                    interval_minutes=interval,
                    start=load_starts[interval],
                    end=window.test_end,
                    market_structure_version=(
                        MARKET_STRUCTURE_VERSION
                    ),
                    history_candles=(
                        settings.quant_history_candles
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
            key=lambda item: _date(
                str(item["open_time"])
            ),
        )
        for interval in strategy_timeframes
    }
    fingerprint = prepared_backtest_fingerprint(
        symbol=symbol,
        candle_sets=strategy_sets,
        base_interval_minutes=1,
        evaluation_interval_minutes=evaluation_interval,
        history_candles=settings.quant_history_candles,
        min_candles=settings.quant_min_candles,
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
    if not rebuild_prepared_cache:
        prepared = load_prepared_backtest_cache(
            path=cache_path,
            fingerprint=fingerprint,
            ordered_sets=strategy_sets,
        )
    if prepared is not None:
        print(
            f"{prefix} quant_cache=hit path={cache_path} "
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
            base_interval_minutes=1,
            evaluation_interval_minutes=evaluation_interval,
            history_candles=settings.quant_history_candles,
            min_candles=settings.quant_min_candles,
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
        base_interval_minutes=1,
        initial_capital_usd=Decimal("100"),
        fee_bps=settings.paper_fee_bps,
        slippage_bps=settings.paper_slippage_bps,
        mode=mode,
        evaluation_interval_minutes=evaluation_interval,
        history_candles=settings.quant_history_candles,
        min_candles=settings.quant_min_candles,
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
    )
    return result


def _evaluate_window_job_process(
    payload: dict[str, Any],
) -> dict[str, Any]:
    return asyncio.run(_evaluate_window_job(payload))


async def main() -> None:
    parser = argparse.ArgumentParser(
        description=(
            "Run chronological provider-free walk-forward evaluation "
            "with buy-and-hold and SMA-trend benchmarks."
        )
    )
    parser.add_argument("--symbol", default="BTC/USD")
    parser.add_argument(
        "--lineage",
        default="trend-pullback-v1",
    )
    parser.add_argument("--start", required=True)
    parser.add_argument("--end", required=True)
    parser.add_argument("--train-days", type=int, default=365)
    parser.add_argument("--test-days", type=int, default=90)
    parser.add_argument(
        "--purge-minutes",
        type=int,
        default=1440,
    )
    parser.add_argument(
        "--embargo-days",
        type=int,
        default=7,
    )
    parser.add_argument(
        "--benchmark-interval",
        type=int,
        default=240,
    )
    parser.add_argument(
        "--benchmark-sma-lookback",
        type=int,
        default=20,
    )
    parser.add_argument(
        "--structure-cache-mode",
        choices=["off", "prefer", "require"],
        default="prefer",
        help=(
            "Use persisted historical market structure when available. "
            "'prefer' falls back to candle-computed structure; "
            "'require' fails on any eligible cache miss."
        ),
    )
    parser.add_argument(
        "--max-windows",
        type=int,
        default=0,
        help=(
            "Optional safety limit. 0 means all complete windows."
        ),
    )
    parser.add_argument(
        "--output",
        default="",
        help="Optional JSON output path.",
    )
    parser.add_argument(
        "--prepared-cache-dir",
        default="/tmp/tradingcenter-prepared-cache",
        help=(
            "Directory for reusable prepared Quant window caches."
        ),
    )
    parser.add_argument(
        "--rebuild-prepared-cache",
        action="store_true",
        help="Ignore and rebuild prepared Quant window caches.",
    )
    parser.add_argument(
        "--workers",
        type=int,
        default=1,
        help=(
            "Number of independent walk-forward windows to evaluate "
            "in parallel. CPU-bound work uses separate processes. "
            "Default 1 preserves sequential behavior."
        ),
    )
    parser.add_argument(
        "--resume",
        action="store_true",
        help=(
            "Resume completed windows from <output>.checkpoint. "
            "Requires --output."
        ),
    )
    args = parser.parse_args()

    settings = get_settings()
    symbol = args.symbol.strip().upper()
    genome = _resolve_genome(args.lineage)
    definition = get_strategy_definition(genome)
    mode = (
        BacktestMode.RESEARCH
        if definition.research_only
        else BacktestMode.RESEARCH
    )

    evaluation_start = _date(args.start)
    evaluation_end = _date(args.end)
    windows = build_walk_forward_windows(
        evaluation_start=evaluation_start,
        evaluation_end=evaluation_end,
        train_days=args.train_days,
        test_days=args.test_days,
        purge_minutes=args.purge_minutes,
        embargo_minutes=args.embargo_days * 24 * 60,
    )
    if args.max_windows > 0:
        windows = windows[: args.max_windows]
    if not windows:
        raise SystemExit(
            "No complete walk-forward windows fit the requested range"
        )

    strategy_timeframes = set(
        required_timeframes_for_genome(genome)
    )
    fetch_timeframes = sorted(
        strategy_timeframes
        | {args.benchmark_interval}
    )
    evaluation_interval = max(
        1,
        settings.intelligence_poll_seconds // 60,
    )

    if args.resume and not args.output:
        raise SystemExit("--resume requires --output")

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
    if (
        lean_trend_pullback
        and args.structure_cache_mode == "require"
    ):
        skip_market_structure_intervals |= (
            set(strategy_timeframes)
            & set(DEFAULT_HISTORICAL_STRUCTURE_INTERVALS)
        )
    feature_profile = (
        f"{definition.strategy_type}:"
        f"skip_ms={','.join(str(v) for v in sorted(skip_market_structure_intervals))}:"
        f"skip_pa={','.join(str(v) for v in sorted(skip_price_action_intervals))}"
    )
    prepared_cache_dir = Path(args.prepared_cache_dir)

    run_config = {
        "symbol": symbol,
        "lineage": args.lineage,
        "strategy_type": definition.strategy_type,
        "evaluation_start": evaluation_start.isoformat(),
        "evaluation_end": evaluation_end.isoformat(),
        "train_days": args.train_days,
        "test_days": args.test_days,
        "purge_minutes": args.purge_minutes,
        "embargo_days": args.embargo_days,
        "benchmark_interval": args.benchmark_interval,
        "benchmark_sma_lookback": args.benchmark_sma_lookback,
        "structure_cache_mode": args.structure_cache_mode,
        "feature_profile": feature_profile,
        "max_windows": args.max_windows,
    }

    checkpoint_path = (
        Path(f"{args.output}.checkpoint")
        if args.output
        else None
    )
    results: list[dict] = []
    if (
        args.resume
        and checkpoint_path is not None
        and checkpoint_path.exists()
    ):
        checkpoint = json.loads(
            checkpoint_path.read_text(encoding="utf-8")
        )
        if checkpoint.get("run") != run_config:
            raise SystemExit(
                "Checkpoint configuration does not match this run"
            )
        stored_results = checkpoint.get("results") or []
        if not isinstance(stored_results, list):
            raise SystemExit("Checkpoint results are invalid")
        results = [
            item
            for item in stored_results
            if isinstance(item, dict)
        ]
        print(
            f"resume_checkpoint={checkpoint_path} "
            f"completed_windows={len(results)}",
            flush=True,
        )

    research_repository = None
    research_experiment_id: UUID | None = None
    if (
        settings.database_backend.strip().lower() == "postgres"
        and settings.database_url
    ):
        try:
            research_repository = (
                create_research_results_repository(settings)
            )
            checkpoint_experiment_id = (
                checkpoint.get("research_experiment_id")
                if args.resume
                and "checkpoint" in locals()
                and isinstance(checkpoint, dict)
                else None
            )
            if checkpoint_experiment_id:
                try:
                    research_experiment_id = UUID(
                        str(checkpoint_experiment_id)
                    )
                    existing_experiment = (
                        await research_repository.get_experiment(
                            experiment_id=research_experiment_id
                        )
                    )
                    if existing_experiment is None:
                        research_experiment_id = None
                except (ValueError, ResearchResultsRepositoryError):
                    research_experiment_id = None

            if research_experiment_id is None:
                experiment = (
                    await research_repository.create_experiment(
                        name=(
                            f"{args.lineage} walk-forward "
                            f"{evaluation_start.date()} to "
                            f"{evaluation_end.date()}"
                        ),
                        experiment_type="walk_forward",
                        symbol=symbol,
                        lineage=args.lineage,
                        strategy_type=definition.strategy_type,
                        mode=mode.value,
                        evaluation_start=evaluation_start,
                        evaluation_end=evaluation_end,
                        train_days=args.train_days,
                        test_days=args.test_days,
                        purge_minutes=args.purge_minutes,
                        embargo_days=args.embargo_days,
                        benchmark_interval_minutes=(
                            args.benchmark_interval
                        ),
                        benchmark_sma_lookback=(
                            args.benchmark_sma_lookback
                        ),
                        structure_cache_mode=(
                            args.structure_cache_mode
                        ),
                        strategy_version=args.lineage,
                        config_snapshot={
                            "run": run_config,
                            "genome": genome,
                            "feature_profile": feature_profile,
                            "evaluation_interval_minutes": (
                                evaluation_interval
                            ),
                            "fee_bps": str(settings.paper_fee_bps),
                            "slippage_bps": str(
                                settings.paper_slippage_bps
                            ),
                            "market_structure_version": (
                                MARKET_STRUCTURE_VERSION
                            ),
                            "ai_provider_calls": 0,
                            "initial_execution_workers": worker_count,
                        },
                    )
                )
                research_experiment_id = UUID(
                    str(experiment["id"])
                )

            await _mark_research_experiment(
                research_repository,
                research_experiment_id,
                status="running",
                summary=summarize_walk_forward(results),
            )
            for stored_result in (
                summarize_walk_forward(results).get("windows")
                or []
            ):
                await _persist_research_window(
                    research_repository,
                    research_experiment_id,
                    stored_result,
                )
            print(
                "research_experiment_id="
                f"{research_experiment_id}",
                flush=True,
            )
        except (ResearchResultsRepositoryError, ValueError) as exc:
            research_repository = None
            research_experiment_id = None
            print(
                "research_persistence_warning="
                f"startup:{type(exc).__name__}:{exc}",
                flush=True,
            )
    else:
        print(
            "research_persistence=disabled "
            "reason=postgres_required",
            flush=True,
        )

    if checkpoint_path is not None:
        _write_json_atomic(
            checkpoint_path,
            {
                "run": run_config,
                "research_experiment_id": (
                    str(research_experiment_id)
                    if research_experiment_id is not None
                    else None
                ),
                "results": results,
            },
        )

    print(
        "AI provider calls=0 "
        "(deterministic walk-forward evaluation only)",
        flush=True,
    )
    print(
        f"strategy_type={definition.strategy_type} "
        f"windows={len(windows)} "
        f"train_days={args.train_days} "
        f"test_days={args.test_days} "
        f"purge_minutes={args.purge_minutes} "
        f"embargo_days={args.embargo_days} "
        f"structure_cache_mode={args.structure_cache_mode} "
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
            "lineage": args.lineage,
            "mode": mode.value,
            "strategy_timeframes": sorted(
                strategy_timeframes
            ),
            "fetch_timeframes": fetch_timeframes,
            "skip_market_structure_intervals": sorted(
                skip_market_structure_intervals
            ),
            "skip_price_action_intervals": sorted(
                skip_price_action_intervals
            ),
            "evaluation_interval": evaluation_interval,
            "benchmark_interval": args.benchmark_interval,
            "benchmark_sma_lookback": (
                args.benchmark_sma_lookback
            ),
            "structure_cache_mode": (
                args.structure_cache_mode
            ),
            "feature_profile": feature_profile,
            "prepared_cache_dir": str(prepared_cache_dir),
            "rebuild_prepared_cache": (
                args.rebuild_prepared_cache
            ),
        }

    async def record_result(
        result: dict[str, Any],
    ) -> None:
        results.append(result)
        _sort_results_by_window(results)
        await _persist_research_window(
            research_repository,
            research_experiment_id,
            result,
        )
        await _mark_research_experiment(
            research_repository,
            research_experiment_id,
            status="running",
            summary=summarize_walk_forward(results),
        )

        if checkpoint_path is not None:
            _write_json_atomic(
                checkpoint_path,
                {
                    "run": run_config,
                    "research_experiment_id": (
                        str(research_experiment_id)
                        if research_experiment_id is not None
                        else None
                    ),
                    "results": results,
                },
            )
            print(
                f"window={result['window']['index']} "
                f"checkpoint={checkpoint_path}",
                flush=True,
            )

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
                result = await _evaluate_window_job(
                    window_payload(window)
                )
                await record_result(result)
        elif pending_windows:
            print(
                "parallel_walk_forward="
                f"enabled workers={worker_count} "
                f"pending_windows={len(pending_windows)}",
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
                await record_result(result)

    except (KeyboardInterrupt, asyncio.CancelledError) as exc:
        await _mark_research_experiment(
            research_repository,
            research_experiment_id,
            status="interrupted",
            summary=summarize_walk_forward(results),
            error=exc,
        )
        raise
    except BaseException as exc:
        await _mark_research_experiment(
            research_repository,
            research_experiment_id,
            status="failed",
            summary=summarize_walk_forward(results),
            error=exc,
        )
        raise

    finally:
        if executor is not None:
            executor.shutdown(
                wait=True,
                cancel_futures=True,
            )

    report = {
        "symbol": symbol,
        "lineage": args.lineage,
        "strategy_type": definition.strategy_type,
        "mode": mode.value,
        "evaluation_start": evaluation_start.isoformat(),
        "evaluation_end": evaluation_end.isoformat(),
        "train_days": args.train_days,
        "test_days": args.test_days,
        "purge_minutes": args.purge_minutes,
        "embargo_days": args.embargo_days,
        "benchmark_interval_minutes": (
            args.benchmark_interval
        ),
        "benchmark_sma_lookback": (
            args.benchmark_sma_lookback
        ),
        "structure_cache_mode": (
            args.structure_cache_mode
        ),
        "execution_workers": worker_count,
        "summary": summarize_walk_forward(results),
    }

    for labeled_result in report["summary"].get("windows", []):
        await _persist_research_window(
            research_repository,
            research_experiment_id,
            labeled_result,
        )
    rendered = json.dumps(
        report,
        indent=2,
        sort_keys=True,
    )
    try:
        print("\n=== WALK-FORWARD SUMMARY ===")
        summary = report["summary"]
        print(
            f"windows={summary['window_count']} "
            "strategy_compound_return="
            f"{summary['strategy']['compound_return_pct']}% "
            "buy_hold_compound_return="
            f"{summary['buy_and_hold']['compound_return_pct']}% "
            "sma_compound_return="
            f"{summary['sma_trend']['compound_return_pct']}%"
        )
        print(
            "strategy_minus_buy_hold_mean="
            f"{summary['paired_deltas']['strategy_minus_buy_and_hold_mean_pct']}% "
            "strategy_minus_sma_mean="
            f"{summary['paired_deltas']['strategy_minus_sma_trend_mean_pct']}%"
        )

        if args.output:
            output_path = Path(args.output)
            _write_json_atomic(output_path, report)
            print(f"output={args.output}", flush=True)
            if (
                checkpoint_path is not None
                and checkpoint_path.exists()
            ):
                checkpoint_path.unlink()
                print(
                    f"checkpoint_complete={checkpoint_path}",
                    flush=True,
                )
        else:
            print(rendered)
    except BaseException as exc:
        await _mark_research_experiment(
            research_repository,
            research_experiment_id,
            status="failed",
            summary=report["summary"],
            error=exc,
        )
        raise

    await _mark_research_experiment(
        research_repository,
        research_experiment_id,
        status="completed",
        summary=report["summary"],
    )


if __name__ == "__main__":
    asyncio.run(main())
