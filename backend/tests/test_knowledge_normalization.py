from __future__ import annotations

from copy import deepcopy

import pytest

from app.services.knowledge_normalization import (
    NORMALIZATION_VERSION,
    SUPPORTED_KNOWLEDGE_TYPES,
    KnowledgeNormalizationError,
    build_normalization_report,
    normalize_knowledge_item,
)


def _base_item(
    *,
    knowledge_type: str,
    subject: dict,
    claim: dict,
    lineage: str | None = "momentum-day",
    strategy_version: str | None = "v1",
    symbols: list[str] | None = None,
    timeframes: list[str] | None = None,
    regimes: list[str] | None = None,
    evidence_type: str = "observation",
    evidence_state: str = "OBSERVED",
    effect_direction: str = "positive",
) -> dict:
    symbols = symbols if symbols is not None else ["BTC/USD"]
    timeframes = (
        timeframes if timeframes is not None else ["15m"]
    )
    regimes = regimes if regimes is not None else []
    scope = {
        "symbols": symbols,
        "timeframes": timeframes,
        "regimes": regimes,
        "lineage": lineage,
        "strategy_version": strategy_version,
    }
    return {
        "id": f"id-{knowledge_type.lower()}",
        "knowledge_type": knowledge_type,
        "subject_key": f"subject:{knowledge_type.lower()}",
        "subject": subject,
        "claim": claim,
        "scope": scope,
        "symbol_scope": symbols,
        "timeframe_scope": timeframes,
        "regime_scope": regimes,
        "lineage": lineage,
        "strategy_version": strategy_version,
        "strategy_version_id": None,
        "evidence_state": evidence_state,
        "evidence_type": evidence_type,
        "effect_direction": effect_direction,
        "evidence_quality": "medium",
        "sample_size": 20,
        "metrics": {},
        "source_kind": "pytest",
        "source_id": f"source-{knowledge_type}",
        "source_fingerprint": "a" * 64,
        "claim_fingerprint": "b" * 64,
        "projector_name": "pytest-projector",
        "projector_version": "v1",
        "provenance": {},
    }


def _items_by_type() -> dict[str, dict]:
    return {
        "FEATURE_OUTCOME_ASSOCIATION": _base_item(
            knowledge_type="FEATURE_OUTCOME_ASSOCIATION",
            subject={
                "kind": "feature",
                "feature_key": "support_15m_distance_pct",
                "dimension": "entry",
            },
            claim={
                "predicate": "outcome_association",
                "direction": "higher_in_wins",
            },
            evidence_type="association",
            evidence_state="ASSOCIATION_ONLY",
        ),
        "FEATURE_LOSS_ASSOCIATION": _base_item(
            knowledge_type="FEATURE_LOSS_ASSOCIATION",
            subject={
                "kind": "feature",
                "feature_key": "resistance_room_15m_pct",
                "dimension": "entry",
            },
            claim={
                "predicate": "feature_loss_association",
                "direction": "higher_value_associated_with_win",
                "operator": ">=",
                "value": "0.10",
            },
            evidence_type="association",
            evidence_state="ASSOCIATION_ONLY",
        ),
        "CANDIDATE_FAILURE_DIAGNOSIS": _base_item(
            knowledge_type="CANDIDATE_FAILURE_DIAGNOSIS",
            subject={
                "kind": "strategy_candidate",
                "candidate_id": "candidate-1",
                "lineage": "momentum-day",
                "strategy_type": "weighted_signal_v1",
            },
            claim={
                "predicate": "candidate_failure_diagnosis",
            },
            effect_direction="negative",
        ),
        "ENTRY_FAILURE_FAMILY_OBSERVATION": _base_item(
            knowledge_type="ENTRY_FAILURE_FAMILY_OBSERVATION",
            subject={
                "kind": "entry_failure_family",
                "family": "POOR_RESISTANCE_ROOM",
            },
            claim={
                "predicate": "entry_failure_family_incidence",
            },
            effect_direction="negative",
        ),
        "ENTRY_FAILURE_CLASSIFICATION_OBSERVATION": _base_item(
            knowledge_type=(
                "ENTRY_FAILURE_CLASSIFICATION_OBSERVATION"
            ),
            subject={
                "kind": "entry_failure_classification",
                "classification": "LATE_ENTRY",
            },
            claim={
                "predicate": (
                    "primary_entry_failure_classification"
                ),
            },
            effect_direction="negative",
        ),
        "STRATEGY_HISTORICAL_VALIDATION": _base_item(
            knowledge_type="STRATEGY_HISTORICAL_VALIDATION",
            subject={
                "kind": "strategy",
                "lineage": "momentum-day",
                "strategy_type": "weighted_signal_v1",
            },
            claim={
                "predicate": "historical_validation_performance",
                "scope_kind": "aggregate",
            },
            evidence_type="historical_validation",
        ),
        "STRATEGY_REGIME_HISTORICAL_VALIDATION": _base_item(
            knowledge_type=(
                "STRATEGY_REGIME_HISTORICAL_VALIDATION"
            ),
            subject={
                "kind": "strategy",
                "lineage": "momentum-day",
                "strategy_type": "weighted_signal_v1",
            },
            claim={
                "predicate": "historical_regime_performance",
                "scope_kind": "regime",
            },
            regimes=["trend:trend_up"],
            evidence_type="historical_validation",
        ),
        "STRATEGY_FAMILY_VERDICT": dict(
            _base_item(
                knowledge_type="STRATEGY_FAMILY_VERDICT",
                subject={
                    "kind": "strategy_family",
                    "strategy_family": "mean_reversion",
                    "verdict_code": "MEAN_REVERSION_NO_EDGE",
                },
                claim={
                    "predicate": "strategy_family_has_edge_after_costs",
                    "supported": False,
                },
                lineage=None,
                strategy_version=None,
                evidence_type="historical_validation",
                evidence_state="TESTED_NOT_SUPPORTED",
                effect_direction="negative",
            ),
            subject_key="strategy_family:mean_reversion",
        ),
        "COUNTERFACTUAL_RULE_DECISION": _base_item(
            knowledge_type="COUNTERFACTUAL_RULE_DECISION",
            subject={
                "kind": "counterfactual_rule",
                "rule_family": "resistance_room_gate",
                "threshold_pct": "0.10000000",
            },
            claim={
                "predicate": "counterfactual_rule_benefit",
                "scope_kind": "global",
            },
            evidence_type="counterfactual",
            evidence_state="TESTED_SUPPORTED",
        ),
        "COUNTERFACTUAL_RULE_SYMBOL_RESULT": _base_item(
            knowledge_type="COUNTERFACTUAL_RULE_SYMBOL_RESULT",
            subject={
                "kind": "counterfactual_rule",
                "rule_family": "resistance_room_gate",
                "threshold_pct": "0.10000000",
            },
            claim={
                "predicate": "counterfactual_rule_benefit",
                "scope_kind": "symbol",
            },
            evidence_type="counterfactual",
            evidence_state="TESTED_NOT_SUPPORTED",
            effect_direction="negative",
        ),
        "PAPER_TRADE_FORWARD_SUMMARY": _base_item(
            knowledge_type="PAPER_TRADE_FORWARD_SUMMARY",
            subject={
                "kind": "paper_strategy_lineage",
                "lineage": "momentum-day",
                "symbol": "BTC/USD",
            },
            claim={
                "predicate": "paper_trade_forward_performance",
                "scope_kind": "aggregate",
                "descriptive_only": True,
            },
            evidence_type="paper_forward",
        ),
        "PAPER_TRADE_REGIME_FORWARD_SUMMARY": _base_item(
            knowledge_type=(
                "PAPER_TRADE_REGIME_FORWARD_SUMMARY"
            ),
            subject={
                "kind": "paper_strategy_lineage",
                "lineage": "momentum-day",
                "symbol": "BTC/USD",
            },
            claim={
                "predicate": (
                    "paper_trade_regime_forward_performance"
                ),
                "scope_kind": "regime",
                "descriptive_only": True,
            },
            regimes=["trend:trend_up"],
            evidence_type="paper_forward",
        ),
        "PAPER_SHADOW_FORWARD_RESULT": _base_item(
            knowledge_type="PAPER_SHADOW_FORWARD_RESULT",
            subject={
                "kind": "paper_shadow_comparison",
                "challenger_strategy_version_id": "challenger-v1",
                "champion_strategy_version_id": "champion-v1",
            },
            claim={
                "predicate": "shadow_forward_signal_quality",
                "scope_kind": "champion_vs_challenger",
                "descriptive_only": True,
            },
            evidence_type="shadow_forward",
        ),
    }


def test_all_current_knowledge_types_have_normalization_contract():
    items = _items_by_type()

    assert set(items) == set(SUPPORTED_KNOWLEDGE_TYPES)

    for knowledge_type, item in items.items():
        normalized = normalize_knowledge_item(item)
        assert normalized["normalization_version"] == (
            NORMALIZATION_VERSION
        )
        assert normalized["knowledge_type"] == knowledge_type
        assert normalized["concept_key"]
        assert len(normalized["concept_fingerprint"]) == 64
        assert len(normalized["semantic_fingerprint"]) == 64
        assert len(normalized["normalization_fingerprint"]) == 64
        assert normalized["symbols"] == ["BTC/USD"]
        assert normalized["timeframes"] == ["15m"]
        assert normalized["evidence"]["sample_size"] == 20
        assert normalized["provenance"]["source_id"]


def test_strategy_family_verdict_preserves_family_identity():
    item = _items_by_type()["STRATEGY_FAMILY_VERDICT"]
    normalized = normalize_knowledge_item(item)

    assert normalized["semantic_family"] == "strategy"
    assert normalized["dimension"] == "strategy"
    assert normalized["concept_key"] == "strategy_family:mean_reversion"
    assert normalized["lineage"] is None
    assert normalized["evidence"]["state"] == "TESTED_NOT_SUPPORTED"
    assert normalized["evidence"]["type"] == "historical_validation"


def test_strategy_family_verdict_rejects_mismatched_subject_key():
    item = _items_by_type()["STRATEGY_FAMILY_VERDICT"]
    item["subject_key"] = "strategy_family:unrelated"
    with pytest.raises(KnowledgeNormalizationError, match="subject_key disagrees"):
        normalize_knowledge_item(item)


def test_feature_normalization_preserves_rule_semantics():
    item = _items_by_type()["FEATURE_LOSS_ASSOCIATION"]
    normalized = normalize_knowledge_item(item)

    assert normalized["semantic_family"] == "feature"
    assert normalized["concept_key"] == (
        "feature:resistance_room_15m_pct"
    )
    assert normalized["feature"] == "resistance_room_15m_pct"
    assert normalized["dimension"] == "entry"
    assert normalized["direction"] == (
        "higher_value_associated_with_win"
    )
    assert normalized["operator"] == ">="
    assert normalized["rule_value"] == "0.10"
    assert normalized["evidence"]["causal_level"] == (
        "association_only"
    )


def test_counterfactual_normalization_preserves_threshold():
    item = _items_by_type()["COUNTERFACTUAL_RULE_DECISION"]
    normalized = normalize_knowledge_item(item)

    assert normalized["semantic_family"] == "rule"
    assert normalized["concept_key"] == (
        "rule:resistance_room_gate"
    )
    assert normalized["rule_family"] == "resistance_room_gate"
    assert normalized["threshold"] == "0.10000000"
    assert normalized["dimension"] == "entry"
    assert normalized["evidence"]["causal_level"] == (
        "counterfactual"
    )


def test_historical_and_paper_share_strategy_concept_key():
    items = _items_by_type()
    historical = normalize_knowledge_item(
        items["STRATEGY_HISTORICAL_VALIDATION"]
    )
    paper = normalize_knowledge_item(
        items["PAPER_TRADE_FORWARD_SUMMARY"]
    )

    assert historical["concept_key"] == "strategy:momentum-day"
    assert paper["concept_key"] == "strategy:momentum-day"
    assert historical["dimension"] == "strategy"
    assert paper["dimension"] == "strategy"
    assert historical["evidence"]["type"] == (
        "historical_validation"
    )
    assert paper["evidence"]["type"] == "paper_forward"


def test_timeframe_aliases_are_canonicalized_before_scope_check():
    item = _items_by_type()["FEATURE_OUTCOME_ASSOCIATION"]
    item["scope"]["timeframes"] = ["1h"]
    item["timeframe_scope"] = ["60m"]

    normalized = normalize_knowledge_item(item)

    assert normalized["timeframes"] == ["60m"]


def test_scope_mismatch_fails_closed():
    item = _items_by_type()["FEATURE_OUTCOME_ASSOCIATION"]
    item["scope"]["symbols"] = ["ETH/USD"]

    with pytest.raises(
        KnowledgeNormalizationError,
        match="symbol_scope disagrees",
    ):
        normalize_knowledge_item(item)


def test_unknown_knowledge_type_fails_closed():
    item = deepcopy(
        _items_by_type()["FEATURE_OUTCOME_ASSOCIATION"]
    )
    item["knowledge_type"] = "FUTURE_UNKNOWN_TYPE"

    with pytest.raises(
        KnowledgeNormalizationError,
        match="unsupported knowledge_type",
    ):
        normalize_knowledge_item(item)


def test_report_exposes_blocked_items_without_mutating_sources():
    items = list(_items_by_type().values())
    invalid = deepcopy(items[0])
    invalid["id"] = "bad-item"
    invalid["knowledge_type"] = "FUTURE_UNKNOWN_TYPE"

    report = build_normalization_report(
        [*items, invalid]
    )

    assert report["input_count"] == len(items) + 1
    assert report["normalized_count"] == len(items)
    assert report["blocked_count"] == 1
    assert report["all_current_items_normalizable"] is False
    assert report["blocked"][0]["knowledge_item_id"] == "bad-item"
    assert report["authority"] == {
        "candidate_creation": False,
        "paper": False,
        "promotion": False,
        "live": False,
    }
