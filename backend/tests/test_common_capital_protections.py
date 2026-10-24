"""P3: one free-capital rule and the existing protections on futures adds.

docs/multi-venue-inventory.md, "Gemensamt kapital och skydd (P3)". A SPOT
BUY sees the agent's unrealized futures loss, the futures notional on the
same underlying asset and the agent's SPOT + FUTURES cap; a futures add
passes the same entry protections as a SPOT BUY (daily loss, drawdown,
cooldown, lifecycle/PROBATION, colony exposure). Nothing is raised, and an
agent without futures positions sees exactly the old numbers.
"""
import asyncio
from datetime import timedelta
from decimal import Decimal
from types import SimpleNamespace

import pytest

from app.domain.models import TradeAction
from app.domain.trading import PositionEffect
from app.services.futures_paper_types import (
    FuturesAccountState,
    RejectCode,
    SpotExposure,
)
from app.services.paper_capital import (
    account_free_cash_usd,
    free_cash_usd,
    underlying_asset,
)
from app.services.risk import (
    RECOVERY_RISK_POLICY_VERSION,
    evaluate_entry_protections,
    evaluate_risk,
)
from app.workers import colony as colony_worker
from tests.test_futures_risk_guard import (
    NOW,
    SYMBOL,
    check,
    entry_context,
    facts,
    plan,
    request,
)

D = Decimal


# The one free-capital rule -----------------------------------------------------

def test_free_cash_without_futures_is_exactly_the_cash_balance():
    assert free_cash_usd(cash_balance_usd=D("123.45")) == D("123.45")
    assert account_free_cash_usd({"cash_balance_usd": "50"}) == D("50")


def test_free_cash_subtracts_margin_deficit_and_futures_loss_only():
    assert free_cash_usd(
        cash_balance_usd=D("1000"),
        reserved_margin_usd=D("300"),
        insolvency_deficit_usd=D("50"),
        futures_unrealized_pnl_usd=D("-100"),
    ) == D("550")
    # A futures gain is never usable cash.
    assert free_cash_usd(
        cash_balance_usd=D("1000"), futures_unrealized_pnl_usd=D("500")
    ) == D("1000")
    assert free_cash_usd(
        cash_balance_usd=D("100"), futures_unrealized_pnl_usd=D("-500")
    ) == D("0")


def test_futures_account_state_uses_the_same_rule():
    state = FuturesAccountState(
        agent_id="a",
        cash_balance_usd=D("1000"),
        reserved_margin_usd=D("300"),
        realized_pnl_usd=D("0"),
        insolvency_deficit_usd=D("50"),
    )
    assert state.free_cash_usd == account_free_cash_usd({
        "cash_balance_usd": "1000",
        "reserved_margin_usd": "300",
        "insolvency_deficit_usd": "50",
    }) == D("650")


@pytest.mark.parametrize(
    "symbol",
    ["BTC/USD", "BTC/USD:XPERP", "XBT/USD", "BTC/USDC", "btc/usd"],
)
def test_underlying_asset_joins_spot_and_futures(symbol):
    assert underlying_asset(symbol) == "BTC"
    assert underlying_asset("ETH/USD:XPERP") == "ETH"


# SPOT BUY sees futures ----------------------------------------------------------

def _buy(**overrides):
    return evaluate_risk(
        action=TradeAction.BUY,
        confidence=D("0.90"),
        context=entry_context(
            genome={
                "min_confidence": 0.30,
                "risk_per_trade_pct": 0.01,
                "max_position_pct": 0.20,
                "stop_loss_pct": 0.02,
                "cooldown_minutes": 30,
            },
            market_price_usd=D("100"),
            **overrides,
        ),
        fee_bps=D("0"),
    )


def test_spot_buy_without_futures_is_unchanged():
    baseline = _buy()
    neutral = _buy(
        futures_valuation_unavailable=False,
        same_underlying_futures_notional_usd=D("0"),
        agent_combined_exposure_usd=D("0"),
        agent_max_combined_exposure_pct=D("0"),
    )
    assert baseline.approved and neutral.approved
    assert neutral.approved_notional_usd == baseline.approved_notional_usd
    assert "agent_combined_exposure" not in neutral.audit_snapshot


def test_futures_notional_on_the_same_asset_uses_max_position_pct():
    # 20 % of 10 000 = 2 000 per asset; 1 500 already in BTC futures.
    approval = _buy(same_underlying_futures_notional_usd=D("1500"))
    assert approval.approved
    assert approval.approved_notional_usd == D("500")
    assert _buy(same_underlying_futures_notional_usd=D("2000")).approved is False


def test_unvalued_futures_loss_blocks_a_spot_buy_but_never_an_exit():
    assert _buy(futures_valuation_unavailable=True).reason == (
        "futures_valuation_unavailable"
    )
    exit_approval = evaluate_risk(
        action=TradeAction.SELL,
        confidence=D("0.10"),
        context=entry_context(
            position_quantity=D("1"),
            market_price_usd=D("100"),
            futures_valuation_unavailable=True,
        ),
    )
    assert exit_approval.approved


def test_spot_buy_respects_the_agents_combined_cap():
    blocked = _buy(
        agent_combined_exposure_usd=D("9900"),
        agent_max_combined_exposure_pct=D("1.0"),
    )
    assert blocked.reason == "agent_combined_exposure_cap"
    allowed = _buy(
        agent_combined_exposure_usd=D("5000"),
        agent_max_combined_exposure_pct=D("1.0"),
    )
    assert allowed.approved
    assert allowed.audit_snapshot["agent_combined_exposure"]["cap_usd"] == "10000.0"


# Entry protections ----------------------------------------------------------------

@pytest.mark.parametrize(
    "overrides, reason",
    [
        ({"last_trade_at": NOW - timedelta(minutes=5)}, "trade_cooldown"),
        (
            {"net_equity_usd": D("7000"), "genome": {"max_drawdown_pct": 0.20}},
            "max_drawdown_guard",
        ),
        (
            {
                "colony_starting_net_equity_usd": D("1000"),
                "colony_current_net_equity_usd": D("900"),
                "colony_max_daily_loss_pct": D("0.05"),
            },
            "colony_daily_loss_guard",
        ),
        (
            {
                "colony_current_net_equity_usd": D("1000"),
                "colony_total_exposure_usd": D("550"),
                "colony_max_total_exposure_pct": D("0.60"),
            },
            "colony_total_exposure_guard",
        ),
        (
            {
                "risk_policy_version": RECOVERY_RISK_POLICY_VERSION,
                "lifecycle_state": "RETIRED",
            },
            "lifecycle_no_new_entry",
        ),
        ({"agent_status": "paused"}, "agent_not_active"),
    ],
)
def test_entry_protections_block_like_the_spot_guard(overrides, reason):
    protection = evaluate_entry_protections(
        context=entry_context(**overrides),
        added_notional_usd=D("100"),
        now=NOW,
    )
    assert protection.reason == reason
    assert protection.sizing_cap == D("0")


def test_probation_scales_like_the_recovery_policy():
    protection = evaluate_entry_protections(
        context=entry_context(
            risk_policy_version=RECOVERY_RISK_POLICY_VERSION,
            lifecycle_state="PROBATION",
        ),
        added_notional_usd=D("100"),
        now=NOW,
    )
    assert protection.allowed
    assert protection.sizing_cap == D("0.25")
    legacy = evaluate_entry_protections(
        context=entry_context(), added_notional_usd=D("100"), now=NOW
    )
    assert legacy.sizing_cap == D("1")


# Futures adds -------------------------------------------------------------------

def test_futures_add_needs_its_entry_protections():
    assert check(plan(), entry_context=None).reason == (
        RejectCode.ENTRY_PROTECTIONS_MISSING
    )


def test_futures_add_respects_the_cooldown():
    decision = check(
        plan(),
        entry_context=entry_context(last_trade_at=NOW - timedelta(minutes=1)),
    )
    assert decision.reason == "trade_cooldown"
    assert decision.snapshot["entry_protections"]["peak_drawdown_pct"] == "0"


def test_futures_add_respects_drawdown_and_daily_loss():
    assert check(
        plan(),
        entry_context=entry_context(net_equity_usd=D("7000")),
    ).reason == "max_drawdown_guard"
    assert check(
        plan(),
        entry_context=entry_context(
            colony_starting_net_equity_usd=D("1000"),
            colony_current_net_equity_usd=D("900"),
            colony_max_daily_loss_pct=D("0.05"),
        ),
    ).reason == "colony_daily_loss_guard"


def test_futures_add_counts_toward_colony_exposure():
    # 1 000 new notional on a colony at 9 500 / 10 000.
    decision = check(
        plan(),
        entry_context=entry_context(
            colony_current_net_equity_usd=D("10000"),
            colony_total_exposure_usd=D("9500"),
            colony_max_total_exposure_pct=D("1.0"),
        ),
    )
    assert decision.reason == "colony_total_exposure_guard"


def test_probation_shrinks_the_futures_position_cap():
    # 1 000 notional fits 20 % of 10 000 ACTIVE, not 25 % of that.
    assert check(plan()).approved
    decision = check(
        plan(),
        entry_context=entry_context(
            risk_policy_version=RECOVERY_RISK_POLICY_VERSION,
            lifecycle_state="PROBATION",
        ),
    )
    assert decision.reason == RejectCode.POSITION_NOTIONAL_CAP
    assert decision.snapshot["caps"]["entry_sizing_cap"] == "0.25"


def test_spot_on_the_same_asset_counts_toward_the_futures_cap():
    # 1 000 futures + 1 500 BTC SPOT > 2 000; ETH SPOT does not count.
    same = check(
        plan(),
        spot_exposure=SpotExposure(
            gross_notional_usd=D("1500"), by_underlying={"BTC": D("1500")}
        ),
    )
    assert same.reason == RejectCode.POSITION_NOTIONAL_CAP
    other = check(
        plan(),
        spot_exposure=SpotExposure(
            gross_notional_usd=D("1500"), by_underlying={"ETH": D("1500")}
        ),
    )
    assert other.approved


def test_agent1_policy_has_no_futures_sizing():
    decision = check(
        plan(),
        entry_context=entry_context(
            autonomous_trader=True, genome={"strategy_type": "autonomous_trader_v1"}
        ),
    )
    assert decision.reason == RejectCode.AUTONOMOUS_POLICY_FUTURES


def test_protections_never_trap_a_position():
    for effect in (PositionEffect.REDUCE, PositionEffect.CLOSE):
        decision = check(
            plan(request(effect=effect, leverage=None), margin_delta=D("0"), reduce_only=True),
            entry_context=None,
            agent=facts(status="paused"),
        )
        assert decision.approved, decision


# Colony: the agent's futures as a SPOT entry sees them -----------------------------

def _valuation(symbol, *, notional, upnl):
    return SimpleNamespace(
        symbol=symbol,
        notional_usd=notional,
        conservative_notional_usd=D("999"),
        unrealized_pnl_usd=upnl,
    )


class _Repository:
    def __init__(self, valuations, spot=D("0")):
        self.valuations = valuations
        self.spot = spot

    async def get_futures_position_valuations(self, agent_id):
        return self.valuations

    async def get_agent_spot_exposure(self, agent_id, *, exchange):
        return SpotExposure(gross_notional_usd=self.spot)


def _capital(repository, symbol="BTC/USD"):
    return asyncio.run(colony_worker._agent_futures_capital(
        repository=repository, agent_id="a", symbol=symbol, exchange="kraken",
    ))


def test_colony_sees_nothing_without_futures():
    assert _capital(_Repository([])) == {}
    assert _capital(object()) == {}


def test_colony_futures_capital_for_a_spot_entry():
    capital = _capital(_Repository(
        [
            _valuation(SYMBOL, notional=D("1200"), upnl=D("-40")),
            _valuation("ETH/USD:XPERP", notional=None, upnl=D("10")),
        ],
        spot=D("300"),
    ))
    assert capital["futures_unrealized_pnl_usd"] == D("-30")
    assert capital["futures_valuation_unavailable"] is False
    assert capital["same_underlying_futures_notional_usd"] == D("1200")
    # 300 SPOT + 1 200 + 999 conservative (no usable mark) for ETH.
    assert capital["agent_combined_exposure_usd"] == D("2499")


def test_colony_marks_an_unvalued_futures_loss():
    capital = _capital(_Repository(
        [_valuation(SYMBOL, notional=D("1200"), upnl=None)]
    ))
    assert capital["futures_valuation_unavailable"] is True
