from __future__ import annotations

from typing import Any

from app.services.entry_counterfactual_research import (
    RULE_CANNOT_BE_RELIABLY_EVALUATED,
    RULE_TESTED_BENEFICIAL,
    RULE_TESTED_NOT_BENEFICIAL,
)
from app.services.knowledge_bank import (
    INSUFFICIENT,
    TESTED_NOT_SUPPORTED,
    TESTED_SUPPORTED,
    canonical_fingerprint,
)
from app.services.research_candidate_counterfactual_rule_decision import (
    ANALYZER_VERSION as DECISION_ANALYZER_VERSION,
)


PROJECTOR_NAME = "counterfactual-rule-decision"
PROJECTOR_VERSION = "v1.1"
SOURCE_KIND = "counterfactual_rule_decision"
DECISION_SUMMARY_KEY = "counterfactual_rule_decision_v1"


class CounterfactualKnowledgeProjectionError(RuntimeError):
    pass


def _int(value: Any) -> int:
    try:
        return max(int(value or 0), 0)
    except (TypeError, ValueError):
        return 0


def _status_mapping(
    value: Any,
) -> tuple[str, str, str]:
    status = str(value or "").strip()
    if status == RULE_TESTED_BENEFICIAL:
        return TESTED_SUPPORTED, "positive", "medium"
    if status == RULE_TESTED_NOT_BENEFICIAL:
        return TESTED_NOT_SUPPORTED, "negative", "medium"
    if status == RULE_CANNOT_BE_RELIABLY_EVALUATED:
        return INSUFFICIENT, "unknown", "insufficient"
    raise CounterfactualKnowledgeProjectionError(
        f"Unsupported counterfactual evidence status: {status!r}"
    )


def _validate_decision(
    *,
    decision: dict[str, Any],
    candidate: dict[str, Any],
) -> None:
    if (
        str(decision.get("analyzer_version") or "")
        != DECISION_ANALYZER_VERSION
    ):
        raise CounterfactualKnowledgeProjectionError(
            "Counterfactual Knowledge projector requires "
            "Research Candidate Counterfactual Rule Decision v1"
        )

    candidate_id = str(candidate.get("id") or "").strip()
    decision_candidate_id = str(
        decision.get("candidate_id") or ""
    ).strip()
    if not candidate_id or candidate_id != decision_candidate_id:
        raise CounterfactualKnowledgeProjectionError(
            "Counterfactual decision candidate_id mismatch"
        )

    if str(candidate.get("status") or "").strip() != "rejected":
        raise CounterfactualKnowledgeProjectionError(
            "Counterfactual rule decision knowledge requires "
            "an already-rejected Research candidate"
        )

    authority = (
        decision.get("authority")
        if isinstance(decision.get("authority"), dict)
        else {}
    )
    forbidden = (
        "execution_authority",
        "paper_mutation_allowed",
        "risk_guard_mutation_allowed",
        "candidate_creation_allowed",
        "production_threshold_selection_allowed",
        "automatic_experiment_start_allowed",
        "historical_walk_forward_start_allowed",
        "promotion_allowed",
        "live_execution_allowed",
    )
    if any(bool(authority.get(key)) for key in forbidden):
        raise CounterfactualKnowledgeProjectionError(
            "Counterfactual decision has unexpected downstream authority"
        )


def counterfactual_decision_source_fingerprint(
    *,
    decision: dict[str, Any],
    candidate: dict[str, Any],
) -> str:
    return canonical_fingerprint(
        {
            "decision": decision,
            "candidate_scope": {
                "id": candidate.get("id"),
                "lineage": candidate.get("lineage"),
                "strategy_type": candidate.get("strategy_type"),
                "status": candidate.get("status"),
            },
        }
    )


def projection_run_key(
    *,
    source_id: str,
    source_fingerprint: str,
) -> str:
    return canonical_fingerprint(
        {
            "projector_name": PROJECTOR_NAME,
            "projector_version": PROJECTOR_VERSION,
            "source_kind": SOURCE_KIND,
            "source_id": source_id,
            "source_fingerprint": source_fingerprint,
        }
    )


def _scope(
    *,
    candidate: dict[str, Any],
    symbols: list[str],
) -> dict[str, Any]:
    return {
        "symbols": symbols,
        "timeframes": [],
        "regimes": [],
        "lineage": candidate.get("lineage"),
        "strategy_version": None,
    }


def _base_item(
    *,
    candidate: dict[str, Any],
    decision: dict[str, Any],
    source_id: str,
    source_fingerprint: str,
    knowledge_type: str,
    subject_key: str,
    subject: dict[str, Any],
    claim: dict[str, Any],
    scope: dict[str, Any],
    evidence_state: str,
    effect_direction: str,
    evidence_quality: str,
    sample_size: int,
    metrics: dict[str, Any],
) -> dict[str, Any]:
    claim_fingerprint = canonical_fingerprint(
        {
            "subject": subject,
            "claim": claim,
            "scope": scope,
        }
    )
    return {
        "knowledge_type": knowledge_type,
        "subject_key": subject_key,
        "subject": subject,
        "claim": claim,
        "scope": scope,
        "symbol_scope": scope["symbols"],
        "timeframe_scope": scope["timeframes"],
        "regime_scope": scope["regimes"],
        "lineage": candidate.get("lineage"),
        "strategy_version": None,
        "strategy_version_id": None,
        "evidence_state": evidence_state,
        "evidence_type": "counterfactual",
        "effect_direction": effect_direction,
        "evidence_quality": evidence_quality,
        "sample_size": sample_size,
        "metrics": metrics,
        "evidence_period_start": None,
        "evidence_period_end": None,
        "source_kind": SOURCE_KIND,
        "source_id": source_id,
        "source_fingerprint": source_fingerprint,
        "claim_fingerprint": claim_fingerprint,
        "projector_name": PROJECTOR_NAME,
        "projector_version": PROJECTOR_VERSION,
        "provenance": {
            "candidate_id": str(candidate.get("id") or ""),
            "candidate_title": candidate.get("title"),
            "candidate_strategy_type": candidate.get("strategy_type"),
            "candidate_lineage": candidate.get("lineage"),
            "validation_summary_key": DECISION_SUMMARY_KEY,
            "decision_analyzer_version": decision.get(
                "analyzer_version"
            ),
            "decision_policy_version": decision.get(
                "policy_version"
            ),
            "source_review_analyzer_version": decision.get(
                "source_review_analyzer_version"
            ),
            "source_review_fingerprint": decision.get(
                "source_review_fingerprint"
            ),
            "decision_authority": decision.get("authority"),
            "recomputed_by_projector": False,
        },
    }


def build_counterfactual_decision_items(
    *,
    decision: dict[str, Any],
    candidate: dict[str, Any],
) -> tuple[str, str, list[dict[str, Any]]]:
    _validate_decision(
        decision=decision,
        candidate=candidate,
    )

    source_id = str(candidate.get("id") or "").strip()
    source_fingerprint = (
        counterfactual_decision_source_fingerprint(
            decision=decision,
            candidate=candidate,
        )
    )
    run_key = projection_run_key(
        source_id=source_id,
        source_fingerprint=source_fingerprint,
    )

    rule_family = str(
        decision.get("rule_family") or ""
    ).strip()
    threshold_pct = str(
        decision.get("threshold_pct") or ""
    ).strip()
    if not rule_family or not threshold_pct:
        raise CounterfactualKnowledgeProjectionError(
            "Counterfactual decision is missing frozen rule identity"
        )

    evidence_snapshot = (
        decision.get("evidence_snapshot")
        if isinstance(
            decision.get("evidence_snapshot"),
            dict,
        )
        else {}
    )
    per_symbol = (
        evidence_snapshot.get("per_symbol")
        if isinstance(
            evidence_snapshot.get("per_symbol"),
            list,
        )
        else []
    )
    symbols = sorted(
        {
            str(row.get("symbol") or "").strip()
            for row in per_symbol
            if isinstance(row, dict)
            and str(row.get("symbol") or "").strip()
        }
    )

    final_state, final_effect, final_quality = (
        _status_mapping(
            decision.get("final_rule_evidence_status")
        )
    )
    global_sample_size = sum(
        _int(row.get("evaluated_entries"))
        for row in per_symbol
        if isinstance(row, dict)
    )

    rule_subject = {
        "kind": "counterfactual_rule",
        "rule_family": rule_family,
        "threshold_pct": threshold_pct,
    }
    global_scope = _scope(
        candidate=candidate,
        symbols=symbols,
    )
    items = [
        _base_item(
            candidate=candidate,
            decision=decision,
            source_id=source_id,
            source_fingerprint=source_fingerprint,
            knowledge_type="COUNTERFACTUAL_RULE_DECISION",
            subject_key=(
                f"counterfactual_rule:{rule_family}:"
                f"threshold_pct:{threshold_pct}"
            ),
            subject=rule_subject,
            claim={
                "predicate": "counterfactual_rule_benefit",
                "scope_kind": "global",
                "final_rule_evidence_status": decision.get(
                    "final_rule_evidence_status"
                ),
                "disposition": decision.get("disposition"),
                "causal_interpretation": (
                    "frozen_counterfactual_replay"
                ),
            },
            scope=global_scope,
            evidence_state=final_state,
            effect_direction=final_effect,
            evidence_quality=final_quality,
            sample_size=global_sample_size,
            metrics={
                "reasons": decision.get("reasons"),
                "evidence_snapshot": evidence_snapshot,
                "next_stage": decision.get("next_stage"),
                "eth_symbol_specific_signal_observed": (
                    decision.get(
                        "eth_symbol_specific_signal_observed"
                    )
                ),
                "eth_symbol_specific_candidate_created": (
                    decision.get(
                        "eth_symbol_specific_candidate_created"
                    )
                ),
            },
        )
    ]

    for raw in per_symbol:
        if not isinstance(raw, dict):
            continue
        symbol = str(raw.get("symbol") or "").strip()
        if not symbol:
            continue
        state, effect, quality = _status_mapping(
            raw.get("rule_evidence_status")
        )
        symbol_scope = _scope(
            candidate=candidate,
            symbols=[symbol],
        )
        items.append(
            _base_item(
                candidate=candidate,
                decision=decision,
                source_id=source_id,
                source_fingerprint=source_fingerprint,
                knowledge_type=(
                    "COUNTERFACTUAL_RULE_SYMBOL_RESULT"
                ),
                subject_key=(
                    f"counterfactual_rule:{rule_family}:"
                    f"threshold_pct:{threshold_pct}"
                ),
                subject=rule_subject,
                claim={
                    "predicate": "counterfactual_rule_benefit",
                    "scope_kind": "symbol",
                    "symbol": symbol,
                    "rule_evidence_status": raw.get(
                        "rule_evidence_status"
                    ),
                    "causal_interpretation": (
                        "frozen_counterfactual_replay"
                    ),
                },
                scope=symbol_scope,
                evidence_state=state,
                effect_direction=effect,
                evidence_quality=quality,
                sample_size=_int(
                    raw.get("evaluated_entries")
                ),
                metrics=dict(raw),
            )
        )

    return source_fingerprint, run_key, items
