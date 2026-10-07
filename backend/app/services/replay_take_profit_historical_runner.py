from __future__ import annotations

from datetime import datetime, timedelta, timezone
from decimal import Decimal
from typing import Any, Iterable
from uuid import UUID

from app.config import Settings
from app.services.fixed_entry_replay import fingerprint_source_result
from app.services.learning_analysis_repository import (
    PostgresLearningAnalysisRepository,
)
from app.services.post_trade_experiment_policy import (
    fingerprint_payload,
)
from app.services.replay_take_profit_historical import (
    DEFAULT_SYMBOLS,
    build_replay_take_profit_historical_plans,
)
from app.services.repository_factory import create_backtest_repository
from app.services.research_results_repository import (
    PostgresResearchResultsRepository,
    ResearchResultsRepositoryError,
)
from app.services.strategy_registry import required_timeframes_for_genome
from app.services.walk_forward import build_walk_forward_windows
from app.services.walk_forward_runner import (
    WalkForwardExecutionInterrupted,
    execute_walk_forward,
)


class ReplayTakeProfitHistoricalRunnerError(RuntimeError):
    pass


class ReplayTakeProfitExperimentIdentityMismatch(
    ReplayTakeProfitHistoricalRunnerError
):
    pass


def verify_replay_take_profit_experiment_identity(
    *,
    experiment: dict[str, Any],
    plan: dict[str, Any],
) -> None:
    config = (
        dict(experiment.get("config_snapshot"))
        if isinstance(experiment.get("config_snapshot"), dict)
        else {}
    )
    identity = (
        dict(config.get("experiment_identity"))
        if isinstance(config.get("experiment_identity"), dict)
        else {}
    )
    stored = str(
        config.get("experiment_fingerprint") or ""
    ).strip()
    planned = str(
        plan.get("experiment_fingerprint") or ""
    ).strip()
    if not identity or not stored or not planned:
        raise ReplayTakeProfitExperimentIdentityMismatch(
            "Experiment identity or fingerprint is missing"
        )
    if (
        stored != planned
        or fingerprint_payload(identity) != stored
    ):
        raise ReplayTakeProfitExperimentIdentityMismatch(
            "Experiment fingerprint does not match frozen identity"
        )
    if experiment.get("candidate_id") is not None:
        raise ReplayTakeProfitExperimentIdentityMismatch(
            "Replay-derived historical experiment must not have candidate_id"
        )

    genome = config.get("genome")
    if not isinstance(genome, dict):
        raise ReplayTakeProfitExperimentIdentityMismatch(
            "Experiment frozen genome is missing"
        )
    genome_fingerprint = str(
        config.get("variant_genome_fingerprint") or ""
    )
    if (
        not genome_fingerprint
        or fingerprint_payload(genome) != genome_fingerprint
    ):
        raise ReplayTakeProfitExperimentIdentityMismatch(
            "Experiment frozen genome fingerprint does not match"
        )

    if (
        str(config.get("source_replay_run_id") or "")
        != str(
            plan["config_snapshot"]["source_replay_run_id"]
        )
    ):
        raise ReplayTakeProfitExperimentIdentityMismatch(
            "Replay source provenance does not match plan"
        )
    if config.get("variant_role") != plan.get("variant_role"):
        raise ReplayTakeProfitExperimentIdentityMismatch(
            "Replay historical variant role does not match plan"
        )

    validation = config.get("validation_protocol")
    execution = config.get("execution_protocol")
    if not isinstance(validation, dict):
        raise ReplayTakeProfitExperimentIdentityMismatch(
            "Experiment validation protocol is missing"
        )
    if not isinstance(execution, dict):
        raise ReplayTakeProfitExperimentIdentityMismatch(
            "Experiment execution protocol is missing"
        )


def _time(value: Any) -> datetime:
    if isinstance(value, datetime):
        parsed = value
    else:
        parsed = datetime.fromisoformat(
            str(value).replace("Z", "+00:00")
        )
    if parsed.tzinfo is None:
        parsed = parsed.replace(tzinfo=timezone.utc)
    return parsed.astimezone(timezone.utc)


def _d(value: Any) -> Decimal:
    return Decimal(str(value))


def _strategy_summary(
    summary: Any,
) -> dict[str, Any] | None:
    if not isinstance(summary, dict):
        return None
    strategy = summary.get("strategy")
    return dict(strategy) if isinstance(strategy, dict) else None


def _initial_results_from_persisted_windows(
    rows: list[dict[str, Any]],
) -> list[dict[str, Any]]:
    results = [
        dict(row["result"])
        for row in rows
        if isinstance(row.get("result"), dict)
    ]
    results.sort(
        key=lambda item: int(
            (item.get("window") or {}).get("index") or 0
        )
    )
    return results


def _comparison_rows(
    outcomes: list[dict[str, Any]],
) -> list[dict[str, Any]]:
    comparisons: list[dict[str, Any]] = []
    symbols = sorted(
        {
            str(row.get("symbol"))
            for row in outcomes
            if row.get("symbol")
        }
    )
    for symbol in symbols:
        baseline = next(
            (
                row
                for row in outcomes
                if (
                    row.get("symbol") == symbol
                    and row.get("variant_role") == "baseline"
                    and isinstance(row.get("strategy_summary"), dict)
                )
            ),
            None,
        )
        derived = next(
            (
                row
                for row in outcomes
                if (
                    row.get("symbol") == symbol
                    and row.get("variant_role")
                    == "derived_take_profit"
                    and isinstance(row.get("strategy_summary"), dict)
                )
            ),
            None,
        )
        if baseline is None or derived is None:
            continue

        base_summary = dict(baseline["strategy_summary"])
        derived_summary = dict(derived["strategy_summary"])

        def delta(key: str) -> str | None:
            left = base_summary.get(key)
            right = derived_summary.get(key)
            if left is None or right is None:
                return None
            return str(_d(right) - _d(left))

        comparisons.append(
            {
                "symbol": symbol,
                "baseline_experiment_id": baseline.get(
                    "experiment_id"
                ),
                "derived_experiment_id": derived.get(
                    "experiment_id"
                ),
                "baseline_take_profit_rr": baseline.get(
                    "variant_value"
                ),
                "derived_take_profit_rr": derived.get(
                    "variant_value"
                ),
                "baseline_strategy": base_summary,
                "derived_strategy": derived_summary,
                "derived_minus_baseline": {
                    "compound_return_pct": delta(
                        "compound_return_pct"
                    ),
                    "mean_return_pct": delta(
                        "mean_return_pct"
                    ),
                    "worst_max_drawdown_pct": delta(
                        "worst_max_drawdown_pct"
                    ),
                    "trade_count": (
                        int(derived_summary.get("trade_count") or 0)
                        - int(base_summary.get("trade_count") or 0)
                    ),
                    "wins": (
                        int(derived_summary.get("wins") or 0)
                        - int(base_summary.get("wins") or 0)
                    ),
                    "losses": (
                        int(derived_summary.get("losses") or 0)
                        - int(base_summary.get("losses") or 0)
                    ),
                    "win_rate_pct": delta("win_rate_pct"),
                    "profit_factor": delta("profit_factor"),
                },
            }
        )
    return comparisons


def _execution_history_bounds(
    *,
    validation: dict[str, Any],
    execution: dict[str, Any],
    interval_minutes: int,
) -> tuple[datetime, datetime]:
    windows = build_walk_forward_windows(
        evaluation_start=_time(validation["evaluation_start"]),
        evaluation_end=_time(validation["evaluation_end"]),
        train_days=int(validation["train_days"]),
        test_days=int(validation["test_days"]),
        purge_minutes=int(validation["purge_minutes"]),
        embargo_minutes=(
            int(validation["embargo_days"]) * 24 * 60
        ),
    )
    if not windows:
        raise ReplayTakeProfitHistoricalRunnerError(
            "Configured validation protocol produces no "
            "complete walk-forward windows"
        )

    history_candles = int(execution["history_candles"])
    benchmark_interval = int(
        validation["benchmark_interval_minutes"]
    )
    benchmark_lookback = int(
        validation["benchmark_sma_lookback"]
    )
    warmup_bars = max(
        history_candles,
        (
            benchmark_lookback + 5
            if interval_minutes == benchmark_interval
            else 0
        ),
    )
    required_start = (
        windows[0].test_start
        - timedelta(
            minutes=interval_minutes * (warmup_bars + 2)
        )
    )
    required_end = windows[-1].test_end
    return required_start, required_end


async def _assert_execution_history_coverage(
    *,
    plans: list[dict[str, Any]],
    settings: Settings,
) -> list[dict[str, Any]]:
    repository = create_backtest_repository(settings)
    checked: list[dict[str, Any]] = []
    blockers: list[str] = []

    symbol_plans: dict[str, dict[str, Any]] = {}
    for plan in plans:
        symbol_plans.setdefault(str(plan["symbol"]), plan)

    for symbol, plan in sorted(symbol_plans.items()):
        config = dict(plan["config_snapshot"])
        genome = dict(config["genome"])
        validation = dict(config["validation_protocol"])
        execution = dict(config["execution_protocol"])
        exchange = str(execution["market_data_provider"])
        requested_start = _time(validation["evaluation_start"])
        requested_end = _time(validation["evaluation_end"])
        timeframes = set(
            required_timeframes_for_genome(genome)
        )
        timeframes.add(
            int(validation["benchmark_interval_minutes"])
        )

        for interval in sorted(timeframes):
            bounds = await repository.get_historical_candle_bounds(
                exchange=exchange,
                symbol=symbol,
                interval_minutes=interval,
            )
            if bounds is None:
                blockers.append(
                    f"{symbol} {interval}m missing"
                )
                checked.append(
                    {
                        "symbol": symbol,
                        "interval_minutes": interval,
                        "status": "missing",
                    }
                )
                continue

            first = _time(bounds["first_open_time"])
            last_end = (
                _time(bounds["last_open_time"])
                + timedelta(minutes=interval)
            )
            required_start, required_end = (
                _execution_history_bounds(
                    validation=validation,
                    execution=execution,
                    interval_minutes=interval,
                )
            )
            full = (
                first <= required_start
                and last_end >= required_end
            )
            checked.append(
                {
                    "symbol": symbol,
                    "interval_minutes": interval,
                    "status": (
                        "execution_coverage"
                        if full
                        else "partial_coverage"
                    ),
                    "first_open_time": first.isoformat(),
                    "last_candle_end": last_end.isoformat(),
                    "configured_start": requested_start.isoformat(),
                    "configured_end": requested_end.isoformat(),
                    "required_execution_start": (
                        required_start.isoformat()
                    ),
                    "required_execution_end": (
                        required_end.isoformat()
                    ),
                }
            )
            if not full:
                blockers.append(
                    f"{symbol} {interval}m "
                    f"coverage={first.isoformat()}.."
                    f"{last_end.isoformat()} "
                    f"required_execution="
                    f"{required_start.isoformat()}.."
                    f"{required_end.isoformat()} "
                    f"configured={requested_start.isoformat()}.."
                    f"{requested_end.isoformat()}"
                )

    if blockers:
        raise ReplayTakeProfitHistoricalRunnerError(
            "Historical coverage preflight failed; "
            "the configured full validation range will not be "
            "silently clamped: "
            + " | ".join(blockers)
        )
    return checked


async def run_replay_take_profit_historical(
    *,
    replay_run_id: UUID,
    settings: Settings,
    symbols: Iterable[str] = DEFAULT_SYMBOLS,
    prepared_cache_dir: str = (
        "/tmp/tradingcenter-prepared-cache"
    ),
    rebuild_prepared_cache: bool = False,
    workers: int = 1,
) -> dict[str, Any]:
    if (
        settings.database_backend.strip().lower() != "postgres"
        or not settings.database_url.strip()
    ):
        raise ReplayTakeProfitHistoricalRunnerError(
            "Replay historical execution requires PostgreSQL"
        )

    analysis_repository = PostgresLearningAnalysisRepository(
        database_url=settings.database_url
    )
    research_repository = PostgresResearchResultsRepository(
        database_url=settings.database_url
    )
    replay_row = await analysis_repository.get_analysis_run(
        run_id=replay_run_id
    )
    if replay_row is None:
        raise ReplayTakeProfitHistoricalRunnerError(
            f"Replay analysis run not found: {replay_run_id}"
        )
    replay_result = replay_row.get("result_json")
    if not isinstance(replay_result, dict):
        raise ReplayTakeProfitHistoricalRunnerError(
            "Replay analysis result_json is invalid"
        )

    plans = build_replay_take_profit_historical_plans(
        replay_run_id=replay_run_id,
        replay_result=replay_result,
        settings=settings,
        symbols=symbols,
    )
    replay_fingerprint = fingerprint_source_result(replay_result)
    coverage_preflight = await _assert_execution_history_coverage(
        plans=plans,
        settings=settings,
    )
    outcomes: list[dict[str, Any]] = []

    for plan in plans:
        fingerprint = str(plan["experiment_fingerprint"])
        async with research_repository.experiment_execution_lock(
            fingerprint=fingerprint
        ) as lease:
            if not lease.acquired:
                outcomes.append(
                    {
                        "symbol": plan["symbol"],
                        "variant_role": plan["variant_role"],
                        "variant_value": plan["variant_value"],
                        "status": "skipped_active_execution",
                        "experiment_fingerprint": fingerprint,
                    }
                )
                continue

            experiment, created = (
                await research_repository
                .create_idempotent_experiment_locked(
                    lease=lease,
                    plan=plan,
                )
            )
            experiment_id = UUID(str(experiment["id"]))
            status = str(experiment.get("status") or "")

            resumable = (not created) and status in {
                "running",
                "interrupted",
            }
            if not created and not resumable:
                if status == "completed":
                    reason = "completed"
                elif status == "failed":
                    reason = "failed_requires_explicit_retry"
                else:
                    reason = f"unsupported_status_{status or 'unknown'}"
                existing_strategy = _strategy_summary(
                    experiment.get("summary")
                )
                outcomes.append(
                    {
                        "symbol": plan["symbol"],
                        "variant_role": plan["variant_role"],
                        "variant_value": plan["variant_value"],
                        "status": f"skipped_{reason}",
                        "experiment_id": str(experiment_id),
                        "experiment_fingerprint": fingerprint,
                        "strategy_summary": existing_strategy,
                    }
                )
                continue

            try:
                verify_replay_take_profit_experiment_identity(
                    experiment=experiment,
                    plan=plan,
                )
            except ReplayTakeProfitExperimentIdentityMismatch as exc:
                await research_repository.mark_experiment_status(
                    experiment_id=experiment_id,
                    status="failed",
                    error_metadata={
                        "reason": (
                            "replay_take_profit_experiment_identity_mismatch"
                        ),
                        "type": type(exc).__name__,
                        "message": str(exc)[:2000],
                    },
                )
                raise

            config = dict(experiment["config_snapshot"])
            validation = dict(config["validation_protocol"])
            execution = dict(config["execution_protocol"])
            frozen_genome = dict(config["genome"])

            persisted_windows = (
                await research_repository.get_experiment_windows(
                    experiment_id=experiment_id
                )
                if resumable
                else []
            )
            initial_results = _initial_results_from_persisted_windows(
                persisted_windows
            )

            async def ownership_check() -> None:
                try:
                    await (
                        research_repository
                        .assert_execution_lease_alive(
                            lease=lease
                        )
                    )
                except ResearchResultsRepositoryError as exc:
                    raise WalkForwardExecutionInterrupted(
                        "Execution ownership connection was lost"
                    ) from exc

            print(
                "replay_take_profit_historical "
                f"action={'resume' if resumable else 'start'} "
                f"experiment_id={experiment_id} "
                f"symbol={plan['symbol']} "
                f"variant_role={plan['variant_role']} "
                f"take_profit_rr={plan['variant_value']} "
                f"workers={workers} "
                f"checkpoint_windows={len(initial_results)} "
                f"fingerprint={fingerprint}",
                flush=True,
            )

            report = await execute_walk_forward(
                settings=settings,
                symbol=str(validation["symbol"]),
                lineage=str(experiment["lineage"]),
                genome=frozen_genome,
                evaluation_start=validation["evaluation_start"],
                evaluation_end=validation["evaluation_end"],
                train_days=int(validation["train_days"]),
                test_days=int(validation["test_days"]),
                purge_minutes=int(validation["purge_minutes"]),
                embargo_days=int(validation["embargo_days"]),
                benchmark_interval_minutes=int(
                    validation["benchmark_interval_minutes"]
                ),
                benchmark_sma_lookback=int(
                    validation["benchmark_sma_lookback"]
                ),
                structure_cache_mode=str(
                    validation["structure_cache_mode"]
                ),
                execution_protocol=execution,
                backtest_mode=str(experiment["mode"]),
                workers=workers,
                prepared_cache_dir=prepared_cache_dir,
                rebuild_prepared_cache=rebuild_prepared_cache,
                research_repository=research_repository,
                research_experiment_id=experiment_id,
                strict_persistence=True,
                initial_results=initial_results,
                ownership_check=ownership_check,
                selection_trial_count=max(
                    1,
                    sum(
                        1
                        for candidate_plan in plans
                        if candidate_plan["symbol"] == plan["symbol"]
                    ),
                ),
            )
            outcomes.append(
                {
                    "symbol": plan["symbol"],
                    "variant_role": plan["variant_role"],
                    "variant_value": plan["variant_value"],
                    "status": "completed",
                    "experiment_id": str(experiment_id),
                    "experiment_fingerprint": fingerprint,
                    "window_count": report["summary"]["window_count"],
                    "compound_return_pct": report["summary"][
                        "strategy"
                    ]["compound_return_pct"],
                    "trade_count": report["summary"][
                        "strategy"
                    ]["trade_count"],
                    "strategy_summary": dict(
                        report["summary"]["strategy"]
                    ),
                }
            )

    return {
        "source_replay_run_id": str(replay_run_id),
        "source_replay_result_fingerprint": replay_fingerprint,
        "plan_count": len(plans),
        "coverage_preflight": coverage_preflight,
        "outcomes": outcomes,
        "symbol_comparisons": _comparison_rows(outcomes),
        "historical_validation_started": False,
        "evidence_policy_started": False,
        "candidate_created": False,
        "strategy_version_created": False,
        "paper_mutated": False,
        "promotion_started": False,
    }
