import argparse
import asyncio
import json
import os
from pathlib import Path
from typing import Any
from uuid import UUID

from app.config import get_settings
from app.services.agent_strategy import SEED_AGENT_GENOMES
from app.services.repository_factory import (
    create_research_results_repository,
)
from app.services.research_results_repository import (
    ResearchResultsRepositoryError,
)
from app.services.strategy_registry import (
    get_research_strategy_genome,
    get_strategy_definition,
)
from app.services.walk_forward_runner import (
    _evaluate_window_job,
    build_feature_profile,
    build_walk_forward_execution_protocol,
    execute_walk_forward,
    parse_utc_datetime,
    sort_results_by_window,
    validate_worker_count,
)


def _date(value: str):
    return parse_utc_datetime(value)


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


def _validate_worker_count(
    requested: int,
    *,
    available_cpus: int | None = None,
) -> int:
    try:
        return validate_worker_count(
            requested,
            available_cpus=available_cpus,
        )
    except ValueError as exc:
        message = str(exc)
        if message.startswith("workers="):
            message = "--" + message
        elif message.startswith("workers must"):
            message = "--" + message
        raise SystemExit(message) from exc


def _sort_results_by_window(
    results: list[dict[str, Any]],
) -> None:
    sort_results_by_window(results)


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

    worker_count = _validate_worker_count(args.workers)
    settings = get_settings()
    symbol = args.symbol.strip().upper()
    genome = _resolve_genome(args.lineage)
    definition = get_strategy_definition(genome)
    evaluation_start = _date(args.start)
    evaluation_end = _date(args.end)
    execution_protocol = (
        build_walk_forward_execution_protocol(settings)
    )
    feature_profile, _, _ = build_feature_profile(
        genome=genome,
        structure_cache_mode=args.structure_cache_mode,
    )

    if args.resume and not args.output:
        raise SystemExit("--resume requires --output")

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
    results: list[dict[str, Any]] = []
    checkpoint: dict[str, Any] | None = None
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
                if checkpoint is not None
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
                experiment = await research_repository.create_experiment(
                    name=(
                        f"{args.lineage} walk-forward "
                        f"{evaluation_start.date()} to "
                        f"{evaluation_end.date()}"
                    ),
                    experiment_type="walk_forward",
                    symbol=symbol,
                    lineage=args.lineage,
                    strategy_type=definition.strategy_type,
                    mode="research",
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
                            execution_protocol[
                                "evaluation_interval_minutes"
                            ]
                        ),
                        "fee_bps": execution_protocol["fee_bps"],
                        "slippage_bps": execution_protocol[
                            "slippage_bps"
                        ],
                        "market_structure_version": (
                            execution_protocol[
                                "market_structure_version"
                            ]
                        ),
                        "execution_protocol": execution_protocol,
                        "ai_provider_calls": 0,
                        "initial_execution_workers": worker_count,
                    },
                )
                research_experiment_id = UUID(
                    str(experiment["id"])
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

    def write_checkpoint(
        current_results: list[dict[str, Any]],
    ) -> None:
        if checkpoint_path is None:
            return
        _write_json_atomic(
            checkpoint_path,
            {
                "run": run_config,
                "research_experiment_id": (
                    str(research_experiment_id)
                    if research_experiment_id is not None
                    else None
                ),
                "results": current_results,
            },
        )

    if checkpoint_path is not None:
        write_checkpoint(results)

    async def on_result(
        result: dict[str, Any],
        current_results: list[dict[str, Any]],
    ) -> None:
        if checkpoint_path is None:
            return
        write_checkpoint(current_results)
        print(
            f"window={result['window']['index']} "
            f"checkpoint={checkpoint_path}",
            flush=True,
        )

    async def finalizer(report: dict[str, Any]) -> None:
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
            print(
                json.dumps(
                    report,
                    indent=2,
                    sort_keys=True,
                )
            )

    await execute_walk_forward(
        settings=settings,
        symbol=symbol,
        lineage=args.lineage,
        genome=genome,
        evaluation_start=evaluation_start,
        evaluation_end=evaluation_end,
        train_days=args.train_days,
        test_days=args.test_days,
        purge_minutes=args.purge_minutes,
        embargo_days=args.embargo_days,
        benchmark_interval_minutes=args.benchmark_interval,
        benchmark_sma_lookback=args.benchmark_sma_lookback,
        structure_cache_mode=args.structure_cache_mode,
        execution_protocol=execution_protocol,
        workers=worker_count,
        max_windows=args.max_windows,
        prepared_cache_dir=args.prepared_cache_dir,
        rebuild_prepared_cache=args.rebuild_prepared_cache,
        research_repository=research_repository,
        research_experiment_id=research_experiment_id,
        strict_persistence=False,
        initial_results=results,
        on_result=on_result,
        finalizer=finalizer,
    )


if __name__ == "__main__":
    asyncio.run(main())
