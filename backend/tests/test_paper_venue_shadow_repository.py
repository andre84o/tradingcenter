from __future__ import annotations

import asyncio
import os
from datetime import datetime, timedelta, timezone
from decimal import Decimal
from uuid import uuid4

import pytest
from psycopg import AsyncConnection
from psycopg.rows import dict_row

from app.services.learning_repository import (
    PostgresLearningRepository,
)
from app.services.okx_adapter import (
    OKXAdapter,
    simulate_closed_long_episode,
)


DATABASE_URL = os.getenv("TEST_DATABASE_URL")

pytestmark = pytest.mark.skipif(
    not DATABASE_URL,
    reason="TEST_DATABASE_URL is not configured",
)


def test_postgres_paper_venue_shadow_round_trip() -> None:
    asyncio.run(_exercise_paper_venue_shadow())


async def _exercise_paper_venue_shadow() -> None:
    assert DATABASE_URL is not None
    repository = PostgresLearningRepository(
        database_url=DATABASE_URL
    )
    conn = await AsyncConnection.connect(
        DATABASE_URL,
        row_factory=dict_row,
    )
    agent_id = None

    try:
        async with conn.cursor() as cur:
            lineage = f"venue-shadow-ci-{uuid4()}"
            await cur.execute(
                """
                insert into public.agents (
                    lineage, model_provider, model_name,
                    birth_capital_usd, gross_equity_usd,
                    net_equity_usd, peak_net_equity_usd,
                    genome
                )
                values (
                    %s, 'test', 'test',
                    100, 100, 100, 100, '{}'::jsonb
                )
                returning id
                """,
                (lineage,),
            )
            agent_id = (await cur.fetchone())["id"]

            opened_at = datetime(
                2026,
                10,
                7,
                8,
                0,
                tzinfo=timezone.utc,
            )
            closed_at = opened_at + timedelta(hours=1)

            await cur.execute(
                """
                insert into public.agent_decisions (
                    agent_id, symbol, action, confidence,
                    market_snapshot, strategy_score,
                    strategy_snapshot, created_at
                )
                values (
                    %s, 'VENUE/USD', 'buy', 0.8,
                    '{"price_usd":"100","source":"kraken"}'::jsonb,
                    0.8, '{}'::jsonb, %s
                )
                returning id
                """,
                (agent_id, opened_at),
            )
            entry_decision_id = (await cur.fetchone())["id"]

            await cur.execute(
                """
                insert into public.agent_decisions (
                    agent_id, symbol, action, confidence,
                    market_snapshot, strategy_score,
                    strategy_snapshot, created_at
                )
                values (
                    %s, 'VENUE/USD', 'close', 1,
                    '{"price_usd":"110","source":"kraken"}'::jsonb,
                    0, '{}'::jsonb, %s
                )
                returning id
                """,
                (agent_id, closed_at),
            )
            exit_decision_id = (await cur.fetchone())["id"]

            await cur.execute(
                """
                insert into public.trades (
                    agent_id, decision_id, exchange,
                    symbol, side, quantity, average_price,
                    exchange_fee_usd, slippage_cost_usd,
                    execution_mode, simulated,
                    gross_notional_usd, opened_at, created_at
                )
                values (
                    %s, %s, 'paper',
                    'VENUE/USD', 'buy', 1, 100,
                    0.4, 0.05, 'paper', true,
                    100, %s, %s
                )
                returning id
                """,
                (
                    agent_id,
                    entry_decision_id,
                    opened_at,
                    opened_at,
                ),
            )
            buy_trade_id = (await cur.fetchone())["id"]

            await cur.execute(
                """
                insert into public.trades (
                    agent_id, decision_id, exchange,
                    symbol, side, quantity, average_price,
                    realized_pnl_usd,
                    exchange_fee_usd, slippage_cost_usd,
                    execution_mode, simulated,
                    gross_notional_usd, opened_at,
                    closed_at, created_at
                )
                values (
                    %s, %s, 'paper',
                    'VENUE/USD', 'sell', 1, 110,
                    9.56, 0.44, 0.05,
                    'paper', true, 110,
                    %s, %s, %s
                )
                returning id
                """,
                (
                    agent_id,
                    exit_decision_id,
                    closed_at,
                    closed_at,
                    closed_at,
                ),
            )
            sell_trade_id = (await cur.fetchone())["id"]

        await conn.commit()

        await repository.save_trade_learning_outcome(
            {
                "closing_trade_id": str(sell_trade_id),
                "agent_id": str(agent_id),
                "symbol": "VENUE/USD",
                "entry_trade_ids": [str(buy_trade_id)],
                "exit_trade_ids": [str(sell_trade_id)],
                "entry_decision_ids": [
                    str(entry_decision_id)
                ],
                "exit_decision_ids": [
                    str(exit_decision_id)
                ],
                "opened_at": opened_at.isoformat(),
                "closed_at": closed_at.isoformat(),
                "holding_minutes": 60,
                "quantity_bought": "1",
                "quantity_sold": "1",
                "average_entry_price_usd": "100",
                "average_exit_price_usd": "110",
                "entry_cash_out_usd": "100.40",
                "exit_cash_in_usd": "109.56",
                "net_trade_pnl_usd": "9.16",
                "net_return_pct": "9.1235",
                "raw_return_pct": "10",
                "benchmark_return_pct": "8",
                "excess_return_pct": "1.1235",
                "benchmark_start_price_usd": "100",
                "benchmark_end_price_usd": "108",
                "benchmark_start_at": opened_at.isoformat(),
                "benchmark_end_at": closed_at.isoformat(),
                "return_attribution_available": True,
                "return_attribution_version": (
                    "trade-outcome-attribution-v1"
                ),
                "exchange_fee_usd": "0.84",
                "slippage_cost_usd": "0.10",
                "mfe_pct": "10",
                "mae_pct": "1",
                "path_data_available": True,
                "outcome": "win",
                "entry_market_regime": {},
                "entry_strategy_snapshot": {},
                "entry_genome": {"lineage": lineage},
                "exit_reason": "approved_exit",
                "entry_ai_cost_usd": "0.10",
                "ai_cost_scope": "entry_cycles_only",
                "economic_pnl_after_entry_ai_cost_usd": "9.06",
            }
        )

        profile = OKXAdapter().profile(
            liquidity_mode="taker"
        )
        pending = (
            await repository.get_pending_paper_venue_shadow_outcomes(
                venue=profile.venue,
                profile_version=profile.profile_version,
                liquidity_mode=profile.liquidity_mode,
                limit=100,
            )
        )
        source = next(
            row
            for row in pending
            if row["symbol"] == "VENUE/USD"
        )

        assert source["source_market_exchange"] == "kraken"
        assert source["market_entry_price_usd"] == Decimal("99.95")
        assert source["market_exit_price_usd"] == Decimal("110.05")
        assert source["entry_notional_usd"] == Decimal("100")

        shadow = simulate_closed_long_episode(
            trade_learning_outcome_id=str(
                source["trade_learning_outcome_id"]
            ),
            symbol=source["symbol"],
            source_market_exchange=source[
                "source_market_exchange"
            ],
            market_entry_price_usd=source[
                "market_entry_price_usd"
            ],
            market_exit_price_usd=source[
                "market_exit_price_usd"
            ],
            entry_notional_usd=source[
                "entry_notional_usd"
            ],
            entry_ai_cost_usd=source[
                "entry_ai_cost_usd"
            ],
            actual_entry_cash_out_usd=source[
                "actual_entry_cash_out_usd"
            ],
            actual_economic_pnl_usd=source[
                "actual_economic_pnl_usd"
            ],
            profile=profile,
        )
        await repository.save_paper_venue_shadow_outcome(
            shadow
        )

        summary = await repository.get_paper_venue_shadow_summary(
            venue=profile.venue,
            profile_version=profile.profile_version,
            liquidity_mode=profile.liquidity_mode,
        )
        assert int(summary["samples"]) >= 1

        pending_after = (
            await repository.get_pending_paper_venue_shadow_outcomes(
                venue=profile.venue,
                profile_version=profile.profile_version,
                liquidity_mode=profile.liquidity_mode,
                limit=100,
            )
        )
        assert all(
            row["symbol"] != "VENUE/USD"
            for row in pending_after
        )
    finally:
        if agent_id is not None:
            async with conn.cursor() as cur:
                await cur.execute(
                    "delete from public.agents where id = %s",
                    (agent_id,),
                )
            await conn.commit()
        await conn.close()
