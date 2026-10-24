"""P4: market-risk caps on futures adds (owner's decision 2026-10-24).

docs/okx-futures-long-short.md, "Futures Risk Guard". Spread <= 10 bps,
slippage of the planned fills against the mid <= 20 bps, the funding rate
the position's side pays <= 0.1 % per period, and the liquidation price at
least 15 % from mark. The settings may only tighten these values. Reducing
never reads them.
"""
from dataclasses import replace
from decimal import Decimal

import pytest

from app.config import Settings
from app.domain.trading import PositionEffect, PositionSide
from app.services.futures_paper_types import RejectCode
from app.services.futures_risk_guard import FuturesMarketLimits
from app.services.market_data.okx_futures import (
    FundingModel,
    FundingObservation,
    FundingStatus,
)
from tests.test_futures_risk_guard import (
    check,
    facts,
    inputs,
    market,
    plan,
    request,
)

D = Decimal
SHORT_OPEN = request(side=PositionSide.SHORT)


def _quote(bid, ask):
    return inputs(market=replace(market(), bid_price=D(bid), ask_price=D(ask)))


def _funding(rate, model=FundingModel.PERIODIC_VERIFIED):
    observation = (
        FundingObservation(FundingStatus.NO_RATE_PUBLISHED)
        if rate is None
        else FundingObservation(FundingStatus.RATE_PUBLISHED, rate=D(rate))
    )
    return inputs(market=replace(market(), funding=observation), funding_model=model)


def test_an_add_inside_every_cap_is_approved_and_audited():
    decision = check(plan())
    assert decision.approved, decision
    audit = decision.snapshot["market_risk"]
    assert audit["limits"]["max_spread_bps"] == "10"
    assert D(audit["spread_bps"]) == D("0.4")
    assert D(audit["liquidation_distance_pct"]) == D("0.4")


def test_market_limits_are_required_for_an_add():
    assert check(plan(), market_limits=None).reason == (
        RejectCode.MARKET_LIMITS_MISSING
    )


def test_spread_cap():
    # 49 980 / 50 020: 8 bps passes; 49 970 / 50 030: 12 bps does not.
    assert check(plan(fill_price=D("50020")), inputs=_quote("49980", "50020")).approved
    assert check(plan(), inputs=_quote("49970", "50030")).reason == (
        RejectCode.SPREAD_CAP
    )


def test_slippage_cap_against_the_mid():
    # Mid 50 000: a fill at 50 100 is 20 bps (passes), 50 105 is 21 bps.
    assert check(plan(fill_price=D("50100"))).approved
    assert check(plan(fill_price=D("50105"))).reason == RejectCode.SLIPPAGE_CAP
    # A SHORT sells: below the mid is its slippage.
    assert check(plan(SHORT_OPEN, fill_price=D("49895"))).reason == (
        RejectCode.SLIPPAGE_CAP
    )


@pytest.mark.parametrize(
    "side, rate, reason",
    [
        (PositionSide.LONG, "0.001", None),
        (PositionSide.LONG, "0.0011", RejectCode.FUNDING_RATE_CAP),
        (PositionSide.LONG, "-0.005", None),  # LONG receives
        (PositionSide.SHORT, "-0.0011", RejectCode.FUNDING_RATE_CAP),
        (PositionSide.SHORT, "0.005", None),  # SHORT receives
    ],
)
def test_funding_cap_only_for_the_paying_side(side, rate, reason):
    decision = check(plan(request(side=side)), inputs=_funding(rate))
    assert decision.reason == (reason or "futures_plan_allowed")


def test_unpublished_rate_is_not_no_funding():
    assert check(plan(), inputs=_funding(None)).reason == (
        RejectCode.FUNDING_RATE_UNKNOWN
    )
    # A verified "no funding" model needs no rate.
    assert check(
        plan(), inputs=_funding(None, model=FundingModel.NONE_VERIFIED)
    ).approved


def test_liquidation_distance():
    # Mark 50 000: LONG liquidating at 42 500 is 15 % away, 42 600 is not.
    assert check(plan(liquidation=D("42500"))).approved
    assert check(plan(liquidation=D("42600"))).reason == (
        RejectCode.LIQUIDATION_PENDING
    )
    assert check(plan(SHORT_OPEN, liquidation=D("57400"))).reason == (
        RejectCode.LIQUIDATION_PENDING
    )
    assert check(plan(SHORT_OPEN, liquidation=D("57500"))).approved


def test_unknown_liquidation_price_fails_closed_except_full_collateral():
    unknown = plan()
    unknown = replace(
        unknown,
        position_after=replace(unknown.position_after, liquidation_price_native=None),
    )
    assert check(unknown).reason == RejectCode.LIQUIDATION_PENDING
    # A 1x LONG cannot be liquidated; the model stores no price for it.
    full = plan(leverage=D("1"))
    full = replace(
        full,
        position_after=replace(full.position_after, liquidation_price_native=None),
    )
    assert check(full).approved


def test_reducing_never_reads_the_market_caps():
    for effect in (PositionEffect.REDUCE, PositionEffect.CLOSE):
        decision = check(
            plan(request(effect=effect, leverage=None), margin_delta=D("0"), reduce_only=True),
            market_limits=None,
            inputs=_quote("40000", "60000"),
            agent=facts(status="paused"),
        )
        assert decision.approved, decision


def test_limits_come_from_settings_and_can_only_tighten():
    limits = FuturesMarketLimits.from_settings(Settings(_env_file=None))
    assert limits == FuturesMarketLimits()
    tighter = Settings(
        _env_file=None,
        paper_futures_max_spread_bps=D("5"),
        paper_futures_min_liquidation_distance_pct=D("0.25"),
    )
    assert FuturesMarketLimits.from_settings(tighter).max_spread_bps == D("5")
    for overrides in (
        {"paper_futures_max_spread_bps": D("11")},
        {"paper_futures_max_slippage_bps": D("21")},
        {"paper_futures_max_paying_funding_rate": D("0.0011")},
        {"paper_futures_min_liquidation_distance_pct": D("0.14")},
    ):
        with pytest.raises(ValueError):
            Settings(_env_file=None, **overrides)
