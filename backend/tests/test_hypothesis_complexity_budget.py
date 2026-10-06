from copy import deepcopy

from app.services.hypothesis_combination_policy import (
    evaluate_knowledge_combination,
)
from app.services.hypothesis_complexity_budget import (
    COMPLEXITY_BUDGET_VERSION,
    MAX_SIMULTANEOUS_RULE_CHANGES,
    evaluate_hypothesis_complexity,
)


def _item(
    item_id: str,
    *,
    knowledge_type: str = "FEATURE_OUTCOME_ASSOCIATION",
    subject_key: str | None = None,
    effect_direction: str = "positive",
    source_id: str | None = None,
) -> dict:
    suffix = item_id.replace("-", "")
    is_context = knowledge_type in {
        "STRATEGY_HISTORICAL_VALIDATION",
        "STRATEGY_REGIME_HISTORICAL_VALIDATION",
    }
    return {
        "id": item_id,
        "knowledge_type": knowledge_type,
        "subject_key": (
            subject_key
            or (
                "strategy:momentum-day:research_rule_spec_v1"
                if is_context
                else f"feature:{item_id}"
            )
        ),
        "subject": {
            "kind": "strategy" if is_context else "feature",
        },
        "claim": {"predicate": "pytest"},
        "scope": {
            "symbols": ["BTC/USD"],
            "timeframes": ["15m"],
            "regimes": [],
            "lineage": "momentum-day",
            "strategy_version": "momentum-day-v1",
        },
        "symbol_scope": ["BTC/USD"],
        "timeframe_scope": ["15m"],
        "regime_scope": [],
        "lineage": "momentum-day",
        "strategy_version": "momentum-day-v1",
        "evidence_state": (
            "OBSERVED" if is_context else "ASSOCIATION_ONLY"
        ),
        "evidence_type": (
            "historical_validation" if is_context else "association"
        ),
        "effect_direction": (
            "positive" if is_context else effect_direction
        ),
        "evidence_quality": "medium",
        "sample_size": 20,
        "source_kind": (
            "historical_validation" if is_context else "learning_analysis"
        ),
        "source_id": source_id or f"source-{item_id}",
        "source_fingerprint": (suffix + "a" * 64)[:64],
        "claim_fingerprint": (suffix + "b" * 64)[:64],
        "projector_name": (
            "historical-validation"
            if is_context
            else "learning-analysis"
        ),
        "projector_version": "v1",
        "provenance": {"source": "pytest"},
    }


def _combined(*items: dict) -> dict:
    result = evaluate_knowledge_combination(
        items=list(items)
    )
    assert result["eligible"] is True
    return result


def _block_codes(result: dict) -> set[str]:
    return {row["code"] for row in result["blocks"]}


def test_single_rule_change_advances_to_hypothesis_ranking() -> None:
    signal = _item(
        "11111111-1111-1111-1111-111111111111",
        subject_key="feature:resistance_room",
    )
    context = _item(
        "22222222-2222-2222-2222-222222222222",
        knowledge_type="STRATEGY_HISTORICAL_VALIDATION",
    )

    result = evaluate_hypothesis_complexity(
        combination=_combined(signal, context)
    )

    assert result["complexity_budget_version"] == (
        COMPLEXITY_BUDGET_VERSION
    )
    assert MAX_SIMULTANEOUS_RULE_CHANGES == 1
    assert result["eligible"] is True
    assert result["decision"] == "ELIGIBLE_FOR_HYPOTHESIS_RANKING"
    assert result["budget"] == {
        "policy": "single_rule_change_per_test",
        "max_simultaneous_rule_changes": 1,
        "observed_rule_change_count": 1,
        "context_evidence_count": 1,
        "budget_exceeded": False,
    }
    assert result["rule_change_units"][0]["rule_subject_key"] == (
        "feature:resistance_room"
    )
    assert result["next_stage"] == "hypothesis_ranking"
    assert not any(result["authority"].values())


def test_multiple_evidence_items_for_same_rule_count_once() -> None:
    first = _item(
        "11111111-1111-1111-1111-111111111111",
        subject_key="feature:resistance_room",
        source_id="source-a",
    )
    second = _item(
        "22222222-2222-2222-2222-222222222222",
        knowledge_type="FEATURE_LOSS_ASSOCIATION",
        subject_key="feature:resistance_room",
        source_id="source-b",
    )

    result = evaluate_hypothesis_complexity(
        combination=_combined(first, second)
    )

    assert result["eligible"] is True
    assert result["budget"]["observed_rule_change_count"] == 1
    assert len(result["rule_change_units"][0]["knowledge_item_ids"]) == 2


def test_two_rule_changes_require_deterministic_split() -> None:
    first = _item(
        "11111111-1111-1111-1111-111111111111",
        subject_key="feature:resistance_room",
    )
    second = _item(
        "22222222-2222-2222-2222-222222222222",
        subject_key="feature:late_entry",
        effect_direction="negative",
    )

    result = evaluate_hypothesis_complexity(
        combination=_combined(first, second)
    )

    assert result["eligible"] is False
    assert result["decision"] == "SPLIT_REQUIRED"
    assert result["split_required"] is True
    assert result["budget"]["observed_rule_change_count"] == 2
    assert result["budget"]["budget_exceeded"] is True
    assert "SIMULTANEOUS_RULE_CHANGE_LIMIT_EXCEEDED" in (
        _block_codes(result)
    )
    assert [
        row["rule_subject_key"]
        for row in result["recommended_splits"]
    ] == [
        "feature:late_entry",
        "feature:resistance_room",
    ]
    assert all(
        row["simultaneous_rule_changes"] == 1
        for row in result["recommended_splits"]
    )
    assert result["next_stage"] == "split_single_rule_hypotheses"


def test_context_evidence_does_not_consume_rule_change_budget() -> None:
    signal = _item(
        "11111111-1111-1111-1111-111111111111",
        subject_key="feature:late_entry",
        effect_direction="negative",
    )
    aggregate = _item(
        "22222222-2222-2222-2222-222222222222",
        knowledge_type="STRATEGY_HISTORICAL_VALIDATION",
    )
    regime = _item(
        "33333333-3333-3333-3333-333333333333",
        knowledge_type="STRATEGY_REGIME_HISTORICAL_VALIDATION",
    )

    result = evaluate_hypothesis_complexity(
        combination=_combined(signal, aggregate, regime)
    )

    assert result["eligible"] is True
    assert result["budget"]["observed_rule_change_count"] == 1
    assert result["budget"]["context_evidence_count"] == 2


def test_context_only_combination_is_not_a_testable_rule_hypothesis() -> None:
    aggregate = _item(
        "11111111-1111-1111-1111-111111111111",
        knowledge_type="STRATEGY_HISTORICAL_VALIDATION",
    )
    regime = _item(
        "22222222-2222-2222-2222-222222222222",
        knowledge_type="STRATEGY_REGIME_HISTORICAL_VALIDATION",
    )

    result = evaluate_hypothesis_complexity(
        combination=_combined(aggregate, regime)
    )

    assert result["eligible"] is False
    assert result["decision"] == "BLOCKED"
    assert "NO_RULE_CHANGE_UNIT" in _block_codes(result)
    assert result["next_stage"] == "stop"


def test_blocked_d1_combination_cannot_enter_d2() -> None:
    first = _item(
        "11111111-1111-1111-1111-111111111111",
        subject_key="feature:resistance_room",
    )
    second = _item(
        "22222222-2222-2222-2222-222222222222",
        subject_key="feature:late_entry",
    )
    second["evidence_state"] = "INSUFFICIENT"

    combination = evaluate_knowledge_combination(
        items=[first, second]
    )
    assert combination["eligible"] is False

    result = evaluate_hypothesis_complexity(
        combination=combination
    )

    assert result["eligible"] is False
    assert "UPSTREAM_COMBINATION_NOT_ELIGIBLE" in _block_codes(result)
    assert result["decision"] == "BLOCKED"


def test_upstream_authority_violation_fails_closed() -> None:
    first = _item(
        "11111111-1111-1111-1111-111111111111",
        subject_key="feature:resistance_room",
    )
    second = _item(
        "22222222-2222-2222-2222-222222222222",
        knowledge_type="STRATEGY_HISTORICAL_VALIDATION",
    )
    combination = _combined(first, second)
    combination["authority"]["paper_mutation"] = True

    result = evaluate_hypothesis_complexity(
        combination=combination
    )

    assert "UPSTREAM_AUTHORITY_VIOLATION" in _block_codes(result)
    assert result["eligible"] is False


def test_complexity_fingerprint_is_order_independent() -> None:
    first = _item(
        "11111111-1111-1111-1111-111111111111",
        subject_key="feature:resistance_room",
        source_id="source-a",
    )
    second = _item(
        "22222222-2222-2222-2222-222222222222",
        knowledge_type="FEATURE_LOSS_ASSOCIATION",
        subject_key="feature:resistance_room",
        source_id="source-b",
    )

    forward = evaluate_hypothesis_complexity(
        combination=_combined(first, second)
    )
    reverse = evaluate_hypothesis_complexity(
        combination=_combined(second, first)
    )

    assert (
        forward["complexity_fingerprint"]
        == reverse["complexity_fingerprint"]
    )


def test_input_is_not_mutated() -> None:
    first = _item(
        "11111111-1111-1111-1111-111111111111",
        subject_key="feature:resistance_room",
    )
    second = _item(
        "22222222-2222-2222-2222-222222222222",
        knowledge_type="STRATEGY_HISTORICAL_VALIDATION",
    )
    combination = _combined(first, second)
    before = deepcopy(combination)

    evaluate_hypothesis_complexity(
        combination=combination
    )

    assert combination == before
