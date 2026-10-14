"""Autonomous Strategy Evolution v1 — learning-side hypothesis policy.

This module turns *persisted* PAPER Learning Analyzer evidence into at most one
bounded research hypothesis per analysis run, using the canonical
``post_trade`` Strategy Candidate plus the existing Closed Learning evolution
queue (``parameter_genome`` track). It never chooses parameter values (the
runner sweeps deterministic, registry-bounded values), never mutates a seed
genome, never touches Risk Guard and has no PAPER/LIVE authority.

Rule/knowledge evidence keeps flowing through C4 -> F4 -> D4/E1-E4 (see
``closed_learning_loop``). This module only covers numeric/categorical genome
parameters, so the two tracks stay separate but share one queue, one
Strategy Version/Challenger bridge and one Promotion chain.

When evidence is insufficient, ambiguous or not historically testable, the
policy fails closed and creates nothing.
"""

from __future__ import annotations

from copy import deepcopy
from decimal import Decimal, InvalidOperation
from typing import Any
from uuid import UUID, uuid4

from app.services.agent_strategy import (
    SCORE_NORMALIZATION_ACTIVE_V2,
    SCORE_NORMALIZATION_LEGACY_V1,
)
from app.services.knowledge_bank import canonical_fingerprint
from app.services.post_trade_parameter_policy import (
    decimal_parameter_value,
)
from app.services.seed_genome_capability import (
    SEED_GENOME_CAPABILITY_CONTRACTS,
)
from app.services.legacy_runtime_parent import (
    PARENT_SOURCE_LEGACY_RUNTIME,
    PARENT_SOURCE_SEED,
    rebuild_parent_from_block,
    resolve_validation_parent,
)
from app.services.strategy_baseline import get_strategy_baseline
from app.services.strategy_parameter_registry import (
    AUTONOMOUS_FORBIDDEN_PARAMETERS,
    AUTONOMOUS_PARAMETER_POLICY_VERSION,
    autonomous_sweep_policy,
)


AUTONOMOUS_EVOLUTION_VERSION = "autonomous-strategy-evolution-v1"
AUTONOMOUS_EVIDENCE_POLICY_VERSION = "autonomous-parameter-evidence-v1"
AUTONOMOUS_CANDIDATE_VERSION = "post-trade-candidate-autonomous-v1"
SCORE_NORMALIZATION_TRIGGER_VERSION = "score-normalization-trigger-v1"

MUTATION_KIND_NUMERIC = "numeric_parameter"
MUTATION_KIND_CATEGORICAL = "categorical_score_normalization"

# Provisional research-trigger floors. They decide only whether bounded
# historical research may *start*; they never promote anything. Promotion
# still requires the full Replay -> walk-forward -> regime -> consistency ->
# Evidence Policy -> PAPER Shadow -> Promotion Gate chain.
EVIDENCE_FLOORS: dict[str, Any] = {
    "min_sample_size": 30,
    "min_winner_samples": 10,
    "min_loser_samples": 10,
    "min_feature_coverage_pct": Decimal("80"),
    "min_abs_effect_size": Decimal("0.30"),
    "min_direction_consistency": Decimal("0.60"),
    "min_partition_ic_count": 2,
    "min_partition_sign_consistency": Decimal("0.60"),
    "require_rank_ic_sign_agreement": True,
    "threshold_calibration_status": "PROVISIONAL_RESEARCH_TRIGGER_ONLY",
}

NORMALIZATION_FLOORS: dict[str, Any] = {
    "min_entry_snapshots": 20,
    "min_diluted_snapshot_pct": Decimal("80"),
}

# Persisted Learning Analyzer feature -> canonical genome parameter.
# Direction semantics are uniform: a feature that is higher in winning
# PAPER trades (and has a positive rank IC) proposes an *increase*.
AUTONOMOUS_FEATURE_PARAMETER_MAP: dict[str, str] = {
    "entry_strategy_score": "entry_threshold",
    "entry_confidence": "min_confidence",
    "quant_component": "weights.quant",
    "news_component": "weights.news",
    "macro_component": "weights.macro",
    "timeframe_score_1m": "timeframe_weights.1",
    "timeframe_score_5m": "timeframe_weights.5",
    "timeframe_score_15m": "timeframe_weights.15",
    "timeframe_score_60m": "timeframe_weights.60",
}

# FAITHFUL historical replay keeps News/Macro/Chief neutral (no point-in-time
# history). A weight for an unreconstructable component cannot be causally
# validated historically, so it is never auto-mutated in v1.
HISTORICALLY_UNRECONSTRUCTABLE_PARAMETERS: frozenset[str] = frozenset(
    {"weights.news", "weights.macro", "weights.chief"}
)

HISTORICALLY_RECONSTRUCTABLE_COMPONENTS: frozenset[str] = frozenset(
    {"quant"}
)


def _authority() -> dict[str, bool]:
    return {
        "candidate_creation": True,
        "historical_validation_queue": True,
        "challenger_creation": False,
        "paper_mutation": False,
        "seed_genome_mutation": False,
        "risk_guard_mutation": False,
        "promotion": False,
        "paper_activation": False,
        "execution_authority": False,
        "live_authority": False,
    }


def _decimal(value: Any) -> Decimal | None:
    if value is None or isinstance(value, bool):
        return None
    try:
        parsed = Decimal(str(value))
    except (InvalidOperation, TypeError, ValueError):
        return None
    return parsed if parsed.is_finite() else None


def _values_equal(left: Any, right: Any) -> bool:
    if isinstance(left, dict) and isinstance(right, dict):
        if set(left) != set(right):
            return False
        return all(_values_equal(left[key], right[key]) for key in left)
    if isinstance(left, (list, tuple)) and isinstance(
        right,
        (list, tuple),
    ):
        return len(left) == len(right) and all(
            _values_equal(a, b) for a, b in zip(left, right)
        )
    if isinstance(left, bool) or isinstance(right, bool):
        return left is right
    left_number = _decimal(left)
    right_number = _decimal(right)
    if left_number is not None and right_number is not None:
        return left_number == right_number
    return left == right


def genome_fingerprint(genome: dict[str, Any]) -> str:
    return canonical_fingerprint(genome)


def evaluate_paper_parent_consistency(
    *,
    observations: list[dict[str, Any]],
    parent_genome: dict[str, Any],
) -> dict[str, Any]:
    """PAPER evidence must come from the exact parent being mutated.

    Every observation must carry a persisted entry genome that agrees with
    every key of the frozen parent genome. Extra runtime metadata keys are
    tolerated; any differing strategy key fails closed.
    """

    missing = 0
    mismatched: set[str] = set()
    for item in observations:
        genome = item.get("entry_genome")
        if not isinstance(genome, dict) or not genome:
            missing += 1
            continue
        for key, value in parent_genome.items():
            if key not in genome or not _values_equal(
                genome[key],
                value,
            ):
                mismatched.add(str(key))
    consistent = bool(observations) and missing == 0 and not mismatched
    return {
        "consistent": consistent,
        "observation_count": len(observations),
        "missing_entry_genome_count": missing,
        "mismatched_parent_keys": sorted(mismatched),
        "parent_genome_fingerprint": genome_fingerprint(parent_genome),
    }


def _direction_for(finding: dict[str, Any]) -> str | None:
    direction = str(finding.get("direction") or "")
    if direction == "higher_in_wins":
        return "increase"
    if direction == "lower_in_wins":
        return "decrease"
    return None


def evaluate_parameter_finding(
    *,
    finding: dict[str, Any],
    analysis: dict[str, Any],
    parent_genome: dict[str, Any],
) -> dict[str, Any]:
    feature = str(finding.get("feature") or "")
    reasons: list[str] = []
    parameter = AUTONOMOUS_FEATURE_PARAMETER_MAP.get(feature)
    direction = _direction_for(finding)
    effectiveness = (
        finding.get("effectiveness")
        if isinstance(finding.get("effectiveness"), dict)
        else {}
    )

    if parameter is None:
        reasons.append("unmapped_feature")
    else:
        if parameter in AUTONOMOUS_FORBIDDEN_PARAMETERS:
            reasons.append("risk_parameter_forbidden")
        if parameter in HISTORICALLY_UNRECONSTRUCTABLE_PARAMETERS:
            reasons.append("historical_component_not_reconstructable")
        if autonomous_sweep_policy(parameter) is None:
            reasons.append("parameter_not_autonomously_optimizable")
        if decimal_parameter_value(parent_genome, parameter) is None:
            reasons.append("parameter_not_in_parent_genome")
    if direction is None:
        reasons.append("no_actionable_direction")
    if str(finding.get("status") or "") == "no_data":
        reasons.append("no_comparable_data")

    winners = int(finding.get("winner_samples") or 0)
    losers = int(finding.get("loser_samples") or 0)
    if winners < EVIDENCE_FLOORS["min_winner_samples"]:
        reasons.append("insufficient_winner_samples")
    if losers < EVIDENCE_FLOORS["min_loser_samples"]:
        reasons.append("insufficient_loser_samples")
    sample_size = int(analysis.get("sample_size") or 0)
    coverage = (
        Decimal(winners + losers) / Decimal(sample_size) * Decimal("100")
        if sample_size > 0
        else Decimal("0")
    )
    if coverage < EVIDENCE_FLOORS["min_feature_coverage_pct"]:
        reasons.append("insufficient_feature_coverage")

    effect = _decimal(finding.get("effect_size"))
    if effect is None or abs(effect) < EVIDENCE_FLOORS["min_abs_effect_size"]:
        reasons.append("weak_effect_size")
    consistency = _decimal(finding.get("direction_consistency"))
    if (
        consistency is None
        or consistency < EVIDENCE_FLOORS["min_direction_consistency"]
    ):
        reasons.append("inconsistent_partition_direction")

    rank_ic = _decimal(effectiveness.get("rank_ic"))
    if rank_ic is None or effectiveness.get("status") != "available":
        reasons.append("missing_feature_effectiveness")
    elif direction is not None and (
        (direction == "increase" and rank_ic <= 0)
        or (direction == "decrease" and rank_ic >= 0)
    ):
        reasons.append("rank_ic_sign_disagrees_with_direction")
    if (
        int(effectiveness.get("partition_ic_count") or 0)
        < EVIDENCE_FLOORS["min_partition_ic_count"]
    ):
        reasons.append("insufficient_ic_partitions")
    partition_sign = _decimal(
        effectiveness.get("partition_sign_consistency")
    )
    if (
        partition_sign is None
        or partition_sign
        < EVIDENCE_FLOORS["min_partition_sign_consistency"]
    ):
        reasons.append("unstable_partition_ic_sign")

    return {
        "feature": feature,
        "parameter": parameter,
        "direction": direction,
        "qualified": not reasons,
        "reasons": sorted(set(reasons)),
        "metrics": {
            "winner_samples": winners,
            "loser_samples": losers,
            "feature_coverage_pct": str(coverage),
            "effect_size": str(effect) if effect is not None else None,
            "direction_consistency": (
                str(consistency) if consistency is not None else None
            ),
            "rank_ic": str(rank_ic) if rank_ic is not None else None,
            "partition_ic_count": int(
                effectiveness.get("partition_ic_count") or 0
            ),
            "partition_sign_consistency": (
                str(partition_sign) if partition_sign is not None else None
            ),
        },
    }


def _analysis_blocks(analysis: dict[str, Any]) -> list[str]:
    reasons: list[str] = []
    if analysis.get("data_source") != "paper":
        reasons.append("paper_data_source_required")
    if str(analysis.get("evidence_quality") or "") in {"", "insufficient"}:
        reasons.append("insufficient_evidence_quality")
    if int(analysis.get("sample_size") or 0) < EVIDENCE_FLOORS[
        "min_sample_size"
    ]:
        reasons.append("insufficient_sample_size")
    if int(analysis.get("winner_count") or 0) < EVIDENCE_FLOORS[
        "min_winner_samples"
    ]:
        reasons.append("insufficient_winners")
    if int(analysis.get("loser_count") or 0) < EVIDENCE_FLOORS[
        "min_loser_samples"
    ]:
        reasons.append("insufficient_losers")
    return reasons


def _resolve_parent(
    lineage: str,
) -> tuple[Any | None, list[str]]:
    try:
        baseline = get_strategy_baseline(lineage)
    except ValueError:
        return None, ["ambiguous_parent_baseline"]
    if baseline is None:
        return None, ["no_canonical_parent_baseline"]
    if baseline.source != "seed":
        # Only seed weighted-signal genomes have a runtime-faithful replay.
        return None, ["parent_not_runtime_faithful"]
    return baseline, []


def hypothesis_identity(
    *,
    lineage: str,
    parent_genome_fingerprint: str,
    mutation_kind: str,
    parameter: str,
    direction: str,
) -> str:
    return canonical_fingerprint(
        {
            "identity_version": AUTONOMOUS_EVOLUTION_VERSION,
            "parameter_registry_version": (
                AUTONOMOUS_PARAMETER_POLICY_VERSION
            ),
            "track": "parameter_genome",
            "lineage": lineage,
            "parent_genome_fingerprint": parent_genome_fingerprint,
            "mutation_kind": mutation_kind,
            "parameter": parameter,
            "direction": direction,
        }
    )


def _candidate_payload(
    *,
    analysis: dict[str, Any],
    analysis_run_id: UUID | None,
    dataset_fingerprint: str | None,
    baseline: Any,
    mutation_kind: str,
    parameter: str,
    direction: str,
    evidence: dict[str, Any],
    selection: dict[str, Any],
    consistency: dict[str, Any],
    created_by: str = AUTONOMOUS_EVOLUTION_VERSION,
    source_reference: dict[str, Any] | None = None,
    parent_legacy: dict[str, Any] | None = None,
    trigger_evidence_policy: dict[str, Any] | None = None,
) -> dict[str, Any]:
    parent_genome = deepcopy(baseline.genome)
    parent_fingerprint = genome_fingerprint(parent_genome)
    source_run_id = str(analysis_run_id) if analysis_run_id is not None else None
    identity = hypothesis_identity(
        lineage=baseline.lineage,
        parent_genome_fingerprint=parent_fingerprint,
        mutation_kind=mutation_kind,
        parameter=parameter,
        direction=direction,
    )
    autonomous = {
        "version": AUTONOMOUS_EVOLUTION_VERSION,
        "evidence_policy_version": AUTONOMOUS_EVIDENCE_POLICY_VERSION,
        "parameter_registry_version": (
            AUTONOMOUS_PARAMETER_POLICY_VERSION
        ),
        "track": "parameter_genome",
        "mutation_kind": mutation_kind,
        "parameter": parameter,
        "direction": direction,
        "hypothesis_identity_fingerprint": identity,
        "parent": {
            "lineage": baseline.lineage,
            "source": baseline.source,
            "strategy_type": baseline.strategy_type,
            "genome": parent_genome,
            "genome_fingerprint": parent_fingerprint,
            # A versioned legacy runtime parent records how it was derived
            # (seed fingerprint + missing keys + runtime defaults) so the
            # runner can rebuild and verify it before planning.
            **({"legacy": deepcopy(parent_legacy)} if parent_legacy else {}),
        },
        "paper_parent_consistency": consistency,
        "evidence": evidence,
        "selection": selection,
        "evidence_floors": {
            "trigger": trigger_evidence_policy if trigger_evidence_policy is not None else EVIDENCE_FLOORS,
            "normalization": NORMALIZATION_FLOORS,
        },
        "source_analysis_run_id": source_run_id,
        "source_dataset_fingerprint": dataset_fingerprint,
        "one_parameter_per_child": True,
        "seed_genome_mutated": False,
        "authority": _authority(),
        "live_authority": False,
        "execution_authority": False,
    }
    trigger_fingerprint = canonical_fingerprint(
        {
            "trigger_version": AUTONOMOUS_EVOLUTION_VERSION,
            "source_analysis_run_id": source_run_id,
            "source_dataset_fingerprint": dataset_fingerprint,
            "hypothesis_identity_fingerprint": identity,
        }
    )
    hypothesis = {
        "schema_version": AUTONOMOUS_CANDIDATE_VERSION,
        "hypothesis_type": (
            "feature_direction"
            if mutation_kind == MUTATION_KIND_NUMERIC
            else "categorical_score_normalization"
        ),
        "feature": evidence.get("feature"),
        "direction": direction,
        "source_analysis_run_id": source_run_id,
        "source_experiment_id": None,
        "authority_level": "none",
        "suggested_experiment": {
            "experiment_type": (
                "autonomous_parameter_sweep"
                if mutation_kind == MUTATION_KIND_NUMERIC
                else "autonomous_categorical_variant"
            ),
            "parameter": parameter,
            "observed_direction": direction,
            "baseline": None,
            "proposed": None,
            "validation_required": True,
            "parameter_value_policy": (
                "deterministic_registry_sweep_at_runner"
                if mutation_kind == MUTATION_KIND_NUMERIC
                else "fixed_versioned_alternative"
            ),
        },
        "autonomous_evolution": autonomous,
    }
    synthesis_fingerprint = canonical_fingerprint(hypothesis)
    candidate_evidence = {
        "schema_version": AUTONOMOUS_CANDIDATE_VERSION,
        "source_analysis_run_id": source_run_id,
        "source_experiment_id": None,
        "data_source": analysis.get("data_source"),
        "analyzer_version": analysis.get("analyzer_version"),
        "analysis_policy_version": analysis.get("analysis_policy_version"),
        "feature_registry_version": analysis.get(
            "feature_registry_version"
        ),
        "evidence_quality": analysis.get("evidence_quality"),
        "lineage": analysis.get("lineage"),
        "symbol": analysis.get("symbol"),
        "strategy_version": analysis.get("strategy_version"),
        "observation_start": analysis.get("observation_start"),
        "observation_end": analysis.get("observation_end"),
        "sample_size": int(analysis.get("sample_size") or 0),
        "winner_count": int(analysis.get("winner_count") or 0),
        "loser_count": int(analysis.get("loser_count") or 0),
        "baseline_source": baseline.source,
        "baseline_strategy_type": baseline.strategy_type,
        "autonomous_evolution": autonomous,
        "provenance": {
            "created_by": created_by,
            "execution_authority": False,
            "paper_mutation_allowed": False,
            "live_authority": False,
        },
    }
    title_value = (
        f"{parameter} {direction}"
        if mutation_kind == MUTATION_KIND_NUMERIC
        else f"{parameter}={direction}"
    )
    return {
        "id": uuid4(),
        "title": (
            f"Autonomous evolution: {baseline.lineage} {title_value}"
        ),
        "strategy_type": baseline.strategy_type,
        "lineage": baseline.lineage,
        "hypothesis": hypothesis,
        "genome": {},
        "evidence": candidate_evidence,
        "hypothesis_identity_fingerprint": identity,
        "trigger_fingerprint": trigger_fingerprint,
        "synthesis_fingerprint": synthesis_fingerprint,
    }


ADVISOR_CANDIDATE_CREATED_BY = "agent-strategy-advisor-v2"


def build_advisor_parameter_candidate(
    *,
    lineage: str,
    mutation_kind: str,
    parameter: str,
    direction: str,
    recommendation: dict[str, Any],
) -> dict[str, Any]:
    """Build a parameter-track candidate from an advisor recommendation.

    The payload has exactly the ``autonomous_evolution`` provenance block the
    isolated runner's ``build_parameter_evolution_plan`` requires, with the
    frozen seed parent, so the proposal is validated by the existing
    discovery/holdout chain instead of a second experiment engine. The
    recommendation itself is the evidence; there is no analysis run.
    """

    # The recommendation names the parent it was formed against: the seed,
    # or a versioned legacy runtime parent that is rebuilt from the seed and
    # the recorded missing keys and must reproduce its fingerprint.
    validation_block = (
        recommendation.get("validation")
        if isinstance(recommendation.get("validation"), dict)
        else {}
    )
    resolved = rebuild_parent_from_block(
        lineage=lineage, parent_block=validation_block.get("parent")
    )
    baseline = resolved.baseline
    parent_blocks = list(resolved.blockers)
    if baseline is None or parent_blocks:
        return {"status": "skipped", "reasons": sorted(set(parent_blocks)) or ["parent_unresolved"]}
    if mutation_kind == MUTATION_KIND_NUMERIC:
        if autonomous_sweep_policy(parameter) is None:
            return {"status": "skipped", "reasons": ["parameter_not_autonomously_optimizable"]}
        if parameter in HISTORICALLY_UNRECONSTRUCTABLE_PARAMETERS:
            return {"status": "skipped", "reasons": ["historical_component_not_reconstructable"]}
        if direction not in {"increase", "decrease"}:
            return {"status": "skipped", "reasons": ["unsupported_direction"]}
    elif mutation_kind == MUTATION_KIND_CATEGORICAL:
        if parameter != "score_normalization_policy" or direction != SCORE_NORMALIZATION_ACTIVE_V2:
            return {"status": "skipped", "reasons": ["unsupported_categorical_candidate"]}
    else:
        return {"status": "skipped", "reasons": ["unsupported_mutation_kind"]}

    recommendation_id = str(recommendation.get("id") or "")
    evidence = {
        "feature": None,
        "recommendation_id": recommendation_id,
        "recommendation_code": recommendation.get("code"),
        "root_cause_code": recommendation.get("root_cause_code"),
        "evidence_tier": recommendation.get("evidence_tier"),
        "recommendation_evidence": recommendation.get("evidence"),
        "expected_effect": recommendation.get("expected_effect"),
        "uncertainty": recommendation.get("uncertainty"),
    }
    selection = {
        "selection_rule": "operator_queued_advisor_recommendation",
        "selection_trial_count": 1,
        "mapped_findings_considered": 1,
        "qualified_findings": 1,
        "rejected_findings": [],
    }
    consistency = {
        "consistent": True,
        "basis": (
            "advisor_requires_agent_genome_equal_to_seed_parent"
            if resolved.kind == PARENT_SOURCE_SEED
            else "advisor_legacy_runtime_parent_equals_agent_effective_genome"
        ),
        "parent_kind": resolved.kind,
    }
    payload = _candidate_payload(
        analysis={"lineage": baseline.lineage, "data_source": "paper"},
        analysis_run_id=None,
        dataset_fingerprint=None,
        baseline=baseline,
        mutation_kind=mutation_kind,
        parameter=parameter,
        direction=direction,
        evidence=evidence,
        selection=selection,
        consistency=consistency,
        created_by=ADVISOR_CANDIDATE_CREATED_BY,
        source_reference={
            "kind": "advisor_recommendation",
            "recommendation_id": recommendation_id,
            "agent_id": recommendation.get("agent_id"),
        },
        parent_legacy=resolved.legacy,
    )
    payload["title"] = (
        f"Advisor proposal: {baseline.lineage} "
        + (f"{parameter} {direction}" if mutation_kind == MUTATION_KIND_NUMERIC else f"{parameter}={direction}")
    )
    return {"status": "candidate", "candidate": payload}


def resolve_paper_evidence_parent(
    *,
    lineage: str,
    seed: Any,
    observations: list[dict[str, Any]],
) -> tuple[Any | None, dict[str, Any], dict[str, Any] | None]:
    """Resolve the frozen parent that PAPER outcome evidence comes from.

    The seed is accepted when every observation's entry genome agrees with
    it (unchanged rule). Otherwise the evidence may still come from one
    versioned legacy runtime parent: every observation must carry a stored
    genome that is ``legacy_sizing_only`` against the seed, and all of them
    must resolve to the *same* parent and the *same* stored identity. Mixed,
    mutated or missing entry genomes fail closed exactly as before.

    Returns ``(baseline, consistency, parent_legacy)``.
    """

    consistency = evaluate_paper_parent_consistency(
        observations=observations,
        parent_genome=seed.genome,
    )
    if consistency["consistent"]:
        return seed, {**consistency, "parent_kind": PARENT_SOURCE_SEED}, None
    resolutions = []
    for item in observations:
        genome = item.get("entry_genome")
        if not isinstance(genome, dict) or not genome:
            return None, consistency, None
        resolutions.append(
            resolve_validation_parent(lineage=lineage, agent_genome=genome)
        )
    if not resolutions or any(
        not resolved.ok or resolved.kind != PARENT_SOURCE_LEGACY_RUNTIME
        for resolved in resolutions
    ):
        return None, consistency, None
    parent_fingerprints = {
        genome_fingerprint(resolved.baseline.genome) for resolved in resolutions
    }
    stored_fingerprints = {
        (resolved.legacy or {}).get("stored_genome_fingerprint")
        for resolved in resolutions
    }
    if len(parent_fingerprints) != 1 or len(stored_fingerprints) != 1:
        return None, {
            **consistency,
            "legacy_parent_candidates": sorted(parent_fingerprints),
            "legacy_stored_identities": sorted(str(item) for item in stored_fingerprints),
        }, None
    resolved = resolutions[0]
    return resolved.baseline, {
        "consistent": True,
        "basis": "every_entry_genome_resolves_to_one_legacy_runtime_parent",
        "parent_kind": PARENT_SOURCE_LEGACY_RUNTIME,
        "observation_count": len(observations),
        "missing_entry_genome_count": 0,
        "mismatched_parent_keys": [],
        "seed_parent_consistency": consistency,
        "parent_genome_fingerprint": genome_fingerprint(resolved.baseline.genome),
        "stored_genome_fingerprint": next(iter(stored_fingerprints)),
    }, resolved.legacy


def build_numeric_parameter_candidate(
    *,
    analysis: dict[str, Any],
    analysis_run_id: UUID,
    observations: list[dict[str, Any]],
    dataset_fingerprint: str | None = None,
) -> dict[str, Any]:
    """Return {"status": "candidate"|"skipped", ...} without persistence."""

    lineage = str(analysis.get("lineage") or "").strip()
    blocks = _analysis_blocks(analysis)
    baseline, parent_blocks = _resolve_parent(lineage)
    blocks.extend(parent_blocks)
    if baseline is None or blocks:
        return {"status": "skipped", "reasons": sorted(set(blocks))}

    baseline, consistency, parent_legacy = resolve_paper_evidence_parent(
        lineage=lineage, seed=baseline, observations=observations,
    )
    if baseline is None:
        return {
            "status": "skipped",
            "reasons": ["paper_genome_parent_mismatch"],
            "paper_parent_consistency": consistency,
        }

    evaluations = [
        evaluate_parameter_finding(
            finding=finding,
            analysis=analysis,
            parent_genome=baseline.genome,
        )
        for finding in analysis.get("feature_findings") or []
        if isinstance(finding, dict)
    ]
    qualified = [item for item in evaluations if item["qualified"]]
    mapped = [
        item
        for item in evaluations
        if item.get("parameter") is not None
    ]
    if not qualified:
        return {
            "status": "skipped",
            "reasons": ["no_robust_parameter_evidence"],
            "evaluations": evaluations,
        }

    # Deterministic selection: strongest rank IC, then effect size,
    # then feature name. Every considered finding is recorded so the
    # selection trial count is explicit (multiple-testing metadata).
    def rank_key(item: dict[str, Any]) -> tuple[Decimal, Decimal, str]:
        metrics = item["metrics"]
        return (
            abs(_decimal(metrics.get("rank_ic")) or Decimal("0")),
            abs(_decimal(metrics.get("effect_size")) or Decimal("0")),
            str(item["feature"]),
        )

    qualified.sort(key=rank_key, reverse=True)
    selected = qualified[0]
    selected_finding = next(
        dict(finding)
        for finding in analysis.get("feature_findings") or []
        if isinstance(finding, dict)
        and str(finding.get("feature")) == selected["feature"]
    )
    selection = {
        "features_tested": int(analysis.get("features_tested") or 0),
        "comparisons_performed": int(
            analysis.get("comparisons_performed") or 0
        ),
        "mapped_findings_considered": len(mapped),
        "qualified_findings": len(qualified),
        "selection_rule": "max_abs_rank_ic_then_effect_then_feature",
        "multiple_comparisons_method": analysis.get(
            "multiple_comparisons_method"
        ),
        "selection_trial_count": max(1, len(mapped)),
        "rejected_findings": [
            {
                "feature": item["feature"],
                "parameter": item["parameter"],
                "reasons": item["reasons"],
            }
            for item in mapped
            if not item["qualified"]
        ],
    }
    evidence = {
        "feature": selected["feature"],
        "evaluation": selected,
        "finding": selected_finding,
    }
    payload = _candidate_payload(
        analysis=analysis,
        analysis_run_id=analysis_run_id,
        dataset_fingerprint=dataset_fingerprint,
        baseline=baseline,
        mutation_kind=MUTATION_KIND_NUMERIC,
        parameter=str(selected["parameter"]),
        direction=str(selected["direction"]),
        evidence=evidence,
        selection=selection,
        consistency=consistency,
        parent_legacy=parent_legacy,
    )
    return {"status": "candidate", "candidate": payload}


def evaluate_score_normalization_trigger(
    *,
    lineage: str,
    parent_genome: dict[str, Any],
    observations: list[dict[str, Any]],
) -> dict[str, Any]:
    reasons: list[str] = []
    policy = str(
        parent_genome.get("score_normalization_policy")
        or SCORE_NORMALIZATION_LEGACY_V1
    ).strip()
    if policy != SCORE_NORMALIZATION_LEGACY_V1:
        reasons.append("parent_not_legacy_normalization")

    contract = SEED_GENOME_CAPABILITY_CONTRACTS.get(lineage)
    required = list((contract or {}).get("required") or [])
    if not required:
        reasons.append("required_component_contract_unresolved")
    unreplayable = sorted(
        set(required) - HISTORICALLY_RECONSTRUCTABLE_COMPONENTS
    )
    if unreplayable:
        # Under active-contributors-v2 the required-component gate is always
        # enforced. Historical replay has no News/Macro, so a lineage that
        # requires them can never BUY in replay: the comparison would be
        # structurally meaningless. Fail closed before spending compute.
        reasons.append(
            "historical_replay_cannot_satisfy_required_components"
        )

    snapshots = [
        item.get("entry_strategy_snapshot")
        for item in observations
        if isinstance(item.get("entry_strategy_snapshot"), dict)
    ]
    diluted = 0
    for snapshot in snapshots:
        if (
            str(snapshot.get("score_normalization_policy") or "")
            != SCORE_NORMALIZATION_LEGACY_V1
        ):
            continue
        available = snapshot.get("score_contribution_available")
        denominator = snapshot.get("score_denominator_components")
        if not isinstance(available, dict) or not isinstance(
            denominator,
            dict,
        ):
            continue
        if any(
            not bool(available.get(role))
            and (_decimal(weight) or Decimal("0")) > 0
            for role, weight in denominator.items()
        ):
            diluted += 1
    snapshot_count = len(snapshots)
    diluted_pct = (
        Decimal(diluted) / Decimal(snapshot_count) * Decimal("100")
        if snapshot_count
        else Decimal("0")
    )
    if snapshot_count < NORMALIZATION_FLOORS["min_entry_snapshots"]:
        reasons.append("insufficient_entry_snapshots")
    if diluted_pct < NORMALIZATION_FLOORS["min_diluted_snapshot_pct"]:
        reasons.append("denominator_dilution_not_persistent")

    return {
        "version": SCORE_NORMALIZATION_TRIGGER_VERSION,
        "qualified": not reasons,
        "reasons": sorted(set(reasons)),
        "required_components": required,
        "entry_snapshot_count": snapshot_count,
        "diluted_snapshot_count": diluted,
        "diluted_snapshot_pct": str(diluted_pct),
        "candidate_value": SCORE_NORMALIZATION_ACTIVE_V2,
        "required_component_gate_enforced_in_candidate": True,
    }


def build_score_normalization_candidate(
    *,
    analysis: dict[str, Any],
    analysis_run_id: UUID,
    observations: list[dict[str, Any]],
    dataset_fingerprint: str | None = None,
) -> dict[str, Any]:
    lineage = str(analysis.get("lineage") or "").strip()
    baseline, parent_blocks = _resolve_parent(lineage)
    if baseline is None or parent_blocks:
        return {"status": "skipped", "reasons": parent_blocks}
    if analysis.get("data_source") != "paper":
        return {"status": "skipped", "reasons": ["paper_data_source_required"]}
    baseline, consistency, parent_legacy = resolve_paper_evidence_parent(
        lineage=lineage, seed=baseline, observations=observations,
    )
    if baseline is None:
        return {
            "status": "skipped",
            "reasons": ["paper_genome_parent_mismatch"],
            "paper_parent_consistency": consistency,
        }
    trigger = evaluate_score_normalization_trigger(
        lineage=baseline.lineage,
        parent_genome=baseline.genome,
        observations=observations,
    )
    if not trigger["qualified"]:
        return {
            "status": "skipped",
            "reasons": trigger["reasons"],
            "trigger": trigger,
        }
    payload = _candidate_payload(
        analysis=analysis,
        analysis_run_id=analysis_run_id,
        dataset_fingerprint=dataset_fingerprint,
        baseline=baseline,
        mutation_kind=MUTATION_KIND_CATEGORICAL,
        parameter="score_normalization_policy",
        direction=SCORE_NORMALIZATION_ACTIVE_V2,
        evidence={"feature": None, "trigger": trigger},
        selection={
            "selection_trial_count": 1,
            "categorical_values": [
                SCORE_NORMALIZATION_LEGACY_V1,
                SCORE_NORMALIZATION_ACTIVE_V2,
            ],
        },
        consistency=consistency,
        parent_legacy=parent_legacy,
    )
    return {"status": "candidate", "candidate": payload}


# Separate research trigger: winner/loser feature correlations cannot be
# estimated when every completed PAPER trade is a loss. This does NOT relax
# EVIDENCE_FLOORS used by the normal Learning Analyzer parameter policy.
LOSS_ONLY_MIN_TRADES = 15
# Research discovery only: the entire closed cohort must be retained. A few
# winners cannot prevent analysis of a dominant and independently attributed
# loss mechanism; holdout still decides whether the child beats no trading.
LOSS_DOMINANT_MIN_LOSS_SHARE_PCT = Decimal("80")
LOSS_ONLY_MIN_ATTRIBUTION_PCT = Decimal("80")
LOSS_ONLY_MIN_NO_OPPORTUNITY_PCT = Decimal("70")
LOSS_ONLY_MIN_PROFIT_GIVEBACK_PCT = Decimal("70")


def build_loss_only_parameter_candidate(
    *,
    analysis: dict[str, Any],
    analysis_run_id: UUID,
    observations: list[dict[str, Any]],
    dataset_fingerprint: str | None = None,
) -> dict[str, Any]:
    """Propose one falsifiable loss-dominated entry or exit research hypothesis.

    Uses the complete provenance-faithful cohort, including its winners. Only
    losing episodes contribute to the descriptive failure attribution. No
    win/loss correlation, trade simulation or promotion is inferred here.

    MFE after entry is descriptive and cannot establish whether a lower
    take-profit would fill before a stop. Historical candle replay, then
    purged holdout and net-profit gates, must establish that independently.
    """
    reasons: list[str] = []
    n = len(observations)
    lineage = str(analysis.get("lineage") or "")
    symbol = str(analysis.get("symbol") or "")
    if analysis.get("data_source") != "paper":
        reasons.append("paper_data_source_required")
    if not symbol or not lineage or any(
        str(item.get("symbol") or symbol) != symbol
        or str(item.get("lineage") or lineage) != lineage
        for item in observations
    ):
        reasons.append("single_symbol_lineage_required")
    outcomes = [str(item.get("outcome") or "").strip().lower() for item in observations]
    losses = outcomes.count("loss")
    winners = outcomes.count("win")
    # No cherry-picked losing rows: every closed episode must be inventoried,
    # and the analyzer's counts must agree with the original observation set.
    if (
        any(outcome not in {"win", "loss"} for outcome in outcomes)
        or int(analysis.get("sample_size") or 0) != n
        or int(analysis.get("winner_count") or 0) != winners
        or int(analysis.get("loser_count") or 0) != losses
    ):
        reasons.append("loss_research_outcome_provenance_mismatch")
    if n < LOSS_ONLY_MIN_TRADES or losses < LOSS_ONLY_MIN_TRADES:
        reasons.append("insufficient_loss_only_samples")
    loss_share_pct = Decimal(losses) * 100 / Decimal(n) if n else Decimal(0)
    if loss_share_pct < LOSS_DOMINANT_MIN_LOSS_SHARE_PCT:
        reasons.append("loss_dominance_below_floor")

    # One row per observed episode; no synthetic win labels, pooled markets,
    # incomplete price paths or optimistic attribution of missing AI costs.
    qualified: list[tuple[Decimal, Decimal, Decimal | None, str]] = []
    for item in observations:
        if str(item.get("outcome") or "").strip().lower() != "loss":
            continue
        if item.get("path_data_available") is not True:
            continue
        try:
            mfe = Decimal(str(item.get("mfe_pct")))
            cost = Decimal(str(item.get("total_friction_pct")))
            economic_return = Decimal(str(item.get("economic_return_pct")))
        except (TypeError, ValueError, InvalidOperation):
            continue
        try:
            score = Decimal(str(item.get("entry_strategy_score")))
        except (TypeError, ValueError, InvalidOperation):
            score = None
        if (
            all(v.is_finite() for v in (mfe, cost, economic_return))
            and (score is None or score.is_finite())
            and mfe >= 0 and cost >= 0 and economic_return < 0
        ):
            qualified.append((mfe, cost, score, str(item.get("exit_reason") or "")))

    coverage = Decimal(len(qualified)) * 100 / Decimal(losses) if losses else Decimal(0)
    if coverage < LOSS_ONLY_MIN_ATTRIBUTION_PCT:
        reasons.append("insufficient_cost_aware_path_coverage")
    no_opportunity = sum(mfe <= cost for mfe, cost, _, _ in qualified)
    no_opportunity_pct = Decimal(no_opportunity) * 100 / Decimal(losses) if losses else Decimal(0)
    scores = {score for _, _, score, _ in qualified if score is not None and score >= 0}
    entry_supported = (
        no_opportunity_pct >= LOSS_ONLY_MIN_NO_OPPORTUNITY_PCT
        and len(scores) >= 2
    )
    baseline, parent_blocks = _resolve_parent(lineage)
    reasons.extend(parent_blocks)
    if baseline is None or reasons:
        return {"status": "skipped", "reasons": sorted(set(reasons))}
    baseline, consistency, parent_legacy = resolve_paper_evidence_parent(
        lineage=lineage, seed=baseline, observations=observations,
    )
    if baseline is None:
        return {
            "status": "skipped",
            "reasons": ["paper_genome_parent_mismatch"],
            "paper_parent_consistency": consistency,
        }

    giveback_count = 0
    possible_target_pct: Decimal | None = None
    exit_policy = autonomous_sweep_policy("take_profit_rr")
    try:
        stop_pct = Decimal(str(baseline.genome.get("stop_loss_pct"))) * 100
        rr = Decimal(str(baseline.genome.get("take_profit_rr")))
        if exit_policy is None:
            raise ValueError("exit_sweep_unavailable")
        step = (
            Decimal(str(exit_policy["step_size"]))
            if exit_policy.get("step_size") is not None
            else rr * Decimal(str(exit_policy["step_fraction"]))
        )
        min_rr = max(
            Decimal(str(exit_policy["hard_min"])),
            rr - step * int(exit_policy["observed_direction_steps"]),
        )
        if not 0 < min_rr < rr or stop_pct <= 0:
            raise ValueError("exit_sweep_has_no_lower_target")
        possible_target_pct = stop_pct * min_rr
        giveback_count = sum(
            mfe >= possible_target_pct
            and mfe > cost
            and reason not in {"take_profit_exit", "", "unknown"}
            for mfe, cost, _, reason in qualified
        )
    except (ValueError, InvalidOperation, TypeError, KeyError):
        possible_target_pct = None

    giveback_pct = Decimal(giveback_count) * 100 / Decimal(losses) if losses else Decimal(0)
    exit_supported = (
        possible_target_pct is not None
        and giveback_pct >= LOSS_ONLY_MIN_PROFIT_GIVEBACK_PCT
    )
    if entry_supported:
        parameter = "entry_threshold"
        direction = "increase"
        trigger = (
            "loss_dominant_cost_aware_entry_quality_v1" if winners
            else "loss_only_cost_aware_entry_quality_v1"
        )
        family = "no_opportunity_loss"
    elif exit_supported:
        parameter = "take_profit_rr"
        direction = "decrease"
        trigger = (
            "loss_dominant_cost_aware_profit_giveback_v1" if winners
            else "loss_only_cost_aware_profit_giveback_v1"
        )
        family = "profit_giveback_loss"
    else:
        if no_opportunity_pct < LOSS_ONLY_MIN_NO_OPPORTUNITY_PCT:
            reasons.append("losses_not_demonstrably_without_opportunity")
        if len(scores) < 2:
            reasons.append("entry_score_variation_missing")
        if possible_target_pct is None:
            reasons.append("profit_giveback_exit_sweep_unavailable")
        elif giveback_pct < LOSS_ONLY_MIN_PROFIT_GIVEBACK_PCT:
            reasons.append("insufficient_reachable_profit_givebacks")
        return {"status": "skipped", "reasons": sorted(set(reasons))}
    if autonomous_sweep_policy(parameter) is None:
        return {"status": "skipped", "reasons": ["loss_only_parameter_sweep_unavailable"]}

    payload = _candidate_payload(
        analysis=analysis,
        analysis_run_id=analysis_run_id,
        dataset_fingerprint=dataset_fingerprint,
        baseline=baseline,
        mutation_kind=MUTATION_KIND_NUMERIC,
        parameter=parameter,
        direction=direction,
        evidence={
            "feature": None,
            "research_trigger": trigger,
            "loss_failure_family": family,
            "symbol": symbol,
            "closed_trades": n,
            "closed_losses": losses,
            "winner_count": winners,
            "loss_share_pct": str(loss_share_pct),
            "cohort_outcomes_complete": not any(
                outcome not in {"win", "loss"} for outcome in outcomes
            ),
            "cost_aware_path_count": len(qualified),
            "coverage_pct": str(coverage),
            "no_opportunity_count": no_opportunity,
            "no_opportunity_pct": str(no_opportunity_pct),
            "possible_reduced_take_profit_target_pct": (
                str(possible_target_pct) if possible_target_pct is not None else None
            ),
            "reachable_profit_giveback_count": giveback_count,
            "reachable_profit_giveback_pct": str(giveback_pct),
            "limits": {
                "min_trades": LOSS_ONLY_MIN_TRADES,
                "min_losing_trades": LOSS_ONLY_MIN_TRADES,
                "min_loss_share_pct": str(LOSS_DOMINANT_MIN_LOSS_SHARE_PCT),
                "min_coverage_pct": str(LOSS_ONLY_MIN_ATTRIBUTION_PCT),
                "min_no_opportunity_pct": str(LOSS_ONLY_MIN_NO_OPPORTUNITY_PCT),
                "min_profit_giveback_pct": str(LOSS_ONLY_MIN_PROFIT_GIVEBACK_PCT),
            },
            "not_proven": True,
        },
        selection={
            "selection_rule": (
                "loss_dominant_full_cohort_failure_hypothesis_v1" if winners
                else "loss_only_hypothesis_not_winner_loser_correlation"
            ),
            "full_closed_cohort_retained": True,
            "failure_attribution_population": "all_loss_outcomes_in_full_cohort",
            "winner_outcomes_not_assigned_synthetic_failure": True,
            "selection_trial_count": 1,
            "no_trade_comparator_required": True,
            "no_evidence_of_profitable_strategy_yet": True,
        },
        consistency=consistency,
        parent_legacy=parent_legacy,
        trigger_evidence_policy={
            "version": trigger,
            "min_trades_per_symbol": LOSS_ONLY_MIN_TRADES,
            "min_losing_trades_per_symbol": LOSS_ONLY_MIN_TRADES,
            "min_loss_share_pct": str(LOSS_DOMINANT_MIN_LOSS_SHARE_PCT),
            "min_coverage_pct": str(LOSS_ONLY_MIN_ATTRIBUTION_PCT),
            "min_no_opportunity_pct": str(LOSS_ONLY_MIN_NO_OPPORTUNITY_PCT),
            "min_profit_giveback_pct": str(LOSS_ONLY_MIN_PROFIT_GIVEBACK_PCT),
            "no_winner_loser_inference": True,
        },
    )
    return {"status": "candidate", "candidate": payload}


async def process_analysis_for_strategy_evolution(
    *,
    analysis: dict[str, Any],
    analysis_run_id: UUID,
    observations: list[dict[str, Any]],
    dataset_fingerprint: str | None,
    candidate_repository: Any,
    evolution_repository: Any,
    loss_only_enabled: bool = False,
) -> dict[str, Any]:
    """Create at most one candidate + queued evolution run, idempotently."""

    built = build_numeric_parameter_candidate(
        analysis=analysis,
        analysis_run_id=analysis_run_id,
        observations=observations,
        dataset_fingerprint=dataset_fingerprint,
    )
    numeric_reasons = list(built.get("reasons") or [])
    if built["status"] != "candidate":
        built = build_score_normalization_candidate(
            analysis=analysis,
            analysis_run_id=analysis_run_id,
            observations=observations,
            dataset_fingerprint=dataset_fingerprint,
        )
    normalization_reasons = list(built.get("reasons") or [])
    if built["status"] != "candidate" and loss_only_enabled:
        built = build_loss_only_parameter_candidate(
            analysis=analysis,
            analysis_run_id=analysis_run_id,
            observations=observations,
            dataset_fingerprint=dataset_fingerprint,
        )
    if built["status"] != "candidate":
        return {
            "status": "skipped",
            "numeric_reasons": numeric_reasons,
            "normalization_reasons": normalization_reasons,
            "loss_only_reasons": (
                list(built.get("reasons") or [])
                if loss_only_enabled else ["automatic_loss_research_disabled"]
            ),
        }

    candidate = built["candidate"]
    identity = candidate["hypothesis_identity_fingerprint"]
    existing_run = await evolution_repository.get_parameter_hypothesis_run(
        hypothesis_identity_fingerprint=identity
    )
    if existing_run is not None:
        return {
            "status": "duplicate_hypothesis",
            "hypothesis_identity_fingerprint": identity,
            "existing_run_id": str(existing_run["id"]),
            "existing_status": str(existing_run.get("status") or ""),
        }

    row, created = await candidate_repository.create_post_trade_candidate(
        candidate_id=candidate["id"],
        source_analysis_run_id=analysis_run_id,
        title=candidate["title"],
        strategy_type=candidate["strategy_type"],
        lineage=candidate["lineage"],
        hypothesis=candidate["hypothesis"],
        genome=candidate["genome"],
        evidence=candidate["evidence"],
    )
    persisted_hypothesis = (
        row.get("hypothesis")
        if isinstance(row.get("hypothesis"), dict)
        else {}
    )
    persisted_identity = (
        (persisted_hypothesis.get("autonomous_evolution") or {}).get(
            "hypothesis_identity_fingerprint"
        )
        if isinstance(
            persisted_hypothesis.get("autonomous_evolution"),
            dict,
        )
        else None
    )
    if persisted_identity != identity:
        # The analysis run already produced a different (manual or older)
        # candidate. Never re-purpose it for autonomous evolution.
        return {
            "status": "skipped",
            "reason": "analysis_run_already_has_other_candidate",
            "candidate_id": str(row["id"]),
        }

    evidence = candidate["hypothesis"]["autonomous_evolution"].get("evidence") or {}
    loss_only = evidence.get("research_trigger") in {
        "loss_only_cost_aware_entry_quality_v1",
        "loss_only_cost_aware_profit_giveback_v1",
        "loss_dominant_cost_aware_entry_quality_v1",
        "loss_dominant_cost_aware_profit_giveback_v1",
    }
    queued = await evolution_repository.enqueue_parameter_run(
        source_candidate_id=UUID(str(row["id"])),
        trigger_fingerprint=candidate["trigger_fingerprint"],
        synthesis_fingerprint=candidate["synthesis_fingerprint"],
        hypothesis_identity_fingerprint=identity,
        **({"loss_only_admission": True} if loss_only else {}),
    )
    if queued.get("quota_blocked"):
        # Keep the idempotently persisted draft. The Learning worker retries
        # only this admission, rather than re-running historical experiments.
        return {
            "status": "quota_blocked",
            "reason": str(queued.get("reason") or "loss_research_capacity_exceeded"),
            "candidate_id": str(row["id"]),
            "live_authority": False,
            "execution_authority": False,
        }
    if queued.get("reused") and str(
        queued.get("source_candidate_id") or ""
    ) != str(row["id"]):
        # A concurrent worker queued the same hypothesis first. Archive this
        # duplicate draft so it can never be executed.
        await candidate_repository.update_candidate_status(
            candidate_id=UUID(str(row["id"])),
            status="archived",
            validation_summary={
                "final_status": "archived",
                "reason": "duplicate_autonomous_hypothesis",
                "hypothesis_identity_fingerprint": identity,
                "existing_evolution_run_id": str(queued["id"]),
            },
        )
        return {
            "status": "duplicate_hypothesis",
            "hypothesis_identity_fingerprint": identity,
            "existing_run_id": str(queued["id"]),
            "candidate_id": str(row["id"]),
        }

    return {
        "status": "queued" if not queued.get("reused") else "existing",
        "candidate_created": bool(created),
        "candidate_id": str(row["id"]),
        "evolution_run_id": str(queued["id"]),
        "hypothesis_identity_fingerprint": identity,
        "mutation_kind": candidate["hypothesis"]["autonomous_evolution"][
            "mutation_kind"
        ],
        "parameter": candidate["hypothesis"]["autonomous_evolution"][
            "parameter"
        ],
        "direction": candidate["hypothesis"]["autonomous_evolution"][
            "direction"
        ],
        "live_authority": False,
        "execution_authority": False,
    }


__all__ = [
    "resolve_paper_evidence_parent",
    "ADVISOR_CANDIDATE_CREATED_BY",
    "AUTONOMOUS_CANDIDATE_VERSION",
    "AUTONOMOUS_EVIDENCE_POLICY_VERSION",
    "AUTONOMOUS_EVOLUTION_VERSION",
    "AUTONOMOUS_FEATURE_PARAMETER_MAP",
    "EVIDENCE_FLOORS",
    "HISTORICALLY_UNRECONSTRUCTABLE_PARAMETERS",
    "MUTATION_KIND_CATEGORICAL",
    "MUTATION_KIND_NUMERIC",
    "NORMALIZATION_FLOORS",
    "build_advisor_parameter_candidate",
    "build_numeric_parameter_candidate",
    "build_loss_only_parameter_candidate",
    "build_score_normalization_candidate",
    "evaluate_paper_parent_consistency",
    "evaluate_parameter_finding",
    "evaluate_score_normalization_trigger",
    "genome_fingerprint",
    "hypothesis_identity",
    "process_analysis_for_strategy_evolution",
]
