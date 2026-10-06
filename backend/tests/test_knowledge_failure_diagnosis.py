from copy import deepcopy

import pytest

from app.services.knowledge_bank import (
    ASSOCIATION_ONLY,
    INSUFFICIENT,
    OBSERVED,
)
from app.services.knowledge_failure_diagnosis import (
    PROJECTOR_NAME,
    PROJECTOR_VERSION,
    SOURCE_KIND,
    build_failure_diagnosis_items,
    failure_diagnosis_source_fingerprint,
)


def _candidate(**overrides):
    row = {
        "id": "5fcc47bf-e505-5b6b-be39-49e151f67853",
        "title": "Rejected trend pullback candidate",
        "strategy_type": "trend_pullback_v1",
        "lineage": "trend-pullback-v1",
        "status": "rejected",
        "genome": {},
    }
    row.update(overrides)
    return row


def _diagnosis(**overrides):
    row = {
        "id": "11111111-1111-1111-1111-111111111111",
        "candidate_id": "5fcc47bf-e505-5b6b-be39-49e151f67853",
        "diagnosis_version": (
            "research-candidate-failure-diagnosis-v1.1"
        ),
        "validation_fingerprint": "validation-fingerprint",
        "status": "completed",
        "summary": {
            "overall_diagnosis": {
                "trade_count": 24,
                "winner_count": 8,
                "loser_count": 16,
                "walk_forward_windows": 6,
                "symbols": ["BTC/USD", "ETH/USD"],
                "failed_challenger_checks": [
                    "positive_mean_return",
                ],
            },
            "entry_analysis": {
                "rule_behavior": [
                    {
                        "rule_id": "rsi-rule",
                        "timeframe_minutes": 15,
                        "feature": "rsi_14",
                        "winner_samples": 8,
                        "loser_samples": 16,
                    },
                    {
                        "rule_id": "trend-rule",
                        "timeframe_minutes": 60,
                        "feature": "trend_direction",
                        "winner_samples": 0,
                        "loser_samples": 0,
                    },
                ],
                "entry_failure_analyzer": {
                    "entry_failure_eligible_no_opportunity_losses": 14,
                    "source_failure_counts": {
                        "NO_OPPORTUNITY_LOSS": 14,
                        "WINNER": 8,
                        "STOP_LOSS_FAILURE": 2,
                    },
                    "primary_entry_failure_counts": {
                        "POOR_RESISTANCE_ROOM": 6,
                        "INSUFFICIENT_ENTRY_FEATURES": 8,
                    },
                    "diagnostic_tag_counts": {
                        "POOR_RESISTANCE_ROOM": 7,
                    },
                    "failure_family_coverage": [
                        {
                            "family": "POOR_RESISTANCE_ROOM",
                            "testable_trades": 10,
                            "tagged_trades": 7,
                            "testable_coverage": "0.71428571",
                            "tag_rate_within_testable": "0.70000000",
                        },
                        {
                            "family": "LATE_ENTRY",
                            "testable_trades": 0,
                            "tagged_trades": 0,
                            "testable_coverage": "0.00000000",
                            "tag_rate_within_testable": "0.00000000",
                        },
                        {
                            "family": "ADVERSE_REGIME",
                            "testable_trades": 14,
                            "tagged_trades": 0,
                            "testable_coverage": "1.00000000",
                            "tag_rate_within_testable": "0.00000000",
                        },
                    ],
                    "missing_feature_counts": [
                        {
                            "feature_reason": (
                                "signal_change_history:not_persisted"
                            ),
                            "count": 8,
                        }
                    ],
                },
            },
            "feature_loss_association": [
                {
                    "rule_id": "rsi-rule",
                    "timeframe_minutes": 15,
                    "feature": "rsi_14",
                    "status": "association_only",
                    "winner_samples": 8,
                    "loser_samples": 16,
                    "loss_minus_win_mean": "12.0",
                    "correlation_with_loss": "0.65",
                    "loss_effect_size": "0.80",
                    "causal_interpretation_allowed": False,
                },
                {
                    "rule_id": "trend-rule",
                    "timeframe_minutes": 60,
                    "feature": "trend_direction",
                    "status": "insufficient_numeric_samples",
                    "coverage": "1.0",
                },
            ],
            "regime_analysis": {
                "trend_up": {"trade_count": 10},
                "range": {"trade_count": 14},
            },
            "symbol_analysis": {
                "BTC/USD": {"trade_count": 12},
                "ETH/USD": {"trade_count": 12},
            },
            "diagnosis_confidence": {
                "score": "0.62",
                "level": "moderate",
            },
            "recommendation_policy_version": "policy-v1",
            "counterfactual_recommendations": [
                {
                    "recommendation_key": "should-not-project",
                }
            ],
            "causal_claims": {
                "causality_proven": False,
            },
        },
        "recommendations": [
            {
                "recommendation_key": "also-not-source-evidence",
            }
        ],
    }
    row.update(overrides)
    return row


def test_projects_overall_failure_families_and_feature_associations():
    source_fingerprint, run_key, items = (
        build_failure_diagnosis_items(
            diagnosis=_diagnosis(),
            candidate=_candidate(),
        )
    )

    assert len(source_fingerprint) == 64
    assert len(run_key) == 64
    assert len(items) == 7

    overall = items[0]
    assert overall["projector_name"] == PROJECTOR_NAME
    assert overall["projector_version"] == PROJECTOR_VERSION
    assert overall["source_kind"] == SOURCE_KIND
    assert overall["knowledge_type"] == (
        "CANDIDATE_FAILURE_DIAGNOSIS"
    )
    assert overall["evidence_state"] == OBSERVED
    assert overall["evidence_type"] == "observation"
    assert overall["effect_direction"] == "negative"
    assert overall["evidence_quality"] == "medium"
    assert overall["sample_size"] == 24
    assert overall["symbol_scope"] == [
        "BTC/USD",
        "ETH/USD",
    ]

    poor = next(
        item
        for item in items
        if item["subject_key"]
        == "entry_failure_family:poor_resistance_room"
    )
    assert poor["evidence_state"] == OBSERVED
    assert poor["effect_direction"] == "negative"
    assert poor["sample_size"] == 10
    assert poor["metrics"]["primary_count"] == 6

    late = next(
        item
        for item in items
        if item["subject_key"]
        == "entry_failure_family:late_entry"
    )
    assert late["evidence_state"] == INSUFFICIENT
    assert late["effect_direction"] == "unknown"
    assert late["sample_size"] == 0

    adverse = next(
        item
        for item in items
        if item["subject_key"]
        == "entry_failure_family:adverse_regime"
    )
    assert adverse["evidence_state"] == OBSERVED
    assert adverse["effect_direction"] == "neutral"
    assert adverse["sample_size"] == 14

    insufficient = next(
        item
        for item in items
        if item["subject_key"]
        == (
            "entry_failure_classification:"
            "insufficient_entry_features"
        )
    )
    assert insufficient["evidence_state"] == INSUFFICIENT
    assert insufficient["sample_size"] == 8

    rsi = next(
        item
        for item in items
        if item["subject_key"] == "feature:rsi_14"
    )
    assert rsi["evidence_state"] == ASSOCIATION_ONLY
    assert rsi["evidence_type"] == "association"
    assert rsi["effect_direction"] == "negative"
    assert rsi["sample_size"] == 24
    assert rsi["timeframe_scope"] == ["15m"]

    trend = next(
        item
        for item in items
        if item["subject_key"] == "feature:trend_direction"
    )
    assert trend["evidence_state"] == INSUFFICIENT
    assert trend["effect_direction"] == "unknown"
    assert trend["sample_size"] == 0
    assert trend["timeframe_scope"] == ["60m"]


def test_counterfactual_recommendations_do_not_change_source_fingerprint():
    first = _diagnosis()
    second = deepcopy(first)
    second["summary"]["counterfactual_recommendations"] = [
        {"recommendation_key": "different"}
    ]
    second["recommendations"] = [
        {"recommendation_key": "different-again"}
    ]
    second["summary"]["recommendation_policy_version"] = (
        "different-policy"
    )

    assert failure_diagnosis_source_fingerprint(
        diagnosis=first
    ) == failure_diagnosis_source_fingerprint(
        diagnosis=second
    )


def test_diagnostic_content_changes_source_fingerprint():
    first = _diagnosis()
    second = deepcopy(first)
    second["summary"]["overall_diagnosis"]["trade_count"] = 25

    assert failure_diagnosis_source_fingerprint(
        diagnosis=first
    ) != failure_diagnosis_source_fingerprint(
        diagnosis=second
    )


def test_non_completed_diagnosis_fails_closed():
    with pytest.raises(
        ValueError,
        match="completed diagnosis",
    ):
        build_failure_diagnosis_items(
            diagnosis=_diagnosis(status="failed"),
            candidate=_candidate(),
        )


def test_non_rejected_candidate_fails_closed():
    with pytest.raises(
        ValueError,
        match="rejected candidate",
    ):
        build_failure_diagnosis_items(
            diagnosis=_diagnosis(),
            candidate=_candidate(status="validated"),
        )



def test_same_feature_different_rule_identity_stays_distinct():
    diagnosis = _diagnosis()
    second = deepcopy(
        diagnosis["summary"]["feature_loss_association"][0]
    )
    second["rule_id"] = "rsi-rule-2"
    second["operator"] = "lt"
    second["value"] = 55
    diagnosis["summary"]["feature_loss_association"][0][
        "operator"
    ] = "lt"
    diagnosis["summary"]["feature_loss_association"][0][
        "value"
    ] = 65
    diagnosis["summary"]["feature_loss_association"].append(
        second
    )

    _, _, items = build_failure_diagnosis_items(
        diagnosis=diagnosis,
        candidate=_candidate(),
    )
    rsi_items = [
        item
        for item in items
        if item["subject_key"] == "feature:rsi_14"
    ]

    assert len(rsi_items) == 2
    assert (
        rsi_items[0]["claim_fingerprint"]
        != rsi_items[1]["claim_fingerprint"]
    )
