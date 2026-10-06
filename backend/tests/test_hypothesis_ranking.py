from copy import deepcopy

from app.services.hypothesis_combination_policy import (
    evaluate_knowledge_combination,
)
from app.services.hypothesis_complexity_budget import (
    evaluate_hypothesis_complexity,
)
from app.services.hypothesis_ranking import (
    RANKING_POLICY_VERSION,
    RANKING_VERSION,
    rank_hypotheses,
)


def _item(
    item_id: str,
    *,
    knowledge_type: str = "FEATURE_OUTCOME_ASSOCIATION",
    subject_key: str = "feature:resistance_room",
    evidence_state: str | None = None,
    evidence_quality: str = "medium",
    effect_direction: str = "positive",
    source_id: str | None = None,
    symbols: list[str] | None = None,
    timeframes: list[str] | None = None,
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
            "strategy:momentum-day:research_rule_spec_v1"
            if is_context
            else subject_key
        ),
        "subject": {
            "kind": "strategy" if is_context else "feature",
        },
        "claim": {"predicate": "pytest"},
        "scope": {
            "symbols": symbols if symbols is not None else ["BTC/USD"],
            "timeframes": (
                timeframes if timeframes is not None else ["15m"]
            ),
            "regimes": [],
            "lineage": "momentum-day",
            "strategy_version": "momentum-day-v1",
        },
        "symbol_scope": (
            symbols if symbols is not None else ["BTC/USD"]
        ),
        "timeframe_scope": (
            timeframes if timeframes is not None else ["15m"]
        ),
        "regime_scope": [],
        "lineage": "momentum-day",
        "strategy_version": "momentum-day-v1",
        "evidence_state": (
            evidence_state
            if evidence_state is not None
            else ("OBSERVED" if is_context else "ASSOCIATION_ONLY")
        ),
        "evidence_type": (
            "historical_validation" if is_context else "association"
        ),
        "effect_direction": effect_direction,
        "evidence_quality": evidence_quality,
        "sample_size": 20,
        "source_kind": (
            "historical_validation"
            if is_context
            else "learning_analysis"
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


def _candidate(
    key: str,
    *,
    subject_key: str,
    quality: str = "medium",
    rule_state: str = "ASSOCIATION_ONLY",
    symbols: list[str] | None = None,
    timeframes: list[str] | None = None,
    same_source: bool = False,
) -> dict:
    first = _item(
        f"{key[:8]}-1111-4111-8111-111111111111",
        subject_key=subject_key,
        evidence_quality=quality,
        evidence_state=rule_state,
        source_id="shared-source" if same_source else None,
        symbols=symbols,
        timeframes=timeframes,
    )
    second = _item(
        f"{key[:8]}-2222-4222-8222-222222222222",
        knowledge_type="STRATEGY_HISTORICAL_VALIDATION",
        evidence_quality=quality,
        source_id="shared-source" if same_source else None,
        symbols=symbols,
        timeframes=timeframes,
    )
    combination = evaluate_knowledge_combination(
        items=[first, second]
    )
    assert combination["eligible"] is True
    complexity = evaluate_hypothesis_complexity(
        combination=combination
    )
    assert complexity["eligible"] is True
    return {
        "candidate_key": key,
        "combination": combination,
        "complexity": complexity,
    }


def test_stronger_evidence_quality_ranks_first() -> None:
    weak = _candidate(
        "aaaaaaaa",
        subject_key="feature:resistance_room",
        quality="weak",
    )
    strong = _candidate(
        "bbbbbbbb",
        subject_key="feature:late_entry",
        quality="strong",
    )

    result = rank_hypotheses(
        candidates=[weak, strong],
        prior_hypotheses=[],
    )

    assert result["ranking_version"] == RANKING_VERSION
    assert result["ranking_policy_version"] == RANKING_POLICY_VERSION
    assert result["rows"][0]["candidate_key"] == "bbbbbbbb"
    assert result["rows"][0]["rank"] == 1
    assert result["next_stage"] == "test_plan_generation"
    assert not any(result["authority"].values())


def test_novel_subject_beats_seen_subject_when_quality_equal() -> None:
    seen = _candidate(
        "aaaaaaaa",
        subject_key="feature:resistance_room",
    )
    novel = _candidate(
        "bbbbbbbb",
        subject_key="feature:late_entry",
    )
    baseline = rank_hypotheses(
        candidates=[seen],
        prior_hypotheses=[],
    )
    seen_identity = baseline["rows"][0][
        "hypothesis_seed"
    ]["hypothesis_identity_fingerprint"]

    result = rank_hypotheses(
        candidates=[seen, novel],
        prior_hypotheses=[
            {
                "hypothesis_identity_fingerprint": seen_identity,
                "rule_subject_key": "feature:resistance_room",
            }
        ],
    )

    assert result["rows"][0]["candidate_key"] == "bbbbbbbb"
    seen_row = next(
        row for row in result["rows"]
        if row["candidate_key"] == "aaaaaaaa"
    )
    assert seen_row["novelty"]["score"] == "0.00000000"


def test_higher_information_gain_breaks_quality_and_novelty_tie() -> None:
    association = _candidate(
        "aaaaaaaa",
        subject_key="feature:resistance_room",
        rule_state="ASSOCIATION_ONLY",
    )
    tested = _candidate(
        "bbbbbbbb",
        subject_key="feature:late_entry",
        rule_state="TESTED_SUPPORTED",
    )

    result = rank_hypotheses(
        candidates=[tested, association],
        prior_hypotheses=[],
    )

    assert result["rows"][0]["candidate_key"] == "aaaaaaaa"
    assert (
        result["rows"][0]["expected_information_gain"]["score"]
        > result["rows"][1]["expected_information_gain"]["score"]
    )


def test_cheaper_scope_breaks_otherwise_equal_tie() -> None:
    low_cost = _candidate(
        "aaaaaaaa",
        subject_key="feature:resistance_room",
        symbols=["BTC/USD"],
        timeframes=["15m"],
    )
    high_cost = _candidate(
        "bbbbbbbb",
        subject_key="feature:late_entry",
        symbols=["BTC/USD", "ETH/USD"],
        timeframes=["5m", "15m", "60m", "240m"],
    )

    result = rank_hypotheses(
        candidates=[high_cost, low_cost],
        prior_hypotheses=[],
    )

    assert result["rows"][0]["candidate_key"] == "aaaaaaaa"
    assert result["rows"][0]["test_cost"]["level"] == "low"
    assert result["rows"][1]["test_cost"]["level"] == "high"


def test_source_diversity_increases_information_gain() -> None:
    diverse = _candidate(
        "aaaaaaaa",
        subject_key="feature:resistance_room",
        same_source=False,
    )
    shared = _candidate(
        "bbbbbbbb",
        subject_key="feature:late_entry",
        same_source=True,
    )

    result = rank_hypotheses(
        candidates=[shared, diverse],
        prior_hypotheses=[],
    )

    assert result["rows"][0]["candidate_key"] == "aaaaaaaa"
    assert (
        result["rows"][0][
            "expected_information_gain"
        ]["source_diversity_score"]
        == "1.00000000"
    )


def test_invalid_d2_candidate_is_not_ranked() -> None:
    candidate = _candidate(
        "aaaaaaaa",
        subject_key="feature:resistance_room",
    )
    candidate["complexity"]["eligible"] = False
    candidate["complexity"]["decision"] = "SPLIT_REQUIRED"

    result = rank_hypotheses(
        candidates=[candidate],
        prior_hypotheses=[],
    )

    assert result["eligible_count"] == 0
    assert result["rows"][0]["rank"] is None
    assert result["next_stage"] == "stop"
    assert {
        block["code"]
        for block in result["rows"][0]["blocks"]
    } >= {
        "D2_COMPLEXITY_NOT_ELIGIBLE",
        "D2_DECISION_NOT_ELIGIBLE",
    }


def test_d1_d2_fingerprint_mismatch_fails_closed() -> None:
    candidate = _candidate(
        "aaaaaaaa",
        subject_key="feature:resistance_room",
    )
    candidate["complexity"][
        "source_combination_fingerprint"
    ] = "x" * 64

    result = rank_hypotheses(
        candidates=[candidate],
        prior_hypotheses=[],
    )

    assert result["eligible_count"] == 0
    assert "D1_D2_FINGERPRINT_MISMATCH" in {
        block["code"]
        for block in result["rows"][0]["blocks"]
    }


def test_ranking_is_input_order_independent() -> None:
    first = _candidate(
        "aaaaaaaa",
        subject_key="feature:resistance_room",
    )
    second = _candidate(
        "bbbbbbbb",
        subject_key="feature:late_entry",
    )

    forward = rank_hypotheses(
        candidates=[first, second],
        prior_hypotheses=[],
    )
    reverse = rank_hypotheses(
        candidates=[second, first],
        prior_hypotheses=[],
    )

    assert [
        row["candidate_key"]
        for row in forward["rows"]
    ] == [
        row["candidate_key"]
        for row in reverse["rows"]
    ]
    assert (
        forward["result_fingerprint"]
        == reverse["result_fingerprint"]
    )


def test_input_is_not_mutated() -> None:
    candidate = _candidate(
        "aaaaaaaa",
        subject_key="feature:resistance_room",
    )
    before = deepcopy(candidate)

    rank_hypotheses(
        candidates=[candidate],
        prior_hypotheses=[],
    )

    assert candidate == before
