"""FuturesPaperExecutionEngine end to end against a real PostgreSQL (phase C).

docs/okx-futures-long-short.md, "Futures PAPER execution (phase C)".

The engine runs with the production pieces: PostgresFuturesPaperRepository,
PostgresColonyRepository (permissions, agent facts, valuations, SPOT
exposure) and the deterministic FixtureFuturesMarketDataProvider. Every test
uses its own agent and its own futures symbols/instrument ids, so it never
touches another test's rows; the engine clock is a fixed ``now`` taken at the
start of each test and every fixture timestamp is relative to it.
"""
import asyncio
import os
from dataclasses import replace
from datetime import datetime, timedelta, timezone
from decimal import Decimal
from types import SimpleNamespace
from uuid import uuid4

import pytest
from psycopg import AsyncConnection
from psycopg.rows import dict_row

from app.domain.models import PaperOrderRequest, TradeAction
from app.domain.trading import MarketType, PositionEffect, PositionSide
from app.services import futures_paper_repository as repository_module
from app.services.execution import (
    ExecutionVenueError,
    PaperExecutionVenue,
    create_execution_venue,
)
from app.services.futures_paper_engine import FuturesPaperExecutionEngine
from app.services.futures_paper_market_data import FixtureFuturesMarketDataProvider
from app.services.futures_paper_model import fx_quotes_from_usdc_usd
from app.services.futures_paper_repository import PostgresFuturesPaperRepository
from app.services.futures_paper_types import (
    BookLevel,
    FeeSchedule,
    FuturesExecutionError,
    FuturesMarketInputs,
    FuturesOrderRequest,
    OrderBook,
    OrderOrigin,
    RejectCode,
)
from app.services.market_data.okx_futures import (
    FundingModel,
    FundingObservation,
    FundingStatus,
    FuturesInstrumentSpec,
    FuturesMarketSnapshot,
    PositionTier,
)
from app.services.market_data.paper_usdc_fx import USDCUSDQuote
from app.services.paper import execute_paper_order
from app.services.risk import RiskApproval

D = Decimal
ZERO = D("0")
DATABASE_URL = os.getenv("TEST_DATABASE_URL")
pytestmark = pytest.mark.skipif(
    not DATABASE_URL, reason="TEST_DATABASE_URL is not configured"
)

SPOT_EXCHANGE = "test-futures-engine"
SPOT_PRICE = D("100")
TAKER = D("0.0005")
FEES = FeeSchedule(maker_rate=D("0.0002"), taker_rate=TAKER, source="test")
TIERS = (
    PositionTier(1, D("0"), D("1000"), D("0.01"), D("0.02"), D("50")),
    PositionTier(2, D("1001"), D("100000"), D("0.02"), D("0.05"), D("20")),
)
DEEP_ASKS = [("1000.1", "50"), ("1000.5", "100"), ("1001.0", "1000")]
DEEP_BIDS = [("999.9", "50"), ("999.5", "100"), ("999.0", "1000")]


def settings(**overrides) -> SimpleNamespace:
    values = dict(
        execution_mode="paper",
        live_trading_enabled=False,
        exchange_provider="paper",
        paper_futures_execution_enabled=True,
        # Zero slippage keeps every expected number exact; slippage itself
        # is covered by tests/test_futures_paper_model.py.
        paper_futures_slippage_bps=D("0"),
        paper_futures_reduce_fallback_slippage_bps=D("25"),
        paper_futures_reduce_fallback_max_age_seconds=120,
        paper_futures_fx_max_age_seconds=30,
        paper_futures_funding_mark_max_gap_seconds=300,
        paper_futures_liquidation_fee_rate=D("0"),
        paper_futures_allow_top_of_book_fill=True,
        paper_futures_max_combined_exposure_pct=D("1.0"),
        okx_futures_max_market_age_seconds=10,
        okx_futures_verified_settle_currency_set=frozenset({"USD", "USDC"}),
        okx_futures_funding_model="periodic",
        # The colony guards (off in production) and the P2 price-age limit;
        # the futures add reads the same colony risk snapshot as a SPOT BUY.
        colony_max_daily_loss_pct=D("0"),
        colony_max_total_exposure_pct=D("0"),
        spot_valuation_max_price_age_seconds=120,
    )
    values.update(overrides)
    return SimpleNamespace(**values)


# Market fixtures ----------------------------------------------------------------


class Instrument:
    """One unique futures symbol/instrument per test (no cross-test rows)."""

    def __init__(self, settle: str = "USD") -> None:
        tag = uuid4().hex[:8].upper()
        self.symbol = f"E{tag}/USD:XPERP"
        self.instrument_id = f"E{tag}-USD_UM_XPERP-TEST"
        self.spec = FuturesInstrumentSpec(
            internal_symbol=self.symbol,
            instrument_id=self.instrument_id,
            instrument_family="BTC-USD_UM",  # price currency USD
            rule_type="xperp",
            state="live",
            contract_type="linear",
            contract_value=D("0.01"),
            contract_value_currency="BTC",
            contract_multiplier=D("1"),
            settle_currency=settle,
            tick_size=D("0.1"),
            lot_size=D("1"),
            min_size=D("1"),
            max_leverage=D("50"),
            listed_at=None,
            expires_at=None,
            raw={},
        )

    def market(
        self,
        now: datetime,
        *,
        mark: str = "1000",
        bid: str | None = "999.9",
        ask: str | None = "1000.1",
        mark_age: int = 1,
        quote_age: int = 1,
    ) -> FuturesMarketSnapshot:
        return FuturesMarketSnapshot(
            internal_symbol=self.symbol,
            instrument_id=self.instrument_id,
            price_currency="USD",
            mark_price=D(mark),
            mark_observed_at=now - timedelta(seconds=mark_age),
            index_price=None,
            index_observed_at=None,
            last_price=D(mark),
            bid_price=D(bid) if bid else None,
            ask_price=D(ask) if ask else None,
            quote_observed_at=now - timedelta(seconds=quote_age),
            funding=FundingObservation(
                FundingStatus.RATE_PUBLISHED,
                rate=D("0.0001"),
                next_funding_at=now + timedelta(hours=1),
            ),
            observed_at=now,
        )

    def inputs(
        self,
        now: datetime,
        *,
        market: FuturesMarketSnapshot | None = None,
        bids=None,
        asks=None,
        book_age: int = 1,
        no_book: bool = False,
        **overrides,
    ) -> FuturesMarketInputs:
        book = None
        if not no_book:
            book = OrderBook(
                bids=tuple(BookLevel(D(p), D(c)) for p, c in (bids or DEEP_BIDS)),
                asks=tuple(BookLevel(D(p), D(c)) for p, c in (asks or DEEP_ASKS)),
                observed_at=now - timedelta(seconds=book_age),
            )
        values = dict(
            symbol=self.symbol,
            instrument=self.spec,
            market=market or self.market(now),
            order_book=book,
            tiers=TIERS,
            fees=FEES,
            funding_model=FundingModel.PERIODIC_VERIFIED,
            fx={},
            contract_blockers=(),
            as_of=now,
        )
        values.update(overrides)
        return FuturesMarketInputs(**values)


# Database helpers ----------------------------------------------------------------


async def _connect():
    return await AsyncConnection.connect(DATABASE_URL, row_factory=dict_row)


async def _sql(statement: str, params=()) -> None:
    async with await _connect() as conn:
        await conn.execute(statement, params)
        await conn.commit()


async def _one(statement: str, params=()) -> dict | None:
    async with await _connect() as conn:
        return await (await conn.execute(statement, params)).fetchone()


async def _all(statement: str, params=()) -> list[dict]:
    async with await _connect() as conn:
        return await (await conn.execute(statement, params)).fetchall()


# No cooldown by default: most tests open and add within one fixed clock;
# the cooldown itself is covered by its own test (P3).
NO_COOLDOWN = '{"cooldown_minutes": 0}'


async def _create_agent(cash: str, net_equity: str, genome: str = NO_COOLDOWN) -> str:
    agent_id = str(uuid4())
    async with await _connect() as conn:
        await conn.execute(
            """
            insert into public.agents (
              id, lineage, model_provider, model_name, birth_capital_usd,
              gross_equity_usd, net_equity_usd, peak_net_equity_usd, genome
            ) values (%s, 'momentum-day', 'python', 'weighted', %s, %s, %s, %s, %s::jsonb)
            """,
            (agent_id, D(net_equity), D(net_equity), D(net_equity), D(net_equity), genome),
        )
        await conn.execute(
            """
            insert into public.paper_accounts (agent_id, cash_balance_usd)
            values (%s, %s)
            on conflict (agent_id) do update set cash_balance_usd = excluded.cash_balance_usd
            """,
            (agent_id, D(cash)),
        )
        await conn.commit()
    return agent_id


async def _grant(
    agent_id: str,
    symbols: list[str],
    *,
    directions=("LONG", "SHORT"),
    max_leverage: str = "3",
    max_notional: str = "5000",
    max_utilization: str = "0.5",
) -> None:
    """The operator path: one row written directly (no agent/AI writer)."""
    await _sql(
        """
        insert into public.agent_trading_permissions (
          agent_id, futures_enabled, allowed_market_types, allowed_directions,
          allowed_futures_symbols, max_leverage, max_position_notional_usd,
          max_margin_utilization_pct, updated_by, reason
        ) values (%s, true, array['SPOT','FUTURES'], %s, %s, %s, %s, %s,
                  'test-operator', 'engine test')
        """,
        (
            agent_id, list(directions), symbols, D(max_leverage),
            D(max_notional), D(max_utilization),
        ),
    )


async def _revoke(agent_id: str) -> None:
    await _sql(
        """
        update public.agent_trading_permissions
           set futures_enabled = false,
               allowed_market_types = array['SPOT'],
               allowed_directions = array['LONG'],
               allowed_futures_symbols = array[]::text[],
               version = version + 1,
               updated_by = 'test-operator',
               reason = 'revoke'
         where agent_id = %s
        """,
        (agent_id,),
    )


async def _decision(agent_id: str, symbol: str) -> str:
    row = await _one_commit(
        """
        insert into public.agent_decisions (agent_id, symbol, action)
        values (%s, %s, 'hold') returning id
        """,
        (agent_id, symbol),
    )
    return str(row["id"])


async def _one_commit(statement: str, params=()) -> dict:
    async with await _connect() as conn:
        row = await (await conn.execute(statement, params)).fetchone()
        await conn.commit()
    return row


async def _db_mark(
    inst: Instrument,
    *,
    mark: str,
    mark_at: datetime,
    observed_at: datetime | None = None,
    rate: str | None = None,
    next_funding_at: datetime | None = None,
) -> None:
    await _sql(
        """
        insert into public.futures_market_snapshots (
          venue, internal_symbol, instrument_id, price_currency, mark_price,
          mark_observed_at, funding_status, funding_rate, next_funding_at,
          source, observed_at
        ) values ('okx', %s, %s, 'USD', %s, %s, %s, %s, %s, 'test', %s)
        """,
        (
            inst.symbol, inst.instrument_id, D(mark), mark_at,
            "rate_published" if rate is not None else "no_rate_published",
            D(rate) if rate is not None else None, next_funding_at,
            observed_at or mark_at,
        ),
    )


async def _account(agent_id: str) -> dict:
    return await _one(
        "select * from public.paper_accounts where agent_id = %s", (agent_id,)
    )


async def _positions(agent_id: str) -> dict[str, dict]:
    rows = await _all(
        """
        select * from public.paper_positions
         where agent_id = %s and market_type = 'FUTURES'
        """,
        (agent_id,),
    )
    return {row["symbol"]: row for row in rows}


async def _counts(agent_id: str) -> dict[str, int]:
    result = {}
    for name, statement in {
        "orders": "select count(*) as n from public.execution_orders where agent_id = %s",
        "rejected": "select count(*) as n from public.execution_orders where agent_id = %s and status = 'rejected'",
        "fills": "select count(*) as n from public.execution_fills where agent_id = %s",
        "events": "select count(*) as n from public.execution_order_events e join public.execution_orders o on o.id = e.order_id where o.agent_id = %s",
        "ledger": "select count(*) as n from public.futures_paper_ledger_entries where agent_id = %s",
        "positions": "select count(*) as n from public.paper_positions where agent_id = %s and market_type = 'FUTURES'",
        "episodes": "select count(*) as n from public.position_episodes where agent_id = %s and market_type = 'FUTURES'",
        "funding": "select count(*) as n from public.futures_paper_funding_events where agent_id = %s",
        "liquidations": "select count(*) as n from public.futures_paper_liquidations where agent_id = %s",
    }.items():
        result[name] = int((await _one(statement, (agent_id,)))["n"])
    return result


def _colony():
    from app.services.postgres_repositories import PostgresColonyRepository

    colony = PostgresColonyRepository(database_url=DATABASE_URL)

    async def price(*, exchange, symbol):
        assert ":" not in symbol, f"futures symbol valued as SPOT: {symbol}"
        return SPOT_PRICE

    colony.get_latest_market_price = price
    return colony


class World:
    """One test's agent, fixed clock, market fixtures and engine."""

    def __init__(self, agent_id: str, now: datetime, *instruments: Instrument):
        self.agent_id = agent_id
        self.now = now
        self.instruments = instruments
        self.provider = FixtureFuturesMarketDataProvider(
            {inst.symbol: inst.inputs(now) for inst in instruments}
        )
        self.repository = PostgresFuturesPaperRepository(database_url=DATABASE_URL)
        self.colony = _colony()
        self.settings = settings()

    def engine(self, **overrides) -> FuturesPaperExecutionEngine:
        return FuturesPaperExecutionEngine(
            settings=settings(**overrides) if overrides else self.settings,
            repository=self.repository,
            colony_repository=self.colony,
            market_data=self.provider,
            spot_exchange=SPOT_EXCHANGE,
            clock=lambda: self.now,
        )

    async def request(
        self,
        inst: Instrument,
        side: PositionSide,
        effect: PositionEffect,
        contracts: str,
        *,
        leverage: str | None = None,
        key: str | None = None,
        decision_id: str | None = None,
        stop_loss: str | None = None,
        take_profit: str | None = None,
    ) -> FuturesOrderRequest:
        if decision_id is None:
            decision_id = await _decision(self.agent_id, inst.symbol)
        adds = effect in (OPEN, INCREASE)
        if adds and stop_loss is None and effect is OPEN:
            # P5: an OPEN needs a stop-loss; 10 % from the fixtures' 1000 mark.
            stop_loss = "900" if side is LONG else "1100"
        return FuturesOrderRequest(
            agent_id=self.agent_id,
            symbol=inst.symbol,
            side=side,
            effect=effect,
            contracts=D(contracts),
            idempotency_key=key or f"test:{uuid4()}",
            decision_id=decision_id,
            leverage=D(leverage) if leverage is not None else None,
            stop_loss_price_native=D(stop_loss) if stop_loss else None,
            take_profit_price_native=D(take_profit) if take_profit else None,
        )

    async def run(self, inst, side, effect, contracts, *, leverage=None, engine=None, **kw):
        req = await self.request(inst, side, effect, contracts, leverage=leverage, **kw)
        return await (engine or self.engine()).execute(req)

    async def clean(self) -> None:
        assert await self.repository.reconcile(self.agent_id) == []


async def _world(
    *instruments: Instrument,
    cash: str = "10000",
    net_equity: str = "10000",
    grant: bool = True,
    **grant_kw,
) -> World:
    now = datetime.now(timezone.utc).replace(microsecond=0)
    agent_id = await _create_agent(cash, net_equity)
    if grant:
        await _grant(agent_id, [inst.symbol for inst in instruments], **grant_kw)
    return World(agent_id, now, *instruments)


def run(coro_fn):
    asyncio.run(coro_fn())


LONG, SHORT = PositionSide.LONG, PositionSide.SHORT
OPEN, INCREASE, REDUCE, CLOSE = (
    PositionEffect.OPEN,
    PositionEffect.INCREASE,
    PositionEffect.REDUCE,
    PositionEffect.CLOSE,
)


# 1. OPEN / INCREASE / REDUCE / CLOSE ---------------------------------------------


@pytest.mark.parametrize("side", [LONG, SHORT])
def test_round_trip_open_increase_reduce_close(side):
    # LONG buys at the ask 1000.1 and sells at the bid 999.9; SHORT the
    # reverse. Both lose 0.2 per base unit round trip, plus taker fees.
    entry, exit_ = (D("1000.1"), D("999.9")) if side is LONG else (D("999.9"), D("1000.1"))

    async def body():
        inst = Instrument()
        world = await _world(inst)
        a = world.agent_id

        result = await world.run(inst, side, OPEN, "20", leverage="2")
        assert result.status == "filled" and not result.replayed
        assert result.filled_contracts == D("20") and len(result.fill_ids) == 1
        open_fee = D("0.2") * entry * TAKER
        margin_open = D("0.2") * entry / 2
        account = await _account(a)
        assert account["cash_balance_usd"] == D("10000") - open_fee
        assert account["reserved_margin_usd"] == margin_open
        assert account["cumulative_exchange_fee_usd"] == open_fee
        position = (await _positions(a))[inst.symbol]
        assert position["position_side"] == side.value
        assert position["contract_quantity"] == D("20")
        assert position["quantity"] == D("0.2")
        assert position["average_entry_price_native"] == entry
        assert position["initial_margin_usd"] == margin_open
        assert position["leverage"] == D("2")
        assert position["price_currency"] == "USD" and position["settle_currency"] == "USD"
        episode = str(position["position_episode_id"])
        assert result.position_episode_id == episode
        await world.clean()

        result = await world.run(inst, side, INCREASE, "10")
        assert result.status == "filled" and result.position_episode_id == episode
        inc_fee = D("0.1") * entry * TAKER
        margin_inc = D("0.1") * entry / 2
        account = await _account(a)
        cash = D("10000") - open_fee - inc_fee
        assert account["cash_balance_usd"] == cash
        assert account["reserved_margin_usd"] == margin_open + margin_inc
        position = (await _positions(a))[inst.symbol]
        assert position["contract_quantity"] == D("30")
        assert position["average_entry_price_native"] == entry
        assert position["initial_margin_usd"] == margin_open + margin_inc
        await world.clean()

        result = await world.run(inst, side, REDUCE, "10")
        assert result.status == "filled"
        reduce_fee = D("0.1") * exit_ * TAKER
        reduce_pnl = D("-0.02")
        release = (margin_open + margin_inc) / 3
        account = await _account(a)
        cash = cash + reduce_pnl - reduce_fee
        assert account["cash_balance_usd"] == cash
        assert account["reserved_margin_usd"] == margin_open + margin_inc - release
        assert account["realized_pnl_usd"] == reduce_pnl
        position = (await _positions(a))[inst.symbol]
        assert position["contract_quantity"] == D("20")
        assert position["average_entry_price_native"] == entry  # unchanged by REDUCE
        await world.clean()

        result = await world.run(inst, side, CLOSE, "20")
        assert result.status == "filled"
        close_fee = D("0.2") * exit_ * TAKER
        close_pnl = D("-0.04")
        account = await _account(a)
        cash = cash + close_pnl - close_fee
        assert account["cash_balance_usd"] == cash
        assert account["reserved_margin_usd"] == ZERO
        assert account["realized_pnl_usd"] == reduce_pnl + close_pnl
        assert account["insolvency_deficit_usd"] == ZERO
        assert account["cumulative_exchange_fee_usd"] == open_fee + inc_fee + reduce_fee + close_fee
        assert await _positions(a) == {}
        episode_row = await _one(
            "select closed_at, market_type, position_side from public.position_episodes where id = %s",
            (episode,),
        )
        assert episode_row["closed_at"] == world.now
        assert episode_row["position_side"] == side.value
        await world.clean()

        counts = await _counts(a)
        assert counts["orders"] == 4 and counts["fills"] == 4
        assert counts["rejected"] == 0
        # open: fee + reserve; increase: fee + reserve; reduce and close:
        # fee + pnl + release.
        assert counts["ledger"] == 10
        assert counts["events"] == 8  # submitted + filled per order
        ledger = await _all(
            """
            select entry_type, sum(amount_usd) as total
              from public.futures_paper_ledger_entries
             where agent_id = %s group by entry_type
            """,
            (a,),
        )
        totals = {row["entry_type"]: row["total"] for row in ledger}
        assert totals["margin_reserve"] == margin_open + margin_inc
        assert totals["margin_release"] == -(margin_open + margin_inc)
        assert totals["realized_pnl"] == reduce_pnl + close_pnl
        assert totals["trading_fee"] == -(open_fee + inc_fee + reduce_fee + close_fee)
        fills = await _all(
            """
            select position_effect, position_side, side, contract_quantity,
                   fill_price_native, liquidity_role, decision_id, origin,
                   realized_pnl_usd
              from public.execution_fills where agent_id = %s
             order by created_at, position_effect
            """,
            (a,),
        )
        assert {row["liquidity_role"] for row in fills} == {"taker"}
        assert {row["origin"] for row in fills} == {"agent_decision"}
        assert all(row["decision_id"] is not None for row in fills)
        buy_side = "buy" if side is LONG else "sell"
        by_effect = {row["position_effect"]: row for row in fills}
        assert by_effect["OPEN"]["side"] == buy_side
        assert by_effect["CLOSE"]["side"] != buy_side
        assert by_effect["OPEN"]["fill_price_native"] == entry
        assert by_effect["CLOSE"]["fill_price_native"] == exit_
        assert by_effect["CLOSE"]["realized_pnl_usd"] == close_pnl
        # No SPOT learning rows in phase C.
        assert (await _one(
            "select count(*) as n from public.trades where agent_id = %s", (a,)
        ))["n"] == 0

    run(body)


# 2. Permissions and the flag -----------------------------------------------------


def test_no_permission_row_rejects_open_and_writes_only_a_rejection():
    async def body():
        inst = Instrument()
        world = await _world(inst, grant=False)
        before = await _account(world.agent_id)
        result = await world.run(inst, LONG, OPEN, "10", leverage="2")
        assert result.status == "rejected"
        assert result.reject_code == RejectCode.PERMISSION_DENIED
        assert result.filled_contracts == ZERO
        counts = await _counts(world.agent_id)
        assert counts["orders"] <= 1 and counts["orders"] == counts["rejected"]
        assert counts["fills"] == counts["ledger"] == counts["positions"] == 0
        assert counts["episodes"] == 0
        if counts["orders"]:
            event = await _one(
                """
                select e.details->>'code' as code from public.execution_order_events e
                  join public.execution_orders o on o.id = e.order_id
                 where o.agent_id = %s and e.status = 'rejected'
                """,
                (world.agent_id,),
            )
            assert event["code"] == RejectCode.PERMISSION_DENIED
        after = await _account(world.agent_id)
        assert after["cash_balance_usd"] == before["cash_balance_usd"]
        assert after["reserved_margin_usd"] == ZERO
        await world.clean()

    run(body)


def test_flag_off_blocks_adds_but_never_traps_a_position():
    async def body():
        inst, other = Instrument(), Instrument()
        world = await _world(inst, other)
        await _db_mark(inst, mark="1000", mark_at=world.now - timedelta(seconds=1))
        assert (await world.run(inst, LONG, OPEN, "20", leverage="2")).status == "filled"
        off = world.engine(paper_futures_execution_enabled=False)
        result = await world.run(other, LONG, OPEN, "10", leverage="2", engine=off)
        assert result.reject_code == RejectCode.FLAG_DISABLED
        result = await world.run(inst, LONG, INCREASE, "5", engine=off)
        assert result.reject_code == RejectCode.FLAG_DISABLED
        result = await world.run(inst, LONG, REDUCE, "5", engine=off)
        assert result.status == "filled" and result.reject_code is None
        result = await world.run(inst, LONG, CLOSE, "15", engine=off)
        assert result.status == "filled"
        assert await _positions(world.agent_id) == {}
        assert (await _account(world.agent_id))["reserved_margin_usd"] == ZERO
        await world.clean()

    run(body)


def test_revoked_permission_still_allows_close():
    async def body():
        inst = Instrument()
        world = await _world(inst)
        assert (await world.run(inst, SHORT, OPEN, "20", leverage="2")).status == "filled"
        await _revoke(world.agent_id)
        result = await world.run(inst, SHORT, INCREASE, "5")
        assert result.reject_code == RejectCode.PERMISSION_DENIED
        result = await world.run(inst, SHORT, CLOSE, "20")
        assert result.status == "filled"
        assert await _positions(world.agent_id) == {}
        await world.clean()

    run(body)


def test_short_not_permitted_while_long_permitted():
    async def body():
        inst = Instrument()
        world = await _world(inst, directions=("LONG",))
        result = await world.run(inst, SHORT, OPEN, "10", leverage="2")
        assert result.reject_code == RejectCode.PERMISSION_DENIED
        assert await _positions(world.agent_id) == {}
        result = await world.run(inst, LONG, OPEN, "10", leverage="2")
        assert result.status == "filled"
        await world.clean()

    run(body)


# 3. Leverage -----------------------------------------------------------------------


def test_leverage_above_hard_cap_and_above_permission_rejected():
    async def body():
        inst = Instrument()
        world = await _world(inst, max_leverage="2")
        for leverage in ("4", "3"):  # 4 > hard cap 3; 3 > permission 2
            result = await world.run(inst, LONG, OPEN, "10", leverage=leverage)
            assert result.reject_code == RejectCode.LEVERAGE_ABOVE_CAP, leverage
        assert (await world.run(inst, LONG, OPEN, "10", leverage="2")).status == "filled"
        counts = await _counts(world.agent_id)
        assert counts["fills"] == 1 and counts["positions"] == 1
        await world.clean()

    run(body)


def test_futures_add_waits_for_the_agents_cooldown():
    """P3: a futures fill counts as the agent's last trade; an add within
    the genome's cooldown is refused, a reduce never is."""

    async def body():
        inst = Instrument()
        now = datetime.now(timezone.utc).replace(microsecond=0)
        agent_id = await _create_agent(
            "10000", "10000", genome='{"cooldown_minutes": 30}'
        )
        await _grant(agent_id, [inst.symbol])
        world = World(agent_id, now, inst)

        opened = await world.run(inst, LONG, OPEN, "20", leverage="2")
        assert opened.status == "filled"
        assert await world.colony.get_last_trade_at(agent_id) is not None

        added = await world.run(inst, LONG, INCREASE, "10")
        assert added.reject_code == "trade_cooldown"
        assert (await _positions(agent_id))[inst.symbol]["contract_quantity"] == D("20")

        reduced = await world.run(inst, LONG, REDUCE, "10")
        assert reduced.status == "filled"
        await world.clean()

    run(body)


def test_approved_risk_evaluation_is_stored_with_the_order():
    """P4: the approved Risk Guard decision (pre-trade, plan caps, entry
    protections and market risk) is stored on the order's submitted event."""

    async def body():
        inst = Instrument()
        world = await _world(inst)
        result = await world.run(inst, LONG, OPEN, "20", leverage="2")
        assert result.status == "filled"
        event = await _one(
            """
            select e.details as payload
              from public.execution_order_events e
              join public.execution_orders o on o.id = e.order_id
             where o.agent_id = %s and e.status = 'submitted'
            """,
            (world.agent_id,),
        )
        guard = event["payload"]["risk"]["risk_guard"]
        assert guard["approved"] is True
        assert guard["pre_trade"]["stage"] == "pre_trade"
        assert guard["plan"]["stage"] == "plan"
        assert "limits" in guard["plan"]["market_risk"]
        assert "sizing_cap" in guard["plan"]["entry_protections"]
        await world.clean()

    run(body)


# 4. Margin and exposure caps -------------------------------------------------------


def test_insufficient_margin_rejected():
    async def body():
        inst = Instrument()
        # 20 contracts at 1x need 200.02 margin + fee; only 100 cash.
        world = await _world(inst, cash="100", net_equity="10000")
        result = await world.run(inst, LONG, OPEN, "20", leverage="1")
        assert result.reject_code == RejectCode.INSUFFICIENT_MARGIN
        assert (await _counts(world.agent_id))["fills"] == 0
        assert (await _account(world.agent_id))["cash_balance_usd"] == D("100")
        await world.clean()

    run(body)


def test_margin_utilization_and_position_notional_caps():
    async def body():
        inst = Instrument()
        world = await _world(inst, max_utilization="0.01")
        # 100.01 reserved / 10000 net equity = 0.010001 > 0.01.
        result = await world.run(inst, LONG, OPEN, "20", leverage="2")
        assert result.reject_code == RejectCode.MARGIN_UTILIZATION_CAP
        # Genome max_position_pct 0.20 caps the NOTIONAL at 2000 even at 3x.
        inst2 = Instrument()
        world2 = await _world(inst2)
        result = await world2.run(inst2, LONG, OPEN, "210", leverage="3")
        assert result.reject_code == RejectCode.POSITION_NOTIONAL_CAP
        assert (await _counts(world.agent_id))["fills"] == 0
        assert (await _counts(world2.agent_id))["fills"] == 0

    run(body)


async def _spot_position(agent_id: str, symbol: str, quantity: str) -> None:
    now = datetime.now(timezone.utc)
    episode = uuid4()
    async with await _connect() as conn:
        await conn.execute(
            "insert into public.position_episodes (id, agent_id, symbol, opened_at) values (%s, %s, %s, %s)",
            (episode, agent_id, symbol, now),
        )
        await conn.execute(
            """
            insert into public.paper_positions (
              agent_id, symbol, quantity, average_entry_price_usd, opened_at,
              max_exit_at, position_episode_id
            ) values (%s, %s, %s, 100, %s, %s, %s)
            """,
            (agent_id, symbol, D(quantity), now, now + timedelta(days=1), episode),
        )
        await conn.commit()


async def _close_spot_positions(agent_id: str) -> None:
    """Leave no priceless SPOT test position behind: colony-wide readers
    (get_colony_total_exposure_usd) price every open SPOT row."""
    async with await _connect() as conn:
        await conn.execute(
            """
            update public.position_episodes set closed_at = now()
             where agent_id = %s and market_type = 'SPOT' and closed_at is null
            """,
            (agent_id,),
        )
        await conn.execute(
            "delete from public.paper_positions where agent_id = %s and market_type = 'SPOT'",
            (agent_id,),
        )
        await conn.commit()


def test_combined_spot_and_futures_exposure_cap():
    async def body():
        inst = Instrument()
        world = await _world(inst)
        # SPOT 99 x 100 = 9900; + 200.02 futures notional > 10000 x 1.0.
        await _spot_position(world.agent_id, f"S{uuid4().hex[:6].upper()}/USD", "99")
        result = await world.run(inst, LONG, OPEN, "20", leverage="2")
        assert result.reject_code == RejectCode.COMBINED_EXPOSURE_CAP
        # 9 contracts (90.009 notional) still fit under 10000.
        assert (await world.run(inst, LONG, OPEN, "9", leverage="2")).status == "filled"
        await world.clean()
        await _close_spot_positions(world.agent_id)

    run(body)


# 5. Partial fill ---------------------------------------------------------------------


def test_shallow_book_partially_fills_and_cancels_the_rest():
    async def body():
        inst = Instrument()
        world = await _world(inst)
        world.provider.set(inst.inputs(world.now, asks=[("1000.1", "5")]))
        result = await world.run(inst, LONG, OPEN, "20", leverage="2")
        assert result.status == "partially_filled"
        assert result.filled_contracts == D("5")
        order = await _one(
            "select id, status, contract_quantity from public.execution_orders where agent_id = %s",
            (world.agent_id,),
        )
        assert order["status"] == "cancelled"  # IOC remainder, never resting
        assert order["contract_quantity"] == D("20")
        events = await _all(
            "select status from public.execution_order_events where order_id = %s order by event_sequence",
            (order["id"],),
        )
        assert [row["status"] for row in events] == ["submitted", "partially_filled", "cancelled"]
        position = (await _positions(world.agent_id))[inst.symbol]
        assert position["contract_quantity"] == D("5")
        assert (await _account(world.agent_id))["reserved_margin_usd"] == D("0.05") * D("1000.1") / 2
        await world.clean()

    run(body)


# 6. Idempotency and crash recovery ----------------------------------------------------


def test_idempotent_replay_and_conflict():
    async def body():
        inst = Instrument()
        world = await _world(inst)
        req = await world.request(inst, LONG, OPEN, "10", leverage="2", key=f"same-key:{uuid4()}")
        first = await world.engine().execute(req)
        assert first.status == "filled" and not first.replayed
        counts = await _counts(world.agent_id)
        account = await _account(world.agent_id)
        second = await world.engine().execute(req)
        assert second.replayed is True
        assert second.order_id == first.order_id
        assert second.fill_ids == first.fill_ids
        assert second.status == "filled" and second.filled_contracts == D("10")
        assert await _counts(world.agent_id) == counts
        assert await _account(world.agent_id) == account
        with pytest.raises(FuturesExecutionError) as excinfo:
            await world.engine().execute(replace(req, contracts=D("11")))
        assert excinfo.value.code == RejectCode.IDEMPOTENCY_CONFLICT
        assert await _counts(world.agent_id) == counts
        await world.clean()

    run(body)


def test_crash_after_apply_rolls_back_and_retry_executes_once(monkeypatch):
    original = repository_module._LockedFuturesState.apply

    async def crashing(self, plan):
        await original(self, plan)
        raise RuntimeError("simulated crash before commit")

    async def body():
        inst = Instrument()
        world = await _world(inst)
        req = await world.request(inst, SHORT, OPEN, "10", leverage="2", key=f"crash-key:{uuid4()}")
        monkeypatch.setattr(repository_module._LockedFuturesState, "apply", crashing)
        with pytest.raises(RuntimeError, match="simulated crash"):
            await world.engine().execute(req)
        counts = await _counts(world.agent_id)
        assert counts["orders"] == counts["fills"] == counts["ledger"] == 0
        assert counts["positions"] == counts["episodes"] == 0
        account = await _account(world.agent_id)
        assert account["cash_balance_usd"] == D("10000")
        assert account["reserved_margin_usd"] == ZERO
        monkeypatch.setattr(repository_module._LockedFuturesState, "apply", original)
        retry = await world.engine().execute(req)
        assert retry.status == "filled" and not retry.replayed
        again = await world.engine().execute(req)
        assert again.replayed is True
        counts = await _counts(world.agent_id)
        assert counts["orders"] == 1 and counts["fills"] == 1
        await world.clean()

    run(body)


# 7. Concurrency ----------------------------------------------------------------------


def test_concurrent_opens_exceeding_free_cash_only_one_succeeds():
    async def body():
        a, b = Instrument(), Instrument()
        # Each OPEN needs 200.02 margin + 0.10001 fee at 1x; 300 cash fits one.
        world = await _world(a, b, cash="300", net_equity="10000")
        for inst in (a, b):  # the loser must see the winner valued, not unknown
            await _db_mark(inst, mark="1000", mark_at=world.now - timedelta(seconds=1))
        req_a = await world.request(a, LONG, OPEN, "20", leverage="1")
        req_b = await world.request(b, LONG, OPEN, "20", leverage="1")
        results = await asyncio.gather(
            world.engine().execute(req_a), world.engine().execute(req_b)
        )
        statuses = sorted(result.status for result in results)
        assert statuses == ["filled", "rejected"]
        rejected = next(result for result in results if result.status == "rejected")
        assert rejected.reject_code == RejectCode.INSUFFICIENT_MARGIN
        account = await _account(world.agent_id)
        assert account["reserved_margin_usd"] <= account["cash_balance_usd"]
        assert account["reserved_margin_usd"] == D("200.02")
        assert (await _counts(world.agent_id))["positions"] == 1
        await world.clean()

    run(body)


def test_concurrent_opens_that_both_fit_both_succeed():
    async def body():
        a, b = Instrument(), Instrument()
        world = await _world(a, b)
        for inst in (a, b):  # fresh marks for the valuation of open positions
            await _db_mark(inst, mark="1000", mark_at=world.now - timedelta(seconds=1))
        req_a = await world.request(a, LONG, OPEN, "20", leverage="2")
        req_b = await world.request(b, SHORT, OPEN, "20", leverage="2")
        results = await asyncio.gather(
            world.engine().execute(req_a), world.engine().execute(req_b)
        )
        assert [r.reject_code for r in results] == [None, None]
        assert [r.status for r in results] == ["filled", "filled"]
        assert (await _counts(world.agent_id))["positions"] == 2
        await world.clean()

    run(body)


# 8. Funding --------------------------------------------------------------------------


async def _funding_snapshots(inst: Instrument, at: datetime, *, rate: str, mark: str | None) -> None:
    """The rate announcement before ``at`` and (optionally) the mark at ``at``."""
    await _db_mark(
        inst, mark="1000", mark_at=at - timedelta(minutes=30), rate=rate,
        next_funding_at=at,
    )
    if mark is not None:
        await _db_mark(inst, mark=mark, mark_at=at - timedelta(seconds=60))


def _mine(report_items, episodes):
    return [item for item in report_items if item.get("position_episode_id") in episodes]


def test_periodic_funding_long_pays_short_receives_once():
    async def body():
        long_inst, short_inst, gap_inst = Instrument(), Instrument(), Instrument()
        world = await _world(long_inst, short_inst, gap_inst)
        for inst in (long_inst, short_inst, gap_inst):
            await _db_mark(inst, mark="1000", mark_at=world.now - timedelta(seconds=1))
        long_r = await world.run(long_inst, LONG, OPEN, "20", leverage="2")
        short_r = await world.run(short_inst, SHORT, OPEN, "20", leverage="2")
        gap_r = await world.run(gap_inst, LONG, OPEN, "10", leverage="2")
        t1 = world.now + timedelta(hours=1)
        t2 = world.now + timedelta(hours=9)
        for inst in (long_inst, short_inst):
            await _funding_snapshots(inst, t1, rate="0.0001", mark="1000")
            await _funding_snapshots(inst, t2, rate="0.0002", mark="1010")
        # The rate is announced but no mark within 300 s of the funding time.
        await _funding_snapshots(gap_inst, t1, rate="0.0001", mark=None)
        before = await _account(world.agent_id)
        episodes = {long_r.position_episode_id, short_r.position_episode_id, gap_r.position_episode_id}

        report = await world.engine().accrue_funding(now=t2 + timedelta(minutes=1))
        pending = _mine(report["pending"], episodes)
        assert [item["position_episode_id"] for item in pending] == [gap_r.position_episode_id]
        assert pending[0]["reason"] == "funding_mark_or_rate_missing"
        events = await _all(
            """
            select position_episode_id, funding_time, side, amount_usd, funding_rate,
                   mark_price_native, base_quantity
              from public.futures_paper_funding_events where agent_id = %s
             order by side, funding_time
            """,
            (world.agent_id,),
        )
        amounts = {(row["side"], row["funding_time"]): row["amount_usd"] for row in events}
        # LONG 0.2 x 1000 x 0.0001 = 0.02 paid, 0.2 x 1010 x 0.0002 = 0.0404 paid.
        assert amounts == {
            ("LONG", t1): D("-0.02"),
            ("LONG", t2): D("-0.0404"),
            ("SHORT", t1): D("0.02"),
            ("SHORT", t2): D("0.0404"),
        }
        assert gap_r.position_episode_id not in {str(row["position_episode_id"]) for row in events}
        after = await _account(world.agent_id)
        assert after["cash_balance_usd"] == before["cash_balance_usd"]  # LONG and SHORT net out
        assert after["futures_funding_usd"] == ZERO
        assert after["cumulative_funding_fee_usd"] == before["cumulative_funding_fee_usd"]
        positions = await _positions(world.agent_id)
        assert positions[long_inst.symbol]["last_funding_at"] == t2
        assert positions[gap_inst.symbol]["last_funding_at"] is None

        counts = await _counts(world.agent_id)
        again = await world.engine().accrue_funding(now=t2 + timedelta(minutes=2))
        assert await _counts(world.agent_id) == counts
        assert await _account(world.agent_id) == after
        assert _mine(again["pending"], episodes)[0]["position_episode_id"] == gap_r.position_episode_id
        await world.clean()

    run(body)


def test_funding_only_for_a_verified_periodic_model():
    async def body():
        inst = Instrument()
        world = await _world(inst)
        await world.run(inst, LONG, OPEN, "20", leverage="2")
        t1 = world.now + timedelta(hours=1)
        await _funding_snapshots(inst, t1, rate="0.0001", mark="1000")
        later = t1 + timedelta(minutes=1)
        for model in ("none", "unverified"):
            report = await world.engine(okx_futures_funding_model=model).accrue_funding(now=later)
            assert report["applied"] == 0
            assert report["skipped"] == [{"reason": "funding_model_not_periodic"}]
        # Settings say periodic, but the inputs do not verify it.
        world.provider.set(inst.inputs(world.now, funding_model=FundingModel.NONE_VERIFIED))
        report = await world.engine().accrue_funding(now=later)
        mine = [p for p in report["pending"] if p.get("reason") == "funding_model_not_verified"]
        assert mine
        assert (await _counts(world.agent_id))["funding"] == 0
        await world.clean()

    run(body)


# 9. Liquidation ----------------------------------------------------------------------


def _gap(inst: Instrument, now: datetime, mark: str) -> FuturesMarketInputs:
    price = D(mark)
    bid, ask = price - D("0.1"), price + D("0.1")
    return inst.inputs(
        now,
        market=inst.market(now, mark=mark, bid=str(bid), ask=str(ask)),
        bids=[(str(bid), "1000")],
        asks=[(str(ask), "1000")],
    )


def test_gap_liquidates_once_without_decision():
    async def body():
        inst = Instrument()
        world = await _world(inst)
        opened = await world.run(inst, LONG, OPEN, "20", leverage="3")
        episode = opened.position_episode_id
        report = await world.engine().run_liquidations()
        assert episode not in {item["position_episode_id"] for item in report["liquidated"]}
        # Equity 66.67 - 0.2 x 330.2 = 0.63 <= maintenance 1.34 + close fee.
        world.provider.set(_gap(inst, world.now, "670"))
        report = await world.engine().run_liquidations()
        mine = [item for item in report["liquidated"] if item["position_episode_id"] == episode]
        assert len(mine) == 1 and mine[0]["kind"] == "full"
        assert mine[0]["contracts"] == "20"
        assert await _positions(world.agent_id) == {}
        order = await _one(
            "select * from public.execution_orders where id = %s", (mine[0]["order_id"],)
        )
        assert order["origin"] == "liquidation" and order["decision_id"] is None
        assert order["position_effect"] == "CLOSE" and order["status"] == "filled"
        fill = await _one(
            "select * from public.execution_fills where order_id = %s", (order["id"],)
        )
        assert fill["decision_id"] is None and fill["origin"] == "liquidation"
        assert fill["fill_price_native"] == D("669.9")
        liquidation = await _one(
            "select * from public.futures_paper_liquidations where position_episode_id = %s",
            (episode,),
        )
        assert liquidation["sequence"] == 0 and liquidation["kind"] == "full"
        assert liquidation["contracts_before"] == D("20")
        assert liquidation["contracts_liquidated"] == D("20")
        assert liquidation["trigger_mark_price_native"] == D("670")
        account = await _account(world.agent_id)
        assert account["reserved_margin_usd"] == ZERO
        assert account["insolvency_deficit_usd"] == ZERO
        assert account["realized_pnl_usd"] == D("0.2") * (D("669.9") - D("1000.1"))
        await world.clean()

        counts = await _counts(world.agent_id)
        report = await world.engine().run_liquidations()
        assert episode not in {item["position_episode_id"] for item in report["liquidated"]}
        assert await _counts(world.agent_id) == counts

    run(body)


def test_insolvent_liquidation_never_consumes_other_positions_margin():
    async def body():
        safe, gapped = Instrument(), Instrument()
        world = await _world(safe, gapped, cash="140", net_equity="10000")
        await _db_mark(safe, mark="1000", mark_at=world.now - timedelta(seconds=1))
        await _db_mark(gapped, mark="1000", mark_at=world.now - timedelta(seconds=1))
        safe_r = await world.run(safe, LONG, OPEN, "20", leverage="3")
        gapped_r = await world.run(gapped, LONG, OPEN, "20", leverage="3")
        assert safe_r.status == gapped_r.status == "filled"
        safe_before = (await _positions(world.agent_id))[safe.symbol]
        margin = safe_before["initial_margin_usd"]
        before = await _account(world.agent_id)
        assert before["reserved_margin_usd"] == 2 * margin

        world.provider.set(_gap(gapped, world.now, "400"))
        report = await world.engine().run_liquidations()
        mine = [i for i in report["liquidated"] if i["position_episode_id"] == gapped_r.position_episode_id]
        assert len(mine) == 1
        assert safe_r.position_episode_id not in {
            i["position_episode_id"] for i in report["liquidated"]
        }
        loss = D("0.2") * (D("399.9") - D("1000.1"))  # -120.04
        fee = D("0.2") * D("399.9") * TAKER
        expected_cash_full = before["cash_balance_usd"] + loss - fee
        deficit = margin - expected_cash_full
        assert deficit > 0
        account = await _account(world.agent_id)
        assert account["cash_balance_usd"] == margin  # exactly the other margin
        assert account["reserved_margin_usd"] == margin
        assert account["insolvency_deficit_usd"] == deficit
        assert account["realized_pnl_usd"] == loss  # the FULL loss
        safe_after = (await _positions(world.agent_id))[safe.symbol]
        assert safe_after["initial_margin_usd"] == margin
        assert safe_after["contract_quantity"] == D("20")
        liquidation = await _one(
            "select details from public.futures_paper_liquidations where position_episode_id = %s",
            (gapped_r.position_episode_id,),
        )
        assert D(liquidation["details"]["insolvency_deficit_usd"]) == deficit
        ledger = await _one(
            """
            select amount_usd from public.futures_paper_ledger_entries
             where position_episode_id = %s and entry_type = 'insolvency_deficit'
            """,
            (gapped_r.position_episode_id,),
        )
        assert ledger["amount_usd"] == deficit
        await world.clean()

    run(body)


def test_unknown_health_on_stale_mark_is_reported_and_nothing_written():
    async def body():
        inst = Instrument()
        world = await _world(inst)
        opened = await world.run(inst, LONG, OPEN, "20", leverage="3")
        counts = await _counts(world.agent_id)
        stale = inst.inputs(
            world.now,
            market=inst.market(world.now, mark="400", bid="399.9", ask="400.1", mark_age=1000, quote_age=1000),
            book_age=1000,
        )
        world.provider.set(stale)
        report = await world.engine().run_liquidations()
        unknown = [u for u in report["unknown"] if u["position_episode_id"] == opened.position_episode_id]
        assert unknown and unknown[0]["reason"] == RejectCode.MARKET_STALE
        assert opened.position_episode_id not in {
            i["position_episode_id"] for i in report["liquidated"]
        }
        assert await _counts(world.agent_id) == counts
        await world.clean()

    run(body)


# 10. Market data quality and the reduce fallback ----------------------------------------


def test_risk_increasing_rejected_on_bad_market_inputs():
    async def body():
        inst = Instrument()
        world = await _world(inst)
        cases = [
            (inst.inputs(world.now, market=inst.market(world.now, mark_age=30)), RejectCode.MARKET_STALE),
            (inst.inputs(world.now, fees=None), RejectCode.FEES_UNVERIFIED),
            (inst.inputs(world.now, funding_model=FundingModel.UNKNOWN), RejectCode.FUNDING_UNKNOWN),
            (inst.inputs(world.now, book_age=60), RejectCode.MARKET_STALE),
        ]
        for inputs, code in cases:
            world.provider.set(inputs)
            result = await world.run(inst, LONG, OPEN, "10", leverage="2")
            assert result.reject_code == code
        assert (await _counts(world.agent_id))["fills"] == 0
        await world.clean()

    run(body)


def test_reduce_uses_mark_fallback_and_refuses_a_stale_mark():
    async def body():
        inst = Instrument()
        world = await _world(inst)
        await world.run(inst, LONG, OPEN, "20", leverage="2")
        # Book and quotes stale, mark 5 s old (within the 120 s fallback).
        world.provider.set(inst.inputs(
            world.now,
            market=inst.market(world.now, mark_age=5, quote_age=60),
            book_age=60,
        ))
        result = await world.run(inst, LONG, REDUCE, "10")
        assert result.status == "filled"
        fill = await _one(
            "select fill_price_native from public.execution_fills where id = %s",
            (result.fill_ids[0],),
        )
        # SELL at mark 1000 minus 25 bps, rounded down to the 0.1 tick.
        assert fill["fill_price_native"] == D("997.5")
        await world.clean()
        world.provider.set(inst.inputs(
            world.now,
            market=inst.market(world.now, mark_age=200, quote_age=200),
            book_age=200,
        ))
        counts = await _counts(world.agent_id)
        result = await world.run(inst, LONG, REDUCE, "5")
        assert result.reject_code == RejectCode.REDUCE_PRICE_UNAVAILABLE
        after = await _counts(world.agent_id)
        assert after["fills"] == counts["fills"] and after["ledger"] == counts["ledger"]
        assert (await _positions(world.agent_id))[inst.symbol]["contract_quantity"] == D("10")
        await world.clean()

    run(body)


# 11. USDC settlement and FX ---------------------------------------------------------------


def test_usdc_settled_instrument_needs_explicit_fx():
    async def body():
        inst = Instrument(settle="USDC")
        world = await _world(inst)
        result = await world.run(inst, LONG, OPEN, "10", leverage="2")
        assert result.reject_code == RejectCode.FX_MISSING
        assert (await _counts(world.agent_id))["fills"] == 0

        quote = USDCUSDQuote(
            bid=D("0.9998"), ask=D("1.0002"),
            observed_at=world.now - timedelta(seconds=2), source="fixture",
        )
        world.provider.set(inst.inputs(world.now, fx=fx_quotes_from_usdc_usd(quote)))
        result = await world.run(inst, LONG, OPEN, "10", leverage="2")
        assert result.status == "filled"
        position = (await _positions(world.agent_id))[inst.symbol]
        assert position["settle_currency"] == "USDC" and position["price_currency"] == "USD"
        entries = await _all(
            "select entry_type, currency, amount_usd, amount_native, fx from public.futures_paper_ledger_entries where agent_id = %s",
            (world.agent_id,),
        )
        assert {row["entry_type"] for row in entries} == {"trading_fee", "margin_reserve"}
        for row in entries:
            assert row["currency"] == "USDC"
            assert row["fx"], row
            assert row["amount_usd"] != row["amount_native"]  # never relabelled
        sources = {
            leg.get("source")
            for row in entries
            for leg in (row["fx"].values() if "source" not in row["fx"] else [row["fx"]])
            if isinstance(leg, dict)
        }
        assert "fixture" in sources
        await world.clean()

    run(body)


# 12. LIVE ------------------------------------------------------------------------------


def test_live_settings_refuse_every_engine_entry_point():
    async def body():
        inst = Instrument()
        world = await _world(inst)
        req = await world.request(inst, LONG, OPEN, "10", leverage="2")
        for overrides in (
            {"execution_mode": "live"},
            {"live_trading_enabled": True},
            {"exchange_provider": "okx"},
        ):
            engine = world.engine(**overrides)
            for call in (
                lambda: engine.execute(req),
                lambda: engine.accrue_funding(),
                lambda: engine.run_liquidations(),
            ):
                with pytest.raises(FuturesExecutionError) as excinfo:
                    await call()
                assert excinfo.value.code == RejectCode.LIVE_NOT_SUPPORTED
        assert (await _counts(world.agent_id))["orders"] == 0

    run(body)

    with pytest.raises(ExecutionVenueError):
        create_execution_venue(SimpleNamespace(execution_mode="live", exchange_provider="okx"))
    with pytest.raises(ExecutionVenueError):
        create_execution_venue(SimpleNamespace(execution_mode="live", exchange_provider="paper"))
    venue = create_execution_venue(SimpleNamespace(execution_mode="paper", exchange_provider="paper"))
    assert isinstance(venue, PaperExecutionVenue)
    assert venue.capabilities.supported_market_types == frozenset({MarketType.SPOT})


# 13. SPOT unaffected ---------------------------------------------------------------------


def test_spot_fill_and_equity_after_futures_activity():
    async def body():
        inst = Instrument()
        world = await _world(inst)
        a = world.agent_id
        await world.run(inst, LONG, OPEN, "20", leverage="2")
        futures_account = await _account(a)
        cash = futures_account["cash_balance_usd"]
        assert cash == D("10000") - D("0.2") * D("1000.1") * TAKER

        colony = world.colony
        spot_symbol = f"S{uuid4().hex[:6].upper()}/USD"
        agent = await colony.get_agent(a)
        decision_id = await colony.save_decision(
            agent_id=a, symbol=spot_symbol, action=TradeAction.BUY,
            confidence=D("0.9"), rationale="spot-after-futures",
            strategy_score=D("0.9"), strategy_snapshot={},
            intelligence_run_id=None, market_snapshot={"price_usd": "100"},
        )
        approval = RiskApproval(
            approved=True, requested_action=TradeAction.BUY,
            approved_action=TradeAction.BUY, reason="approved",
            confidence=D("0.9"), drawdown_pct=D("0"),
            requested_notional_usd=D("500"), approved_notional_usd=D("500"),
            stop_loss_price_usd=None, take_profit_price_usd=None,
        )
        fill = execute_paper_order(PaperOrderRequest(
            agent_id=a, symbol=spot_symbol, action=TradeAction.BUY,
            market_price_usd=SPOT_PRICE, notional_usd=D("500"),
            cash_balance_usd=cash, fee_bps=D("0"), slippage_bps=D("0"),
            trading_style="day",
        ))
        await colony.apply_fill(decision_id=decision_id, agent=agent, fill=fill, approval=approval)
        spot = await colony.get_position(agent_id=a, symbol=spot_symbol)
        assert spot["quantity"] == D("5") and spot["market_type"] == "SPOT"
        account = await _account(a)
        assert account["cash_balance_usd"] == cash - D("500")
        assert account["reserved_margin_usd"] == futures_account["reserved_margin_usd"]
        assert [row["symbol"] for row in await colony.get_open_positions(a)] == [spot_symbol]
        await world.clean()

        # Equity: cash + SPOT 5 x 100 + futures uPnL 0.2 x (1010 - 1000.1).
        await _db_mark(inst, mark="1010", mark_at=datetime.now(timezone.utc))
        await colony.refresh_agent_equity(agent=await colony.get_agent(a), exchange=SPOT_EXCHANGE)
        refreshed = await colony.get_agent(a)
        expected = account["cash_balance_usd"] + D("500") + D("0.2") * (D("1010") - D("1000.1"))
        assert D(str(refreshed["gross_equity_usd"])) == expected
        assert D(str(refreshed["net_equity_usd"])) == expected
        await _close_spot_positions(a)

    run(body)


def test_funding_due_before_close_is_settled_after_the_close():
    async def body():
        inst = Instrument()
        world = await _world(inst)
        opened = await world.run(inst, LONG, OPEN, "20", leverage="2")
        t1 = world.now + timedelta(hours=1)
        await _funding_snapshots(inst, t1, rate="0.0001", mark="1000")
        # Closed one hour after the funding time, before any accrual run.
        world.now = t1 + timedelta(hours=1)
        world.provider.set(inst.inputs(world.now))
        assert (await world.run(inst, LONG, CLOSE, "20")).status == "filled"
        await world.engine().accrue_funding(now=world.now + timedelta(minutes=1))
        events = await _all(
            "select amount_usd from public.futures_paper_funding_events where position_episode_id = %s",
            (opened.position_episode_id,),
        )
        assert [row["amount_usd"] for row in events] == [D("-0.02")]

    run(body)


def test_thin_book_liquidation_is_recorded_partial_and_finished_later():
    async def body():
        inst = Instrument()
        world = await _world(inst)
        opened = await world.run(inst, LONG, OPEN, "20", leverage="3")
        episode = opened.position_episode_id
        # Gap with only 5 contracts on the bid: the book cannot absorb a
        # full liquidation in one cycle.
        world.provider.set(inst.inputs(
            world.now,
            market=inst.market(world.now, mark="670", bid="669.9", ask="670.1"),
            bids=[("669.9", "5")],
            asks=[("670.1", "1000")],
        ))
        report = await world.engine().run_liquidations()
        mine = [i for i in report["liquidated"] if i["position_episode_id"] == episode]
        assert len(mine) == 1 and mine[0]["kind"] == "partial"
        assert mine[0]["contracts"] == "5"
        assert not [i for i in report["failed"] if i["position_episode_id"] == episode]
        positions = await _positions(world.agent_id)
        assert next(iter(positions.values()))["contract_quantity"] == D("15")
        first = await _one(
            "select * from public.futures_paper_liquidations"
            " where position_episode_id = %s and sequence = 0",
            (episode,),
        )
        assert first["kind"] == "partial" and first["contracts_liquidated"] == D("5")

        # Liquidity returns: the next cycle liquidates the rest (sequence 1).
        world.provider.set(_gap(inst, world.now, "670"))
        report = await world.engine().run_liquidations()
        mine = [i for i in report["liquidated"] if i["position_episode_id"] == episode]
        assert len(mine) == 1 and mine[0]["contracts"] == "15"
        assert await _positions(world.agent_id) == {}
        rows = await _all(
            "select sequence from public.futures_paper_liquidations"
            " where position_episode_id = %s order by sequence",
            (episode,),
        )
        assert [row["sequence"] for row in rows] == [0, 1]
        assert await world.repository.reconcile(world.agent_id) == []

    run(body)


# P5: stop-loss / take-profit -------------------------------------------------------


async def _stored_snapshot(inst: Instrument, now: datetime) -> int:
    row = await _one(
        """
        insert into public.futures_market_snapshots (
          venue, internal_symbol, instrument_id, price_currency, mark_price,
          mark_observed_at, funding_status, source, observed_at
        ) values ('okx', %s, %s, 'USD', 890, %s, 'no_rate_published', 'test', %s)
        returning id
        """,
        (inst.symbol, inst.instrument_id, now, now),
    )
    return int(row["id"])


def test_stop_loss_closes_without_flag_permission_or_decision():
    async def body():
        inst = Instrument()
        world = await _world(inst)
        opened = await world.run(
            inst, LONG, OPEN, "20", leverage="2", stop_loss="900", take_profit="1100"
        )
        episode = opened.position_episode_id
        position = (await _positions(world.agent_id))[inst.symbol]
        assert position["stop_loss_price_native"] == D("900")
        assert position["take_profit_price_native"] == D("1100")

        # Between the levels nothing happens.
        report = await world.engine().run_protective_exits()
        assert episode not in {i["position_episode_id"] for i in report["closed"]}

        # Mark falls through the stop; flag off and permission revoked.
        await _revoke(world.agent_id)
        snapshot_id = await _stored_snapshot(inst, world.now)
        world.provider.set(replace(_gap(inst, world.now, "890"), market_snapshot_id=snapshot_id))
        engine = world.engine(paper_futures_execution_enabled=False)
        report = await engine.run_protective_exits()
        mine = [i for i in report["closed"] if i["position_episode_id"] == episode]
        assert len(mine) == 1 and mine[0]["reason"] == "stop_loss"
        assert await _positions(world.agent_id) == {}
        order = await _one(
            "select * from public.execution_orders where id = %s", (mine[0]["order_id"],)
        )
        assert order["origin"] == "protective_exit" and order["decision_id"] is None
        assert order["position_effect"] == "CLOSE" and order["status"] == "filled"
        fill = await _one(
            "select * from public.execution_fills where order_id = %s", (order["id"],)
        )
        assert fill["origin"] == "protective_exit"
        assert fill["futures_market_snapshot_id"] == snapshot_id

        # Idempotent: a second run finds nothing to close.
        counts = await _counts(world.agent_id)
        await engine.run_protective_exits()
        assert await _counts(world.agent_id) == counts
        await world.clean()

    run(body)


def test_take_profit_closes_a_short():
    async def body():
        inst = Instrument()
        world = await _world(inst)
        opened = await world.run(
            inst, SHORT, OPEN, "20", leverage="2", stop_loss="1100", take_profit="950"
        )
        world.provider.set(_gap(inst, world.now, "940"))
        report = await world.engine().run_protective_exits()
        mine = [
            i for i in report["closed"]
            if i["position_episode_id"] == opened.position_episode_id
        ]
        assert len(mine) == 1 and mine[0]["reason"] == "take_profit"
        assert await _positions(world.agent_id) == {}
        await world.clean()

    run(body)


def test_stale_mark_never_triggers_a_protective_exit():
    async def body():
        inst = Instrument()
        world = await _world(inst)
        opened = await world.run(inst, LONG, OPEN, "20", leverage="2", stop_loss="900")
        world.provider.set(
            inst.inputs(world.now, market=inst.market(world.now, mark="850", mark_age=600))
        )
        counts = await _counts(world.agent_id)
        report = await world.engine().run_protective_exits()
        assert opened.position_episode_id in {
            i["position_episode_id"] for i in report["unknown"]
        }
        assert await _counts(world.agent_id) == counts
        await world.clean()

    run(body)


def test_open_needs_a_valid_stop_loss_and_increase_keeps_it():
    async def body():
        inst = Instrument()
        world = await _world(inst)
        req = await world.request(inst, LONG, OPEN, "20", leverage="2")
        missing = await world.engine().execute(replace(req, stop_loss_price_native=None))
        assert missing.reject_code == RejectCode.STOP_LOSS_REQUIRED
        above_mark = await world.run(inst, LONG, OPEN, "20", leverage="2", stop_loss="1001")
        assert above_mark.reject_code == RejectCode.PROTECTIVE_LEVELS_INVALID
        below_liquidation = await world.run(
            inst, LONG, OPEN, "20", leverage="2", stop_loss="400"
        )
        assert below_liquidation.reject_code == RejectCode.PROTECTIVE_LEVELS_INVALID

        assert (await world.run(inst, LONG, OPEN, "20", leverage="2", stop_loss="900")).status == "filled"
        assert (await world.run(inst, LONG, INCREASE, "10")).status == "filled"
        position = (await _positions(world.agent_id))[inst.symbol]
        assert position["stop_loss_price_native"] == D("900")
        assert (
            await world.run(inst, LONG, INCREASE, "10", stop_loss="950", take_profit="1200")
        ).status == "filled"
        position = (await _positions(world.agent_id))[inst.symbol]
        assert position["stop_loss_price_native"] == D("950")
        assert position["take_profit_price_native"] == D("1200")
        # A reduce never carries levels, and keeps the position's.
        reduce_with_levels = await world.run(inst, LONG, REDUCE, "10", stop_loss="800")
        assert reduce_with_levels.reject_code == RejectCode.INVALID_INTENT
        assert (await world.run(inst, LONG, REDUCE, "10")).status == "filled"
        position = (await _positions(world.agent_id))[inst.symbol]
        assert position["stop_loss_price_native"] == D("950")
        await world.clean()

    run(body)


def test_callers_cannot_submit_a_protective_exit():
    async def body():
        inst = Instrument()
        world = await _world(inst)
        req = await world.request(inst, LONG, CLOSE, "20")
        with pytest.raises(FuturesExecutionError):
            await world.engine().execute(
                replace(req, origin=OrderOrigin.PROTECTIVE_EXIT, decision_id=None)
            )

    run(body)
