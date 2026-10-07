"""Economic entry gate candidate (deterministic, research/diagnostic only).

``entry_threshold`` measures signal strength, not whether the market has room
to pay for the trade. This gate asks a separate deterministic question:

    Is the realistically available upside larger than the full round-trip
    trading friction plus an explicit safety margin?

    available_upside_pct >= round_trip_friction_pct + safety_margin_pct

* ``round_trip_friction_pct`` reuses the existing PAPER fill semantics
  (``directional_swing_research.round_trip_friction_pct``): BUY slippage,
  entry fee, SELL slippage and exit fee, measured from the pre-slippage
  market reference price. ``expected_slippage_bps`` may override the PAPER
  slippage assumption, for example with execution-impact calibration
  evidence.
* ``available_upside_pct`` is the nearest valid resistance above the decision
  price across the configured timeframes (existing market-structure levels),
  rebased to the decision price. When no resistance exists the optional ATR
  fallback uses an explicit multiple of the configured timeframe's ATR; with
  ``missing_room_policy="block"`` or missing ATR the gate fails closed.

The gate has no PAPER, Risk Guard, promotion or LIVE authority. It is not
wired into runtime; it exists for replay/evidence until a separately
approved Strategy Version adopts it.
"""

from __future__ import annotations

from decimal import Decimal, InvalidOperation
from typing import Any

from app.services.directional_swing_research import (
    round_trip_friction_pct,
)

ECONOMIC_ENTRY_GATE_V1 = "economic-entry-gate-v1"

ZERO = Decimal("0")
HUNDRED = Decimal("100")

DEFAULT_ECONOMIC_ENTRY_GATE: dict[str, Any] = {
    "version": ECONOMIC_ENTRY_GATE_V1,
    "room_timeframes": [5, 15, 60],
    "min_resistance_strength": "0",
    "safety_margin_pct": "0.30",
    "expected_slippage_bps": None,
    "missing_room_policy": "atr_fallback",
    "atr_timeframe_minutes": 60,
    "atr_expected_move_multiple": "1.0",
}

_MISSING_ROOM_POLICIES = {"atr_fallback", "block"}


def _decimal(value: Any) -> Decimal | None:
    if value is None or isinstance(value, bool):
        return None
    try:
        result = Decimal(str(value))
    except (InvalidOperation, ValueError):
        return None
    if not result.is_finite():
        return None
    return result


def _snapshot(
    context: dict[Any, Any],
    interval: int,
) -> dict[str, Any]:
    value = context.get(interval)
    if value is None:
        value = context.get(str(interval))
    return value if isinstance(value, dict) else {}


def _pct(value: Decimal | None) -> str | None:
    if value is None:
        return None
    return str(value.quantize(Decimal("0.00000001")))


def normalize_economic_entry_gate_config(
    config: dict[str, Any] | None,
) -> dict[str, Any]:
    merged = {**DEFAULT_ECONOMIC_ENTRY_GATE, **(config or {})}
    if merged.get("version") != ECONOMIC_ENTRY_GATE_V1:
        raise ValueError(
            f"unsupported economic entry gate version: {merged.get('version')}"
        )
    timeframes = merged.get("room_timeframes")
    if (
        not isinstance(timeframes, (list, tuple))
        or not timeframes
        or any(int(item) <= 0 for item in timeframes)
    ):
        raise ValueError("room_timeframes must be positive minutes")
    margin = _decimal(merged.get("safety_margin_pct"))
    if margin is None or margin < ZERO:
        raise ValueError("safety_margin_pct must be non-negative")
    strength = _decimal(merged.get("min_resistance_strength"))
    if strength is None or strength < ZERO:
        raise ValueError("min_resistance_strength must be non-negative")
    if merged.get("missing_room_policy") not in _MISSING_ROOM_POLICIES:
        raise ValueError("unsupported missing_room_policy")
    multiple = _decimal(merged.get("atr_expected_move_multiple"))
    if multiple is None or multiple <= ZERO:
        raise ValueError("atr_expected_move_multiple must be positive")
    slippage = merged.get("expected_slippage_bps")
    if slippage is not None:
        parsed = _decimal(slippage)
        if parsed is None or parsed < ZERO:
            raise ValueError("expected_slippage_bps must be non-negative")
    return {
        **merged,
        "room_timeframes": [int(item) for item in timeframes],
        "atr_timeframe_minutes": int(merged["atr_timeframe_minutes"]),
    }


def _resistance_room(
    *,
    snapshot: dict[str, Any],
    market_price: Decimal,
    min_strength: Decimal,
) -> Decimal | None:
    strength = _decimal(snapshot.get("nearest_resistance_strength"))
    if strength is not None and strength < min_strength:
        return None
    if strength is None and min_strength > ZERO:
        return None
    level = _decimal(snapshot.get("nearest_resistance"))
    if level is not None and level > ZERO:
        if level <= market_price:
            # Price already trades through the snapshot's resistance; the
            # level is not overhead room at the decision price.
            return None
        return (level - market_price) / market_price * HUNDRED
    distance = _decimal(snapshot.get("nearest_resistance_distance_pct"))
    if distance is None or distance <= ZERO:
        return None
    return distance


def evaluate_economic_entry_gate(
    *,
    quant_symbol_context: dict[Any, Any] | None,
    market_price: Any,
    fee_bps: Any,
    slippage_bps: Any,
    config: dict[str, Any] | None = None,
) -> dict[str, Any]:
    gate = normalize_economic_entry_gate_config(config)
    price = _decimal(market_price)
    fee = _decimal(fee_bps)
    paper_slippage = _decimal(slippage_bps)
    expected_slippage = (
        _decimal(gate["expected_slippage_bps"])
        if gate.get("expected_slippage_bps") is not None
        else paper_slippage
    )
    base = {
        "version": ECONOMIC_ENTRY_GATE_V1,
        "decision_effect": "entry_filter_only",
        "authority": {"paper": False, "risk_guard": False, "live": False},
        "config": {
            key: (str(value) if isinstance(value, Decimal) else value)
            for key, value in gate.items()
        },
    }
    if (
        price is None
        or price <= ZERO
        or fee is None
        or expected_slippage is None
    ):
        return {
            **base,
            "passed": False,
            "reason": "missing_price_or_friction_inputs",
        }

    context = (
        quant_symbol_context
        if isinstance(quant_symbol_context, dict)
        else {}
    )
    friction = round_trip_friction_pct(
        direction="long",
        market_price=price,
        fee_bps=fee,
        slippage_bps=expected_slippage,
    )
    margin = Decimal(str(gate["safety_margin_pct"]))
    required = friction + margin

    rooms: dict[str, str | None] = {}
    valid_rooms: list[tuple[Decimal, int]] = []
    for interval in gate["room_timeframes"]:
        room = _resistance_room(
            snapshot=_snapshot(context, interval),
            market_price=price,
            min_strength=Decimal(str(gate["min_resistance_strength"])),
        )
        rooms[str(interval)] = _pct(room)
        if room is not None:
            valid_rooms.append((room, interval))

    source: str
    upside: Decimal | None
    if valid_rooms:
        upside, controlling = min(valid_rooms)
        source = f"resistance_{controlling}m"
    elif gate["missing_room_policy"] == "atr_fallback":
        atr_snapshot = _snapshot(context, gate["atr_timeframe_minutes"])
        atr = _decimal(atr_snapshot.get("atr_14"))
        close = _decimal(atr_snapshot.get("close_price")) or price
        if atr is None or atr <= ZERO or close <= ZERO:
            upside = None
            source = "missing_room_and_atr"
        else:
            upside = (
                atr
                / close
                * HUNDRED
                * Decimal(str(gate["atr_expected_move_multiple"]))
            )
            source = f"atr_{gate['atr_timeframe_minutes']}m_fallback"
    else:
        upside = None
        source = "missing_room_blocked"

    if upside is None:
        return {
            **base,
            "passed": False,
            "reason": "missing_room_evidence",
            "room_source": source,
            "room_by_timeframe_pct": rooms,
            "round_trip_friction_pct": _pct(friction),
            "safety_margin_pct": _pct(margin),
            "required_upside_pct": _pct(required),
        }

    passed = upside >= required
    return {
        **base,
        "passed": passed,
        "reason": "passed" if passed else "insufficient_economic_room",
        "room_source": source,
        "room_by_timeframe_pct": rooms,
        "available_upside_pct": _pct(upside),
        "round_trip_friction_pct": _pct(friction),
        "expected_slippage_bps": str(expected_slippage),
        "fee_bps": str(fee),
        "safety_margin_pct": _pct(margin),
        "required_upside_pct": _pct(required),
        "economic_margin_pct": _pct(upside - required),
    }
