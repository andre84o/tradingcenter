from __future__ import annotations

from copy import deepcopy
from hashlib import sha256
import json
from typing import Any

from app.services.entry_counterfactual_research import (
    RULE_TESTED_BENEFICIAL,
)
from app.services.research_candidate_counterfactual_rule_decision import (
    ANALYZER_VERSION as DECISION_ANALYZER_VERSION,
    DISPOSITION_ELIGIBLE_FOR_RESEARCH_CANDIDATE,
    POLICY_VERSION as DECISION_POLICY_VERSION,
    REVIEW_THRESHOLD_PCT,
    RULE_FAMILY,
)
from app.services.strategy_registry import (
    RESEARCH_ENTRY_GATE_OVERLAY_V1,
    WEIGHTED_SIGNAL_V1,
    get_strategy_definition,
    strategy_type_for_genome,
)


DESIGN_VERSION = "manual-research-candidate-design-v1"
GATE_VERSION = "resistance-room-gate-v1"
EXPECTED_TIMEFRAMES = (5, 15, 60)


class ManualResearchCandidateDesignError(RuntimeError):
    pass


def _fingerprint(value: Any) -> str:
    return sha256(
        json.dumps(
            value,
            sort_keys=True,
            separators=(",", ":"),
            default=str,
        ).encode("utf-8")
    ).hexdigest()


def _validate_decision(
    *,
    source_candidate: dict[str, Any],
    decision: dict[str, Any],
) -> None:
    candidate_id = str(source_candidate.get("id") or "")
    if not candidate_id:
        raise ManualResearchCandidateDesignError(
            "Source candidate id is required"
        )
    if str(source_candidate.get("status") or "") != "rejected":
        raise ManualResearchCandidateDesignError(
            "Manual design requires a rejected source candidate"
        )
    if (
        str(decision.get("candidate_id") or "")
        != candidate_id
    ):
        raise ManualResearchCandidateDesignError(
            "Counterfactual decision candidate id does not match source"
        )
    if (
        str(decision.get("analyzer_version") or "")
        != DECISION_ANALYZER_VERSION
    ):
        raise ManualResearchCandidateDesignError(
            "Manual design requires Counterfactual Rule Decision v1"
        )
    if (
        str(decision.get("policy_version") or "")
        != DECISION_POLICY_VERSION
    ):
        raise ManualResearchCandidateDesignError(
            "Counterfactual decision policy version is not supported"
        )
    if str(decision.get("rule_family") or "") != RULE_FAMILY:
        raise ManualResearchCandidateDesignError(
            "Manual design requires resistance_room_gate evidence"
        )
    if (
        str(decision.get("threshold_pct") or "")
        != REVIEW_THRESHOLD_PCT
    ):
        raise ManualResearchCandidateDesignError(
            "Manual design is frozen to the reviewed 0.10% threshold"
        )
    if str(decision.get("scope") or "") != "GLOBAL_BTC_ETH_RULE":
        raise ManualResearchCandidateDesignError(
            "Manual design requires the frozen global BTC+ETH scope"
        )
    if (
        str(
            decision.get(
                "candidate_status_after_decision"
            )
            or ""
        )
        != "rejected"
    ):
        raise ManualResearchCandidateDesignError(
            "Counterfactual decision must preserve rejected source status"
        )
    if (
        str(decision.get("final_rule_evidence_status") or "")
        != RULE_TESTED_BENEFICIAL
    ):
        raise ManualResearchCandidateDesignError(
            "Counterfactual evidence is not beneficial"
        )
    if (
        str(decision.get("disposition") or "")
        != DISPOSITION_ELIGIBLE_FOR_RESEARCH_CANDIDATE
    ):
        raise ManualResearchCandidateDesignError(
            "Counterfactual decision is not candidate-eligible"
        )
    if (
        str(decision.get("next_stage") or "")
        != "manual_research_candidate_design"
    ):
        raise ManualResearchCandidateDesignError(
            "Counterfactual decision does not point to manual design"
        )

    authority = (
        decision.get("authority")
        if isinstance(decision.get("authority"), dict)
        else {}
    )
    if any(bool(value) for value in authority.values()):
        raise ManualResearchCandidateDesignError(
            "Counterfactual decision has unexpected downstream authority"
        )

    evidence = (
        decision.get("evidence_snapshot")
        if isinstance(
            decision.get("evidence_snapshot"),
            dict,
        )
        else {}
    )
    if (
        str(evidence.get("cross_symbol_status") or "")
        != "CROSS_SYMBOL_REPLICATED_BENEFICIAL"
    ):
        raise ManualResearchCandidateDesignError(
            "Cross-symbol evidence is not replicated beneficial"
        )
    beneficial_symbols = set(
        str(value)
        for value in (
            evidence.get("beneficial_symbols") or []
        )
    )
    if beneficial_symbols != {"BTC/USD", "ETH/USD"}:
        raise ManualResearchCandidateDesignError(
            "Manual design requires replicated BTC/USD and ETH/USD evidence"
        )
    if (
        str(evidence.get("window_status") or "")
        != "ALL_EVALUABLE_WINDOWS_BENEFICIAL"
    ):
        raise ManualResearchCandidateDesignError(
            "Window evidence is not uniformly beneficial"
        )


def _validated_base_genome(
    source_candidate: dict[str, Any],
) -> tuple[dict[str, Any], str]:
    genome = source_candidate.get("genome")
    if not isinstance(genome, dict) or not genome:
        raise ManualResearchCandidateDesignError(
            "Source candidate has no frozen genome"
        )

    base = deepcopy(genome)
    base_type = strategy_type_for_genome(base)
    declared_type = str(
        source_candidate.get("strategy_type") or ""
    ).strip()
    if declared_type and declared_type != base_type:
        raise ManualResearchCandidateDesignError(
            "Source candidate strategy type does not match frozen genome"
        )
    if base_type in {
        WEIGHTED_SIGNAL_V1.strategy_type,
        RESEARCH_ENTRY_GATE_OVERLAY_V1.strategy_type,
    }:
        raise ManualResearchCandidateDesignError(
            "Manual design requires a non-overlay registered research base strategy"
        )
    try:
        definition = get_strategy_definition(base)
    except ValueError as exc:
        raise ManualResearchCandidateDesignError(
            "Source candidate strategy type is not registered"
        ) from exc
    if not definition.research_only:
        raise ManualResearchCandidateDesignError(
            "Manual design can only wrap a research-only base strategy"
        )
    return base, base_type


def build_manual_research_candidate_design(
    *,
    source_candidate: dict[str, Any],
    decision: dict[str, Any],
) -> dict[str, Any]:
    _validate_decision(
        source_candidate=source_candidate,
        decision=decision,
    )
    base_genome, base_type = _validated_base_genome(
        source_candidate
    )

    source_candidate_id = str(
        source_candidate.get("id") or ""
    )
    source_lineage = str(
        source_candidate.get("lineage")
        or base_genome.get("lineage")
        or "research"
    ).strip()
    lineage = (
        f"{source_lineage}-resistance-room-010"
    )

    gate = {
        "version": GATE_VERSION,
        "rule_family": RULE_FAMILY,
        "timeframes": list(EXPECTED_TIMEFRAMES),
        "min_distance_pct": 0.10,
        "missing_resistance_policy": "allow",
        "selection_policy": (
            "closest_resistance_above_decision_price_across_timeframes"
        ),
        "distance_policy": (
            "rebase_absolute_levels_to_decision_price_then_fallback_"
            "to_persisted_distance_only_when_absolute_levels_unavailable"
        ),
    }

    candidate_genome = {
        **deepcopy(base_genome),
        "lineage": lineage,
        "strategy_type": (
            RESEARCH_ENTRY_GATE_OVERLAY_V1.strategy_type
        ),
        "research_only": True,
        "base_genome": base_genome,
        "entry_gate_overlay": gate,
    }

    evidence_snapshot = deepcopy(
        decision.get("evidence_snapshot") or {}
    )
    source_decision_fingerprint = _fingerprint(
        decision
    )
    base_genome_fingerprint = _fingerprint(
        base_genome
    )

    design_core = {
        "design_version": DESIGN_VERSION,
        "source_candidate_id": source_candidate_id,
        "source_candidate_status": "rejected",
        "source_strategy_type": base_type,
        "source_lineage": source_lineage,
        "source_genome_fingerprint": (
            base_genome_fingerprint
        ),
        "source_counterfactual_decision_fingerprint": (
            source_decision_fingerprint
        ),
        "rule_family": RULE_FAMILY,
        "threshold_pct": REVIEW_THRESHOLD_PCT,
        "scope": "GLOBAL_BTC_ETH_RULE",
        "candidate_strategy_type": (
            RESEARCH_ENTRY_GATE_OVERLAY_V1.strategy_type
        ),
        "candidate_lineage": lineage,
        "entry_gate_overlay": gate,
        "evidence_snapshot": evidence_snapshot,
        "candidate_genome": candidate_genome,
    }
    design_fingerprint = _fingerprint(
        design_core
    )

    return {
        **design_core,
        "design_fingerprint": design_fingerprint,
        "status": "proposed",
        "manual_approval_required": True,
        "approval": {
            "approved": False,
            "required_design_fingerprint": (
                design_fingerprint
            ),
        },
        "candidate_payload": {
            "origin_type": "manual",
            "research_source_id": None,
            "title": (
                "Manual research candidate: "
                "global 0.10% resistance-room gate"
            ),
            "strategy_type": (
                RESEARCH_ENTRY_GATE_OVERLAY_V1.strategy_type
            ),
            "lineage": lineage,
            "hypothesis": {
                "schema_version": DESIGN_VERSION,
                "rule_family": RULE_FAMILY,
                "threshold_pct": REVIEW_THRESHOLD_PCT,
                "scope": "GLOBAL_BTC_ETH_RULE",
                "statement": (
                    "Adding the frozen global 0.10% minimum "
                    "resistance-room entry gate to the rejected "
                    "base strategy improves historical outcomes "
                    "without changing its exit logic."
                ),
            },
            "genome": candidate_genome,
            "evidence": {
                "schema_version": DESIGN_VERSION,
                "source_candidate_id": source_candidate_id,
                "source_counterfactual_decision_fingerprint": (
                    source_decision_fingerprint
                ),
                "manual_design_fingerprint": (
                    design_fingerprint
                ),
                "evidence_snapshot": evidence_snapshot,
                "authority": {
                    "execution_authority": False,
                    "paper_mutation_allowed": False,
                    "automatic_validation_allowed": False,
                    "promotion_allowed": False,
                    "live_execution_allowed": False,
                },
            },
            "status": "draft",
        },
        "authority": {
            "candidate_creation_allowed": False,
            "automatic_candidate_creation_allowed": False,
            "automatic_validation_allowed": False,
            "historical_walk_forward_start_allowed": False,
            "paper_mutation_allowed": False,
            "promotion_allowed": False,
            "live_execution_allowed": False,
        },
        "next_stage": "manual_candidate_approval",
    }


def approve_manual_research_candidate_design(
    *,
    design: dict[str, Any],
    approved_design_fingerprint: str,
) -> dict[str, Any]:
    expected = str(
        design.get("design_fingerprint") or ""
    )
    supplied = str(
        approved_design_fingerprint or ""
    ).strip()
    if not expected or supplied != expected:
        raise ManualResearchCandidateDesignError(
            "Manual approval fingerprint does not match the current design"
        )
    if str(design.get("status") or "") != "proposed":
        raise ManualResearchCandidateDesignError(
            "Only a proposed manual design can be approved"
        )

    payload = deepcopy(
        design.get("candidate_payload") or {}
    )
    evidence = (
        payload.get("evidence")
        if isinstance(payload.get("evidence"), dict)
        else {}
    )
    authority = (
        evidence.get("authority")
        if isinstance(evidence.get("authority"), dict)
        else {}
    )
    if any(bool(value) for value in authority.values()):
        raise ManualResearchCandidateDesignError(
            "Candidate payload has unexpected downstream authority"
        )

    return {
        **deepcopy(design),
        "status": "approved_for_candidate_creation",
        "manual_approval_required": False,
        "approval": {
            "approved": True,
            "approved_design_fingerprint": expected,
        },
        "authority": {
            **deepcopy(design.get("authority") or {}),
            "candidate_creation_allowed": True,
            "automatic_candidate_creation_allowed": False,
        },
        "next_stage": "create_draft_research_candidate",
        "candidate_payload": payload,
    }
