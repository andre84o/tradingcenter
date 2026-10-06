from copy import deepcopy

import pytest

from app.services.hypothesis_test_plan import (
    TEST_PLAN_POLICY_VERSION,
    TEST_PLAN_VERSION,
)
from app.services.knowledge_bank import canonical_fingerprint
from app.services.parent_strategy_selection import (
    PARENT_SELECTION_POLICY_VERSION,
    PARENT_SELECTION_VERSION,
    ParentStrategySelectionError,
    select_parent_strategy,
)


V1_ID = "11111111-1111-4111-8111-111111111111"
V2_ID = "22222222-2222-4222-8222-222222222222"


def _plan(
    *,
    lineage: str | None = "momentum-day",
    strategy_version: str | None = "momentum-day-v1",
    symbols: list[str] | None = None,
    timeframes: list[str] | None = None,
    regimes: list[str] | None = None,
) -> dict:
    core = {
        "test_plan_version": TEST_PLAN_VERSION,
        "test_plan_policy_version": TEST_PLAN_POLICY_VERSION,
        "hypothesis": {
            "rule_subject_key": "feature:resistance_room",
            "effect_direction": "positive",
            "identity_fingerprint": "a" * 64,
        },
        "mutation_contract": {
            "simultaneous_rule_changes": 1,
            "rule_subject_key": "feature:resistance_room",
            "effect_direction": "positive",
            "rule_knowledge_item_ids": ["knowledge-1"],
            "parameterization_status": "unbound",
            "parameter_binding_required_before_execution": True,
            "parameter_selection_allowed_in_d4": False,
            "exit_logic_must_remain_unchanged": True,
            "risk_guard_mutation_allowed": False,
        },
        "baseline_contract": {
            "binding_stage": "parent_strategy_selection",
            "parent_strategy_required": True,
            "immutable_parent_strategy_version_required": True,
            "immutable_parent_genome_fingerprint_required": True,
            "same_parent_for_baseline_and_variant": True,
            "same_validation_protocol_required": True,
            "same_execution_protocol_required": True,
            "exit_logic_unchanged": True,
            "only_allowed_difference": "feature:resistance_room",
        },
        "historical_test": {
            "design": "paired_purged_walk_forward_v1",
            "mode": "research",
            "scope": {
                "symbols": symbols or ["BTC/USD"],
                "timeframes": timeframes or ["15m"],
                "regimes": regimes or [],
                "lineage": lineage,
                "strategy_version": strategy_version,
            },
            "validation_protocols": [],
            "execution_protocol": {},
            "benchmarks": [
                "bound_parent_strategy",
                "buy_and_hold",
                "sma_trend",
            ],
        },
        "criteria": {"success": {"paired_parent_metrics_required": True}},
        "cost_assumptions": {"ai_provider_calls": 0},
        "provenance": {
            "source_ranking_result_fingerprint": "b" * 64,
            "knowledge_item_ids": ["knowledge-1"],
        },
    }
    return {
        **core,
        "plan_fingerprint": canonical_fingerprint(core),
        "status": "READY_FOR_PARENT_SELECTION",
        "execution_ready": False,
        "execution_preconditions": [
            "bind_immutable_parent_strategy",
            "bind_exact_single_rule_mutation",
        ],
        "next_stage": "parent_strategy_selection",
        "authority": {
            "candidate_creation": False,
            "automatic_test_start": False,
            "historical_test_start": False,
            "paper_mutation": False,
            "risk_guard_mutation": False,
            "promotion": False,
            "live_execution": False,
        },
    }


def _version(
    version_id: str,
    version: str,
    *,
    lineage: str = "momentum-day",
    strategy_type: str = "weighted_signal_v1",
    extra_genome: dict | None = None,
) -> dict:
    genome = {
        "lineage": lineage,
        "strategy_type": strategy_type,
        "timeframe_weights": {
            "5": 0.25,
            "15": 0.50,
            "60": 0.25,
        },
    }
    if extra_genome:
        genome.update(extra_genome)
    return {
        "id": version_id,
        "lineage": lineage,
        "version": version,
        "strategy_type": strategy_type,
        "parent_version_id": None,
        "source_candidate_id": None,
        "source_learning_analysis_run_id": None,
        "config_snapshot": genome,
        "provenance": {
            "source_kind": "pytest",
            "immutable": True,
        },
        "created_at": "2026-10-06T06:00:00+00:00",
    }


def _champion(
    event_id: int,
    strategy_version_id: str,
    *,
    created_at: str,
    action: str = "promoted",
) -> dict:
    return {
        "id": event_id,
        "strategy_version_id": strategy_version_id,
        "action": action,
        "created_at": created_at,
    }


def test_explicit_strategy_version_scope_wins_over_newer_champion() -> None:
    v1 = _version(V1_ID, "momentum-day-v1")
    v2 = _version(V2_ID, "momentum-day-v2")

    result = select_parent_strategy(
        test_plan=_plan(strategy_version="momentum-day-v1"),
        strategy_versions=[v1, v2],
        champion_history=[
            _champion(
                10,
                V2_ID,
                created_at="2026-10-06T07:00:00+00:00",
            )
        ],
    )

    assert result["status"] == "PARENT_BOUND"
    assert result["selection_basis"] == (
        "explicit_strategy_version_scope"
    )
    assert result["parent"]["strategy_version_id"] == V1_ID
    assert result["parent"]["strategy_version"] == "momentum-day-v1"
    assert result["execution_ready"] is False
    assert result["next_stage"] == "immutable_child_candidate"


def test_lineage_fallback_selects_latest_champion_deterministically() -> None:
    v1 = _version(V1_ID, "momentum-day-v1")
    v2 = _version(V2_ID, "momentum-day-v2")

    result = select_parent_strategy(
        test_plan=_plan(strategy_version=None),
        strategy_versions=[v2, v1],
        champion_history=[
            _champion(
                4,
                V2_ID,
                created_at="2026-10-06T07:00:00+00:00",
            ),
            _champion(
                3,
                V1_ID,
                created_at="2026-10-06T06:00:00+00:00",
                action="seeded",
            ),
        ],
    )

    assert result["selection_basis"] == "latest_champion_for_lineage"
    assert result["parent"]["strategy_version_id"] == V2_ID
    assert result["baseline_provenance"]["champion_history_id"] == 4


def test_same_timestamp_champion_events_use_append_only_id_tiebreak() -> None:
    v1 = _version(V1_ID, "momentum-day-v1")
    v2 = _version(V2_ID, "momentum-day-v2")
    timestamp = "2026-10-06T07:00:00+00:00"

    result = select_parent_strategy(
        test_plan=_plan(strategy_version=None),
        strategy_versions=[v1, v2],
        champion_history=[
            _champion(9, V1_ID, created_at=timestamp),
            _champion(10, V2_ID, created_at=timestamp),
        ],
    )

    assert result["parent"]["strategy_version_id"] == V2_ID
    assert result["baseline_provenance"]["champion_history_id"] == 10


def test_parent_genome_and_provenance_are_frozen_and_fingerprinted() -> None:
    version = _version(V1_ID, "momentum-day-v1")
    result = select_parent_strategy(
        test_plan=_plan(),
        strategy_versions=[version],
        champion_history=[],
    )

    parent = result["parent"]
    assert parent["immutable_parent_genome"] == version["config_snapshot"]
    assert parent["parent_genome_fingerprint"] == canonical_fingerprint(
        version["config_snapshot"]
    )
    assert len(parent["strategy_version_row_fingerprint"]) == 64
    assert len(result["parent_binding_fingerprint"]) == 64
    assert result["baseline_provenance"]["source_plan_fingerprint"] == (
        _plan()["plan_fingerprint"]
    )


def test_selection_is_deterministic_and_does_not_mutate_inputs() -> None:
    plan = _plan()
    version = _version(V1_ID, "momentum-day-v1")
    plan_before = deepcopy(plan)
    version_before = deepcopy(version)

    first = select_parent_strategy(
        test_plan=plan,
        strategy_versions=[version],
    )
    second = select_parent_strategy(
        test_plan=plan,
        strategy_versions=[version],
    )

    assert first["parent_binding_fingerprint"] == (
        second["parent_binding_fingerprint"]
    )
    assert plan == plan_before
    assert version == version_before
    assert first["parent_selection_version"] == PARENT_SELECTION_VERSION
    assert first["parent_selection_policy_version"] == (
        PARENT_SELECTION_POLICY_VERSION
    )
    assert not any(first["authority"].values())


def test_tampered_d4_plan_fails_closed() -> None:
    plan = _plan()
    plan["historical_test"]["scope"]["symbols"] = ["ETH/USD"]

    with pytest.raises(
        ParentStrategySelectionError,
        match="fingerprint",
    ):
        select_parent_strategy(
            test_plan=plan,
            strategy_versions=[
                _version(V1_ID, "momentum-day-v1")
            ],
        )


def test_missing_version_and_lineage_scope_fails_closed() -> None:
    with pytest.raises(
        ParentStrategySelectionError,
        match="lineage or strategy-version",
    ):
        select_parent_strategy(
            test_plan=_plan(
                lineage=None,
                strategy_version=None,
            ),
            strategy_versions=[
                _version(V1_ID, "momentum-day-v1")
            ],
        )


def test_lineage_fallback_requires_champion_history() -> None:
    with pytest.raises(
        ParentStrategySelectionError,
        match="Champion history",
    ):
        select_parent_strategy(
            test_plan=_plan(strategy_version=None),
            strategy_versions=[
                _version(V1_ID, "momentum-day-v1")
            ],
            champion_history=[],
        )


def test_explicit_parent_must_be_unambiguous() -> None:
    same_version_other_lineage = _version(
        V2_ID,
        "momentum-day-v1",
        lineage="other-lineage",
    )

    with pytest.raises(
        ParentStrategySelectionError,
        match="exactly one immutable parent",
    ):
        select_parent_strategy(
            test_plan=_plan(
                lineage=None,
                strategy_version="momentum-day-v1",
            ),
            strategy_versions=[
                _version(V1_ID, "momentum-day-v1"),
                same_version_other_lineage,
            ],
        )


def test_duplicate_strategy_version_ids_fail_closed() -> None:
    one = _version(V1_ID, "momentum-day-v1")
    duplicate = _version(V1_ID, "momentum-day-v1")

    with pytest.raises(
        ParentStrategySelectionError,
        match="Duplicate strategy version ids",
    ):
        select_parent_strategy(
            test_plan=_plan(),
            strategy_versions=[one, duplicate],
        )


def test_parent_genome_identity_must_match_strategy_version_row() -> None:
    version = _version(
        V1_ID,
        "momentum-day-v1",
        extra_genome={"lineage": "wrong-lineage"},
    )

    with pytest.raises(
        ParentStrategySelectionError,
        match="genome lineage",
    ):
        select_parent_strategy(
            test_plan=_plan(),
            strategy_versions=[version],
        )


def test_explicit_parent_symbol_scope_must_cover_d4_scope() -> None:
    version = _version(
        V1_ID,
        "momentum-day-v1",
        extra_genome={"symbol_scope": ["ETH/USD"]},
    )

    with pytest.raises(
        ParentStrategySelectionError,
        match="symbol scope",
    ):
        select_parent_strategy(
            test_plan=_plan(symbols=["BTC/USD"]),
            strategy_versions=[version],
        )


def test_explicit_parent_timeframe_scope_must_cover_d4_scope() -> None:
    version = _version(
        V1_ID,
        "momentum-day-v1",
        extra_genome={"timeframe_scope": ["5m", "60m"]},
    )

    with pytest.raises(
        ParentStrategySelectionError,
        match="timeframe scope",
    ):
        select_parent_strategy(
            test_plan=_plan(timeframes=["15m"]),
            strategy_versions=[version],
        )


def test_registered_parent_timeframes_are_recorded_not_used_as_scope() -> None:
    version = _version(
        V1_ID,
        "momentum-day-v1",
        extra_genome={
            "timeframe_weights": {
                "5": 0.5,
                "60": 0.5,
            }
        },
    )

    result = select_parent_strategy(
        test_plan=_plan(timeframes=["15m"]),
        strategy_versions=[version],
    )

    assert result["scope_compatibility"][
        "parent_required_timeframes_minutes"
    ] == [5, 60]
    assert result["scope_compatibility"][
        "parent_declared_timeframes"
    ] == []


def test_unknown_parent_strategy_type_fails_registry_validation() -> None:
    version = _version(
        V1_ID,
        "momentum-day-v1",
        strategy_type="unknown_strategy",
    )

    with pytest.raises(
        ParentStrategySelectionError,
        match="registry-valid",
    ):
        select_parent_strategy(
            test_plan=_plan(),
            strategy_versions=[version],
        )
