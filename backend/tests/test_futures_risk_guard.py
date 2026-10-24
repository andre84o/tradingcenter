"""Futures Risk Guard (phase C): pure gates and caps."""
import json
from datetime import datetime, timedelta, timezone
from decimal import Decimal

import pytest

from app.domain.trading import OrderSide, PositionEffect, PositionSide
from app.services.futures_paper_types import (
    ExecutionPlan,
    FeeSchedule,
    FillSlice,
    LiquidityRole,
    FuturesAccountState,
    FuturesMarketInputs,
    FuturesOrderRequest,
    FuturesPositionState,
    FxQuote,
    OrderOrigin,
    PositionAfter,
    RejectCode,
    SpotExposure,
)
from app.services.futures_risk_guard import (
    FuturesAgentFacts,
    FuturesMarketLimits,
    evaluate_futures_plan,
    evaluate_futures_pre_trade,
    futures_agent_facts_from_row,
    value_futures_position,
)
from app.services.market_data.okx_futures import (
    FundingModel,
    FundingObservation,
    FundingStatus,
    FuturesInstrumentSpec,
    FuturesMarketSnapshot,
    PositionTier,
)
from app.services.trading_permissions import (
    AgentTradingPermissions,
    default_permissions,
)
from app.domain.trading import MarketType
from app.services.risk import RiskContext

NOW = datetime(2026, 10, 22, 12, 0, tzinfo=timezone.utc)
AGENT = "00000000-0000-0000-0000-0000000000a1"
SYMBOL = "BTC/USD:XPERP"
OTHER = "ETH/USD:XPERP"
D = Decimal


def permissions(**overrides):
    values = dict(
        agent_id=AGENT,
        futures_enabled=True,
        allowed_market_types=frozenset({MarketType.SPOT, MarketType.FUTURES}),
        allowed_directions=frozenset({PositionSide.LONG, PositionSide.SHORT}),
        allowed_futures_symbols=frozenset({SYMBOL, OTHER}),
        max_leverage=D("3"),
        max_position_notional_usd=D("5000"),
        max_margin_utilization_pct=D("0.5"),
        version=1,
        source="agent_trading_permissions",
    )
    values.update(overrides)
    return AgentTradingPermissions(**values)


def entry_context(**overrides):
    """A SPOT Risk Guard context with every entry protection passing."""
    values = dict(
        agent_status="active",
        net_equity_usd=D("10000"),
        peak_net_equity_usd=D("10000"),
        cash_balance_usd=D("10000"),
        position_quantity=D("0"),
        market_price_usd=D("0"),
        last_trade_at=None,
        genome={"cooldown_minutes": 30},
    )
    values.update(overrides)
    return RiskContext(**values)


def facts(**overrides):
    values = dict(
        agent_id=AGENT,
        status="active",
        net_equity_usd=D("10000"),
        execution_halted=False,
        entries_paused=False,
        max_position_pct=D("0.20"),
    )
    values.update(overrides)
    return FuturesAgentFacts(**values)


def instrument(max_leverage=D("50")):
    return FuturesInstrumentSpec(
        internal_symbol=SYMBOL,
        instrument_id="BTC-USD_UM_XPERP-310404",
        instrument_family="BTC-USD_UM",
        rule_type="normal",
        state="live",
        contract_type="linear",
        contract_value=D("0.001"),
        contract_value_currency="BTC",
        contract_multiplier=D("1"),
        settle_currency="USD",
        tick_size=D("0.1"),
        lot_size=D("1"),
        min_size=D("1"),
        max_leverage=max_leverage,
        listed_at=None,
        expires_at=None,
        raw={},
    )


def market(age_seconds=1):
    at = NOW - timedelta(seconds=age_seconds)
    return FuturesMarketSnapshot(
        internal_symbol=SYMBOL,
        instrument_id="BTC-USD_UM_XPERP-310404",
        price_currency="USD",
        mark_price=D("50000"),
        mark_observed_at=at,
        index_price=D("50000"),
        index_observed_at=at,
        last_price=D("50000"),
        bid_price=D("49999"),
        ask_price=D("50001"),
        quote_observed_at=at,
        funding=FundingObservation(status=FundingStatus.NO_RATE_PUBLISHED),
        observed_at=at,
    )


def inputs(**overrides):
    values = dict(
        symbol=SYMBOL,
        instrument=instrument(),
        market=market(),
        order_book=None,
        tiers=(
            PositionTier(1, D("1"), D("1000"), D("0.004"), D("0.01"), D("100")),
            PositionTier(2, D("1001"), D("100000"), D("0.01"), D("0.5"), D("2")),
        ),
        fees=FeeSchedule(D("0.0002"), D("0.0005"), "operator"),
        funding_model=FundingModel.NONE_VERIFIED,
    )
    values.update(overrides)
    return FuturesMarketInputs(**values)


def request(
    *,
    side=PositionSide.LONG,
    effect=PositionEffect.OPEN,
    leverage=D("2"),
    symbol=SYMBOL,
    contracts=D("10"),
    origin=OrderOrigin.AGENT_DECISION,
):
    return FuturesOrderRequest(
        agent_id=AGENT,
        symbol=symbol,
        side=side,
        effect=effect,
        contracts=contracts,
        idempotency_key="k1",
        decision_id=None,
        leverage=leverage,
        origin=origin,
    )


def pre(req=None, **kwargs):
    values = dict(
        request=req or request(),
        inputs=inputs(),
        permissions=permissions(),
        agent=facts(),
        flag_enabled=True,
        now=NOW,
    )
    values.update(kwargs)
    return evaluate_futures_pre_trade(**values)


def position(symbol=SYMBOL, side=PositionSide.LONG, margin=D("500")):
    return FuturesPositionState(
        agent_id=AGENT,
        symbol=symbol,
        instrument_id="X",
        position_episode_id="ep",
        side=side,
        contracts=D("20"),
        base_quantity=D("0.02"),
        contract_size=D("0.001"),
        average_entry_price_native=D("50000"),
        price_currency="USD",
        settle_currency="USD",
        leverage=D("2"),
        initial_margin_usd=margin,
        maintenance_margin_usd=D("4"),
        liquidation_price_native=None,
        instrument_metadata_fingerprint="fp",
        opened_at=NOW,
    )


def plan(
    req=None,
    *,
    leverage=D("2"),
    margin_delta=D("500"),
    fee=D("0.5"),
    before=None,
    contracts_after=D("20"),
    reduce_only=False,
    fill_price=None,
    liquidation=None,
    stop_loss=None,
    take_profit=None,
):
    req = req or request(leverage=leverage)
    long = req.side is PositionSide.LONG
    adds = req.effect in (PositionEffect.OPEN, PositionEffect.INCREASE)
    buys = long == adds
    # One fill at the touch and a liquidation price 40 % away: inside every
    # P4 market-risk cap unless a test says otherwise.
    price = fill_price or (D("50001") if buys else D("49999"))
    if liquidation is None:
        liquidation = D("30000") if long else D("70000")
    # P5: an add leaves the position with a stop-loss between liquidation
    # and mark (mark 50 000).
    if stop_loss is None and adds:
        stop_loss = D("45000") if long else D("55000")
    return ExecutionPlan(
        request=req,
        order_side=OrderSide.BUY if buys else OrderSide.SELL,
        reduce_only=reduce_only,
        instrument_id="X",
        metadata_fingerprint="fp",
        price_currency="USD",
        settle_currency="USD",
        requested_contracts=req.contracts,
        filled_contracts=req.contracts,
        fills=(
            FillSlice(
                contracts=req.contracts,
                base_quantity=req.contracts * D("0.001"),
                price_native=price,
                reference_price_native=price,
                liquidity_role=LiquidityRole.TAKER,
                fee_settle=fee,
                fee_usd=fee,
                slippage_cost_usd=D("0"),
                realized_pnl_settle=D("0"),
                realized_pnl_usd=D("0"),
            ),
        ),
        ledger=(),
        position_before=before,
        position_after=PositionAfter(
            side=req.side,
            contracts=contracts_after,
            base_quantity=contracts_after * D("0.001"),
            average_entry_price_native=D("50000"),
            leverage=leverage,
            initial_margin_usd=margin_delta,
            maintenance_margin_usd=D("4"),
            liquidation_price_native=liquidation,
            stop_loss_price_native=stop_loss,
            take_profit_price_native=take_profit,
        ),
        cash_delta_usd=-fee,
        reserved_margin_delta_usd=margin_delta,
        insolvency_deficit_delta_usd=D("0"),
        risk_snapshot={},
        market_snapshot={},
        planned_at=NOW,
    )


def account(cash=D("10000"), reserved=D("0")):
    return FuturesAccountState(
        agent_id=AGENT,
        cash_balance_usd=cash,
        reserved_margin_usd=reserved,
        realized_pnl_usd=D("0"),
    )


def check(the_plan, **kwargs):
    values = dict(
        plan=the_plan,
        permissions=permissions(),
        account=account(),
        positions=(),
        position_marks_usd={},
        spot_exposure=SpotExposure(gross_notional_usd=D("0")),
        agent=facts(),
        params_max_combined_exposure_pct=D("1"),
        entry_context=entry_context(),
        now=NOW,
        inputs=inputs(),
        market_limits=FuturesMarketLimits(),
    )
    values.update(kwargs)
    return evaluate_futures_plan(**values)


# Pre-trade --------------------------------------------------------------------


def test_default_permissions_deny_futures():
    decision = pre(permissions=default_permissions(AGENT))
    assert not decision.approved
    assert decision.reason == RejectCode.PERMISSION_DENIED
    assert decision.snapshot["permission"]["reason"] == "futures_not_enabled"
    json.dumps(decision.snapshot)


def test_long_allowed_short_not():
    perms = permissions(allowed_directions=frozenset({PositionSide.LONG}))
    assert pre(permissions=perms).approved
    short = pre(request(side=PositionSide.SHORT), permissions=perms)
    assert not short.approved
    assert short.reason == RejectCode.PERMISSION_DENIED
    assert short.snapshot["permission"]["reason"] == "direction_not_allowed"


def test_symbol_not_allowed():
    perms = permissions(allowed_futures_symbols=frozenset({OTHER}))
    decision = pre(permissions=perms)
    assert decision.reason == RejectCode.PERMISSION_DENIED
    assert decision.snapshot["permission"]["reason"] == "instrument_not_allowed"


def test_leverage_hard_cap_and_permission_cap():
    # Above the permission (2) but within the hard cap.
    decision = pre(request(leverage=D("3")), permissions=permissions(max_leverage=D("2")))
    assert decision.reason == RejectCode.LEVERAGE_ABOVE_CAP
    # Above the hard cap of 3 even with a permissive instrument.
    decision = pre(request(leverage=D("4")))
    assert decision.reason == RejectCode.LEVERAGE_ABOVE_CAP
    # Instrument max leverage tighter than permission.
    decision = pre(
        request(leverage=D("3")), inputs=inputs(instrument=instrument(D("2")))
    )
    assert decision.reason == RejectCode.LEVERAGE_ABOVE_CAP
    assert decision.snapshot["effective_leverage_cap"] == "2"
    assert pre(request(leverage=D("3"))).approved


def test_tier_max_leverage_applies_to_plan():
    # 2000 contracts land in tier 2 (max leverage 2).
    decision = check(
        plan(leverage=D("3"), margin_delta=D("100"), contracts_after=D("2000")),
        inputs=inputs(),
    )
    assert decision.reason == RejectCode.LEVERAGE_ABOVE_CAP


@pytest.mark.parametrize(
    ("override", "code"),
    [
        ({"instrument": None}, RejectCode.METADATA_MISSING),
        ({"contract_blockers": ("settle_currency_unverified",)}, RejectCode.CONTRACT_BLOCKED),
        ({"tiers": ()}, RejectCode.TIERS_MISSING),
        ({"fees": None}, RejectCode.FEES_UNVERIFIED),
        ({"funding_model": FundingModel.UNKNOWN}, RejectCode.FUNDING_UNKNOWN),
        ({"market": None}, RejectCode.MARKET_MISSING),
    ],
)
def test_missing_inputs_block_adds_not_reduces(override, code):
    decision = pre(inputs=inputs(**override))
    assert not decision.approved
    assert decision.reason == code
    reduce = pre(
        request(effect=PositionEffect.REDUCE, leverage=None),
        inputs=inputs(**override),
    )
    assert reduce.approved


def test_stale_market_blocks_add_when_age_given():
    decision = pre(inputs=inputs(market=market(age_seconds=60)), max_market_age_seconds=D("10"))
    assert decision.reason == RejectCode.MARKET_STALE


def test_flag_off_blocks_adds_but_not_reduces():
    decision = pre(flag_enabled=False)
    assert decision.reason == RejectCode.FLAG_DISABLED
    for effect in (PositionEffect.REDUCE, PositionEffect.CLOSE):
        assert pre(
            request(effect=effect, leverage=None), flag_enabled=False
        ).approved


def test_revoked_permission_still_allows_reduce_and_close():
    revoked = default_permissions(AGENT)
    for effect in (PositionEffect.REDUCE, PositionEffect.CLOSE):
        decision = pre(
            request(effect=effect, side=PositionSide.SHORT, leverage=None),
            permissions=revoked,
            agent=facts(status="paused", execution_halted=True, entries_paused=True),
            flag_enabled=False,
        )
        assert decision.approved
    liquidation = pre(
        request(effect=PositionEffect.CLOSE, leverage=None, origin=OrderOrigin.LIQUIDATION),
        permissions=revoked,
        flag_enabled=False,
    )
    assert liquidation.approved
    # A liquidation can never add exposure.
    assert not pre(request(origin=OrderOrigin.LIQUIDATION)).approved
    # Even a reduce must name a futures symbol.
    assert not pre(
        request(effect=PositionEffect.REDUCE, symbol="BTC/USD", leverage=None)
    ).approved


@pytest.mark.parametrize(
    ("agent", "code"),
    [
        (dict(status="paused"), RejectCode.AGENT_NOT_ACTIVE),
        (dict(status="dead"), RejectCode.AGENT_NOT_ACTIVE),
        (dict(lifecycle_state="RETIRED"), RejectCode.AGENT_NOT_ACTIVE),
        (dict(execution_halted=True), RejectCode.EXECUTION_HALTED),
        (dict(entries_paused=True), RejectCode.ENTRIES_PAUSED),
    ],
)
def test_halted_paused_inactive_agent_blocks_adds(agent, code):
    assert pre(agent=facts(**agent)).reason == code
    assert check(plan(), agent=facts(**agent)).reason == code


def test_live_request_refused():
    assert pre(live_requested=True).reason == RejectCode.LIVE_NOT_SUPPORTED


def test_open_without_leverage_is_invalid():
    assert pre(request(leverage=None)).reason == RejectCode.INVALID_INTENT


# Plan caps --------------------------------------------------------------------


def test_plan_within_all_caps_is_approved_and_serialisable():
    decision = check(plan())
    assert decision.approved, decision
    json.dumps(decision.snapshot)
    assert decision.snapshot["caps"]["resulting_notional_usd"] == "1000"


def test_permission_notional_cap():
    # 2 x 1500 margin = 3000 notional > permission 2000.
    decision = check(
        plan(margin_delta=D("1500")),
        permissions=permissions(max_position_notional_usd=D("2000")),
    )
    assert decision.reason == RejectCode.POSITION_NOTIONAL_CAP


def test_leverage_cannot_bypass_max_position_pct():
    # Genome max_position_pct 20 % of 10 000 = 2 000 notional. With leverage
    # 3 the margin is only 1 000 (10 %), but the notional (3 000) counts.
    decision = check(plan(leverage=D("3"), margin_delta=D("1000")))
    assert not decision.approved
    assert decision.reason == RejectCode.POSITION_NOTIONAL_CAP
    assert decision.snapshot["caps"]["resulting_notional_usd"] == "3000"
    assert check(plan(leverage=D("3"), margin_delta=D("600"))).approved


def test_existing_position_notional_counts_at_mark():
    existing = position()
    decision = check(
        plan(before=existing, req=request(effect=PositionEffect.INCREASE), margin_delta=D("500")),
        positions=(existing,),
        position_marks_usd={SYMBOL: D("1500")},
    )
    # 1 500 at mark + 1 000 added > 2 000 genome cap.
    assert decision.reason == RejectCode.POSITION_NOTIONAL_CAP


def test_missing_mark_for_open_position_fails_add_closed():
    other = position(symbol=OTHER)
    decision = check(plan(), positions=(other,), position_marks_usd={})
    assert decision.reason == RejectCode.MARKET_MISSING


def test_stale_plan_state_refused():
    decision = check(plan(), positions=(position(),), position_marks_usd={SYMBOL: D("1")})
    assert decision.reason == RejectCode.STALE_STATE


def test_margin_utilization_cap():
    # Reserved 4 500 already + 500 = 5 000 / 10 000 = 50 % ok; + 600 is above.
    ok = check(
        plan(margin_delta=D("500")),
        account=account(cash=D("10000"), reserved=D("4500")),
        agent=facts(max_position_pct=D("1")),
    )
    assert ok.approved, ok
    over = check(
        plan(margin_delta=D("600")),
        account=account(cash=D("10000"), reserved=D("4500")),
        agent=facts(max_position_pct=D("1")),
    )
    assert over.reason == RejectCode.MARGIN_UTILIZATION_CAP


def test_insufficient_margin_and_unrealized_losses():
    # Free cash 500 cannot fund 500 margin + 0.5 fee.
    decision = check(plan(), account=account(cash=D("1000"), reserved=D("500")))
    assert decision.reason == RejectCode.INSUFFICIENT_MARGIN
    # Unrealized loss reduces what is available; a gain never adds.
    assert check(plan(), futures_unrealized_pnl_usd=D("-9600")).reason == (
        RejectCode.INSUFFICIENT_MARGIN
    )
    assert check(
        plan(), account=account(cash=D("1000"), reserved=D("500")),
        futures_unrealized_pnl_usd=D("100000"),
    ).reason == RejectCode.INSUFFICIENT_MARGIN


def test_combined_spot_and_futures_exposure_cap():
    other = position(symbol=OTHER)
    decision = check(
        plan(),
        positions=(other,),
        position_marks_usd={OTHER: D("1500")},
        spot_exposure=SpotExposure(gross_notional_usd=D("7600")),
    )
    # 7 600 spot + 1 500 other + 1 000 new = 10 100 > 10 000.
    assert decision.reason == RejectCode.COMBINED_EXPOSURE_CAP
    assert check(
        plan(),
        positions=(other,),
        position_marks_usd={OTHER: D("1500")},
        spot_exposure=SpotExposure(gross_notional_usd=D("7500")),
    ).approved
    # The setting can only tighten it.
    assert check(
        plan(), params_max_combined_exposure_pct=D("0.05")
    ).reason == RejectCode.COMBINED_EXPOSURE_CAP


def test_plan_reduce_close_liquidation_always_pass():
    revoked = default_permissions(AGENT)
    for req in (
        request(effect=PositionEffect.REDUCE, leverage=None),
        request(effect=PositionEffect.CLOSE, leverage=None),
        request(effect=PositionEffect.CLOSE, leverage=None, origin=OrderOrigin.LIQUIDATION),
    ):
        decision = check(
            plan(req, margin_delta=D("0"), reduce_only=True),
            permissions=revoked,
            agent=facts(status="paused", execution_halted=True, entries_paused=True, net_equity_usd=D("0")),
            spot_exposure=SpotExposure(gross_notional_usd=D("10000000")),
        )
        assert decision.approved


def test_agent_facts_from_row_reads_genome_like_spot_risk_guard():
    row = {
        "id": AGENT,
        "status": "active",
        "execution_mode": "paper",
        "execution_halted": False,
        "lifecycle_state": None,
        "net_equity_usd": "1234.5",
        "genome": {},
    }
    agent = futures_agent_facts_from_row(row, entries_paused=False)
    assert agent.max_position_pct == D("0.20")
    assert agent.lifecycle_state == "ACTIVE"
    row["genome"] = {"max_position_pct": "0.35"}
    assert futures_agent_facts_from_row(row, entries_paused=True).max_position_pct == D("0.35")


# Valuation --------------------------------------------------------------------


def _row(side="LONG", **overrides):
    values = {
        "agent_id": AGENT,
        "symbol": SYMBOL,
        "position_side": side,
        "quantity": D("0.1"),
        "average_entry_price_native": D("50000"),
        "average_entry_price_usd": D("50000"),
        "price_currency": "USD",
        "settle_currency": "USD",
        "initial_margin_usd": D("2500"),
        "leverage": D("2"),
    }
    values.update(overrides)
    return values


def _mark(price, age=1, currency="USD"):
    return {
        "price_currency": currency,
        "mark_price": D(price),
        "mark_observed_at": NOW - timedelta(seconds=age),
    }


def test_valuation_long_and_short_upnl():
    long = value_futures_position(
        position=_row(), mark=_mark("51000"), fx={}, now=NOW, max_age_seconds=D("120")
    )
    assert long.unrealized_pnl_usd == D("100")
    assert long.notional_usd == D("5100")
    short = value_futures_position(
        position=_row("SHORT"), mark=_mark("51000"), fx={}, now=NOW, max_age_seconds=D("120")
    )
    assert short.unrealized_pnl_usd == D("-100")


def test_valuation_stale_or_missing_never_zero():
    stale = value_futures_position(
        position=_row(), mark=_mark("60000", age=500), fx={}, now=NOW, max_age_seconds=D("120")
    )
    assert stale.unrealized_pnl_usd is None
    assert stale.reason == "mark_stale"
    # max(entry 5 000, margin x leverage 5 000, last mark 6 000)
    assert stale.conservative_notional_usd == D("6000")
    missing = value_futures_position(
        position=_row(), mark=None, fx={}, now=NOW, max_age_seconds=D("120")
    )
    assert missing.conservative_notional_usd == D("5000")


def test_valuation_usdc_settle_needs_fx():
    row = _row(settle_currency="USDC")
    no_fx = value_futures_position(
        position=row, mark=_mark("51000"), fx={}, now=NOW, max_age_seconds=D("120")
    )
    assert no_fx.unrealized_pnl_usd is None
    assert no_fx.reason == "fx_unavailable"
    fx = {
        ("USD", "USDC"): FxQuote("USD", "USDC", D("0.999"), D("1.001"), NOW, "t"),
        ("USDC", "USD"): FxQuote("USDC", "USD", D("0.999"), D("1.001"), NOW, "t"),
    }
    valued = value_futures_position(
        position=row, mark=_mark("51000"), fx=fx, now=NOW, max_age_seconds=D("120")
    )
    assert valued.unrealized_pnl_usd == D("100") * D("0.999") * D("0.999")
