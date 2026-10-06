from __future__ import annotations

from decimal import Decimal
from typing import Any, Callable


EntryGate = Callable[[dict[str, Any]], bool]


def _d(value: Any, default: str = "0") -> Decimal:
    try:
        return Decimal(str(value))
    except Exception:
        return Decimal(default)


def _snapshot(
    context: dict[str, Any],
    interval: int,
) -> dict[str, Any]:
    snapshots = context.get("snapshots") or {}
    item = (
        snapshots.get(interval)
        or snapshots.get(str(interval))
        or {}
    )
    return item if isinstance(item, dict) else {}


def _ema_ready(snapshot: dict[str, Any]) -> bool:
    return snapshot.get("ema_200_warmup_complete") is True


def _positive(snapshot: dict[str, Any], field: str) -> bool:
    return _d(snapshot.get(field)) > 0


def _volume_confirmed(snapshot: dict[str, Any]) -> bool:
    return _d(snapshot.get("volume_ratio_20")) >= Decimal("1")


def _support_confirmed(snapshot: dict[str, Any]) -> bool:
    strength = _d(snapshot.get("nearest_support_strength"))
    distance = _d(
        snapshot.get("nearest_support_distance_pct"),
        "999",
    )
    return (
        strength >= Decimal("70")
        and distance <= Decimal("1")
    )


def _momentum_gate(context: dict[str, Any]) -> bool:
    for interval in (5, 15):
        snapshot = _snapshot(context, interval)
        breakout_confirmed = (
            snapshot.get("bollinger_breakout_up") is True
            or snapshot.get("breakout_retest_confirmation") is True
        )
        if (
            breakout_confirmed
            and _volume_confirmed(snapshot)
            and _positive(snapshot, "macd_histogram")
            and _positive(snapshot, "ema_200_distance_pct")
            and _positive(snapshot, "momentum_10_pct")
            and _d(snapshot.get("rsi_14")) >= Decimal("50")
            and _ema_ready(snapshot)
        ):
            return True
    return False


def _balanced_gate(context: dict[str, Any]) -> bool:
    snapshot = _snapshot(context, 15)
    close = _d(snapshot.get("close_price"))
    vwap = _d(snapshot.get("vwap_20"))
    return (
        snapshot.get("rsi_divergence") == "bullish"
        and close > 0
        and vwap > 0
        and close <= vwap
        and _support_confirmed(snapshot)
        and _ema_ready(snapshot)
    )


def _news_gate(context: dict[str, Any]) -> bool:
    event_context = context.get("event_context")
    if not isinstance(event_context, dict):
        return False
    if event_context.get("active") is not True:
        return False

    snapshot = _snapshot(context, 5)
    close = _d(snapshot.get("close_price"))
    vwap = _d(snapshot.get("vwap_20"))
    return (
        snapshot.get("atr_expansion") is True
        and snapshot.get("fair_value_gap") == "bullish"
        and _volume_confirmed(snapshot)
        and _positive(snapshot, "macd_histogram")
        and close >= vwap > 0
        and _ema_ready(snapshot)
    )


def _conservative_gate(context: dict[str, Any]) -> bool:
    for interval in (15, 60):
        snapshot = _snapshot(context, interval)
        if (
            snapshot.get("liquidity_sweep_reclaim") is True
            and _volume_confirmed(snapshot)
            and _positive(snapshot, "macd_histogram")
            and _support_confirmed(snapshot)
            and _ema_ready(snapshot)
        ):
            return True
    return False


def _macro_gate(context: dict[str, Any]) -> bool:
    for interval in (60, 240, 1440):
        snapshot = _snapshot(context, interval)
        if (
            snapshot.get("market_structure_shift_bullish") is True
            and _positive(snapshot, "macd_histogram")
            and _positive(snapshot, "ema_200_distance_pct")
            and _ema_ready(snapshot)
        ):
            return True
    return False


def build_agent_strategy_research_entry_gate(
    lineage: str,
) -> EntryGate:
    normalized = str(lineage or "").strip().lower()
    gates: dict[str, EntryGate] = {
        "momentum-day": _momentum_gate,
        "balanced-day": _balanced_gate,
        "news-reactive-day": _news_gate,
        "conservative-day": _conservative_gate,
        "macro-swing": _macro_gate,
    }
    try:
        return gates[normalized]
    except KeyError as exc:
        raise ValueError(
            f"Unknown seed-agent research lineage: {lineage}"
        ) from exc
