from __future__ import annotations

from copy import deepcopy

import pytest

from app.services.entry_counterfactual_research import (
    RULE_TESTED_BENEFICIAL,
)
from app.services.manual_research_candidate_design import (
    ManualResearchCandidateDesignError,
    approve_manual_research_candidate_design,
    build_manual_research_candidate_design,
)
from app.services.research_candidate_counterfactual_review import (
    ANALYZER_VERSION as REVIEW_ANALYZER_VERSION,
    REVIEW_READY_FOR_RULE_DECISION,
)
from app.services.research_candidate_counterfactual_rule_decision import (
    build_counterfactual_rule_decision,
)


def _source_candidate() -> dict:
    return {
        "id": "5fcc47bf-e505-5b6b-be39-49e151f67853",
        "status": "rejected",
        "title": "Rejected research rule",
        "strategy_type": "research_rule_spec_v1",
        "lineage": "research-video-test",
        "genome": {
            "lineage": "research-video-test",
            "strategy_type": "research_rule_spec_v1",
            "research_only": True,
            "trading_style": "day",
            "stop_loss_pct": 0.02,
            "take_profit_rr": 2.0,
            "rule_spec": {
                "version": "research_rule_spec_v1",
                "direction": "long",
                "entry_logic": "all",
                "exit_logic": "any",
                "required_features": [],
                "entry_rules": [
                    {
                        "timeframe_minutes": 15,
                        "feature": "rsi_14",
                        "operator": "lt",
                        "value": 60,
                    }
                ],
                "exit_rules": [
                    {
                        "timeframe_minutes": 15,
                        "feature": "rsi_14",
                        "operator": "gt",
                        "value": 70,
                    }
                ],
            },
        },
    }


def _eligible_decision() -> dict:
    review = {
        "analyzer_version": REVIEW_ANALYZER_VERSION,
        "candidate_id": (
            "5fcc47bf-e505-5b6b-be39-49e151f67853"
        ),
        "rule_family": "resistance_room_gate",
        "review_threshold_pct": "0.10000000",
        "review_status": REVIEW_READY_FOR_RULE_DECISION,
        "aggregate": {
            "rule_evidence_status": RULE_TESTED_BENEFICIAL,
            "tradeoff_edge": "0.08",
        },
        "per_symbol": [
            {
                "symbol": "BTC/USD",
                "rule_evidence_status": RULE_TESTED_BENEFICIAL,
                "evaluated_entries": 100,
                "blocked_losers": 20,
                "blocked_winners": 2,
                "tradeoff_edge": "0.10",
                "counterfactual_delta_sum_pct_points": "5.0",
            },
            {
                "symbol": "ETH/USD",
                "rule_evidence_status": RULE_TESTED_BENEFICIAL,
                "evaluated_entries": 100,
                "blocked_losers": 18,
                "blocked_winners": 2,
                "tradeoff_edge": "0.08",
                "counterfactual_delta_sum_pct_points": "4.0",
            },
        ],
        "cross_symbol_summary": {
            "status": "CROSS_SYMBOL_REPLICATED_BENEFICIAL",
            "beneficial_symbols": ["BTC/USD", "ETH/USD"],
            "not_beneficial_symbols": [],
            "insufficient_symbols": [],
        },
        "window_summary": {
            "status": "ALL_EVALUABLE_WINDOWS_BENEFICIAL",
            "window_groups": 8,
            "beneficial_windows": 8,
            "not_beneficial_windows": 0,
            "insufficient_windows": 0,
            "top_1_positive_window_share": "0.20",
            "top_3_positive_window_share": "0.50",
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
    return build_counterfactual_rule_decision(
        review=review
    )


def test_manual_design_builds_frozen_overlay_without_authority() -> None:
    source = _source_candidate()
    original = deepcopy(source)

    design = build_manual_research_candidate_design(
        source_candidate=source,
        decision=_eligible_decision(),
    )

    assert source == original
    assert design["status"] == "proposed"
    assert design["manual_approval_required"] is True
    assert design["rule_family"] == "resistance_room_gate"
    assert design["threshold_pct"] == "0.10000000"
    assert design["entry_gate_overlay"]["timeframes"] == [
        5,
        15,
        60,
    ]
    assert (
        design["entry_gate_overlay"][
            "missing_resistance_policy"
        ]
        == "allow"
    )
    assert (
        design["candidate_strategy_type"]
        == "research_entry_gate_overlay_v1"
    )
    assert (
        design["candidate_genome"]["base_genome"]
        == source["genome"]
    )
    assert (
        design["candidate_genome"]["stop_loss_pct"]
        == source["genome"]["stop_loss_pct"]
    )
    assert (
        design["candidate_genome"]["take_profit_rr"]
        == source["genome"]["take_profit_rr"]
    )
    assert design["candidate_payload"]["status"] == "draft"
    assert (
        design["authority"]["candidate_creation_allowed"]
        is False
    )
    assert (
        design["authority"][
            "automatic_candidate_creation_allowed"
        ]
        is False
    )
    assert (
        design["authority"]["paper_mutation_allowed"]
        is False
    )


def test_manual_design_rejects_noneligible_decision() -> None:
    decision = _eligible_decision()
    decision["disposition"] = "REJECT_GLOBAL_RULE"

    with pytest.raises(
        ManualResearchCandidateDesignError,
        match="not candidate-eligible",
    ):
        build_manual_research_candidate_design(
            source_candidate=_source_candidate(),
            decision=decision,
        )


def test_manual_design_rejects_scope_drift() -> None:
    decision = _eligible_decision()
    decision["scope"] = "ETH_ONLY"

    with pytest.raises(
        ManualResearchCandidateDesignError,
        match="global BTC\+ETH scope",
    ):
        build_manual_research_candidate_design(
            source_candidate=_source_candidate(),
            decision=decision,
        )


def test_manual_design_rejects_strategy_type_mismatch() -> None:
    source = _source_candidate()
    source["strategy_type"] = "trend_pullback_v1"

    with pytest.raises(
        ManualResearchCandidateDesignError,
        match="does not match frozen genome",
    ):
        build_manual_research_candidate_design(
            source_candidate=source,
            decision=_eligible_decision(),
        )


def test_manual_design_rejects_weighted_signal_base() -> None:
    source = _source_candidate()
    source["strategy_type"] = "weighted_signal_v1"
    source["genome"]["strategy_type"] = (
        "weighted_signal_v1"
    )

    with pytest.raises(
        ManualResearchCandidateDesignError,
        match="non-overlay registered research base",
    ):
        build_manual_research_candidate_design(
            source_candidate=source,
            decision=_eligible_decision(),
        )


def test_manual_approval_requires_exact_design_fingerprint() -> None:
    design = build_manual_research_candidate_design(
        source_candidate=_source_candidate(),
        decision=_eligible_decision(),
    )

    with pytest.raises(
        ManualResearchCandidateDesignError,
        match="fingerprint does not match",
    ):
        approve_manual_research_candidate_design(
            design=design,
            approved_design_fingerprint="wrong",
        )


def test_manual_approval_only_unlocks_draft_candidate_creation() -> None:
    design = build_manual_research_candidate_design(
        source_candidate=_source_candidate(),
        decision=_eligible_decision(),
    )

    approved = approve_manual_research_candidate_design(
        design=design,
        approved_design_fingerprint=(
            design["design_fingerprint"]
        ),
    )

    assert approved["status"] == (
        "approved_for_candidate_creation"
    )
    assert approved["approval"]["approved"] is True
    assert (
        approved["authority"]["candidate_creation_allowed"]
        is True
    )
    assert (
        approved["authority"][
            "automatic_candidate_creation_allowed"
        ]
        is False
    )
    assert (
        approved["authority"][
            "automatic_validation_allowed"
        ]
        is False
    )
    assert (
        approved["authority"]["paper_mutation_allowed"]
        is False
    )
    assert (
        approved["candidate_payload"]["status"]
        == "draft"
    )
