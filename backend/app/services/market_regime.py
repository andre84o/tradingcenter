from decimal import Decimal
from math import sqrt
from typing import Any


ZERO = Decimal("0")
ONE = Decimal("1")
ONE_HUNDRED = Decimal("100")

MARKET_REGIME_VERSION = "market-regime-v2"
LOCAL_DIRECTION_TIMEFRAMES = (60, 15, 5, 1)
MACRO_DIRECTION_TIMEFRAMES = (240, 1440)
LOCAL_VOLATILITY_TIMEFRAMES = (5, 15, 60)
BASELINE_VOLATILITY_TIMEFRAMES = (240, 1440)

# These thresholds describe short-horizon volatility relative to the
# higher-timeframe baseline after square-root-of-time normalization.
# They are metadata thresholds only. They are not trading-entry gates.
VOLATILITY_COMPRESSION_RATIO = Decimal("0.75")
VOLATILITY_EXPANSION_RATIO = Decimal("1.35")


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
    value = str(
        snapshot.get("bias") or "neutral"
    ).strip().lower()
    return (
        value
        if value in {"bullish", "neutral", "bearish"}
        else "neutral"
    )


def _atr_pct(snapshot: dict[str, Any]) -> Decimal | None:
    close = _d(snapshot.get("close_price"))
    atr = _d(snapshot.get("atr_14"))
    if close <= ZERO or atr < ZERO:
        return None
    return (atr / close) * ONE_HUNDRED


def _consensus(
    snapshots: dict[Any, dict[str, Any]],
    intervals: tuple[int, ...],
) -> tuple[str | None, list[int]]:
    votes: list[str] = []
    used: list[int] = []

    for interval in intervals:
        snapshot = _snapshot(snapshots, interval)
        if not snapshot:
            continue
        votes.append(_bias(snapshot))
        used.append(interval)

    if not votes:
        return None, used

    directional = {
        vote
        for vote in votes
        if vote in {"bullish", "bearish"}
    }
    if len(directional) > 1:
        return "mixed", used
    if directional:
        return next(iter(directional)), used
    return "neutral", used


def _normalized_volatility(
    snapshot: dict[str, Any],
    interval_minutes: int,
) -> Decimal | None:
    raw = snapshot.get("volatility_20_pct")
    if raw is None:
        return None

    value = _d(raw, "-1")
    if value < ZERO or interval_minutes <= 0:
        return None

    scale = Decimal(str(sqrt(interval_minutes)))
    if scale <= ZERO:
        return None
    return value / scale


def _mean(values: list[Decimal]) -> Decimal | None:
    if not values:
        return None
    return sum(values, ZERO) / Decimal(len(values))


def _volatility_state(
    snapshots: dict[Any, dict[str, Any]],
) -> tuple[
    str,
    Decimal | None,
    list[int],
    list[int],
]:
    local_values: list[Decimal] = []
    baseline_values: list[Decimal] = []
    local_used: list[int] = []
    baseline_used: list[int] = []

    for interval in LOCAL_VOLATILITY_TIMEFRAMES:
        value = _normalized_volatility(
            _snapshot(snapshots, interval),
            interval,
        )
        if value is None:
            continue
        local_values.append(value)
        local_used.append(interval)

    for interval in BASELINE_VOLATILITY_TIMEFRAMES:
        value = _normalized_volatility(
            _snapshot(snapshots, interval),
            interval,
        )
        if value is None:
            continue
        baseline_values.append(value)
        baseline_used.append(interval)

    local_mean = _mean(local_values)
    baseline_mean = _mean(baseline_values)
    if (
        local_mean is None
        or baseline_mean is None
        or baseline_mean <= ZERO
    ):
        return (
            "unknown",
            None,
            local_used,
            baseline_used,
        )

    ratio = local_mean / baseline_mean
    if ratio <= VOLATILITY_COMPRESSION_RATIO:
        state = "compressed"
    elif ratio >= VOLATILITY_EXPANSION_RATIO:
        state = "expanded"
    else:
        state = "normal"

    return state, ratio, local_used, baseline_used


def _directional_regime(
    *,
    local_consensus: str | None,
    macro_consensus: str | None,
) -> str:
    if macro_consensus is None:
        return (
            "ranging"
            if local_consensus in {None, "neutral"}
            else "mixed"
        )

    if (
        local_consensus == "bullish"
        and macro_consensus == "bullish"
    ):
        return "trending_up"
    if (
        local_consensus == "bearish"
        and macro_consensus == "bearish"
    ):
        return "trending_down"
    if (
        local_consensus in {None, "neutral"}
        and macro_consensus == "neutral"
    ):
        return "ranging"
    return "mixed"


def _primary_regime(
    *,
    directional_regime: str,
    volatility_state: str,
) -> str:
    if directional_regime == "trending_up":
        return "trend_up"
    if directional_regime == "trending_down":
        return "trend_down"
    if directional_regime == "mixed":
        return "transition"

    if volatility_state == "expanded":
        return "volatile"
    if volatility_state == "compressed":
        return "low_volatility"
    return "range"


def classify_point_in_time_regime(
    snapshots: dict[Any, dict[str, Any]],
) -> dict[str, Any]:
    """Build deterministic regime metadata from already-closed snapshots.

    The classifier is deliberately descriptive. It does not change a strategy
    score, permit an entry, or block a trade. That separation lets backtests,
    PAPER decisions and later learning code compare strategy performance by
    regime without silently changing the current trading behavior.
    """

    local_tf, local = _first_snapshot(
        snapshots,
        LOCAL_DIRECTION_TIMEFRAMES,
    )
    macro_tf, macro = _first_snapshot(
        snapshots,
        MACRO_DIRECTION_TIMEFRAMES,
    )

    local_bias = _bias(local)
    macro_bias = _bias(macro) if macro else None
    local_consensus, local_used = _consensus(
        snapshots,
        LOCAL_DIRECTION_TIMEFRAMES,
    )
    macro_consensus, macro_used = _consensus(
        snapshots,
        MACRO_DIRECTION_TIMEFRAMES,
    )

    regime = _directional_regime(
        local_consensus=local_consensus,
        macro_consensus=macro_consensus,
    )
    (
        volatility_state,
        volatility_ratio,
        volatility_local_used,
        volatility_baseline_used,
    ) = _volatility_state(snapshots)

    local_atr_pct = _atr_pct(local)
    macro_atr_pct = _atr_pct(macro) if macro else None

    return {
        "version": MARKET_REGIME_VERSION,
        # Compatibility field used by existing historical diagnostics.
        "regime": regime,
        # New six-state learning/research label.
        "primary_regime": _primary_regime(
            directional_regime=regime,
            volatility_state=volatility_state,
        ),
        "directional_state": regime,
        "volatility_state": volatility_state,
        "volatility_ratio": (
            str(volatility_ratio)
            if volatility_ratio is not None
            else None
        ),
        "local_consensus": local_consensus,
        "macro_consensus": macro_consensus,
        "trend_agreement": (
            local_consensus == macro_consensus
            and local_consensus in {"bullish", "bearish"}
        ),
        "local_timeframes_used": local_used,
        "macro_timeframes_used": macro_used,
        "volatility_local_timeframes_used": (
            volatility_local_used
        ),
        "volatility_baseline_timeframes_used": (
            volatility_baseline_used
        ),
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
        "decision_effect": "metadata_only",
    }
