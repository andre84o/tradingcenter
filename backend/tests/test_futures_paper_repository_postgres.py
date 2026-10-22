"""PostgreSQL persistence of futures PAPER execution (migration 108).

The real engine (``app.services.paper_futures``) is not used here: a small
deterministic model below builds ``FuturesFillResult`` / ``FundingPayment``
values with realistic BTC X-Perp numbers (ctVal 0.0001, settle USDC, FX
0.9998/1.0002, taker 5 bps) so the tests exercise only the repository:
locking, idempotency, rollback and every CHECK of migrations 107/108.
"""
from __future__ import annotations

import asyncio
import os
from dataclasses import replace
from datetime import datetime, timedelta, timezone
from decimal import Decimal
from uuid import UUID, uuid4

import pytest
from psycopg import AsyncConnection
from psycopg.rows import dict_row

from app.domain.futures_paper import (
    FundingPayment,
    FuturesAccountState,
    FuturesContractTerms,
    FuturesExecutionError,
    FuturesFillResult,
    FuturesOrderRequest,
    FuturesPositionState,
    FuturesRiskDecision,
    FxConversion,
    MarginTier,
)
from app.domain.trading import PositionEffect, PositionSide, order_side_for
from app.services.futures_paper_repository import (
    FUTURES_NO_TIME_EXIT_AT,
    client_order_id_for,
    reconcile_futures_paper_state_on,
)
from app.services.postgres_repositories import PostgresColonyRepository

DATABASE_URL = os.getenv("TEST_DATABASE_URL")
pytestmark = pytest.mark.skipif(
    not DATABASE_URL, reason="TEST_DATABASE_URL is not configured"
)

SYMBOL = "BTC/USD:XPERP"
INSTRUMENT = "BTC-USD_UM_XPERP-310404"
ETH_SYMBOL = "ETH/USD:XPERP"
ETH_INSTRUMENT = "ETH-USD_UM_XPERP-310404"
VENUE = "okx"
FX_BID = Decimal("0.9998")
FX_ASK = Decimal("1.0002")
TAKER_BPS = Decimal("5")
MMR = Decimal("0.0065")
ZERO = Decimal("0")


def _terms(symbol: str = SYMBOL, instrument: str = INSTRUMENT,
           ct_val: str = "0.0001") -> FuturesContractTerms:
    return FuturesContractTerms(
        internal_symbol=symbol,
        venue=VENUE,
        instrument_id=instrument,
        contract_value=Decimal(ct_val),
        contract_multiplier=Decimal("1"),
        contract_value_currency=symbol.split("/")[0],
        price_currency="USD",
        settle_currency="USDC",
        tick_size=Decimal("0.1"),
        lot_size=Decimal("1"),
        min_size=Decimal("1"),
        max_leverage=Decimal("50"),
        tiers=(MarginTier(ZERO, Decimal("45000"), MMR, Decimal("0.02"), Decimal("50")),),
        maker_fee_bps=Decimal("2"),
        taker_fee_bps=TAKER_BPS,
        funding_model="periodic",
        metadata_fingerprint="a" * 64,
        fee_group_id="7",
    )


BTC = _terms()
ETH = _terms(ETH_SYMBOL, ETH_INSTRUMENT, "0.001")


def _now() -> datetime:
    return datetime.now(timezone.utc)


def _fx(side: str, at: datetime) -> FxConversion:
    return FxConversion(
        rate=FX_BID if side == "bid" else FX_ASK,
        side=side,
        observed_at=at,
        source="okx:USDC-USD",
    )


def _usd(amount_settle: Decimal) -> tuple[Decimal, str]:
    side = "bid" if amount_settle >= 0 else "ask"
    return amount_settle * (FX_BID if side == "bid" else FX_ASK), side


def model(
    request: FuturesOrderRequest,
    price: Decimal,
    *,
    terms: FuturesContractTerms = BTC,
    fill_contracts: Decimal | None = None,
    tamper_version: bool = False,
    mid: Decimal | None = None,
):
    """Deterministic stand-in for the engine (isolated margin, v1 rules)."""

    def simulate(
        position: FuturesPositionState | None, account: FuturesAccountState
    ) -> FuturesFillResult:
        now = _now()
        effect = request.effect
        size = terms.contract_value * terms.contract_multiplier
        filled = fill_contracts if fill_contracts is not None else request.contracts
        base = filled * size
        notional_settle = price * base
        notional_usd = notional_settle * FX_ASK
        fee_settle = notional_settle * TAKER_BPS / Decimal("10000")
        fee_usd = fee_settle * FX_ASK
        reference_mid = mid if mid is not None else price
        slippage = abs(price - reference_mid) * base * FX_ASK
        sign = Decimal(1) if request.side == PositionSide.LONG else Decimal(-1)
        before = position
        if tamper_version and before is not None:
            before = replace(before, version=before.version + 7)
        pnl_settle = ZERO
        pnl_usd = ZERO
        pnl_fx = None
        deficit_delta = ZERO
        if effect in (PositionEffect.OPEN, PositionEffect.INCREASE):
            if effect == PositionEffect.OPEN and position is not None:
                raise FuturesExecutionError("position_not_flat")
            if account.deficit_usd > 0:
                raise FuturesExecutionError("insolvent")
            margin_add = notional_usd / request.leverage
            if account.available_usd < margin_add + fee_usd:
                raise FuturesExecutionError("insufficient_margin")
            old_contracts = position.contracts if position else ZERO
            new_contracts = old_contracts + filled
            entry = (
                (position.entry_price * old_contracts + price * filled) / new_contracts
                if position
                else price
            )
            margin_after = (position.margin_usd if position else ZERO) + margin_add
            after = FuturesPositionState(
                agent_id=request.agent_id, symbol=request.symbol,
                instrument_id=terms.instrument_id, side=request.side,
                contracts=new_contracts, entry_price=entry,
                leverage=request.leverage, margin_usd=margin_after,
                position_episode_id=position.position_episode_id if position else None,
                version=(position.version if position else 0) + 1,
            )
            cash_delta = -fee_usd
            reserved_delta = margin_add
            released = ZERO
        else:
            if position is None or position.side != request.side:
                raise FuturesExecutionError("no_position")
            fraction = filled / position.contracts
            pnl_settle = sign * (price - position.entry_price) * base
            pnl_usd, pnl_side = _usd(pnl_settle)
            pnl_fx = _fx(pnl_side, now)
            net = pnl_usd - fee_usd
            margin_total = position.margin_usd
            released = margin_total * fraction
            extra = ZERO
            if net < -released:
                extra = min(-net - released, margin_total - released)
            cash_delta = max(net, -margin_total)
            deficit_delta = max(ZERO, -net - margin_total)
            reserved_delta = -(released + extra)
            remaining = position.contracts - filled
            after = None if remaining == 0 else replace(
                position, contracts=remaining,
                margin_usd=margin_total - released - extra,
                version=position.version + 1,
            )
            margin_add = ZERO
        account_after = FuturesAccountState(
            agent_id=account.agent_id,
            cash_usd=account.cash_usd + cash_delta,
            reserved_margin_usd=account.reserved_margin_usd + reserved_delta,
            deficit_usd=account.deficit_usd + deficit_delta,
        )
        maintenance = None
        liquidation_price = None
        if after is not None:
            after_base = after.contracts * size
            maintenance = MMR * after.entry_price * after_base * FX_ASK + (
                after.entry_price * after_base * TAKER_BPS / Decimal("10000")
            )
            margin_settle = after.margin_usd / FX_ASK
            if after.side == PositionSide.LONG:
                liquidation_price = (after.entry_price * after_base - margin_settle) / (
                    after_base * (1 - MMR - TAKER_BPS / Decimal("10000"))
                )
            else:
                liquidation_price = (after.entry_price * after_base + margin_settle) / (
                    after_base * (1 + MMR + TAKER_BPS / Decimal("10000"))
                )
            if liquidation_price <= 0:
                liquidation_price = None
        return FuturesFillResult(
            request=request,
            order_side=order_side_for(request.side, effect),
            requested_contracts=request.contracts,
            filled_contracts=filled,
            avg_fill_price=price,
            reference_mid=reference_mid,
            levels=(),
            notional_settle=notional_settle,
            notional_usd=notional_usd,
            fee_bps=TAKER_BPS,
            fee_settle=fee_settle,
            fee_usd=fee_usd,
            realized_pnl_settle=pnl_settle,
            realized_pnl_usd=pnl_usd,
            slippage_cost_usd=slippage,
            margin_reserved_usd=margin_add,
            margin_released_usd=released,
            cash_delta_usd=cash_delta,
            deficit_delta_usd=deficit_delta,
            pnl_fx=pnl_fx,
            fee_fx=_fx("ask", now),
            notional_fx=_fx("ask", now),
            position_before=before,
            position_after=after,
            account_before=account,
            account_after=account_after,
            liquidation_price_after=liquidation_price,
            maintenance_margin_after_usd=maintenance,
            audit={"model": "test"},
        )

    return simulate


def funding_model(rate: Decimal, mark: Decimal, funding_time: datetime):
    def compute(position: FuturesPositionState, account: FuturesAccountState) -> FundingPayment:
        base = position.contracts * BTC.contract_value
        notional = mark * base
        sign = Decimal(-1) if position.side == PositionSide.LONG else Decimal(1)
        amount_settle = sign * rate * notional
        amount_usd, side = _usd(amount_settle)
        margin_after = position.margin_usd + amount_usd
        deficit = ZERO
        if margin_after < 0:
            deficit = -margin_after
            margin_after = ZERO
        margin_delta = margin_after - position.margin_usd
        return FundingPayment(
            funding_time=funding_time,
            funding_rate=rate,
            contracts=position.contracts,
            mark_price=mark,
            notional_settle=notional,
            amount_settle=amount_settle,
            amount_usd=amount_usd,
            fx=_fx(side, funding_time),
            margin_before_usd=position.margin_usd,
            margin_after_usd=margin_after,
            deficit_delta_usd=deficit,
            position_after=replace(position, margin_usd=margin_after,
                                   version=position.version + 1),
            account_after=FuturesAccountState(
                agent_id=account.agent_id,
                cash_usd=account.cash_usd + margin_delta,
                reserved_margin_usd=account.reserved_margin_usd + margin_delta,
                deficit_usd=account.deficit_usd + deficit,
            ),
        )

    return compute


APPROVED = FuturesRiskDecision(
    approved=True, reason="approved", approved_contracts=Decimal("1000000"),
    checks={"requested_notional_usd": "65"},
)


def _request(agent_id, side, effect, contracts, leverage="2", symbol=SYMBOL):
    return FuturesOrderRequest(
        agent_id=agent_id, symbol=symbol, side=side, effect=effect,
        contracts=Decimal(contracts), leverage=Decimal(leverage),
    )


async def _create_agent(cash: str = "100") -> dict:
    agent_id = uuid4()
    async with await AsyncConnection.connect(DATABASE_URL) as conn:
        await conn.execute(
            """
            insert into public.agents (
              id, lineage, model_provider, model_name, birth_capital_usd,
              gross_equity_usd, net_equity_usd, peak_net_equity_usd
            ) values (%s, 'futures-test', 'python', 'weighted', %s, %s, %s, %s)
            """,
            (agent_id, cash, cash, cash, cash),
        )
        await conn.execute(
            "insert into public.paper_accounts (agent_id, cash_balance_usd) values (%s, %s)",
            (agent_id, cash),
        )
        await conn.commit()
    return {"id": agent_id, "max_holding_minutes": 1080}


async def _one(query: str, params=()) -> dict | None:
    async with await AsyncConnection.connect(DATABASE_URL, row_factory=dict_row) as conn:
        row = await (await conn.execute(query, params)).fetchone()
        return dict(row) if row else None


async def _all(query: str, params=()) -> list[dict]:
    async with await AsyncConnection.connect(DATABASE_URL, row_factory=dict_row) as conn:
        return [dict(r) for r in await (await conn.execute(query, params)).fetchall()]


async def _count(table: str, agent_id) -> int:
    row = await _one(f"select count(*) as n from public.{table} where agent_id = %s", (agent_id,))
    return int(row["n"])


async def _account(agent_id) -> dict:
    return await _one("select * from public.paper_accounts where agent_id = %s", (agent_id,))


def _repo() -> PostgresColonyRepository:
    return PostgresColonyRepository(database_url=DATABASE_URL)


async def _order(repo, agent, side, effect, contracts, price, *, terms=BTC,
                 decision_id=None, risk=APPROVED, leverage="2", **kwargs):
    request = _request(agent["id"], side, effect, contracts, leverage, terms.internal_symbol)
    return await repo.execute_futures_order(
        agent=agent,
        decision_id=decision_id or uuid4(),
        decision={"confidence": Decimal("0.7"), "rationale": "test"},
        risk=risk,
        request=request,
        simulate=model(request, Decimal(price), terms=terms, **kwargs),
        terms=terms,
        venue=VENUE,
        instrument_id=terms.instrument_id,
        now=_now(),
    )


async def _assert_reconciled(repo, agent_id) -> None:
    report = await repo.reconcile_futures_paper_state(agent_id)
    assert report["clean"], report["differences"]


@pytest.mark.parametrize("side", [PositionSide.LONG, PositionSide.SHORT])
def test_lifecycle_open_increase_reduce_close(side):
    async def body():
        repo = _repo()
        agent = await _create_agent("100")
        aid = agent["id"]
        up = side == PositionSide.LONG
        opened = await _order(repo, agent, side, PositionEffect.OPEN, "10", "65000.0")
        assert opened.status == "filled", opened.reason
        position = await repo.get_futures_position(aid, SYMBOL)
        assert position.contracts == 10 and position.version == 1
        assert position.side == side and position.margin_usd == Decimal("32.5065")
        row = await repo.get_futures_position_row(aid, SYMBOL)
        assert row["quantity"] == Decimal("0.001") and row["contract_size"] == Decimal("0.0001")
        assert row["max_exit_at"] == FUTURES_NO_TIME_EXIT_AT
        assert row["price_currency"] == "USD" and row["settle_currency"] == "USDC"
        assert row["liquidation_price_usd"] > 0
        account = await _account(aid)
        assert account["reserved_margin_usd"] == Decimal("32.5065")
        # Fee 65000 x 0.001 x 5 bps = 0.0325 USDC at the FX ask.
        assert account["cash_balance_usd"] == Decimal("99.96749350")

        increased = await _order(repo, agent, side, PositionEffect.INCREASE, "4", "65100.0")
        assert increased.status == "filled", increased.reason
        position = await repo.get_futures_position(aid, SYMBOL)
        assert position.contracts == 14 and position.version == 2

        reduce_price = "66000.0" if up else "64000.0"
        reduced = await _order(repo, agent, side, PositionEffect.REDUCE, "7", reduce_price)
        assert reduced.status == "filled", reduced.reason
        assert reduced.result.realized_pnl_usd > 0
        position = await repo.get_futures_position(aid, SYMBOL)
        assert position.contracts == 7 and position.version == 3
        assert position.realized_pnl_usd == reduced.result.realized_pnl_usd.quantize(Decimal("1e-8"))

        closed = await _order(repo, agent, side, PositionEffect.CLOSE, "7", reduce_price)
        assert closed.status == "filled", closed.reason
        assert await repo.get_futures_position(aid, SYMBOL) is None
        episode = await _one(
            "select * from public.position_episodes where id = %s", (opened.position_episode_id,)
        )
        assert episode["closed_at"] is not None
        assert episode["market_type"] == "FUTURES" and episode["position_side"] == side.value
        assert episode["venue"] == VENUE and episode["instrument_id"] == INSTRUMENT

        account = await _account(aid)
        assert account["reserved_margin_usd"] == 0
        assert account["cash_balance_usd"] > Decimal("100")
        assert account["cumulative_funding_fee_usd"] == 0
        orders = await _all(
            "select * from public.execution_orders where agent_id = %s order by created_at", (aid,)
        )
        assert [o["position_effect"] for o in orders] == ["OPEN", "INCREASE", "REDUCE", "CLOSE"]
        assert all(o["status"] == "filled" and o["time_in_force"] == "IOC" for o in orders)
        assert all(o["client_order_id"].startswith("paper-futures:") for o in orders)
        fills = await _all("select * from public.execution_fills where agent_id = %s", (aid,))
        assert len(fills) == 4
        assert all(f["fx_source"] == "okx:USDC-USD" and f["settle_currency"] == "USDC" for f in fills)
        trades = await _all("select * from public.trades where agent_id = %s", (aid,))
        assert len(trades) == 4 and all(t["market_type"] == "FUTURES" for t in trades)
        decisions = await _all(
            "select action::text from public.agent_decisions where agent_id = %s order by created_at",
            (aid,),
        )
        assert [d["action"] for d in decisions] == [
            "buy" if up else "sell", "increase", "reduce", "close",
        ]
        ledger = await _all(
            "select category::text, amount_usd from public.agent_ledger where agent_id = %s", (aid,)
        )
        categories = {row["category"] for row in ledger}
        assert {"exchange_fee", "trading_pnl"} <= categories
        # Cash identity: start + gross PnL - fees.
        pnl = sum(r["amount_usd"] for r in ledger if r["category"] == "trading_pnl")
        fees = sum(r["amount_usd"] for r in ledger if r["category"] == "exchange_fee")
        assert abs(account["cash_balance_usd"] - (Decimal("100") + pnl + fees)) <= Decimal("1e-7")
        await _assert_reconciled(repo, aid)

    asyncio.run(body())


def test_partial_fill_cancels_ioc_remainder():
    async def body():
        repo = _repo()
        agent = await _create_agent("100")
        record = await _order(
            repo, agent, PositionSide.SHORT, PositionEffect.OPEN, "10", "65000.0",
            fill_contracts=Decimal("6"), mid=Decimal("65010.0"),
        )
        assert record.status == "partially_filled"
        order = await _one("select * from public.execution_orders where id = %s", (record.order_id,))
        assert order["status"] == "cancelled"
        assert order["contract_quantity"] == 10 and order["requested_quantity"] == Decimal("0.001")
        events = await _all(
            "select status from public.execution_order_events where order_id = %s order by event_sequence",
            (record.order_id,),
        )
        assert [e["status"] for e in events] == ["submitted", "partially_filled", "cancelled"]
        fill = await _one("select * from public.execution_fills where id = %s", (record.fill_id,))
        assert fill["contract_quantity"] == 6 and fill["slippage_cost_usd"] > 0
        assert (await repo.get_futures_position(agent["id"], SYMBOL)).contracts == 6
        await _assert_reconciled(repo, agent["id"])

    asyncio.run(body())


def test_same_decision_is_booked_once():
    async def body():
        repo = _repo()
        agent = await _create_agent("100")
        decision_id = uuid4()
        first = await _order(repo, agent, PositionSide.LONG, PositionEffect.OPEN, "10",
                             "65000.0", decision_id=decision_id)
        assert first.status == "filled"
        account = await _account(agent["id"])
        again = await _order(repo, agent, PositionSide.LONG, PositionEffect.OPEN, "10",
                             "65000.0", decision_id=decision_id)
        assert again.status == "duplicate"
        assert again.order_id == first.order_id and again.fill_id == first.fill_id
        assert await _account(agent["id"]) == account
        assert await _count("execution_fills", agent["id"]) == 1
        assert await _count("trades", agent["id"]) == 1
        # Concurrent retries of one new decision also book once.
        decision_id = uuid4()
        results = await asyncio.gather(*[
            _order(repo, agent, PositionSide.LONG, PositionEffect.INCREASE, "2",
                   "65000.0", decision_id=decision_id)
            for _ in range(3)
        ])
        assert sorted(r.status for r in results) == ["duplicate", "duplicate", "filled"]
        assert await _count("execution_fills", agent["id"]) == 2
        await _assert_reconciled(repo, agent["id"])

    asyncio.run(body())


def test_concurrent_orders_serialize_on_the_account():
    async def body():
        repo = _repo()
        agent = await _create_agent("100")
        seen: list[FuturesAccountState] = []

        def recording(request, price, terms):
            inner = model(request, Decimal(price), terms=terms)

            def simulate(position, account):
                seen.append(account)
                return inner(position, account)

            return simulate

        async def place(terms, contracts, price):
            request = _request(agent["id"], PositionSide.LONG, PositionEffect.OPEN,
                               contracts, "1", terms.internal_symbol)
            return await repo.execute_futures_order(
                agent=agent, decision_id=uuid4(), decision={"confidence": 0.5},
                risk=APPROVED, request=request,
                simulate=recording(request, price, terms), terms=terms,
                venue=VENUE, instrument_id=terms.instrument_id, now=_now(),
            )

        # Each needs ~60 USD margin at leverage 1; together they exceed 100.
        btc, eth = await asyncio.gather(
            place(BTC, "9", "65000.0"), place(ETH, "24", "2500.00"),
        )
        statuses = sorted([btc.status, eth.status])
        assert statuses == ["filled", "refused"], (btc, eth)
        refused = btc if btc.status == "refused" else eth
        assert refused.reason == "insufficient_margin"
        assert len(seen) == 2
        # The second simulation saw the first one's committed reservation.
        assert seen[0].reserved_margin_usd == 0
        assert seen[1].reserved_margin_usd > 0
        account = await _account(agent["id"])
        assert account["reserved_margin_usd"] <= account["cash_balance_usd"] <= Decimal("100")
        await _assert_reconciled(repo, agent["id"])

    asyncio.run(body())


def test_engine_refusal_rolls_back_everything_but_the_decision():
    async def body():
        repo = _repo()
        agent = await _create_agent("10")
        before = await _account(agent["id"])
        record = await _order(repo, agent, PositionSide.LONG, PositionEffect.OPEN, "10", "65000.0")
        assert record.status == "refused" and record.reason == "insufficient_margin"
        assert await _account(agent["id"]) == before
        for table in ("execution_orders", "execution_fills", "trades", "paper_positions",
                      "position_episodes", "agent_ledger"):
            assert await _count(table, agent["id"]) == 0, table
        assert await _count("agent_decisions", agent["id"]) == 1
        risk = await _one("select * from public.risk_evaluations where decision_id = %s",
                          (record.decision_id,))
        assert risk["approved"] is True

    asyncio.run(body())


def test_stale_position_version_is_refused():
    async def body():
        repo = _repo()
        agent = await _create_agent("100")
        await _order(repo, agent, PositionSide.LONG, PositionEffect.OPEN, "10", "65000.0")
        before = await _account(agent["id"])
        record = await _order(repo, agent, PositionSide.LONG, PositionEffect.REDUCE, "5",
                              "65500.0", tamper_version=True)
        assert record.status == "refused" and record.reason == "stale_position_state"
        assert await _account(agent["id"]) == before
        assert (await repo.get_futures_position(agent["id"], SYMBOL)).contracts == 10
        assert await _count("execution_fills", agent["id"]) == 1

    asyncio.run(body())


def test_refused_risk_records_only_decision_and_evaluation():
    async def body():
        repo = _repo()
        agent = await _create_agent("100")
        risk = FuturesRiskDecision(approved=False, reason="futures_disabled",
                                   approved_contracts=ZERO, checks={"flag": False})
        record = await _order(repo, agent, PositionSide.SHORT, PositionEffect.OPEN, "10",
                              "65000.0", risk=risk)
        assert record.status == "refused" and record.reason == "futures_disabled"
        evaluation = await _one("select * from public.risk_evaluations where decision_id = %s",
                                (record.decision_id,))
        assert evaluation["approved"] is False and evaluation["approved_action"] is None
        assert evaluation["requested_action"] == "sell"
        assert evaluation["snapshot"]["checks"] == {"flag": False}
        assert await _count("execution_orders", agent["id"]) == 0
        assert await _count("agent_decisions", agent["id"]) == 1
        again = await _order(repo, agent, PositionSide.SHORT, PositionEffect.OPEN, "10",
                             "65000.0", risk=APPROVED, decision_id=record.decision_id)
        assert again.status == "duplicate" and again.reason == "already_evaluated"
        assert await _count("execution_orders", agent["id"]) == 0

    asyncio.run(body())


def test_funding_is_booked_once():
    async def body():
        repo = _repo()
        agent = await _create_agent("100")
        aid = agent["id"]
        await _order(repo, agent, PositionSide.LONG, PositionEffect.OPEN, "10", "65000.0")
        before = await _account(aid)
        position = await repo.get_futures_position(aid, SYMBOL)
        funding_time = _now() + timedelta(milliseconds=5)
        await asyncio.sleep(0.01)
        compute = funding_model(Decimal("0.0001"), Decimal("65000"), funding_time)

        async def apply():
            return await repo.apply_futures_funding(
                agent_id=aid, symbol=SYMBOL, funding_time=funding_time, compute=compute,
                venue=VENUE, instrument_id=INSTRUMENT, now=_now(),
            )

        results = await asyncio.gather(apply(), apply())
        assert sorted(results) == ["applied", "duplicate"]
        assert await apply() == "duplicate"
        events = await _all("select * from public.futures_funding_events where agent_id = %s", (aid,))
        assert len(events) == 1
        paid = events[0]["amount_usd"]
        assert paid < 0  # positive rate: longs pay
        after = await _account(aid)
        assert after["cash_balance_usd"] == before["cash_balance_usd"] + paid
        assert after["reserved_margin_usd"] == before["reserved_margin_usd"] + paid
        assert after["cumulative_funding_fee_usd"] == 0
        moved = await repo.get_futures_position(aid, SYMBOL)
        assert moved.margin_usd == position.margin_usd + paid
        assert moved.funding_net_usd == paid and moved.version == position.version + 1
        assert moved.last_funding_at == funding_time
        ledger = await _all(
            "select amount_usd from public.agent_ledger where agent_id = %s and category = 'funding_fee'",
            (aid,),
        )
        assert [r["amount_usd"] for r in ledger] == [paid]
        # Not after the watermark: nothing to book.
        early = await repo.apply_futures_funding(
            agent_id=aid, symbol=SYMBOL, funding_time=funding_time - timedelta(hours=8),
            compute=compute, venue=VENUE, instrument_id=INSTRUMENT, now=_now(),
        )
        assert early == "not_due"
        assert await repo.apply_futures_funding(
            agent_id=aid, symbol=ETH_SYMBOL, funding_time=funding_time, compute=compute,
            venue=VENUE, instrument_id=ETH_INSTRUMENT, now=_now(),
        ) == "no_position"
        await _assert_reconciled(repo, aid)

    asyncio.run(body())


def _trigger(mark: str) -> dict:
    return {
        "mark": Decimal(mark), "mark_observed_at": _now(),
        "margin_balance_usd": Decimal("32.5"), "unrealized_pnl_usd": Decimal("-30"),
        "maintenance_margin_usd": Decimal("4.5"), "estimated_liquidation_price": Decimal("32900"),
    }


def test_liquidation_steps_are_idempotent_and_deficit_never_makes_cash_negative():
    async def body():
        repo = _repo()
        agent = await _create_agent("40")
        aid = agent["id"]
        opened = await _order(repo, agent, PositionSide.LONG, PositionEffect.OPEN, "10",
                              "65000.0", leverage="2")
        assert opened.status == "filled"

        async def liquidate(decision_id, simulate_factory):
            return await repo.apply_futures_liquidation(
                agent=agent, symbol=SYMBOL, decision_id=decision_id,
                decision={"rationale": "liquidation"},
                simulate=simulate_factory, trigger=_trigger("20000"), terms=BTC,
                venue=VENUE, instrument_id=INSTRUMENT, now=_now(),
            )

        # 1: no liquidity -> deferred, no order.
        deferred_id = uuid4()
        assert await liquidate(deferred_id, lambda position, account: None) == "deferred"
        assert await liquidate(deferred_id, lambda position, account: None) == "duplicate"
        assert (await repo.get_futures_position(aid, SYMBOL)).liquidation_pending is True

        def liquidation_fill(contracts: str, price: str):
            def simulate(position, account):
                request = FuturesOrderRequest(
                    agent_id=aid, symbol=SYMBOL, side=PositionSide.LONG,
                    effect=PositionEffect.CLOSE, contracts=position.contracts,
                    leverage=position.leverage, liquidation=True,
                )
                return model(request, Decimal(price), fill_contracts=Decimal(contracts))(
                    position, account
                )

            return simulate

        # 2: partial liquidation at a crash price.
        step_two = uuid4()
        assert await liquidate(step_two, liquidation_fill("4", "20000.0")) == "partially_filled"
        # A restart retrying the same step books nothing.
        assert await liquidate(step_two, liquidation_fill("4", "20000.0")) == "duplicate"
        position = await repo.get_futures_position(aid, SYMBOL)
        assert position.contracts == 6 and position.liquidation_pending is True

        # 3: the rest, loss beyond the isolated margin -> deficit.
        step_three = uuid4()
        assert await liquidate(step_three, liquidation_fill("6", "10000.0")) == "filled"
        assert await liquidate(uuid4(), liquidation_fill("6", "10000.0")) == "no_position"

        events = await _all(
            "select * from public.futures_liquidation_events where agent_id = %s order by sequence",
            (aid,),
        )
        assert [(e["sequence"], e["status"]) for e in events] == [
            (1, "deferred_no_liquidity"), (2, "partially_filled"), (3, "filled"),
        ]
        assert events[0]["order_id"] is None and events[2]["deficit_usd"] > 0
        fills = await _all(
            "select liquidation from public.execution_fills where agent_id = %s and reduce_only",
            (aid,),
        )
        assert len(fills) == 2 and all(f["liquidation"] for f in fills)
        account = await _account(aid)
        assert account["cash_balance_usd"] >= 0
        assert account["reserved_margin_usd"] == 0
        assert account["futures_deficit_usd"] == events[2]["deficit_usd"]
        # Insolvent: no new risk.
        refused = await _order(repo, agent, PositionSide.LONG, PositionEffect.OPEN, "1", "10000.0")
        assert refused.status == "refused" and refused.reason == "insolvent"
        await _assert_reconciled(repo, aid)

    asyncio.run(body())


def test_reconcile_detects_broken_reserved_margin():
    async def body():
        repo = _repo()
        agent = await _create_agent("100")
        aid = agent["id"]
        await _order(repo, agent, PositionSide.SHORT, PositionEffect.OPEN, "10", "65000.0")
        await _assert_reconciled(repo, aid)
        async with await AsyncConnection.connect(DATABASE_URL, row_factory=dict_row) as conn:
            async with conn.cursor() as cur:
                await cur.execute(
                    "update public.paper_accounts set reserved_margin_usd = reserved_margin_usd + 1"
                    " where agent_id = %s",
                    (aid,),
                )
                await cur.execute(
                    "update public.paper_positions set contract_quantity = 11, quantity = 0.0011"
                    " where agent_id = %s",
                    (aid,),
                )
                report = await reconcile_futures_paper_state_on(cur, aid)
            await conn.rollback()
        kinds = {d["kind"] for d in report["differences"]}
        assert not report["clean"]
        assert kinds == {"reserved_margin_mismatch", "contracts_mismatch"}
        await _assert_reconciled(repo, aid)

    asyncio.run(body())


def test_mark_cache_does_not_change_economics():
    async def body():
        repo = _repo()
        agent = await _create_agent("100")
        aid = agent["id"]
        await _order(repo, agent, PositionSide.LONG, PositionEffect.OPEN, "10", "65000.0")
        before = await repo.get_futures_position_row(aid, SYMBOL)
        at = _now()
        assert await repo.update_futures_mark(
            agent_id=aid, symbol=SYMBOL, mark_price=Decimal("64000"), marked_at=at,
            unrealized_pnl_usd=Decimal("-1.0002"),
        )
        # Never back in time.
        assert not await repo.update_futures_mark(
            agent_id=aid, symbol=SYMBOL, mark_price=Decimal("63000"),
            marked_at=at - timedelta(seconds=1), unrealized_pnl_usd=Decimal("-2"),
        )
        after = await repo.get_futures_position_row(aid, SYMBOL)
        assert after["last_mark_price"] == Decimal("64000")
        for column in ("initial_margin_usd", "contract_quantity", "futures_version",
                       "average_entry_price_usd"):
            assert after[column] == before[column]
        listed = await repo.list_open_futures_positions(aid)
        assert [p.symbol for p in listed] == [SYMBOL]
        state = await repo.get_futures_account_state(aid)
        assert state.reserved_margin_usd == after["initial_margin_usd"]

    asyncio.run(body())


def test_entry_pause_blocks_open_but_not_close():
    async def body():
        repo = _repo()
        agent = await _create_agent("100")
        aid = agent["id"]
        await _order(repo, agent, PositionSide.SHORT, PositionEffect.OPEN, "10", "65000.0")
        other = await _create_agent("100")
        async with await AsyncConnection.connect(DATABASE_URL) as conn:
            await conn.execute("update public.paper_entry_control set entries_paused = true")
            await conn.commit()
        try:
            blocked = await _order(repo, other, PositionSide.SHORT, PositionEffect.OPEN, "10",
                                   "65000.0")
            closed = await _order(repo, agent, PositionSide.SHORT, PositionEffect.CLOSE, "10",
                                  "64000.0")
        finally:
            async with await AsyncConnection.connect(DATABASE_URL) as conn:
                await conn.execute("update public.paper_entry_control set entries_paused = false")
                await conn.commit()
        assert blocked.status == "refused" and blocked.reason == "paper_entry_paused"
        assert await _count("execution_orders", other["id"]) == 0
        assert await _count("position_episodes", other["id"]) == 0
        assert closed.status == "filled"
        assert await repo.get_futures_position(aid, SYMBOL) is None

    asyncio.run(body())


def test_client_order_id_shape():
    decision_id = UUID("00000000-0000-0000-0000-000000000001")
    assert client_order_id_for(decision_id) == f"paper-futures:{decision_id}"
