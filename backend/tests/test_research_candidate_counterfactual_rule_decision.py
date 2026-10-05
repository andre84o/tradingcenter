from __future__ import annotations

from copy import deepcopy

import pytest

from app.services.entry_counterfactual_research import (
    RULE_CANNOT_BE_RELIABLY_EVALUATED,
    RULE_TESTED_BENEFICIAL,
    RULE_TESTED_NOT_BENEFICIAL,
)
from app.services.research_candidate_counterfactual_review import (
    ANALYZER_VERSION as REVIEW_ANALYZER_VERSION,
    REVIEW_READY_FOR_RULE_DECISION,
)
from app.services.research_candidate_counterfactual_rule_decision import (
    DISPOSITION_DEFER_INSUFFICIENT_EVIDENCE,
    DISPOSITION_ELIGIBLE_FOR_RESEARCH_CANDIDATE,
    DISPOSITION_REJECT_GLOBAL_RULE,
    ResearchCandidateRuleDecisionError,
    build_counterfactual_rule_decision,
)


def _review() -> dict:
    return {
        "analyzer_version": REVIEW_ANALYZER_VERSION,
        "candidate_id": (
            "5fcc47bf-e505-5b6b-be39-49e151f67853"
        ),
        "rule_family": "resistance_room_gate",
        "review_threshold_pct": "0.10000000",
        "review_status": (
            REVIEW_READY_FOR_RULE_DECISION
        ),
        "aggregate": {
            "rule_evidence_status": (
                RULE_TESTED_BENEFICIAL
            ),
            "tradeoff_edge": "0.08107037",
        },
        "per_symbol": [
            {
                "symbol": "BTC/USD",
                "rule_evidence_status": (
                    RULE_TESTED_NOT_BENEFICIAL
                ),
                "evaluated_entries": 1810,
                "blocked_losers": 1207,
                "blocked_winners": 107,
                "tradeoff_edge": "0.04865888",
                "counterfactual_delta_sum_pct_points": (
                    "1191.59665383"
                ),
            },
            {
                "symbol": "ETH/USD",
                "rule_evidence_status": (
                    RULE_TESTED_BENEFICIAL
                ),
                "evaluated_entries": 1934,
                "blocked_losers": 1115,
                "blocked_winners": 130,
                "tradeoff_edge": "0.09195639",
                "counterfactual_delta_sum_pct_points": (
                    "1163.87223897"
                ),
            },
        ],
        "cross_symbol_summary": {
            "status": "CROSS_SYMBOL_NOT_REPLICATED",
            "beneficial_symbols": ["ETH/USD"],
            "not_beneficial_symbols": ["BTC/USD"],
            "insufficient_symbols": [],
        },
        "window_summary": {
            "status": "WINDOW_RESULTS_MIXED",
            "window_groups": 48,
            "beneficial_windows": 23,
            "not_beneficial_windows": 25,
            "insufficient_windows": 0,
            "top_1_positive_window_share": "0.02827858",
            "top_3_positive_window_share": "0.08272994",
        },
        "integrity_checks": {
            "status": "passed",
        },
        "authority": {
            "execution_authority": False,
            "paper_mutation_allowed": False,
            "candidate_creation_allowed": False,
            "production_threshold_selection_allowed": False,
            "automatic_experiment_start_allowed": False,
            "promotion_allowed": False,
            "live_execution_allowed": False,
        },
    }


def test_global_rule_is_rejected_when_cross_symbol_not_replicated() -> None:
    result = build_counterfactual_rule_decision(
        review=_review()
    )

    assert (
        result["final_rule_evidence_status"]
        == RULE_TESTED_NOT_BENEFICIAL
    )
    assert (
        result["disposition"]
        == DISPOSITION_REJECT_GLOBAL_RULE
    )
    assert "cross_symbol_not_replicated" in (
        result["reasons"]
    )
    assert "window_results_mixed" in (
        result["reasons"]
    )
    assert result["next_stage"] == (
        "close_global_hypothesis"
    )
    assert (
        result["eth_symbol_specific_signal_observed"]
        is True
    )
    assert (
        result["eth_symbol_specific_candidate_created"]
        is False
    )


def test_cross_symbol_replication_with_mixed_windows_defers() -> None:
    review = _review()
    review["cross_symbol_summary"] = {
        "status": "CROSS_SYMBOL_REPLICATED_BENEFICIAL",
        "beneficial_symbols": ["BTC/USD", "ETH/USD"],
        "not_beneficial_symbols": [],
        "insufficient_symbols": [],
    }
    review["per_symbol"][0][
        "rule_evidence_status"
    ] = RULE_TESTED_BENEFICIAL

    result = build_counterfactual_rule_decision(
        review=review
    )

    assert (
        result["final_rule_evidence_status"]
        == RULE_CANNOT_BE_RELIABLY_EVALUATED
    )
    assert result["disposition"] == (
        DISPOSITION_DEFER_INSUFFICIENT_EVIDENCE
    )
    assert "window_robustness_not_decisive" in (
        result["reasons"]
    )


def test_full_replication_is_only_candidate_eligible() -> None:
    review = _review()
    review["cross_symbol_summary"] = {
        "status": "CROSS_SYMBOL_REPLICATED_BENEFICIAL",
        "beneficial_symbols": ["BTC/USD", "ETH/USD"],
        "not_beneficial_symbols": [],
        "insufficient_symbols": [],
    }
    review["per_symbol"][0][
        "rule_evidence_status"
    ] = RULE_TESTED_BENEFICIAL
    review["window_summary"]["status"] = (
        "ALL_EVALUABLE_WINDOWS_BENEFICIAL"
    )
    review["window_summary"][
        "beneficial_windows"
    ] = 48
    review["window_summary"][
        "not_beneficial_windows"
    ] = 0

    result = build_counterfactual_rule_decision(
        review=review
    )

    assert (
        result["final_rule_evidence_status"]
        == RULE_TESTED_BENEFICIAL
    )
    assert result["disposition"] == (
        DISPOSITION_ELIGIBLE_FOR_RESEARCH_CANDIDATE
    )
    assert result["next_stage"] == (
        "manual_research_candidate_design"
    )
    assert (
        result["authority"]["candidate_creation_allowed"]
        is False
    )


def test_bad_integrity_fails_closed() -> None:
    review = _review()
    review["integrity_checks"]["status"] = "failed"

    with pytest.raises(
        ResearchCandidateRuleDecisionError
    ):
        build_counterfactual_rule_decision(
            review=review
        )


def test_unexpected_authority_fails_closed() -> None:
    review = _review()
    review["authority"]["paper_mutation_allowed"] = True

    with pytest.raises(
        ResearchCandidateRuleDecisionError
    ):
        build_counterfactual_rule_decision(
            review=review
        )


def test_fingerprint_is_deterministic() -> None:
    first = build_counterfactual_rule_decision(
        review=_review()
    )
    second = build_counterfactual_rule_decision(
        review=deepcopy(_review())
    )

    assert (
        first["source_review_fingerprint"]
        == second["source_review_fingerprint"]
    )
