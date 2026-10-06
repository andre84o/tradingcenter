import asyncio
import os
from decimal import Decimal
from uuid import uuid4

import pytest

from app.domain.models import TradeAction
from app.services.agent_strategy import AgentSignal, evaluate_agent_signal
from app.services.challenger_repository import (
    PostgresChallengerRepository,
)
from app.services.paper_activation import (
    ACTIVE,
    DRAINING,
    PENDING,
    REVOKED,
    SUSPENDED,
    ACTIVATION_STATE_MACHINE_VERSION,
    PaperActivationError,
    PostgresPaperActivationRepository,
    activation_authority,
    paper_action_authorized,
    paper_runtime_compatibility,
    validate_activation_transition,
)
from app.services.promotion_gate import PostgresPromotionGateRepository
from app.workers.colony import _apply_champion_activation_gate


DATABASE_URL = os.getenv("TEST_DATABASE_URL")


def _research_genome() -> dict:
    return {
        "lineage": "ci-activation-rule",
        "strategy_type": "research_rule_spec_v1",
        "research_only": True,
        "trading_style": "day",
        "rule_spec": {
            "direction": "long",
            "required_features": [],
            "entry_rules": [
                {
                    "timeframe_minutes": 1,
                    "feature": "close_price",
                    "operator": "gt",
                    "value": 100,
                }
            ],
            "exit_rules": [],
        },
    }


def _intelligence_run() -> dict:
    return {
        "quant_context": {
            "BTC/USD": {
                "1": {
                    "close_price": "110",
                    "score": "0.2",
                }
            }
        },
        "outputs": [],
        "final_decisions": {
            "decision_engine": "python_agent_strategy_v2",
        },
    }


def _passing_metrics() -> tuple[dict, dict, dict]:
    champion = {
        "observation_count": 192,
        "actionable_signals": 40,
        "mean_action_quality_pct": "0.20",
        "positive_action_rate_pct": "52",
    }
    challenger = {
        "observation_count": 192,
        "actionable_signals": 44,
        "mean_action_quality_pct": "0.35",
        "positive_action_rate_pct": "58",
    }
    comparison = {
        "observation_count": 192,
        "mean_action_quality_delta_pct": "0.15",
        "positive_action_rate_delta_pct": "6",
    }
    return champion, challenger, comparison


def test_activation_state_machine_v1_allows_only_frozen_transitions() -> None:
    for from_status, to_status in (
        (PENDING, ACTIVE),
        (ACTIVE, DRAINING),
        (ACTIVE, SUSPENDED),
        (ACTIVE, REVOKED),
        (SUSPENDED, ACTIVE),
        (SUSPENDED, REVOKED),
        (DRAINING, REVOKED),
    ):
        validate_activation_transition(
            from_status=from_status,
            to_status=to_status,
        )

    for from_status, to_status in (
        (PENDING, DRAINING),
        (PENDING, REVOKED),
        (DRAINING, ACTIVE),
        (REVOKED, ACTIVE),
    ):
        with pytest.raises(PaperActivationError):
            validate_activation_transition(
                from_status=from_status,
                to_status=to_status,
            )


def test_activation_authority_is_entry_only_when_active() -> None:
    assert activation_authority(ACTIVE).allow_new_entries is True
    assert activation_authority(DRAINING).allow_new_entries is False
    assert activation_authority(SUSPENDED).allow_new_entries is False
    assert activation_authority(PENDING).allow_new_entries is False
    assert activation_authority(REVOKED).allow_new_entries is False

    assert paper_action_authorized(
        status=DRAINING,
        action=TradeAction.BUY,
    )[0] is False
    assert paper_action_authorized(
        status=DRAINING,
        action=TradeAction.SELL,
    )[0] is True


def test_strategy_snapshot_identity_must_match_registry_type() -> None:
    genome = _research_genome()
    genome["strategy_type"] = "weighted_signal_v1"

    compatible, reasons = paper_runtime_compatibility(
        genome=genome,
        strategy_type="research_rule_spec_v1",
    )

    assert compatible is False
    assert "strategy_type_snapshot_mismatch" in reasons


def test_source_grounded_history_strategy_is_paper_runtime_compatible() -> None:
    genome = _research_genome()
    genome["rule_spec"]["entry_rules"] = [
        {
            "timeframe_minutes": 15,
            "feature": "sweep_reclaim",
            "operator": "eq",
            "value": True,
        }
    ]
    genome["rule_spec"]["feature_adapters"] = {
        "sweep_reclaim": {
            "feature_key": "sweep_reclaim",
            "mode": "stateful_sequence",
            "value_type": "boolean",
            "history_spec": {
                "lookback_bars": 6,
                "parameter_provenance": {
                    "source": "source_evidence",
                    "segment_indexes": [0],
                },
                "sequence": [
                    {
                        "condition": {
                            "op": "lt",
                            "args": [
                                {"field": "candle_low"},
                                {
                                    "rolling": {
                                        "op": "min",
                                        "field": "candle_low",
                                        "lookback": 3,
                                        "offset": 1,
                                    }
                                },
                            ],
                        },
                    },
                    {
                        "condition": {
                            "op": "gt",
                            "args": [
                                {"field": "candle_close"},
                                {"lag": {"field": "candle_close", "bars": 1}},
                            ],
                        },
                    },
                ],
            },
        }
    }

    compatible, reasons = paper_runtime_compatibility(
        genome=genome,
        strategy_type="research_rule_spec_v1",
    )

    assert compatible is True
    assert reasons == []


def test_unsafe_history_strategy_is_not_paper_runtime_compatible() -> None:
    genome = _research_genome()
    genome["rule_spec"]["entry_rules"] = [
        {
            "timeframe_minutes": 15,
            "feature": "unsafe_history",
            "operator": "eq",
            "value": True,
        }
    ]
    genome["rule_spec"]["feature_adapters"] = {
        "unsafe_history": {
            "feature_key": "unsafe_history",
            "mode": "pattern_geometry",
            "value_type": "boolean",
            "history_spec": {
                "lookback_bars": 3,
                "parameter_provenance": {
                    "source": "model_default",
                    "segment_indexes": [0],
                },
                "expression": {
                    "op": "gt",
                    "args": [
                        {"field": "candle_close"},
                        {"lag": {"field": "candle_close", "bars": 1}},
                    ],
                },
            },
        }
    }

    compatible, reasons = paper_runtime_compatibility(
        genome=genome,
        strategy_type="research_rule_spec_v1",
    )

    assert compatible is False
    assert reasons == ["invalid_history_requirement"]


def test_unresolved_research_features_are_not_runtime_compatible() -> None:
    genome = _research_genome()
    genome["rule_spec"]["required_features"] = ["liquidity_sweep"]

    compatible, reasons = paper_runtime_compatibility(
        genome=genome,
        strategy_type="research_rule_spec_v1",
    )

    assert compatible is False
    assert reasons == ["unresolved_required_features"]


def test_research_only_strategy_requires_exact_paper_authority() -> None:
    blocked = evaluate_agent_signal(
        genome=_research_genome(),
        symbol="BTC/USD",
        intelligence_run=_intelligence_run(),
    )
    assert blocked.action == TradeAction.HOLD
    assert blocked.snapshot["paper_execution_authorized"] is False

    authorized = evaluate_agent_signal(
        genome=_research_genome(),
        symbol="BTC/USD",
        intelligence_run=_intelligence_run(),
        paper_execution_authorized=True,
    )
    assert authorized.action == TradeAction.BUY
    assert authorized.snapshot["research_only"] is True
    assert authorized.snapshot["paper_execution_authorized"] is True


def test_colony_activation_gate_blocks_entries_but_not_exits() -> None:
    agent = {
        "execution_role": "champion",
        "paper_activation_id": 7,
        "paper_activation_status": DRAINING,
        "paper_activation_reason": "PROMOTION_GATE_PROMOTED",
        "paper_activation_evidence_fingerprint": "a" * 64,
        "paper_activation_is_current_champion": True,
    }
    buy = AgentSignal(
        action=TradeAction.BUY,
        confidence=Decimal("0.9"),
        score=Decimal("0.8"),
        rationale="candidate entry",
        snapshot={},
    )
    gated_buy = _apply_champion_activation_gate(
        agent=agent,
        signal=buy,
    )
    assert gated_buy.action == TradeAction.HOLD
    assert (
        gated_buy.snapshot["paper_activation"]["requested_action"]
        == "buy"
    )
    assert gated_buy.snapshot["paper_activation"]["authorized"] is False

    sell = AgentSignal(
        action=TradeAction.SELL,
        confidence=Decimal("0.9"),
        score=Decimal("-0.8"),
        rationale="candidate exit",
        snapshot={},
    )
    gated_sell = _apply_champion_activation_gate(
        agent=agent,
        signal=sell,
    )
    assert gated_sell.action == TradeAction.SELL
    assert gated_sell.snapshot["paper_activation"]["authorized"] is True


def test_stale_active_champion_cannot_open_new_entry() -> None:
    agent = {
        "execution_role": "champion",
        "paper_activation_id": 8,
        "paper_activation_status": ACTIVE,
        "paper_activation_reason": "PROMOTION_GATE_PROMOTED",
        "paper_activation_evidence_fingerprint": "b" * 64,
        "paper_activation_is_current_champion": False,
    }
    buy = AgentSignal(
        action=TradeAction.BUY,
        confidence=Decimal("0.9"),
        score=Decimal("0.8"),
        rationale="stale champion entry",
        snapshot={},
    )

    gated = _apply_champion_activation_gate(
        agent=agent,
        signal=buy,
    )

    assert gated.action == TradeAction.HOLD
    assert (
        gated.snapshot["paper_activation"]["authority_reason"]
        == "stale_champion_activation"
    )
    assert gated.snapshot["paper_activation"]["authorized"] is False


@pytest.mark.skipif(
    not DATABASE_URL,
    reason="TEST_DATABASE_URL is not configured",
)
def test_promoted_champion_registers_pending_without_authority() -> None:
    asyncio.run(_exercise_pending_registration())


async def _exercise_pending_registration() -> None:
    assert DATABASE_URL is not None
    suffix = uuid4().hex[:10]
    registry = PostgresChallengerRepository(database_url=DATABASE_URL)
    gate = PostgresPromotionGateRepository(database_url=DATABASE_URL)
    activation_repository = PostgresPaperActivationRepository(
        database_url=DATABASE_URL
    )

    champion = await registry.create_strategy_version(
        lineage=f"ci-activation-champion-{suffix}",
        version=f"v1-{suffix}",
        strategy_type="weighted_signal_v1",
        config_snapshot={
            "lineage": f"ci-activation-champion-{suffix}",
            "trading_style": "day",
            "entry_threshold": 0.5,
            "exit_threshold": 0.5,
        },
        provenance={"test": True},
    )
    challenger_version = await registry.create_strategy_version(
        lineage=f"ci-activation-challenger-{suffix}",
        version=f"v1-{suffix}",
        strategy_type="weighted_signal_v1",
        config_snapshot={
            "lineage": f"ci-activation-challenger-{suffix}",
            "trading_style": "day",
            "entry_threshold": 0.4,
            "exit_threshold": 0.5,
        },
        provenance={"test": True},
    )
    challenger = await registry.create_challenger(
        strategy_version_id=challenger_version["id"],
        parent_champion_version_id=champion["id"],
        source_kind="manual",
        provenance={
            "test": True,
            "promotion_evidence_override": True,
        },
    )
    await registry.record_champion_transition(
        strategy_version_id=champion["id"],
        action="seeded",
        reason_code="ci_seed",
        provenance={"test": True},
    )
    await registry.append_challenger_event(
        challenger_id=challenger["id"],
        event_type="validation_passed",
        source="research",
    )
    await registry.append_challenger_event(
        challenger_id=challenger["id"],
        event_type="marked_eligible",
        source="research",
    )
    shadow_run = await registry.create_paper_shadow_run(
        challenger_id=challenger["id"],
        champion_strategy_version_id=champion["id"],
        challenger_strategy_version_id=challenger_version["id"],
        provenance={"execution_authority": False},
    )
    await registry.append_paper_shadow_event(
        paper_shadow_run_id=shadow_run["id"],
        event_type="started",
    )
    champion_metrics, challenger_metrics, comparison_metrics = (
        _passing_metrics()
    )
    await registry.save_paper_shadow_result(
        paper_shadow_run_id=shadow_run["id"],
        evaluator_version="ci-activation-shadow-v1",
        champion_metrics=champion_metrics,
        challenger_metrics=challenger_metrics,
        comparison_metrics=comparison_metrics,
        provenance={
            "execution_authority": False,
            "promotion_authority": False,
        },
    )
    await registry.append_paper_shadow_event(
        paper_shadow_run_id=shadow_run["id"],
        event_type="completed",
    )
    await registry.append_challenger_event(
        challenger_id=challenger["id"],
        event_type="shadow_completed",
        source="paper_shadow",
    )

    decision = await gate.evaluate_next(
        challenger_id=challenger["id"]
    )
    assert decision is not None
    assert decision["decision"] == "PROMOTED"

    activation = (
        await activation_repository.ensure_pending_for_current_champion()
    )
    assert activation is not None
    assert activation["created"] is True
    assert activation["execution_authority_status"] == PENDING
    assert activation["agent_id"] is None
    assert (
        activation["activation_evidence_fingerprint"]
        == decision["evidence_fingerprint"]
    )
    assert (
        activation["state_machine_version"]
        == ACTIVATION_STATE_MACHINE_VERSION
    )

    current = await activation_repository.get_current_activation(
        activation_id=int(activation["id"])
    )
    assert current is not None
    assert current["execution_authority_status"] == PENDING
    assert current["agent_id"] is None

    duplicate = (
        await activation_repository.ensure_pending_for_current_champion()
    )
    assert duplicate is not None
    assert duplicate["created"] is False
    assert duplicate["activation_id"] == activation["id"]

    with pytest.raises(
        PaperActivationError,
        match="globally disabled",
    ):
        await activation_repository.transition(
            activation_id=int(activation["id"]),
            to_status=ACTIVE,
            reason_code="NO_LOOKAHEAD_AND_OPERATOR_APPROVED",
            actor="operator:ci",
            evidence={
                "no_lookahead_approved": True,
                "operator_approved": True,
            },
            execution_enabled=False,
            birth_capital_usd=Decimal("1000"),
            day_max_hold_minutes=1080,
            swing_max_hold_minutes=4320,
        )

    still_pending = await activation_repository.get_current_activation(
        activation_id=int(activation["id"])
    )
    assert still_pending is not None
    assert still_pending["execution_authority_status"] == PENDING
    assert still_pending["agent_id"] is None



@pytest.mark.skipif(
    not DATABASE_URL,
    reason="TEST_DATABASE_URL is not configured",
)
def test_seeded_incumbent_can_receive_pending_rollback_activation() -> None:
    asyncio.run(_exercise_seeded_incumbent_rollback_activation())


async def _exercise_seeded_incumbent_rollback_activation() -> None:
    assert DATABASE_URL is not None
    suffix = uuid4().hex[:10]
    registry = PostgresChallengerRepository(database_url=DATABASE_URL)
    activation_repository = PostgresPaperActivationRepository(
        database_url=DATABASE_URL
    )

    seed = await registry.create_strategy_version(
        lineage=f"ci-rollback-seed-{suffix}",
        version=f"v1-{suffix}",
        strategy_type="weighted_signal_v1",
        config_snapshot={
            "lineage": f"ci-rollback-seed-{suffix}",
            "trading_style": "day",
            "entry_threshold": 0.5,
            "exit_threshold": 0.5,
        },
        provenance={"test": True},
    )
    failed = await registry.create_strategy_version(
        lineage=f"ci-rollback-failed-{suffix}",
        version=f"v2-{suffix}",
        strategy_type="weighted_signal_v1",
        config_snapshot={
            "lineage": f"ci-rollback-failed-{suffix}",
            "trading_style": "day",
            "entry_threshold": 0.4,
            "exit_threshold": 0.5,
        },
        provenance={"test": True},
    )

    seeded_history = await registry.record_champion_transition(
        strategy_version_id=seed["id"],
        action="seeded",
        reason_code="ci_seed",
        reason_details={
            "source_agent_id": str(uuid4()),
        },
        provenance={
            "test": True,
            "source_agent_id": str(uuid4()),
            "execution_authority": False,
        },
    )
    rollback_history = await registry.record_champion_transition(
        strategy_version_id=seed["id"],
        previous_champion_version_id=failed["id"],
        action="rollback",
        reason_code="ci_rollback",
        provenance={
            "test": True,
            "automatic_activation": False,
            "execution_authority": False,
        },
    )

    activation = (
        await activation_repository.ensure_pending_for_current_champion()
    )

    assert activation is not None
    assert activation["created"] is True
    assert activation["champion_history_id"] == rollback_history["id"]
    assert activation["strategy_version_id"] == seed["id"]
    assert activation["activation_reason"] == "ROLLBACK"
    assert activation["source_activation_id"] is None
    assert (
        activation["source_seed_champion_history_id"]
        == seeded_history["id"]
    )
    assert activation["execution_authority_status"] == PENDING
    assert activation["agent_id"] is None
    assert len(activation["activation_evidence_fingerprint"]) == 64

    duplicate = (
        await activation_repository.ensure_pending_for_current_champion()
    )
    assert duplicate is not None
    assert duplicate["created"] is False
    assert duplicate["activation_id"] == activation["activation_id"]
