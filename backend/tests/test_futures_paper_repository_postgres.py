"""PostgresFuturesPaperRepository (migration 108) against a real PostgreSQL.

Plans are built by hand here (a tiny linear-contract model) so the
repository is tested independently of ``futures_paper_model``.
"""
import asyncio
import os
from dataclasses import replace
from datetime import datetime, timedelta, timezone
from decimal import Decimal
from uuid import uuid4

import pytest
from psycopg import AsyncConnection, errors
from psycopg.rows import dict_row

from app.domain.trading import OrderSide, PositionEffect, PositionSide, order_side_for
from app.services.futures_paper_repository import PostgresFuturesPaperRepository
from app.services.futures_paper_types import (
    ExecutionPlan,
    FillSlice,
    FundingAccrual,
    FuturesExecutionError,
    FuturesOrderRequest,
    FuturesPositionState,
    LedgerEntryPlan,
    LedgerEntryType,
    LiquidityRole,
    OrderOrigin,
    PositionAfter,
    RejectCode,
    ZERO,
    request_fingerprint,
)

DATABASE_URL = os.getenv("TEST_DATABASE_URL")
pg = pytest.mark.skipif(not DATABASE_URL, reason="TEST_DATABASE_URL is not configured")

SYMBOL = "BTC/USD:XPERP"
OTHER = "ETH/USD:XPERP"
CONTRACT_SIZE = Decimal("0.001")
FEE_RATE = Decimal("0.0005")
FINGERPRINT = "f" * 64
Q = Decimal("0.00000001")
T0 = datetime(2026, 10, 22, 12, 0, tzinfo=timezone.utc)


def q(value: Decimal) -> Decimal:
    return value.quantize(Q)


def repo() -> PostgresFuturesPaperRepository:
    return PostgresFuturesPaperRepository(database_url=DATABASE_URL)


async def _connect():
    return await AsyncConnection.connect(DATABASE_URL, row_factory=dict_row)


async def _agent(cash: Decimal = Decimal("1000")) -> str:
    agent_id = uuid4()
    async with await _connect() as conn:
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
            insert into public.paper_accounts (agent_id, cash_balance_usd)
            values (%s, %s)
            on conflict (agent_id) do update set cash_balance_usd = excluded.cash_balance_usd
            """,
            (agent_id, cash),
        )
        await conn.commit()
    return str(agent_id)


async def _decision(agent_id: str, symbol: str = SYMBOL) -> str:
    async with await _connect() as conn:
        row = await (await conn.execute(
            """
            insert into public.agent_decisions (agent_id, symbol, action)
            values (%s, %s, 'hold') returning id
            """,
            (agent_id, symbol),
        )).fetchone()
        await conn.commit()
    return str(row["id"])


async def _account(agent_id: str) -> dict:
    async with await _connect() as conn:
        return await (await conn.execute(
            "select * from public.paper_accounts where agent_id = %s", (agent_id,)
        )).fetchone()


async def _count(sql: str, params) -> int:
    async with await _connect() as conn:
        row = await (await conn.execute(sql, params)).fetchone()
        return int(list(row.values())[0])


def build_plan(
    agent_id: str,
    *,
    position: FuturesPositionState | None,
    side: PositionSide,
    effect: PositionEffect,
    contracts: Decimal,
    price: Decimal,
    decision_id: str | None,
    leverage: Decimal = Decimal("2"),
    requested: Decimal | None = None,
    key: str | None = None,
    origin: OrderOrigin = OrderOrigin.AGENT_DECISION,
    symbol: str = SYMBOL,
    liquidity_role: LiquidityRole = LiquidityRole.TAKER,
    fee_rate: Decimal = FEE_RATE,
    cash_available: Decimal | None = None,
    planned_at: datetime = T0,
) -> ExecutionPlan:
    """A USD-priced, USD-settled linear contract (identity FX)."""
    key = key or f"test:{uuid4()}"
    requested = requested if requested is not None else contracts
    request = FuturesOrderRequest(
        agent_id=agent_id, symbol=symbol, side=side, effect=effect,
        contracts=requested, idempotency_key=key, decision_id=decision_id,
        leverage=leverage if effect is PositionEffect.OPEN else None,
        origin=origin,
    )
    base = contracts * CONTRACT_SIZE
    fee = q(base * price * fee_rate)
    adding = effect in (PositionEffect.OPEN, PositionEffect.INCREASE)
    ledger: list[LedgerEntryPlan] = []
    realized = ZERO
    deficit = ZERO
    before_contracts = position.contracts if position else ZERO
    before_margin = position.initial_margin_usd if position else ZERO
    if adding:
        margin = q(base * price / leverage)
        ledger.append(LedgerEntryPlan(
            LedgerEntryType.MARGIN_RESERVE, margin, margin, "USD", f"{key}:margin",
        ))
        after_contracts = before_contracts + contracts
        old_avg = position.average_entry_price_native if position else ZERO
        avg = (old_avg * before_contracts + price * contracts) / after_contracts
        after_margin = before_margin + margin
        lev = position.leverage if position else leverage
    else:
        assert position is not None
        after_contracts = before_contracts - contracts
        release = (
            before_margin if after_contracts == 0
            else q(before_margin * contracts / before_contracts)
        )
        ledger.append(LedgerEntryPlan(
            LedgerEntryType.MARGIN_RELEASE, -release, -release, "USD", f"{key}:margin",
        ))
        sign = 1 if side is PositionSide.LONG else -1
        realized = q(sign * base * (price - position.average_entry_price_native))
        ledger.append(LedgerEntryPlan(
            LedgerEntryType.REALIZED_PNL, realized, realized, "USD", f"{key}:pnl:0",
            details={"slice_index": 0},
        ))
        avg = position.average_entry_price_native
        after_margin = before_margin - release
        lev = position.leverage
    fee_details = {"slice_index": 0, "liquidity_role": liquidity_role.value}
    ledger.append(LedgerEntryPlan(
        LedgerEntryType.TRADING_FEE, -fee, -fee, "USD", f"{key}:fee:0", details=fee_details,
    ))
    cash_delta = sum(
        (e.amount_usd for e in ledger if e.entry_type in (
            LedgerEntryType.TRADING_FEE, LedgerEntryType.REALIZED_PNL)),
        ZERO,
    )
    margin_delta = sum(
        (e.amount_usd for e in ledger if e.entry_type in (
            LedgerEntryType.MARGIN_RESERVE, LedgerEntryType.MARGIN_RELEASE)),
        ZERO,
    )
    if cash_available is not None and cash_delta < 0:
        # cash_available = cash - reserved after this plan's release.
        shortfall = -cash_delta - cash_available
        if shortfall > 0:
            deficit = q(shortfall)
            ledger.append(LedgerEntryPlan(
                LedgerEntryType.INSOLVENCY_DEFICIT, deficit, deficit, "USD",
                f"{key}:insolvency",
            ))
    fill = FillSlice(
        contracts=contracts, base_quantity=base, price_native=price,
        reference_price_native=price, liquidity_role=liquidity_role,
        fee_settle=fee, fee_usd=fee, slippage_cost_usd=Decimal("0.01"),
        realized_pnl_settle=realized, realized_pnl_usd=realized,
    )
    after = PositionAfter(
        side=side if after_contracts > 0 else None,
        contracts=after_contracts,
        base_quantity=after_contracts * CONTRACT_SIZE,
        average_entry_price_native=avg,
        leverage=lev,
        initial_margin_usd=after_margin,
        maintenance_margin_usd=q(after_contracts * CONTRACT_SIZE * price * Decimal("0.004")),
        liquidation_price_native=Decimal("50000") if after_contracts > 0 else None,
    )
    return ExecutionPlan(
        request=request,
        order_side=order_side_for(side, effect),
        reduce_only=not adding,
        instrument_id="BTC-USD_UM_XPERP-TEST",
        metadata_fingerprint=FINGERPRINT,
        price_currency="USD",
        settle_currency="USD",
        requested_contracts=requested,
        filled_contracts=contracts,
        fills=(fill,),
        ledger=tuple(ledger),
        position_before=position,
        position_after=after,
        cash_delta_usd=cash_delta,
        reserved_margin_delta_usd=margin_delta,
        insolvency_deficit_delta_usd=deficit,
        risk_snapshot={"test": True},
        market_snapshot={"mark": str(price)},
        planned_at=planned_at,
    )


async def _apply(agent_id, **kwargs):
    async with repo().lock_agent(agent_id) as state:
        position = state.position(kwargs.get("symbol", SYMBOL))
        plan = build_plan(agent_id, position=position, **kwargs)
        result = await state.apply(plan)
        return result, state.account, state.position(kwargs.get("symbol", SYMBOL))


@pg
@pytest.mark.parametrize("side", [PositionSide.LONG, PositionSide.SHORT])
def test_open_increase_reduce_close_round_trip(side):
    async def body():
        agent_id = await _agent()
        decision = await _decision(agent_id)
        result, account, position = await _apply(
            agent_id, side=side, effect=PositionEffect.OPEN, contracts=Decimal("10"),
            price=Decimal("100000"), decision_id=decision,
        )
        assert result.status == "filled" and not result.replayed
        # 10 contracts x 0.001 x 100000 = 1000 notional, leverage 2 -> 500 margin.
        assert account.reserved_margin_usd == Decimal("500")
        assert account.cash_balance_usd == Decimal("1000") - Decimal("0.5")
        assert position.side is side and position.contracts == Decimal("10")
        assert position.base_quantity == Decimal("0.01")
        assert position.average_entry_price_native == Decimal("100000")
        assert position.price_currency == "USD" and position.leverage == Decimal("2")

        _, account, position = await _apply(
            agent_id, side=side, effect=PositionEffect.INCREASE, contracts=Decimal("2"),
            price=Decimal("106000"), decision_id=decision,
        )
        assert position.contracts == Decimal("12")
        assert position.average_entry_price_native == Decimal("101000")
        assert account.reserved_margin_usd == Decimal("606")

        _, account, position = await _apply(
            agent_id, side=side, effect=PositionEffect.REDUCE, contracts=Decimal("6"),
            price=Decimal("102000"), decision_id=decision,
        )
        assert position.contracts == Decimal("6")
        assert position.initial_margin_usd == Decimal("303")
        assert account.reserved_margin_usd == Decimal("303")
        expected_pnl = Decimal("6") if side is PositionSide.LONG else Decimal("-6")
        assert account.realized_pnl_usd == expected_pnl
        assert position.average_entry_price_native == Decimal("101000")

        result, account, position = await _apply(
            agent_id, side=side, effect=PositionEffect.CLOSE, contracts=Decimal("6"),
            price=Decimal("101000"), decision_id=decision,
        )
        assert position is None
        assert account.reserved_margin_usd == ZERO
        fees = q(Decimal("0.5") + Decimal("0.106") + Decimal("0.306") + Decimal("0.303"))
        assert account.cash_balance_usd == Decimal("1000") + expected_pnl - fees
        raw = await _account(agent_id)
        assert raw["cumulative_exchange_fee_usd"] == fees
        assert raw["cumulative_slippage_cost_usd"] == Decimal("0.04")
        assert raw["insolvency_deficit_usd"] == 0

        async with await _connect() as conn:
            episode = await (await conn.execute(
                "select * from public.position_episodes where id = %s",
                (result.position_episode_id,),
            )).fetchone()
            assert episode["closed_at"] is not None and episode["market_type"] == "FUTURES"
            assert episode["position_side"] == side.value and episode["venue"] == "okx"
            fills = await (await conn.execute(
                """
                select ef.*, eo.request_fingerprint, eo.status as order_status
                  from public.execution_fills ef join public.execution_orders eo on eo.id = ef.order_id
                 where ef.position_episode_id = %s order by eo.created_at, ef.id
                """,
                (result.position_episode_id,),
            )).fetchall()
            assert len(fills) == 4
            assert all(f["exchange"] == "paper_futures" and f["liquidity_role"] == "taker" for f in fills)
            assert {f["order_status"] for f in fills} == {"filled"}
            trades = await (await conn.execute(
                "select count(*) as n from public.trades where position_episode_id = %s",
                (result.position_episode_id,),
            )).fetchone()
            assert trades["n"] == 0
            ledger = await (await conn.execute(
                """
                select count(*) filter (where fill_id is not null) as linked, count(*) as n
                  from public.futures_paper_ledger_entries where position_episode_id = %s
                """,
                (result.position_episode_id,),
            )).fetchone()
            assert ledger["n"] == 10 and ledger["linked"] == 6
        assert await repo().reconcile(agent_id) == []

    asyncio.run(body())


@pg
def test_idempotent_replay_and_fingerprint_conflict():
    async def body():
        agent_id = await _agent()
        decision = await _decision(agent_id)
        key = f"replay:{uuid4()}"
        first, account, _ = await _apply(
            agent_id, side=PositionSide.LONG, effect=PositionEffect.OPEN,
            contracts=Decimal("5"), price=Decimal("100000"), decision_id=decision, key=key,
        )
        async with repo().lock_agent(agent_id) as state:
            plan = build_plan(
                agent_id, position=None, side=PositionSide.LONG, effect=PositionEffect.OPEN,
                contracts=Decimal("5"), price=Decimal("100000"), decision_id=decision, key=key,
            )
            found = await state.find_order(plan.request.client_order_id)
            assert found.replayed and found.order_id == first.order_id
            assert found.fill_ids == first.fill_ids and found.filled_contracts == Decimal("5")
            assert await state.request_fingerprint(plan.request.client_order_id) == request_fingerprint(plan.request)
            # apply() itself also replays instead of writing twice.
            replay = await state.apply(plan)
            assert replay.replayed and replay.order_id == first.order_id
            different = replace(plan, request=replace(plan.request, contracts=Decimal("6")))
            with pytest.raises(FuturesExecutionError) as exc:
                await state.apply(different)
            assert exc.value.code == RejectCode.IDEMPOTENCY_CONFLICT
        assert (await _account(agent_id))["reserved_margin_usd"] == account.reserved_margin_usd
        assert await _count(
            "select count(*) from public.execution_orders where client_order_id = %s",
            (f"paper-futures:{key}",),
        ) == 1

    asyncio.run(body())


@pg
def test_rollback_on_exception_leaves_nothing():
    async def body():
        agent_id = await _agent()
        decision = await _decision(agent_id)
        with pytest.raises(RuntimeError, match="boom"):
            async with repo().lock_agent(agent_id) as state:
                plan = build_plan(
                    agent_id, position=None, side=PositionSide.SHORT,
                    effect=PositionEffect.OPEN, contracts=Decimal("3"),
                    price=Decimal("100000"), decision_id=decision,
                )
                await state.apply(plan)
                assert state.account.reserved_margin_usd > 0
                raise RuntimeError("boom")
        account = await _account(agent_id)
        assert account["reserved_margin_usd"] == 0 and account["cash_balance_usd"] == 1000
        for table in ("execution_orders", "futures_paper_ledger_entries", "position_episodes", "paper_positions"):
            assert await _count(f"select count(*) from public.{table} where agent_id = %s", (agent_id,)) == 0

    asyncio.run(body())


@pg
def test_stale_state_and_missing_account():
    async def body():
        agent_id = await _agent()
        decision = await _decision(agent_id)
        _, _, position = await _apply(
            agent_id, side=PositionSide.LONG, effect=PositionEffect.OPEN,
            contracts=Decimal("4"), price=Decimal("100000"), decision_id=decision,
        )
        stale = replace(position, contracts=Decimal("5"))
        async with repo().lock_agent(agent_id) as state:
            plan = build_plan(
                agent_id, position=stale, side=PositionSide.LONG,
                effect=PositionEffect.REDUCE, contracts=Decimal("1"),
                price=Decimal("100000"), decision_id=decision,
            )
            with pytest.raises(FuturesExecutionError) as exc:
                await state.apply(plan)
            assert exc.value.code == RejectCode.STALE_STATE
        async with repo().lock_agent(agent_id) as state:
            # OPEN while a position exists is stale too.
            plan = build_plan(
                agent_id, position=None, side=PositionSide.LONG,
                effect=PositionEffect.OPEN, contracts=Decimal("1"),
                price=Decimal("100000"), decision_id=decision,
            )
            with pytest.raises(FuturesExecutionError) as exc:
                await state.apply(plan)
            assert exc.value.code == RejectCode.STALE_STATE
        with pytest.raises(FuturesExecutionError) as exc:
            async with repo().lock_agent(str(uuid4())):
                pass
        assert exc.value.code == "paper_account_missing"

    asyncio.run(body())


@pg
def test_partial_fill_cancels_ioc_remainder():
    async def body():
        agent_id = await _agent()
        decision = await _decision(agent_id)
        result, _, position = await _apply(
            agent_id, side=PositionSide.LONG, effect=PositionEffect.OPEN,
            contracts=Decimal("3"), requested=Decimal("5"),
            price=Decimal("100000"), decision_id=decision,
        )
        assert result.status == "partially_filled" and position.contracts == Decimal("3")
        async with await _connect() as conn:
            events = await (await conn.execute(
                "select status from public.execution_order_events where order_id = %s order by event_sequence",
                (result.order_id,),
            )).fetchall()
            order = await (await conn.execute(
                "select status, contract_quantity, requested_quantity from public.execution_orders where id = %s",
                (result.order_id,),
            )).fetchone()
        assert [e["status"] for e in events] == ["submitted", "partially_filled", "cancelled"]
        assert order["status"] == "cancelled" and order["contract_quantity"] == 5
        assert order["requested_quantity"] == Decimal("0.005")
        async with repo().lock_agent(agent_id) as state:
            replay = await state.find_order(result.client_order_id)
        assert replay.status == "partially_filled" and replay.filled_contracts == Decimal("3")

    asyncio.run(body())


@pg
def test_reserved_margin_is_never_spendable_by_spot_cash_decrease():
    async def body():
        agent_id = await _agent()
        decision = await _decision(agent_id)
        await _apply(
            agent_id, side=PositionSide.LONG, effect=PositionEffect.OPEN,
            contracts=Decimal("16"), price=Decimal("100000"), decision_id=decision,
        )
        async with await _connect() as conn:
            with pytest.raises(errors.CheckViolation, match="paper_accounts_reserved_margin_check"):
                # A SPOT-style buy that would leave cash below reserved margin.
                await conn.execute(
                    "update public.paper_accounts set cash_balance_usd = 700 where agent_id = %s",
                    (agent_id,),
                )

    asyncio.run(body())


@pg
def test_concurrent_applies_serialize_and_only_one_fits():
    async def body():
        agent_id = await _agent()
        decision = await _decision(agent_id)
        winners = []

        async def attempt(symbol):
            # 14 contracts at 100000 / leverage 2 = 700 margin; two do not fit.
            async with repo().lock_agent(agent_id) as state:
                plan = build_plan(
                    agent_id, position=state.position(symbol), side=PositionSide.LONG,
                    effect=PositionEffect.OPEN, contracts=Decimal("14"),
                    price=Decimal("100000"), decision_id=decision, symbol=symbol,
                )
                await asyncio.sleep(0.05)
                return await state.apply(plan)

        results = await asyncio.gather(attempt(SYMBOL), attempt(OTHER), return_exceptions=True)
        for item in results:
            if isinstance(item, BaseException):
                assert isinstance(item, FuturesExecutionError)
                assert item.code == RejectCode.INSUFFICIENT_MARGIN
            else:
                winners.append(item)
        assert len(winners) == 1
        account = await _account(agent_id)
        assert account["reserved_margin_usd"] == Decimal("700")
        assert await repo().reconcile(agent_id) == []

    asyncio.run(body())


@pg
def test_loss_beyond_free_cash_books_insolvency_deficit():
    async def body():
        agent_id = await _agent(Decimal("100"))
        decision = await _decision(agent_id)
        # Two positions: 80 margin on BTC, 15 margin on ETH -> free cash 5 - fees.
        await _apply(
            agent_id, side=PositionSide.LONG, effect=PositionEffect.OPEN,
            contracts=Decimal("16"), price=Decimal("10000"), decision_id=decision,
            leverage=Decimal("2"),
        )
        _, account, _ = await _apply(
            agent_id, side=PositionSide.LONG, effect=PositionEffect.OPEN,
            contracts=Decimal("3"), price=Decimal("10000"), decision_id=decision,
            symbol=OTHER,
        )
        assert account.reserved_margin_usd == Decimal("95")
        async with repo().lock_agent(agent_id) as state:
            position = state.position(SYMBOL)
            # Close BTC at 4000: loss 0.016 * 6000 = 96, far above free cash.
            free_after_release = state.account.cash_balance_usd - (
                state.account.reserved_margin_usd - position.initial_margin_usd
            )
            plan = build_plan(
                agent_id, position=position, side=PositionSide.LONG,
                effect=PositionEffect.CLOSE, contracts=Decimal("16"),
                price=Decimal("4000"), decision_id=decision,
                cash_available=free_after_release,
            )
            await state.apply(plan)
            account = state.account
        assert account.realized_pnl_usd == Decimal("-96")
        # Cash lowered to exactly the other position's reserved margin.
        assert account.reserved_margin_usd == Decimal("15")
        assert account.cash_balance_usd == Decimal("15")
        assert account.insolvency_deficit_usd > 0
        assert await repo().reconcile(agent_id) == []

    asyncio.run(body())


@pg
def test_maker_rebate_is_stored_as_zero_usd_fee_and_signed_in_ledger():
    async def body():
        agent_id = await _agent()
        decision = await _decision(agent_id)
        async with repo().lock_agent(agent_id) as state:
            plan = build_plan(
                agent_id, position=None, side=PositionSide.LONG,
                effect=PositionEffect.OPEN, contracts=Decimal("10"),
                price=Decimal("100000"), decision_id=decision,
                liquidity_role=LiquidityRole.MAKER, fee_rate=Decimal("-0.0001"),
            )
            result = await state.apply(plan)
        async with await _connect() as conn:
            fill = await (await conn.execute(
                "select exchange_fee_usd, fee_native, liquidity_role from public.execution_fills where order_id = %s",
                (result.order_id,),
            )).fetchone()
            fee = await (await conn.execute(
                "select amount_usd from public.futures_paper_ledger_entries where order_id = %s and entry_type = 'trading_fee'",
                (result.order_id,),
            )).fetchone()
        assert fill["exchange_fee_usd"] == 0 and fill["fee_native"] == Decimal("-0.1")
        assert fee["amount_usd"] == Decimal("0.1")
        account = await _account(agent_id)
        assert account["cash_balance_usd"] == Decimal("1000.1")
        assert account["cumulative_exchange_fee_usd"] == 0

    asyncio.run(body())


@pg
def test_non_usd_price_needs_explicit_usd_price():
    async def body():
        agent_id = await _agent()
        decision = await _decision(agent_id)
        async with repo().lock_agent(agent_id) as state:
            plan = build_plan(
                agent_id, position=None, side=PositionSide.LONG,
                effect=PositionEffect.OPEN, contracts=Decimal("1"),
                price=Decimal("100000"), decision_id=decision,
            )
            usdc = replace(plan, price_currency="USDC", settle_currency="USDC")
            with pytest.raises(FuturesExecutionError) as exc:
                await state.apply(usdc)
            assert exc.value.code == RejectCode.FX_MISSING
            priced = replace(usdc, fills=(replace(plan.fills[0], price_usd=Decimal("99990")),))
            await state.apply(priced)
            position = state.position(SYMBOL)
        assert position.price_currency == "USDC"
        async with await _connect() as conn:
            row = await (await conn.execute(
                """
                select pp.liquidation_price_usd, pp.liquidation_price_native,
                       pp.average_entry_price_usd, ef.fill_price_usd, ef.fill_price_native
                  from public.paper_positions pp
                  join public.execution_fills ef on ef.position_episode_id = pp.position_episode_id
                 where pp.agent_id = %s
                """,
                (agent_id,),
            )).fetchone()
        # A USDC price is never relabelled as USD.
        assert row["liquidation_price_usd"] is None and row["liquidation_price_native"] == 50000
        assert row["fill_price_usd"] == Decimal("99990") and row["fill_price_native"] == 100000
        assert row["average_entry_price_usd"] == Decimal("99990")

    asyncio.run(body())


def _accrual(agent_id, position, *, at, amount):
    return FundingAccrual(
        agent_id=agent_id, position_episode_id=position.position_episode_id,
        symbol=position.symbol, instrument_id=position.instrument_id,
        funding_time=at, side=position.side, base_quantity=position.base_quantity,
        mark_price_native=Decimal("100000"), funding_rate=Decimal("0.0001"),
        amount_settle=amount, amount_usd=amount, settle_currency="USD",
        fx={"identity": True},
    )


@pg
def test_funding_is_applied_once_and_never_consumes_reserved_margin():
    async def body():
        agent_id = await _agent()
        decision = await _decision(agent_id)
        _, _, position = await _apply(
            agent_id, side=PositionSide.LONG, effect=PositionEffect.OPEN,
            contracts=Decimal("10"), price=Decimal("100000"), decision_id=decision,
        )
        at = T0 + timedelta(hours=8)
        accrual = _accrual(agent_id, position, at=at, amount=Decimal("-0.1"))
        async with repo().lock_agent(agent_id) as state:
            assert await state.apply_funding([accrual]) == 1
            assert state.position(SYMBOL).last_funding_at == at
        async with repo().lock_agent(agent_id) as state:
            assert await state.apply_funding([accrual]) == 0
        account = await _account(agent_id)
        assert account["cash_balance_usd"] == Decimal("1000") - Decimal("0.5") - Decimal("0.1")
        assert account["futures_funding_usd"] == Decimal("-0.1")
        assert account["cumulative_funding_fee_usd"] == 0
        # A payment far beyond free cash stops at the reserved margin.
        big = _accrual(agent_id, position, at=at + timedelta(hours=8), amount=Decimal("-600"))
        async with repo().lock_agent(agent_id) as state:
            assert await state.apply_funding([big]) == 1
            assert state.account.cash_balance_usd == state.account.reserved_margin_usd == Decimal("500")
            assert state.account.insolvency_deficit_usd == Decimal("100.6")
        assert await _count(
            "select count(*) from public.futures_paper_funding_events where position_episode_id = %s",
            (position.position_episode_id,),
        ) == 2
        assert await repo().reconcile(agent_id) == []

    asyncio.run(body())


@pg
def test_liquidation_without_decision_and_sequence_uniqueness():
    async def body():
        agent_id = await _agent()
        decision = await _decision(agent_id)
        _, _, position = await _apply(
            agent_id, side=PositionSide.SHORT, effect=PositionEffect.OPEN,
            contracts=Decimal("10"), price=Decimal("100000"), decision_id=decision,
        )
        episode = position.position_episode_id
        async with repo().lock_agent(agent_id) as state:
            n = await state.liquidation_count(episode)
            assert n == 0
            plan = build_plan(
                agent_id, position=state.position(SYMBOL), side=PositionSide.SHORT,
                effect=PositionEffect.REDUCE, contracts=Decimal("4"),
                price=Decimal("140000"), decision_id=None,
                origin=OrderOrigin.LIQUIDATION, key=f"liquidation:{episode}:{n}",
            )
            result = await state.apply(plan)
            await state.record_liquidation(
                position_episode_id=episode, symbol=SYMBOL, sequence=n, kind="partial",
                trigger_mark_price_native=Decimal("140000"),
                position_equity_usd=Decimal("100"), maintenance_margin_usd=Decimal("110"),
                contracts_before=Decimal("10"), contracts_liquidated=Decimal("4"),
                order_id=result.order_id, details={"tier": 2},
            )
        assert await repo().liquidation_count(episode) == 1
        async with await _connect() as conn:
            order = await (await conn.execute(
                "select decision_id, origin, reduce_only from public.execution_orders where id = %s",
                (result.order_id,),
            )).fetchone()
        assert order == {"decision_id": None, "origin": "liquidation", "reduce_only": True}
        # Same sequence again: unique violation, and the whole transaction
        # (including the second liquidation order) rolls back.
        with pytest.raises(errors.UniqueViolation):
            async with repo().lock_agent(agent_id) as state:
                plan = build_plan(
                    agent_id, position=state.position(SYMBOL), side=PositionSide.SHORT,
                    effect=PositionEffect.REDUCE, contracts=Decimal("1"),
                    price=Decimal("140000"), decision_id=None,
                    origin=OrderOrigin.LIQUIDATION, key=f"liquidation:{episode}:dup",
                )
                again = await state.apply(plan)
                await state.record_liquidation(
                    position_episode_id=episode, symbol=SYMBOL, sequence=0, kind="partial",
                    trigger_mark_price_native=Decimal("140000"),
                    position_equity_usd=Decimal("1"), maintenance_margin_usd=Decimal("2"),
                    contracts_before=Decimal("6"), contracts_liquidated=Decimal("1"),
                    order_id=again.order_id,
                )
        assert await _count(
            "select count(*) from public.execution_orders where client_order_id = %s",
            (f"paper-futures:liquidation:{episode}:dup",),
        ) == 0
        # A non-liquidation order without a decision is refused by the DB.
        with pytest.raises(errors.CheckViolation, match="decision_identity"):
            async with repo().lock_agent(agent_id) as state:
                plan = build_plan(
                    agent_id, position=state.position(SYMBOL), side=PositionSide.SHORT,
                    effect=PositionEffect.REDUCE, contracts=Decimal("1"),
                    price=Decimal("100000"), decision_id=None,
                )
                await state.apply(plan)
        assert await repo().reconcile(agent_id) == []

    asyncio.run(body())


@pg
def test_record_rejection_is_idempotent_and_needs_identity():
    async def body():
        agent_id = await _agent()
        decision = await _decision(agent_id)
        request = FuturesOrderRequest(
            agent_id=agent_id, symbol=SYMBOL, side=PositionSide.SHORT,
            effect=PositionEffect.OPEN, contracts=Decimal("2"),
            idempotency_key=f"reject:{uuid4()}", decision_id=decision,
            leverage=Decimal("2"),
        )
        details = {"instrument_id": "BTC-USD_UM_XPERP-TEST", "contract_size": "0.001"}
        async with repo().lock_agent(agent_id) as state:
            first = await state.record_rejection(request, code=RejectCode.NO_LIQUIDITY, details=details)
            assert first.order_id and first.status == "rejected"
            again = await state.record_rejection(request, code=RejectCode.NO_LIQUIDITY, details=details)
            assert again.replayed and again.order_id == first.order_id
            assert again.reject_code == RejectCode.NO_LIQUIDITY.value
            anonymous = replace(request, decision_id=None, idempotency_key=f"anon:{uuid4()}")
            skipped = await state.record_rejection(anonymous, code="x", details=details)
            assert skipped.order_id == ""
            unknown = replace(request, idempotency_key=f"meta:{uuid4()}")
            skipped = await state.record_rejection(unknown, code=RejectCode.METADATA_MISSING, details={})
            assert skipped.order_id == ""
        async with await _connect() as conn:
            order = await (await conn.execute(
                "select status, side, requested_quantity from public.execution_orders where id = %s",
                (first.order_id,),
            )).fetchone()
            events = await (await conn.execute(
                "select status from public.execution_order_events where order_id = %s order by event_sequence",
                (first.order_id,),
            )).fetchall()
        assert order == {"status": "rejected", "side": "sell", "requested_quantity": Decimal("0.002")}
        assert [e["status"] for e in events] == ["submitted", "rejected"]
        assert (await _account(agent_id))["cash_balance_usd"] == 1000

    asyncio.run(body())


@pg
def test_base_quantity_at_and_open_positions_listing():
    async def body():
        agent_id = await _agent()
        decision = await _decision(agent_id)
        _, _, position = await _apply(
            agent_id, side=PositionSide.LONG, effect=PositionEffect.OPEN,
            contracts=Decimal("10"), price=Decimal("100000"), decision_id=decision,
            planned_at=T0,
        )
        await _apply(
            agent_id, side=PositionSide.LONG, effect=PositionEffect.REDUCE,
            contracts=Decimal("4"), price=Decimal("100000"), decision_id=decision,
            planned_at=T0 + timedelta(hours=2),
        )
        episode = position.position_episode_id
        r = repo()
        assert await r.base_quantity_at(episode, T0 - timedelta(seconds=1)) == 0
        assert await r.base_quantity_at(episode, T0 + timedelta(hours=1)) == Decimal("0.01")
        assert await r.base_quantity_at(episode, T0 + timedelta(hours=3)) == Decimal("0.006")
        listed = await r.list_open_futures_positions(agent_id)
        assert [p.contracts for p in listed] == [Decimal("6")]

    asyncio.run(body())


@pg
def test_reconcile_detects_manual_discrepancy():
    async def body():
        agent_id = await _agent()
        decision = await _decision(agent_id)
        await _apply(
            agent_id, side=PositionSide.LONG, effect=PositionEffect.OPEN,
            contracts=Decimal("10"), price=Decimal("100000"), decision_id=decision,
        )
        assert await repo().reconcile(agent_id) == []
        async with await _connect() as conn:
            await conn.execute(
                "update public.paper_positions set contract_quantity = 11, initial_margin_usd = 501 where agent_id = %s",
                (agent_id,),
            )
            await conn.commit()
        kinds = {item["kind"] for item in await repo().reconcile(agent_id)}
        assert kinds == {
            "reserved_margin_mismatch",
            "position_fills_mismatch",
            "position_margin_ledger_mismatch",
        }

    asyncio.run(body())


@pg
def test_market_and_funding_snapshot_reads():
    symbol = f"T{uuid4().hex[:6].upper()}/USD:XPERP"
    funding_time = T0 + timedelta(hours=8)

    async def body():
        async with await _connect() as conn:
            for observed, mark, next_at in (
                (funding_time - timedelta(minutes=30), "100", funding_time),
                (funding_time - timedelta(minutes=2), "101", funding_time),
                (funding_time + timedelta(minutes=1), "102", funding_time + timedelta(hours=8)),
            ):
                await conn.execute(
                    """
                    insert into public.futures_market_snapshots (
                      venue, internal_symbol, instrument_id, price_currency, mark_price,
                      mark_observed_at, funding_status, funding_rate, next_funding_at,
                      source, observed_at
                    ) values ('okx', %s, 'INST-1', 'USD', %s, %s, 'rate_published', 0.0001, %s, 'test', %s)
                    """,
                    (symbol, Decimal(mark), observed, next_at, observed),
                )
            await conn.commit()
        r = repo()
        latest = await r.latest_market_snapshot(symbol)
        assert latest.mark_price == Decimal("102")
        before = await r.latest_market_snapshot(symbol, at=funding_time)
        assert before.mark_price == Decimal("101") and before.funding.rate == Decimal("0.0001")
        snap = await r.funding_snapshot_for(symbol, funding_time, 300)
        assert snap.mark_price_native == Decimal("101") and snap.funding_rate == Decimal("0.0001")
        assert await r.funding_snapshot_for(symbol, funding_time, 60) is None
        assert await r.funding_snapshot_for(symbol, funding_time + timedelta(hours=16), 300) is None

    asyncio.run(body())


@pg
def test_new_tables_are_append_only():
    async def body():
        agent_id = await _agent()
        decision = await _decision(agent_id)
        _, _, position = await _apply(
            agent_id, side=PositionSide.LONG, effect=PositionEffect.OPEN,
            contracts=Decimal("10"), price=Decimal("100000"), decision_id=decision,
        )
        async with repo().lock_agent(agent_id) as state:
            await state.apply_funding([_accrual(agent_id, position, at=T0 + timedelta(hours=8), amount=Decimal("-0.1"))])
        async with await _connect() as conn:
            for table in ("futures_paper_ledger_entries", "futures_paper_funding_events"):
                for statement in (
                    f"update public.{table} set created_at = now() where agent_id = %s",
                    f"delete from public.{table} where agent_id = %s",
                ):
                    with pytest.raises(errors.RaiseException, match="append-only"):
                        async with conn.transaction():
                            await conn.execute(statement, (agent_id,))

    asyncio.run(body())
