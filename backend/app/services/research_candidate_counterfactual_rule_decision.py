from __future__ import annotations

from hashlib import sha256
import json
from typing import Any

from app.services.entry_counterfactual_research import (
    RULE_CANNOT_BE_RELIABLY_EVALUATED,
    RULE_TESTED_BENEFICIAL,
    RULE_TESTED_NOT_BENEFICIAL,
)
from app.services.research_candidate_counterfactual_review import (
    ANALYZER_VERSION as REVIEW_ANALYZER_VERSION,
    REVIEW_READY_FOR_RULE_DECISION,
)


ANALYZER_VERSION = "research-candidate-counterfactual-rule-decision-v1"
POLICY_VERSION = "global-cross-symbol-fail-closed-v1"
RULE_FAMILY = "resistance_room_gate"
REVIEW_THRESHOLD_PCT = "0.10000000"

DISPOSITION_REJECT_GLOBAL_RULE = "REJECT_GLOBAL_RULE"
DISPOSITION_ELIGIBLE_FOR_RESEARCH_CANDIDATE = (
    "ELIGIBLE_FOR_RESEARCH_CANDIDATE"
)
DISPOSITION_DEFER_INSUFFICIENT_EVIDENCE = (
    "DEFER_INSUFFICIENT_EVIDENCE"
)

CROSS_SYMBOL_REPLICATED = (
    "CROSS_SYMBOL_REPLICATED_BENEFICIAL"
)
CROSS_SYMBOL_NOT_REPLICATED = (
    "CROSS_SYMBOL_NOT_REPLICATED"
)
CROSS_SYMBOL_INSUFFICIENT = "CROSS_SYMBOL_INSUFFICIENT"

WINDOW_ALL_BENEFICIAL = (
    "ALL_EVALUABLE_WINDOWS_BENEFICIAL"
)
WINDOW_NONE_BENEFICIAL = (
    "NO_EVALUABLE_WINDOWS_BENEFICIAL"
)
WINDOW_MIXED = "WINDOW_RESULTS_MIXED"
WINDOW_INSUFFICIENT = "WINDOW_EVIDENCE_INSUFFICIENT"


class ResearchCandidateRuleDecisionError(RuntimeError):
    pass


def _fingerprint(value: Any) -> str:
    payload = json.dumps(
        value,
        sort_keys=True,
        separators=(",", ":"),
        default=str,
    )
    return sha256(payload.encode("utf-8")).hexdigest()


def _symbol_snapshot(
    review: dict[str, Any],
) -> list[dict[str, Any]]:
    return [
        {
            "symbol": str(row.get("symbol") or ""),
            "rule_evidence_status": str(
                row.get("rule_evidence_status") or ""
            ),
            "evaluated_entries": int(
                row.get("evaluated_entries") or 0
            ),
            "blocked_losers": int(
                row.get("blocked_losers") or 0
            ),
            "blocked_winners": int(
                row.get("blocked_winners") or 0
            ),
            "tradeoff_edge": row.get("tradeoff_edge"),
            "counterfactual_delta_sum_pct_points": (
                row.get(
                    "counterfactual_delta_sum_pct_points"
                )
            ),
        }
        for row in review.get("per_symbol") or []
        if isinstance(row, dict)
    ]


def _validate_review(
    review: dict[str, Any],
) -> None:
    if (
        str(review.get("analyzer_version") or "")
        != REVIEW_ANALYZER_VERSION
    ):
        raise ResearchCandidateRuleDecisionError(
            "Rule decision requires Counterfactual "
            "Result Review v1"
        )
    if (
        str(review.get("rule_family") or "")
        != RULE_FAMILY
    ):
        raise ResearchCandidateRuleDecisionError(
            "Rule decision requires resistance_room_gate"
        )
    if (
        str(review.get("review_threshold_pct") or "")
        != REVIEW_THRESHOLD_PCT
    ):
        raise ResearchCandidateRuleDecisionError(
            "Rule decision is frozen to 0.10%"
        )

    integrity = review.get("integrity_checks") or {}
    if str(integrity.get("status") or "") != "passed":
        raise ResearchCandidateRuleDecisionError(
            "Review integrity checks must pass"
        )

    authority = review.get("authority") or {}
    forbidden = (
        "execution_authority",
        "paper_mutation_allowed",
        "candidate_creation_allowed",
        "production_threshold_selection_allowed",
        "automatic_experiment_start_allowed",
        "promotion_allowed",
        "live_execution_allowed",
    )
    if any(bool(authority.get(key)) for key in forbidden):
        raise ResearchCandidateRuleDecisionError(
            "Review has unexpected downstream authority"
        )


def build_counterfactual_rule_decision(
    *,
    review: dict[str, Any],
) -> dict[str, Any]:
    _validate_review(review)

    aggregate = review.get("aggregate") or {}
    cross = review.get("cross_symbol_summary") or {}
    windows = review.get("window_summary") or {}

    aggregate_status = str(
        aggregate.get("rule_evidence_status") or ""
    )
    cross_status = str(cross.get("status") or "")
    window_status = str(windows.get("status") or "")
    review_status = str(
        review.get("review_status") or ""
    )

    reasons: list[str] = []

    if (
        review_status
        != REVIEW_READY_FOR_RULE_DECISION
    ):
        final_status = (
            RULE_CANNOT_BE_RELIABLY_EVALUATED
        )
        disposition = (
            DISPOSITION_DEFER_INSUFFICIENT_EVIDENCE
        )
        reasons.append("review_not_ready_for_rule_decision")
    elif cross_status == CROSS_SYMBOL_INSUFFICIENT:
        final_status = (
            RULE_CANNOT_BE_RELIABLY_EVALUATED
        )
        disposition = (
            DISPOSITION_DEFER_INSUFFICIENT_EVIDENCE
        )
        reasons.append("cross_symbol_evidence_insufficient")
    elif cross_status == CROSS_SYMBOL_NOT_REPLICATED:
        final_status = RULE_TESTED_NOT_BENEFICIAL
        disposition = DISPOSITION_REJECT_GLOBAL_RULE
        reasons.append("cross_symbol_not_replicated")
    elif aggregate_status != RULE_TESTED_BENEFICIAL:
        final_status = RULE_TESTED_NOT_BENEFICIAL
        disposition = DISPOSITION_REJECT_GLOBAL_RULE
        reasons.append("aggregate_rule_not_beneficial")
    elif cross_status != CROSS_SYMBOL_REPLICATED:
        final_status = (
            RULE_CANNOT_BE_RELIABLY_EVALUATED
        )
        disposition = (
            DISPOSITION_DEFER_INSUFFICIENT_EVIDENCE
        )
        reasons.append("unexpected_cross_symbol_state")
    elif window_status == WINDOW_ALL_BENEFICIAL:
        final_status = RULE_TESTED_BENEFICIAL
        disposition = (
            DISPOSITION_ELIGIBLE_FOR_RESEARCH_CANDIDATE
        )
        reasons.append(
            "cross_symbol_and_window_evidence_replicated"
        )
    elif window_status == WINDOW_NONE_BENEFICIAL:
        final_status = RULE_TESTED_NOT_BENEFICIAL
        disposition = DISPOSITION_REJECT_GLOBAL_RULE
        reasons.append("no_evaluable_window_beneficial")
    elif window_status in {
        WINDOW_MIXED,
        WINDOW_INSUFFICIENT,
    }:
        final_status = (
            RULE_CANNOT_BE_RELIABLY_EVALUATED
        )
        disposition = (
            DISPOSITION_DEFER_INSUFFICIENT_EVIDENCE
        )
        reasons.append(
            "window_robustness_not_decisive"
        )
    else:
        final_status = (
            RULE_CANNOT_BE_RELIABLY_EVALUATED
        )
        disposition = (
            DISPOSITION_DEFER_INSUFFICIENT_EVIDENCE
        )
        reasons.append("unexpected_window_state")

    if window_status == WINDOW_MIXED:
        reasons.append("window_results_mixed")

    evidence_snapshot = {
        "aggregate_status": aggregate_status,
        "aggregate_tradeoff_edge": (
            aggregate.get("tradeoff_edge")
        ),
        "cross_symbol_status": cross_status,
        "beneficial_symbols": list(
            cross.get("beneficial_symbols") or []
        ),
        "not_beneficial_symbols": list(
            cross.get("not_beneficial_symbols") or []
        ),
        "insufficient_symbols": list(
            cross.get("insufficient_symbols") or []
        ),
        "per_symbol": _symbol_snapshot(review),
        "window_status": window_status,
        "window_groups": int(
            windows.get("window_groups") or 0
        ),
        "beneficial_windows": int(
            windows.get("beneficial_windows") or 0
        ),
        "not_beneficial_windows": int(
            windows.get("not_beneficial_windows") or 0
        ),
        "insufficient_windows": int(
            windows.get("insufficient_windows") or 0
        ),
        "top_1_positive_window_share": (
            windows.get("top_1_positive_window_share")
        ),
        "top_3_positive_window_share": (
            windows.get("top_3_positive_window_share")
        ),
    }

    return {
        "analyzer_version": ANALYZER_VERSION,
        "policy_version": POLICY_VERSION,
        "candidate_id": str(
            review.get("candidate_id") or ""
        ),
        "rule_family": RULE_FAMILY,
        "threshold_pct": REVIEW_THRESHOLD_PCT,
        "scope": "GLOBAL_BTC_ETH_RULE",
        "source_review_analyzer_version": (
            REVIEW_ANALYZER_VERSION
        ),
        "source_review_fingerprint": _fingerprint(
            review
        ),
        "final_rule_evidence_status": final_status,
        "disposition": disposition,
        "reasons": reasons,
        "evidence_snapshot": evidence_snapshot,
        "candidate_status_after_decision": "rejected",
        "eth_symbol_specific_signal_observed": (
            "ETH/USD"
            in evidence_snapshot["beneficial_symbols"]
            and "BTC/USD"
            in evidence_snapshot["not_beneficial_symbols"]
        ),
        "eth_symbol_specific_candidate_created": False,
        "authority": {
            "execution_authority": False,
            "paper_mutation_allowed": False,
            "risk_guard_mutation_allowed": False,
            "candidate_creation_allowed": False,
            "production_threshold_selection_allowed": False,
            "automatic_experiment_start_allowed": False,
            "historical_walk_forward_start_allowed": False,
            "promotion_allowed": False,
            "live_execution_allowed": False,
        },
        "next_stage": (
            "close_global_hypothesis"
            if disposition == DISPOSITION_REJECT_GLOBAL_RULE
            else (
                "manual_research_candidate_design"
                if disposition
                == DISPOSITION_ELIGIBLE_FOR_RESEARCH_CANDIDATE
                else "stop_and_review_rule_evidence"
            )
        ),
        "warnings": [
            (
                "This decision applies only to the global "
                "BTC+ETH resistance_room_gate at the frozen "
                "0.10% threshold."
            ),
            (
                "A symbol-specific ETH observation is not "
                "permission to create an ETH candidate; that "
                "would be a new hypothesis requiring a separate "
                "predeclared test."
            ),
            (
                "Mixed window evidence is not converted into "
                "a post-hoc pass threshold."
            ),
            (
                "The decision records research evidence only "
                "and cannot mutate PAPER, Risk Guard, promotion "
                "or LIVE behavior."
            ),
        ],
    }
