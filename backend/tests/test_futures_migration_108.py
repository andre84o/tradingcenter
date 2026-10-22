"""Migration 108: futures PAPER execution schema (additive, SPOT-safe)."""
import asyncio
import os
import re
from datetime import datetime, timedelta, timezone
from pathlib import Path
from uuid import uuid4

import pytest
from psycopg import AsyncConnection, errors
from psycopg.rows import dict_row

MIGRATION = Path("postgres/migrations/108_futures_paper_execution.sql")
DATABASE_URL = os.getenv("TEST_DATABASE_URL")
pg = pytest.mark.skipif(not DATABASE_URL, reason="TEST_DATABASE_URL is not configured")
NEW_CONSTRAINTS = (
    "paper_accounts_insolvency_deficit_check",
    "paper_positions_spot_futures_columns_check",
    "paper_positions_futures_currency_check",
    "execution_orders_origin_check",
    "execution_orders_decision_identity_check",
    "execution_orders_request_fingerprint_check",
    "execution_fills_origin_check",
    "execution_fills_decision_identity_check",
    "execution_fills_native_columns_check",
)


def test_manifest_lists_migration_after_107():
    manifest = [
        line.strip()
        for line in Path("postgres/migrations/manifest.txt").read_text().splitlines()
        if line.strip() and not line.startswith("#")
    ]
    index = manifest.index(MIGRATION.name)
    assert manifest[index - 1] == "107_futures_market_type_and_trading_permissions.sql"


def test_migration_is_additive():
    sql = MIGRATION.read_text().lower()
    assert sql.strip().startswith("--") and "begin;" in sql and sql.rstrip().endswith("commit;")
    for forbidden in (
        "update public.", "delete from", "drop table", "drop column",
        "truncate", "live_trading", "not valid",
    ):
        assert forbidden not in sql, forbidden
    # The only column change is decision_id becoming nullable (CHECK-bound).
    assert re.findall(r"alter column (\w+) (\w+ \w+ \w+)", sql) == [
        ("decision_id", "drop not null"),
        ("decision_id", "drop not null"),
    ]
    # execution_fills keeps its non-negative USD fee CHECK (rebate = 0 there).
    assert "exchange_fee_usd_check" not in sql


class _Rollback(Exception):
    pass


async def _connect():
    assert DATABASE_URL is not None
    return await AsyncConnection.connect(DATABASE_URL, row_factory=dict_row)


async def _expect_error(conn, sql, params, error=errors.CheckViolation, match=None):
    try:
        async with conn.transaction():
            await conn.execute(sql, params)
    except error as exc:
        if match:
            assert match in str(exc), str(exc)
        return
    raise AssertionError(f"expected {error.__name__}: {sql}")


def _run(coro):
    with pytest.raises(_Rollback):
        asyncio.run(coro)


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
    decision = (await (await conn.execute(
        "insert into public.agent_decisions (agent_id, symbol, action) values (%s, 'BTC/USD', 'buy') returning id",
        (agent_id,),
    )).fetchone())["id"]
    return agent_id, decision


@pg
def test_constraints_are_validated_against_existing_rows():
    async def body():
        async with await _connect() as conn:
            rows = await (await conn.execute(
                "select conname, convalidated from pg_constraint where conname = any(%s)",
                (list(NEW_CONSTRAINTS),),
            )).fetchall()
        assert {row["conname"] for row in rows} == set(NEW_CONSTRAINTS)
        assert all(row["convalidated"] for row in rows)

    asyncio.run(body())


@pg
def test_spot_rows_written_the_pre_108_way_stay_valid():
    async def body():
        async with await _connect() as conn:
            async with conn.transaction():
                agent_id, decision = await _fixture(conn)
                account = await (await conn.execute(
                    "select insolvency_deficit_usd, futures_funding_usd from public.paper_accounts where agent_id = %s",
                    (agent_id,),
                )).fetchone()
                assert account == {"insolvency_deficit_usd": 0, "futures_funding_usd": 0}
                episode = (await (await conn.execute(
                    "insert into public.position_episodes (agent_id, symbol, opened_at) values (%s, 'BTC/USD', now()) returning id",
                    (agent_id,),
                )).fetchone())["id"]
                await conn.execute(
                    """
                    insert into public.paper_positions (
                      agent_id, symbol, quantity, average_entry_price_usd, max_exit_at, position_episode_id
                    ) values (%s, 'BTC/USD', 0.001, 100000, now() + interval '1 hour', %s)
                    """,
                    (agent_id, episode),
                )
                order = (await (await conn.execute(
                    """
                    insert into public.execution_orders (
                      decision_id, agent_id, position_episode_id, exchange, symbol, side,
                      execution_mode, simulated, requested_quantity, requested_notional_usd, status
                    ) values (%s, %s, %s, 'paper', 'BTC/USD', 'buy', 'paper', true, 0.001, 100, 'filled')
                    returning id, origin, request_fingerprint
                    """,
                    (decision, agent_id, episode),
                )).fetchone())
                assert order["origin"] == "agent_decision" and order["request_fingerprint"] is None
                await conn.execute(
                    """
                    insert into public.execution_fills (
                      order_id, decision_id, agent_id, position_episode_id, exchange, symbol, side,
                      quantity, fill_price_usd, gross_notional_usd, filled_at
                    ) values (%s, %s, %s, %s, 'paper', 'BTC/USD', 'buy', 0.001, 100000, 100, now())
                    """,
                    (order["id"], decision, agent_id, episode),
                )
                # SPOT rows still need a decision and cannot carry futures fields.
                await _expect_error(
                    conn,
                    """
                    insert into public.execution_orders (
                      decision_id, agent_id, exchange, symbol, side, execution_mode, simulated,
                      requested_quantity, requested_notional_usd, status
                    ) values (null, %s, 'paper', 'BTC/USD', 'buy', 'paper', true, 1, 1, 'submitted')
                    """,
                    (agent_id,), match="decision_identity",
                )
                await _expect_error(
                    conn,
                    """
                    insert into public.execution_orders (
                      decision_id, agent_id, exchange, symbol, side, execution_mode, simulated,
                      requested_quantity, requested_notional_usd, status, origin
                    ) values (%s, %s, 'paper', 'BTC/USD', 'sell', 'paper', true, 1, 1, 'submitted', 'liquidation')
                    """,
                    (decision, agent_id), match="origin_check",
                )
                await _expect_error(
                    conn,
                    "update public.paper_positions set price_currency = 'USD' where agent_id = %s",
                    (agent_id,), match="spot_futures_columns",
                )
                await _expect_error(
                    conn,
                    "update public.execution_fills set fee_native = 0 where order_id = %s",
                    (order["id"],), match="native_columns",
                )
                await _expect_error(
                    conn,
                    "update public.paper_accounts set insolvency_deficit_usd = -1 where agent_id = %s",
                    (agent_id,),
                )
                raise _Rollback

    _run(body())


@pg
def test_futures_rows_need_currencies_and_fills_carry_order_identity():
    async def body():
        async with await _connect() as conn:
            async with conn.transaction():
                agent_id, decision = await _fixture(conn)
                episode = (await (await conn.execute(
                    """
                    insert into public.position_episodes (
                      agent_id, symbol, opened_at, market_type, position_side, venue, instrument_id
                    ) values (%s, 'BTC/USD:XPERP', now(), 'FUTURES', 'SHORT', 'okx', 'I') returning id
                    """,
                    (agent_id,),
                )).fetchone())["id"]
                position_sql = """
                    insert into public.paper_positions (
                      agent_id, symbol, quantity, average_entry_price_usd, max_exit_at,
                      position_episode_id, market_type, position_side, venue, instrument_id,
                      contract_quantity, contract_size, leverage, initial_margin_usd,
                      maintenance_margin_usd, instrument_metadata_fingerprint,
                      price_currency, settle_currency, average_entry_price_native,
                      liquidation_price_usd, liquidation_price_native
                    ) values (%s, 'BTC/USD:XPERP', 0.001, 100000, now() + interval '1 hour', %s,
                      'FUTURES', 'SHORT', 'okx', 'I', 1, 0.001, 2, 50, 1, 'f', %s, 'USDC', %s, %s, %s)
                """
                await _expect_error(conn, position_sql, (agent_id, episode, None, 100000, None, None))
                await _expect_error(conn, position_sql, (agent_id, episode, "USD", None, None, None))
                # A USDC price is never stored as a USD liquidation price.
                await _expect_error(conn, position_sql, (agent_id, episode, "USDC", 100000, 150000, 150000))
                await _expect_error(conn, position_sql, (agent_id, episode, "USD", 100000, 150000, None))
                await conn.execute(position_sql, (agent_id, episode, "USDC", 100000, None, 150000))

                order_sql = """
                    insert into public.execution_orders (
                      decision_id, agent_id, position_episode_id, exchange, symbol, side,
                      execution_mode, simulated, requested_quantity, requested_notional_usd, status,
                      market_type, position_side, position_effect, reduce_only, venue,
                      instrument_id, contract_quantity, leverage, origin, request_fingerprint
                    ) values (%s, %s, %s, 'paper_futures', 'BTC/USD:XPERP', %s, 'paper', true,
                      0.001, 100, 'submitted', 'FUTURES', 'SHORT', %s, %s, 'okx', 'I', 1, 2, %s, %s)
                    returning id
                """
                fp = "a" * 64
                await _expect_error(conn, order_sql, (decision, agent_id, episode, "sell", "OPEN", False, "agent_decision", None))
                await _expect_error(conn, order_sql, (None, agent_id, episode, "sell", "OPEN", False, "agent_decision", fp))
                await _expect_error(conn, order_sql, (None, agent_id, episode, "sell", "OPEN", False, "liquidation", fp))
                liquidation = (await (await conn.execute(
                    order_sql, (None, agent_id, episode, "buy", "CLOSE", True, "liquidation", fp),
                )).fetchone())["id"]
                fill_sql = """
                    insert into public.execution_fills (
                      order_id, decision_id, agent_id, position_episode_id, exchange, symbol, side,
                      quantity, fill_price_usd, gross_notional_usd, exchange_fee_usd, filled_at,
                      market_type, position_side, position_effect, reduce_only, venue,
                      instrument_id, contract_quantity, origin, liquidity_role, price_currency,
                      settle_currency, fill_price_native, fee_native
                    ) values (%s, %s, %s, %s, 'paper_futures', 'BTC/USD:XPERP', 'buy', 0.001,
                      100000, 100, %s, now(), 'FUTURES', 'SHORT', 'CLOSE', true, 'okx', 'I', 1,
                      %s, %s, 'USD', 'USD', 100000, %s)
                """
                # Fill must match its order's identity (origin/decision).
                await _expect_error(
                    conn, fill_sql,
                    (liquidation, decision, agent_id, episode, 0, "agent_decision", "taker", 0.05),
                    error=errors.RaiseException, match="identity",
                )
                # A rebate is only for makers and never a positive USD fee.
                await _expect_error(
                    conn, fill_sql,
                    (liquidation, None, agent_id, episode, 0, "liquidation", "taker", -0.01),
                )
                await _expect_error(
                    conn, fill_sql,
                    (liquidation, None, agent_id, episode, 0.01, "liquidation", "maker", -0.01),
                )
                await conn.execute(
                    fill_sql,
                    (liquidation, None, agent_id, episode, 0, "liquidation", "maker", -0.01),
                )
                raise _Rollback

    _run(body())


@pg
def test_ledger_sign_checks_unique_keys_and_append_only():
    async def body():
        async with await _connect() as conn:
            async with conn.transaction():
                agent_id, _ = await _fixture(conn)
                episode = (await (await conn.execute(
                    """
                    insert into public.position_episodes (
                      agent_id, symbol, opened_at, market_type, position_side, venue, instrument_id
                    ) values (%s, 'BTC/USD:XPERP', now(), 'FUTURES', 'LONG', 'okx', 'I') returning id
                    """,
                    (agent_id,),
                )).fetchone())["id"]
                ledger_sql = """
                    insert into public.futures_paper_ledger_entries (
                      agent_id, position_episode_id, symbol, entry_type, amount_usd,
                      amount_native, currency, event_key, details, occurred_at
                    ) values (%s, %s, 'BTC/USD:XPERP', %s, %s, %s, 'USD', %s, %s, now())
                    returning id
                """
                for entry_type, amount in (
                    ("margin_reserve", 0), ("margin_release", 1), ("insolvency_deficit", 0),
                    ("liquidation_fee", 1), ("trading_fee", 1), ("unknown", 0),
                ):
                    await _expect_error(
                        conn, ledger_sql,
                        (agent_id, episode, entry_type, amount, amount, f"k:{uuid4()}", "{}"),
                    )
                await conn.execute(
                    ledger_sql,
                    (agent_id, episode, "trading_fee", 1, 1, f"k:{uuid4()}", '{"liquidity_role": "maker"}'),
                )
                key = f"funding:{episode}:t"
                ledger_id = (await (await conn.execute(
                    ledger_sql, (agent_id, episode, "funding", -1, -1, key, "{}"),
                )).fetchone())["id"]
                await _expect_error(
                    conn, ledger_sql, (agent_id, episode, "funding", -1, -1, key, "{}"),
                    error=errors.UniqueViolation,
                )
                funding_sql = """
                    insert into public.futures_paper_funding_events (
                      agent_id, position_episode_id, symbol, instrument_id, funding_time, side,
                      base_quantity, mark_price_native, funding_rate, amount_settle, amount_usd,
                      settle_currency, ledger_entry_id
                    ) values (%s, %s, 'BTC/USD:XPERP', 'I', %s, 'LONG', 0.01, 100000, 0.0001,
                      -0.1, -0.1, 'USD', %s)
                """
                at = datetime(2026, 10, 22, 16, tzinfo=timezone.utc)
                await conn.execute(funding_sql, (agent_id, episode, at, ledger_id))
                other = (await (await conn.execute(
                    ledger_sql, (agent_id, episode, "funding", -1, -1, f"k:{uuid4()}", "{}"),
                )).fetchone())["id"]
                await _expect_error(
                    conn, funding_sql, (agent_id, episode, at, other), error=errors.UniqueViolation,
                )
                for statement in (
                    "update public.futures_paper_ledger_entries set amount_usd = 0 where agent_id = %s",
                    "delete from public.futures_paper_funding_events where agent_id = %s",
                ):
                    await _expect_error(conn, statement, (agent_id,), error=errors.RaiseException, match="append-only")

                await _expect_error(
                    conn,
                    """
                    insert into public.futures_paper_liquidations (
                      agent_id, position_episode_id, symbol, sequence, kind,
                      trigger_mark_price_native, position_equity_usd, maintenance_margin_usd,
                      contracts_before, contracts_liquidated, order_id
                    ) values (%s, %s, 'BTC/USD:XPERP', 0, 'full', 1, 0, 1, 5, 3, %s)
                    """,
                    (agent_id, episode, uuid4()),
                )
                raise _Rollback

    _run(body())
