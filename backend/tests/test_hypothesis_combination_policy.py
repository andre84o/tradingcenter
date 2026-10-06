from copy import deepcopy

from app.services.hypothesis_combination_policy import (
    COMBINATION_POLICY_VERSION,
    evaluate_knowledge_combination,
)


def _item(
    item_id: str,
    *,
    knowledge_type: str = "FEATURE_OUTCOME_ASSOCIATION",
    subject_key: str | None = None,
    evidence_state: str = "ASSOCIATION_ONLY",
    evidence_quality: str = "medium",
    effect_direction: str = "positive",
    symbols: list[str] | None = None,
    timeframes: list[str] | None = None,
    regimes: list[str] | None = None,
    lineage: str | None = "momentum-day",
    strategy_version: str | None = "momentum-day-v1",
    source_id: str | None = None,
    claim_fingerprint: str | None = None,
) -> dict:
    suffix = item_id.replace("-", "")
    return {
        "id": item_id,
        "knowledge_type": knowledge_type,
        "subject_key": subject_key or f"feature:{item_id}",
        "subject": {"kind": "feature"},
        "claim": {"predicate": "outcome_association"},
        "scope": {
            "symbols": symbols if symbols is not None else ["BTC/USD"],
            "timeframes": (
                timeframes if timeframes is not None else ["15m"]
            ),
            "regimes": regimes if regimes is not None else [],
            "lineage": lineage,
            "strategy_version": strategy_version,
        },
        "symbol_scope": symbols if symbols is not None else ["BTC/USD"],
        "timeframe_scope": (
            timeframes if timeframes is not None else ["15m"]
        ),
        "regime_scope": regimes if regimes is not None else [],
        "lineage": lineage,
        "strategy_version": strategy_version,
        "evidence_state": evidence_state,
        "evidence_type": "association",
        "effect_direction": effect_direction,
        "evidence_quality": evidence_quality,
        "sample_size": 20,
        "source_kind": "learning_analysis",
        "source_id": source_id or f"source-{item_id}",
        "source_fingerprint": (suffix + "a" * 64)[:64],
        "claim_fingerprint": (
            claim_fingerprint or (suffix + "b" * 64)[:64]
        ),
        "projector_name": "learning-analysis",
        "projector_version": "v1.1",
        "provenance": {"source": "pytest"},
    }


def _block_codes(result: dict) -> set[str]:
    return {row["code"] for row in result["blocks"]}


def test_compatible_items_advance_to_complexity_budget() -> None:
    first = _item(
        "11111111-1111-1111-1111-111111111111",
        symbols=["BTC/USD", "ETH/USD"],
        timeframes=["15m", "60m"],
    )
    second = _item(
        "22222222-2222-2222-2222-222222222222",
        knowledge_type="FEATURE_LOSS_ASSOCIATION",
        effect_direction="negative",
        symbols=["ETH/USD"],
        timeframes=["60m"],
    )

    result = evaluate_knowledge_combination(
        items=[first, second]
    )

    assert result["policy_version"] == COMBINATION_POLICY_VERSION
    assert result["eligible"] is True
    assert result["decision"] == "ELIGIBLE_FOR_COMPLEXITY_BUDGET"
    assert result["combined_scope"]["symbols"] == ["ETH/USD"]
    assert result["combined_scope"]["timeframes"] == ["60m"]
    assert result["combined_scope"]["lineage"] == "momentum-day"
    assert result["blocks"] == []
    assert result["next_stage"] == "complexity_budget"
    assert result["authority"] == {
        "candidate_creation": False,
        "automatic_test_start": False,
        "paper_mutation": False,
        "promotion": False,
        "live_execution": False,
    }


def test_policy_is_order_independent() -> None:
    first = _item("11111111-1111-1111-1111-111111111111")
    second = _item(
        "22222222-2222-2222-2222-222222222222",
        knowledge_type="FEATURE_LOSS_ASSOCIATION",
        effect_direction="negative",
    )

    forward = evaluate_knowledge_combination(
        items=[first, second]
    )
    reverse = evaluate_knowledge_combination(
        items=[second, first]
    )

    assert (
        forward["combination_fingerprint"]
        == reverse["combination_fingerprint"]
    )
    assert forward["knowledge_item_ids"] == reverse[
        "knowledge_item_ids"
    ]


def test_insufficient_or_unsupported_evidence_fails_closed() -> None:
    insufficient = _item(
        "11111111-1111-1111-1111-111111111111",
        evidence_state="INSUFFICIENT",
    )
    unsupported = _item(
        "22222222-2222-2222-2222-222222222222",
        evidence_state="TESTED_NOT_SUPPORTED",
    )

    result = evaluate_knowledge_combination(
        items=[insufficient, unsupported]
    )

    assert result["eligible"] is False
    assert "EVIDENCE_STATE_NOT_ELIGIBLE" in _block_codes(result)


def test_unknown_quality_fails_closed() -> None:
    first = _item(
        "11111111-1111-1111-1111-111111111111",
        evidence_quality="unknown",
    )
    second = _item(
        "22222222-2222-2222-2222-222222222222",
    )

    result = evaluate_knowledge_combination(
        items=[first, second]
    )

    assert "EVIDENCE_QUALITY_NOT_ELIGIBLE" in _block_codes(result)


def test_non_actionable_rule_signal_direction_is_blocked() -> None:
    first = _item(
        "11111111-1111-1111-1111-111111111111",
        effect_direction="unknown",
    )
    second = _item(
        "22222222-2222-2222-2222-222222222222",
    )

    result = evaluate_knowledge_combination(
        items=[first, second]
    )

    assert (
        "RULE_SIGNAL_DIRECTION_NOT_ACTIONABLE"
        in _block_codes(result)
    )


def test_opposing_effects_for_same_subject_are_blocked() -> None:
    first = _item(
        "11111111-1111-1111-1111-111111111111",
        subject_key="feature:resistance_room",
        effect_direction="positive",
    )
    second = _item(
        "22222222-2222-2222-2222-222222222222",
        subject_key="feature:resistance_room",
        effect_direction="negative",
    )

    result = evaluate_knowledge_combination(
        items=[first, second]
    )

    assert "SUBJECT_DIRECTION_CONFLICT" in _block_codes(result)


def test_disjoint_explicit_scope_is_blocked() -> None:
    first = _item(
        "11111111-1111-1111-1111-111111111111",
        symbols=["BTC/USD"],
    )
    second = _item(
        "22222222-2222-2222-2222-222222222222",
        symbols=["ETH/USD"],
    )

    result = evaluate_knowledge_combination(
        items=[first, second]
    )

    assert "SYMBOL_SCOPE_CONFLICT" in _block_codes(result)
    assert result["combined_scope"]["symbols"] == []


def test_unscoped_item_can_inherit_explicit_scope() -> None:
    first = _item(
        "11111111-1111-1111-1111-111111111111",
        symbols=[],
        timeframes=[],
        lineage=None,
        strategy_version=None,
    )
    second = _item(
        "22222222-2222-2222-2222-222222222222",
        symbols=["ETH/USD"],
        timeframes=["60m"],
    )

    result = evaluate_knowledge_combination(
        items=[first, second]
    )

    assert result["eligible"] is True
    assert result["combined_scope"]["symbols"] == ["ETH/USD"]
    assert result["combined_scope"]["timeframes"] == ["60m"]


def test_explicit_lineage_conflict_is_blocked() -> None:
    first = _item(
        "11111111-1111-1111-1111-111111111111",
        lineage="momentum-day",
    )
    second = _item(
        "22222222-2222-2222-2222-222222222222",
        lineage="macro-swing",
    )

    result = evaluate_knowledge_combination(
        items=[first, second]
    )

    assert "LINEAGE_SCOPE_CONFLICT" in _block_codes(result)


def test_explicit_contradiction_relation_is_blocked() -> None:
    first = _item("11111111-1111-1111-1111-111111111111")
    second = _item("22222222-2222-2222-2222-222222222222")

    result = evaluate_knowledge_combination(
        items=[first, second],
        relations=[
            {
                "source_knowledge_id": first["id"],
                "target_knowledge_id": second["id"],
                "relation_type": "CONTRADICTS",
            }
        ],
    )

    assert "EXPLICIT_CONTRADICTION" in _block_codes(result)


def test_superseded_item_is_blocked_even_if_replacement_not_selected() -> None:
    first = _item("11111111-1111-1111-1111-111111111111")
    second = _item("22222222-2222-2222-2222-222222222222")

    result = evaluate_knowledge_combination(
        items=[first, second],
        relations=[
            {
                "source_knowledge_id": (
                    "33333333-3333-3333-3333-333333333333"
                ),
                "target_knowledge_id": first["id"],
                "relation_type": "SUPERSEDES",
            }
        ],
    )

    assert "SUPERSEDED_KNOWLEDGE_SELECTED" in _block_codes(result)


def test_duplicate_claim_is_not_treated_as_independent_evidence() -> None:
    fingerprint = "c" * 64
    first = _item(
        "11111111-1111-1111-1111-111111111111",
        claim_fingerprint=fingerprint,
    )
    second = _item(
        "22222222-2222-2222-2222-222222222222",
        claim_fingerprint=fingerprint,
    )

    result = evaluate_knowledge_combination(
        items=[first, second]
    )

    assert "DUPLICATE_CLAIM" in _block_codes(result)


def test_association_only_is_allowed_but_never_grants_authority() -> None:
    first = _item("11111111-1111-1111-1111-111111111111")
    second = _item(
        "22222222-2222-2222-2222-222222222222",
        source_id=first["source_id"],
    )

    result = evaluate_knowledge_combination(
        items=[first, second]
    )

    assert result["eligible"] is True
    assert any(
        "does not establish causality" in warning
        for warning in result["warnings"]
    )
    assert any(
        "source independence is not implied" in warning
        for warning in result["warnings"]
    )
    assert not any(result["authority"].values())


def test_input_is_not_mutated() -> None:
    first = _item("11111111-1111-1111-1111-111111111111")
    second = _item("22222222-2222-2222-2222-222222222222")
    before = deepcopy([first, second])

    evaluate_knowledge_combination(items=[first, second])

    assert [first, second] == before


def test_supported_counterfactual_rule_evidence_is_combinable() -> None:
    counterfactual = _item(
        "aaaaaaaa-aaaa-4aaa-8aaa-aaaaaaaaaaaa",
        knowledge_type="COUNTERFACTUAL_RULE_SYMBOL_RESULT",
        subject_key=(
            "counterfactual_rule:resistance_room_gate:"
            "threshold_pct:0.1"
        ),
        evidence_state="TESTED_SUPPORTED",
        evidence_quality="medium",
        effect_direction="positive",
        source_id="counterfactual-source",
    )
    context = _item(
        "bbbbbbbb-bbbb-4bbb-8bbb-bbbbbbbbbbbb",
        knowledge_type="STRATEGY_HISTORICAL_VALIDATION",
        subject_key="strategy:momentum-day:weighted_signal_v1",
        evidence_state="TESTED_SUPPORTED",
        evidence_quality="medium",
        effect_direction="positive",
        source_id="validation-source",
    )

    result = evaluate_knowledge_combination(
        items=[counterfactual, context]
    )

    assert result["eligible"] is True
    assert result["decision"] == "ELIGIBLE_FOR_COMPLEXITY_BUDGET"
    assert result["blocks"] == []
