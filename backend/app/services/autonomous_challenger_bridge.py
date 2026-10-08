"""Autonomous SUCCESS -> Strategy Version -> Challenger bridge (v1).

Research SUCCESS from either evolution track is never PAPER authority. This
module normalizes a completed evolution run into one bridge input and walks
TradingCenter's locked validation order before anything reaches the
canonical Challenger Registry:

    historical_success      E4 / P5 classification == SUCCESS
    replay_runtime_faithful runtime-faithful replay of a runtime-representable
                            genome (FAITHFUL mode, no research-only gate)
    purged_walk_forward     purge + embargo on every frozen protocol, all
                            symbols evaluated
    regime_analysis         retrospective regime breakdown present
    regime_safety           no regime where the child is worse than parent
    consistency             every symbol improves, holdout challenger gate,
                            positive median window return
    evidence_policy         latest Evidence Policy v1 evaluation for the exact
                            child (lineage, strategy_version) is supported

Only READY creates (idempotently) one immutable Strategy Version, one
Challenger and the canonical created -> validation_passed -> marked_eligible
events through ``PostgresStrategyProposalService``. PAPER Shadow, Promotion
Gate, PENDING activation and operator-approved ACTIVE remain downstream and
unchanged. LIVE is never involved.
"""

from __future__ import annotations

from copy import deepcopy
from decimal import Decimal, InvalidOperation
from typing import Any

from app.config import Settings
from app.services.knowledge_bank import canonical_fingerprint
from app.services.strategy_registry import (
    WEIGHTED_SIGNAL_V1,
    get_strategy_definition,
)


BRIDGE_VERSION = "autonomous-challenger-bridge-v1"
READINESS_POLICY_VERSION = "autonomous-challenger-readiness-v1"
LOCKED_VALIDATION_ORDER = (
    "historical_success",
    "replay_runtime_faithful",
    "purged_walk_forward",
    "regime_analysis",
    "regime_safety",
    "consistency",
    "evidence_policy",
)
DOWNSTREAM_ORDER = (
    "paper_shadow",
    "promotion_gate",
    "paper_activation_pending",
    "operator_approved_active",
)

READY = "READY"
WAITING = "WAITING"
BLOCKED = "BLOCKED"


class AutonomousBridgeInputError(RuntimeError):
    pass


def _dict(value: Any) -> dict[str, Any]:
    return dict(value) if isinstance(value, dict) else {}


def _decimal(value: Any) -> Decimal | None:
    if value is None or isinstance(value, bool):
        return None
    try:
        parsed = Decimal(str(value))
    except (InvalidOperation, TypeError, ValueError):
        return None
    return parsed if parsed.is_finite() else None


def authority() -> dict[str, bool]:
    return {
        "strategy_version_creation": True,
        "challenger_creation": True,
        "paper_shadow_start": False,
        "promotion": False,
        "paper_activation": False,
        "paper_mutation": False,
        "seed_genome_mutation": False,
        "risk_guard_mutation": False,
        "execution_authority": False,
        "live_authority": False,
    }


def _parameter_bridge_input(run: dict[str, Any]) -> dict[str, Any]:
    artifacts = _dict(run.get("artifacts"))
    plan = _dict(artifacts.get("p1_plan"))
    selection = _dict(artifacts.get("p3_selection"))
    comparison = _dict(artifacts.get("p5_comparison"))
    discovery = _dict(_dict(artifacts.get("p2_discovery")).get("results"))
    holdout = _dict(_dict(artifacts.get("p4_holdout")).get("results"))
    if not plan or not comparison:
        raise AutonomousBridgeInputError(
            "Parameter evolution run is missing P1/P5 artifacts"
        )
    key = str(comparison.get("selected_variant_key") or "")
    variant = next(
        (
            dict(item)
            for item in plan.get("variants") or []
            if isinstance(item, dict) and item.get("variant_key") == key
        ),
        None,
    )
    if variant is None:
        raise AutonomousBridgeInputError(
            "Parameter comparison does not reference a planned child"
        )
    if canonical_fingerprint(variant.get("genome") or {}) != str(
        variant.get("genome_fingerprint") or ""
    ):
        raise AutonomousBridgeInputError(
            "Child genome fingerprint mismatch"
        )
    symbols = list(plan.get("symbols") or [])
    per_symbol = {
        symbol: {"walk_forward": _dict(holdout.get(symbol, {}).get(key)).get("summary")}
        for symbol in symbols
        if isinstance(_dict(holdout.get(symbol, {}).get(key)).get("summary"), dict)
    }
    experiments = {
        "child": {
            stage: {
                symbol: _dict(results.get(symbol, {}).get(key)).get(
                    "experiment_id"
                )
                for symbol in symbols
            }
            for stage, results in (
                ("discovery", discovery),
                ("holdout", holdout),
            )
        },
        "parent": {
            stage: {
                symbol: _dict(results.get(symbol, {}).get("parent")).get(
                    "experiment_id"
                )
                for symbol in symbols
            }
            for stage, results in (
                ("discovery", discovery),
                ("holdout", holdout),
            )
        },
    }
    parent = _dict(plan.get("parent"))
    return {
        "evolution_track": "parameter_genome",
        "lineage": str(plan.get("lineage") or ""),
        "strategy_type": str(plan.get("strategy_type") or ""),
        "parent": {
            "genome": deepcopy(parent.get("genome") or {}),
            "genome_fingerprint": parent.get("genome_fingerprint"),
            "source": parent.get("source"),
            "strategy_version_id": None,
        },
        "child": {
            "genome": deepcopy(variant.get("genome") or {}),
            "genome_fingerprint": variant.get("genome_fingerprint"),
            "strategy_version": variant.get("strategy_version"),
            "mutation": deepcopy(variant.get("mutation") or {}),
            "research_entry_gate_spec": None,
        },
        "comparison": comparison,
        "selection": {
            k: v for k, v in selection.items() if k != "rows"
        },
        "validation": {
            "backtest_mode": plan.get("backtest_mode"),
            "symbols": symbols,
            "validation_protocols": [
                deepcopy(protocol)
                for stage in ("discovery", "holdout")
                for protocol in _dict(
                    _dict(plan.get("validation_protocols")).get(stage)
                ).values()
            ],
            "execution_protocol": deepcopy(plan.get("execution_protocol")),
            "stages": ["discovery_selection", "holdout_confirmation"],
            "plan_fingerprint": plan.get("plan_fingerprint"),
            "experiments": experiments,
            "selection_trial_count": comparison.get(
                "selection_trial_count"
            ),
        },
        "validation_summary": {
            "validation_version": "autonomous-parameter-evolution-v1",
            "final_status": "validated",
            "strategy_version": variant.get("strategy_version"),
            "challenger_eligibility": deepcopy(
                comparison.get("holdout_child_challenger_gate") or {}
            ),
            "per_symbol": per_symbol,
            "comparison_fingerprint": comparison.get(
                "comparison_fingerprint"
            ),
            "plan_fingerprint": plan.get("plan_fingerprint"),
            "paper_promotion_allowed": False,
        },
        "evidence_policy_artifact": _dict(
            artifacts.get("p6_evidence_policy")
        ),
        "source": {
            "source_candidate_id": (
                str(run["source_candidate_id"])
                if run.get("source_candidate_id")
                else None
            ),
            "hypothesis_identity_fingerprint": run.get(
                "hypothesis_identity_fingerprint"
            ),
            "trigger_fingerprint": run.get("trigger_fingerprint"),
            "synthesis_fingerprint": run.get("synthesis_fingerprint"),
            "source_knowledge_item_ids": [],
        },
    }


def _rule_bridge_input(run: dict[str, Any]) -> dict[str, Any]:
    artifacts = _dict(run.get("artifacts"))
    plan = _dict(artifacts.get("d4_test_plan"))
    binding = _dict(artifacts.get("e1_parent_binding"))
    child = _dict(artifacts.get("e2_child_candidate"))
    contract = _dict(artifacts.get("e3_execution_contract"))
    report = _dict(artifacts.get("e3_execution_report"))
    comparison = _dict(artifacts.get("e4_comparison"))
    if not plan or not child or not comparison:
        raise AutonomousBridgeInputError(
            "Rule evolution run is missing D4/E2/E4 artifacts"
        )
    parent = _dict(binding.get("parent"))
    child_snapshot = _dict(child.get("child"))
    gate_spec = child_snapshot.get("research_entry_gate_spec")
    run_pairs = [
        dict(item)
        for item in contract.get("run_pairs") or []
        if isinstance(item, dict)
    ]
    symbols = [str(item.get("symbol")) for item in run_pairs]
    per_symbol = {
        symbol: {
            "walk_forward": _dict(
                _dict(_dict(report.get("per_symbol")).get(symbol)).get(
                    "child"
                )
            ).get("summary")
        }
        for symbol in symbols
    }
    provenance = _dict(plan.get("provenance"))
    return {
        "evolution_track": "rule_knowledge",
        "lineage": str(parent.get("lineage") or ""),
        "strategy_type": str(parent.get("strategy_type") or ""),
        "parent": {
            "genome": deepcopy(parent.get("immutable_parent_genome") or {}),
            "genome_fingerprint": parent.get("parent_genome_fingerprint"),
            "source": "strategy_version",
            "strategy_version_id": parent.get("strategy_version_id"),
        },
        "child": {
            "genome": deepcopy(
                child_snapshot.get("immutable_child_genome") or {}
            ),
            "genome_fingerprint": child_snapshot.get(
                "child_behavior_fingerprint"
            ),
            "strategy_version": None,
            "mutation": deepcopy(_dict(child.get("mutation"))),
            "research_entry_gate_spec": deepcopy(gate_spec),
        },
        "comparison": comparison,
        "selection": {"selection_trial_count": 1},
        "validation": {
            "backtest_mode": _dict(contract.get("provenance")).get(
                "execution_mode"
            ),
            "symbols": symbols,
            "validation_protocols": [
                deepcopy(item.get("validation_protocol") or {})
                for item in run_pairs
            ],
            "execution_protocol": deepcopy(
                contract.get("execution_protocol")
            ),
            "stages": ["paired_walk_forward"],
            "plan_fingerprint": plan.get("plan_fingerprint"),
            "experiments": {},
            "selection_trial_count": 1,
        },
        "validation_summary": {
            "validation_version": "closed-learning-evolution-e4-v1",
            "final_status": "validated",
            "challenger_eligibility": deepcopy(
                comparison.get("child_challenger_gate") or {}
            ),
            "per_symbol": per_symbol,
            "comparison_fingerprint": comparison.get(
                "comparison_fingerprint"
            ),
            "plan_fingerprint": plan.get("plan_fingerprint"),
            "paper_promotion_allowed": False,
        },
        "evidence_policy_artifact": {},
        "source": {
            "source_candidate_id": None,
            "hypothesis_identity_fingerprint": run.get(
                "hypothesis_identity_fingerprint"
            ),
            "trigger_fingerprint": run.get("trigger_fingerprint"),
            "synthesis_fingerprint": run.get("synthesis_fingerprint"),
            "source_knowledge_item_ids": list(
                provenance.get("knowledge_item_ids") or []
            ),
        },
    }


def build_bridge_input(run: dict[str, Any]) -> dict[str, Any]:
    track = str(run.get("evolution_track") or "rule_knowledge")
    if track == "parameter_genome":
        payload = _parameter_bridge_input(run)
    elif track == "rule_knowledge":
        payload = _rule_bridge_input(run)
    else:
        raise AutonomousBridgeInputError(
            f"Unsupported evolution track={track}"
        )
    payload["bridge_version"] = BRIDGE_VERSION
    payload["evolution_run_id"] = str(run["id"])
    payload["autonomous_evolution_fingerprint"] = canonical_fingerprint(
        {
            "bridge_version": BRIDGE_VERSION,
            "evolution_run_id": str(run["id"]),
            "evolution_track": payload["evolution_track"],
            "lineage": payload["lineage"],
            "parent_genome_fingerprint": payload["parent"][
                "genome_fingerprint"
            ],
            "child_genome_fingerprint": payload["child"][
                "genome_fingerprint"
            ],
            "comparison_fingerprint": payload["comparison"].get(
                "comparison_fingerprint"
            ),
            "plan_fingerprint": payload["validation"].get(
                "plan_fingerprint"
            ),
        }
    )
    return payload


def _gate(name: str, passed: bool, **details: Any) -> dict[str, Any]:
    return {"gate": name, "passed": bool(passed), **details}


def _median(values: list[Decimal]) -> Decimal | None:
    if not values:
        return None
    ordered = sorted(values)
    middle = len(ordered) // 2
    if len(ordered) % 2:
        return ordered[middle]
    return (ordered[middle - 1] + ordered[middle]) / Decimal("2")


def evaluate_challenger_readiness(
    *,
    bridge_input: dict[str, Any],
    evidence_policy: dict[str, Any] | None,
) -> dict[str, Any]:
    comparison = _dict(bridge_input.get("comparison"))
    validation = _dict(bridge_input.get("validation"))
    child = _dict(bridge_input.get("child"))
    summary = _dict(bridge_input.get("validation_summary"))
    per_symbol = _dict(summary.get("per_symbol"))
    symbols = list(validation.get("symbols") or [])
    gates: list[dict[str, Any]] = []

    classification = str(comparison.get("classification") or "")
    gates.append(
        _gate(
            "historical_success",
            classification == "SUCCESS",
            classification=classification or None,
            reason=(
                None
                if classification == "SUCCESS"
                else f"historical_{(classification or 'missing').lower()}"
            ),
        )
    )

    replay_reasons: list[str] = []
    if child.get("research_entry_gate_spec"):
        replay_reasons.append("runtime_unsupported_research_entry_gate")
    if str(validation.get("backtest_mode") or "") != "faithful":
        replay_reasons.append("replay_not_runtime_faithful")
    genome = _dict(child.get("genome"))
    try:
        strategy_type = get_strategy_definition(genome).strategy_type
    except ValueError:
        strategy_type = None
    if strategy_type != WEIGHTED_SIGNAL_V1.strategy_type:
        replay_reasons.append("child_strategy_type_not_runtime_faithful")
    if canonical_fingerprint(genome) != str(
        child.get("genome_fingerprint") or ""
    ) and bridge_input.get("evolution_track") == "parameter_genome":
        replay_reasons.append("child_genome_fingerprint_mismatch")
    gates.append(
        _gate(
            "replay_runtime_faithful",
            not replay_reasons,
            reasons=replay_reasons,
        )
    )

    protocols = [
        _dict(item) for item in validation.get("validation_protocols") or []
    ]
    purge_ok = bool(protocols) and all(
        int(item.get("purge_minutes") or 0) > 0
        and int(item.get("embargo_days") or 0) > 0
        and int(item.get("train_days") or 0) > 0
        and int(item.get("test_days") or 0) > 0
        for item in protocols
    )
    all_symbols = bool(symbols) and all(
        isinstance(_dict(per_symbol.get(symbol)).get("walk_forward"), dict)
        for symbol in symbols
    )
    gates.append(
        _gate(
            "purged_walk_forward",
            purge_ok and all_symbols,
            purge_and_embargo_on_every_protocol=purge_ok,
            every_symbol_evaluated=all_symbols,
            stages=list(validation.get("stages") or []),
        )
    )

    regime_breakdowns_present = all_symbols and all(
        bool(
            _dict(
                _dict(per_symbol[symbol]).get("walk_forward")
            ).get("regime_breakdown")
        )
        for symbol in symbols
    )
    regime_deltas = _dict(comparison.get("regime_paired_deltas"))
    gates.append(
        _gate(
            "regime_analysis",
            regime_breakdowns_present and bool(regime_deltas),
            regime_breakdown_present=regime_breakdowns_present,
            paired_regime_groups=len(regime_deltas),
        )
    )

    degraded = sorted(
        regime
        for regime, row in regime_deltas.items()
        if (
            _decimal(_dict(row).get("mean_child_minus_parent_return_pct"))
            is None
            or _decimal(
                _dict(row).get("mean_child_minus_parent_return_pct")
            )
            < 0
        )
    )
    gates.append(
        _gate(
            "regime_safety",
            bool(regime_deltas) and not degraded,
            policy="no_regime_group_with_negative_paired_mean_delta_v1",
            degraded_regimes=degraded,
        )
    )

    holdout_rows = _dict(comparison.get("holdout_per_symbol"))
    every_symbol_positive = bool(holdout_rows) and all(
        bool(_dict(row).get("positive")) for row in holdout_rows.values()
    )
    if bridge_input.get("evolution_track") == "rule_knowledge":
        symbol_results = _dict(comparison.get("symbol_results"))
        every_symbol_positive = bool(symbol_results) and all(
            (
                _decimal(
                    _dict(row).get("mean_child_minus_parent_return_pct")
                )
                or Decimal("0")
            )
            > 0
            for row in symbol_results.values()
        )
    eligibility = _dict(summary.get("challenger_eligibility"))
    window_returns: list[Decimal] = []
    for symbol in symbols:
        walk_forward = _dict(_dict(per_symbol.get(symbol)).get("walk_forward"))
        for window in walk_forward.get("windows") or []:
            value = _decimal(_dict(_dict(window).get("strategy")).get("return_pct"))
            if value is not None:
                window_returns.append(value)
    median = _median(window_returns)
    consistency_reasons: list[str] = []
    if not every_symbol_positive:
        consistency_reasons.append("not_every_symbol_improves_on_parent")
    if eligibility.get("eligible") is not True:
        consistency_reasons.append("challenger_eligibility_failed")
    if median is None or median <= 0:
        consistency_reasons.append("non_positive_median_window_return")
    if int(_dict(bridge_input.get("selection")).get("selection_trial_count") or 0) < 1:
        consistency_reasons.append("missing_selection_trial_count")
    gates.append(
        _gate(
            "consistency",
            not consistency_reasons,
            reasons=consistency_reasons,
            median_window_return_pct=(
                str(median) if median is not None else None
            ),
            symbols=symbols,
        )
    )

    policy = _dict(evidence_policy)
    policy_status = str(policy.get("status") or "")
    exact_identity = bool(policy) and (
        str(policy.get("lineage") or "") == str(bridge_input.get("lineage"))
        and str(policy.get("strategy_version") or "")
        == str(child.get("strategy_version") or "")
    )
    gates.append(
        _gate(
            "evidence_policy",
            exact_identity and policy_status == "EVIDENCE_SUPPORTED",
            status=policy_status or None,
            exact_identity=exact_identity,
            evaluation_id=(
                str(policy.get("id")) if policy.get("id") else None
            ),
        )
    )

    first_failed = next((gate for gate in gates if not gate["passed"]), None)
    if first_failed is None:
        status = READY
        reason = "all_pre_challenger_gates_passed"
    elif first_failed["gate"] == "evidence_policy" and policy_status in {
        "",
        "NOT_ENOUGH_EVIDENCE",
    }:
        status = WAITING
        reason = (
            "awaiting_evidence_policy"
            if not policy_status
            else "evidence_policy_not_enough_evidence"
        )
    else:
        status = BLOCKED
        reason = f"blocked_at_{first_failed['gate']}"
    core = {
        "readiness_policy_version": READINESS_POLICY_VERSION,
        "locked_order": list(LOCKED_VALIDATION_ORDER),
        "downstream_order": list(DOWNSTREAM_ORDER),
        "status": status,
        "reason": reason,
        "first_failed_gate": first_failed["gate"] if first_failed else None,
        "gates": gates,
        "autonomous_evolution_fingerprint": bridge_input.get(
            "autonomous_evolution_fingerprint"
        ),
    }
    return {
        **core,
        "readiness_fingerprint": canonical_fingerprint(core),
        "live_authority": False,
        "execution_authority": False,
    }


async def process_autonomous_challenger_bridge_once(
    *,
    settings: Settings,
    evolution_repository: Any | None = None,
    proposal_service: Any | None = None,
    limit: int = 20,
) -> dict[str, int]:
    """Bridge completed SUCCESS runs; idempotent across restarts/workers."""

    counts = {"created": 0, "existing": 0, "waiting": 0, "blocked": 0}
    if not bool(getattr(settings, "research_auto_challenger_enabled", False)):
        return counts
    if not str(settings.database_url or "").strip():
        return counts
    if evolution_repository is None:
        from app.services.closed_learning_evolution_repository import (
            PostgresClosedLearningEvolutionRepository,
        )

        evolution_repository = PostgresClosedLearningEvolutionRepository(
            database_url=settings.database_url
        )
    if proposal_service is None:
        from app.services.strategy_proposal import (
            PostgresStrategyProposalService,
        )

        proposal_service = PostgresStrategyProposalService(
            database_url=settings.database_url
        )

    for run in await evolution_repository.list_bridge_candidates(
        limit=limit,
        bridge_version=BRIDGE_VERSION,
    ):
        track = str(run.get("evolution_track") or "rule_knowledge")
        try:
            bridge_input = build_bridge_input(run)
            result = await proposal_service.create_from_autonomous_evolution(
                bridge_input=bridge_input
            )
        except AutonomousBridgeInputError as exc:
            result = {
                "created": False,
                "status": BLOCKED,
                "reason": f"bridge_input_incomplete: {exc}",
            }
        except Exception as exc:
            # Transient persistence errors never become a terminal decision;
            # the run is retried on a later cycle.
            print(
                "[research-runner] autonomous_challenger_bridge_error="
                f"{type(exc).__name__}: {exc} run_id={run.get('id')} "
                "execution_authority=false live_authority=false",
                flush=True,
            )
            continue
        status = str(result.get("status") or BLOCKED)
        if result.get("created"):
            counts["created"] += 1
        elif status in {"EXISTING", "DUPLICATE_CHILD_GENOME"}:
            counts["existing"] += 1
        elif status == WAITING:
            counts["waiting"] += 1
        else:
            counts["blocked"] += 1

        decision = {
            "bridge_version": BRIDGE_VERSION,
            "status": "CREATED" if result.get("created") else status,
            "reason": result.get("reason"),
            "first_failed_gate": _dict(result.get("readiness")).get(
                "first_failed_gate"
            ),
            "strategy_version_id": (
                str(result["strategy_version_id"])
                if result.get("strategy_version_id")
                else None
            ),
            "challenger_id": (
                str(result["challenger_id"])
                if result.get("challenger_id")
                else None
            ),
            "live_authority": False,
            "execution_authority": False,
        }
        previous = _dict(_dict(run.get("artifacts")).get("autonomous_bridge"))
        unchanged = (
            previous.get("status") == decision["status"]
            and previous.get("reason") == decision["reason"]
        )
        # Refresh decided_at so WAITING runs are only re-checked hourly.
        await evolution_repository.record_bridge_decision(
            run_id=run["id"],
            decision=decision,
        )
        if unchanged:
            continue
        print(
            "[research-runner] autonomous_challenger_bridge "
            f"run_id={run.get('id')} track={track} "
            f"status={decision['status']} reason={decision['reason']} "
            f"challenger_id={decision['challenger_id']} "
            "execution_authority=false live_authority=false",
            flush=True,
        )
    return counts


__all__ = [
    "AutonomousBridgeInputError",
    "BLOCKED",
    "BRIDGE_VERSION",
    "DOWNSTREAM_ORDER",
    "LOCKED_VALIDATION_ORDER",
    "READINESS_POLICY_VERSION",
    "READY",
    "WAITING",
    "authority",
    "build_bridge_input",
    "evaluate_challenger_readiness",
    "process_autonomous_challenger_bridge_once",
]
