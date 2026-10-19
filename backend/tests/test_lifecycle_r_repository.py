import asyncio
import os
from datetime import datetime, timedelta, timezone
from decimal import Decimal
from uuid import uuid4

import pytest

from app.domain.models import TradeAction
from app.services.learning_repository import PostgresLearningRepository
from app.services.lifecycle_metrics import compute_lifecycle_r_evidence
from app.services.postgres_repositories import PostgresColonyRepository
from app.services.risk import RiskApproval


DATABASE_URL = os.getenv("TEST_DATABASE_URL")

pytestmark = pytest.mark.skipif(
    not DATABASE_URL,
    reason="TEST_DATABASE_URL is not configured",
)


def test_lifecycle_r_repository_round_trip() -> None:
    asyncio.run(_exercise_lifecycle_r_round_trip())


async def _exercise_lifecycle_r_round_trip() -> None:
    assert DATABASE_URL is not None
    colony = PostgresColonyRepository(database_url=DATABASE_URL)
    learning = PostgresLearningRepository(database_url=DATABASE_URL)
    lineage = f"lifecycle-r-{uuid4().hex[:10]}"

    agents = await colony.ensure_seed_agents(
        seed_genomes=[
            {
                "lineage": lineage,
                "trading_style": "day",
                "component_weights": {},
                "timeframe_weights": {},
            }
        ],
        birth_capital_usd=Decimal("100"),
        day_max_hold_minutes=1080,
        swing_max_hold_minutes=4320,
    )
    agent = next(row for row in agents if row["lineage"] == lineage)

    opened_at = datetime(
        2026, 10, 4, 10, 0, tzinfo=timezone.utc
    )
    closed_at = opened_at + timedelta(hours=1)

    decision_id = await colony.save_decision(
        agent_id=agent["id"],
        symbol="BTC/USD",
        action=TradeAction.BUY,
        confidence=Decimal("0.90"),
        rationale="lifecycle-r-test",
        strategy_score=Decimal("0.90"),
        strategy_snapshot={},
        intelligence_run_id=None,
        market_snapshot={
            "price_usd": "100",
            "source": "kraken",
        },
    )
    approval = RiskApproval(
        approved=True,
        requested_action=TradeAction.BUY,
        approved_action=TradeAction.BUY,
        reason="approved_entry",
        confidence=Decimal("0.90"),
        drawdown_pct=Decimal("0"),
        requested_notional_usd=Decimal("50"),
        approved_notional_usd=Decimal("50"),
        stop_loss_price_usd=Decimal("95"),
        take_profit_price_usd=Decimal("110"),
    )
    await colony.save_risk_evaluation(
        decision_id=decision_id,
        agent_id=agent["id"],
        symbol="BTC/USD",
        approval=approval,
        snapshot={"test": True},
    )

    buy = await colony._fetchone(
        """
        insert into public.trades (
            agent_id,
            decision_id,
            exchange,
            symbol,
            side,
            quantity,
            average_price,
            exchange_fee_usd,
            slippage_cost_usd,
            opened_at,
            created_at,
            execution_mode,
            simulated,
            gross_notional_usd
        )
        values (
            %s, %s, 'kraken', 'BTC/USD', 'buy',
            0.5, 100, 0, 0, %s, %s, 'paper', true, 50
        )
        returning id
        """,
        (agent["id"], decision_id, opened_at, opened_at),
    )
    sell = await colony._fetchone(
        """
        insert into public.trades (
            agent_id,
            exchange,
            symbol,
            side,
            quantity,
            average_price,
            exchange_fee_usd,
            slippage_cost_usd,
            realized_pnl_usd,
            opened_at,
            closed_at,
            created_at,
            execution_mode,
            simulated,
            gross_notional_usd
        )
        values (
            %s, 'kraken', 'BTC/USD', 'sell',
            0.5, 120, 0, 0, 10, %s, %s, %s,
            'paper', true, 60
        )
        returning id
        """,
        (
            agent["id"],
            opened_at,
            closed_at,
            closed_at,
        ),
    )
    assert buy is not None
    assert sell is not None

    outcome = await colony._fetchone(
        """
        insert into public.trade_learning_outcomes (
            closing_trade_id,
            agent_id,
            symbol,
            entry_trade_ids,
            exit_trade_ids,
            entry_decision_ids,
            exit_decision_ids,
            opened_at,
            closed_at,
            holding_minutes,
            quantity_bought,
            quantity_sold,
            average_entry_price_usd,
            average_exit_price_usd,
            entry_cash_out_usd,
            exit_cash_in_usd,
            net_trade_pnl_usd,
            net_return_pct,
            exchange_fee_usd,
            slippage_cost_usd,
            mfe_pct,
            mae_pct,
            path_data_available,
            outcome,
            entry_market_regime,
            entry_strategy_snapshot,
            entry_genome,
            exit_reason,
            entry_ai_cost_usd,
            ai_cost_scope,
            economic_pnl_after_entry_ai_cost_usd
        )
        values (
            %s, %s, 'BTC/USD',
            %s::uuid[], %s::uuid[], %s::uuid[], '{}'::uuid[],
            %s, %s, 60,
            0.5, 0.5, 100, 120,
            50, 60, 10, 20,
            0, 0, 20, 0, false, 'win',
            '{}'::jsonb, '{}'::jsonb, '{}'::jsonb,
            'test_exit', 0, 'entry_cycles_only', 10
        )
        returning id
        """,
        (
            sell["id"],
            agent["id"],
            [buy["id"]],
            [sell["id"]],
            [decision_id],
            opened_at,
            closed_at,
        ),
    )
    assert outcome is not None

    pending = await learning.get_pending_lifecycle_evidence(
        limit=500
    )
    target = next(
        row for row in pending
        if str(row["id"]) == str(outcome["id"])
    )
    tranches = await learning.get_lifecycle_entry_tranches(
        list(target["entry_trade_ids"])
    )
    evidence = compute_lifecycle_r_evidence(
        outcome=target,
        entry_tranches=tranches,
    )

    assert evidence["lifecycle_evidence_reliable"] is True
    assert Decimal(
        evidence["lifecycle_planned_risk_usd"]
    ) == Decimal("2.5")
    assert Decimal(evidence["lifecycle_r"]) == Decimal("4")

    await learning.save_lifecycle_r_evidence(
        outcome_id=target["id"],
        evidence=evidence,
    )
    persisted = await colony._fetchone(
        """
        select
            lifecycle_planned_risk_usd,
            lifecycle_pnl_usd,
            lifecycle_r,
            lifecycle_metric_version,
            lifecycle_evidence_reliable,
            lifecycle_evidence_block_reason
          from public.trade_learning_outcomes
         where id = %s
        """,
        (target["id"],),
    )
    assert persisted is not None
    assert Decimal(
        str(persisted["lifecycle_planned_risk_usd"])
    ) == Decimal("2.5")
    assert Decimal(str(persisted["lifecycle_pnl_usd"])) == Decimal("10")
    assert Decimal(str(persisted["lifecycle_r"])) == Decimal("4")
    assert persisted["lifecycle_metric_version"] == "lifecycle-r-trading-only-v2"
    assert persisted["lifecycle_evidence_reliable"] is True
    assert persisted["lifecycle_evidence_block_reason"] is None
