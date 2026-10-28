from __future__ import annotations

import argparse
import asyncio
from datetime import datetime
from decimal import Decimal
from typing import Any

from app.config import get_settings
from app.services.automatic_champion_rollback import (
    AutomaticChampionRollbackError,
    PostgresAutomaticChampionRollbackRepository,
)
from app.services.champion_health_repository import (
    PostgresChampionHealthRepository,
)
from app.services.champion_health_halt import (
    ChampionHealthHaltError,
    PostgresChampionHealthHaltRepository,
)
from app.services.market_regime import classify_point_in_time_regime
from app.services.paper_activation import (
    PaperActivationError,
    PostgresPaperActivationRepository,
)
from app.services.paper_feature_history import (
    build_point_in_time_feature_history,
)
from app.services.backtest_fees import paper_spot_fee
from app.services.paper_activation import champion_max_holding_minutes
from app.services.paper_research_exits import paper_atr_trail
from app.services.paper_shadow_ledger import (
    SIDES,
    LedgerParams,
    side_account_id,
    step_side,
)
from app.services.paper_shadow import (
    SHADOW_LEDGER_EVALUATOR_VERSION,
    PaperShadowError,
    PostgresPaperShadowRepository,
    evaluate_shadow_signal,
    observation_bucket,
)
from app.services.postgres_repositories import (
    PostgresColonyRepository,
)
from app.services.promotion_gate import (
    PostgresPromotionGateRepository,
    PromotionGateError,
)
from app.services.market_data.adapter import create_market_data_adapter
from app.services.repository_factory import (
    create_intelligence_repository,
    create_market_data_repository,
    create_quant_repository,
)
from app.services.research_history_runtime import (
    research_history_requirement,
    research_history_snapshots,
)


async def _research_history_run(
    *,
    genome: dict[str, Any],
    symbol: str,
    exchange: str,
    intelligence_run: dict[str, Any],
    settings: Any,
    sources: dict[str, Any],
    cache: dict[tuple[Any, ...], Any],
) -> dict[str, Any]:
    """The run a genome is evaluated on: its research history, as in PAPER.

    A rule-spec genome with research_history_candles sees its timeframes
    recomputed on that window as of the Intelligence run, exactly as the
    colony does for the same genome; everyone else sees the shared run.
    """
    try:
        requirement = research_history_requirement(
            genome,
            runtime_history_candles=settings.quant_history_candles,
        )
    except ValueError:
        return intelligence_run
    if requirement is None:
        return intelligence_run
    if not sources:
        sources.update(
            quant_repository=create_quant_repository(settings),
            market_data=create_market_data_adapter(settings),
            market_repository=create_market_data_repository(settings),
        )
    quant_context = dict(intelligence_run.get("quant_context") or {})
    quant_context[symbol], audit = await research_history_snapshots(
        requirement=requirement,
        symbol=symbol,
        exchange=exchange,
        runtime_snapshots=quant_context.get(symbol) or {},
        min_candles=settings.quant_min_candles,
        as_of=intelligence_run["completed_at"],
        cache=cache,
        **sources,
    )
    return {
        **intelligence_run,
        "quant_context": quant_context,
        "research_history": {symbol: audit},
    }


async def step_shadow_ledger(
    *,
    repository: Any,
    run: dict[str, Any],
    intelligence_run: dict[str, Any],
    inputs: dict[str, dict[str, Any]],
    settings: Any,
) -> int:
    """One ledger step per side for this Intelligence run (S4 step A).

    Both sides step on the same decisions the observation recorded; a side
    whose step for this run exists is skipped, so a repeated cycle never
    trades twice."""
    now = intelligence_run["completed_at"]
    exchange = str(
        intelligence_run.get("exchange") or settings.market_data_provider
    ).lower()
    fee = paper_spot_fee(settings)
    steps = 0
    for side in SIDES:
        decisions = inputs[side]["decisions"]
        if not decisions:
            continue
        genome = run[f"{side}_config"] or {}
        latest = await repository.latest_ledger_step(
            paper_shadow_run_id=run["id"], side=side
        )
        if latest is not None and str(latest["intelligence_run_id"]) == str(
            intelligence_run["id"]
        ):
            continue
        if latest is not None and latest["stepped_at"] >= now:
            continue
        state = latest["state"] if latest is not None else None
        params = LedgerParams(
            birth_capital_usd=Decimal(str(settings.agent_birth_capital_usd)),
            fee_bps=fee.fee_bps,
            fee_source=fee.source,
            slippage_bps=Decimal(str(getattr(settings, "paper_slippage_bps", 0))),
            max_holding_minutes=champion_max_holding_minutes(
                genome=genome,
                trading_style=str(genome.get("trading_style") or "day").lower(),
                day_max_hold_minutes=settings.day_max_hold_minutes,
                swing_max_hold_minutes=settings.swing_max_hold_minutes,
            ),
            risk_classes_enabled=bool(
                getattr(settings, "paper_risk_classes_enabled", False)
            ),
            partial_exit_enabled=bool(
                getattr(settings, "paper_research_partial_exit_enabled", False)
            ),
        )
        high_water: dict[str, Decimal | None] = {}
        try:
            trail = paper_atr_trail(
                genome, partial_exit_enabled=params.partial_exit_enabled
            )
        except ValueError:
            trail = None
        if trail is not None and state:
            for symbol, position in (state.get("positions") or {}).items():
                high_water[symbol] = await repository.ledger_candle_high_water(
                    exchange=exchange,
                    symbol=symbol,
                    base_interval_minutes=trail["base_interval_minutes"],
                    opened_at=datetime.fromisoformat(position["opened_at"]),
                    now=now,
                )
        new_state, events = step_side(
            state=state,
            params=params,
            genome=genome,
            strategy_version_id=run[f"{side}_strategy_version_id"],
            account_id=side_account_id(run["id"], side),
            now=now,
            decisions=decisions,
            snapshots=inputs[side]["snapshots"],
            candle_high_water=high_water,
        )
        steps += int(
            await repository.record_ledger_step(
                paper_shadow_run_id=run["id"],
                side=side,
                strategy_version_id=run[f"{side}_strategy_version_id"],
                intelligence_run_id=intelligence_run["id"],
                stepped_at=now,
                state=new_state,
                events=events,
            )
        )
    return steps


async def promote_validated_candidates(settings: Any) -> list[dict[str, Any]]:
    """Autonomous chain: validated candidates become Challengers here, with
    the system's decision (AUTONOMOUS_CHALLENGER_PROMOTION_ENABLED)."""
    if not getattr(settings, "autonomous_challenger_promotion_enabled", False):
        return []
    from app.services.operator_manual_challenger import (
        OperatorManualChallengerError,
        PostgresOperatorManualChallengerService,
    )

    service = PostgresOperatorManualChallengerService(
        database_url=settings.database_url
    )
    limit = int(getattr(settings, "autonomous_challenger_max_per_cycle", 1))
    out: list[dict[str, Any]] = []
    for candidate in await service.list_promotable_candidates(limit=limit):
        try:
            result = await service.promote_autonomously(candidate_id=candidate["id"])
        except OperatorManualChallengerError as exc:
            out.append({"candidate_id": str(candidate["id"]), "status": "refused", "reason": str(exc)[:200]})
            continue
        out.append({"candidate_id": str(candidate["id"]), "status": "promoted" if result.get("created") else "exists",
                    "challenger_id": result.get("challenger_id")})
        print(
            "[paper-shadow] autonomous challenger "
            f"candidate={candidate.get('lineage')} challenger={result.get('challenger_id')}",
            flush=True,
        )
    return out


async def run_paper_shadow_cycle() -> dict[str, Any]:
    settings = get_settings()
    if not settings.paper_shadow_enabled:
        return {
            "champion_ready": 0,
            "runs_started": 0,
            "observations": 0,
            "runs_completed": 0,
            "promotion_decisions": 0,
            "champion_health_halts_registered": 0,
            "automatic_rollbacks_registered": 0,
            "pending_activations_created": 0,
            "champion_health_status": "NOT_EVALUATED",
        }
    if settings.database_backend != "postgres":
        raise PaperShadowError(
            "PAPER Shadow requires DATABASE_BACKEND=postgres"
        )

    repository = PostgresPaperShadowRepository(
        database_url=settings.database_url
    )
    feature_repository = PostgresColonyRepository(
        database_url=settings.database_url
    )
    autonomous_promotions = await promote_validated_candidates(settings)
    champion = await repository.ensure_incumbent_champion()
    if champion is None:
        return {
            "champion_ready": 0,
            "runs_started": 0,
            "observations": 0,
            "runs_completed": 0,
            "promotion_decisions": 0,
            "champion_health_halts_registered": 0,
            "automatic_rollbacks_registered": 0,
            "pending_activations_created": 0,
            "champion_health_status": "NOT_EVALUATED",
        }

    intelligence_repository = create_intelligence_repository(settings)
    intelligence_run = (
        await intelligence_repository.get_latest_completed_run()
    )

    observations = 0
    ledger_steps = 0
    history_sources: dict[str, Any] = {}
    history_cache: dict[tuple[Any, ...], Any] = {}
    active_runs = await repository.list_active_runs()
    if intelligence_run is not None:
        available_symbols = {
            str(symbol).upper()
            for symbol in (intelligence_run.get("symbols") or [])
        }
        for run in active_runs:
            completed_at = intelligence_run.get("completed_at")
            run_created_at = run.get("created_at")
            if (
                completed_at is None
                or run_created_at is None
                or completed_at <= run_created_at
            ):
                continue

            config = run.get("config_snapshot") or {}
            ledger_inputs: dict[str, dict[str, Any]] = {
                "champion": {"decisions": {}, "snapshots": {}},
                "challenger": {"decisions": {}, "snapshots": {}},
            }
            configured_symbols = [
                str(symbol).upper()
                for symbol in (
                    config.get("symbols")
                    or settings.market_data_symbol_list
                )
            ]
            for symbol in configured_symbols:
                if symbol not in available_symbols:
                    continue
                quant_context = (
                    intelligence_run.get("quant_context") or {}
                )
                snapshots = quant_context.get(symbol) or {}
                if not isinstance(snapshots, dict) or not snapshots:
                    continue

                exchange = str(
                    intelligence_run.get("exchange")
                    or settings.market_data_provider
                ).lower()
                champion_history = (
                    await build_point_in_time_feature_history(
                        repository=feature_repository,
                        genome=run["champion_config"],
                        symbol=symbol,
                        exchange=exchange,
                        intelligence_run=intelligence_run,
                        audit_context={
                            "runtime_context": "paper_shadow",
                            "shadow_role": "champion",
                            "paper_shadow_run_id": str(run["id"]),
                        },
                    )
                )
                challenger_history = (
                    await build_point_in_time_feature_history(
                        repository=feature_repository,
                        genome=run["challenger_config"],
                        symbol=symbol,
                        exchange=exchange,
                        intelligence_run=intelligence_run,
                        audit_context={
                            "runtime_context": "paper_shadow",
                            "shadow_role": "challenger",
                            "paper_shadow_run_id": str(run["id"]),
                        },
                    )
                )
                champion_run = await _research_history_run(
                    genome=run["champion_config"],
                    symbol=symbol,
                    exchange=exchange,
                    intelligence_run=intelligence_run,
                    settings=settings,
                    sources=history_sources,
                    cache=history_cache,
                )
                champion_decision = evaluate_shadow_signal(
                    genome=run["champion_config"],
                    symbol=symbol,
                    intelligence_run=champion_run,
                    feature_history_result=champion_history,
                    runtime_score_normalization=(
                        settings.paper_score_normalization_policy
                    ),
                )
                challenger_run = await _research_history_run(
                    genome=run["challenger_config"],
                    symbol=symbol,
                    exchange=exchange,
                    intelligence_run=intelligence_run,
                    settings=settings,
                    sources=history_sources,
                    cache=history_cache,
                )
                challenger_decision = evaluate_shadow_signal(
                    genome=run["challenger_config"],
                    symbol=symbol,
                    intelligence_run=challenger_run,
                    feature_history_result=challenger_history,
                    runtime_score_normalization=(
                        settings.paper_score_normalization_policy
                    ),
                )
                for side, decision, side_run in (
                    ("champion", champion_decision, champion_run),
                    ("challenger", challenger_decision, challenger_run),
                ):
                    ledger_inputs[side]["decisions"][symbol] = decision
                    ledger_inputs[side]["snapshots"][symbol] = (
                        (side_run.get("quant_context") or {}).get(symbol)
                        or {}
                    )
                market_regime = classify_point_in_time_regime(
                    snapshots
                )
                inserted = await repository.append_observation_if_new(
                    paper_shadow_run_id=run["id"],
                    intelligence_run_id=intelligence_run["id"],
                    observed_at=intelligence_run["completed_at"],
                    # Daily Shadow: one observation per symbol per day.
                    bucket=observation_bucket(
                        config, intelligence_run["completed_at"]
                    ),
                    symbol=symbol,
                    market_regime=market_regime,
                    champion_decision=champion_decision,
                    challenger_decision=challenger_decision,
                    cost_snapshot={
                        "shared_intelligence_run_cost_usd": str(
                            intelligence_run.get(
                                "total_ai_cost_usd"
                            )
                            or "0"
                        ),
                        "additional_ai_cost_usd": "0",
                    },
                    provenance={
                        "intelligence_run_id": str(
                            intelligence_run["id"]
                        ),
                        "execution_authority": False,
                        "additional_ai_provider_calls": 0,
                        "same_market_input": True,
                        "feature_input_parity_version": (
                            "paper-shadow-feature-parity-v1"
                        ),
                    },
                )
                observations += int(inserted)
            if settings.paper_shadow_ledger_enabled:
                try:
                    ledger_steps += await step_shadow_ledger(
                        repository=repository,
                        run=run,
                        intelligence_run=intelligence_run,
                        inputs=ledger_inputs,
                        settings=settings,
                    )
                except Exception as exc:  # noqa: BLE001 - never blocks Shadow
                    print(
                        "[paper-shadow] ledger_error "
                        f"run={run['id']} {type(exc).__name__}: {exc}",
                        flush=True,
                    )

    completed = 0
    active_runs = await repository.list_active_runs()
    ledger_gate = bool(
        getattr(settings, "paper_shadow_ledger_gate_enabled", False)
    )
    for run in active_runs:
        config: dict[str, Any] = run.get("config_snapshot") or {}
        ledger: dict[str, Any] | None = None
        if ledger_gate:
            # S4 step B: the run completes only once its ledger is ready
            # (90 days and the contract's trades, a failed side at once,
            # or the 180-day cap), so the 90 days are never restarted.
            ledger = await repository.shadow_ledger_evidence(
                paper_shadow_run_id=run["id"],
                challenger_strategy_version_id=run[
                    "challenger_strategy_version_id"
                ],
            )
            if not ledger.get("ready"):
                continue
        result = await repository.build_result_if_ready(
            paper_shadow_run_id=run["id"],
            forward_horizon_minutes=int(
                config.get(
                    "forward_horizon_minutes",
                    settings.paper_shadow_forward_horizon_minutes,
                )
            ),
            min_observations=int(
                config.get(
                    "min_observations",
                    settings.paper_shadow_min_observations,
                )
            ),
        )
        if result is None:
            continue
        if ledger is not None:
            result["comparison_metrics"]["shadow_ledger"] = ledger
            result["provenance"]["shadow_ledger_gate"] = ledger["version"]
            result["evaluator_version"] = SHADOW_LEDGER_EVALUATOR_VERSION
        await repository.complete_run(
            paper_shadow_run_id=run["id"],
            result=result,
        )
        completed += 1

    reconciled = await repository.reconcile_missing_completions()
    if reconciled:
        print(
            f"[paper-shadow] reconciled_missing_completions={reconciled}",
            flush=True,
        )

    promotion_decisions = 0
    if settings.paper_promotion_gate_enabled:
        gate = PostgresPromotionGateRepository(
            database_url=settings.database_url
        )
        while promotion_decisions < 100:
            decision = await gate.evaluate_next(ledger_gate=ledger_gate)
            if decision is None:
                break
            promotion_decisions += 1

    champion_health_status = "NOT_EVALUATED"
    try:
        health_repository = PostgresChampionHealthRepository(
            database_url=settings.database_url
        )
        health = await health_repository.get_current_health()
        champion_health_status = str(
            health.get("status") or "UNKNOWN"
        )
    except Exception as exc:
        champion_health_status = (
            f"UNAVAILABLE:{type(exc).__name__}"
        )

    champion_health_halts_registered = 0
    health_halt_result: dict[str, Any] | None = None
    if settings.paper_champion_health_halt_enabled:
        health_halt_repository = (
            PostgresChampionHealthHaltRepository(
                database_url=settings.database_url
            )
        )
        health_halt_result = (
            await health_halt_repository.evaluate_current(
                apply=True
            )
        )
        champion_health_halts_registered = int(
            health_halt_result.get("applied") is True
        )
        exact_health = health_halt_result.get("health")
        if isinstance(exact_health, dict):
            champion_health_status = str(
                exact_health.get("status") or champion_health_status
            )

    automatic_rollbacks_registered = 0
    if settings.paper_automatic_rollback_enabled:
        rollback_repository = (
            PostgresAutomaticChampionRollbackRepository(
                database_url=settings.database_url
            )
        )
        rollback_result = await rollback_repository.evaluate_current(
            apply=True,
            trigger_evidence=(
                health_halt_result
                if (
                    isinstance(health_halt_result, dict)
                    and health_halt_result.get("applied") is True
                )
                else None
            ),
        )
        automatic_rollbacks_registered = int(
            rollback_result.get("applied") is True
        )

    pending_activations_created = 0
    if settings.paper_champion_activation_enabled:
        activation_repository = PostgresPaperActivationRepository(
            database_url=settings.database_url
        )
        activation = (
            await activation_repository.ensure_pending_for_current_champion()
        )
        pending_activations_created = int(
            activation is not None
            and activation.get("created") is True
        )

    champion = await repository.ensure_incumbent_champion()
    started = None
    if champion is not None:
        started = await repository.start_next_shadow_run(
            champion_strategy_version_id=champion["id"],
            symbols=settings.market_data_symbol_list,
            forward_horizon_minutes=(
                settings.paper_shadow_forward_horizon_minutes
            ),
            min_observations=settings.paper_shadow_min_observations,
        )

    return {
        "champion_ready": int(champion is not None),
        "runs_started": int(started is not None),
        "observations": observations,
        "ledger_steps": ledger_steps,
        "runs_completed": completed,
        "promotion_decisions": promotion_decisions,
        "champion_health_halts_registered": (
            champion_health_halts_registered
        ),
        "automatic_rollbacks_registered": (
            automatic_rollbacks_registered
        ),
        "pending_activations_created": pending_activations_created,
        "autonomous_promotions": len(autonomous_promotions),
        "champion_health_status": champion_health_status,
    }


async def run_forever() -> None:
    settings = get_settings()
    print(
        "[paper-shadow] started "
        f"enabled={settings.paper_shadow_enabled} "
        f"poll_seconds={settings.paper_shadow_poll_seconds} "
        f"horizon_minutes={settings.paper_shadow_forward_horizon_minutes} "
        f"min_observations={settings.paper_shadow_min_observations} "
        f"promotion_gate={settings.paper_promotion_gate_enabled} "
        f"activation_registry="
        f"{settings.paper_champion_activation_enabled} "
        f"automatic_rollback="
        f"{settings.paper_automatic_rollback_enabled} "
        f"champion_health_halt="
        f"{settings.paper_champion_health_halt_enabled} "
        f"champion_execution="
        f"{settings.paper_champion_execution_enabled} "
        "execution_authority=false",
        flush=True,
    )
    while True:
        try:
            result = await run_paper_shadow_cycle()
            if settings.paper_shadow_enabled:
                print(
                    "[paper-shadow] cycle "
                    f"champion_ready={result['champion_ready']} "
                    f"started={result['runs_started']} "
                    f"observations={result['observations']} "
                    f"ledger_steps={result.get('ledger_steps', 0)} "
                    f"completed={result['runs_completed']} "
                    f"promotion_decisions="
                    f"{result['promotion_decisions']} "
                    f"champion_health_halts_registered="
                    f"{result['champion_health_halts_registered']} "
                    f"automatic_rollbacks_registered="
                    f"{result['automatic_rollbacks_registered']} "
                    f"pending_activations_created="
                    f"{result['pending_activations_created']} "
                    f"champion_health="
                    f"{result['champion_health_status']} "
                    "execution_authority=false",
                    flush=True,
                )
        except (
            PaperShadowError,
            PromotionGateError,
            PaperActivationError,
            AutomaticChampionRollbackError,
            ChampionHealthHaltError,
        ) as exc:
            print(
                f"[paper-shadow] processing_error={exc}",
                flush=True,
            )
        except Exception as exc:
            print(
                f"[paper-shadow] unexpected_error="
                f"{type(exc).__name__}: {exc}",
                flush=True,
            )

        await asyncio.sleep(settings.paper_shadow_poll_seconds)


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument(
        "--once",
        action="store_true",
        help="Run one PAPER Shadow cycle and exit",
    )
    args = parser.parse_args()

    if args.once:
        result = asyncio.run(run_paper_shadow_cycle())
        print(
            "[paper-shadow] once "
            f"champion_ready={result['champion_ready']} "
            f"started={result['runs_started']} "
            f"observations={result['observations']} "
            f"completed={result['runs_completed']} "
            f"promotion_decisions={result['promotion_decisions']} "
            f"champion_health_halts_registered="
            f"{result['champion_health_halts_registered']} "
            f"automatic_rollbacks_registered="
            f"{result['automatic_rollbacks_registered']} "
            f"pending_activations_created="
            f"{result['pending_activations_created']} "
            "execution_authority=false",
            flush=True,
        )
        return

    asyncio.run(run_forever())


if __name__ == "__main__":
    main()
