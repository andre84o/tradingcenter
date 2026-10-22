"""Validation of Agent #1 autonomous-trader children (research runner only).

Runs in ``tradingcenter-research-runner.service`` when
``AGENT1_AUTONOMOUS_VALIDATION_ENABLED=true`` and the runner is idle
(candidate validation and closed-learning evolution keep priority). One
queued ``autonomous_trader_validation_runs`` row is validated with the
exact machinery of the parameter-genome track
(``autonomous_parameter_evolution``): purged walk-forward on a discovery
half, the conservative winner per symbol, a holdout re-run of parent and
winner only, paired-window and risk-adjusted comparison, the challenger
eligibility gate and Evidence Policy v1. Experiments are fingerprinted by
execution semantics, so an unchanged parent is never re-run.

Authority: research only. A VALIDATED child is *not* activated; activation
and rollback are explicit operator commands
(``scripts/autonomous_trader_generation.py``) until a per-agent PAPER
Shadow exists.
"""

from __future__ import annotations

from copy import deepcopy
from typing import Any, Awaitable, Callable
from uuid import UUID

from app.config import Settings
from app.domain.models import BacktestMode
from app.services.autonomous_parameter_evolution import (
    BASELINE_VARIANT_KEY,
    _periods,
    _run_experiment,
    compare_holdout,
    connect_evidence_policy,
    select_discovery_winner,
    variant_strategy_version,
)
from app.services.autonomous_trader import (
    AUTONOMOUS_TRADER_RESEARCH_LINEAGE,
    AUTONOMOUS_TRADER_STRATEGY_TYPE,
    validate_autonomous_genome,
)
from app.services.autonomous_trader_repository import (
    PostgresAutonomousTraderRepository,
)
from app.services.experiment_validation_protocol import (
    build_historical_validation_protocol,
)
from app.services.knowledge_bank import canonical_fingerprint
from app.services.walk_forward_runner import (
    build_walk_forward_execution_protocol,
    execute_walk_forward,
)

VALIDATION_PROTOCOL_VERSION = "agent1-autonomous-validation-v1"
EVIDENCE_SUPPORTED = "EVIDENCE_SUPPORTED"
RETRYABLE_PREFLIGHT_PREFIX = "[retryable-preflight]"


def _is_retryable_preflight_error(exc: Exception) -> bool:
    """Retry only transient failures before historical experiments start."""
    return isinstance(exc, (ConnectionError, TimeoutError))



class AutonomousTraderValidationBlocked(RuntimeError):
    pass


def build_validation_plan(
    *,
    run: dict[str, Any],
    parent: dict[str, Any],
    children: list[dict[str, Any]],
    settings: Settings,
) -> dict[str, Any]:
    """Plan in the shape the parameter-genome helpers consume."""
    parent_genome = deepcopy(parent["genome"])
    parent_fp = canonical_fingerprint(parent_genome)
    if parent_fp != parent["genome_fingerprint"]:
        raise AutonomousTraderValidationBlocked("parent genome drifted")
    if validate_autonomous_genome(parent_genome):
        raise AutonomousTraderValidationBlocked("parent genome is invalid")
    lineage = AUTONOMOUS_TRADER_RESEARCH_LINEAGE
    variants = []
    for child in children:
        genome = deepcopy(child["genome"])
        fingerprint = canonical_fingerprint(genome)
        if fingerprint != child["genome_fingerprint"]:
            raise AutonomousTraderValidationBlocked("child genome drifted")
        if str(child.get("parent_version_id")) != str(parent["id"]):
            raise AutonomousTraderValidationBlocked(
                "child does not descend from the run's parent"
            )
        errors = validate_autonomous_genome(genome)
        if errors:
            raise AutonomousTraderValidationBlocked(
                f"child genome is invalid: {errors[:5]}"
            )
        diff = child.get("diff") or []
        if len(diff) != 1:
            raise AutonomousTraderValidationBlocked(
                "each child must change exactly one parameter"
            )
        path = str(diff[0]["path"])
        variants.append(
            {
                "variant_key": fingerprint[:16],
                # A label, not a number: the shared selection then breaks
                # ties by this string after the worst-symbol delta.
                "value": f"{path}={diff[0]['child']}",
                "genome": genome,
                "genome_fingerprint": fingerprint,
                "strategy_version": variant_strategy_version(
                    lineage, fingerprint
                ),
                "mutation": {
                    "parameter": path,
                    "parent_value": diff[0]["parent"],
                    "child_value": diff[0]["child"],
                    "changed_paths": [path],
                },
                "version_id": str(child["id"]),
            }
        )
    if not variants:
        raise AutonomousTraderValidationBlocked("run has no children")
    symbols = list(dict.fromkeys(settings.market_data_symbol_list))
    if not symbols:
        raise AutonomousTraderValidationBlocked("no symbols configured")
    try:
        periods = _periods(settings)
    except Exception as exc:  # parameter track raises its own block type
        raise AutonomousTraderValidationBlocked(str(exc)) from exc
    protocols = {
        stage: {
            symbol: build_historical_validation_protocol(
                settings=settings,
                symbol=symbol,
                evaluation_start=period["evaluation_start"],
                evaluation_end=period["evaluation_end"],
            )
            for symbol in symbols
        }
        for stage, period in periods.items()
    }
    core = {
        "protocol_version": VALIDATION_PROTOCOL_VERSION,
        "candidate_id": str(run["id"]),
        "hypothesis_identity_fingerprint": run["hypothesis_fingerprint"],
        "lineage": lineage,
        "strategy_type": AUTONOMOUS_TRADER_STRATEGY_TYPE,
        "agent_id": str(run["agent_id"]),
        "parent": {
            "source": "agent1_active_genome",
            "version_id": str(parent["id"]),
            "generation": int(parent["generation"]),
            "genome": parent_genome,
            "genome_fingerprint": parent_fp,
            "strategy_version": variant_strategy_version(lineage, parent_fp),
        },
        "mutation": {
            "kind": (run.get("hypothesis") or {}).get("kind"),
            "parent_value": "parent",
        },
        "variants": variants,
        "symbols": symbols,
        "periods": periods,
        "validation_protocols": protocols,
        "execution_protocol": build_walk_forward_execution_protocol(settings),
        "backtest_mode": BacktestMode.FAITHFUL.value,
        "selection_trial_count": len(variants),
        "one_parameter_per_child": True,
        "same_costs_data_protocol_for_parent_and_child": True,
        "purged_walk_forward_required": True,
        "provider_calls_required": 0,
    }
    return {
        **core,
        "plan_fingerprint": canonical_fingerprint(core),
        "evolution_run_id": str(run["id"]),
        "authority": {
            "paper_activation": False,
            "live_authority": False,
            "risk_policy_mutation_allowed": False,
        },
    }


async def validate_children(
    *,
    plan: dict[str, Any],
    settings: Settings,
    research_results_repository: Any,
    learning_repository: Any,
    evidence_repository: Any,
    executor: Callable[..., Awaitable[dict[str, Any]]],
) -> dict[str, Any]:
    """Discovery -> selection -> holdout -> comparison -> Evidence Policy."""

    async def run(stage: str, symbol: str, variant: dict | None, trials: int):
        return await _run_experiment(
            plan=plan,
            stage=stage,
            symbol=symbol,
            variant=variant,
            selection_trial_count=trials,
            settings=settings,
            research_results_repository=research_results_repository,
            executor=executor,
        )

    discovery: dict[str, dict[str, Any]] = {}
    for symbol in plan["symbols"]:  # symbols sequential, worker cap global
        discovery[symbol] = {
            BASELINE_VARIANT_KEY: await run("discovery", symbol, None, 1)
        }
        for variant in plan["variants"]:
            discovery[symbol][variant["variant_key"]] = await run(
                "discovery", symbol, variant, plan["selection_trial_count"]
            )
    selection = select_discovery_winner(
        plan=plan, discovery=discovery, settings=settings
    )
    holdout: dict[str, dict[str, Any]] = {}
    selected_key = selection.get("selected_variant_key")
    if selected_key:
        selected = next(
            item for item in plan["variants"]
            if item["variant_key"] == selected_key
        )
        for symbol in plan["symbols"]:
            holdout[symbol] = {
                BASELINE_VARIANT_KEY: await run("holdout", symbol, None, 1),
                selected_key: await run("holdout", symbol, selected, 1),
            }
    comparison = compare_holdout(
        plan=plan,
        selection=selection,
        discovery=discovery,
        holdout=holdout,
        settings=settings,
    )
    evidence = None
    if comparison["classification"] == "SUCCESS":
        evidence = await connect_evidence_policy(
            plan=plan,
            comparison=comparison,
            discovery=discovery,
            holdout=holdout,
            research_results_repository=research_results_repository,
            learning_repository=learning_repository,
            evidence_repository=evidence_repository,
        )
    validated_version_id = None
    if (
        comparison["classification"] == "SUCCESS"
        and evidence is not None
        and evidence.get("status") == EVIDENCE_SUPPORTED
    ):
        validated_version_id = next(
            item["version_id"] for item in plan["variants"]
            if item["variant_key"] == selected_key
        )

    def experiments(results: dict[str, dict[str, Any]]) -> dict[str, Any]:
        return {
            symbol: {key: item.get("experiment_id") for key, item in rows.items()}
            for symbol, rows in results.items()
        }

    return {
        "validation_protocol_version": VALIDATION_PROTOCOL_VERSION,
        "classification": comparison["classification"],
        "decision": (
            comparison["decision"]
            if validated_version_id or comparison["classification"] != "SUCCESS"
            else "EVIDENCE_POLICY_NOT_SUPPORTED"
        ),
        "comparison": comparison,
        "comparison_fingerprint": comparison.get("comparison_fingerprint"),
        "selection": selection,
        "evidence_policy": evidence,
        "evidence_policy_status": (evidence or {}).get("status"),
        "validated_version_id": validated_version_id,
        "experiments": {
            "discovery": experiments(discovery),
            "holdout": experiments(holdout),
        },
        "activation": "operator_required_per_agent_shadow_missing",
    }


async def process_autonomous_trader_validation_once(
    *,
    settings: Settings,
    worker_id: str,
    repository: Any | None = None,
    research_results_repository: Any | None = None,
    learning_repository: Any | None = None,
    evidence_repository: Any | None = None,
    executor: Callable[..., Awaitable[dict[str, Any]]] = execute_walk_forward,
) -> int:
    if not (
        getattr(settings, "agent1_autonomous_validation_enabled", False)
        and getattr(settings, "research_isolated_runner_enabled", False)
        and str(settings.database_url or "").strip()
    ):
        return 0
    agent_id = UUID(str(settings.agent1_autonomous_trader_agent_id).strip())
    repository = repository or PostgresAutonomousTraderRepository(
        database_url=settings.database_url
    )
    run = await repository.claim_next_validation(
        agent_id=agent_id,
        worker_id=worker_id,
        lease_minutes=int(settings.research_worker_lease_minutes),
    )
    if run is None:
        return 0
    phase = "preflight"
    try:
        versions = await repository.get_versions_by_id(
            version_ids=[run["parent_version_id"], *run["candidate_version_ids"]]
        )
        parent = versions[str(run["parent_version_id"])]
        children = [
            versions[str(item)] for item in run["candidate_version_ids"]
        ]
        plan = build_validation_plan(
            run=run, parent=parent, children=children, settings=settings
        )
        if research_results_repository is None:
            from app.services.research_results_repository import (
                PostgresResearchResultsRepository,
            )

            research_results_repository = PostgresResearchResultsRepository(
                database_url=settings.database_url
            )
        if learning_repository is None:
            from app.services.learning_analysis_repository import (
                PostgresLearningAnalysisRepository,
            )

            learning_repository = PostgresLearningAnalysisRepository(
                database_url=settings.database_url
            )
        if evidence_repository is None:
            from app.services.evidence_policy_repository import (
                PostgresEvidencePolicyRepository,
            )

            evidence_repository = PostgresEvidencePolicyRepository(
                database_url=settings.database_url
            )
        phase = "historical_execution"
        result = await validate_children(
            plan=plan,
            settings=settings,
            research_results_repository=research_results_repository,
            learning_repository=learning_repository,
            evidence_repository=evidence_repository,
            executor=executor,
        )
        await repository.complete_validation(
            run_id=run["id"],
            worker_id=worker_id,
            plan=plan,
            result=result,
            validated_version_id=result["validated_version_id"],
        )
        await repository.add_memory(
            agent_id=agent_id,
            memory_kind="experiment",
            source_kind="autonomous_trader_validation_run",
            source_ref=str(run["id"]),
            genome_version_id=run["parent_version_id"],
            content={
                "classification": result["classification"],
                "decision": result["decision"],
                "evidence_policy_status": result["evidence_policy_status"],
                "validated_version_id": result["validated_version_id"],
                "experiments": result["experiments"],
                "comparison_fingerprint": result["comparison_fingerprint"],
            },
        )
        hypothesis = run.get("hypothesis") or {}
        await repository.add_memory(
            agent_id=agent_id,
            memory_kind="lesson",
            source_kind="hypothesis",
            source_ref=str(run["hypothesis_fingerprint"]),
            genome_version_id=run["parent_version_id"],
            content={
                "kind": hypothesis.get("kind"),
                "moves": hypothesis.get("moves"),
                "parent_genome_fingerprint": parent["genome_fingerprint"],
                "supported": result["validated_version_id"] is not None,
                "decision": result["decision"],
            },
        )
        print(
            "[research-runner] autonomous_trader_validation "
            f"run_id={run['id']} classification={result['classification']} "
            f"decision={result['decision']} "
            f"validated={result['validated_version_id']} "
            "activation=operator_required live_authority=false",
            flush=True,
        )
    except Exception as exc:
        retryable = (
            phase == "preflight" and _is_retryable_preflight_error(exc)
        )
        error_message = f"{type(exc).__name__}: {exc}"
        stored_error = (
            f"{RETRYABLE_PREFLIGHT_PREFIX} {error_message}"
            if retryable else error_message
        )
        await repository.fail_validation(
            run_id=run["id"],
            worker_id=worker_id,
            error=stored_error,
        )
        print(
            "[research-runner] autonomous_trader_validation "
            f"run_id={run['id']} status=failed "
            f"retry={'after_24h_once' if retryable else 'operator_required'} "
            f"error={error_message}",
            flush=True,
        )
    return 1


__all__ = [
    "AutonomousTraderValidationBlocked",
    "build_validation_plan",
    "process_autonomous_trader_validation_once",
    "validate_children",
]
