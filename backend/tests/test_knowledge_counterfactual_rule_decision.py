from copy import deepcopy

import pytest

from app.services.entry_counterfactual_research import (
    RULE_CANNOT_BE_RELIABLY_EVALUATED,
    RULE_TESTED_BENEFICIAL,
    RULE_TESTED_NOT_BENEFICIAL,
)
from app.services.knowledge_bank import (
    INSUFFICIENT,
    TESTED_NOT_SUPPORTED,
    TESTED_SUPPORTED,
)
from app.services.knowledge_counterfactual_rule_decision import (
    CounterfactualKnowledgeProjectionError,
    PROJECTOR_NAME,
    PROJECTOR_VERSION,
    SOURCE_KIND,
    build_counterfactual_decision_items,
    counterfactual_decision_source_fingerprint,
)
from app.services.research_candidate_counterfactual_rule_decision import (
    ANALYZER_VERSION as DECISION_ANALYZER_VERSION,
)


def _candidate(**overrides):
    row = {
        "id": "5fcc47bf-e505-5b6b-be39-49e151f67853",
        "title": "Resistance room source candidate",
        "strategy_type": "research_rule_spec_v1",
        "lineage": "trend-pullback-v1",
        "status": "rejected",
    }
    row.update(overrides)
    return row


def _decision(**overrides):
    row = {
        "analyzer_version": DECISION_ANALYZER_VERSION,
        "policy_version": "global-cross-symbol-fail-closed-v1",
        "candidate_id": "5fcc47bf-e505-5b6b-be39-49e151f67853",
        "rule_family": "resistance_room_gate",
        "threshold_pct": "0.10000000",
        "scope": "GLOBAL_BTC_ETH_RULE",
        "source_review_analyzer_version": (
            "research-candidate-counterfactual-review-v1"
        ),
        "source_review_fingerprint": "a" * 64,
        "final_rule_evidence_status": (
            RULE_TESTED_NOT_BENEFICIAL
        ),
        "disposition": "REJECT_GLOBAL_RULE",
        "reasons": [
            "cross_symbol_not_replicated",
            "window_results_mixed",
        ],
        "evidence_snapshot": {
            "aggregate_status": RULE_TESTED_BENEFICIAL,
            "aggregate_tradeoff_edge": "0.08107037",
            "cross_symbol_status": (
                "CROSS_SYMBOL_NOT_REPLICATED"
            ),
            "beneficial_symbols": ["ETH/USD"],
            "not_beneficial_symbols": ["BTC/USD"],
            "insufficient_symbols": [],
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
            "window_status": "WINDOW_RESULTS_MIXED",
            "window_groups": 48,
            "beneficial_windows": 23,
            "not_beneficial_windows": 25,
            "insufficient_windows": 0,
        },
        "candidate_status_after_decision": "rejected",
        "eth_symbol_specific_signal_observed": True,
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
        "next_stage": "close_global_hypothesis",
    }
    row.update(overrides)
    return row


def test_global_negative_preserves_positive_eth_symbol_result():
    source_fingerprint, run_key, items = (
        build_counterfactual_decision_items(
            decision=_decision(),
            candidate=_candidate(),
        )
    )

    assert len(source_fingerprint) == 64
    assert len(run_key) == 64
    assert len(items) == 3

    global_item = items[0]
    assert global_item["projector_name"] == PROJECTOR_NAME
    assert global_item["projector_version"] == PROJECTOR_VERSION
    assert global_item["source_kind"] == SOURCE_KIND
    assert global_item["knowledge_type"] == (
        "COUNTERFACTUAL_RULE_DECISION"
    )
    assert global_item["evidence_state"] == (
        TESTED_NOT_SUPPORTED
    )
    assert global_item["effect_direction"] == "negative"
    assert global_item["sample_size"] == 3744
    assert global_item["symbol_scope"] == [
        "BTC/USD",
        "ETH/USD",
    ]
    assert global_item["timeframe_scope"] == []

    btc = next(
        item
        for item in items
        if item["knowledge_type"]
        == "COUNTERFACTUAL_RULE_SYMBOL_RESULT"
        and item["symbol_scope"] == ["BTC/USD"]
    )
    assert btc["evidence_state"] == TESTED_NOT_SUPPORTED
    assert btc["sample_size"] == 1810

    eth = next(
        item
        for item in items
        if item["knowledge_type"]
        == "COUNTERFACTUAL_RULE_SYMBOL_RESULT"
        and item["symbol_scope"] == ["ETH/USD"]
    )
    assert eth["evidence_state"] == TESTED_SUPPORTED
    assert eth["effect_direction"] == "positive"
    assert eth["evidence_quality"] == "medium"
    assert eth["sample_size"] == 1934

    assert (
        global_item["claim_fingerprint"]
        != eth["claim_fingerprint"]
    )


def test_insufficient_global_decision_maps_to_insufficient():
    decision = _decision(
        final_rule_evidence_status=(
            RULE_CANNOT_BE_RELIABLY_EVALUATED
        ),
        disposition="DEFER_INSUFFICIENT_EVIDENCE",
    )

    _, _, items = build_counterfactual_decision_items(
        decision=decision,
        candidate=_candidate(),
    )

    assert items[0]["evidence_state"] == INSUFFICIENT
    assert items[0]["effect_direction"] == "unknown"
    assert items[0]["evidence_quality"] == "insufficient"


def test_full_beneficial_global_decision_maps_to_supported():
    decision = _decision(
        final_rule_evidence_status=RULE_TESTED_BENEFICIAL,
        disposition="ELIGIBLE_FOR_RESEARCH_CANDIDATE",
    )

    _, _, items = build_counterfactual_decision_items(
        decision=decision,
        candidate=_candidate(),
    )

    assert items[0]["evidence_state"] == TESTED_SUPPORTED
    assert items[0]["effect_direction"] == "positive"
    assert items[0]["evidence_quality"] == "medium"


def test_source_fingerprint_changes_when_frozen_decision_changes():
    first = _decision()
    second = deepcopy(first)
    second["evidence_snapshot"]["window_groups"] = 49

    assert counterfactual_decision_source_fingerprint(
        decision=first,
        candidate=_candidate(),
    ) != counterfactual_decision_source_fingerprint(
        decision=second,
        candidate=_candidate(),
    )


def test_unexpected_authority_fails_closed():
    decision = _decision()
    decision["authority"]["paper_mutation_allowed"] = True

    with pytest.raises(
        CounterfactualKnowledgeProjectionError,
        match="unexpected downstream authority",
    ):
        build_counterfactual_decision_items(
            decision=decision,
            candidate=_candidate(),
        )


def test_candidate_mismatch_fails_closed():
    with pytest.raises(
        CounterfactualKnowledgeProjectionError,
        match="candidate_id mismatch",
    ):
        build_counterfactual_decision_items(
            decision=_decision(),
            candidate=_candidate(
                id="00000000-0000-0000-0000-000000000000"
            ),
        )
