import asyncio
import os
import re
from datetime import datetime, timedelta, timezone
from decimal import Decimal
from pathlib import Path
from uuid import uuid4

import pytest
from psycopg import AsyncConnection, errors
from psycopg.rows import dict_row

from app.domain.trading import order_side_for, PositionEffect, PositionSide
from app.services.trading_permissions import FUTURES_LEVERAGE_HARD_CAP

MIGRATION = Path("postgres/migrations/107_futures_market_type_and_trading_permissions.sql")
DATABASE_URL = os.getenv("TEST_DATABASE_URL")
pg = pytest.mark.skipif(not DATABASE_URL, reason="TEST_DATABASE_URL is not configured")


def test_manifest_lists_migration_after_106():
    manifest = [
        line.strip()
        for line in Path("postgres/migrations/manifest.txt").read_text().splitlines()
        if line.strip() and not line.startswith("#")
    ]
    index = manifest.index(MIGRATION.name)
    assert manifest[index - 1] == "106_autonomous_trader_independent_cycles.sql"


def test_migration_is_additive_and_never_reclassifies_history():
    sql = MIGRATION.read_text().lower()
    assert sql.strip().startswith("--") and "begin;" in sql and sql.rstrip().endswith("commit;")
    for forbidden in (
        "update public.", "delete from", "drop table", "drop column",
        "truncate", "alter column", "live_trading",
    ):
        assert forbidden not in sql, forbidden
    # Legacy rows get the only market they ever had.
    # positions, episodes, orders, fills, trades
    assert sql.count("market_type text not null default 'spot'") == 5
    assert "position_effect text,\n" in sql


def test_leverage_ceiling_matches_application_cap():
    sql = MIGRATION.read_text()
    match = re.search(r"max_leverage >= 1 and max_leverage <= (\d+)", sql)
    assert match and Decimal(match.group(1)) == FUTURES_LEVERAGE_HARD_CAP


def test_sql_order_side_rule_matches_domain_mapping():
    # The SQL CHECK says: buy iff (LONG) == (effect adds exposure).
    for side in PositionSide:
        for effect in PositionEffect:
            adds = effect in {PositionEffect.OPEN, PositionEffect.INCREASE}
            sql_side = "BUY" if (side is PositionSide.LONG) == adds else "SELL"
            assert order_side_for(side, effect).value == sql_side


class _Rollback(Exception):
    pass


async def _agent(conn) -> str:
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
        """
        insert into public.paper_accounts (agent_id, cash_balance_usd)
        values (%s, 100)
        on conflict (agent_id) do nothing
        """,
        (agent_id,),
    )
    return str(agent_id)


async def _expect_error(conn, sql, params, error=errors.CheckViolation, match=None):
    try:
        async with conn.transaction():
            await conn.execute(sql, params)
    except error as exc:
        if match:
            assert match in str(exc)
        return
    raise AssertionError(f"expected {error.__name__}: {sql}")


async def _episode(conn, agent_id, symbol, *, market="SPOT", side="LONG", venue=None, instrument=None):
    cur = await conn.execute(
        """
        insert into public.position_episodes (
          agent_id, symbol, opened_at, market_type, position_side, venue, instrument_id
        ) values (%s, %s, now(), %s, %s, %s, %s)
        returning id
        """,
        (agent_id, symbol, market, side, venue, instrument),
    )
    return (await cur.fetchone())["id"]


def _run(coro):
    with pytest.raises(_Rollback):
        asyncio.run(coro)


async def _connect():
    assert DATABASE_URL is not None
    return await AsyncConnection.connect(DATABASE_URL, row_factory=dict_row)


@pg
def test_legacy_rows_default_to_spot_long_and_spot_cannot_be_short():
    async def body():
        async with await _connect() as conn:
            async with conn.transaction():
                agent_id = await _agent(conn)
                episode = await _episode(conn, agent_id, "BTC/USD")
                exit_at = datetime.now(timezone.utc) + timedelta(hours=1)
                await conn.execute(
                    """
                    insert into public.paper_positions (
                      agent_id, symbol, quantity, average_entry_price_usd,
                      max_exit_at, position_episode_id
                    ) values (%s, 'BTC/USD', 0.01, 100000, %s, %s)
                    """,
                    (agent_id, exit_at, episode),
                )
                row = await (await conn.execute(
                    "select market_type, position_side, venue, leverage from public.paper_positions where agent_id = %s",
                    (agent_id,),
                )).fetchone()
                assert row == {"market_type": "SPOT", "position_side": "LONG", "venue": None, "leverage": None}
                await _expect_error(
                    conn,
                    "update public.paper_positions set position_side = 'SHORT' where agent_id = %s",
                    (agent_id,),
                )
                await _expect_error(
                    conn,
                    "update public.paper_positions set leverage = 2 where agent_id = %s",
                    (agent_id,),
                )
                trade = await (await conn.execute(
                    """
                    insert into public.trades (agent_id, exchange, symbol, side, quantity)
                    values (%s, 'paper', 'BTC/USD', 'sell', 0.01)
                    returning market_type, position_side, position_effect, reduce_only
                    """,
                    (agent_id,),
                )).fetchone()
                assert trade == {
                    "market_type": "SPOT", "position_side": "LONG",
                    "position_effect": None, "reduce_only": False,
                }
                raise _Rollback

    _run(body())


@pg
def test_futures_positions_need_their_own_symbol_venue_and_contract_fields():
    async def body():
        async with await _connect() as conn:
            async with conn.transaction():
                agent_id = await _agent(conn)
                exit_at = datetime.now(timezone.utc) + timedelta(hours=1)
                # A futures episode cannot use the Kraken spot symbol.
                await _expect_error(
                    conn,
                    """
                    insert into public.position_episodes (
                      agent_id, symbol, opened_at, market_type, position_side, venue, instrument_id
                    ) values (%s, 'BTC/USD', now(), 'FUTURES', 'SHORT', 'okx', 'BTC-USD_UM_XPERP-310404')
                    """,
                    (agent_id,),
                )
                episode = await _episode(
                    conn, agent_id, "BTC/USD:XPERP", market="FUTURES", side="SHORT",
                    venue="okx", instrument="BTC-USD_UM_XPERP-310404",
                )
                # Spot and futures positions of one agent coexist on separate rows.
                spot_episode = await _episode(conn, agent_id, "BTC/USD")
                await conn.execute(
                    """
                    insert into public.paper_positions (
                      agent_id, symbol, quantity, average_entry_price_usd, max_exit_at,
                      position_episode_id
                    ) values (%s, 'BTC/USD', 0.01, 100000, %s, %s)
                    """,
                    (agent_id, exit_at, spot_episode),
                )
                futures_insert = """
                    insert into public.paper_positions (
                      agent_id, symbol, quantity, average_entry_price_usd, max_exit_at,
                      position_episode_id, market_type, position_side, venue, instrument_id,
                      contract_quantity, contract_size, leverage, initial_margin_usd,
                      maintenance_margin_usd, liquidation_price_usd, instrument_metadata_fingerprint,
                      price_currency, settle_currency
                    ) values (%s, 'BTC/USD:XPERP', 0.01, 100000, %s, %s, 'FUTURES', 'SHORT',
                              'okx', 'BTC-USD_UM_XPERP-310404', %s, 0.001, 1, 1000, 4, 198000, %s,
                              'USD', 'USDC')
                """
                fingerprint = "a" * 64
                await _expect_error(conn, futures_insert, (agent_id, exit_at, episode, 0, fingerprint))
                await conn.execute(futures_insert, (agent_id, exit_at, episode, 10, fingerprint))
                rows = await (await conn.execute(
                    "select symbol, market_type, position_side from public.paper_positions where agent_id = %s order by symbol",
                    (agent_id,),
                )).fetchall()
                assert rows == [
                    {"symbol": "BTC/USD", "market_type": "SPOT", "position_side": "LONG"},
                    {"symbol": "BTC/USD:XPERP", "market_type": "FUTURES", "position_side": "SHORT"},
                ]
                await _expect_error(
                    conn,
                    "update public.position_episodes set position_side = 'LONG' where id = %s",
                    (episode,),
                    error=errors.RaiseException,
                    match="immutable",
                )
                raise _Rollback

    _run(body())


@pg
def test_order_side_must_match_position_side_and_effect():
    async def body():
        async with await _connect() as conn:
            async with conn.transaction():
                agent_id = await _agent(conn)
                insert = """
                    insert into public.trades (
                      agent_id, exchange, symbol, side, quantity, market_type,
                      position_side, position_effect, reduce_only, venue,
                      instrument_id, contract_quantity, liquidity, fee_bps,
                      settle_currency, settle_realized_pnl, settle_fee,
                      fx_rate_to_usd, fx_side, fx_observed_at, fx_source
                    ) values (%s, 'paper', 'BTC/USD:XPERP', %s, 0.01, 'FUTURES',
                              %s, %s, %s, 'okx', 'BTC-USD_UM_XPERP-310404', 10,
                              'taker', 5, 'USDC', 0, 0.05, 1.0002, 'ask', now(),
                              'kraken_public_USDCUSD')
                """
                # Open SHORT is a sell; close SHORT is a reduce-only buy.
                await conn.execute(insert, (agent_id, "sell", "SHORT", "OPEN", False))
                await conn.execute(insert, (agent_id, "buy", "SHORT", "CLOSE", True))
                await conn.execute(insert, (agent_id, "buy", "LONG", "OPEN", False))
                await conn.execute(insert, (agent_id, "sell", "LONG", "REDUCE", True))
                await _expect_error(conn, insert, (agent_id, "buy", "SHORT", "OPEN", False))
                await _expect_error(conn, insert, (agent_id, "sell", "SHORT", "CLOSE", True))
                await _expect_error(conn, insert, (agent_id, "buy", "SHORT", "CLOSE", False))
                await _expect_error(
                    conn,
                    """
                    insert into public.trades (agent_id, exchange, symbol, side, quantity, market_type)
                    values (%s, 'paper', 'BTC/USD:XPERP', 'sell', 1, 'FUTURES')
                    """,
                    (agent_id,),
                )
                await _expect_error(
                    conn,
                    """
                    insert into public.trades (agent_id, exchange, symbol, side, quantity, position_side)
                    values (%s, 'paper', 'BTC/USD', 'sell', 1, 'SHORT')
                    """,
                    (agent_id,),
                )
                raise _Rollback

    _run(body())


@pg
def test_reserved_margin_can_never_exceed_cash():
    async def body():
        async with await _connect() as conn:
            async with conn.transaction():
                agent_id = await _agent(conn)
                await conn.execute(
                    "update public.paper_accounts set reserved_margin_usd = 40 where agent_id = %s",
                    (agent_id,),
                )
                await _expect_error(
                    conn,
                    "update public.paper_accounts set cash_balance_usd = 30 where agent_id = %s",
                    (agent_id,),
                )
                await _expect_error(
                    conn,
                    "update public.paper_accounts set reserved_margin_usd = -1 where agent_id = %s",
                    (agent_id,),
                )
                raise _Rollback

    _run(body())


@pg
def test_permissions_are_audited_versioned_and_undeletable():
    async def body():
        async with await _connect() as conn:
            async with conn.transaction():
                agent_id = await _agent(conn)
                await conn.execute(
                    """
                    insert into public.agent_trading_permissions (agent_id, updated_by, reason)
                    values (%s, 'test', 'baseline')
                    """,
                    (agent_id,),
                )
                row = await (await conn.execute(
                    "select * from public.agent_trading_permissions where agent_id = %s", (agent_id,),
                )).fetchone()
                assert row["futures_enabled"] is False
                assert row["allowed_market_types"] == ["SPOT"]
                assert row["allowed_directions"] == ["LONG"]
                assert row["max_leverage"] == Decimal("1.000")
                # Enabling futures without caps or symbols is refused.
                await _expect_error(
                    conn,
                    """
                    update public.agent_trading_permissions
                       set futures_enabled = true, version = 2,
                           allowed_market_types = array['SPOT','FUTURES']
                     where agent_id = %s
                    """,
                    (agent_id,),
                )
                await _expect_error(
                    conn,
                    """
                    update public.agent_trading_permissions
                       set allowed_directions = array['LONG','SHORT'], version = 2
                     where agent_id = %s
                    """,
                    (agent_id,),
                )
                await _expect_error(
                    conn,
                    "update public.agent_trading_permissions set max_leverage = 3.5, version = 2 where agent_id = %s",
                    (agent_id,),
                )
                await _expect_error(
                    conn,
                    """
                    update public.agent_trading_permissions
                       set allowed_market_types = array['SPOT','FUTURES'],
                           allowed_futures_symbols = array['BTC/USD'], version = 2
                     where agent_id = %s
                    """,
                    (agent_id,),
                )
                await _expect_error(
                    conn,
                    "update public.agent_trading_permissions set reason = 'skip', version = 5 where agent_id = %s",
                    (agent_id,),
                    error=errors.RaiseException,
                    match="exactly 1",
                )
                await conn.execute(
                    """
                    update public.agent_trading_permissions
                       set futures_enabled = true,
                           allowed_market_types = array['SPOT','FUTURES'],
                           allowed_directions = array['LONG','SHORT'],
                           allowed_futures_symbols = array['BTC/USD:XPERP'],
                           max_leverage = 2,
                           max_position_notional_usd = 25,
                           max_margin_utilization_pct = 0.25,
                           updated_by = 'operator', reason = 'enable', version = 2
                     where agent_id = %s
                    """,
                    (agent_id,),
                )
                events = await (await conn.execute(
                    """
                    select version, actor, reason, previous is null as first,
                           current->>'futures_enabled' as futures
                      from public.agent_trading_permission_events
                     where agent_id = %s order by version
                    """,
                    (agent_id,),
                )).fetchall()
                assert events == [
                    {"version": 1, "actor": "test", "reason": "baseline", "first": True, "futures": "false"},
                    {"version": 2, "actor": "operator", "reason": "enable", "first": False, "futures": "true"},
                ]
                await _expect_error(
                    conn,
                    "delete from public.agent_trading_permissions where agent_id = %s",
                    (agent_id,),
                    error=errors.RaiseException,
                    match="cannot be deleted",
                )
                await _expect_error(
                    conn,
                    "update public.agent_trading_permission_events set reason = 'x' where agent_id = %s",
                    (agent_id,),
                    error=errors.RaiseException,
                    match="append-only",
                )
                await _expect_error(
                    conn,
                    "delete from public.agent_trading_permission_events where agent_id = %s",
                    (agent_id,),
                    error=errors.RaiseException,
                    match="append-only",
                )
                raise _Rollback

    _run(body())


@pg
def test_market_snapshot_requires_rate_iff_published_and_uncrossed_quotes():
    async def body():
        async with await _connect() as conn:
            async with conn.transaction():
                insert = """
                    insert into public.futures_market_snapshots (
                      venue, internal_symbol, instrument_id, price_currency, mark_price,
                      mark_observed_at, bid_price, ask_price, funding_status, funding_rate,
                      source, observed_at
                    ) values ('okx', 'BTC/USD:XPERP', 'BTC-USD_UM_XPERP-310404', 'USD', 100000,
                              now(), %s, %s, %s, %s, 'test', now())
                """
                await conn.execute(insert, (99990, 100010, "no_rate_published", None))
                await conn.execute(insert, (99990, 100010, "rate_published", Decimal("0.0001")))
                await _expect_error(conn, insert, (99990, 100010, "no_rate_published", Decimal("0.0001")))
                await _expect_error(conn, insert, (99990, 100010, "rate_published", None))
                await _expect_error(conn, insert, (100020, 100010, "no_rate_published", None))
                await _expect_error(
                    conn,
                    insert.replace("'BTC/USD:XPERP'", "'BTC/USD'"),
                    (99990, 100010, "no_rate_published", None),
                )
                raise _Rollback

    _run(body())
