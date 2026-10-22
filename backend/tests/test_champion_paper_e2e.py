from __future__ import annotations

import asyncio
import os
from decimal import Decimal
from uuid import uuid4

import pytest

from app.domain.models import TradeAction
from app.services.agent_strategy import AgentSignal
from app.services.challenger_repository import (
    PostgresChallengerRepository,
)
from app.services.paper_activation import (
    ACTIVE,
    DRAINING,
    REVOKED,
    PostgresPaperActivationRepository,
)
from app.services.postgres_repositories import (
    PostgresColonyRepository,
)
from app.services.promotion_gate import (
    PostgresPromotionGateRepository,
)
from app.services.risk import evaluate_risk
from app.workers.colony import (
    _apply_champion_activation_gate,
    _execute_approved,
    _risk_context,
)

def _kraken_market_reference(symbol, price):
    """A Kraken REST-fallback reference with its venue execution context."""
    from app.services.execution_context import build_spot_execution_context

    return {
        "price_usd": str(price),
        "source": "kraken",
        "execution_context": build_spot_execution_context(
            venue="kraken",
            symbol=symbol,
            reference={"last_price": price, "source": "kraken"},
        ).to_snapshot(),
    }



DATABASE_URL = os.getenv("TEST_DATABASE_URL")

pytestmark = pytest.mark.skipif(
    not DATABASE_URL,
    reason="TEST_DATABASE_URL is not configured",
)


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


def _champion_genome(lineage: str) -> dict:
    return {
        "lineage": lineage,
        "trading_style": "day",
        "entry_threshold": 0.40,
        "exit_threshold": 0.50,
        "min_confidence": 0.30,
        "risk_per_trade_pct": 0.01,
        "max_position_pct": 0.25,
        "entry_cash_pct": 0.10,
        "stop_loss_pct": 0.02,
        "take_profit_rr": 2.0,
        "max_drawdown_pct": 0.20,
        "cooldown_minutes": 0,
    }


def _signal(
    action: TradeAction,
    rationale: str,
) -> AgentSignal:
    return AgentSignal(
        action=action,
        confidence=Decimal("0.90"),
        score=(
            Decimal("0.80")
            if action == TradeAction.BUY
            else Decimal("-0.80")
        ),
        rationale=rationale,
        snapshot={},
    )


def test_champion_activation_risk_guard_and_paper_fill_e2e() -> None:
    asyncio.run(_exercise_champion_paper_e2e())


async def _exercise_champion_paper_e2e() -> None:
    assert DATABASE_URL is not None

    suffix = uuid4().hex[:10]
    registry = PostgresChallengerRepository(
        database_url=DATABASE_URL
    )
    promotion_gate = PostgresPromotionGateRepository(
        database_url=DATABASE_URL
    )
    activation_repository = PostgresPaperActivationRepository(
        database_url=DATABASE_URL
    )
    colony = PostgresColonyRepository(
        database_url=DATABASE_URL
    )

    incumbent_lineage = f"ci-e2e-incumbent-{suffix}"
    incumbent_genome = _champion_genome(incumbent_lineage)
    seed_agents = await colony.ensure_seed_agents(
        seed_genomes=[incumbent_genome],
        birth_capital_usd=Decimal("1000"),
        day_max_hold_minutes=1080,
        swing_max_hold_minutes=4320,
    )
    seed_agent = next(
        row
        for row in seed_agents
        if row["lineage"] == incumbent_lineage
    )
    await colony.migrate_agent_to_lifecycle_v1(
        agent_id=seed_agent["id"],
        migrated_by="pytest",
        reason="Champion in-place upgrade E2E",
    )
    seed_before = await colony.get_agent(seed_agent["id"])
    seed_account_before = await colony.get_account(seed_agent["id"])

    incumbent = await registry.create_strategy_version(
        lineage=incumbent_lineage,
        version=f"v1-{suffix}",
        strategy_type="weighted_signal_v1",
        config_snapshot=incumbent_genome,
        provenance={
            "test": True,
            "source_agent_id": str(seed_agent["id"]),
        },
    )
    promoted_version = await registry.create_strategy_version(
        lineage=f"ci-e2e-promoted-{suffix}",
        version=f"v1-{suffix}",
        strategy_type="weighted_signal_v1",
        config_snapshot=_champion_genome(
            f"ci-e2e-promoted-{suffix}"
        ),
        provenance={"test": True},
    )
    challenger = await registry.create_challenger(
        strategy_version_id=promoted_version["id"],
        parent_champion_version_id=incumbent["id"],
        source_kind="manual",
        provenance={
            "test": True,
            "promotion_evidence_override": True,
        },
    )

    await registry.record_champion_transition(
        strategy_version_id=incumbent["id"],
        action="seeded",
        reason_code="ci_e2e_seed",
        reason_details={
            "source_agent_id": str(seed_agent["id"]),
        },
        provenance={
            "test": True,
            "source_agent_id": str(seed_agent["id"]),
        },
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
        champion_strategy_version_id=incumbent["id"],
        challenger_strategy_version_id=promoted_version["id"],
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
        evaluator_version="ci-final-paper-e2e-v1",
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

    promotion = await promotion_gate.evaluate_next(
        challenger_id=challenger["id"]
    )
    assert promotion is not None
    assert promotion["decision"] == "PROMOTED"
    assert promotion["execution_authority"] is False

    activation = (
        await activation_repository.ensure_pending_for_current_champion()
    )
    assert activation is not None
    assert activation["execution_authority_status"] == "PENDING"
    assert activation["agent_id"] is None

    active_event = await activation_repository.transition(
        activation_id=int(activation["id"]),
        to_status=ACTIVE,
        reason_code="FINAL_E2E_OPERATOR_APPROVED",
        actor="operator:pytest",
        evidence={
            "operator_approved": True,
            "no_lookahead_approved": True,
            "test_database_only": True,
        },
        execution_enabled=True,
        birth_capital_usd=Decimal("1000"),
        day_max_hold_minutes=1080,
        swing_max_hold_minutes=4320,
    )
    assert active_event["execution_authority"] is True

    current = await activation_repository.get_current_activation(
        activation_id=int(activation["id"])
    )
    assert current is not None
    assert current["execution_authority_status"] == ACTIVE
    assert str(current["agent_id"]) == str(seed_agent["id"])

    active_agents = await colony.get_active_agents()
    agent = next(
        row
        for row in active_agents
        if str(row["id"]) == str(current["agent_id"])
    )
    assert agent["execution_role"] == "champion"
    assert agent["execution_mode"] == "paper"
    assert agent["paper_activation_status"] == ACTIVE
    assert agent["paper_activation_is_current_champion"] is True
    assert (
        str(agent["strategy_version_id"])
        == str(promoted_version["id"])
    )

    # Colony calls ensure_seed_agents on every loop. Once this seed agent
    # has been upgraded in-place to Champion, that routine must never
    # restore the original seed genome over the immutable Strategy Version
    # assignment.
    champion_genome_before_seed_sync = dict(agent["genome"])
    await colony.ensure_seed_agents(
        seed_genomes=[incumbent_genome],
        birth_capital_usd=Decimal("1000"),
        day_max_hold_minutes=1080,
        swing_max_hold_minutes=4320,
    )
    agent = next(
        row
        for row in await colony.get_active_agents()
        if str(row["id"]) == str(current["agent_id"])
    )
    assert agent["genome"] == champion_genome_before_seed_sync
    assert (
        str(agent["strategy_version_id"])
        == str(promoted_version["id"])
    )
    assert agent["execution_role"] == "champion"

    assert agent["agent_number"] == seed_before["agent_number"]
    assert agent["parent_id"] == seed_before["parent_id"]
    assert agent["generation"] == seed_before["generation"]
    assert agent["lineage"] == seed_before["lineage"]
    assert agent["born_at"] == seed_before["born_at"]
    assert (
        Decimal(str(agent["birth_capital_usd"]))
        == Decimal(str(seed_before["birth_capital_usd"]))
    )
    assert agent["lifecycle_state"] == seed_before["lifecycle_state"]
    assert (
        agent["lifecycle_policy_version"]
        == seed_before["lifecycle_policy_version"]
    )
    assert agent["risk_policy_version"] == seed_before["risk_policy_version"]
    upgraded_account = await colony.get_account(agent["id"])
    assert (
        Decimal(str(upgraded_account["cash_balance_usd"]))
        == Decimal(str(seed_account_before["cash_balance_usd"]))
    )

    assignment = await colony._fetchone(
        """
        select *
        from public.agent_strategy_assignments
        where activation_id = %s
        """,
        (int(activation["id"]),),
    )
    assert assignment is not None
    assert str(assignment["agent_id"]) == str(seed_agent["id"])
    assert assignment["assignment_kind"] == "CHAMPION_UPGRADE"
    assert (
        str(assignment["previous_strategy_version_id"])
        == str(incumbent["id"])
    )
    assert (
        str(assignment["strategy_version_id"])
        == str(promoted_version["id"])
    )
    assert (
        assignment["identity_snapshot"]["birth_capital_usd"]
        == str(seed_before["birth_capital_usd"])
    )

    buy = _apply_champion_activation_gate(
        agent=agent,
        signal=_signal(
            TradeAction.BUY,
            "final e2e entry",
        ),
    )
    assert buy.action == TradeAction.BUY
    assert buy.snapshot["paper_activation"]["authorized"] is True

    entry_context, _ = await _risk_context(
        repository=colony,
        agent=agent,
        symbol="BTC/USD",
        price=Decimal("100"),
    )
    entry_approval = evaluate_risk(
        action=buy.action,
        confidence=buy.confidence,
        context=entry_context,
        fee_bps=Decimal("0"),
    )
    assert entry_approval.approved is True
    assert entry_approval.approved_action == TradeAction.BUY
    assert entry_approval.approved_notional_usd == Decimal("100.0")

    entry_decision_id = await colony.save_decision(
        agent_id=agent["id"],
        symbol="BTC/USD",
        action=buy.action,
        confidence=buy.confidence,
        rationale=buy.rationale,
        strategy_score=buy.score,
        strategy_snapshot=buy.snapshot,
        intelligence_run_id=None,
        market_snapshot={
            "price_usd": "100",
            "source": "pytest",
        },
    )
    await colony.save_risk_evaluation(
        decision_id=entry_decision_id,
        agent_id=agent["id"],
        symbol="BTC/USD",
        approval=entry_approval,
        snapshot={"test": "final-paper-e2e-entry"},
    )
    assert await _execute_approved(
        repository=colony,
        agent=agent,
        symbol="BTC/USD",
        price=Decimal("100"),
        decision_id=entry_decision_id,
        approval=entry_approval,
        market_reference=_kraken_market_reference(
            "BTC/USD", Decimal("100")
        ),
    ) is True

    position = await colony.get_position(
        agent_id=agent["id"],
        symbol="BTC/USD",
    )
    account = await colony.get_account(agent["id"])
    assert position is not None
    assert Decimal(str(position["quantity"])) > 0
    assert Decimal(str(account["cash_balance_usd"])) < Decimal("1000")

    draining_event = await activation_repository.transition(
        activation_id=int(activation["id"]),
        to_status=DRAINING,
        reason_code="FINAL_E2E_DRAIN",
        actor="operator:pytest",
        evidence={"test_database_only": True},
        execution_enabled=True,
        birth_capital_usd=Decimal("1000"),
        day_max_hold_minutes=1080,
        swing_max_hold_minutes=4320,
    )
    assert draining_event["execution_authority"] is False

    draining_agent = next(
        row
        for row in await colony.get_active_agents()
        if str(row["id"]) == str(agent["id"])
    )
    blocked_buy = _apply_champion_activation_gate(
        agent=draining_agent,
        signal=_signal(
            TradeAction.BUY,
            "must be blocked while draining",
        ),
    )
    assert blocked_buy.action == TradeAction.HOLD

    sell = _apply_champion_activation_gate(
        agent=draining_agent,
        signal=_signal(
            TradeAction.SELL,
            "final e2e exit",
        ),
    )
    assert sell.action == TradeAction.SELL
    assert sell.snapshot["paper_activation"]["authorized"] is True

    exit_context, _ = await _risk_context(
        repository=colony,
        agent=draining_agent,
        symbol="BTC/USD",
        price=Decimal("101"),
    )
    exit_approval = evaluate_risk(
        action=sell.action,
        confidence=sell.confidence,
        context=exit_context,
        fee_bps=Decimal("0"),
    )
    assert exit_approval.approved is True
    assert exit_approval.approved_action == TradeAction.CLOSE

    exit_decision_id = await colony.save_decision(
        agent_id=draining_agent["id"],
        symbol="BTC/USD",
        action=sell.action,
        confidence=sell.confidence,
        rationale=sell.rationale,
        strategy_score=sell.score,
        strategy_snapshot=sell.snapshot,
        intelligence_run_id=None,
        market_snapshot={
            "price_usd": "101",
            "source": "pytest",
        },
    )
    await colony.save_risk_evaluation(
        decision_id=exit_decision_id,
        agent_id=draining_agent["id"],
        symbol="BTC/USD",
        approval=exit_approval,
        snapshot={"test": "final-paper-e2e-exit"},
    )
    assert await _execute_approved(
        repository=colony,
        agent=draining_agent,
        symbol="BTC/USD",
        price=Decimal("101"),
        decision_id=exit_decision_id,
        approval=exit_approval,
        market_reference=_kraken_market_reference(
            "BTC/USD", Decimal("101")
        ),
    ) is True

    closed_position = await colony.get_position(
        agent_id=draining_agent["id"],
        symbol="BTC/USD",
    )
    assert closed_position is None

    revoked_event = await activation_repository.transition(
        activation_id=int(activation["id"]),
        to_status=REVOKED,
        reason_code="FINAL_E2E_COMPLETE",
        actor="operator:pytest",
        evidence={"test_database_only": True},
        execution_enabled=True,
        birth_capital_usd=Decimal("1000"),
        day_max_hold_minutes=1080,
        swing_max_hold_minutes=4320,
    )
    assert revoked_event["execution_authority"] is False

    final_activation = (
        await activation_repository.get_current_activation(
            activation_id=int(activation["id"])
        )
    )
    final_agent = await colony.get_agent(agent["id"])
    assert final_activation is not None
    assert final_activation["execution_authority_status"] == REVOKED
    assert final_agent["status"] == "paused"
