from decimal import Decimal

import pytest

from app.domain.trading import MarketType, PositionSide
from app.services.trading_permissions import (
    FUTURES_LEVERAGE_HARD_CAP,
    AgentTradingPermissions,
    TradingPermissionError,
    default_permissions,
    evaluate_trading_permission,
    is_futures_symbol,
    permissions_from_row,
)

AGENT = "00000000-0000-0000-0000-000000000001"
ROW = {
    "agent_id": AGENT,
    "futures_enabled": True,
    "allowed_market_types": ["SPOT", "FUTURES"],
    "allowed_directions": ["LONG", "SHORT"],
    "allowed_futures_symbols": ["BTC/USD:XPERP"],
    "max_leverage": "2",
    "max_position_notional_usd": "50",
    "max_margin_utilization_pct": "0.25",
    "version": 3,
}


def futures(permissions, side=PositionSide.SHORT, symbol="BTC/USD:XPERP", **kwargs):
    kwargs.setdefault("leverage", Decimal("1"))
    kwargs.setdefault("resulting_notional_usd", Decimal("10"))
    return evaluate_trading_permission(
        permissions,
        market_type=MarketType.FUTURES,
        position_side=side,
        symbol=symbol,
        reduces_exposure=kwargs.pop("reduces_exposure", False),
        **kwargs,
    )


def test_missing_row_keeps_todays_spot_long_only_behaviour():
    permissions = permissions_from_row(AGENT, None)
    assert permissions == default_permissions(AGENT)
    assert not permissions.futures_enabled
    assert permissions.allowed_market_types == {MarketType.SPOT}
    assert permissions.allowed_directions == {PositionSide.LONG}
    spot = evaluate_trading_permission(
        permissions,
        market_type=MarketType.SPOT,
        position_side=PositionSide.LONG,
        symbol="BTC/USD",
        reduces_exposure=False,
    )
    assert spot.allowed and spot.reason == "spot_long_allowed"


def test_agent_without_futures_permission_is_blocked():
    decision = futures(default_permissions(AGENT), side=PositionSide.LONG)
    assert not decision.allowed
    assert decision.reason == "futures_not_enabled"


def test_full_permission_allows_short_within_limits():
    decision = futures(permissions_from_row(AGENT, ROW))
    assert decision.allowed and decision.reason == "futures_allowed"
    assert decision.snapshot["permissions"]["version"] == 3


@pytest.mark.parametrize(
    ("change", "kwargs", "reason"),
    [
        ({"allowed_directions": ["LONG"], "allowed_market_types": ["FUTURES"]}, {}, "direction_not_allowed"),
        ({}, {"symbol": "ETH/USD:XPERP"}, "instrument_not_allowed"),
        ({}, {"leverage": Decimal("2.5")}, "leverage_above_permission"),
        ({}, {"leverage": Decimal("0.5")}, "leverage_below_one"),
        ({}, {"resulting_notional_usd": Decimal("50.01")}, "notional_above_permission"),
        ({}, {"leverage": None}, "futures_risk_inputs_missing"),
        ({}, {"symbol": "BTC/USD"}, "spot_symbol_on_futures"),
    ],
)
def test_futures_entries_must_match_permission_exactly(change, kwargs, reason):
    decision = futures(permissions_from_row(AGENT, {**ROW, **change}), **kwargs)
    assert not decision.allowed
    assert decision.reason == reason


def test_reducing_is_allowed_even_after_permission_is_revoked():
    decision = futures(default_permissions(AGENT), reduces_exposure=True)
    assert decision.allowed and decision.reason == "reduce_allowed"


def test_spot_short_and_futures_symbols_on_spot_are_refused():
    permissions = permissions_from_row(AGENT, ROW)
    short = evaluate_trading_permission(
        permissions, market_type=MarketType.SPOT, position_side=PositionSide.SHORT,
        symbol="BTC/USD", reduces_exposure=False,
    )
    assert short.reason == "spot_short_not_supported"
    mixed = evaluate_trading_permission(
        permissions, market_type=MarketType.SPOT, position_side=PositionSide.LONG,
        symbol="BTC/USD:XPERP", reduces_exposure=False,
    )
    assert mixed.reason == "futures_symbol_on_spot"


def test_leverage_hard_cap_cannot_be_exceeded_by_a_record():
    assert FUTURES_LEVERAGE_HARD_CAP == Decimal("3")
    with pytest.raises(TradingPermissionError):
        permissions_from_row(AGENT, {**ROW, "max_leverage": "3.5"})


@pytest.mark.parametrize(
    "change",
    [
        {"allowed_market_types": ["SPOT"], "allowed_directions": ["SHORT"], "futures_enabled": False},
        {"allowed_futures_symbols": []},
        {"max_position_notional_usd": None},
        {"max_margin_utilization_pct": None},
        {"max_margin_utilization_pct": "1.5"},
        {"allowed_futures_symbols": ["BTC/USD"]},
        {"allowed_directions": ["SIDEWAYS"]},
        {"agent_id": "00000000-0000-0000-0000-000000000002"},
    ],
)
def test_malformed_rows_raise_instead_of_widening(change):
    with pytest.raises(TradingPermissionError):
        permissions_from_row(AGENT, {**ROW, **change})


def test_permissions_never_read_a_genome():
    # The evaluation has no genome or AI input: a genome claiming futures
    # rights has no way in.
    import inspect

    from app.services import trading_permissions

    source = inspect.getsource(trading_permissions.evaluate_trading_permission)
    assert "genome" not in source
    assert "genome" not in inspect.signature(AgentTradingPermissions).parameters


def test_futures_symbol_shape():
    assert is_futures_symbol("BTC/USD:XPERP")
    assert not is_futures_symbol("BTC/USD")
    assert not is_futures_symbol(" BTC/USD:XPERP")
