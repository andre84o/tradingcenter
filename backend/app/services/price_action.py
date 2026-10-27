from __future__ import annotations

from typing import Any

import numpy as np
import pandas as pd

from app.services.market_structure import extract_confirmed_pivots


def _finite(value: Any, default: float = 0.0) -> float:
    try:
        parsed = float(value)
    except (TypeError, ValueError):
        return default
    return parsed if np.isfinite(parsed) else default


def _direction(open_price: float, close_price: float) -> str:
    if close_price > open_price:
        return "bullish"
    if close_price < open_price:
        return "bearish"
    return "neutral"


def _latest_run(directions: list[str]) -> int:
    if not directions:
        return 0
    latest = directions[-1]
    count = 0
    for value in reversed(directions):
        if value != latest:
            break
        count += 1
    return count


def _body_sequence_state(values: list[float]) -> str:
    if len(values) < 3:
        return "unknown"
    tail = values[-3:]
    if tail[0] < tail[1] < tail[2]:
        return "growing"
    if tail[0] > tail[1] > tail[2]:
        return "shrinking"
    if tail[0] == tail[1] == tail[2]:
        return "flat"
    return "mixed"


def _compare_pivots(
    pivots: list[dict[str, Any]],
    *,
    kind: str,
    tolerance: float,
) -> dict[str, Any]:
    values = [
        item
        for item in pivots
        if item.get("kind") == kind
    ]
    if not values:
        return {
            "latest": None,
            "previous": None,
            "higher": None,
            "lower": None,
            "equal": None,
        }

    latest = values[-1]
    if len(values) < 2:
        return {
            "latest": float(latest["price"]),
            "previous": None,
            "higher": None,
            "lower": None,
            "equal": None,
        }

    previous = values[-2]
    latest_price = float(latest["price"])
    previous_price = float(previous["price"])
    delta = latest_price - previous_price
    equal = abs(delta) <= tolerance

    return {
        "latest": latest_price,
        "previous": previous_price,
        "higher": bool(delta > tolerance),
        "lower": bool(delta < -tolerance),
        "equal": bool(equal),
    }


# Smart Money Concepts (owner decision 2026-10-27: SMC is added to the
# catalog as deterministic closed-candle features, never a replacement of
# the validated strategies; the chain decides what has an edge).
# A fair value gap is reported while unfilled and at most this many candles
# old; an order block while unbroken and born of a structure break at most
# this many candles back; the order block candle is searched this far
# before the break.
SMC_FVG_LOOKBACK = 50
SMC_ORDER_BLOCK_LOOKBACK = 100
SMC_ORDER_BLOCK_SEARCH = 20
SMC_FEATURE_KEYS = (
    "break_of_structure",
    "change_of_character",
    "structure_break_level",
    "bullish_fvg_low",
    "bullish_fvg_high",
    "bullish_fvg_age_bars",
    "price_in_bullish_fvg",
    "bearish_fvg_low",
    "bearish_fvg_high",
    "bearish_fvg_age_bars",
    "price_in_bearish_fvg",
    "bullish_order_block_low",
    "bullish_order_block_high",
    "bullish_order_block_age_bars",
    "price_in_bullish_order_block",
    "bearish_order_block_low",
    "bearish_order_block_high",
    "bearish_order_block_age_bars",
    "price_in_bearish_order_block",
    "dealing_range_low",
    "dealing_range_high",
    "equilibrium",
    "dealing_range_position_pct",
    "in_discount",
    "in_premium",
)


def _latest_known_pivot(
    pivots: list[dict[str, Any]], *, at: int, pivot_radius: int
) -> dict[str, Any] | None:
    """The newest pivot a reader at candle ``at`` already knows: a pivot at
    index i is confirmed only once ``pivot_radius`` later candles exist."""
    known = None
    for item in pivots:
        if int(item["index"]) + pivot_radius <= at:
            known = item
        else:
            break
    return known


def _structure_breaks(
    closes: np.ndarray,
    pivots: list[dict[str, Any]],
    *,
    kind: str,
    pivot_radius: int,
) -> list[tuple[int, float]]:
    """Every (candle index, level) where a close first crossed the newest
    confirmed swing of ``kind`` ('high': close above, 'low': close below).
    A swing is broken at most once; a reader at candle j only knows the
    pivots confirmed by then (no look-ahead)."""
    breaks: list[tuple[int, float]] = []
    broken: set[int] = set()
    for j in range(len(closes)):
        pivot = _latest_known_pivot(pivots, at=j, pivot_radius=pivot_radius)
        if pivot is None or int(pivot["index"]) in broken:
            continue
        level = float(pivot["price"])
        crossed = closes[j] > level if kind == "high" else closes[j] < level
        if crossed:
            broken.add(int(pivot["index"]))
            breaks.append((j, level))
    return breaks


def _unfilled_gaps(
    highs: np.ndarray, lows: np.ndarray, *, bullish: bool, lookback: int
) -> tuple[int, float, float] | None:
    """The newest fair value gap (created index, zone low, zone high) no
    later candle has traded through: a bullish gap is filled by a low at or
    below its bottom, a bearish one by a high at or above its top."""
    n = len(highs)
    for i in range(n - 1, max(1, n - lookback - 1), -1):
        if bullish:
            if lows[i] > highs[i - 2]:
                zone_low, zone_high = float(highs[i - 2]), float(lows[i])
                if all(lows[j] > zone_low for j in range(i + 1, n)):
                    return i, zone_low, zone_high
        elif highs[i] < lows[i - 2]:
            zone_low, zone_high = float(highs[i]), float(lows[i - 2])
            if all(highs[j] < zone_high for j in range(i + 1, n)):
                return i, zone_low, zone_high
    return None


def _order_block(
    opens: np.ndarray,
    highs: np.ndarray,
    lows: np.ndarray,
    closes: np.ndarray,
    breaks: list[tuple[int, float]],
    *,
    bullish: bool,
) -> tuple[int, float, float] | None:
    """The newest order block still respected: the last opposite candle
    before a structure break (a bearish candle before a close above the
    swing high, a bullish one before a close below the swing low), as
    (candle index, zone low, zone high); gone once a close leaves it on
    the far side."""
    n = len(closes)
    for j, _level in reversed(breaks):
        if j < n - SMC_ORDER_BLOCK_LOOKBACK:
            break
        for k in range(j - 1, max(-1, j - 1 - SMC_ORDER_BLOCK_SEARCH), -1):
            opposite = closes[k] < opens[k] if bullish else closes[k] > opens[k]
            if not opposite:
                continue
            zone_low, zone_high = float(lows[k]), float(highs[k])
            invalidated = (
                any(closes[m] < zone_low for m in range(k + 1, n))
                if bullish
                else any(closes[m] > zone_high for m in range(k + 1, n))
            )
            if invalidated:
                break
            return k, zone_low, zone_high
    return None


def compute_smart_money_features(
    *,
    work: pd.DataFrame,
    pivots: list[dict[str, Any]],
    tolerance: float,
    pivot_radius: int = 2,
) -> dict[str, Any]:
    """Smart Money Concepts on closed candles and the confirmed pivots.

    * ``break_of_structure`` / ``change_of_character``: the latest candle is
      the first close beyond the newest confirmed swing high (bullish) or
      swing low (bearish). A break in the direction of the previous swing
      pair (a higher high broken upward, a lower low broken downward) is a
      BOS; a break against it (a lower high broken upward, a higher low
      broken downward) is a CHoCH. ``structure_break_level`` is the swing.
    * Fair value gaps: the newest unfilled three-candle gap (zone, age,
      and whether the close sits inside it).
    * Order blocks: the last opposite candle before a structure break,
      while no close has left it on the far side.
    * Dealing range: newest confirmed swing low to swing high;
      ``dealing_range_position_pct`` puts the close in it (0 = low, 100 =
      high, outside is below 0 or above 100), ``equilibrium`` is the
      midpoint, ``in_discount`` / ``in_premium`` which half the close is in.
    Nothing here reads a candle after the one being evaluated.
    """
    opens = work["open"].to_numpy(dtype=float)
    highs = work["high"].to_numpy(dtype=float)
    lows = work["low"].to_numpy(dtype=float)
    closes = work["close"].to_numpy(dtype=float)
    n = len(closes)
    last = n - 1
    close_price = float(closes[last])
    ordered = sorted(pivots, key=lambda item: int(item["index"]))
    high_pivots = [p for p in ordered if p.get("kind") == "high"]
    low_pivots = [p for p in ordered if p.get("kind") == "low"]

    def _break_now(kind: str) -> tuple[str, float | None]:
        pivots_of_kind = high_pivots if kind == "high" else low_pivots
        breaks = _structure_breaks(
            closes, pivots_of_kind, kind=kind, pivot_radius=pivot_radius
        )
        if not breaks or breaks[-1][0] != last:
            return "none", None
        level = breaks[-1][1]
        known = [
            p for p in pivots_of_kind
            if int(p["index"]) + pivot_radius <= last
        ]
        if len(known) < 2:
            return "none", None
        latest, previous = float(known[-1]["price"]), float(known[-2]["price"])
        if kind == "high":
            # Broken upward: a lower high means the structure was bearish.
            label = "choch" if latest < previous - tolerance else "bos"
        else:
            # Broken downward: a higher low means the structure was bullish.
            label = "choch" if latest > previous + tolerance else "bos"
        return label, level

    bullish_label, bullish_level = _break_now("high")
    bearish_label, bearish_level = _break_now("low")
    break_of_structure = (
        "bullish" if bullish_label == "bos"
        else "bearish" if bearish_label == "bos"
        else "none"
    )
    change_of_character = (
        "bullish" if bullish_label == "choch"
        else "bearish" if bearish_label == "choch"
        else "none"
    )
    structure_break_level = (
        bullish_level if bullish_label != "none"
        else bearish_level if bearish_label != "none"
        else None
    )

    out: dict[str, Any] = {
        "break_of_structure": break_of_structure,
        "change_of_character": change_of_character,
        "structure_break_level": structure_break_level,
    }
    for side, bullish in (("bullish", True), ("bearish", False)):
        gap = _unfilled_gaps(highs, lows, bullish=bullish, lookback=SMC_FVG_LOOKBACK)
        out[f"{side}_fvg_low"] = gap[1] if gap else None
        out[f"{side}_fvg_high"] = gap[2] if gap else None
        out[f"{side}_fvg_age_bars"] = last - gap[0] if gap else None
        out[f"price_in_{side}_fvg"] = bool(gap and gap[1] <= close_price <= gap[2])
        breaks = _structure_breaks(
            closes, high_pivots if bullish else low_pivots,
            kind="high" if bullish else "low", pivot_radius=pivot_radius,
        )
        block = _order_block(opens, highs, lows, closes, breaks, bullish=bullish)
        out[f"{side}_order_block_low"] = block[1] if block else None
        out[f"{side}_order_block_high"] = block[2] if block else None
        out[f"{side}_order_block_age_bars"] = last - block[0] if block else None
        out[f"price_in_{side}_order_block"] = bool(
            block and block[1] <= close_price <= block[2]
        )

    dealing_low = dealing_high = equilibrium = position = None
    in_discount = in_premium = False
    if high_pivots and low_pivots:
        a, b = float(high_pivots[-1]["price"]), float(low_pivots[-1]["price"])
        dealing_low, dealing_high = min(a, b), max(a, b)
        if dealing_high > dealing_low:
            equilibrium = (dealing_low + dealing_high) / 2.0
            position = (close_price - dealing_low) / (dealing_high - dealing_low) * 100.0
            in_discount = close_price < equilibrium
            in_premium = close_price > equilibrium
        else:
            dealing_low = dealing_high = None
    out.update({
        "dealing_range_low": dealing_low,
        "dealing_range_high": dealing_high,
        "equilibrium": equilibrium,
        "dealing_range_position_pct": position,
        "in_discount": in_discount,
        "in_premium": in_premium,
    })
    return out


def compute_price_action_features(
    *,
    frame: pd.DataFrame,
    atr_14: float,
    atr_series: pd.Series,
    rsi_series: pd.Series | None = None,
    pivot_radius: int = 2,
    confirmed_pivots: list[dict[str, Any]] | None = None,
    pivot_tolerance: float | None = None,
) -> dict[str, Any]:
    """Compute deterministic closed-candle price-action features.

    Pivot relationships reuse the exact confirmed-pivot detector used by
    pivot-cluster-v1 market structure. No second swing algorithm exists here.
    The Smart Money Concepts keys (``SMC_FEATURE_KEYS``) come from
    ``compute_smart_money_features`` on the same pivots.
    """

    if frame.empty:
        raise ValueError("frame cannot be empty")

    work = frame.copy().reset_index(drop=True)
    for column in ("open", "high", "low", "close"):
        if column not in work:
            raise ValueError(
                f"price-action frame is missing {column}"
            )
        work[column] = pd.to_numeric(
            work[column],
            errors="coerce",
        )
    if work[["open", "high", "low", "close"]].isna().any().any():
        raise ValueError(
            "price-action frame contains invalid OHLC values"
        )

    latest = work.iloc[-1]
    open_price = float(latest["open"])
    high_price = float(latest["high"])
    low_price = float(latest["low"])
    close_price = float(latest["close"])
    candle_range = max(0.0, high_price - low_price)
    candle_body = abs(close_price - open_price)
    price_base = open_price if open_price > 0 else close_price

    body_pct = (
        candle_body / price_base * 100.0
        if price_base > 0
        else 0.0
    )
    range_pct = (
        candle_range / price_base * 100.0
        if price_base > 0
        else 0.0
    )
    body_to_range = (
        candle_body / candle_range
        if candle_range > 0
        else 0.0
    )

    opens = work["open"].to_numpy(dtype=float)
    closes = work["close"].to_numpy(dtype=float)
    directions = np.where(
        closes > opens,
        "bullish",
        np.where(
            closes < opens,
            "bearish",
            "neutral",
        ),
    ).tolist()
    body_sizes = np.abs(
        closes - opens
    ).tolist()

    if confirmed_pivots is None:
        pivots, tolerance = extract_confirmed_pivots(
            frame=work,
            atr_14=atr_14,
            pivot_radius=pivot_radius,
        )
    else:
        pivots = confirmed_pivots
        tolerance = (
            float(pivot_tolerance)
            if pivot_tolerance is not None
            else max(
                max(_finite(atr_14), 0.0) * 0.35,
                close_price * 0.0005,
            )
        )
    high_state = _compare_pivots(
        pivots,
        kind="high",
        tolerance=tolerance,
    )
    low_state = _compare_pivots(
        pivots,
        kind="low",
        tolerance=tolerance,
    )

    higher_high = high_state["higher"]
    lower_high = high_state["lower"]
    higher_low = low_state["higher"]
    lower_low = low_state["lower"]
    equal_highs = high_state["equal"]
    equal_lows = low_state["equal"]

    latest_close = closes[-1]
    latest_low = float(work["low"].iloc[-1])
    latest_high = float(work["high"].iloc[-1])
    prior_close = (
        float(work["close"].iloc[-2])
        if len(work) >= 2
        else None
    )

    low_pivots = [
        item
        for item in pivots
        if item.get("kind") == "low"
        and int(item.get("index", -1)) < len(work) - 1
    ]
    high_pivots = [
        item
        for item in pivots
        if item.get("kind") == "high"
        and int(item.get("index", -1)) < len(work) - 1
    ]

    liquidity_sweep_reclaim = False
    liquidity_sweep_low = None
    if low_pivots:
        sweep_reference = float(low_pivots[-1]["price"])
        liquidity_sweep_reclaim = bool(
            latest_low < sweep_reference
            and latest_close > sweep_reference
        )
        if liquidity_sweep_reclaim:
            liquidity_sweep_low = latest_low

    liquidity_sweep_rejection = False
    liquidity_sweep_high = None
    if high_pivots:
        sweep_reference = float(high_pivots[-1]["price"])
        liquidity_sweep_rejection = bool(
            latest_high > sweep_reference
            and latest_close < sweep_reference
        )
        if liquidity_sweep_rejection:
            liquidity_sweep_high = latest_high

    breakout_retest_confirmation = False
    breakout_retest_level = None
    if len(work) >= 2 and high_pivots:
        breakout_reference = float(
            high_pivots[-1]["price"]
        )
        breakout_retest_confirmation = bool(
            prior_close is not None
            and prior_close > breakout_reference
            and latest_low <= (
                breakout_reference + tolerance
            )
            and latest_close > breakout_reference
        )
        if breakout_retest_confirmation:
            breakout_retest_level = breakout_reference

    fair_value_gap = "none"
    if len(work) >= 3:
        two_back_high = float(
            work["high"].iloc[-3]
        )
        two_back_low = float(
            work["low"].iloc[-3]
        )
        if latest_low > two_back_high:
            fair_value_gap = "bullish"
        elif latest_high < two_back_low:
            fair_value_gap = "bearish"

    market_structure_shift_bullish = False
    market_structure_shift_higher_low = None
    market_structure_shift_break_level = None
    if len(high_pivots) >= 2 and len(low_pivots) >= 2:
        prior_high = high_pivots[-2]
        lower_high_candidate = high_pivots[-1]
        prior_high_price = float(prior_high["price"])
        lower_high_price = float(
            lower_high_candidate["price"]
        )
        lower_high_index = int(
            lower_high_candidate["index"]
        )
        if (
            lower_high_price
            < prior_high_price - tolerance
        ):
            break_index = None
            for index in range(
                lower_high_index + 1,
                len(work),
            ):
                if float(
                    work["close"].iloc[index]
                ) > lower_high_price:
                    break_index = index
                    break
            if break_index is not None:
                lows_before_break = [
                    item
                    for item in low_pivots
                    if int(item["index"]) < break_index
                ]
                lows_after_break = [
                    item
                    for item in low_pivots
                    if int(item["index"]) > break_index
                ]
                if (
                    lows_before_break
                    and lows_after_break
                ):
                    reference_low = float(
                        lows_before_break[-1]["price"]
                    )
                    post_break_low = float(
                        lows_after_break[-1]["price"]
                    )
                    if (
                        post_break_low
                        > reference_low + tolerance
                        and latest_close
                        > lower_high_price
                    ):
                        market_structure_shift_bullish = True
                        market_structure_shift_higher_low = (
                            post_break_low
                        )
                        market_structure_shift_break_level = (
                            lower_high_price
                        )

    market_structure_shift_bearish = False
    market_structure_shift_lower_high = None
    market_structure_shift_bearish_break_level = None
    if len(high_pivots) >= 2 and len(low_pivots) >= 2:
        prior_low = low_pivots[-2]
        higher_low_candidate = low_pivots[-1]
        prior_low_price = float(prior_low["price"])
        higher_low_price = float(
            higher_low_candidate["price"]
        )
        higher_low_index = int(
            higher_low_candidate["index"]
        )
        if (
            higher_low_price
            > prior_low_price + tolerance
        ):
            break_index = None
            for index in range(
                higher_low_index + 1,
                len(work),
            ):
                if float(
                    work["close"].iloc[index]
                ) < higher_low_price:
                    break_index = index
                    break
            if break_index is not None:
                highs_before_break = [
                    item
                    for item in high_pivots
                    if int(item["index"]) < break_index
                ]
                highs_after_break = [
                    item
                    for item in high_pivots
                    if int(item["index"]) > break_index
                ]
                if (
                    highs_before_break
                    and highs_after_break
                ):
                    reference_high = float(
                        highs_before_break[-1]["price"]
                    )
                    post_break_high = float(
                        highs_after_break[-1]["price"]
                    )
                    if (
                        post_break_high
                        < reference_high - tolerance
                        and latest_close
                        < higher_low_price
                    ):
                        market_structure_shift_bearish = True
                        market_structure_shift_lower_high = (
                            post_break_high
                        )
                        market_structure_shift_bearish_break_level = (
                            higher_low_price
                        )

    rsi_divergence = "unknown"
    if rsi_series is not None:
        aligned_rsi = pd.to_numeric(
            rsi_series,
            errors="coerce",
        ).reset_index(drop=True)
        bullish = False
        bearish = False
        if len(low_pivots) >= 2:
            previous_low = low_pivots[-2]
            current_low = low_pivots[-1]
            previous_index = int(
                previous_low["index"]
            )
            current_index = int(
                current_low["index"]
            )
            if (
                previous_index < len(aligned_rsi)
                and current_index < len(aligned_rsi)
            ):
                previous_rsi = aligned_rsi.iloc[
                    previous_index
                ]
                current_rsi = aligned_rsi.iloc[
                    current_index
                ]
                if (
                    pd.notna(previous_rsi)
                    and pd.notna(current_rsi)
                ):
                    bullish = bool(
                        float(current_low["price"])
                        < float(previous_low["price"])
                        and float(current_rsi)
                        > float(previous_rsi)
                    )
        if len(high_pivots) >= 2:
            previous_high = high_pivots[-2]
            current_high = high_pivots[-1]
            previous_index = int(
                previous_high["index"]
            )
            current_index = int(
                current_high["index"]
            )
            if (
                previous_index < len(aligned_rsi)
                and current_index < len(aligned_rsi)
            ):
                previous_rsi = aligned_rsi.iloc[
                    previous_index
                ]
                current_rsi = aligned_rsi.iloc[
                    current_index
                ]
                if (
                    pd.notna(previous_rsi)
                    and pd.notna(current_rsi)
                ):
                    bearish = bool(
                        float(current_high["price"])
                        > float(previous_high["price"])
                        and float(current_rsi)
                        < float(previous_rsi)
                    )
        if bullish:
            rsi_divergence = "bullish"
        elif bearish:
            rsi_divergence = "bearish"
        else:
            rsi_divergence = "none"

    if higher_high is True and higher_low is True:
        structure_direction = "uptrend"
    elif lower_high is True and lower_low is True:
        structure_direction = "downtrend"
    elif equal_highs is True and equal_lows is True:
        structure_direction = "range"
    elif (
        high_state["previous"] is None
        or low_state["previous"] is None
    ):
        structure_direction = "unknown"
    else:
        structure_direction = "mixed"

    atr_values = pd.to_numeric(
        atr_series,
        errors="coerce",
    ).dropna()
    current_atr = _finite(atr_14)
    prior_atr = atr_values.iloc[-6:-1]
    prior_atr_mean = (
        float(prior_atr.mean())
        if len(prior_atr) > 0
        else None
    )
    atr_ratio = (
        current_atr / prior_atr_mean
        if (
            prior_atr_mean is not None
            and prior_atr_mean > 0
        )
        else None
    )
    atr_contraction = (
        current_atr < prior_atr_mean
        if prior_atr_mean is not None
        else None
    )
    atr_expansion = (
        current_atr > prior_atr_mean
        if prior_atr_mean is not None
        else None
    )

    return {
        "candle_open": open_price,
        "candle_high": high_price,
        "candle_low": low_price,
        "candle_close": close_price,
        "candle_body_size": candle_body,
        "candle_body_pct": body_pct,
        "candle_range": candle_range,
        "candle_range_pct": range_pct,
        "body_to_range_ratio": body_to_range,
        "doji_ratio": body_to_range,
        "candle_color": directions[-1],
        "candle_direction": directions[-1],
        "consecutive_color_count": _latest_run(directions),
        "consecutive_direction_count": _latest_run(directions),
        "consecutive_candle_size": _body_sequence_state(
            body_sizes
        ),
        "swing_high": high_state["latest"],
        "previous_swing_high": high_state["previous"],
        "swing_low": low_state["latest"],
        "previous_swing_low": low_state["previous"],
        "higher_high": higher_high,
        "higher_low": higher_low,
        "lower_high": lower_high,
        "lower_low": lower_low,
        "equal_highs": equal_highs,
        "equal_lows": equal_lows,
        "structure_direction": structure_direction,
        "trend_direction": structure_direction,
        "market_structure": structure_direction,
        "pivot_tolerance": float(tolerance),
        "atr_contraction": atr_contraction,
        "atr_expansion": atr_expansion,
        "atr_contraction_ratio": atr_ratio,
        "rsi_divergence": rsi_divergence,
        "fair_value_gap": fair_value_gap,
        "liquidity_sweep_reclaim": (
            liquidity_sweep_reclaim
        ),
        "liquidity_sweep_low": liquidity_sweep_low,
        "liquidity_sweep_rejection": (
            liquidity_sweep_rejection
        ),
        "liquidity_sweep_high": liquidity_sweep_high,
        "breakout_retest_confirmation": (
            breakout_retest_confirmation
        ),
        "breakout_retest_level": breakout_retest_level,
        "market_structure_shift_bullish": (
            market_structure_shift_bullish
        ),
        "market_structure_shift_higher_low": (
            market_structure_shift_higher_low
        ),
        "market_structure_shift_break_level": (
            market_structure_shift_break_level
        ),
        "market_structure_shift_bearish": (
            market_structure_shift_bearish
        ),
        "market_structure_shift_lower_high": (
            market_structure_shift_lower_high
        ),
        "market_structure_shift_bearish_break_level": (
            market_structure_shift_bearish_break_level
        ),
        **compute_smart_money_features(
            work=work,
            pivots=pivots,
            tolerance=tolerance,
            pivot_radius=pivot_radius,
        ),
    }
