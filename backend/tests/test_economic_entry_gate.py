from decimal import Decimal

import pytest

from app.services.directional_swing_research import round_trip_friction_pct
from app.services.economic_entry_gate import (
    DEFAULT_ECONOMIC_ENTRY_GATE,
    ECONOMIC_ENTRY_GATE_V1,
    evaluate_economic_entry_gate,
)


def _context(resistance_15m: str | None, *, atr: str = "600") -> dict:
    return {
        "5": {
            "nearest_resistance": None,
            "nearest_resistance_distance_pct": None,
        },
        "15": {
            "nearest_resistance": resistance_15m,
            "nearest_resistance_strength": "60",
        },
        "60": {"atr_14": atr, "close_price": "60000"},
    }


def _evaluate(context: dict, **config) -> dict:
    return evaluate_economic_entry_gate(
        quant_symbol_context=context,
        market_price="60000",
        fee_bps="40",
        slippage_bps="5",
        config={**DEFAULT_ECONOMIC_ENTRY_GATE, **config},
    )


def test_friction_reuses_paper_round_trip_semantics() -> None:
    result = _evaluate(_context("61200"))
    expected = round_trip_friction_pct(
        direction="long",
        market_price=Decimal("60000"),
        fee_bps=Decimal("40"),
        slippage_bps=Decimal("5"),
    )

    assert Decimal(result["round_trip_friction_pct"]) == expected.quantize(
        Decimal("0.00000001")
    )
    assert Decimal("0.89") < expected < Decimal("0.92")


def test_blocks_when_room_does_not_cover_friction_plus_margin() -> None:
    # 1.0% room < ~0.90% friction + 0.30% margin.
    result = _evaluate(_context("60600"))

    assert result["passed"] is False
    assert result["reason"] == "insufficient_economic_room"
    assert result["room_source"] == "resistance_15m"
    assert Decimal(result["economic_margin_pct"]) < 0


def test_passes_when_room_covers_friction_plus_margin() -> None:
    result = _evaluate(_context("61200"))

    assert result["passed"] is True
    assert Decimal(result["available_upside_pct"]) == Decimal("2.00000000")
    assert result["authority"] == {
        "paper": False,
        "risk_guard": False,
        "live": False,
    }


def test_resistance_below_decision_price_is_not_room() -> None:
    result = _evaluate(_context("59000"), missing_room_policy="block")

    assert result["passed"] is False
    assert result["reason"] == "missing_room_evidence"


def test_atr_fallback_is_explicit_and_fails_closed_without_atr() -> None:
    fallback = _evaluate(_context(None, atr="900"))
    assert fallback["room_source"] == "atr_60m_fallback"
    assert Decimal(fallback["available_upside_pct"]) == Decimal("1.50000000")
    assert fallback["passed"] is True

    missing = _evaluate({"60": {}})
    assert missing["passed"] is False
    assert missing["reason"] == "missing_room_evidence"


def test_expected_slippage_override_raises_required_room() -> None:
    base = _evaluate(_context("61200"))
    stressed = _evaluate(_context("61200"), expected_slippage_bps="25")

    assert Decimal(stressed["required_upside_pct"]) > Decimal(
        base["required_upside_pct"]
    )
    assert stressed["expected_slippage_bps"] == "25"


def test_unknown_version_and_invalid_config_fail_closed() -> None:
    with pytest.raises(ValueError):
        _evaluate(_context("61200"), version="economic-entry-gate-v0")
    with pytest.raises(ValueError):
        _evaluate(_context("61200"), safety_margin_pct="-0.1")
    assert DEFAULT_ECONOMIC_ENTRY_GATE["version"] == ECONOMIC_ENTRY_GATE_V1


def test_missing_price_fails_closed() -> None:
    result = evaluate_economic_entry_gate(
        quant_symbol_context=_context("61200"),
        market_price=None,
        fee_bps="40",
        slippage_bps="5",
    )

    assert result["passed"] is False
    assert result["reason"] == "missing_price_or_friction_inputs"
