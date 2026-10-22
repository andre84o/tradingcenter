import asyncio
import os
from datetime import datetime, timedelta, timezone
from pathlib import Path
from uuid import uuid4

import pytest
from psycopg import AsyncConnection, errors
from psycopg.rows import dict_row

MIGRATION = Path("postgres/migrations/108_futures_paper_execution.sql")
DATABASE_URL = os.getenv("TEST_DATABASE_URL")
pg = pytest.mark.skipif(not DATABASE_URL, reason="TEST_DATABASE_URL is not configured")


def test_manifest_lists_migration_after_107():
    manifest = [
        line.strip()
        for line in Path("postgres/migrations/manifest.txt").read_text().splitlines()
        if line.strip() and not line.startswith("#")
    ]
    index = manifest.index(MIGRATION.name)
    assert manifest[index - 1] == "107_futures_market_type_and_trading_permissions.sql"


def test_migration_is_additive_and_inert_for_spot():
    sql = MIGRATION.read_text().lower()
    assert "begin;" in sql and sql.rstrip().endswith("commit;")
    for forbidden in (
        "update public.", "delete from", "drop table", "drop column",
        "truncate", "alter column", "live_trading", "cumulative_funding_fee_usd",
    ):
        assert forbidden not in sql, forbidden
    # Funding and liquidation idempotency keys.
    assert "unique (position_episode_id, funding_time)" in sql
    assert "unique (position_episode_id, sequence)" in sql


class _Rollback(Exception):
    pass


async def _expect(conn, sql, params, error=errors.CheckViolation, match=None):
    try:
        async with conn.transaction():
            await conn.execute(sql, params)
    except error as exc:
        if match:
            assert match in str(exc)
        return
    raise AssertionError(f"expected {error.__name__}: {sql}")


async def _fixture(conn):
    agent_id = uuid4()
    await conn.execute(
        """
        insert into public.agents (
          id, lineage, model_provider, model_name, birth_capital_usd,
          gross_equity_usd, net_equity_usd, peak_net_equity_usd
        ) values (%s, 'momentum-day', 'python', 'weighted', 100, 100, 100, 100)
        """,
        (agent_id,),
    )
    await conn.execute(
        "insert into public.paper_accounts (agent_id, cash_balance_usd) values (%s, 100) on conflict do nothing",
        (agent_id,),
    )
    episode = (await (await conn.execute(
        """
        insert into public.position_episodes (
          agent_id, symbol, opened_at, market_type, position_side, venue, instrument_id
        ) values (%s, 'BTC/USD:XPERP', now(), 'FUTURES', 'SHORT', 'okx', 'BTC-USD_UM_XPERP-310404')
        returning id
        """,
        (agent_id,),
    )).fetchone())["id"]
    decision = (await (await conn.execute(
        """
        insert into public.agent_decisions (agent_id, symbol, action, market_snapshot, strategy_snapshot)
        values (%s, 'BTC/USD:XPERP', 'close', '{}'::jsonb, '{}'::jsonb) returning id
        """,
        (agent_id,),
    )).fetchone())["id"]
    return agent_id, episode, decision


def _run(coro):
    with pytest.raises(_Rollback):
        asyncio.run(coro)


@pg
def test_spot_rows_keep_working_and_cannot_carry_futures_fields():
    async def body():
        async with await AsyncConnection.connect(DATABASE_URL, row_factory=dict_row) as conn:
            async with conn.transaction():
                agent_id, _, _ = await _fixture(conn)
                row = await (await conn.execute(
                    """
                    insert into public.trades (agent_id, exchange, symbol, side, quantity)
                    values (%s, 'paper', 'BTC/USD', 'buy', 0.01)
                    returning liquidity, fx_rate_to_usd, liquidation
                    """,
                    (agent_id,),
                )).fetchone()
                assert row == {"liquidity": None, "fx_rate_to_usd": None, "liquidation": False}
                await _expect(
                    conn,
                    "insert into public.trades (agent_id, exchange, symbol, side, quantity, fx_rate_to_usd) values (%s, 'paper', 'BTC/USD', 'buy', 1, 1)",
                    (agent_id,),
                )
                account = await (await conn.execute(
                    "select futures_deficit_usd, reserved_margin_usd from public.paper_accounts where agent_id = %s",
                    (agent_id,),
                )).fetchone()
                assert account["futures_deficit_usd"] == 0
                await _expect(
                    conn,
                    "update public.paper_accounts set futures_deficit_usd = -1 where agent_id = %s",
                    (agent_id,),
                )
                raise _Rollback

    _run(body())


@pg
def test_futures_fills_need_explicit_fx_provenance():
    async def body():
        async with await AsyncConnection.connect(DATABASE_URL, row_factory=dict_row) as conn:
            async with conn.transaction():
                agent_id, _, _ = await _fixture(conn)
                insert = """
                    insert into public.trades (
                      agent_id, exchange, symbol, side, quantity, market_type, position_side,
                      position_effect, reduce_only, venue, instrument_id, contract_quantity,
                      liquidity, fee_bps, settle_currency, settle_realized_pnl, settle_fee,
                      fx_rate_to_usd, fx_side, fx_observed_at, fx_source
                    ) values (%s, 'paper', 'BTC/USD:XPERP', 'sell', 0.001, 'FUTURES', 'SHORT',
                              'OPEN', false, 'okx', 'BTC-USD_UM_XPERP-310404', 10,
                              'taker', 5, %s, 0, 0.05, %s, %s, now(), %s)
                """
                await conn.execute(insert, (agent_id, "USDC", 0.9998, "ask", "kraken_public_USDCUSD"))
                await conn.execute(insert, (agent_id, "USD", 1, "identity", "identity"))
                # USDC can never use the identity conversion.
                await _expect(conn, insert, (agent_id, "USDC", 1, "identity", "identity"))
                await _expect(conn, insert, (agent_id, "USDC", None, "ask", "kraken"), error=errors.CheckViolation)
                await _expect(conn, insert, (agent_id, "USDC", 0.9998, "mid", "kraken"))
                raise _Rollback

    _run(body())


@pg
def test_funding_and_liquidation_events_are_unique_and_append_only():
    async def body():
        async with await AsyncConnection.connect(DATABASE_URL, row_factory=dict_row) as conn:
            async with conn.transaction():
                agent_id, episode, decision = await _fixture(conn)
                funding_time = datetime(2026, 10, 22, 16, tzinfo=timezone.utc)
                funding = """
                    insert into public.futures_funding_events (
                      agent_id, position_episode_id, symbol, venue, instrument_id, position_side,
                      funding_time, funding_rate, contracts, mark_price, mark_observed_at,
                      settle_currency, notional_settle, amount_settle, fx_rate_to_usd, fx_side,
                      fx_observed_at, fx_source, amount_usd, margin_before_usd, margin_after_usd,
                      model_version
                    ) values (%s, %s, 'BTC/USD:XPERP', 'okx', 'BTC-USD_UM_XPERP-310404', 'SHORT',
                              %s, 0.0001, 10, 100000, %s, 'USDC', 100, 0.01, 0.9998, 'bid',
                              %s, 'kraken_public_USDCUSD', %s, 20, 20.01, 'futures-paper-funding-v1')
                """
                params = (agent_id, episode, funding_time, funding_time, funding_time, 0.009998)
                await conn.execute(funding, params)
                await _expect(conn, funding, params, error=errors.UniqueViolation)
                # Sign of the USD amount must match the settlement amount.
                await _expect(
                    conn, funding,
                    (agent_id, episode, funding_time + timedelta(hours=8), funding_time, funding_time, -0.01),
                )
                await _expect(
                    conn,
                    "update public.futures_funding_events set amount_usd = 0 where agent_id = %s",
                    (agent_id,),
                    error=errors.RaiseException,
                    match="append-only",
                )
                liquidation = """
                    insert into public.futures_liquidation_events (
                      agent_id, position_episode_id, sequence, decision_id, order_id, symbol,
                      instrument_id, position_side, trigger_mark_price, trigger_mark_observed_at,
                      margin_balance_usd, unrealized_pnl_usd, maintenance_margin_usd,
                      contracts_before, contracts_liquidated, status, model_version
                    ) values (%s, %s, %s, %s, null, 'BTC/USD:XPERP', 'BTC-USD_UM_XPERP-310404',
                              'SHORT', 130000, now(), 20, -19, 1, 10, 0, %s,
                              'futures-paper-liquidation-v1')
                """
                await conn.execute(liquidation, (agent_id, episode, 1, decision, "deferred_no_liquidity"))
                await _expect(
                    conn, liquidation, (agent_id, episode, 1, decision, "deferred_no_liquidity"),
                    error=errors.UniqueViolation,
                )
                # A filled liquidation must reference its order.
                await _expect(conn, liquidation, (agent_id, episode, 2, decision, "filled"))
                await _expect(
                    conn,
                    "delete from public.futures_liquidation_events where agent_id = %s",
                    (agent_id,),
                    error=errors.RaiseException,
                    match="append-only",
                )
                raise _Rollback

    _run(body())
