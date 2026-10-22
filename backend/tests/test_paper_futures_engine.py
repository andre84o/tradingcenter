"""Futures PAPER engine (phase C): pure Decimal math on verified terms.

Fixtures are the contract terms verified from the VPS on 2026-10-22
(docs/okx-futures-long-short.md, "Verified contract terms").
"""
from dataclasses import replace
from datetime import datetime, timedelta, timezone
from decimal import Decimal
from uuid import UUID

import pytest

from app.domain.futures_paper import (
    BookLevel,
    FuturesAccountState,
    FuturesExecutionError,
    FuturesOrderRequest,
    FuturesQuote,
    FxQuote,
)
from app.domain.trading import OrderSide, PositionEffect, PositionSide
from app.services.market_data.okx_futures import (
    FundingObservation,
    FundingStatus,
    PositionTier,
    parse_instrument,
)
from app.services.paper_futures import (
    base_quantity,
    build_contract_terms,
    due_funding_times,
    estimated_liquidation_price,
    fee_settle_for,
    funding_payment,
    fx_debit_to_usd,
    fx_to_usd,
    maintenance_margin_usd,
    margin_health,
    simulate_book_fill,
    simulate_futures_order,
    simulate_liquidation,
    tier_for,
    validate_contracts,
)

D = Decimal
NOW = datetime(2026, 10, 22, 12, 0, tzinfo=timezone.utc)
AGENT = UUID("00000000-0000-0000-0000-000000000001")
OTHER = UUID("00000000-0000-0000-0000-000000000002")
BTC = "BTC/USD:XPERP"
ETH = "ETH/USD:XPERP"
BTC_ID = "BTC-USD_UM_XPERP-310404"
ETH_ID = "ETH-USD_UM_XPERP-310404"
FX_AGE = D("15")
Q_AGE = D("10")

TRADE_FEE_ROW = {
    "category": "1", "delivery": "0.0003", "instType": "FUTURES", "level": "Lv1",
    "maker": "", "taker": "",
    "feeGroup": [{"groupId": "7", "maker": "-0.0002", "taker": "-0.0005"}],
}
PUBLIC_BTC = {
    "instType": "FUTURES", "instId": BTC_ID, "instFamily": "BTC-USD_UM_XPERP",
    "ruleType": "xperp", "state": "live", "ctType": "linear", "ctVal": "0.0001",
    "ctValCcy": "BTC", "ctMult": "1", "settleCcy": "USD", "tickSz": "0.1",
    "lotSz": "1", "minSz": "1", "lever": "50", "expTime": "1933056000000",
}
ACCOUNT_BTC = {**PUBLIC_BTC, "settleCcy": "USDC", "groupId": "7"}
PUBLIC_ETH = {
    **PUBLIC_BTC, "instId": ETH_ID, "instFamily": "ETH-USD_UM_XPERP",
    "ctVal": "0.001", "ctValCcy": "ETH", "tickSz": "0.01",
}
ACCOUNT_ETH = {**PUBLIC_ETH, "settleCcy": "USDC", "groupId": "7"}
BTC_TIERS = [PositionTier(1, D("0"), D("45000"), D("0.0065"), D("0.02"), D("50"))]
ETH_TIERS = [PositionTier(1, D("0"), D("125000"), D("0.0065"), D("0.02"), D("50"))]
FUNDING = FundingObservation(FundingStatus.RATE_PUBLISHED, rate=D("0.0001"))


def terms_for(symbol=BTC, *, public=PUBLIC_BTC, account=ACCOUNT_BTC, tiers=BTC_TIERS, **kwargs):
    options = {
        "operator_funding_model": "periodic",
        "verified_settle_currencies": frozenset({"USDC"}),
        "now": NOW,
    }
    options.update(kwargs)
    return build_contract_terms(
        parse_instrument(symbol, public),
        parse_instrument(symbol, account) if account is not None else None,
        tiers,
        [TRADE_FEE_ROW],
        options.pop("funding", FUNDING),
        **options,
    )


BTC_TERMS = terms_for()
ETH_TERMS = terms_for(ETH, public=PUBLIC_ETH, account=ACCOUNT_ETH, tiers=ETH_TIERS)
USDC_FX = FxQuote("USDC", D("0.9998"), D("1.0002"), NOW - timedelta(seconds=2), "kraken_public_USDCUSD")
USD_IDENTITY = FxQuote("USD", D("1"), D("1"), NOW, "identity")


def book(prices, size=D("1000")):
    return tuple(BookLevel(D(str(price)), D(str(size))) for price in prices)


def quote(
    *,
    mark=D("65000"),
    bid=D("64999.5"),
    ask=D("65000.0"),
    bids=None,
    asks=None,
    at=NOW - timedelta(seconds=2),
    mark_at=None,
    instrument_id=BTC_ID,
):
    return FuturesQuote(
        instrument_id=instrument_id,
        bid=bid,
        ask=ask,
        quote_observed_at=at,
        mark=mark,
        mark_observed_at=mark_at or at,
        bids=bids if bids is not None else book([bid, bid - D("0.5"), bid - D("1")]),
        asks=asks if asks is not None else book([ask, ask + D("0.5"), ask + D("1")]),
        book_observed_at=at,
    )


def account(cash=D("1000"), reserved=D("0"), deficit=D("0")):
    return FuturesAccountState(AGENT, cash, reserved, deficit)


def request(side, effect, contracts, leverage=D("2"), symbol=BTC, **kwargs):
    kwargs.setdefault("max_book_participation", D("1"))
    return FuturesOrderRequest(AGENT, symbol, side, effect, D(str(contracts)), leverage, **kwargs)


def run(position, acct, req, q=None, terms=BTC_TERMS, fx=USDC_FX, now=NOW):
    return simulate_futures_order(
        position, acct, req, terms, q or quote(), fx,
        now=now, fx_max_age_seconds=FX_AGE, quote_max_age_seconds=Q_AGE,
    )


def open_long(contracts=10, leverage=D("2"), acct=None, q=None):
    return run(None, acct or account(), request(PositionSide.LONG, PositionEffect.OPEN, contracts, leverage), q)


def open_short(contracts=10, leverage=D("2"), acct=None, q=None):
    return run(None, acct or account(), request(PositionSide.SHORT, PositionEffect.OPEN, contracts, leverage), q)


def code_of(excinfo):
    return excinfo.value.code


# Contract terms -------------------------------------------------------------


def test_verified_terms_use_account_view_for_settlement_and_fees():
    assert BTC_TERMS.settle_currency == "USDC"
    assert BTC_TERMS.price_currency == "USD"
    assert BTC_TERMS.contract_value == D("0.0001")
    assert BTC_TERMS.tick_size == D("0.1")
    assert BTC_TERMS.maker_fee_bps == D("2")
    assert BTC_TERMS.taker_fee_bps == D("5")
    assert BTC_TERMS.funding_model == "periodic"
    assert BTC_TERMS.fee_group_id == "7"
    assert BTC_TERMS.max_leverage == D("50")
    assert BTC_TERMS.tiers[0].max_contracts == D("45000")
    assert len(BTC_TERMS.metadata_fingerprint) == 64
    assert ETH_TERMS.contract_value == D("0.001")
    assert ETH_TERMS.tiers[0].max_contracts == D("125000")


@pytest.mark.parametrize(
    ("kwargs", "code"),
    [
        ({"account": None}, "account_instrument_view_missing"),
        ({"operator_funding_model": "unverified"}, "funding_model_unknown"),
        ({"funding": FundingObservation(FundingStatus.NO_RATE_PUBLISHED)}, "funding_model_unknown"),
        ({"verified_settle_currencies": frozenset()}, "settle_currency_not_verified"),
        ({"tiers": []}, "position_tiers_missing"),
        ({"account": {**ACCOUNT_BTC, "groupId": "9"}}, "fee_group_not_found"),
        ({"account": {**ACCOUNT_BTC, "ctType": "inverse"}}, "contract_terms_disagree:contract_type"),
        ({"now": datetime(2031, 3, 20, tzinfo=timezone.utc)}, "instrument_near_expiry"),
    ],
)
def test_missing_or_unverified_metadata_blocks_terms(kwargs, code):
    with pytest.raises(FuturesExecutionError) as excinfo:
        terms_for(**kwargs)
    assert code_of(excinfo) == code


def test_terms_list_every_blocker_in_message():
    with pytest.raises(FuturesExecutionError) as excinfo:
        terms_for(operator_funding_model="unverified", verified_settle_currencies=frozenset())
    assert "settle_currency_not_verified" in str(excinfo.value)
    assert "funding_model_unknown" in str(excinfo.value)


def test_reduce_only_terms_tolerate_expiry_and_unknown_funding_only():
    terms = terms_for(
        now=datetime(2031, 3, 20, tzinfo=timezone.utc),
        operator_funding_model="unverified",
        reduce_only=True,
    )
    assert terms.funding_model == "unknown"
    with pytest.raises(FuturesExecutionError) as excinfo:
        terms_for(verified_settle_currencies=frozenset(), reduce_only=True)
    assert code_of(excinfo) == "settle_currency_not_verified"


def test_tier_gap_is_a_blocker_and_boundaries_use_the_stricter_tier():
    gap = BTC_TIERS + [PositionTier(2, D("45010"), D("90000"), D("0.01"), D("0.03"), D("30"))]
    with pytest.raises(FuturesExecutionError) as excinfo:
        terms_for(tiers=gap)
    assert code_of(excinfo) == "position_tiers_gap"
    shared = BTC_TIERS + [PositionTier(2, D("45000"), D("90000"), D("0.01"), D("0.03"), D("30"))]
    terms = terms_for(tiers=shared)
    assert tier_for(terms, D("45000")).maintenance_margin_rate == D("0.01")
    assert tier_for(terms, D("100")).maintenance_margin_rate == D("0.0065")
    with pytest.raises(FuturesExecutionError) as excinfo:
        tier_for(terms, D("90001"))
    assert code_of(excinfo) == "size_outside_tiers"


def test_contract_size_validation():
    assert base_quantity(BTC_TERMS, D("10")) == D("0.0010")
    assert base_quantity(ETH_TERMS, D("10")) == D("0.010")
    assert validate_contracts(BTC_TERMS, D("3"), adds_exposure=True) == D("3")
    for contracts, code in ((D("0"), "non_positive_quantity"), (D("1.5"), "not_lot_multiple")):
        with pytest.raises(FuturesExecutionError) as excinfo:
            validate_contracts(BTC_TERMS, contracts, adds_exposure=True)
        assert code_of(excinfo) == code
    terms = replace(BTC_TERMS, min_size=D("5"))
    with pytest.raises(FuturesExecutionError) as excinfo:
        validate_contracts(terms, D("3"), adds_exposure=True)
    assert code_of(excinfo) == "below_min_size"
    assert validate_contracts(terms, D("3"), adds_exposure=False) == D("3")


# FX ---------------------------------------------------------------------------


def test_usdc_credit_uses_bid_and_debit_uses_ask():
    credit, conversion = fx_to_usd(D("10"), USDC_FX, settle_currency="USDC", now=NOW, max_age_seconds=FX_AGE)
    assert credit == D("9.998")
    assert conversion.side == "bid" and conversion.rate == D("0.9998")
    debit, conversion = fx_to_usd(D("-10"), USDC_FX, settle_currency="USDC", now=NOW, max_age_seconds=FX_AGE)
    assert debit == D("-10.002")
    assert conversion.side == "ask"
    zero, conversion = fx_to_usd(D("0"), USDC_FX, settle_currency="USDC", now=NOW, max_age_seconds=FX_AGE)
    assert zero == 0 and conversion.side == "ask"
    cost, _ = fx_debit_to_usd(D("10"), USDC_FX, settle_currency="USDC", now=NOW, max_age_seconds=FX_AGE)
    assert cost == D("10.002")


def test_usd_settlement_needs_identity_and_usdc_never_identity():
    usd, conversion = fx_to_usd(D("10"), USD_IDENTITY, settle_currency="USD", now=NOW, max_age_seconds=FX_AGE)
    assert usd == D("10") and conversion.side == "identity"
    with pytest.raises(FuturesExecutionError) as excinfo:
        fx_to_usd(D("10"), USDC_FX, settle_currency="USD", now=NOW, max_age_seconds=FX_AGE)
    assert code_of(excinfo) == "fx_identity_required"
    with pytest.raises(FuturesExecutionError) as excinfo:
        fx_to_usd(D("10"), USD_IDENTITY, settle_currency="USDC", now=NOW, max_age_seconds=FX_AGE)
    assert code_of(excinfo) == "fx_currency_mismatch"
    fake_identity = FxQuote("USDC", D("1"), D("1"), NOW, "identity")
    with pytest.raises(FuturesExecutionError) as excinfo:
        fx_to_usd(D("10"), fake_identity, settle_currency="USDC", now=NOW, max_age_seconds=FX_AGE)
    assert code_of(excinfo) == "fx_invalid"


@pytest.mark.parametrize(
    ("fx", "code"),
    [
        (replace(USDC_FX, observed_at=NOW - timedelta(seconds=16)), "fx_stale"),
        (replace(USDC_FX, observed_at=NOW + timedelta(seconds=6)), "fx_from_future"),
        (replace(USDC_FX, bid=D("1.0003")), "fx_invalid"),
        (replace(USDC_FX, bid=D("0.97"), ask=D("0.9701")), "fx_depeg"),
        (replace(USDC_FX, bid=D("0.995"), ask=D("1.0002")), "fx_spread_too_wide"),
        (replace(USDC_FX, currency="USDT"), "fx_currency_mismatch"),
        (replace(USDC_FX, observed_at=datetime(2026, 10, 22, 12, 0)), "fx_invalid"),
    ],
)
def test_bad_fx_is_refused(fx, code):
    with pytest.raises(FuturesExecutionError) as excinfo:
        fx_to_usd(D("1"), fx, settle_currency="USDC", now=NOW, max_age_seconds=FX_AGE)
    assert code_of(excinfo) == code


def test_usd_settled_terms_use_identity_in_orders():
    terms = replace(BTC_TERMS, settle_currency="USD")
    result = run(None, account(), request(PositionSide.LONG, PositionEffect.OPEN, 10), terms=terms, fx=USD_IDENTITY)
    assert result.notional_usd == D("65.0")
    assert result.notional_fx.side == "identity"
    with pytest.raises(FuturesExecutionError) as excinfo:
        run(None, account(), request(PositionSide.LONG, PositionEffect.OPEN, 10), terms=terms, fx=USDC_FX)
    assert code_of(excinfo) == "fx_identity_required"


# Book walk ----------------------------------------------------------------------


def test_book_walk_whole_lots_participation_and_vwap():
    levels = (BookLevel(D("100"), D("10")), BookLevel(D("101"), D("10")), BookLevel(D("102"), D("100")))
    filled, consumed, vwap = simulate_book_fill(levels, D("10"), lot_size=D("1"), max_participation=D("0.25"))
    # 25 % of 10 = 2.5 -> 2 whole lots per thin level, then 6 from the deep one.
    assert filled == D("10")
    assert consumed == (BookLevel(D("100"), D("2")), BookLevel(D("101"), D("2")), BookLevel(D("102"), D("6")))
    assert vwap == (D("200") + D("202") + D("612")) / D("10")
    filled, consumed, vwap = simulate_book_fill(levels[:2], D("10"), lot_size=D("1"), max_participation=D("0.25"))
    assert filled == D("4")
    filled, consumed, vwap = simulate_book_fill((BookLevel(D("100"), D("3")),), D("5"), lot_size=D("1"), max_participation=D("0.25"))
    assert filled == 0 and consumed == () and vwap == 0


# Opening, increasing, reducing, closing ----------------------------------------


def test_open_long_reserves_margin_and_pays_taker_fee():
    result = open_long()
    assert result.order_side is OrderSide.BUY
    assert result.filled_contracts == D("10") and not result.partial
    assert result.avg_fill_price == D("65000.0")
    assert result.notional_settle == D("65.0")
    assert result.notional_usd == D("65.013")
    assert result.fee_bps == D("5")
    assert result.fee_settle == D("0.0325")
    assert result.fee_usd == D("0.0325065")
    assert result.margin_reserved_usd == D("32.5065")  # 1 / L = 0.5 > tier imr 0.02
    assert result.cash_delta_usd == D("-0.0325065")
    assert result.account_after.cash_usd == D("999.9674935")
    assert result.account_after.reserved_margin_usd == D("32.5065")
    after = result.position_after
    assert after.side is PositionSide.LONG and after.contracts == D("10")
    assert after.margin_usd == D("32.5065")
    assert after.entry_price == D("65000.0")
    assert after.last_funding_at == NOW
    assert result.realized_pnl_usd == 0 and result.pnl_fx is None
    assert result.liquidation_price_after is not None
    assert result.liquidation_price_after < D("65000")
    assert result.maintenance_margin_after_usd > 0
    assert result.audit["fill"]["fill_price"] == "65000.0"
    assert result.audit["engine_version"] == "futures-paper-engine-v1"


def test_open_short_sells_into_bids():
    result = open_short()
    assert result.order_side is OrderSide.SELL
    assert result.avg_fill_price == D("64999.5")
    assert result.position_after.side is PositionSide.SHORT
    assert result.liquidation_price_after > D("64999.5")


def test_maker_fee_math_and_ioc_is_always_taker():
    _, maker = fee_settle_for(BTC_TERMS, D("65"), liquidity="maker")
    _, taker = fee_settle_for(BTC_TERMS, D("65"), liquidity="taker")
    assert maker == D("0.013") and taker == D("0.0325")
    with pytest.raises(FuturesExecutionError) as excinfo:
        run(None, account(), request(PositionSide.LONG, PositionEffect.OPEN, 10, liquidity="maker"))
    assert code_of(excinfo) == "maker_not_supported"


def test_increase_averages_entry_and_adds_margin():
    opened = open_long()
    q = quote(mark=D("66000"), bid=D("65999.5"), ask=D("66000.0"))
    result = run(opened.position_after, opened.account_after, request(PositionSide.LONG, PositionEffect.INCREASE, 10), q)
    after = result.position_after
    assert after.contracts == D("20")
    assert after.entry_price == D("65500.0")
    assert after.margin_usd == D("32.5065") + result.margin_reserved_usd
    assert result.account_after.reserved_margin_usd == after.margin_usd
    assert after.fees_paid_usd == D("0.0325065") + result.fee_usd


def test_increase_must_keep_position_leverage():
    opened = open_long(leverage=D("2"))
    with pytest.raises(FuturesExecutionError) as excinfo:
        run(opened.position_after, opened.account_after, request(PositionSide.LONG, PositionEffect.INCREASE, 1, leverage=D("3")))
    assert code_of(excinfo) == "leverage_change_not_supported"


def test_close_long_profit_on_rising_price():
    opened = open_long()
    q = quote(mark=D("66000"), bid=D("66000.0"), ask=D("66000.5"))
    result = run(opened.position_after, opened.account_after, request(PositionSide.LONG, PositionEffect.CLOSE, 10), q)
    assert result.order_side is OrderSide.SELL
    assert result.realized_pnl_settle == D("1.0")
    assert result.realized_pnl_usd == D("0.9998")  # credit at FX bid
    assert result.pnl_fx.side == "bid"
    assert result.fee_usd == D("0.0330066")  # 0.033 USDC at FX ask
    assert result.cash_delta_usd == D("0.9998") - D("0.0330066")
    assert result.margin_released_usd == D("32.5065")
    assert result.position_after is None
    assert result.account_after.reserved_margin_usd == 0
    assert result.account_after.cash_usd == D("1000") - D("0.0325065") + D("0.9998") - D("0.0330066")
    assert result.liquidation_price_after is None and result.maintenance_margin_after_usd is None


def test_close_long_loss_on_falling_price():
    opened = open_long()
    q = quote(mark=D("64000"), bid=D("64000.0"), ask=D("64000.5"))
    result = run(opened.position_after, opened.account_after, request(PositionSide.LONG, PositionEffect.CLOSE, 10), q)
    assert result.realized_pnl_settle == D("-1.0")
    assert result.realized_pnl_usd == D("-1.0002")  # debit at FX ask
    assert result.pnl_fx.side == "ask"
    assert result.cash_delta_usd < 0
    assert result.deficit_delta_usd == 0


def test_short_profits_when_price_falls_and_loses_when_it_rises():
    opened = open_short()
    falling = quote(mark=D("64000"), bid=D("63999.5"), ask=D("64000.0"))
    win = run(opened.position_after, opened.account_after, request(PositionSide.SHORT, PositionEffect.CLOSE, 10), falling)
    assert win.order_side is OrderSide.BUY
    assert win.realized_pnl_settle == (D("64999.5") - D("64000.0")) * D("0.001")
    assert win.realized_pnl_usd > 0
    rising = quote(mark=D("66000"), bid=D("65999.5"), ask=D("66000.0"))
    loss = run(opened.position_after, opened.account_after, request(PositionSide.SHORT, PositionEffect.CLOSE, 10), rising)
    assert loss.realized_pnl_settle == (D("64999.5") - D("66000.0")) * D("0.001")
    assert loss.realized_pnl_usd < 0


def test_reduce_releases_proportional_margin():
    opened = open_long()
    result = run(opened.position_after, opened.account_after, request(PositionSide.LONG, PositionEffect.REDUCE, 4))
    assert result.filled_contracts == D("4")
    assert result.margin_released_usd == D("13.0026")  # 32.5065 × 0.4 rounded down
    after = result.position_after
    assert after.contracts == D("6")
    assert after.margin_usd == D("32.5065") - D("13.0026")
    assert after.entry_price == D("65000.0")
    assert result.account_after.reserved_margin_usd == after.margin_usd


def test_reduce_that_leaves_below_min_size_must_be_close():
    terms = replace(BTC_TERMS, min_size=D("5"))
    opened = run(None, account(), request(PositionSide.LONG, PositionEffect.OPEN, 10), terms=terms)
    with pytest.raises(FuturesExecutionError) as excinfo:
        run(opened.position_after, opened.account_after, request(PositionSide.LONG, PositionEffect.REDUCE, 7), terms=terms)
    assert code_of(excinfo) == "reduce_leaves_below_min_size"


@pytest.mark.parametrize(
    ("side", "effect", "contracts", "code"),
    [
        (PositionSide.SHORT, PositionEffect.OPEN, 10, "open_requires_flat_position"),
        (PositionSide.LONG, PositionEffect.OPEN, 10, "open_requires_flat_position"),
        (PositionSide.SHORT, PositionEffect.INCREASE, 1, "position_side_mismatch"),
        (PositionSide.SHORT, PositionEffect.CLOSE, 10, "position_side_mismatch"),
        (PositionSide.LONG, PositionEffect.REDUCE, 11, "reduce_exceeds_position"),
        (PositionSide.LONG, PositionEffect.CLOSE, 5, "close_must_be_full"),
    ],
)
def test_reversals_and_oversized_reduces_are_refused(side, effect, contracts, code):
    opened = open_long()
    with pytest.raises(FuturesExecutionError) as excinfo:
        run(opened.position_after, opened.account_after, request(side, effect, contracts))
    assert code_of(excinfo) == code


def test_reduce_on_flat_is_refused():
    with pytest.raises(FuturesExecutionError) as excinfo:
        run(None, account(), request(PositionSide.LONG, PositionEffect.CLOSE, 1))
    assert code_of(excinfo) == "no_open_position"


# Leverage and margin --------------------------------------------------------


def test_leverage_three_allowed_above_three_refused():
    result = open_long(leverage=D("3"))
    assert result.margin_reserved_usd == D("21.671")  # 65.013 / 3, rounded up
    for leverage, code in ((D("3.5"), "leverage_above_hard_cap"), (D("0.5"), "leverage_below_one")):
        with pytest.raises(FuturesExecutionError) as excinfo:
            open_long(leverage=leverage)
        assert code_of(excinfo) == code
    terms = replace(BTC_TERMS, max_leverage=D("2"))
    with pytest.raises(FuturesExecutionError) as excinfo:
        run(None, account(), request(PositionSide.LONG, PositionEffect.OPEN, 10, D("3")), terms=terms)
    assert code_of(excinfo) == "leverage_above_instrument_max"


def test_tier_imr_floor_applies_above_one_over_leverage():
    tiers = (replace(BTC_TERMS.tiers[0], initial_margin_rate=D("0.5")),)
    terms = replace(BTC_TERMS, tiers=tiers)
    result = run(None, account(), request(PositionSide.LONG, PositionEffect.OPEN, 10, D("3")), terms=terms)
    assert result.margin_reserved_usd == D("32.5065")


def test_insufficient_margin_and_reserved_cash_is_not_available():
    with pytest.raises(FuturesExecutionError) as excinfo:
        open_long(acct=account(cash=D("32.5")))
    assert code_of(excinfo) == "insufficient_margin"
    with pytest.raises(FuturesExecutionError) as excinfo:
        open_long(acct=account(cash=D("1000"), reserved=D("980")))
    assert code_of(excinfo) == "insufficient_margin"
    # Exactly margin + fee is enough.
    result = open_long(acct=account(cash=D("32.5390065")))
    assert result.account_after.available_usd == 0


def test_insolvent_account_cannot_add_but_can_close():
    opened = open_long()
    insolvent = replace(opened.account_after, deficit_usd=D("1"))
    with pytest.raises(FuturesExecutionError) as excinfo:
        run(opened.position_after, insolvent, request(PositionSide.LONG, PositionEffect.INCREASE, 1))
    assert code_of(excinfo) == "insolvent"
    closed = run(opened.position_after, insolvent, request(PositionSide.LONG, PositionEffect.CLOSE, 10))
    assert closed.position_after is None


# Liquidity --------------------------------------------------------------------


def test_partial_fill_on_thin_book_and_partial_close():
    thin = quote(asks=book(["65000.0"], size=4), bids=book(["64999.5"], size=3))
    opened = run(None, account(), request(PositionSide.LONG, PositionEffect.OPEN, 10), thin)
    assert opened.filled_contracts == D("4") and opened.partial
    assert opened.position_after.contracts == D("4")
    assert opened.margin_reserved_usd == D("13.0026")  # margin only for what filled
    closed = run(opened.position_after, opened.account_after, request(PositionSide.LONG, PositionEffect.CLOSE, 4), thin)
    assert closed.partial and closed.filled_contracts == D("3")
    assert closed.position_after.contracts == D("1")
    assert closed.position_after.margin_usd == opened.position_after.margin_usd - closed.margin_released_usd


def test_no_liquidity_refuses_without_inventing_a_price():
    with pytest.raises(FuturesExecutionError) as excinfo:
        open_long(q=quote(asks=()))
    assert code_of(excinfo) == "no_liquidity"
    with pytest.raises(FuturesExecutionError) as excinfo:
        run(None, account(), request(PositionSide.LONG, PositionEffect.OPEN, 10, max_book_participation=D("0.25")),
            quote(asks=book(["65000.0"], size=3)))
    assert code_of(excinfo) == "no_liquidity"


def test_extra_slippage_and_tick_rounding_against_the_trader():
    buy = run(None, account(), request(PositionSide.LONG, PositionEffect.OPEN, 10, extra_slippage_bps=D("1")))
    # 65000 × 1.0001 = 65006.5 exactly on the tick; slippage cost vs mid 64999.75.
    assert buy.avg_fill_price == D("65006.5")
    assert buy.slippage_cost_usd == D("0.00675135")
    sell = run(None, account(), request(PositionSide.SHORT, PositionEffect.OPEN, 10, extra_slippage_bps=D("0.3")))
    # 64999.5 × 0.99997 = 64997.550015 -> rounded down to 64997.5.
    assert sell.avg_fill_price == D("64997.5")


# Stale data -------------------------------------------------------------------


def test_stale_quote_book_mark_and_fx_block_open():
    stale = NOW - timedelta(seconds=11)
    for q in (
        quote(at=stale),
        quote(mark_at=stale),
        replace(quote(), book_observed_at=stale),
    ):
        with pytest.raises(FuturesExecutionError) as excinfo:
            open_long(q=q)
        assert code_of(excinfo) == "market_data_stale"
    with pytest.raises(FuturesExecutionError) as excinfo:
        run(None, account(), request(PositionSide.LONG, PositionEffect.OPEN, 10), fx=replace(USDC_FX, observed_at=NOW - timedelta(seconds=60)))
    assert code_of(excinfo) == "fx_stale"
    with pytest.raises(FuturesExecutionError) as excinfo:
        open_long(q=quote(instrument_id=ETH_ID))
    assert code_of(excinfo) == "quote_instrument_mismatch"
    with pytest.raises(FuturesExecutionError) as excinfo:
        run(None, account(), request(PositionSide.LONG, PositionEffect.OPEN, 10), terms=replace(BTC_TERMS, funding_model="unknown"))
    assert code_of(excinfo) == "funding_model_unknown"


def test_close_with_stale_mark_still_fills_on_fresh_book():
    opened = open_long()
    q = quote(mark_at=NOW - timedelta(seconds=60))
    result = run(opened.position_after, opened.account_after, request(PositionSide.LONG, PositionEffect.CLOSE, 10), q)
    assert result.position_after is None
    assert result.audit["market"]["mark_fresh"] is False


# Maintenance, liquidation and deficit -----------------------------------------


def test_maintenance_and_liquidation_price_formulas():
    position = open_long(leverage=D("3")).position_after
    maintenance = maintenance_margin_usd(position, BTC_TERMS, D("65000"), USDC_FX, now=NOW, fx_max_age_seconds=FX_AGE)
    # 0.0065 × 65.013 (rounded up) + 0.0325 × 1.0002
    assert maintenance == D("0.42258450") + D("0.0325065")
    price = estimated_liquidation_price(position, BTC_TERMS, USDC_FX, now=NOW, fx_max_age_seconds=FX_AGE)
    margin_settle = (D("21.671") / D("1.0002")).quantize(D("0.000000000001"), rounding="ROUND_FLOOR")
    expected = (D("65") - margin_settle) / (D("0.001") * (D("1") - D("0.0065") - D("0.0005")))
    assert price == expected.quantize(D("0.000000000001"), rounding="ROUND_CEILING")
    short = open_short(leverage=D("1")).position_after
    short_price = estimated_liquidation_price(short, BTC_TERMS, USDC_FX, now=NOW, fx_max_age_seconds=FX_AGE)
    assert short_price > D("120000")
    # A 1x LONG with margin above the entry value never liquidates (formula <= 0).
    rich = replace(position, margin_usd=D("100"))
    assert estimated_liquidation_price(rich, BTC_TERMS, USDC_FX, now=NOW, fx_max_age_seconds=FX_AGE) is None


def test_margin_health_and_liquidation_trigger():
    opened = open_long(leverage=D("3"))
    position = opened.position_after
    healthy = margin_health(position, BTC_TERMS, quote(), USDC_FX, now=NOW, fx_max_age_seconds=FX_AGE, mark_max_age_seconds=Q_AGE)
    assert not healthy.liquidatable and healthy.health_ratio > 1
    crash = quote(mark=D("43000"), bid=D("42999.5"), ask=D("43000.0"))
    sick = margin_health(position, BTC_TERMS, crash, USDC_FX, now=NOW, fx_max_age_seconds=FX_AGE, mark_max_age_seconds=Q_AGE)
    assert sick.liquidatable
    assert sick.unrealized_pnl_usd == D("-22.0044")  # -22 USDC at FX ask
    assert simulate_liquidation(
        position, opened.account_after, BTC_TERMS, quote(), USDC_FX, now=NOW,
        fx_max_age_seconds=FX_AGE, mark_max_age_seconds=Q_AGE, quote_max_age_seconds=Q_AGE,
    ) is None
    result = simulate_liquidation(
        position, opened.account_after, BTC_TERMS, crash, USDC_FX, now=NOW,
        fx_max_age_seconds=FX_AGE, mark_max_age_seconds=Q_AGE, quote_max_age_seconds=Q_AGE,
    )
    assert result.request.liquidation and result.request.effect is PositionEffect.CLOSE
    assert result.position_after is None
    assert result.audit["liquidation"]["model_version"] == "futures-paper-liquidation-v1"


def test_stale_mark_never_liquidates():
    opened = open_long(leverage=D("3"))
    crash = quote(mark=D("43000"), bid=D("42999.5"), ask=D("43000.0"), mark_at=NOW - timedelta(seconds=60))
    with pytest.raises(FuturesExecutionError) as excinfo:
        simulate_liquidation(
            opened.position_after, opened.account_after, BTC_TERMS, crash, USDC_FX, now=NOW,
            fx_max_age_seconds=FX_AGE, mark_max_age_seconds=Q_AGE, quote_max_age_seconds=Q_AGE,
        )
    assert code_of(excinfo) == "market_data_stale"


def test_loss_beyond_margin_becomes_deficit_and_never_touches_other_cash():
    opened = open_long(leverage=D("3"))
    position, acct = opened.position_after, opened.account_after
    # Another position reserves 500 USD of the same cash.
    acct = replace(acct, reserved_margin_usd=acct.reserved_margin_usd + D("500"))
    gap = quote(mark=D("40000"), bid=D("40000.0"), ask=D("40000.5"))
    result = simulate_liquidation(
        position, acct, BTC_TERMS, gap, USDC_FX, now=NOW,
        fx_max_age_seconds=FX_AGE, mark_max_age_seconds=Q_AGE, quote_max_age_seconds=Q_AGE,
    )
    loss = D("25.005") + D("0.020004")  # -25 USDC at ask + 0.02 USDC fee at ask
    assert result.cash_delta_usd == -position.margin_usd
    assert result.deficit_delta_usd == loss - position.margin_usd
    assert result.account_after.deficit_usd == loss - position.margin_usd
    assert result.account_after.reserved_margin_usd == D("500")
    assert result.account_after.available_usd == acct.available_usd


def test_partial_close_with_loss_takes_extra_from_remaining_margin():
    opened = open_long(leverage=D("3"))
    position, acct = opened.position_after, opened.account_after
    low = quote(mark=D("43000"), bid=D("43000.0"), ask=D("43000.5"))
    result = run(position, acct, request(PositionSide.LONG, PositionEffect.REDUCE, 5, D("3")), low)
    loss = -(result.realized_pnl_usd - result.fee_usd)
    margin_release = (position.margin_usd * D("0.5")).quantize(D("0.00000001"), rounding="ROUND_FLOOR")
    assert loss > margin_release
    assert result.margin_released_usd == loss  # release + extra taken from the rest
    assert result.cash_delta_usd == -loss
    assert result.position_after.margin_usd == position.margin_usd - loss
    assert result.account_after.available_usd == acct.available_usd  # nothing freed
    assert result.deficit_delta_usd == 0


def test_partial_liquidation_on_thin_book_stays_pending():
    opened = open_long(leverage=D("3"))
    crash = quote(mark=D("43000"), bid=D("42999.5"), ask=D("43000.0"), bids=book(["42999.5"], size=4))
    result = simulate_liquidation(
        opened.position_after, opened.account_after, BTC_TERMS, crash, USDC_FX, now=NOW,
        fx_max_age_seconds=FX_AGE, mark_max_age_seconds=Q_AGE, quote_max_age_seconds=Q_AGE,
    )
    assert result.filled_contracts == D("4")
    assert result.position_after.contracts == D("6")
    assert result.position_after.liquidation_pending is True
    # The next cycle continues even if the mark recovered.
    nxt = simulate_liquidation(
        result.position_after, result.account_after, BTC_TERMS, quote(bids=book(["64999.5"])), USDC_FX, now=NOW,
        fx_max_age_seconds=FX_AGE, mark_max_age_seconds=Q_AGE, quote_max_age_seconds=Q_AGE,
    )
    assert nxt.position_after is None
    with pytest.raises(FuturesExecutionError) as excinfo:
        run(result.position_after, result.account_after, request(PositionSide.LONG, PositionEffect.INCREASE, 1, D("3")))
    assert code_of(excinfo) == "liquidation_pending"


# Funding ----------------------------------------------------------------------


def test_due_funding_times_are_utc_aligned_and_exclusive_of_since():
    since = datetime(2026, 10, 22, 8, 0, tzinfo=timezone.utc)
    now = datetime(2026, 10, 23, 8, 0, tzinfo=timezone.utc)
    assert due_funding_times(since, now) == [
        datetime(2026, 10, 22, 16, 0, tzinfo=timezone.utc),
        datetime(2026, 10, 23, 0, 0, tzinfo=timezone.utc),
        datetime(2026, 10, 23, 8, 0, tzinfo=timezone.utc),
    ]
    assert due_funding_times(datetime(2026, 10, 22, 7, 59, tzinfo=timezone.utc), datetime(2026, 10, 22, 8, 0, tzinfo=timezone.utc)) == [
        datetime(2026, 10, 22, 8, 0, tzinfo=timezone.utc)
    ]
    assert due_funding_times(now, now) == []


def _fund(position, acct, rate, *, funding_time=datetime(2026, 10, 22, 16, 0, tzinfo=timezone.utc), terms=BTC_TERMS):
    return funding_payment(
        position, acct, terms,
        funding_time=funding_time,
        funding_rate=D(rate),
        mark=D("65000"),
        mark_observed_at=funding_time,
        fx=replace(USDC_FX, observed_at=funding_time),
        now=funding_time + timedelta(seconds=5),
        fx_max_age_seconds=FX_AGE,
    )


@pytest.mark.parametrize(
    ("side", "rate", "amount_usd"),
    [
        (PositionSide.LONG, "0.0001", D("-0.0065013")),  # long pays at FX ask
        (PositionSide.SHORT, "0.0001", D("0.0064987")),  # short receives at FX bid
        (PositionSide.LONG, "-0.0001", D("0.0064987")),
        (PositionSide.SHORT, "-0.0001", D("-0.0065013")),
    ],
)
def test_funding_sign_for_both_sides(side, rate, amount_usd):
    opened = open_long() if side is PositionSide.LONG else open_short()
    position, acct = opened.position_after, opened.account_after
    payment = _fund(position, acct, rate)
    assert payment.notional_settle == D("65.0")
    assert payment.amount_usd == amount_usd
    assert payment.margin_after_usd == position.margin_usd + amount_usd
    assert payment.account_after.cash_usd == acct.cash_usd + amount_usd
    assert payment.account_after.reserved_margin_usd == acct.reserved_margin_usd + amount_usd
    assert payment.position_after.last_funding_at == datetime(2026, 10, 22, 16, 0, tzinfo=timezone.utc)
    assert payment.deficit_delta_usd == 0


def test_funding_is_never_applied_twice():
    opened = open_long()
    payment = _fund(opened.position_after, opened.account_after, "0.0001")
    with pytest.raises(FuturesExecutionError) as excinfo:
        _fund(payment.position_after, payment.account_after, "0.0001")
    assert code_of(excinfo) == "funding_already_applied"
    # A period before the position was opened is never charged either.
    with pytest.raises(FuturesExecutionError) as excinfo:
        _fund(opened.position_after, opened.account_after, "0.0001", funding_time=datetime(2026, 10, 22, 8, 0, tzinfo=timezone.utc))
    assert code_of(excinfo) == "funding_already_applied"


def test_funding_beyond_margin_is_deficit():
    opened = open_long()
    position = replace(opened.position_after, margin_usd=D("0.001"))
    acct = replace(opened.account_after, reserved_margin_usd=D("0.001"))
    payment = _fund(position, acct, "0.0001")
    assert payment.margin_after_usd == 0
    assert payment.deficit_delta_usd == D("0.0065013") - D("0.001")
    assert payment.account_after.reserved_margin_usd == 0


def test_funding_model_none_or_unknown_books_nothing():
    opened = open_long()
    for model, code in (("none", "funding_not_applicable"), ("unknown", "funding_model_unknown")):
        with pytest.raises(FuturesExecutionError) as excinfo:
            _fund(opened.position_after, opened.account_after, "0.0001", terms=replace(BTC_TERMS, funding_model=model))
        assert code_of(excinfo) == code


def test_funding_mark_must_be_at_funding_time():
    opened = open_long()
    funding_time = datetime(2026, 10, 22, 16, 0, tzinfo=timezone.utc)
    with pytest.raises(FuturesExecutionError) as excinfo:
        funding_payment(
            opened.position_after, opened.account_after, BTC_TERMS,
            funding_time=funding_time, funding_rate=D("0.0001"), mark=D("65000"),
            mark_observed_at=funding_time - timedelta(hours=1),
            fx=replace(USDC_FX, observed_at=funding_time), now=funding_time,
            fx_max_age_seconds=FX_AGE,
        )
    assert code_of(excinfo) == "funding_mark_not_at_funding_time"


# ETH and determinism ------------------------------------------------------------


def test_eth_contract_math():
    q = quote(mark=D("2500"), bid=D("2499.99"), ask=D("2500.00"), instrument_id=ETH_ID)
    result = run(None, account(), request(PositionSide.SHORT, PositionEffect.OPEN, 10, symbol=ETH), q, terms=ETH_TERMS)
    assert result.avg_fill_price == D("2499.99")
    assert result.notional_settle == D("24.99990")


def test_same_inputs_give_identical_results():
    first = open_long(leverage=D("3"))
    second = open_long(leverage=D("3"))
    assert first == second
    assert first.audit == second.audit


def test_agent_and_symbol_mismatch_refused():
    with pytest.raises(FuturesExecutionError) as excinfo:
        run(None, FuturesAccountState(OTHER, D("1000"), D("0")), request(PositionSide.LONG, PositionEffect.OPEN, 1))
    assert code_of(excinfo) == "agent_mismatch"
    with pytest.raises(FuturesExecutionError) as excinfo:
        run(None, account(), request(PositionSide.LONG, PositionEffect.OPEN, 1, symbol=ETH))
    assert code_of(excinfo) == "symbol_mismatch"
