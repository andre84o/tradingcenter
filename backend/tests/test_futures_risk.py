"""Futures Risk Guard (phase C): pure checks before every futures PAPER order."""
from dataclasses import replace
from datetime import datetime, timedelta, timezone
from decimal import Decimal
from uuid import UUID

import pytest

from app.domain.futures_paper import (
    BookLevel,
    FuturesAccountState,
    FuturesOrderRequest,
    FuturesQuote,
    FxQuote,
)
from app.domain.trading import MarketType, PositionEffect, PositionSide
from app.services.futures_risk import (
    FuturesRiskContext,
    FuturesRiskLimits,
    agent_equity_usd,
    evaluate_futures_risk,
)
from app.services.market_data.okx_futures import (
    FundingObservation,
    FundingStatus,
    PositionTier,
    parse_instrument,
)
from app.services.paper_futures import build_contract_terms, simulate_futures_order
from app.services.trading_permissions import AgentTradingPermissions, default_permissions

D = Decimal
NOW = datetime(2026, 10, 22, 12, 0, tzinfo=timezone.utc)
AGENT = UUID("00000000-0000-0000-0000-000000000001")
BTC = "BTC/USD:XPERP"
BTC_ID = "BTC-USD_UM_XPERP-310404"
PUBLIC_BTC = {
    "instType": "FUTURES", "instId": BTC_ID, "instFamily": "BTC-USD_UM_XPERP",
    "ruleType": "xperp", "state": "live", "ctType": "linear", "ctVal": "0.0001",
    "ctValCcy": "BTC", "ctMult": "1", "settleCcy": "USD", "tickSz": "0.1",
    "lotSz": "1", "minSz": "1", "lever": "50", "expTime": "1933056000000",
}
ACCOUNT_BTC = {**PUBLIC_BTC, "settleCcy": "USDC", "groupId": "7"}
TRADE_FEE_ROW = {"instType": "FUTURES", "feeGroup": [{"groupId": "7", "maker": "-0.0002", "taker": "-0.0005"}]}
TERMS = build_contract_terms(
    parse_instrument(BTC, PUBLIC_BTC),
    parse_instrument(BTC, ACCOUNT_BTC),
    [PositionTier(1, D("0"), D("45000"), D("0.0065"), D("0.02"), D("50"))],
    [TRADE_FEE_ROW],
    FundingObservation(FundingStatus.RATE_PUBLISHED, rate=D("0.0001")),
    operator_funding_model="periodic",
    verified_settle_currencies=frozenset({"USDC"}),
    now=NOW,
)
FX = FxQuote("USDC", D("0.9998"), D("1.0002"), NOW - timedelta(seconds=2), "kraken_public_USDCUSD")
LIMITS = FuturesRiskLimits(execution_enabled=True)
PERMS = AgentTradingPermissions(
    agent_id=str(AGENT),
    futures_enabled=True,
    allowed_market_types=frozenset({MarketType.SPOT, MarketType.FUTURES}),
    allowed_directions=frozenset({PositionSide.LONG, PositionSide.SHORT}),
    allowed_futures_symbols=frozenset({BTC}),
    max_leverage=D("3"),
    max_position_notional_usd=D("200"),
    max_margin_utilization_pct=D("0.5"),
    version=1,
    source="agent_trading_permissions",
)


def levels(prices, size="1000"):
    return tuple(BookLevel(D(str(price)), D(size)) for price in prices)


def quote(*, at=NOW - timedelta(seconds=2), mark=D("65000"), bids=None, asks=None, mark_at=None):
    return FuturesQuote(
        instrument_id=BTC_ID,
        bid=D("64999.5"),
        ask=D("65000.0"),
        quote_observed_at=at,
        mark=mark,
        mark_observed_at=mark_at or at,
        bids=bids if bids is not None else levels(["64999.5", "64999.0", "64998.5"]),
        asks=asks if asks is not None else levels(["65000.0", "65000.5", "65001.0"]),
        book_observed_at=at,
    )


def req(side=PositionSide.LONG, effect=PositionEffect.OPEN, contracts="10", leverage="3"):
    return FuturesOrderRequest(AGENT, BTC, side, effect, D(contracts), D(leverage))


def ctx(**overrides):
    base = dict(
        request=req(),
        permissions=PERMS,
        limits=LIMITS,
        agent_status="active",
        lifecycle_state="ACTIVE",
        execution_halted=False,
        account=FuturesAccountState(AGENT, D("1000"), D("0")),
        position=None,
        spot_market_value_usd=D("0"),
        futures_unrealized_pnl_usd=D("0"),
        futures_notional_usd=D("0"),
        colony_total_exposure_usd=D("0"),
        colony_start_equity_usd=D("10000"),
        colony_current_equity_usd=D("10000"),
        terms=TERMS,
        terms_error=None,
        quote=quote(),
        fx=FX,
        now=NOW,
    )
    base.update(overrides)
    return FuturesRiskContext(**base)


def open_position(side=PositionSide.LONG, contracts="10"):
    result = simulate_futures_order(
        None, FuturesAccountState(AGENT, D("1000"), D("0")), req(side, PositionEffect.OPEN, contracts),
        TERMS, quote(), FX, now=NOW, fx_max_age_seconds=D("15"), quote_max_age_seconds=D("10"),
    )
    return result.position_after, result.account_after


def test_open_long_and_short_approved_with_requested_contracts():
    for side in (PositionSide.LONG, PositionSide.SHORT):
        decision = evaluate_futures_risk(ctx(request=req(side)))
        assert decision.approved, decision.reason
        assert decision.reason == "futures_risk_approved"
        assert decision.approved_contracts == D("10")
        checks = decision.checks
        for name in ("permission", "margin_utilization", "gross_exposure", "liquidation_distance", "stress_test", "close_depth"):
            assert checks[name]["passed"] is True
        assert checks["gross_exposure"]["resulting_notional_usd"] == "65.01300000"
        if side is PositionSide.LONG:
            # 65.0 USDC at FX ask / 3, rounded up.
            assert checks["dry_run"]["margin_reserved_usd"] == "21.67100000"


@pytest.mark.parametrize(
    ("overrides", "reason"),
    [
        ({"limits": FuturesRiskLimits(execution_enabled=False)}, "futures_execution_disabled"),
        ({"permissions": default_permissions(AGENT)}, "futures_not_enabled"),
        ({"agent_status": "paused"}, "agent_not_active"),
        ({"execution_halted": True}, "execution_halted"),
        ({"lifecycle_state": "PROBATION"}, "lifecycle_no_futures_entry"),
        ({"account": FuturesAccountState(AGENT, D("1000"), D("0"), D("1"))}, "insolvent"),
        ({"terms": None, "terms_error": "funding_model_unknown"}, "funding_model_unknown"),
        ({"terms": None}, "contract_terms_missing"),
        ({"quote": None}, "market_data_missing"),
        ({"fx": None}, "fx_missing"),
        ({"quote": quote(at=NOW - timedelta(seconds=11))}, "market_data_stale"),
        ({"quote": quote(mark_at=NOW - timedelta(seconds=11))}, "market_data_stale"),
        ({"fx": replace(FX, observed_at=NOW - timedelta(seconds=30))}, "fx_stale"),
        ({"quote": quote(mark=D("66000"))}, "mark_mid_divergence"),
        ({"request": req(leverage="4")}, "leverage_above_permission"),
        ({"request": req(contracts="40")}, "notional_above_permission"),
        ({"account": FuturesAccountState(AGENT, D("1000"), D("490"))}, "margin_utilization_above_permission"),
        ({"spot_market_value_usd": D("950"), "account": FuturesAccountState(AGENT, D("50"), D("0"))}, "gross_exposure_limit"),
        ({"colony_current_equity_usd": D("9000"), "limits": FuturesRiskLimits(execution_enabled=True, colony_max_daily_loss_pct=D("0.05"))}, "colony_daily_loss_guard"),
        ({"colony_total_exposure_usd": D("990"), "colony_current_equity_usd": D("1000"), "colony_start_equity_usd": D("1000"), "limits": FuturesRiskLimits(execution_enabled=True, colony_max_total_exposure_pct=D("1"))}, "colony_total_exposure_guard"),
        ({"quote": quote(asks=levels(["65000.0"], size="20"))}, "insufficient_entry_depth"),
        ({"quote": quote(bids=levels(["64999.5"], size="20"))}, "insufficient_close_depth"),
        ({"account": FuturesAccountState(AGENT, D("21"), D("0"))}, "insufficient_margin"),
    ],
)
def test_risk_increasing_order_refusals(overrides, reason):
    decision = evaluate_futures_risk(ctx(**overrides))
    assert not decision.approved
    assert decision.reason == reason
    assert decision.approved_contracts == 0
    assert decision.checks["decision"]["reason"] == reason


def test_leverage_three_allowed_and_permission_cap_respected():
    assert evaluate_futures_risk(ctx(request=req(leverage="3"))).approved
    capped = replace(PERMS, max_leverage=D("2"))
    decision = evaluate_futures_risk(ctx(permissions=capped, request=req(leverage="3")))
    assert decision.reason == "leverage_above_permission"


def test_direction_permission_is_separate_for_long_and_short():
    long_only = replace(PERMS, allowed_directions=frozenset({PositionSide.LONG}))
    assert evaluate_futures_risk(ctx(permissions=long_only)).approved
    decision = evaluate_futures_risk(ctx(permissions=long_only, request=req(PositionSide.SHORT)))
    assert decision.reason == "direction_not_allowed"


def test_combined_gross_exposure_counts_spot_and_other_futures():
    # Equity 1000; spot 600 + other futures 350 + new 65.013 > 1000.
    decision = evaluate_futures_risk(ctx(spot_market_value_usd=D("600"), futures_notional_usd=D("350"),
                                         account=FuturesAccountState(AGENT, D("400"), D("0"))))
    assert decision.reason == "gross_exposure_limit"
    assert decision.checks["gross_exposure"]["gross_exposure_usd"] == "1015.01300000"
    assert decision.checks["gross_exposure"]["limit_usd"] == "1000.0"
    # The same exposure fits under a higher (operator) multiple.
    decision = evaluate_futures_risk(ctx(
        spot_market_value_usd=D("600"), futures_notional_usd=D("400"),
        account=FuturesAccountState(AGENT, D("400"), D("0")),
        limits=FuturesRiskLimits(execution_enabled=True, max_gross_exposure_multiple=D("1.1")),
    ))
    assert decision.approved, decision.reason


def test_equity_includes_unrealized_and_subtracts_deficit_never_notional():
    context = ctx(spot_market_value_usd=D("100"), futures_unrealized_pnl_usd=D("-20"),
                  futures_notional_usd=D("5000"), account=FuturesAccountState(AGENT, D("500"), D("50"), D("30")))
    assert agent_equity_usd(context) == D("550")


def test_liquidation_distance_and_stress_test():
    decision = evaluate_futures_risk(ctx(limits=FuturesRiskLimits(execution_enabled=True, min_liquidation_distance_pct=D("0.40"))))
    assert decision.reason == "liquidation_distance_too_small"
    decision = evaluate_futures_risk(ctx(limits=FuturesRiskLimits(
        execution_enabled=True, min_liquidation_distance_pct=D("0"), stress_move_pct=D("0.40"),
    )))
    assert decision.reason == "stress_test_liquidation"
    # 1x leverage survives the same stress move.
    decision = evaluate_futures_risk(ctx(request=req(leverage="1"), limits=FuturesRiskLimits(
        execution_enabled=True, min_liquidation_distance_pct=D("0"), stress_move_pct=D("0.40"),
    )))
    assert decision.approved, decision.reason


def test_limits_are_validated():
    with pytest.raises(ValueError):
        FuturesRiskLimits(max_gross_exposure_multiple=D("4"))
    with pytest.raises(ValueError):
        FuturesRiskLimits(max_book_participation=D("0"))


# Risk-reducing orders ------------------------------------------------------------


def test_reduce_allowed_with_revoked_permission_flag_off_and_deficit():
    position, account = open_position()
    account = replace(account, deficit_usd=D("5"))
    for effect, contracts in ((PositionEffect.CLOSE, "10"), (PositionEffect.REDUCE, "4")):
        decision = evaluate_futures_risk(ctx(
            request=req(PositionSide.LONG, effect, contracts),
            permissions=default_permissions(AGENT),
            limits=FuturesRiskLimits(execution_enabled=False),
            agent_status="paused",
            lifecycle_state="RETIRED",
            execution_halted=True,
            account=account,
            position=position,
            spot_market_value_usd=D("100000"),
        ))
        assert decision.approved, decision.reason
        assert decision.reason == "reduce_approved"
        assert decision.approved_contracts == D(contracts)


def test_reduce_deferred_without_fresh_book_or_fx():
    position, account = open_position(PositionSide.SHORT)
    close = req(PositionSide.SHORT, PositionEffect.CLOSE, "10")
    stale = quote(at=NOW - timedelta(seconds=31))
    for overrides in (
        {"quote": stale},
        {"quote": None},
        {"fx": None},
        {"fx": replace(FX, observed_at=NOW - timedelta(seconds=60))},
    ):
        decision = evaluate_futures_risk(ctx(request=close, position=position, account=account, **overrides))
        assert not decision.approved
        assert decision.reason == "reduce_deferred_no_fresh_quote"
        assert decision.approved_contracts == 0
    # 20 s old is within the reduce limit (30 s) though beyond the entry limit (10 s).
    decision = evaluate_futures_risk(ctx(request=close, position=position, account=account, quote=quote(at=NOW - timedelta(seconds=20))))
    assert decision.approved, decision.reason


def test_reduce_deferred_without_liquidity_and_without_terms():
    position, account = open_position()
    close = req(PositionSide.LONG, PositionEffect.CLOSE, "10")
    decision = evaluate_futures_risk(ctx(request=close, position=position, account=account, quote=quote(bids=())))
    assert decision.reason == "reduce_deferred_no_liquidity"
    decision = evaluate_futures_risk(ctx(request=close, position=position, account=account, terms=None))
    assert decision.reason == "reduce_deferred_contract_terms_missing"


def test_reduce_never_reverses_or_exceeds():
    position, account = open_position()
    decision = evaluate_futures_risk(ctx(request=req(PositionSide.SHORT, PositionEffect.CLOSE, "10"), position=position, account=account))
    assert decision.reason == "position_side_mismatch"
    decision = evaluate_futures_risk(ctx(request=req(PositionSide.LONG, PositionEffect.REDUCE, "11"), position=position, account=account))
    assert decision.reason == "reduce_exceeds_position"
    decision = evaluate_futures_risk(ctx(request=req(PositionSide.LONG, PositionEffect.CLOSE, "10")))
    assert decision.reason == "no_open_position"


def test_open_on_existing_position_refused_by_dry_run():
    position, account = open_position()
    decision = evaluate_futures_risk(ctx(request=req(PositionSide.SHORT), position=position, account=account))
    assert decision.reason == "open_requires_flat_position"


def test_spot_symbol_refused():
    decision = evaluate_futures_risk(ctx(request=replace(req(), symbol="BTC/USD")))
    assert decision.reason == "spot_symbol_on_futures"


def test_decisions_are_deterministic():
    assert evaluate_futures_risk(ctx()) == evaluate_futures_risk(ctx())
