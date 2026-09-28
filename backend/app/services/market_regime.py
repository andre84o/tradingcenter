from decimal import Decimal
from typing import Any


ZERO = Decimal("0")
ONE_HUNDRED = Decimal("100")


def _d(value: Any, default: str = "0") -> Decimal:
    try:
        return Decimal(str(value))
    except Exception:
        return Decimal(default)


def _snapshot(
    snapshots: dict[Any, dict[str, Any]],
    interval: int,
) -> dict[str, Any]:
    value = snapshots.get(interval)
    if value is None:
        value = snapshots.get(str(interval))
    return value if isinstance(value, dict) else {}


def _first_snapshot(
    snapshots: dict[Any, dict[str, Any]],
    intervals: tuple[int, ...],
) -> tuple[int | None, dict[str, Any]]:
    for interval in intervals:
        value = _snapshot(snapshots, interval)
        if value:
            return interval, value
    return None, {}


def _bias(snapshot: dict[str, Any]) -> str:
    value = str(snapshot.get("bias") or "neutral").strip().lower()
    return value if value in {"bullish", "neutral", "bearish"} else "neutral"


def _atr_pct(snapshot: dict[str, Any]) -> Decimal | None:
    close = _d(snapshot.get("close_price"))
    atr = _d(snapshot.get("atr_14"))
    if close <= ZERO or atr < ZERO:
        return None
    return (atr / close) * ONE_HUNDRED


def classify_point_in_time_regime(
    snapshots: dict[Any, dict[str, Any]],
) -> dict[str, Any]:
    """Classify only from snapshots already closed at the decision time."""

    local_tf, local = _first_snapshot(
        snapshots,
        (60, 15, 5, 1),
    )
    macro_tf, macro = _first_snapshot(
        snapshots,
        (240, 1440),
    )

    local_bias = _bias(local)
    macro_bias = _bias(macro) if macro else None

    if macro_bias is None:
        if local_bias == "neutral":
            regime = "ranging"
        else:
            regime = "mixed"
    elif local_bias == "bullish" and macro_bias == "bullish":
        regime = "trending_up"
    elif local_bias == "bearish" and macro_bias == "bearish":
        regime = "trending_down"
    elif local_bias == "neutral" and macro_bias == "neutral":
        regime = "ranging"
    else:
        regime = "mixed"

    local_atr_pct = _atr_pct(local)
    macro_atr_pct = _atr_pct(macro) if macro else None

    return {
        "regime": regime,
        "local_timeframe_minutes": local_tf,
        "macro_timeframe_minutes": macro_tf,
        "local_bias": local_bias,
        "macro_bias": macro_bias,
        "local_atr_pct": (
            str(local_atr_pct)
            if local_atr_pct is not None
            else None
        ),
        "macro_atr_pct": (
            str(macro_atr_pct)
            if macro_atr_pct is not None
            else None
        ),
        "local_volatility_20_pct": (
            str(local.get("volatility_20_pct"))
            if local.get("volatility_20_pct") is not None
            else None
        ),
        "macro_volatility_20_pct": (
            str(macro.get("volatility_20_pct"))
            if macro.get("volatility_20_pct") is not None
            else None
        ),
        "local_momentum_10_pct": (
            str(local.get("momentum_10_pct"))
            if local.get("momentum_10_pct") is not None
            else None
        ),
        "macro_momentum_10_pct": (
            str(macro.get("momentum_10_pct"))
            if macro.get("momentum_10_pct") is not None
            else None
        ),
        "point_in_time_only": True,
    }
