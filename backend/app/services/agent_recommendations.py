"""Per-agent improvement recommendations for the Strategy Advisor (v2).

A recommendation is a *proposal to test*, never a change. Each one states
its root cause, the evidence it rests on and that evidence's statistical
tier, an expected-effect proxy with its basis, the uncertainty, and how the
proposal would be validated. Parameter proposals use exactly the identity
the autonomous parameter track uses (``hypothesis_identity``), so the
advisor can show whether the same hypothesis is already queued, running,
validated or rejected, and an operator can hand a proposal to that track
instead of a second experiment engine.

Nothing here mutates genomes, thresholds, Risk Guard, PAPER, Champion or
LIVE state.
"""

from __future__ import annotations

from decimal import Decimal, InvalidOperation
from typing import Any

from app.services.agent_advisor_statistics import (
    TIER_DETERMINISTIC,
    TIER_INDICATIVE,
    TIER_OBSERVATION,
    TIER_SUPPORTED,
)
from app.services.agent_root_cause import (
    MATHEMATICALLY_UNREACHABLE,
    MISSING_AI_COMPONENT,
    NEUTRAL_MARKET_SIGNAL,
    RISK_GUARD_BLOCK,
    SAFETY_FILTER_BLOCK,
    WEAK_SIGNAL,
    decisions_crossing,
)
from app.services.agent_strategy import (
    SCORE_NORMALIZATION_ACTIVE_V2,
    SCORE_NORMALIZATION_LEGACY_V1,
)
from app.services.autonomous_parameter_evolution import (
    AutonomousParameterEvolutionBlocked,
    number_string,
    numeric_sweep_values,
)
from app.services.autonomous_strategy_evolution import (
    HISTORICALLY_RECONSTRUCTABLE_COMPONENTS,
    HISTORICALLY_UNRECONSTRUCTABLE_PARAMETERS,
    MUTATION_KIND_CATEGORICAL,
    MUTATION_KIND_NUMERIC,
    genome_fingerprint,
    hypothesis_identity,
)
from app.services.legacy_runtime_parent import resolve_validation_parent
from app.services.seed_genome_capability import (
    SEED_GENOME_CAPABILITY_CONTRACTS,
)
from app.services.strategy_parameter_registry import (
    AUTONOMOUS_FORBIDDEN_PARAMETERS,
    autonomous_sweep_policy,
)


RECOMMENDATIONS_VERSION = "agent-recommendations-v1"
MAX_RECOMMENDATIONS_PER_AGENT = 4

MECHANISM_PARAMETER_TRACK = "autonomous_parameter_track"
MECHANISM_OPERATOR_CONFIG = "operator_config"
MECHANISM_ENTRY_RESEARCH = "entry_failure_research"
MECHANISM_EXIT_RESEARCH = "exit_counterfactual_research"
MECHANISM_REGIME_RESEARCH = "regime_filter_research"
MECHANISM_NONE = "none"

PARAMETER_TRACK_PATH = (
    "post_trade_candidate",
    "closed_learning_evolution_runs:parameter_genome",
    "discovery_sweep_faithful_replay",
    "holdout_walk_forward",
    "evidence_policy",
    "autonomous_challenger_bridge",
    "paper_shadow",
    "promotion_gate",
)
RESEARCH_PATH = (
    "frozen_single_rule_counterfactual",
    "purged_walk_forward",
    "regime_analysis",
    "evidence_policy",
    "paper_shadow",
    "promotion_gate",
)

STATUS_NOT_QUEUED = "not_queued"

DOMAIN_SIGNAL = "signal"
DOMAIN_ENTRY = "entry"
DOMAIN_EXIT = "exit"
DOMAIN_RISK = "risk"
DOMAIN_REGIME = "regime"
DOMAIN_FLOW = "flow"

COMPONENT_SWITCHES = {
    "macro": ("CLAUDE_MACRO_ENABLED", "Macro (DeepSeek Flash)"),
    "news": ("MARKET_EVENT_FEEDS_ENABLED / NEWS_RESEARCH_ENABLED", "News"),
    "quant": ("tradingcenter-quant.service", "Quant"),
}


def _text(sv: str, en: str) -> dict[str, str]:
    return {"sv": sv, "en": en}


def _d(value: Any) -> Decimal | None:
    if value is None or isinstance(value, bool):
        return None
    try:
        parsed = Decimal(str(value))
    except (InvalidOperation, ValueError):
        return None
    return parsed if parsed.is_finite() else None


def _fmt(value: Any, digits: int = 3) -> str:
    parsed = _d(value)
    return "?" if parsed is None else f"{float(parsed):.{digits}f}"


def _values_equal(left: Any, right: Any) -> bool:
    left_d, right_d = _d(left), _d(right)
    if left_d is not None and right_d is not None:
        return left_d == right_d
    return left == right


# ---------------------------------------------------------------------------
# Validation linkage
# ---------------------------------------------------------------------------


def _seed_parent(
    agent: dict[str, Any],
    parameter: str | None = None,
) -> tuple[Any, list[str], dict[str, Any] | None, dict[str, Any] | None]:
    """Resolve the frozen parent the parameter track would test.

    Returns ``(baseline, blockers, relation, parent_block)``. An agent equal
    to its seed validates against the seed; a ``legacy_sizing_only`` agent
    validates against the versioned legacy runtime parent (seed plus the
    runtime defaults it actually runs with), so economic replay is faithful
    without touching the stored genome; an explicitly mutated genome is
    blocked.
    """

    genome = agent.get("genome") if isinstance(agent.get("genome"), dict) else {}
    resolved = resolve_validation_parent(
        lineage=str(agent.get("lineage") or ""), agent_genome=genome
    )
    return (
        resolved.baseline,
        list(resolved.blockers),
        resolved.relation,
        resolved.parent_block(),
    )


def _genome_identity(relation: dict[str, Any] | None) -> dict[str, Any] | None:
    if relation is None:
        return None
    return {
        "relation": relation.get("relation"),
        "legacy": bool(relation.get("legacy")),
        "missing_keys": list(relation.get("missing_keys") or []),
        "filled_runtime_defaults": dict(relation.get("filled_runtime_defaults") or {}),
        "signal_equivalent_to_parent": bool(relation.get("signal_equivalent_to_parent")),
        "sizing_equivalent_to_parent": bool(relation.get("sizing_equivalent_to_parent")),
        "identity_basis": relation.get("identity_basis"),
    }


def _prior_outcome(
    identity: str | None,
    outcomes_by_identity: dict[str, dict[str, Any]],
) -> tuple[dict[str, Any] | None, list[str]]:
    """Consult the follow-up ledger for a hypothesis already tried."""

    if not identity:
        return None, []
    prior = outcomes_by_identity.get(identity)
    if prior is None:
        return None, []
    outcome = str(prior.get("outcome") or "")
    summary = {
        "stage": prior.get("stage"),
        "outcome": outcome or None,
        "reason_code": prior.get("reason_code"),
        "lesson": prior.get("lesson"),
        "evolution_run_id": (
            str(prior.get("evolution_run_id")) if prior.get("evolution_run_id") else None
        ),
        "candidate_id": str(prior.get("candidate_id")) if prior.get("candidate_id") else None,
        "updated_at": prior.get("updated_at"),
    }
    if outcome == "not_supported":
        return summary, [
            "hypothesis_previously_not_supported:"
            + str(prior.get("reason_code") or prior.get("stage") or "unknown")
        ]
    return summary, []


def _run_status(run: dict[str, Any] | None) -> dict[str, Any]:
    if run is None:
        return {"status": STATUS_NOT_QUEUED, "run_id": None, "candidate_id": None}
    run_status = str(run.get("run_status") or "")
    candidate_status = str(run.get("candidate_status") or "")
    final_status = str(run.get("final_status") or "")
    if run_status in {"queued", "running"}:
        status = run_status
    elif run_status == "completed":
        status = (
            candidate_status
            if candidate_status in {"validated", "rejected", "challenger", "promoted", "archived"}
            else (final_status or "completed")
        )
    else:
        status = run_status or "unknown"
    return {
        "status": status,
        "run_id": str(run.get("run_id")) if run.get("run_id") else None,
        "candidate_id": (
            str(run.get("source_candidate_id"))
            if run.get("source_candidate_id")
            else None
        ),
        "stage": run.get("stage"),
        "candidate_status": candidate_status or None,
        "final_status": final_status or None,
        "created_by": run.get("created_by"),
        "updated_at": run.get("updated_at"),
    }


def _parameter_validation(
    *,
    agent: dict[str, Any],
    parameter: str,
    direction: str,
    runs_by_identity: dict[str, dict[str, Any]],
    queue_enabled: bool,
    outcomes_by_identity: dict[str, dict[str, Any]] | None = None,
) -> tuple[dict[str, Any], dict[str, Any]]:
    """Return (validation block, proposed change block) for a parameter."""

    baseline, blockers, relation, parent_block = _seed_parent(agent, parameter)
    genome = agent.get("genome") if isinstance(agent.get("genome"), dict) else {}
    current = _d(genome.get(parameter))
    if parameter in AUTONOMOUS_FORBIDDEN_PARAMETERS:
        blockers.append("risk_parameter_forbidden")
    if parameter in HISTORICALLY_UNRECONSTRUCTABLE_PARAMETERS:
        blockers.append("historical_component_not_reconstructable")
    policy = autonomous_sweep_policy(parameter)
    if policy is None:
        blockers.append("parameter_not_autonomously_optimizable")
    if current is None:
        blockers.append("parameter_not_in_agent_genome")

    candidate_values: list[str] = []
    step: str | None = None
    if policy is not None and current is not None and baseline is not None:
        parent_value = _d(baseline.genome.get(parameter))
        try:
            sweep = numeric_sweep_values(
                parameter=parameter,
                baseline=parent_value if parent_value is not None else current,
                direction=direction,
                integer=isinstance(baseline.genome.get(parameter), int)
                and not isinstance(baseline.genome.get(parameter), bool),
            )
            candidate_values = [number_string(value) for value in sweep["values"]]
            step = sweep["step"]
        except AutonomousParameterEvolutionBlocked as exc:
            blockers.append(f"sweep_blocked:{exc}")

    identity = None
    linked = None
    if baseline is not None:
        identity = hypothesis_identity(
            lineage=baseline.lineage,
            parent_genome_fingerprint=genome_fingerprint(baseline.genome),
            mutation_kind=MUTATION_KIND_NUMERIC,
            parameter=parameter,
            direction=direction,
        )
        linked = runs_by_identity.get(identity)
    status = _run_status(linked)
    prior, prior_blockers = _prior_outcome(identity, outcomes_by_identity or {})
    blockers.extend(prior_blockers)
    validation = {
        "mechanism": MECHANISM_PARAMETER_TRACK,
        "path": list(PARAMETER_TRACK_PATH),
        "hypothesis_identity_fingerprint": identity,
        "parent_lineage": baseline.lineage if baseline else None,
        **status,
        "blockers": blockers,
        "queue_enabled": queue_enabled,
        "queueable": (
            not blockers
            and status["status"] == STATUS_NOT_QUEUED
            and queue_enabled
        ),
        "genome_identity": _genome_identity(relation),
        "parent": parent_block,
        "follow_up": prior,
    }
    change = {
        "kind": "numeric_parameter",
        "parameter": parameter,
        "direction": direction,
        "current_value": str(current) if current is not None else None,
        "candidate_values": candidate_values,
        "step": step,
        "registry_bounds": (
            {"hard_min": str(policy["hard_min"]), "hard_max": str(policy["hard_max"])}
            if policy
            else None
        ),
        "one_parameter_per_child": True,
    }
    return validation, change


def _categorical_validation(
    *,
    agent: dict[str, Any],
    runs_by_identity: dict[str, dict[str, Any]],
    queue_enabled: bool,
    outcomes_by_identity: dict[str, dict[str, Any]] | None = None,
) -> tuple[dict[str, Any], dict[str, Any]]:
    baseline, blockers, relation, parent_block = _seed_parent(agent, "score_normalization_policy")
    genome = agent.get("genome") if isinstance(agent.get("genome"), dict) else {}
    live = str(genome.get("score_normalization_policy") or SCORE_NORMALIZATION_LEGACY_V1)
    if live != SCORE_NORMALIZATION_LEGACY_V1:
        blockers.append("agent_already_on_active_contributors_v2")
    lineage = str(agent.get("lineage") or "")
    required = set(
        (SEED_GENOME_CAPABILITY_CONTRACTS.get(lineage) or {}).get("required") or []
    )
    if not required or not required.issubset(HISTORICALLY_RECONSTRUCTABLE_COMPONENTS):
        blockers.append("historical_replay_cannot_satisfy_required_components")
    identity = None
    linked = None
    if baseline is not None:
        identity = hypothesis_identity(
            lineage=baseline.lineage,
            parent_genome_fingerprint=genome_fingerprint(baseline.genome),
            mutation_kind=MUTATION_KIND_CATEGORICAL,
            parameter="score_normalization_policy",
            direction=SCORE_NORMALIZATION_ACTIVE_V2,
        )
        linked = runs_by_identity.get(identity)
    status = _run_status(linked)
    prior, prior_blockers = _prior_outcome(identity, outcomes_by_identity or {})
    blockers.extend(prior_blockers)
    validation = {
        "mechanism": MECHANISM_PARAMETER_TRACK,
        "path": list(PARAMETER_TRACK_PATH),
        "hypothesis_identity_fingerprint": identity,
        "parent_lineage": baseline.lineage if baseline else None,
        **status,
        "blockers": blockers,
        "queue_enabled": queue_enabled,
        "queueable": (
            not blockers and status["status"] == STATUS_NOT_QUEUED and queue_enabled
        ),
        "genome_identity": _genome_identity(relation),
        "parent": parent_block,
        "follow_up": prior,
    }
    change = {
        "kind": "categorical_score_normalization",
        "parameter": "score_normalization_policy",
        "direction": SCORE_NORMALIZATION_ACTIVE_V2,
        "current_value": live,
        "candidate_values": [SCORE_NORMALIZATION_ACTIVE_V2],
        "required_component_gate": "required-component-gate-v1 (enforced)",
    }
    return validation, change


def _research_validation(mechanism: str, path: tuple[str, ...] = RESEARCH_PATH) -> dict[str, Any]:
    return {
        "mechanism": mechanism,
        "path": list(path),
        "hypothesis_identity_fingerprint": None,
        "status": STATUS_NOT_QUEUED,
        "run_id": None,
        "candidate_id": None,
        "blockers": ["operator_driven_research_step"],
        "queue_enabled": False,
        "queueable": False,
    }


def _operator_validation(steps: list[str]) -> dict[str, Any]:
    return {
        "mechanism": MECHANISM_OPERATOR_CONFIG,
        "path": steps,
        "hypothesis_identity_fingerprint": None,
        "status": STATUS_NOT_QUEUED,
        "run_id": None,
        "candidate_id": None,
        "blockers": ["requires_explicit_operator_decision"],
        "queue_enabled": False,
        "queueable": False,
    }


# ---------------------------------------------------------------------------
# Recommendation assembly
# ---------------------------------------------------------------------------


def _recommendation(
    *,
    agent: dict[str, Any],
    code: str,
    priority: int,
    root_cause_code: str | None,
    domain: str,
    title: dict[str, str],
    rationale: dict[str, str],
    evidence: dict[str, Any],
    evidence_tier: str,
    expected_effect: dict[str, Any],
    uncertainty: dict[str, Any],
    proposed_change: dict[str, Any],
    validation: dict[str, Any],
) -> dict[str, Any]:
    # Descriptive observations are useful suggestions, not permission to
    # enqueue an expensive parameter validation without adequate evidence.
    if (
        evidence_tier == TIER_OBSERVATION
        and validation.get("mechanism") == MECHANISM_PARAMETER_TRACK
        and validation.get("status") == STATUS_NOT_QUEUED
    ):
        validation = {
            **validation,
            "blockers": list(validation.get("blockers") or [])
            + ["insufficient_evidence_observation_only"],
            "queueable": False,
        }
    parameter = proposed_change.get("parameter") or "-"
    direction = proposed_change.get("direction") or "-"
    identity = validation.get("hypothesis_identity_fingerprint")
    return {
        "id": f"{agent.get('id')}:{code}:{parameter}:{direction}",
        "version": RECOMMENDATIONS_VERSION,
        "agent_id": str(agent.get("id")),
        "agent_number": agent.get("agent_number"),
        "lineage": agent.get("lineage"),
        "code": code,
        "priority": priority,
        "root_cause_code": root_cause_code,
        "problem_domain": domain,
        "title": title,
        "rationale": rationale,
        "evidence": evidence,
        "evidence_tier": evidence_tier,
        "insufficient_evidence": evidence_tier == TIER_OBSERVATION,
        "expected_effect": expected_effect,
        "uncertainty": uncertainty,
        "proposed_change": proposed_change,
        "validation": validation,
        "hypothesis_identity_fingerprint": identity,
        "authority": {
            "automatic_genome_mutation": False,
            "automatic_threshold_change": False,
            "automatic_promotion": False,
            "paper_live_mutation": False,
        },
    }


def _uncertainty(level: str, *reasons: dict[str, str]) -> dict[str, Any]:
    return {"level": level, "reasons": list(reasons)}


def _effect(kind: str, estimate: Any, unit: str, basis: dict[str, str]) -> dict[str, Any]:
    return {"kind": kind, "estimate": estimate, "unit": unit, "basis": basis}


_TIER_RANK = {
    TIER_OBSERVATION: 0,
    TIER_INDICATIVE: 1,
    TIER_SUPPORTED: 2,
    TIER_DETERMINISTIC: 3,
}


def _strongest_tier(*tiers: str | None) -> str:
    known = [tier for tier in tiers if tier in _TIER_RANK]
    return max(known, key=_TIER_RANK.__getitem__) if known else TIER_OBSERVATION


def _multi_period_hypothesis(inactivity: dict[str, Any] | None) -> dict[str, Any] | None:
    """The inactivity analysis' parameter hypothesis, if it proposed one."""

    if not inactivity:
        return None
    hypothesis = inactivity.get("hypothesis") or {}
    if hypothesis.get("kind") != "parameter":
        return None
    return hypothesis


def _multi_period_evidence(inactivity: dict[str, Any] | None) -> dict[str, Any] | None:
    if not inactivity:
        return None
    summary = inactivity.get("summary") or {}
    return {
        "version": inactivity.get("version"),
        "classification": inactivity.get("classification"),
        "confidence": inactivity.get("confidence"),
        "window_days": inactivity.get("window_days"),
        "periods_qualified": summary.get("periods_qualified"),
        "periods_with_near_misses": summary.get("periods_with_near_misses"),
        "regimes_with_near_misses": summary.get("regimes_with_near_misses"),
        "near_miss_share": summary.get("near_miss_share"),
        "dataset_fingerprint": inactivity.get("dataset_fingerprint"),
    }


def build_agent_recommendations(
    *,
    agent: dict[str, Any],
    root_cause: dict[str, Any],
    profile: dict[str, Any],
    profit_findings: list[dict[str, Any]],
    buckets: list[dict[str, Any]],
    validation_runs: list[dict[str, Any]] | None,
    settings: dict[str, Any],
    components: dict[str, dict[str, Any]] | None,
    hypothesis_outcomes: list[dict[str, Any]] | None = None,
    inactivity: dict[str, Any] | None = None,
    cold_normalization: dict[str, Any] | None = None,
) -> list[dict[str, Any]]:
    runs_by_identity: dict[str, dict[str, Any]] = {}
    for run in validation_runs or []:
        identity = str(run.get("base_hypothesis_identity_fingerprint") or run.get("hypothesis_identity_fingerprint") or "")
        if identity and identity not in runs_by_identity:
            runs_by_identity[identity] = run
    outcomes_by_identity: dict[str, dict[str, Any]] = {}
    for row in hypothesis_outcomes or []:
        identity = str(row.get("base_hypothesis_identity_fingerprint") or row.get("hypothesis_identity_fingerprint") or "")
        if identity and identity not in outcomes_by_identity:
            outcomes_by_identity[identity] = row
    queue_enabled = bool(settings.get("advisor_validation_queue_enabled"))
    findings_by_code = {finding["code"]: finding for finding in profit_findings}
    recommendations: list[dict[str, Any]] = []
    cause = str(root_cause.get("classification") or "")
    threshold = root_cause.get("threshold_analysis") or {}
    entry_threshold = _d(threshold.get("entry_threshold"))
    genome = agent.get("genome") if isinstance(agent.get("genome"), dict) else {}
    priority = 1

    def add(**kwargs: Any) -> None:
        nonlocal priority
        if len(recommendations) >= MAX_RECOMMENDATIONS_PER_AGENT:
            return
        recommendations.append(_recommendation(agent=agent, priority=priority, **kwargs))
        priority += 1

    # ---- root-cause driven ------------------------------------------------
    if cause == RISK_GUARD_BLOCK:
        detail = root_cause.get("detail") or {}
        top_reason = str(detail.get("top_reason") or "")
        if threshold.get("min_confidence_above_entry_threshold") and top_reason == "confidence_below_threshold":
            validation, change = _parameter_validation(
                agent=agent,
                parameter="min_confidence",
                direction="decrease",
                runs_by_identity=runs_by_identity,
                queue_enabled=queue_enabled,
                outcomes_by_identity=outcomes_by_identity,
            )
            add(
                code="align_min_confidence_with_entry_threshold",
                root_cause_code=cause,
                domain=DOMAIN_RISK,
                title=_text(
                    "Testa lägre min_confidence så köpsignaler inte avslås av genomet självt",
                    "Test a lower min_confidence so buy signals are not rejected by the genome itself",
                ),
                rationale=_text(
                    f"min_confidence {_fmt(threshold.get('min_confidence'))} ligger över "
                    f"entry_threshold {_fmt(entry_threshold)}. För BUY är confidence = |score|, "
                    "så varje signal mellan de två värdena avslås deterministiskt av Risk Guard.",
                    f"min_confidence {_fmt(threshold.get('min_confidence'))} is above "
                    f"entry_threshold {_fmt(entry_threshold)}. For BUY, confidence = |score|, "
                    "so every signal between the two values is deterministically rejected by Risk Guard.",
                ),
                evidence={
                    "rejected_confidence_below_threshold": detail.get("top_reason_count"),
                    "rejected_entry_reasons": detail.get("rejected_entry_reasons"),
                    "entry_threshold": entry_threshold,
                    "min_confidence": threshold.get("min_confidence"),
                },
                evidence_tier=TIER_DETERMINISTIC,
                expected_effect=_effect(
                    "entries_reaching_sizing",
                    detail.get("top_reason_count"),
                    "buy_intents_in_window",
                    _text(
                        "Antal köpintentioner som avslogs med confidence_below_threshold i fönstret. Säger inget om lönsamhet.",
                        "Buy intents rejected with confidence_below_threshold in the window. Says nothing about profitability.",
                    ),
                ),
                uncertainty=_uncertainty(
                    "medium",
                    _text("Fler godkända köp ger fler affärer, inte nödvändigtvis bättre affärer.",
                          "More approved entries mean more trades, not necessarily better trades."),
                ),
                proposed_change=change,
                validation=validation,
            )
        elif top_reason == "max_drawdown_guard":
            add(
                code="migrate_to_recovery_risk_policy",
                root_cause_code=cause,
                domain=DOMAIN_RISK,
                title=_text(
                    "Flödeslås: överväg migrering till lifecycle-policy-v1 + risk-guard-recovery-v1",
                    "Flow lock: consider migrating to lifecycle-policy-v1 + risk-guard-recovery-v1",
                ),
                rationale=_text(
                    "Legacy-riskpolicyn blockerar alla köp när drawdown nått max_drawdown_pct. "
                    "Utan handel kan drawdown aldrig återhämtas. Recovery-policyn ersätter låset med PROBATION och mindre positioner.",
                    "The legacy risk policy blocks every entry once drawdown reaches max_drawdown_pct. "
                    "Without trading the drawdown can never recover. The recovery policy replaces the lock with PROBATION and smaller positions.",
                ),
                evidence={"rejected_entry_reasons": detail.get("rejected_entry_reasons")},
                evidence_tier=TIER_DETERMINISTIC,
                expected_effect=_effect("agent_can_trade_again", None, "qualitative",
                                        _text("Agenten får små positioner under prövotid i stället för noll.",
                                              "The agent gets small probation-sized positions instead of none.")),
                uncertainty=_uncertainty("medium", _text("Kräver separat beslut om riskpolicy; ändrar riskbeteende.",
                                                         "Needs a separate risk-policy decision; changes risk behaviour.")),
                proposed_change={"kind": "risk_policy_migration", "parameter": "risk_policy_version", "direction": "risk-guard-recovery-v1"},
                validation=_operator_validation(["operator_decision", "agent_policy_migrations"]),
            )

    if cause == MISSING_AI_COMPONENT:
        missing = list((root_cause.get("detail") or {}).get("missing_required_components") or [])
        for role in missing[:2]:
            env, label = COMPONENT_SWITCHES.get(role, (role, role))
            add(
                code=f"enable_component_{role}",
                root_cause_code=cause,
                domain=DOMAIN_FLOW,
                title=_text(f"Slå på komponenten {label}", f"Enable the {label} component"),
                rationale=_text(
                    f"Strategin kräver {role} men komponenten bidrar inte ({env}). Ingen scoreändring kan ersätta en krävd komponent.",
                    f"The strategy requires {role} but the component does not contribute ({env}). No score change can replace a required component.",
                ),
                evidence={"missing_required_components": missing,
                          "component": (components or {}).get(role)},
                evidence_tier=TIER_DETERMINISTIC,
                expected_effect=_effect("required_component_restored", None, "qualitative",
                                        _text("Köp blir möjliga igen när komponenten finns.", "Entries become possible again once the component is available.")),
                uncertainty=_uncertainty("low", _text("Deterministiskt: gaten släpper inte igenom utan komponenten.",
                                                      "Deterministic: the gate does not pass without the component.")),
                proposed_change={"kind": "operational", "parameter": env, "direction": "enable"},
                validation=_operator_validation(["operator_config", "intelligence_run_contains_component"]),
            )

    if cause == MATHEMATICALLY_UNREACHABLE:
        normalization = root_cause.get("normalization") or {}
        v2 = normalization.get("active_contributors_v2") or {}
        if normalization.get("v2_unlocks_buy"):
            validation, change = _categorical_validation(
                agent=agent, runs_by_identity=runs_by_identity, queue_enabled=queue_enabled,
                outcomes_by_identity=outcomes_by_identity,
            )
            add(
                code="test_active_contributors_v2_normalization",
                root_cause_code=cause,
                domain=DOMAIN_SIGNAL,
                title=_text("Testa active-contributors-v2 som versionerat barn",
                            "Test active-contributors-v2 as a versioned child"),
                rationale=_text(
                    f"Under legacy-retained-v1 behåller nämnaren vikt för otillgängliga komponenter, så max score är "
                    f"{_fmt((normalization.get('legacy_retained_v1') or {}).get('max_reachable_buy_score'))}. "
                    f"Under v2 blir max {_fmt(v2.get('max_reachable_buy_score'))}, över tröskeln "
                    f"{_fmt(entry_threshold)}, och required-component-gate-v1 är fortsatt enforced.",
                    f"Under legacy-retained-v1 the denominator keeps weight for unavailable components, so the max score is "
                    f"{_fmt((normalization.get('legacy_retained_v1') or {}).get('max_reachable_buy_score'))}. "
                    f"Under v2 the max becomes {_fmt(v2.get('max_reachable_buy_score'))}, above the threshold "
                    f"{_fmt(entry_threshold)}, and required-component-gate-v1 stays enforced.",
                ),
                evidence={"normalization": normalization},
                evidence_tier=TIER_DETERMINISTIC,
                expected_effect=_effect("buy_threshold_reachable", True, "boolean",
                                        _text("Strukturell nåbarhet, inte lönsamhet.", "Structural reachability, not profitability.")),
                uncertainty=_uncertainty("high", _text("Nåbar score säger inget om edge; FAITHFUL replay avgör.",
                                                       "A reachable score says nothing about edge; FAITHFUL replay decides.")),
                proposed_change=change,
                validation=validation,
            )
        else:
            missing = list(root_cause.get("weighted_unavailable_components") or [])
            gate = normalization.get("required_component_gate_under_v2") or {}
            add(
                code="restore_weighted_components",
                root_cause_code=cause,
                domain=DOMAIN_FLOW,
                title=_text("Återställ de otillgängliga komponenterna", "Restore the unavailable components"),
                rationale=_text(
                    f"Normalisering v2 löser inte problemet: {'gaten saknar ' + ', '.join(gate.get('missing_required_components') or []) if normalization.get('v2_blocked_by_required_gate') else 'score når inte tröskeln ens under v2'}. "
                    f"Otillgängliga viktade komponenter: {', '.join(missing) or 'inga'}.",
                    f"Normalization v2 does not solve this: {'the gate is missing ' + ', '.join(gate.get('missing_required_components') or []) if normalization.get('v2_blocked_by_required_gate') else 'the score does not reach the threshold even under v2'}. "
                    f"Unavailable weighted components: {', '.join(missing) or 'none'}.",
                ),
                evidence={"normalization": normalization, "unavailable": missing},
                evidence_tier=TIER_DETERMINISTIC,
                expected_effect=_effect("buy_threshold_reachable", None, "boolean",
                                        _text("Strukturell nåbarhet återställs när komponenterna finns.", "Structural reachability returns once the components exist.")),
                uncertainty=_uncertainty("low", _text("Deterministisk score-aritmetik.", "Deterministic score arithmetic.")),
                proposed_change={"kind": "operational", "parameter": ",".join(missing), "direction": "enable"},
                validation=_operator_validation(["operator_config"]),
            )

    # No-near-miss agents still get a *research* route when point-in-time
    # v2-only decisions have independently matured and show a positive net
    # counterfactual across periods and market regimes. Historical validation
    # must still run before any strategy version can change.
    if (
        (cold_normalization or {}).get("status") == "profitable_candidate"
        and str(agent.get("lifecycle_state") or "").upper() == "ACTIVE"
        and root_cause.get("gate_integrity_ok") is True
        and cause not in {
            "technically_broken", "not_evaluated", "colony_not_deciding",
            "execution_halted", "lifecycle_no_new_entry",
            "missing_ai_component",
        }
    ):
        validation, change = _categorical_validation(
            agent=agent,
            runs_by_identity=runs_by_identity,
            queue_enabled=queue_enabled,
            outcomes_by_identity=outcomes_by_identity,
        )
        add(
            code="test_active_contributors_v2_cold_signal",
            root_cause_code=cause,
            domain=DOMAIN_SIGNAL,
            title=_text(
                "Validera v2-normalisering för kalla signaler",
                "Validate v2 normalization for cold signals",
            ),
            rationale=_text(
                "Separata, mogna HOLD-utfall visar positivt beräknat netto "
                "för signaler som bara v2 skulle släppa igenom. Detta "
                "är screening, inte bevis för lönsamhet.",
                "Matured, non-overlapping HOLD outcomes have positive "
                "estimated net value for v2-only entries. This is "
                "screening evidence, not proof of profitability.",
            ),
            evidence={"cold_normalization": cold_normalization},
            evidence_tier=TIER_INDICATIVE,
            expected_effect=_effect(
                "historical_validation_requested", True, "boolean",
                _text(
                    "Kräver fortsatt purged walk-forward och promotion gates.",
                    "Still requires purged walk-forward and promotion gates.",
                ),
            ),
            uncertainty=_uncertainty(
                "high",
                _text(
                    "HOLD-kontrafaktiska utfall saknar verklig exekveringsväg.",
                    "HOLD counterfactuals do not prove executable entry paths.",
                ),
            ),
            proposed_change=change,
            validation=validation,
        )

    multi_period = _multi_period_hypothesis(inactivity)
    if cause == WEAK_SIGNAL and str(root_cause.get("confidence")) in {"medium", "high"}:
        validation, change = _parameter_validation(
            agent=agent, parameter="entry_threshold", direction="decrease",
            runs_by_identity=runs_by_identity, queue_enabled=queue_enabled,
            outcomes_by_identity=outcomes_by_identity,
        )
        crossing = {
            value: decisions_crossing(buckets, Decimal(value))
            for value in change.get("candidate_values") or []
        }
        window_tier = TIER_INDICATIVE if int(threshold.get("decisions") or 0) >= 200 else TIER_OBSERVATION
        period_tier = (
            str(multi_period.get("evidence_tier") or TIER_OBSERVATION)
            if multi_period and multi_period.get("parameter") == "entry_threshold" else TIER_OBSERVATION
        )
        add(
            code="test_lower_entry_threshold",
            root_cause_code=cause,
            domain=DOMAIN_SIGNAL,
            title=_text("Testa lägre entry_threshold i parameterspåret",
                        "Test a lower entry_threshold in the parameter track"),
            rationale=_text(
                f"Högsta score var {_fmt(threshold.get('max_score'))} mot tröskeln {_fmt(entry_threshold)} över "
                f"{threshold.get('decisions')} beslut, med {threshold.get('near_misses_within_0_05')} nästan-träffar. "
                "Signalen är svag men nåbar, så en bunden sänkning är en legitim hypotes.",
                f"The highest score was {_fmt(threshold.get('max_score'))} against the threshold {_fmt(entry_threshold)} over "
                f"{threshold.get('decisions')} decisions, with {threshold.get('near_misses_within_0_05')} near misses. "
                "The signal is weak but reachable, so a bounded reduction is a legitimate hypothesis.",
            ),
            evidence={
                "threshold_analysis": threshold,
                "decisions_crossing_by_candidate_value": crossing,
                "multi_period": _multi_period_evidence(inactivity) if period_tier != TIER_OBSERVATION else None,
            },
            evidence_tier=_strongest_tier(window_tier, period_tier),
            expected_effect=_effect(
                "additional_buy_signals", crossing, "decisions_in_window_by_value",
                _text("Antal persisterade beslut vars score hade passerat respektive kandidatvärde. Proxy för aktivitet, inte avkastning.",
                      "Persisted decisions whose score would have crossed each candidate value. A proxy for activity, not return."),
            ),
            uncertainty=_uncertainty("high",
                                     _text("Fler signaler kan vara fler dåliga affärer; bara purged walk-forward avgör.",
                                           "More signals may be more bad trades; only purged walk-forward decides."),
                                     _text("Fönstret kan vara en ovanligt lugn period.", "The window may be an unusually quiet period.")),
            proposed_change=change,
            validation=validation,
        )

    if (
        multi_period
        and multi_period.get("parameter") in {"entry_threshold", "min_confidence"}
        and not any(
            item.get("hypothesis_identity_fingerprint")
            and item.get("hypothesis_identity_fingerprint") == multi_period.get("hypothesis_identity_fingerprint")
            for item in recommendations
        )
    ):
        parameter = str(multi_period["parameter"])
        validation, change = _parameter_validation(
            agent=agent, parameter=parameter, direction=str(multi_period.get("direction") or "decrease"),
            runs_by_identity=runs_by_identity, queue_enabled=queue_enabled,
            outcomes_by_identity=outcomes_by_identity,
        )
        summary = (inactivity or {}).get("summary") or {}
        add(
            code=f"multi_period_{parameter}_{multi_period.get('direction')}",
            root_cause_code=cause or None,
            domain=DOMAIN_SIGNAL if parameter == "entry_threshold" else DOMAIN_RISK,
            title=_text(
                f"Flerperiodsanalys: testa lägre {parameter} i parameterspåret",
                f"Multi-period analysis: test a lower {parameter} in the parameter track",
            ),
            rationale=_text(
                str(((inactivity or {}).get("explanation") or {}).get("sv") or ""),
                str(((inactivity or {}).get("explanation") or {}).get("en") or ""),
            ),
            evidence={"multi_period": _multi_period_evidence(inactivity)},
            evidence_tier=str(multi_period.get("evidence_tier") or TIER_OBSERVATION),
            expected_effect=_effect(
                "periods_with_near_misses",
                summary.get("periods_with_near_misses"),
                "weeks_in_window",
                _text("Veckor där signalen låg inom 0.05 av tröskeln utan att korsa. Proxy för aktivitet, inte avkastning.",
                      "Weeks in which the signal came within 0.05 of the threshold without crossing. A proxy for activity, not return."),
            ),
            uncertainty=_uncertainty(
                "high" if str(multi_period.get("evidence_tier")) == TIER_OBSERVATION else "medium",
                _text("Fler signaler kan vara fler dåliga affärer; bara purged walk-forward avgör.",
                      "More signals may be more bad trades; only purged walk-forward decides."),
            ),
            proposed_change=change,
            validation=validation,
        )

    if cause == NEUTRAL_MARKET_SIGNAL:
        add(
            code="hold_is_legitimate",
            root_cause_code=cause,
            domain=DOMAIN_SIGNAL,
            title=_text("Ingen ändring: agenten väntar korrekt på stödjande marknadsläge",
                        "No change: the agent correctly waits for a supportive market state"),
            rationale=_text(
                "Komponenterna finns och tröskeln är nåbar, men nuvarande News/Macro-läge räcker inte ens med maximal Quant. "
                "Att sänka tröskeln här skulle köpa mot makrokontexten.",
                "Components are available and the threshold is reachable, but the current News/Macro state is insufficient even with maximal Quant. "
                "Lowering the threshold here would buy against the macro context.",
            ),
            evidence=root_cause.get("detail") or {},
            evidence_tier=TIER_DETERMINISTIC,
            expected_effect=_effect("none", None, "qualitative", _text("Ingen åtgärd.", "No action.")),
            uncertainty=_uncertainty("low", _text("Deterministiskt tillstånd i senaste intelligence-körningen.",
                                                  "Deterministic state of the latest intelligence run.")),
            proposed_change={"kind": "none", "parameter": None, "direction": None},
            validation={**_research_validation(MECHANISM_NONE, ()), "blockers": []},
        )

    if cause == SAFETY_FILTER_BLOCK:
        vetoes = root_cause.get("safety_filter_vetoes") or {}
        dominant = max(vetoes.items(), key=lambda item: item[1])[0] if vetoes else None
        if dominant == "higher_timeframe":
            add(
                code="review_higher_timeframe_filter",
                root_cause_code=cause,
                domain=DOMAIN_REGIME,
                title=_text("Forskningsfråga: är det högre tidsramsfiltret för strikt?",
                            "Research question: is the higher-timeframe filter too strict?"),
                rationale=_text(
                    f"{vetoes.get('higher_timeframe')} köpsignaler stoppades av allowed_biases på 4h. Filtret skyddar mot köp i björnkontext och ska inte lättas utan frysta kontrafaktualer.",
                    f"{vetoes.get('higher_timeframe')} buy signals were stopped by the 4h allowed_biases. The filter protects against buying in a bearish context and must not be relaxed without frozen counterfactuals.",
                ),
                evidence={"vetoes": vetoes},
                evidence_tier=TIER_OBSERVATION,
                expected_effect=_effect("unknown", None, "qualitative",
                                        _text("Beror helt på kontrafaktualen.", "Depends entirely on the counterfactual.")),
                uncertainty=_uncertainty("high", _text("Filtret är inte parametersvepbart; kräver forskningsregel.",
                                                       "The filter is not parameter-sweepable; needs a research rule.")),
                proposed_change={"kind": "research_rule", "parameter": "higher_timeframe_entry_filter.allowed_biases", "direction": "review"},
                validation=_research_validation(MECHANISM_REGIME_RESEARCH),
            )

    # ---- profitability driven ---------------------------------------------
    n = int(profile.get("n") or 0)

    def finding_tier(code: str) -> str:
        finding = findings_by_code.get(code) or {}
        return str(finding.get("evidence_tier") or TIER_OBSERVATION)

    if "friction_destroys_edge" in findings_by_code or "high_friction_drag" in findings_by_code:
        code = "friction_destroys_edge" if "friction_destroys_edge" in findings_by_code else "high_friction_drag"
        add(
            code="test_economic_entry_gate",
            root_cause_code=code,
            domain=DOMAIN_ENTRY,
            title=_text("Testa economic-entry-gate-v1 (uppsida måste överstiga friktion)",
                        "Test economic-entry-gate-v1 (upside must exceed friction)"),
            rationale=_text(
                f"Avgifter och slippage {_fmt(profile.get('friction_usd'), 2)} USD mot netto {_fmt(profile.get('net_pnl_usd'), 2)} USD på {n} affärer. "
                f"Varje affär måste röra sig {_fmt(profile.get('break_even_move_pct'), 2)} % för break-even. Gaten finns i economic_entry_gate.py men är inte inkopplad.",
                f"Fees and slippage {_fmt(profile.get('friction_usd'), 2)} USD against net {_fmt(profile.get('net_pnl_usd'), 2)} USD over {n} trades. "
                f"Every trade must move {_fmt(profile.get('break_even_move_pct'), 2)} % to break even. The gate exists in economic_entry_gate.py but is not wired in.",
            ),
            evidence=(findings_by_code[code].get("evidence") or {}),
            evidence_tier=finding_tier(code),
            expected_effect=_effect("friction_share_of_loss_reduced", None, "qualitative",
                                    _text("Färre affärer utan tillräcklig uppsida; storlek avgörs i replay.",
                                          "Fewer trades without sufficient upside; magnitude decided in replay.")),
            uncertainty=_uncertainty("medium", _text("Gaten är bara utvärderad i scriptdiagnostik hittills.",
                                                     "The gate has only been evaluated in script diagnostics so far.")),
            proposed_change={"kind": "research_rule", "parameter": "economic_entry_gate", "direction": "enable_in_replay"},
            validation=_research_validation(MECHANISM_ENTRY_RESEARCH),
        )

    if "entries_without_opportunity" in findings_by_code:
        finding = findings_by_code["entries_without_opportunity"]
        validation, change = _parameter_validation(
            agent=agent, parameter="entry_threshold", direction="increase",
            runs_by_identity=runs_by_identity, queue_enabled=queue_enabled,
            outcomes_by_identity=outcomes_by_identity,
        )
        add(
            code="test_stricter_entry_threshold",
            root_cause_code="entries_without_opportunity",
            domain=DOMAIN_ENTRY,
            title=_text("Testa striktare entry_threshold: köpen får sällan medvind",
                        "Test a stricter entry_threshold: entries rarely get follow-through"),
            rationale=_text(
                f"{(finding.get('evidence') or {}).get('losses_without_opportunity')} av {profile.get('losses')} förluster nådde aldrig break-even-MFE. "
                "Problemet är entrykvalitet. Ett högre tröskelvärde är den enda entryparametern i det autonoma registret; "
                "resistance-room och run-up-filter kräver forskningsregler.",
                f"{(finding.get('evidence') or {}).get('losses_without_opportunity')} of {profile.get('losses')} losses never reached break-even MFE. "
                "The problem is entry quality. A higher threshold is the only entry parameter in the autonomous registry; "
                "resistance-room and run-up filters need research rules.",
            ),
            evidence=finding.get("evidence") or {},
            evidence_tier=finding_tier("entries_without_opportunity"),
            expected_effect=_effect("fewer_low_quality_entries", None, "qualitative",
                                    _text("Färre affärer; om de svagaste signalerna står för förlusterna förbättras förväntansvärdet.",
                                          "Fewer trades; if the weakest signals carry the losses, expectancy improves.")),
            uncertainty=_uncertainty("high", _text("Score vid entry är inte bevisat kopplad till MFE i detta urval.",
                                                   "Entry score is not proven to relate to MFE in this sample.")),
            proposed_change=change,
            validation=validation,
        )

    if "profit_giveback" in findings_by_code:
        finding = findings_by_code["profit_giveback"]
        validation, change = _parameter_validation(
            agent=agent, parameter="take_profit_rr", direction="decrease",
            runs_by_identity=runs_by_identity, queue_enabled=queue_enabled,
            outcomes_by_identity=outcomes_by_identity,
        )
        add(
            code="test_lower_take_profit_rr",
            root_cause_code="profit_giveback",
            domain=DOMAIN_EXIT,
            title=_text("Testa lägre take_profit_rr: vinster släpps tillbaka",
                        "Test a lower take_profit_rr: winners are given back"),
            rationale=_text(
                f"{(finding.get('evidence') or {}).get('losses_after_giveback')} förluster var över break-even innan de stängdes med förlust. "
                f"Nuvarande take_profit_rr {_fmt(genome.get('take_profit_rr'), 2)} nås sällan; en lägre nivå låser vinst tidigare. "
                "Den frysta +1,0 %/0,5 %-trailinghypotesen är redan testad utan nytta och ska inte upprepas.",
                f"{(finding.get('evidence') or {}).get('losses_after_giveback')} losses were above break-even before closing at a loss. "
                f"The current take_profit_rr {_fmt(genome.get('take_profit_rr'), 2)} is rarely reached; a lower level locks profit earlier. "
                "The frozen +1.0 %/0.5 % trailing hypothesis was already tested without benefit and must not be repeated.",
            ),
            evidence=finding.get("evidence") or {},
            evidence_tier=finding_tier("profit_giveback"),
            expected_effect=_effect("giveback_losses_converted", (finding.get("evidence") or {}).get("losses_after_giveback"), "trades_in_window",
                                    _text("Övre gräns: förluster som passerade break-even. Verklig effekt beror på var TP hade träffat.",
                                          "Upper bound: losses that passed break-even. Real effect depends on where TP would have hit.")),
            uncertainty=_uncertainty("medium", _text("Lägre TP kapar också vinnarna.", "A lower TP also caps the winners.")),
            proposed_change=change,
            validation=validation,
        )

    if "stop_loss_dominates" in findings_by_code:
        finding = findings_by_code["stop_loss_dominates"]
        winners_mae = _d(profile.get("mean_mae_winners_pct"))
        stop_pct = _d(genome.get("stop_loss_pct"))
        tight = (
            winners_mae is not None and stop_pct is not None
            and winners_mae >= stop_pct * Decimal("100") * Decimal("0.8")
        )
        if tight:
            validation, change = _parameter_validation(
                agent=agent, parameter="stop_loss_pct", direction="increase",
                runs_by_identity=runs_by_identity, queue_enabled=queue_enabled,
            outcomes_by_identity=outcomes_by_identity,
            )
            add(
                code="test_wider_stop_loss",
                root_cause_code="stop_loss_dominates",
                domain=DOMAIN_RISK,
                title=_text("Testa bredare stop_loss_pct: vinnarna tangerar stoppen",
                            "Test a wider stop_loss_pct: winners graze the stop"),
                rationale=_text(
                    f"Vinnande affärer hade i snitt {_fmt(winners_mae, 2)} % MAE mot stopp på {_fmt(stop_pct * 100 if stop_pct else None, 2)} %. "
                    "Stoppen sitter inne i normalt brus. Positionsstorleken följer stoppet via risk_per_trade_pct, så risken per affär ändras inte.",
                    f"Winning trades averaged {_fmt(winners_mae, 2)} % MAE against a {_fmt(stop_pct * 100 if stop_pct else None, 2)} % stop. "
                    "The stop sits inside normal noise. Position size follows the stop through risk_per_trade_pct, so risk per trade is unchanged.",
                ),
                evidence={**(finding.get("evidence") or {}), "mean_mae_winners_pct": winners_mae},
                evidence_tier=finding_tier("stop_loss_dominates"),
                expected_effect=_effect("fewer_noise_stop_outs", None, "qualitative",
                                        _text("Färre stoppar i brus; större förlust när stoppen träffar.",
                                              "Fewer noise stop-outs; larger loss when the stop hits.")),
                uncertainty=_uncertainty("medium", _text("MAE-fördelningen är fönsterspecifik.", "The MAE distribution is window specific.")),
                proposed_change=change,
                validation=validation,
            )

    if "max_hold_exits_losing" in findings_by_code:
        finding = findings_by_code["max_hold_exits_losing"]
        validation, change = _parameter_validation(
            agent=agent, parameter="exit_threshold", direction="decrease",
            runs_by_identity=runs_by_identity, queue_enabled=queue_enabled,
            outcomes_by_identity=outcomes_by_identity,
        )
        add(
            code="test_earlier_signal_exit",
            root_cause_code="max_hold_exits_losing",
            domain=DOMAIN_EXIT,
            title=_text("Testa tidigare signalexit (lägre exit_threshold)",
                        "Test an earlier signal exit (lower exit_threshold)"),
            rationale=_text(
                "Affärer som stängs av tidsstopp förlorar i snitt. En lägre exit_threshold låter score-exiten stänga innan max hold.",
                "Trades closed by the time stop lose on average. A lower exit_threshold lets the score exit close before max hold.",
            ),
            evidence=finding.get("evidence") or {},
            evidence_tier=finding_tier("max_hold_exits_losing"),
            expected_effect=_effect("max_hold_losses_cut_earlier", None, "qualitative",
                                    _text("Beror på score-banan efter entry.", "Depends on the score path after entry.")),
            uncertainty=_uncertainty("high", _text("Score-exit kan också stänga vinnare för tidigt.", "A score exit can also close winners too early.")),
            proposed_change=change,
            validation=validation,
        )

    if "regime_concentrated_losses" in findings_by_code:
        finding = findings_by_code["regime_concentrated_losses"]
        regime = (finding.get("evidence") or {}).get("regime")
        add(
            code="test_regime_filter",
            root_cause_code="regime_concentrated_losses",
            domain=DOMAIN_REGIME,
            title=_text(f"Testa regimfilter som blockerar köp i {regime}",
                        f"Test a regime filter that blocks entries in {regime}"),
            rationale=_text(
                f"Förlusterna samlas i regimen {regime}. Market Regime v2 är deterministisk och point-in-time, så ett filter kan replayas troget.",
                f"Losses concentrate in the {regime} regime. Market Regime v2 is deterministic and point-in-time, so a filter can be replayed faithfully.",
            ),
            evidence=finding.get("evidence") or {},
            evidence_tier=finding_tier("regime_concentrated_losses"),
            expected_effect=_effect("regime_losses_avoided", (finding.get("evidence") or {}).get("regime_stats", {}).get("net_pnl_usd"), "usd_in_window",
                                    _text("Övre gräns: regimens nettoförlust i fönstret.", "Upper bound: the regime's net loss in the window.")),
            uncertainty=_uncertainty("high", _text("Regimklassning vid entry är ofta sen; filtret missar också vinnare i regimen.",
                                                   "Regime classification at entry is often late; the filter also skips winners in the regime.")),
            proposed_change={"kind": "research_rule", "parameter": "regime_filter", "direction": f"block_{regime}"},
            validation=_research_validation(MECHANISM_REGIME_RESEARCH),
        )

    return recommendations


# Public alias: the report's process view maps Learning Analyzer runs with
# the same status semantics as advisor recommendations.
run_status = _run_status


__all__ = [
    "run_status",
    "MAX_RECOMMENDATIONS_PER_AGENT",
    "MECHANISM_PARAMETER_TRACK",
    "RECOMMENDATIONS_VERSION",
    "STATUS_NOT_QUEUED",
    "build_agent_recommendations",
]
