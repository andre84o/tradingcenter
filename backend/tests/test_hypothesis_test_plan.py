from copy import deepcopy
from decimal import Decimal

import pytest

from app.config import Settings
from app.services.hypothesis_combination_policy import (
    evaluate_knowledge_combination,
)
from app.services.hypothesis_complexity_budget import (
    evaluate_hypothesis_complexity,
)
from app.services.hypothesis_ranking import rank_hypotheses
from app.services.hypothesis_test_plan import (
    HypothesisTestPlanError,
    TEST_PLAN_POLICY_VERSION,
    TEST_PLAN_VERSION,
    build_hypothesis_test_plan,
)


def _settings() -> Settings:
    return Settings(
        research_validation_start_date="2019-01-01",
        research_validation_end_date="2026-07-01",
        research_walk_forward_train_days=365,
        research_walk_forward_test_days=90,
        research_walk_forward_purge_minutes=1440,
        research_walk_forward_embargo_days=7,
        research_challenger_min_windows=4,
        research_challenger_min_trades=10,
        research_challenger_max_drawdown_pct=Decimal("20"),
        paper_fee_bps=Decimal("40"),
        paper_slippage_bps=Decimal("5"),
    )


def _item(
    item_id: str,
    *,
    knowledge_type: str = "FEATURE_OUTCOME_ASSOCIATION",
    subject_key: str = "feature:resistance_room",
    effect_direction: str = "positive",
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
            "symbols": symbols if symbols is not None else [
                "BTC/USD",
                "ETH/USD",
            ],
            "timeframes": (
                timeframes if timeframes is not None else ["15m"]
            ),
            "regimes": [],
            "lineage": "momentum-day",
            "strategy_version": "momentum-day-v1",
        },
        "symbol_scope": symbols if symbols is not None else [
            "BTC/USD",
            "ETH/USD",
        ],
        "timeframe_scope": (
            timeframes if timeframes is not None else ["15m"]
        ),
        "regime_scope": [],
        "lineage": "momentum-day",
        "strategy_version": "momentum-day-v1",
        "evidence_state": (
            "OBSERVED" if is_context else "ASSOCIATION_ONLY"
        ),
        "evidence_type": (
            "historical_validation" if is_context else "association"
        ),
        "effect_direction": effect_direction,
        "evidence_quality": "medium",
        "sample_size": 20,
        "source_kind": (
            "historical_validation"
            if is_context
            else "learning_analysis"
        ),
        "source_id": f"source-{item_id}",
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


def _ranking(
    *,
    symbols: list[str] | None = None,
    timeframes: list[str] | None = None,
) -> dict:
    signal = _item(
        "11111111-1111-4111-8111-111111111111",
        subject_key="feature:resistance_room",
        symbols=symbols,
        timeframes=timeframes,
    )
    context = _item(
        "22222222-2222-4222-8222-222222222222",
        knowledge_type="STRATEGY_HISTORICAL_VALIDATION",
        symbols=symbols,
        timeframes=timeframes,
    )
    combination = evaluate_knowledge_combination(
        items=[signal, context]
    )
    assert combination["eligible"] is True
    complexity = evaluate_hypothesis_complexity(
        combination=combination
    )
    assert complexity["eligible"] is True
    return rank_hypotheses(
        candidates=[
            {
                "candidate_key": "ranked-hypothesis-1",
                "combination": combination,
                "complexity": complexity,
            }
        ],
        prior_hypotheses=[],
    )


def test_builds_frozen_research_test_contract() -> None:
    plan = build_hypothesis_test_plan(
        ranking=_ranking(),
        settings=_settings(),
    )

    assert plan["test_plan_version"] == TEST_PLAN_VERSION
    assert plan["test_plan_policy_version"] == (
        TEST_PLAN_POLICY_VERSION
    )
    assert plan["status"] == "READY_FOR_PARENT_SELECTION"
    assert plan["execution_ready"] is False
    assert plan["next_stage"] == "parent_strategy_selection"
    assert len(plan["plan_fingerprint"]) == 64

    mutation = plan["mutation_contract"]
    assert mutation["simultaneous_rule_changes"] == 1
    assert mutation["rule_subject_key"] == (
        "feature:resistance_room"
    )
    assert mutation["parameterization_status"] == "unbound"
    assert mutation["parameter_selection_allowed_in_d4"] is False
    assert mutation["exit_logic_must_remain_unchanged"] is True

    baseline = plan["baseline_contract"]
    assert baseline["binding_stage"] == "parent_strategy_selection"
    assert baseline["parent_strategy_required"] is True
    assert baseline[
        "immutable_parent_genome_fingerprint_required"
    ] is True

    historical = plan["historical_test"]
    assert historical["design"] == "paired_purged_walk_forward_v1"
    assert historical["scope"]["symbols"] == [
        "BTC/USD",
        "ETH/USD",
    ]
    assert historical["scope"]["timeframes"] == ["15m"]
    assert historical["benchmarks"] == [
        "bound_parent_strategy",
        "buy_and_hold",
        "sma_trend",
    ]
    assert historical["point_in_time_only"] is True
    assert historical["cost_aware"] is True
    assert len(historical["validation_protocols"]) == 2
    assert all(
        row["train_days"] == 365
        and row["test_days"] == 90
        and row["purge_minutes"] == 1440
        and row["embargo_days"] == 7
        for row in historical["validation_protocols"]
    )


def test_reuses_existing_challenger_gate_thresholds() -> None:
    plan = build_hypothesis_test_plan(
        ranking=_ranking(),
        settings=_settings(),
    )

    success = plan["criteria"]["success"]
    assert success["minimum_windows"]["value"] == 4
    assert success["minimum_trades"]["value"] == 10
    assert success["mean_strategy_return_pct"] == {
        "operator": ">",
        "value": "0",
    }
    assert success["mean_strategy_minus_buy_hold_pct"] == {
        "operator": ">",
        "value": "0",
    }
    assert success["mean_strategy_minus_sma_pct"] == {
        "operator": ">",
        "value": "0",
    }
    assert success["worst_max_drawdown_pct"] == {
        "operator": "<=",
        "value": "20",
    }
    assert (
        plan["criteria"]["failure"]["requires_minimum_sample"]
        is True
    )
    assert "minimum_windows_not_met" in (
        plan["criteria"]["inconclusive"]["rules"]
    )


def test_costs_and_execution_settings_are_frozen_in_identity() -> None:
    first = build_hypothesis_test_plan(
        ranking=_ranking(),
        settings=_settings(),
    )

    changed = _settings()
    changed.paper_fee_bps = Decimal("25")
    second = build_hypothesis_test_plan(
        ranking=_ranking(),
        settings=changed,
    )

    assert first["cost_assumptions"]["fee_bps"] == "40"
    assert second["cost_assumptions"]["fee_bps"] == "25"
    assert first["plan_fingerprint"] != second["plan_fingerprint"]


def test_plan_is_deterministic_for_identical_inputs() -> None:
    ranking = _ranking()
    first = build_hypothesis_test_plan(
        ranking=ranking,
        settings=_settings(),
    )
    second = build_hypothesis_test_plan(
        ranking=ranking,
        settings=_settings(),
    )

    assert first["plan_fingerprint"] == second["plan_fingerprint"]


def test_missing_explicit_symbol_scope_fails_closed() -> None:
    ranking = _ranking(symbols=[])

    with pytest.raises(
        HypothesisTestPlanError,
        match="explicit symbol scope",
    ):
        build_hypothesis_test_plan(
            ranking=ranking,
            settings=_settings(),
        )


def test_missing_explicit_timeframe_scope_fails_closed() -> None:
    ranking = _ranking(timeframes=[])

    with pytest.raises(
        HypothesisTestPlanError,
        match="explicit timeframe scope",
    ):
        build_hypothesis_test_plan(
            ranking=ranking,
            settings=_settings(),
        )


def test_non_rank_one_or_tampered_selection_fails_closed() -> None:
    ranking = _ranking()
    ranking["rows"][0]["rank"] = 2

    with pytest.raises(
        HypothesisTestPlanError,
        match="rank-1",
    ):
        build_hypothesis_test_plan(
            ranking=ranking,
            settings=_settings(),
        )


def test_upstream_provenance_is_frozen_into_plan() -> None:
    ranking = _ranking()
    selected = ranking["rows"][0]

    plan = build_hypothesis_test_plan(
        ranking=ranking,
        settings=_settings(),
    )

    provenance = plan["provenance"]
    assert provenance["source_ranking_result_fingerprint"] == (
        ranking["result_fingerprint"]
    )
    assert provenance["selected_ranking_fingerprint"] == (
        selected["ranking_fingerprint"]
    )
    assert provenance["d1_combination_fingerprint"] == (
        selected["upstream"]["combination_fingerprint"]
    )
    assert provenance["d2_complexity_fingerprint"] == (
        selected["upstream"]["complexity_fingerprint"]
    )


def test_plan_has_no_downstream_authority() -> None:
    plan = build_hypothesis_test_plan(
        ranking=_ranking(),
        settings=_settings(),
    )

    assert not any(plan["authority"].values())
    assert plan["historical_test"]["provider_calls_required"] == 0
    assert plan["cost_assumptions"]["ai_provider_calls"] == 0


def test_input_is_not_mutated() -> None:
    ranking = _ranking()
    before = deepcopy(ranking)

    build_hypothesis_test_plan(
        ranking=ranking,
        settings=_settings(),
    )

    assert ranking == before
