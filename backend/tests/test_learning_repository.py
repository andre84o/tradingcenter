import asyncio
import os
from datetime import datetime, timedelta, timezone
from uuid import uuid4

import pytest
from psycopg import AsyncConnection
from psycopg.rows import dict_row

from app.services.learning_repository import (
    PostgresLearningRepository,
)


DATABASE_URL = os.getenv("TEST_DATABASE_URL")

pytestmark = pytest.mark.skipif(
    not DATABASE_URL,
    reason="TEST_DATABASE_URL is not configured",
)


def test_postgres_learning_repository_round_trip() -> None:
    asyncio.run(_exercise_learning_repository())


async def _exercise_learning_repository() -> None:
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
            lineage = f"learning-ci-{uuid4()}"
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

            decision_at = datetime(
                2026,
                9,
                28,
                10,
                0,
                tzinfo=timezone.utc,
            )
            await cur.execute(
                """
                insert into public.agent_decisions (
                    agent_id, symbol, action, confidence,
                    market_snapshot, strategy_score,
                    strategy_snapshot, created_at
                )
                values (
                    %s, 'LEARNING/USD', 'buy', 0.8,
                    '{"price_usd":"100","source":"kraken"}'::jsonb,
                    0.8,
                    '{"agent_genome":{"lineage":"ci"}}'::jsonb,
                    %s
                )
                returning id
                """,
                (agent_id, decision_at),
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
                    %s, 'LEARNING/USD', 'close', 1,
                    '{"price_usd":"110","source":"kraken"}'::jsonb,
                    0,
                    '{}'::jsonb,
                    %s
                )
                returning id
                """,
                (
                    agent_id,
                    decision_at + timedelta(hours=1),
                ),
            )
            exit_decision_id = (await cur.fetchone())["id"]

            await cur.execute(
                """
                insert into public.market_candles (
                    exchange, symbol, interval_minutes,
                    open_time, open, high, low, close,
                    vwap, volume_base, trade_count
                )
                values (
                    'kraken', 'LEARNING/USD', 1,
                    %s, 100, 102, 99, 101,
                    100.5, 1, 1
                )
                on conflict do nothing
                """,
                (decision_at,),
            )

            await cur.execute(
                """
                insert into public.trades (
                    agent_id, decision_id, exchange,
                    symbol, side, quantity, average_price,
                    exchange_fee_usd, slippage_cost_usd,
                    execution_mode, simulated,
                    gross_notional_usd, opened_at,
                    created_at
                )
                values (
                    %s, %s, 'paper',
                    'LEARNING/USD', 'buy', 1, 100,
                    0.4, 0.05, 'paper', true,
                    100, %s, %s
                )
                returning id
                """,
                (
                    agent_id,
                    entry_decision_id,
                    decision_at,
                    decision_at,
                ),
            )
            buy_trade_id = (await cur.fetchone())["id"]

            closed_at = decision_at + timedelta(hours=1)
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
                    'LEARNING/USD', 'sell', 1, 110,
                    9.56,
                    0.44, 0.05, 'paper', true,
                    110, %s, %s, %s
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

        pending = await repository.get_pending_decisions(
            horizon_minutes=15,
            now=decision_at + timedelta(minutes=20),
            limit=10,
        )
        assert any(
            str(row["id"]) == str(entry_decision_id)
            for row in pending
        )

        await repository.save_forward_outcome(
            {
                "decision_id": str(entry_decision_id),
                "agent_id": str(agent_id),
                "symbol": "LEARNING/USD",
                "horizon_minutes": 15,
                "decision_at": decision_at.isoformat(),
                "reference_price_usd": "100",
                "horizon_at": (
                    decision_at
                    + timedelta(minutes=15)
                ).isoformat(),
                "horizon_close_time": (
                    decision_at
                    + timedelta(minutes=15)
                ).isoformat(),
                "horizon_close_price_usd": "101",
                "forward_return_pct": "1",
                "action_aligned_return_pct": "1",
                "action_alignment_semantics": "test",
                "mfe_pct": "2",
                "mae_pct": "1",
                "future_direction": "up",
                "candle_samples": 15,
                "barrier_outcomes": {},
                "market_regime": {},
                "strategy_snapshot": {},
            }
        )

        await repository.save_trade_learning_outcome(
            {
                "closing_trade_id": str(sell_trade_id),
                "agent_id": str(agent_id),
                "symbol": "LEARNING/USD",
                "entry_trade_ids": [str(buy_trade_id)],
                "exit_trade_ids": [str(sell_trade_id)],
                "entry_decision_ids": [
                    str(entry_decision_id)
                ],
                "exit_decision_ids": [
                    str(exit_decision_id)
                ],
                "opened_at": decision_at.isoformat(),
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
                "benchmark_start_at": decision_at.isoformat(),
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
                "entry_genome": {"lineage": "ci"},
                "exit_reason": "approved_exit",
                "entry_ai_cost_usd": "0",
                "ai_cost_scope": "entry_cycles_only",
                "economic_pnl_after_entry_ai_cost_usd": "9.16",
            }
        )

        existing = (
            await repository.get_existing_closing_trade_ids()
        )
        assert str(sell_trade_id) in existing
    finally:
        if agent_id is not None:
            async with conn.cursor() as cur:
                await cur.execute(
                    "delete from public.agents where id = %s",
                    (agent_id,),
                )
            await conn.commit()
        await conn.close()
