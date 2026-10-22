"""PostgreSQL repository methods for migration 107 (production backend)."""
import asyncio
import os
from datetime import datetime, timezone
from decimal import Decimal
from uuid import uuid4

import pytest
from psycopg import AsyncConnection

from app.domain.trading import MarketType, PositionSide
from app.services.colony_repository import ColonyRepositoryError, SupabaseColonyRepository
from app.services.market_data.okx_futures import (
    FundingObservation,
    FundingStatus,
    FuturesMarketSnapshot,
    parse_instrument,
)
from app.services.postgres_repositories import (
    PostgresColonyRepository,
    PostgresFuturesMarketRepository,
)
from app.services.trading_permissions import AgentTradingPermissions

DATABASE_URL = os.getenv("TEST_DATABASE_URL")
pg = pytest.mark.skipif(not DATABASE_URL, reason="TEST_DATABASE_URL is not configured")
NOW = datetime(2026, 10, 22, 12, 0, tzinfo=timezone.utc)
ROW = {
    "instType": "FUTURES", "instId": f"BTC-USD_UM_XPERP-T{uuid4().hex[:8]}",
    "instFamily": "BTC-USD_UM", "ruleType": "xperp", "state": "live",
    "ctType": "linear", "ctVal": "0.001", "ctValCcy": "BTC", "settleCcy": "USDC",
    "tickSz": "0.5", "lotSz": "1", "minSz": "1", "lever": "20",
}


def test_supabase_backend_never_grants_futures():
    repository = SupabaseColonyRepository.__new__(SupabaseColonyRepository)
    permissions = asyncio.run(repository.get_agent_trading_permissions("a"))
    assert permissions.futures_enabled is False
    assert permissions.allowed_market_types == {MarketType.SPOT}


async def _cleanup(agent_id):
    async with await AsyncConnection.connect(DATABASE_URL) as conn:
        await conn.execute(
            "alter table public.agent_trading_permissions disable trigger agent_trading_permissions_guard"
        )
        await conn.execute(
            "alter table public.agent_trading_permission_events disable trigger agent_trading_permission_events_append_only"
        )
        await conn.execute("delete from public.agent_trading_permission_events where agent_id = %s", (agent_id,))
        await conn.execute("delete from public.agent_trading_permissions where agent_id = %s", (agent_id,))
        await conn.execute(
            "alter table public.agent_trading_permissions enable trigger agent_trading_permissions_guard"
        )
        await conn.execute(
            "alter table public.agent_trading_permission_events enable trigger agent_trading_permission_events_append_only"
        )
        await conn.execute("delete from public.paper_accounts where agent_id = %s", (agent_id,))
        await conn.execute("delete from public.agents where id = %s", (agent_id,))
        await conn.commit()


@pg
def test_permissions_round_trip_with_optimistic_versioning():
    agent_id = uuid4()

    async def body():
        async with await AsyncConnection.connect(DATABASE_URL) as conn:
            await conn.execute(
                """
                insert into public.agents (
                  id, lineage, model_provider, model_name, birth_capital_usd,
                  gross_equity_usd, net_equity_usd, peak_net_equity_usd
                ) values (%s, 'momentum-day', 'python', 'weighted', 100, 100, 100, 100)
                """,
                (agent_id,),
            )
            await conn.commit()
        repository = PostgresColonyRepository(database_url=DATABASE_URL)
        default = await repository.get_agent_trading_permissions(agent_id)
        assert default.version == 0 and not default.futures_enabled
        enabled = AgentTradingPermissions(
            agent_id=str(agent_id),
            futures_enabled=True,
            allowed_market_types=frozenset({MarketType.SPOT, MarketType.FUTURES}),
            allowed_directions=frozenset({PositionSide.LONG, PositionSide.SHORT}),
            allowed_futures_symbols=frozenset({"BTC/USD:XPERP"}),
            max_leverage=Decimal("1"),
            max_position_notional_usd=Decimal("25"),
            max_margin_utilization_pct=Decimal("0.25"),
        )
        row = await repository.set_agent_trading_permissions(
            permissions=enabled, expected_version=0, actor="test", reason="enable",
        )
        assert row["version"] == 1
        stored = await repository.get_agent_trading_permissions(agent_id)
        assert stored.futures_enabled and stored.version == 1
        assert stored.allowed_directions == {PositionSide.LONG, PositionSide.SHORT}
        with pytest.raises(ColonyRepositoryError, match="expected version 0"):
            await repository.set_agent_trading_permissions(
                permissions=enabled, expected_version=0, actor="test", reason="again",
            )
        disabled = AgentTradingPermissions(agent_id=str(agent_id))
        row = await repository.set_agent_trading_permissions(
            permissions=disabled, expected_version=1, actor="test", reason="disable",
        )
        assert row["version"] == 2
        assert not (await repository.get_agent_trading_permissions(agent_id)).futures_enabled
        listed = [item for item in await repository.list_agent_trading_permissions() if item["agent_id"] == agent_id]
        assert listed and listed[0]["version"] == 2

    try:
        asyncio.run(body())
    finally:
        asyncio.run(_cleanup(agent_id))


@pg
def test_futures_snapshots_are_persisted_idempotently():
    repository = PostgresFuturesMarketRepository(database_url=DATABASE_URL)
    spec = parse_instrument("BTC/USD:XPERP", ROW)

    async def body():
        first = await repository.save_futures_instrument_snapshot(spec.snapshot_row(observed_at=NOW))
        second = await repository.save_futures_instrument_snapshot(spec.snapshot_row(observed_at=NOW))
        assert first == second
        snapshot = FuturesMarketSnapshot(
            internal_symbol="BTC/USD:XPERP", instrument_id=spec.instrument_id,
            price_currency=spec.price_currency, mark_price=Decimal("100000"),
            mark_observed_at=NOW, index_price=None, index_observed_at=None,
            last_price=Decimal("100001"), bid_price=Decimal("99995"),
            ask_price=Decimal("100005"), quote_observed_at=NOW,
            funding=FundingObservation(FundingStatus.NO_RATE_PUBLISHED), observed_at=NOW,
        )
        market_id = await repository.save_futures_market_snapshot(
            snapshot.snapshot_row(quality={"usable": True})
        )
        assert market_id > 0
        async with await AsyncConnection.connect(DATABASE_URL) as conn:
            await conn.execute("delete from public.futures_market_snapshots where id = %s", (market_id,))
            await conn.execute("delete from public.futures_instrument_snapshots where id = %s", (first,))
            await conn.commit()

    asyncio.run(body())
