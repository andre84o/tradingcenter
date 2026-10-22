"""End to end: FuturesPaperService -> Risk Guard -> engine -> PostgreSQL.

Deterministic fixtures (FixtureFuturesMarketData) stand in for OKX; the
repository, engine and risk guard are the real ones. Needs TEST_DATABASE_URL.
"""
import asyncio
import os
from datetime import datetime, timedelta, timezone
from decimal import Decimal
from uuid import UUID, uuid4

import pytest
from psycopg import AsyncConnection
from psycopg.rows import dict_row

from app.config import Settings
from app.domain.futures_paper import BookLevel, FuturesOrderRequest, FuturesQuote, FxQuote
from app.domain.trading import MarketType, PositionEffect, PositionSide
from app.services.futures_paper_service import (
    FixtureFuturesMarketData,
    FundingRateObservation,
    FuturesPaperService,
)
from app.services.market_data.okx_futures import (
    FundingObservation,
    FundingStatus,
    PositionTier,
    parse_instrument,
)
from app.services.paper_futures import build_contract_terms
from app.services.postgres_repositories import PostgresColonyRepository
from app.services.trading_permissions import AgentTradingPermissions

DATABASE_URL = os.getenv("TEST_DATABASE_URL")
pytestmark = pytest.mark.skipif(not DATABASE_URL, reason="TEST_DATABASE_URL is not configured")

D = Decimal
NOW = datetime(2026, 10, 22, 12, 0, tzinfo=timezone.utc)
BTC = "BTC/USD:XPERP"
BTC_ID = "BTC-USD_UM_XPERP-310404"
PUBLIC_BTC = {
    "instType": "FUTURES", "instId": BTC_ID, "instFamily": "BTC-USD_UM_XPERP",
    "ruleType": "xperp", "state": "live", "ctType": "linear", "ctVal": "0.0001",
    "ctValCcy": "BTC", "ctMult": "1", "settleCcy": "USD", "tickSz": "0.1",
    "lotSz": "1", "minSz": "1", "lever": "50", "expTime": "1933056000000",
}
TERMS = build_contract_terms(
    parse_instrument(BTC, PUBLIC_BTC),
    parse_instrument(BTC, {**PUBLIC_BTC, "settleCcy": "USDC", "groupId": "7"}),
    [PositionTier(1, D("0"), D("45000"), D("0.0065"), D("0.02"), D("50"))],
    [{"instType": "FUTURES", "feeGroup": [{"groupId": "7", "maker": "-0.0002", "taker": "-0.0005"}]}],
    FundingObservation(FundingStatus.RATE_PUBLISHED, rate=D("0.0001")),
    operator_funding_model="periodic",
    verified_settle_currencies=frozenset({"USDC"}),
    now=NOW,
)
ENABLED = dict(
    database_backend="postgres",
    database_url=DATABASE_URL or "postgresql://unused/db",
    okx_futures_market_data_enabled=True,
    okx_futures_account_read_enabled=True,
    paper_futures_maintenance_enabled=True,
    okx_futures_funding_model="periodic",
    okx_futures_verified_settle_currencies="USDC",
    okx_readonly_api_key="k", okx_readonly_api_secret="s", okx_readonly_api_passphrase="p",
)


def make_quote(at: datetime, mark: Decimal, *, depth: str = "1000") -> FuturesQuote:
    half = TERMS.tick_size
    bids = tuple(BookLevel(mark - half * (i + 1), D(depth)) for i in range(5))
    asks = tuple(BookLevel(mark + half * i, D(depth)) for i in range(5))
    return FuturesQuote(
        instrument_id=BTC_ID, bid=bids[0].price, ask=asks[0].price,
        quote_observed_at=at, mark=mark, mark_observed_at=at,
        bids=bids, asks=asks, book_observed_at=at,
    )


def make_fx(at: datetime) -> FxQuote:
    return FxQuote("USDC", D("0.9998"), D("1.0002"), at, "kraken_public_USDCUSD")


class Clock:
    def __init__(self, now):
        self.now = now

    def __call__(self):
        return self.now


async def _agent(cash: str = "1000") -> UUID:
    agent_id = uuid4()
    async with await AsyncConnection.connect(DATABASE_URL) as conn:
        await conn.execute(
            """
            insert into public.agents (
              id, lineage, model_provider, model_name, birth_capital_usd,
              gross_equity_usd, net_equity_usd, peak_net_equity_usd
            ) values (%s, 'momentum-day', 'python', 'weighted', %s, %s, %s, %s)
            """,
            (agent_id, cash, cash, cash, cash),
        )
        await conn.execute(
            """
            insert into public.paper_accounts (agent_id, cash_balance_usd) values (%s, %s)
            on conflict (agent_id) do update set cash_balance_usd = excluded.cash_balance_usd
            """,
            (agent_id, cash),
        )
        await conn.commit()
    return agent_id


async def _grant(repository, agent_id: UUID, directions=("LONG", "SHORT")) -> None:
    await repository.set_agent_trading_permissions(
        permissions=AgentTradingPermissions(
            agent_id=str(agent_id),
            futures_enabled=True,
            allowed_market_types=frozenset({MarketType.SPOT, MarketType.FUTURES}),
            allowed_directions=frozenset(PositionSide(d) for d in directions),
            allowed_futures_symbols=frozenset({BTC}),
            max_leverage=D("3"),
            max_position_notional_usd=D("400"),
            max_margin_utilization_pct=D("0.5"),
        ),
        expected_version=0,
        actor="test",
        reason="phase C end-to-end test",
    )


def service(clock, *, enabled=True, **overrides):
    values = dict(ENABLED)
    values["paper_futures_execution_enabled"] = enabled
    values.update(overrides)
    settings = Settings(_env_file=None, **values)
    market = FixtureFuturesMarketData(
        terms={BTC: TERMS},
        quotes={BTC: make_quote(clock.now - timedelta(seconds=1), D("65000"))},
        fx={"USDC": make_fx(clock.now - timedelta(seconds=1))},
    )
    return FuturesPaperService(
        settings=settings,
        repository=PostgresColonyRepository(database_url=DATABASE_URL),
        market_data=market,
        clock=clock,
    ), market


def order(agent_id, side, effect, contracts, leverage="2"):
    return FuturesOrderRequest(
        agent_id=agent_id, symbol=BTC, side=side, effect=effect,
        contracts=D(str(contracts)), leverage=D(leverage),
    )


async def _account(agent_id):
    async with await AsyncConnection.connect(DATABASE_URL, row_factory=dict_row) as conn:
        return await (await conn.execute(
            "select cash_balance_usd, reserved_margin_usd, futures_deficit_usd from public.paper_accounts where agent_id = %s",
            (agent_id,),
        )).fetchone()


async def _count(sql, params):
    async with await AsyncConnection.connect(DATABASE_URL) as conn:
        return (await (await conn.execute(sql, params)).fetchone())[0]


def test_no_permission_or_flag_means_no_futures_entry_but_exits_stay_possible():
    async def body():
        clock = Clock(NOW)
        svc, _ = service(clock)
        agent_id = await _agent()
        # No permission row: today's SPOT/LONG default refuses futures.
        record = await svc.place_order(
            agent_id=agent_id, request=order(agent_id, PositionSide.SHORT, PositionEffect.OPEN, 30),
            decision_id=uuid4(),
        )
        assert record.status == "refused" and record.reason == "futures_not_enabled"
        await _grant(svc.repository, agent_id)
        opened = await svc.place_order(
            agent_id=agent_id, request=order(agent_id, PositionSide.SHORT, PositionEffect.OPEN, 30),
            decision_id=uuid4(),
        )
        assert opened.status == "filled", opened
        # Flag off: no new exposure, but the open position can still be closed.
        off, _ = service(clock, enabled=False)
        refused = await off.place_order(
            agent_id=agent_id, request=order(agent_id, PositionSide.SHORT, PositionEffect.INCREASE, 10),
            decision_id=uuid4(),
        )
        assert refused.status == "refused"
        closed = await off.place_order(
            agent_id=agent_id, request=order(agent_id, PositionSide.SHORT, PositionEffect.CLOSE, 30),
            decision_id=uuid4(),
        )
        assert closed.status == "filled", closed
        account = await _account(agent_id)
        assert account["reserved_margin_usd"] == 0
        assert await svc.repository.get_futures_position(agent_id, BTC) is None

    asyncio.run(body())


def test_short_loses_when_price_rises_and_idempotent_retry_books_once():
    async def body():
        clock = Clock(NOW)
        svc, market = service(clock)
        agent_id = await _agent()
        await _grant(svc.repository, agent_id)
        decision = uuid4()
        first = await svc.place_order(
            agent_id=agent_id, request=order(agent_id, PositionSide.SHORT, PositionEffect.OPEN, 30),
            decision_id=decision,
        )
        again = await svc.place_order(
            agent_id=agent_id, request=order(agent_id, PositionSide.SHORT, PositionEffect.OPEN, 30),
            decision_id=decision,
        )
        assert first.status == "filled" and again.status == "duplicate"
        assert await _count("select count(*) from public.execution_fills where decision_id = %s", (decision,)) == 1
        position = await svc.repository.get_futures_position(agent_id, BTC)
        assert position.side is PositionSide.SHORT and position.contracts == D("30")
        reserved = (await _account(agent_id))["reserved_margin_usd"]
        assert reserved == position.margin_usd > 0
        # Price rises 2 %: the SHORT closes at a loss.
        clock.now = NOW + timedelta(minutes=10)
        market.set_quote(BTC, make_quote(clock.now - timedelta(seconds=1), D("66300")))
        market.set_fx("USDC", make_fx(clock.now - timedelta(seconds=1)))
        closed = await svc.place_order(
            agent_id=agent_id, request=order(agent_id, PositionSide.SHORT, PositionEffect.CLOSE, 30),
            decision_id=uuid4(),
        )
        assert closed.status == "filled"
        assert closed.result.realized_pnl_usd < 0
        account = await _account(agent_id)
        assert account["reserved_margin_usd"] == 0
        assert account["cash_balance_usd"] < D("1000")
        assert account["futures_deficit_usd"] == 0
        report = await svc.repository.reconcile_futures_paper_state(agent_id)
        assert report.get("ok", report.get("clean")) is True, report

    asyncio.run(body())


def test_maintenance_books_funding_once_and_liquidates_once():
    async def body():
        clock = Clock(NOW)
        svc, market = service(clock)
        agent_id = await _agent()
        await _grant(svc.repository, agent_id)
        opened = await svc.place_order(
            agent_id=agent_id, request=order(agent_id, PositionSide.LONG, PositionEffect.OPEN, 30, leverage="3"),
            decision_id=uuid4(),
        )
        assert opened.status == "filled", opened
        funding_time = datetime(2026, 10, 22, 16, tzinfo=timezone.utc)
        clock.now = funding_time + timedelta(seconds=30)
        market.set_quote(BTC, make_quote(clock.now - timedelta(seconds=1), D("65000")))
        market.set_fx("USDC", make_fx(clock.now - timedelta(seconds=1)))
        market.set_funding(BTC, FundingRateObservation(
            funding_time=funding_time, funding_rate=D("0.0001"), mark_price=D("65000"),
            mark_observed_at=funding_time - timedelta(seconds=10), source="fixture",
        ))
        first = await svc.run_maintenance_once()
        second = await svc.run_maintenance_once()
        assert first["funding_applied"] == 1 and second["funding_applied"] == 0
        assert await _count(
            "select count(*) from public.futures_funding_events where agent_id = %s", (agent_id,),
        ) == 1
        position = await svc.repository.get_futures_position(agent_id, BTC)
        assert position.funding_net_usd < 0  # positive rate: LONG pays
        # A crash in price: margin health below maintenance -> liquidation.
        clock.now = funding_time + timedelta(minutes=5)
        market.set_quote(BTC, make_quote(clock.now - timedelta(seconds=1), D("40000")))
        market.set_fx("USDC", make_fx(clock.now - timedelta(seconds=1)))
        liquidated = await svc.run_maintenance_once()
        assert liquidated["liquidations"], liquidated
        assert await svc.repository.get_futures_position(agent_id, BTC) is None
        again = await svc.run_maintenance_once()
        assert not [item for item in again["liquidations"] if item["agent_id"] == str(agent_id)]
        assert await _count(
            "select count(*) from public.futures_liquidation_events where agent_id = %s and status = 'filled'",
            (agent_id,),
        ) == 1
        account = await _account(agent_id)
        assert account["reserved_margin_usd"] == 0
        assert account["cash_balance_usd"] >= 0
        assert account["futures_deficit_usd"] >= 0

    asyncio.run(body())


def test_stale_or_missing_market_data_blocks_new_exposure():
    async def body():
        clock = Clock(NOW)
        svc, market = service(clock)
        agent_id = await _agent()
        await _grant(svc.repository, agent_id)
        market.set_quote(BTC, make_quote(NOW - timedelta(minutes=5), D("65000")))
        stale = await svc.place_order(
            agent_id=agent_id, request=order(agent_id, PositionSide.LONG, PositionEffect.OPEN, 10),
            decision_id=uuid4(),
        )
        assert stale.status == "refused"
        market.set_quote(BTC, make_quote(NOW - timedelta(seconds=1), D("65000")))
        market.set_fx("USDC", make_fx(NOW - timedelta(minutes=10)))
        no_fx = await svc.place_order(
            agent_id=agent_id, request=order(agent_id, PositionSide.LONG, PositionEffect.OPEN, 10),
            decision_id=uuid4(),
        )
        assert no_fx.status == "refused"
        assert (await _account(agent_id))["reserved_margin_usd"] == 0
        assert await _count("select count(*) from public.execution_orders where agent_id = %s", (agent_id,)) == 0

    asyncio.run(body())


def test_short_only_permission_refuses_long_and_leverage_above_three():
    async def body():
        clock = Clock(NOW)
        svc, _ = service(clock)
        agent_id = await _agent()
        await _grant(svc.repository, agent_id, directions=("SHORT",))
        long = await svc.place_order(
            agent_id=agent_id, request=order(agent_id, PositionSide.LONG, PositionEffect.OPEN, 10),
            decision_id=uuid4(),
        )
        assert long.status == "refused" and long.reason == "direction_not_allowed"
        too_much = await svc.place_order(
            agent_id=agent_id, request=order(agent_id, PositionSide.SHORT, PositionEffect.OPEN, 10, leverage="4"),
            decision_id=uuid4(),
        )
        assert too_much.status == "refused"

    asyncio.run(body())
