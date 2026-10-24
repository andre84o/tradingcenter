"""Pure futures PAPER model (phase C): fills, PnL, margin, FX, liquidation."""
from __future__ import annotations

from dataclasses import replace
from datetime import datetime, timedelta, timezone
from decimal import Decimal
from types import SimpleNamespace

import pytest

from app.domain.trading import OrderSide, PositionEffect, PositionSide
from app.services.futures_paper_model import (
    FuturesExecutionParams,
    build_execution_plan,
    convert_amount,
    convert_price,
    effective_leverage_cap,
    fee_amount,
    fee_rate_for,
    fees_from_settings,
    funding_payment,
    fx_quotes_from_usdc_usd,
    identity_fx,
    liquidation_price,
    plan_liquidation,
    pnl_for,
    position_health,
    simulate_fills,
    validate_contracts,
    weighted_average_entry,
)
from app.services.futures_paper_types import (
    BookLevel,
    FeeSchedule,
    FuturesAccountState,
    FuturesExecutionError,
    FuturesMarketInputs,
    FuturesOrderRequest,
    FuturesPositionState,
    FxQuote,
    LedgerEntryType,
    LiquidityRole,
    OrderBook,
    OrderOrigin,
    OrderType,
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

D = Decimal
NOW = datetime(2026, 1, 1, 12, 0, tzinfo=timezone.utc)
SYMBOL = "BTC/USD:XPERP"
INST = "BTC-USD_UM_XPERP-310404"
PARAMS = FuturesExecutionParams(verified_settle_currencies=frozenset({"USD", "USDC"}))


def spec(**overrides) -> FuturesInstrumentSpec:
    values = dict(
        internal_symbol=SYMBOL,
        instrument_id=INST,
        instrument_family="BTC-USD_UM",
        rule_type="xperp",
        state="live",
        contract_type="linear",
        contract_value=D("0.01"),
        contract_value_currency="BTC",
        contract_multiplier=D("1"),
        settle_currency="USD",
        tick_size=D("0.1"),
        lot_size=D("1"),
        min_size=D("1"),
        max_leverage=D("50"),
        listed_at=None,
        expires_at=None,
        raw={},
    )
    values.update(overrides)
    return FuturesInstrumentSpec(**values)


def market(
    *,
    mark: str = "60000",
    bid: str | None = "59999.9",
    ask: str | None = "60000.1",
    mark_age: int = 1,
    quote_age: int = 1,
) -> FuturesMarketSnapshot:
    return FuturesMarketSnapshot(
        internal_symbol=SYMBOL,
        instrument_id=INST,
        price_currency="USD",
        mark_price=D(mark),
        mark_observed_at=NOW - timedelta(seconds=mark_age),
        index_price=None,
        index_observed_at=None,
        last_price=D(mark),
        bid_price=D(bid) if bid else None,
        ask_price=D(ask) if ask else None,
        quote_observed_at=NOW - timedelta(seconds=quote_age),
        funding=FundingObservation(
            FundingStatus.RATE_PUBLISHED, rate=D("0.0001"),
            next_funding_at=NOW + timedelta(hours=1),
        ),
        observed_at=NOW,
    )


def book(age: int = 1, bids=None, asks=None) -> OrderBook:
    return OrderBook(
        bids=tuple(
            BookLevel(D(p), D(c))
            for p, c in (bids or [("59999.9", "5"), ("59999.5", "10"), ("59999.0", "20")])
        ),
        asks=tuple(
            BookLevel(D(p), D(c))
            for p, c in (asks or [("60000.1", "5"), ("60000.5", "10"), ("60001.0", "20")])
        ),
        observed_at=NOW - timedelta(seconds=age),
    )


TIERS = (
    PositionTier(1, D("0"), D("100"), D("0.004"), D("0.02"), D("50")),
    PositionTier(2, D("101"), D("1000"), D("0.01"), D("0.05"), D("20")),
)
FEES = FeeSchedule(maker_rate=D("0.0002"), taker_rate=D("0.0005"), source="test")


def inputs(**overrides) -> FuturesMarketInputs:
    values = dict(
        symbol=SYMBOL,
        instrument=spec(),
        market=market(),
        order_book=book(),
        tiers=TIERS,
        fees=FEES,
        funding_model=FundingModel.PERIODIC_VERIFIED,
        fx={},
        contract_blockers=(),
        as_of=NOW,
    )
    values.update(overrides)
    return FuturesMarketInputs(**values)


def account(cash: str = "100000", reserved: str = "0") -> FuturesAccountState:
    return FuturesAccountState(
        agent_id="agent-1",
        cash_balance_usd=D(cash),
        reserved_margin_usd=D(reserved),
        realized_pnl_usd=D("0"),
    )


def position(
    side: PositionSide = PositionSide.LONG,
    contracts: str = "10",
    avg: str = "60000",
    leverage: str = "2",
    margin: str | None = None,
    instrument: FuturesInstrumentSpec | None = None,
    settle: str = "USD",
) -> FuturesPositionState:
    inst = instrument or spec(settle_currency=settle)
    c = D(contracts)
    q = c * D("0.01")
    initial = D(margin) if margin is not None else q * D(avg) / D(leverage)
    return FuturesPositionState(
        agent_id="agent-1",
        symbol=SYMBOL,
        instrument_id=INST,
        position_episode_id="episode-1",
        side=side,
        contracts=c,
        base_quantity=q,
        contract_size=D("0.01"),
        average_entry_price_native=D(avg),
        price_currency="USD",
        settle_currency=settle,
        leverage=D(leverage),
        initial_margin_usd=initial,
        maintenance_margin_usd=D("0"),
        liquidation_price_native=None,
        instrument_metadata_fingerprint=inst.metadata_fingerprint,
        opened_at=NOW - timedelta(days=1),
    )


def request(
    side: PositionSide = PositionSide.LONG,
    effect: PositionEffect = PositionEffect.OPEN,
    contracts: str = "10",
    leverage: str | None = "2",
    **overrides,
) -> FuturesOrderRequest:
    values = dict(
        agent_id="agent-1",
        symbol=SYMBOL,
        side=side,
        effect=effect,
        contracts=D(contracts),
        idempotency_key=f"key-{side.value}-{effect.value}-{contracts}",
        decision_id="decision-1",
        leverage=D(leverage) if leverage is not None else None,
    )
    values.update(overrides)
    return FuturesOrderRequest(**values)


ZERO = D("0")


def plan(req, acct=None, pos=None, inp=None, params=PARAMS, other=ZERO):
    return build_execution_plan(
        request=req,
        account=acct or account(),
        position=pos,
        inputs=inp or inputs(),
        params=params,
        now=NOW,
        unrealized_pnl_usd_other=other,
    )


def code_of(fn) -> str:
    with pytest.raises(FuturesExecutionError) as excinfo:
        fn()
    return excinfo.value.code


def entries(p, entry_type):
    return [entry for entry in p.ledger if entry.entry_type is entry_type]


# OPEN / INCREASE ------------------------------------------------------------


def test_open_long_walks_asks_with_slippage_rounded_up():
    p = plan(request())
    assert p.order_side is OrderSide.BUY and not p.reduce_only
    assert [(s.contracts, s.price_native, s.reference_price_native) for s in p.fills] == [
        (D("5"), D("60030.2"), D("60000.1")),   # 60030.10005 -> up
        (D("5"), D("60030.6"), D("60000.5")),   # 60030.50025 -> up
    ]
    assert all(s.liquidity_role is LiquidityRole.TAKER for s in p.fills)
    assert p.filled_contracts == D("10") and p.order_status == "filled"
    # notional 3001.51 + 3001.53 = 6003.04 at 2x -> 3001.52 margin
    reserve = entries(p, LedgerEntryType.MARGIN_RESERVE)
    assert [e.amount_usd for e in reserve] == [D("3001.52")]
    fees = entries(p, LedgerEntryType.TRADING_FEE)
    assert [e.amount_usd for e in fees] == [D("-1.500755"), D("-1.500765")]
    assert p.fills[0].fee_usd == D("1.500755")
    assert p.cash_delta_usd == D("-3.00152")
    assert p.reserved_margin_delta_usd == D("3001.52")
    assert p.insolvency_deficit_delta_usd == 0
    after = p.position_after
    assert after.side is PositionSide.LONG and after.contracts == D("10")
    assert after.base_quantity == D("0.10")
    assert after.average_entry_price_native == D("60030.4")
    assert after.initial_margin_usd == D("3001.52")
    # maintenance: 0.1 * mark 60000 * 0.004
    assert after.maintenance_margin_usd == D("24.0")
    expected_liq = (D("0.1") * D("60030.4") - D("3001.52")) / (D("0.1") * D("0.996"))
    assert after.liquidation_price_native == expected_liq.quantize(D("0.000000000001"))
    assert entries(p, LedgerEntryType.REALIZED_PNL) == []


def test_open_short_walks_bids_rounded_down():
    p = plan(request(PositionSide.SHORT))
    assert p.order_side is OrderSide.SELL
    assert [s.price_native for s in p.fills] == [D("59969.9"), D("59969.5")]
    assert p.position_after.side is PositionSide.SHORT
    assert p.position_after.average_entry_price_native == D("59969.7")
    liq = p.position_after.liquidation_price_native
    assert liq is not None and liq > D("59969.7")


def test_increase_long_weighted_average_and_keeps_leverage():
    pos = position(contracts="10", avg="60000", leverage="2")
    p = plan(
        request(effect=PositionEffect.INCREASE, contracts="5", leverage=None),
        acct=account(reserved=str(pos.initial_margin_usd)), pos=pos,
    )
    assert [s.price_native for s in p.fills] == [D("60030.2")]
    expected = ((D("10") * D("60000") + D("5") * D("60030.2")) / D("15")).quantize(
        D("0.000000000001")
    )
    assert p.position_after.average_entry_price_native == expected
    assert p.position_after.contracts == D("15")
    assert p.position_after.leverage == D("2")
    assert p.position_after.initial_margin_usd == D("3000") + D("1500.755")
    assert code_of(lambda: plan(
        request(effect=PositionEffect.INCREASE, contracts="5", leverage="3"),
        pos=pos,
    )) == RejectCode.INVALID_INTENT


# REDUCE / CLOSE and PnL ------------------------------------------------------


def test_reduce_long_with_profit_releases_proportional_margin():
    pos = position(contracts="10", avg="50000", leverage="2")  # margin 2500
    p = plan(
        request(effect=PositionEffect.REDUCE, contracts="4", leverage=None),
        acct=account(reserved="2500"), pos=pos,
    )
    assert p.reduce_only and p.order_side is OrderSide.SELL
    assert [s.price_native for s in p.fills] == [D("59969.9")]
    pnl = entries(p, LedgerEntryType.REALIZED_PNL)
    assert [e.amount_usd for e in pnl] == [D("398.796")]  # 0.04*(59969.9-50000)
    release = entries(p, LedgerEntryType.MARGIN_RELEASE)
    assert [e.amount_usd for e in release] == [D("-1000")]
    after = p.position_after
    assert after.contracts == D("6") and after.initial_margin_usd == D("1500")
    assert after.average_entry_price_native == D("50000")  # unchanged by reduce


def test_close_long_at_loss_releases_only_own_margin():
    pos = position(contracts="10", avg="70000", leverage="2")  # margin 3500
    # Another position holds 2000 of reserved margin.
    p = plan(
        request(effect=PositionEffect.CLOSE, contracts="10", leverage=None),
        acct=account(cash="20000", reserved="5500"), pos=pos,
    )
    # bids: 5 @ 59969.9, 5 @ 59969.5
    pnl = [e.amount_usd for e in entries(p, LedgerEntryType.REALIZED_PNL)]
    assert pnl == [D("-501.505"), D("-501.525")]
    assert p.reserved_margin_delta_usd == D("-3500")
    assert p.position_after.contracts == 0 and p.position_after.side is None
    assert p.position_after.initial_margin_usd == 0
    assert p.insolvency_deficit_delta_usd == 0


def test_short_pnl_rising_and_falling():
    pos_win = position(PositionSide.SHORT, contracts="5", avg="70000")
    win = plan(
        request(PositionSide.SHORT, PositionEffect.CLOSE, "5", None),
        acct=account(reserved=str(pos_win.initial_margin_usd)), pos=pos_win,
    )
    assert win.order_side is OrderSide.BUY
    assert win.fills[0].price_native == D("60030.2")
    assert win.fills[0].realized_pnl_usd == D("498.49")  # 0.05*(70000-60030.2)
    pos_loss = position(PositionSide.SHORT, contracts="5", avg="50000")
    loss = plan(
        request(PositionSide.SHORT, PositionEffect.CLOSE, "5", None),
        acct=account(reserved=str(pos_loss.initial_margin_usd)), pos=pos_loss,
    )
    assert loss.fills[0].realized_pnl_usd == D("-501.51")


def test_pnl_formulas_long_short():
    q = D("0.1")
    assert pnl_for(PositionSide.LONG, q, D("60000"), D("61000")) == D("100")
    assert pnl_for(PositionSide.LONG, q, D("60000"), D("59000")) == D("-100")
    assert pnl_for(PositionSide.SHORT, q, D("60000"), D("59000")) == D("100")
    assert pnl_for(PositionSide.SHORT, q, D("60000"), D("61000")) == D("-100")
    assert weighted_average_entry(D("2"), D("100"), [(D("2"), D("200"))]) == D("150")


def test_partial_close_and_partial_fill_from_book_depth():
    p = plan(request(contracts="40"))  # asks only hold 35
    assert p.filled_contracts == D("35") and p.requested_contracts == D("40")
    assert p.order_status == "partially_filled"
    assert len(p.fills) == 3
    notional = sum(s.base_quantity * s.price_native for s in p.fills)
    assert entries(p, LedgerEntryType.MARGIN_RESERVE)[0].amount_usd == (
        notional / 2
    ).quantize(D("0.00000001"))
    assert p.position_after.contracts == D("35")

    pos = position(contracts="40", avg="60000")  # margin 12000
    close = plan(
        request(effect=PositionEffect.CLOSE, contracts="40", leverage=None),
        acct=account(reserved="12000"), pos=pos,
    )
    assert close.filled_contracts == D("35")
    assert close.position_after.contracts == D("5")
    assert close.reserved_margin_delta_usd == D("-10500")  # 35/40 of 12000
    assert close.position_after.initial_margin_usd == D("1500")


def test_lot_floor_on_partial_slice():
    inp = inputs(order_book=book(asks=[("60000.1", "2.5"), ("60000.5", "0.5")]))
    p = plan(request(contracts="5"), inp=inp)
    assert [s.contracts for s in p.fills] == [D("2")]


# Intent and sizing -----------------------------------------------------------


def test_forbidden_reversals_and_sizes():
    pos = position(contracts="10")
    acct = account(reserved=str(pos.initial_margin_usd))
    cases = [
        request(PositionSide.SHORT, PositionEffect.OPEN, "1"),
        request(PositionSide.LONG, PositionEffect.OPEN, "1"),
        request(PositionSide.SHORT, PositionEffect.INCREASE, "1", None),
        request(PositionSide.SHORT, PositionEffect.REDUCE, "1", None),
        request(PositionSide.LONG, PositionEffect.REDUCE, "11", None),
        request(PositionSide.LONG, PositionEffect.CLOSE, "5", None),
    ]
    for req in cases:
        assert code_of(
            lambda req=req: plan(req, acct=acct, pos=pos)
        ) == RejectCode.INVALID_INTENT
    assert code_of(lambda: plan(request(effect=PositionEffect.REDUCE, leverage=None))) == (
        RejectCode.INVALID_INTENT
    )
    assert code_of(lambda: plan(request(contracts="1.5"))) == RejectCode.LOT_SIZE
    assert code_of(lambda: plan(request(contracts="0"))) == RejectCode.INVALID_INTENT
    big_min = inputs(instrument=spec(min_size=D("2")))
    assert code_of(lambda: plan(request(contracts="1"), inp=big_min)) == (
        RejectCode.BELOW_MIN_SIZE
    )
    # A reduce below minSz is allowed (any lot multiple).
    assert validate_contracts(
        spec(min_size=D("2")), D("1"), PositionEffect.REDUCE, D("10"),
        side=PositionSide.LONG, position_side=PositionSide.LONG,
    ) == D("9")
    with pytest.raises(FuturesExecutionError) as excinfo:
        validate_contracts(
            spec(), D("5"), PositionEffect.CLOSE, D("10"),
            side=PositionSide.LONG, position_side=PositionSide.LONG,
        )
    assert "close_must_be_full" in str(excinfo.value)


# Leverage and margin ---------------------------------------------------------


def test_leverage_cap_three():
    assert plan(request(leverage="3")).position_after.leverage == D("3")
    assert code_of(lambda: plan(request(leverage="4"))) == RejectCode.LEVERAGE_ABOVE_CAP
    assert code_of(lambda: plan(request(leverage="0.5"))) == RejectCode.INVALID_INTENT
    assert code_of(lambda: plan(request(leverage=None))) == RejectCode.INVALID_INTENT
    low_tier = inputs(tiers=(PositionTier(1, D("0"), D("100"), D("0.004"), None, D("2")),))
    assert code_of(lambda: plan(request(leverage="3"), inp=low_tier)) == (
        RejectCode.LEVERAGE_ABOVE_CAP
    )
    s = spec(max_leverage=D("100"))
    assert effective_leverage_cap(None, s, TIERS, D("10")) == D("3")
    assert effective_leverage_cap(D("2"), s, TIERS, D("10")) == D("2")
    assert effective_leverage_cap(None, spec(max_leverage=D("1.5")), (), D("10")) == D("1.5")


def test_insufficient_margin_and_unrealized_losses():
    # required = 3001.52 margin + 3.00152 fees = 3004.52152
    assert code_of(lambda: plan(request(), acct=account(cash="3004"))) == (
        RejectCode.INSUFFICIENT_MARGIN
    )
    assert plan(request(), acct=account(cash="3100")).filled_contracts == D("10")
    assert code_of(
        lambda: plan(request(), acct=account(cash="3100"), other=D("-200"))
    ) == RejectCode.INSUFFICIENT_MARGIN
    # Unrealized gains are never usable.
    assert code_of(
        lambda: plan(request(), acct=account(cash="3004"), other=D("500"))
    ) == RejectCode.INSUFFICIENT_MARGIN
    # Reserved margin of other positions is not free.
    assert code_of(
        lambda: plan(request(), acct=account(cash="5000", reserved="2000"))
    ) == RejectCode.INSUFFICIENT_MARGIN


# Fees and funding ------------------------------------------------------------


def test_fee_math_maker_taker_and_rebate():
    rebate = FeeSchedule(maker_rate=D("-0.0001"), taker_rate=D("0.0005"), source="t")
    assert fee_rate_for(rebate, LiquidityRole.MAKER) == D("-0.0001")
    assert fee_rate_for(rebate, LiquidityRole.TAKER) == D("0.0005")
    assert fee_amount(D("10000"), D("0.0005")) == D("5")
    assert fee_amount(D("10000"), D("-0.0001")) == D("-1")  # rebate
    settings = SimpleNamespace(
        paper_futures_maker_fee_rate=D("0.0002"), paper_futures_taker_fee_rate=D("0.0005"),
    )
    assert fees_from_settings(settings).taker_rate == D("0.0005")
    assert fees_from_settings(SimpleNamespace(paper_futures_maker_fee_rate=D("0"))) is None


def test_funding_sign_long_short():
    def pay(side, rate):
        return funding_payment(
            side=side, base_quantity=D("0.1"), mark_price_native=D("60000"),
            funding_rate=D(rate), price_currency="USD", settle_currency="USD",
            fx_map={}, now=NOW, params=PARAMS,
        )[1]

    assert pay(PositionSide.LONG, "0.0001") == D("-0.6")
    assert pay(PositionSide.SHORT, "0.0001") == D("0.6")
    assert pay(PositionSide.LONG, "-0.0001") == D("0.6")
    assert pay(PositionSide.SHORT, "-0.0001") == D("-0.6")


def test_funding_usdc_settle_needs_fx():
    quote = USDCUSDQuote(bid=D("0.999"), ask=D("1.001"), observed_at=NOW - timedelta(seconds=2))
    fx = fx_quotes_from_usdc_usd(quote)
    settle, usd, record = funding_payment(
        side=PositionSide.LONG, base_quantity=D("0.1"), mark_price_native=D("60000"),
        funding_rate=D("0.0001"), price_currency="USD", settle_currency="USDC",
        fx_map=fx, now=NOW, params=PARAMS,
    )
    assert settle < D("-0.6") and usd < D("-0.6")  # a payment converts at the ask
    assert record["settle_to_usd"]["source"] == "kraken_public_USDCUSD"
    assert code_of(lambda: funding_payment(
        side=PositionSide.LONG, base_quantity=D("0.1"), mark_price_native=D("60000"),
        funding_rate=D("0.0001"), price_currency="USD", settle_currency="USDC",
        fx_map={}, now=NOW, params=PARAMS,
    )) == RejectCode.FX_MISSING


# Liquidation -----------------------------------------------------------------


def test_liquidation_price_long_short():
    long_p = liquidation_price(PositionSide.LONG, D("0.1"), D("60000"), D("2000"), D("0.004"))
    short_p = liquidation_price(PositionSide.SHORT, D("0.1"), D("60000"), D("2000"), D("0.004"))
    assert long_p == ((D("6000") - D("2000")) / (D("0.1") * D("0.996"))).quantize(
        D("0.000000000001")
    )
    assert short_p == ((D("2000") + D("6000")) / (D("0.1") * D("1.004"))).quantize(
        D("0.000000000001")
    )
    assert liquidation_price(PositionSide.LONG, D("0.1"), D("60000"), D("7000"), D("0.004")) is None


def test_health_and_liquidation_condition_long_short():
    long_pos = position(contracts="10", avg="60000", leverage="3")  # margin 2000
    healthy = position_health(long_pos, inputs(), PARAMS, NOW)
    assert healthy["status"] == "healthy" and not healthy["liquidatable"]
    assert healthy["equity_usd"] == D("2000")
    crashed = inputs(market=market(mark="40100", bid="40099.9", ask="40100.1"))
    h = position_health(long_pos, crashed, PARAMS, NOW)
    assert h["status"] == "liquidatable"
    assert plan_liquidation(position=long_pos, inputs=crashed, params=PARAMS, now=NOW) == (
        "full", D("10"),
    )
    assert plan_liquidation(position=long_pos, inputs=inputs(), params=PARAMS, now=NOW) is None

    short_pos = position(PositionSide.SHORT, contracts="10", avg="60000", leverage="3")
    spiked = inputs(market=market(mark="79700", bid="79699.9", ask="79700.1"))
    assert position_health(short_pos, spiked, PARAMS, NOW)["liquidatable"]
    assert position_health(short_pos, inputs(), PARAMS, NOW)["status"] == "healthy"


def test_partial_vs_full_liquidation_across_tiers():
    # 150 contracts (tier 2, mmr 1%); equity 750 at mark 60000.
    partial_pos = position(contracts="150", avg="89250", leverage="3")  # margin 44625
    assert position_health(partial_pos, inputs(), PARAMS, NOW)["liquidatable"]
    assert plan_liquidation(position=partial_pos, inputs=inputs(), params=PARAMS, now=NOW) == (
        "partial", D("50"),
    )
    full_pos = position(contracts="150", avg="89800", leverage="3")  # equity 200
    assert plan_liquidation(position=full_pos, inputs=inputs(), params=PARAMS, now=NOW) == (
        "full", D("150"),
    )


def test_liquidation_unknown_health_raises():
    pos = position(contracts="10", leverage="3")
    assert position_health(pos, inputs(tiers=()), PARAMS, NOW)["status"] == "unknown"
    assert code_of(lambda: plan_liquidation(
        position=pos, inputs=inputs(tiers=()), params=PARAMS, now=NOW,
    )) == RejectCode.TIERS_MISSING
    assert code_of(lambda: plan_liquidation(
        position=pos, inputs=inputs(market=None), params=PARAMS, now=NOW,
    )) == RejectCode.MARKET_MISSING


def test_liquidation_order_fee_and_insolvency_deficit():
    # Gap loss: bids collapsed to 20000. Position margin 3000, other margin 2000.
    pos = position(contracts="10", avg="60000", leverage="2")
    gap = inputs(order_book=book(bids=[("20000", "50")]))
    params = replace(PARAMS, liquidation_fee_rate=D("0.001"))
    p = plan(
        request(effect=PositionEffect.CLOSE, contracts="10", leverage=None,
                origin=OrderOrigin.LIQUIDATION, decision_id=None),
        acct=account(cash="5000", reserved="5000"), pos=pos, inp=gap, params=params,
    )
    assert p.fills[0].price_native == D("19990")
    assert entries(p, LedgerEntryType.REALIZED_PNL)[0].amount_usd == D("-4001")
    assert entries(p, LedgerEntryType.TRADING_FEE)[0].amount_usd == D("-0.9995")
    assert entries(p, LedgerEntryType.LIQUIDATION_FEE)[0].amount_usd == D("-1.999")
    # cash 5000 - 4003.9985 = 996.0015 < other margin 2000 -> deficit 1003.9985
    assert p.insolvency_deficit_delta_usd == D("1003.9985")
    assert entries(p, LedgerEntryType.INSOLVENCY_DEFICIT)[0].amount_usd == D("1003.9985")
    assert p.reserved_margin_delta_usd == D("-3000")
    assert p.cash_delta_usd == D("-4003.9985")
    new_cash = D("5000") + p.cash_delta_usd + p.insolvency_deficit_delta_usd
    assert new_cash == D("2000") == D("5000") + p.reserved_margin_delta_usd


def test_liquidation_origin_cannot_add():
    assert code_of(lambda: plan(request(origin=OrderOrigin.LIQUIDATION))) == (
        RejectCode.INVALID_INTENT
    )


# Market data, metadata, fees, funding model ----------------------------------


def test_adds_fail_closed_on_missing_or_stale_inputs():
    assert code_of(lambda: plan(request(), inp=inputs(market=None))) == RejectCode.MARKET_MISSING
    assert code_of(lambda: plan(request(), inp=inputs(market=market(mark_age=60)))) == (
        RejectCode.MARKET_STALE
    )
    assert code_of(lambda: plan(request(), inp=inputs(market=market(bid=None)))) == (
        RejectCode.MARKET_MISSING
    )
    assert code_of(lambda: plan(request(), inp=inputs(order_book=book(age=60)))) == (
        RejectCode.MARKET_STALE
    )
    assert code_of(lambda: plan(request(), inp=inputs(instrument=None))) == (
        RejectCode.METADATA_MISSING
    )
    assert code_of(lambda: plan(request(), inp=inputs(tiers=()))) == RejectCode.TIERS_MISSING
    assert code_of(lambda: plan(request(), inp=inputs(fees=None))) == RejectCode.FEES_UNVERIFIED
    assert code_of(lambda: plan(
        request(), inp=inputs(funding_model=FundingModel.UNKNOWN),
    )) == RejectCode.FUNDING_UNKNOWN
    assert code_of(lambda: plan(
        request(), inp=inputs(contract_blockers=("settle_currency_not_verified",)),
    )) == RejectCode.CONTRACT_BLOCKED


def test_reduces_survive_unknown_funding_blockers_and_missing_tiers_but_need_fees():
    pos = position(contracts="10")
    acct = account(reserved=str(pos.initial_margin_usd))
    reduce = request(effect=PositionEffect.REDUCE, contracts="4", leverage=None)
    relaxed = inputs(
        funding_model=FundingModel.UNKNOWN,
        contract_blockers=("instrument_near_expiry",),
        tiers=(),
    )
    p = plan(reduce, acct=acct, pos=pos, inp=relaxed)
    assert p.position_after.contracts == D("6")
    assert p.position_after.liquidation_price_native is None  # tiers unknown
    assert p.market_snapshot["tier"] == {"estimate": "scaled_previous_maintenance"}
    # Choice: a reduce also needs verified fees (never an invented fee).
    assert code_of(lambda: plan(reduce, acct=acct, pos=pos, inp=inputs(fees=None))) == (
        RejectCode.FEES_UNVERIFIED
    )


def test_top_of_book_fill_only_for_reducing():
    # P4 (owner's decision 2026-10-24): an add needs real book depth, even
    # with the top-of-book fallback allowed.
    assert code_of(lambda: plan(request(), inp=inputs(order_book=None))) == (
        RejectCode.NO_LIQUIDITY
    )
    # A reduce without a book still fills at the fresh top of book.
    pos = position(contracts="10")
    acct = account(reserved=str(pos.initial_margin_usd))
    close = request(effect=PositionEffect.CLOSE, contracts="10", leverage=None)
    p = plan(close, acct=acct, pos=pos, inp=inputs(order_book=None))
    assert len(p.fills) == 1
    assert p.market_snapshot["fill_source"] == "top_of_book"
    no_tob = replace(PARAMS, allow_top_of_book_fill=False)
    p = plan(close, acct=acct, pos=pos, inp=inputs(order_book=None), params=no_tob)
    assert p.market_snapshot["fill_source"] == "mark_fallback"


def test_reduce_fallback_at_mark():
    pos = position(contracts="10")
    acct = account(reserved=str(pos.initial_margin_usd))
    close = request(effect=PositionEffect.CLOSE, contracts="10", leverage=None)
    stale = inputs(order_book=book(age=60), market=market(mark_age=60, quote_age=60))
    p = plan(close, acct=acct, pos=pos, inp=stale)
    assert p.market_snapshot["fill_source"] == "mark_fallback"
    assert p.fills[0].reference_price_native == D("60000")
    assert p.fills[0].price_native == D("59850.0")  # mark - 25 bps, rounded down
    too_old = inputs(order_book=None, market=market(mark_age=200, quote_age=200))
    assert code_of(lambda: plan(close, acct=acct, pos=pos, inp=too_old)) == (
        RejectCode.REDUCE_PRICE_UNAVAILABLE
    )
    assert code_of(lambda: plan(close, acct=acct, pos=pos, inp=inputs(
        order_book=None, market=None,
    ))) == RejectCode.REDUCE_PRICE_UNAVAILABLE


def test_limit_ioc_marketability_and_cap():
    assert code_of(lambda: plan(request(
        order_type=OrderType.LIMIT_IOC, limit_price_native=D("59999.0"),
    ))) == RejectCode.LIMIT_NOT_MARKETABLE
    p = plan(request(
        contracts="30", order_type=OrderType.LIMIT_IOC, limit_price_native=D("60000.5"),
    ))
    assert p.filled_contracts == D("15")
    assert all(s.price_native <= D("60000.5") for s in p.fills)
    assert code_of(lambda: plan(request(
        order_type=OrderType.LIMIT_IOC, limit_price_native=D("60000.55"),
    ))) == RejectCode.INVALID_INTENT


def test_simulate_fills_direct_no_liquidity():
    with pytest.raises(FuturesExecutionError) as excinfo:
        simulate_fills(
            spec=spec(), inputs=inputs(order_book=book(asks=[("60000.1", "0.5")])),
            order_side=OrderSide.BUY, contracts=D("5"), order_type=OrderType.MARKET,
            limit_price=None, reduces=False, params=PARAMS, now=NOW,
        )
    assert excinfo.value.code == RejectCode.NO_LIQUIDITY


# Currencies ------------------------------------------------------------------


def _usdc_fx(age: int = 2):
    return fx_quotes_from_usdc_usd(
        USDCUSDQuote(bid=D("0.999"), ask=D("1.001"), observed_at=NOW - timedelta(seconds=age))
    )


def test_fx_identity_only_for_same_code_and_sign_aware():
    assert identity_fx("usd", NOW).bid == 1
    assert convert_amount(D("5"), "USD", "USD", {}, now=NOW, max_age_seconds=D("30"))[0] == 5
    assert code_of(lambda: convert_amount(
        D("5"), "USDC", "USD", {}, now=NOW, max_age_seconds=D("30"),
    )) == RejectCode.FX_MISSING
    fx = _usdc_fx()
    def conv(amount, src, dst, fx_map):
        return convert_amount(D(amount), src, dst, fx_map, now=NOW, max_age_seconds=D("30"))

    assert conv("100", "USDC", "USD", fx)[0] == D("99.9")
    assert conv("-100", "USDC", "USD", fx)[0] == D("-100.1")
    only_direct = {("USDC", "USD"): fx[("USDC", "USD")]}
    gain, record = convert_amount(
        D("100"), "USD", "USDC", only_direct, now=NOW, max_age_seconds=D("30"),
    )
    assert gain == D("100") / D("1.001") and record["direction"] == "reverse"
    loss, _ = conv("-100", "USD", "USDC", only_direct)
    assert loss == D("-100") / D("0.999")
    mid, _ = convert_price(D("100"), "USDC", "USD", fx, now=NOW, max_age_seconds=D("30"))
    assert mid == D("100")
    stale = _usdc_fx(age=60)
    assert code_of(lambda: convert_amount(
        D("1"), "USDC", "USD", stale, now=NOW, max_age_seconds=D("30"),
    )) == RejectCode.FX_STALE
    # A mislabelled "identity" quote for USD/USDC is refused.
    bogus = {("USDC", "USD"): FxQuote("USD", "USD", D("1"), D("1"), NOW, "identity")}
    assert code_of(lambda: convert_amount(
        D("1"), "USDC", "USD", bogus, now=NOW, max_age_seconds=D("30"),
    )) == RejectCode.FX_MISSING


def test_usdc_settled_open_requires_fresh_fx():
    usdc = spec(settle_currency="USDC")
    assert code_of(lambda: plan(request(), inp=inputs(instrument=usdc))) == RejectCode.FX_MISSING
    assert code_of(lambda: plan(request(), inp=inputs(instrument=usdc, fx=_usdc_fx(60)))) == (
        RejectCode.FX_STALE
    )
    p = plan(request(), inp=inputs(instrument=usdc, fx=_usdc_fx()))
    assert p.settle_currency == "USDC"
    reserve = entries(p, LedgerEntryType.MARGIN_RESERVE)[0]
    # cost: USD->USDC at 1/0.999, then USDC->USD at 1.001 -> more than 3001.52
    expected = (D("3001.52") / D("0.999") * D("1.001")).quantize(
        D("0.00000001"), rounding="ROUND_CEILING",
    )
    assert reserve.amount_usd == expected and reserve.currency == "USDC"
    assert reserve.fx["settle_to_usd"]["base"] == "USDC"


def test_usdc_settled_reduce_accepts_older_fx_within_fallback():
    usdc = spec(settle_currency="USDC")
    pos = position(contracts="10", instrument=usdc, settle="USDC")
    acct = account(reserved=str(pos.initial_margin_usd))
    close = request(effect=PositionEffect.CLOSE, contracts="10", leverage=None)
    p = plan(close, acct=acct, pos=pos, inp=inputs(instrument=usdc, fx=_usdc_fx(60)))
    assert p.position_after.contracts == 0
    assert code_of(lambda: plan(
        close, acct=acct, pos=pos, inp=inputs(instrument=usdc, fx=_usdc_fx(200)),
    )) == RejectCode.FX_STALE


# Idempotency and params --------------------------------------------------------


def test_event_keys_deterministic_and_unique():
    first = plan(request(contracts="20"))
    second = plan(request(contracts="20"))
    assert first == second
    keys = [entry.event_key for entry in first.ledger]
    assert keys == [entry.event_key for entry in second.ledger]
    assert len(keys) == len(set(keys))
    assert all(key.startswith("paper-futures:key-LONG-OPEN-20:") for key in keys)


def test_params_from_settings_defaults_and_values():
    defaults = FuturesExecutionParams.from_settings(SimpleNamespace())
    assert defaults == FuturesExecutionParams()
    configured = FuturesExecutionParams.from_settings(SimpleNamespace(
        paper_futures_slippage_bps=D("7"),
        paper_futures_allow_top_of_book_fill=False,
        okx_futures_max_market_age_seconds=D("15"),
        okx_futures_verified_settle_currency_set=frozenset({"usdc"}),
    ))
    assert configured.slippage_bps == D("7")
    assert configured.allow_top_of_book_fill is False
    assert configured.max_market_age_seconds == D("15")
    assert configured.verified_settle_currencies == frozenset({"USDC"})
