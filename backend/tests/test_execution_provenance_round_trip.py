import asyncio
import os
from datetime import datetime, timedelta, timezone
from decimal import Decimal
from uuid import uuid4

import pytest

from app.domain.models import PaperOrderRequest, TradeAction
from app.services.decision_provenance_repository import (
    PostgresDecisionProvenanceRepository,
)
from app.services.paper import execute_paper_order
from app.services.postgres_repositories import (
    PostgresColonyRepository,
    PostgresMarketDataRepository,
)
from app.services.risk import RiskApproval


DATABASE_URL = os.getenv("TEST_DATABASE_URL")

pytestmark = pytest.mark.skipif(
    not DATABASE_URL,
    reason="TEST_DATABASE_URL is not configured",
)


def test_execution_provenance_round_trip() -> None:
    asyncio.run(_exercise_execution_provenance())


async def _exercise_execution_provenance() -> None:
    assert DATABASE_URL is not None
    market = PostgresMarketDataRepository(database_url=DATABASE_URL)
    colony = PostgresColonyRepository(database_url=DATABASE_URL)

    symbol = "PROVENANCE/USD"
    observed_at = datetime.now(timezone.utc)
    observation_id = await market.upsert_realtime_price(
        {
            "exchange": "kraken",
            "symbol": symbol,
            "observed_at": observed_at,
            "last_price": Decimal("100"),
            "bid_price": Decimal("99.5"),
            "ask_price": Decimal("100.5"),
            "source": "kraken_ws_v2",
        }
    )
    same_observation_id = await market.upsert_realtime_price(
        {
            "exchange": "kraken",
            "symbol": symbol,
            "observed_at": observed_at,
            "last_price": Decimal("100"),
            "bid_price": Decimal("99.5"),
            "ask_price": Decimal("100.5"),
            "source": "kraken_ws_v2",
        }
    )
    assert same_observation_id == observation_id

    lineage = f"provenance-{uuid4().hex[:10]}"
    agents = await colony.ensure_seed_agents(
        seed_genomes=[
            {
                "lineage": lineage,
                "trading_style": "day",
                "component_weights": {},
                "timeframe_weights": {},
            }
        ],
        birth_capital_usd=Decimal("1000"),
        day_max_hold_minutes=1080,
        swing_max_hold_minutes=4320,
    )
    agent = next(row for row in agents if row["lineage"] == lineage)

    first_decision_id = await colony.save_decision(
        agent_id=agent["id"],
        symbol=symbol,
        action=TradeAction.BUY,
        confidence=Decimal("0.90"),
        rationale="provenance-entry",
        strategy_score=Decimal("0.90"),
        strategy_snapshot={},
        intelligence_run_id=None,
        market_snapshot={
            "price_usd": "100",
            "source": "kraken_ws_v2",
            "market_observation_id": observation_id,
        },
    )
    first_approval = RiskApproval(
        approved=True,
        requested_action=TradeAction.BUY,
        approved_action=TradeAction.BUY,
        reason="approved_entry_policy_reduced",
        confidence=Decimal("0.90"),
        drawdown_pct=Decimal("0"),
        requested_notional_usd=Decimal("80"),
        approved_notional_usd=Decimal("50"),
        stop_loss_price_usd=Decimal("95"),
        take_profit_price_usd=Decimal("110"),
    )
    await colony.save_risk_evaluation(
        decision_id=first_decision_id,
        agent_id=agent["id"],
        symbol=symbol,
        approval=first_approval,
        snapshot={},
    )

    account = await colony.get_account(agent["id"])
    first_fill = execute_paper_order(
        PaperOrderRequest(
            agent_id=agent["id"],
            symbol=symbol,
            action=TradeAction.BUY,
            market_price_usd=Decimal("100"),
            notional_usd=Decimal("50"),
            cash_balance_usd=Decimal(str(account["cash_balance_usd"])),
            position_quantity=Decimal("0"),
            average_entry_price_usd=Decimal("0"),
            fee_bps=Decimal("0"),
            slippage_bps=Decimal("0"),
            trading_style="day",
        )
    )
    await colony.apply_fill(
        decision_id=first_decision_id,
        agent=agent,
        fill=first_fill,
        approval=first_approval,
    )

    first_position = await colony.get_position(
        agent_id=agent["id"],
        symbol=symbol,
    )
    assert first_position is not None
    position_episode_id = first_position["position_episode_id"]
    assert position_episode_id is not None

    second_observation_id = await market.upsert_realtime_price(
        {
            "exchange": "kraken",
            "symbol": symbol,
            "observed_at": observed_at + timedelta(seconds=1),
            "last_price": Decimal("101"),
            "bid_price": Decimal("100.5"),
            "ask_price": Decimal("101.5"),
            "source": "kraken_ws_v2",
        }
    )
    second_decision_id = await colony.save_decision(
        agent_id=agent["id"],
        symbol=symbol,
        action=TradeAction.BUY,
        confidence=Decimal("0.90"),
        rationale="provenance-scale-in",
        strategy_score=Decimal("0.90"),
        strategy_snapshot={},
        intelligence_run_id=None,
        market_snapshot={
            "price_usd": "101",
            "source": "kraken_ws_v2",
            "market_observation_id": second_observation_id,
        },
    )
    second_approval = RiskApproval(
        approved=True,
        requested_action=TradeAction.BUY,
        approved_action=TradeAction.BUY,
        reason="approved_entry",
        confidence=Decimal("0.90"),
        drawdown_pct=Decimal("0"),
        requested_notional_usd=Decimal("25"),
        approved_notional_usd=Decimal("25"),
        stop_loss_price_usd=Decimal("95"),
        take_profit_price_usd=Decimal("110"),
    )

    account = await colony.get_account(agent["id"])
    second_fill = execute_paper_order(
        PaperOrderRequest(
            agent_id=agent["id"],
            symbol=symbol,
            action=TradeAction.BUY,
            market_price_usd=Decimal("101"),
            notional_usd=Decimal("25"),
            cash_balance_usd=Decimal(str(account["cash_balance_usd"])),
            position_quantity=Decimal(str(first_position["quantity"])),
            average_entry_price_usd=Decimal(
                str(first_position["average_entry_price_usd"])
            ),
            fee_bps=Decimal("0"),
            slippage_bps=Decimal("0"),
            trading_style="day",
        )
    )
    await colony.apply_fill(
        decision_id=second_decision_id,
        agent=agent,
        fill=second_fill,
        approval=second_approval,
    )

    scaled_position = await colony.get_position(
        agent_id=agent["id"],
        symbol=symbol,
    )
    assert scaled_position is not None
    assert scaled_position["position_episode_id"] == position_episode_id

    third_observation_id = await market.upsert_realtime_price(
        {
            "exchange": "kraken",
            "symbol": symbol,
            "observed_at": observed_at + timedelta(seconds=2),
            "last_price": Decimal("102"),
            "bid_price": Decimal("101.5"),
            "ask_price": Decimal("102.5"),
            "source": "kraken_ws_v2",
        }
    )
    close_decision_id = await colony.save_decision(
        agent_id=agent["id"],
        symbol=symbol,
        action=TradeAction.CLOSE,
        confidence=Decimal("1"),
        rationale="provenance-close",
        strategy_score=Decimal("0"),
        strategy_snapshot={},
        intelligence_run_id=None,
        market_snapshot={
            "price_usd": "102",
            "source": "kraken_ws_v2",
            "market_observation_id": third_observation_id,
        },
    )
    close_notional = (
        Decimal(str(scaled_position["quantity"])) * Decimal("102")
    )
    close_approval = RiskApproval(
        approved=True,
        requested_action=TradeAction.CLOSE,
        approved_action=TradeAction.CLOSE,
        reason="approved_exit",
        confidence=Decimal("1"),
        drawdown_pct=Decimal("0"),
        requested_notional_usd=close_notional,
        approved_notional_usd=close_notional,
        stop_loss_price_usd=None,
        take_profit_price_usd=None,
    )
    account = await colony.get_account(agent["id"])
    close_fill = execute_paper_order(
        PaperOrderRequest(
            agent_id=agent["id"],
            symbol=symbol,
            action=TradeAction.CLOSE,
            market_price_usd=Decimal("102"),
            notional_usd=close_notional,
            cash_balance_usd=Decimal(str(account["cash_balance_usd"])),
            position_quantity=Decimal(str(scaled_position["quantity"])),
            average_entry_price_usd=Decimal(
                str(scaled_position["average_entry_price_usd"])
            ),
            fee_bps=Decimal("0"),
            slippage_bps=Decimal("0"),
            trading_style="day",
        )
    )
    await colony.apply_fill(
        decision_id=close_decision_id,
        agent=agent,
        fill=close_fill,
        approval=close_approval,
    )
    assert (
        await colony.get_position(
            agent_id=agent["id"],
            symbol=symbol,
        )
        is None
    )
    episode_row = await colony._fetchone(
        """
        select id, opened_at, closed_at
        from public.position_episodes
        where id = %s
        """,
        (position_episode_id,),
    )
    assert episode_row is not None
    assert episode_row["closed_at"] is not None

    risk_row = await colony._fetchone(
        """
        select requested_notional_usd, approved_notional_usd
        from public.risk_evaluations
        where decision_id = %s
        """,
        (first_decision_id,),
    )
    assert risk_row is not None
    assert Decimal(str(risk_row["requested_notional_usd"])) == Decimal("80")
    assert Decimal(str(risk_row["approved_notional_usd"])) == Decimal("50")

    trade_rows = await colony._fetchall(
        """
        select
          decision_id,
          position_episode_id,
          market_observation_id,
          execution_order_id,
          execution_fill_id
        from public.trades
        where agent_id = %s and symbol = %s
        order by created_at, id
        """,
        (agent["id"], symbol),
    )
    assert len(trade_rows) == 3
    assert {
        row["position_episode_id"]
        for row in trade_rows
    } == {position_episode_id}
    assert [row["market_observation_id"] for row in trade_rows] == [
        observation_id,
        second_observation_id,
        third_observation_id,
    ]
    assert all(
        row["execution_order_id"] is not None
        and row["execution_fill_id"] is not None
        for row in trade_rows
    )
    assert len(
        {
            row["execution_order_id"]
            for row in trade_rows
        }
    ) == 3
    assert len(
        {
            row["execution_fill_id"]
            for row in trade_rows
        }
    ) == 3

    order_ids = [
        row["execution_order_id"]
        for row in trade_rows
    ]
    fill_ids = [
        row["execution_fill_id"]
        for row in trade_rows
    ]
    order_rows = await colony._fetchall(
        """
        select
          id,
          decision_id,
          position_episode_id,
          client_order_id,
          status
        from public.execution_orders
        where id = any(%s::uuid[])
        order by created_at, id
        """,
        (order_ids,),
    )
    assert len(order_rows) == 3
    assert {
        row["position_episode_id"]
        for row in order_rows
    } == {position_episode_id}
    assert all(row["status"] == "filled" for row in order_rows)
    assert all(
        str(row["client_order_id"]).startswith(
            "paper-decision:"
        )
        for row in order_rows
    )

    fill_rows = await colony._fetchall(
        """
        select
          id,
          order_id,
          decision_id,
          position_episode_id,
          market_observation_id
        from public.execution_fills
        where id = any(%s::uuid[])
        order by filled_at, id
        """,
        (fill_ids,),
    )
    assert len(fill_rows) == 3
    assert {
        row["position_episode_id"]
        for row in fill_rows
    } == {position_episode_id}
    assert {
        row["order_id"]
        for row in fill_rows
    } == set(order_ids)
    assert [
        row["market_observation_id"]
        for row in fill_rows
    ] == [
        observation_id,
        second_observation_id,
        third_observation_id,
    ]

    event_rows = await colony._fetchall(
        """
        select
          order_id,
          event_sequence,
          status,
          source,
          source_event_id
        from public.execution_order_events
        where order_id = any(%s::uuid[])
        order by event_sequence
        """,
        (order_ids,),
    )
    assert len(event_rows) == 6
    for order_id in order_ids:
        order_events = [
            row
            for row in event_rows
            if row["order_id"] == order_id
        ]
        assert [row["status"] for row in order_events] == [
            "submitted",
            "filled",
        ]
        assert all(
            row["source"] == "paper_execution"
            for row in order_events
        )
        assert all(
            row["source_event_id"] is not None
            for row in order_events
        )

    aggregate_rows = await colony._fetchall(
        """
        select
          order_id,
          requested_quantity,
          filled_quantity,
          remaining_quantity,
          average_fill_price_usd,
          fill_count
        from public.execution_order_aggregates
        where order_id = any(%s::uuid[])
        order by created_at, order_id
        """,
        (order_ids,),
    )
    assert len(aggregate_rows) == 3
    for row in aggregate_rows:
        assert Decimal(str(row["filled_quantity"])) == Decimal(
            str(row["requested_quantity"])
        )
        assert Decimal(str(row["remaining_quantity"])) == Decimal("0")
        assert Decimal(str(row["average_fill_price_usd"])) > 0
        assert int(row["fill_count"]) == 1

    decision_rows = await colony._fetchall(
        """
        select id, market_observation_id
        from public.agent_decisions
        where id = any(%s::uuid[])
        order by created_at, id
        """,
        ([first_decision_id, second_decision_id, close_decision_id],),
    )
    assert [row["market_observation_id"] for row in decision_rows] == [
        observation_id,
        second_observation_id,
        third_observation_id,
    ]

    provenance_repository = PostgresDecisionProvenanceRepository(
        database_url=DATABASE_URL
    )
    provenance = await provenance_repository.get_decision_provenance(
        decision_id=first_decision_id
    )
    assert provenance is not None
    assert [
        row["status"]
        for row in provenance["execution_order_events"]
    ] == ["submitted", "filled"]
    assert len(provenance["execution_order_aggregates"]) == 1
    aggregate = provenance["execution_order_aggregates"][0]
    assert Decimal(str(aggregate["filled_quantity"])) == Decimal(
        str(aggregate["requested_quantity"])
    )
    assert Decimal(str(aggregate["remaining_quantity"])) == Decimal("0")
    assert int(aggregate["fill_count"]) == 1
    assert provenance["integrity"]["execution_order_events_linked"] is True
    assert (
        provenance["integrity"]["execution_order_aggregates_linked"]
        is True
    )
