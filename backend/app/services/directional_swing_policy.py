from __future__ import annotations

from copy import deepcopy
from decimal import Decimal
from typing import Any


DIRECTIONAL_SWING_POLICY_VERSION = (
    "support-resistance-directional-swing-v1.1"
)
MAX_HOLD_MINUTES = 8 * 24 * 60
RECOVERY_START_MINUTES = 6 * 24 * 60

_DIRECTIONAL_SWING_PROFILES: dict[str, dict[str, Any]] = {
    "momentum-day": {
        "strategy_family": "support_pullback_continuation",
        "level_timeframes": [60, 240],
        "confirmation_timeframes": [15, 60],
        "trend_timeframe": 240,
        "min_level_strength": 65,
        "max_level_distance_pct": "1.50",
        "min_confirmations": 2,
        "require_trend_alignment": True,
        "require_sweep": False,
        "require_structure_shift": False,
        "requires_event_context": False,
    },
    "balanced-day": {
        "strategy_family": "support_resistance_mean_reversion",
        "level_timeframes": [15, 60],
        "confirmation_timeframes": [15, 60],
        "trend_timeframe": 60,
        "min_level_strength": 70,
        "max_level_distance_pct": "1.00",
        "min_confirmations": 2,
        "require_trend_alignment": False,
        "require_sweep": False,
        "require_structure_shift": False,
        "requires_event_context": False,
    },
    "news-reactive-day": {
        "strategy_family": "event_support_resistance_recovery",
        "level_timeframes": [15, 60],
        "confirmation_timeframes": [5, 15],
        "trend_timeframe": 60,
        "min_level_strength": 70,
        "max_level_distance_pct": "1.25",
        "min_confirmations": 2,
        "require_trend_alignment": False,
        "require_sweep": False,
        "require_structure_shift": False,
        "requires_event_context": True,
    },
    "conservative-day": {
        "strategy_family": "liquidity_sweep_support_reversal",
        "level_timeframes": [60, 240],
        "confirmation_timeframes": [15, 60],
        "trend_timeframe": 240,
        "min_level_strength": 75,
        "max_level_distance_pct": "0.85",
        "min_confirmations": 3,
        "require_trend_alignment": False,
        "require_sweep": True,
        "require_structure_shift": False,
        "requires_event_context": False,
    },
    "macro-swing": {
        "strategy_family": "higher_timeframe_structure_reversal",
        "level_timeframes": [240, 1440],
        "confirmation_timeframes": [60, 240],
        "trend_timeframe": 1440,
        "min_level_strength": 70,
        "max_level_distance_pct": "2.00",
        "min_confirmations": 2,
        "require_trend_alignment": False,
        "require_sweep": False,
        "require_structure_shift": True,
        "requires_event_context": False,
    },
}


def get_directional_swing_profile(
    lineage: str,
) -> dict[str, Any]:
    normalized = str(lineage or "").strip().lower()
    try:
        profile = deepcopy(_DIRECTIONAL_SWING_PROFILES[normalized])
    except KeyError as exc:
        raise ValueError(
            f"Unknown directional swing lineage: {lineage}"
        ) from exc

    profile.update(
        {
            "policy_version": DIRECTIONAL_SWING_POLICY_VERSION,
            "directions": ["long", "short"],
            "minimum_hold_minutes": 0,
            "max_hold_minutes": MAX_HOLD_MINUTES,
            "recovery_start_minutes": RECOVERY_START_MINUTES,
            "profit_protection_activation_pct": "2.00",
            "hard_profit_capture_pct": "5.00",
            "profit_trail_pct": "1.00",
            "profit_trail_tight_pct": "0.75",
            "profit_trail_tight_activation_pct": "3.00",
            "structural_stop_atr_buffer": "0.50",
            "minimum_stop_distance_pct": "1.00",
            "maximum_stop_distance_pct": "8.00",
            "risk_per_trade_pct": "0.005",
            "maximum_allocation_pct": "0.25",
            "minimum_net_profit_pct": "2.00",
            "minimum_gross_room_pct": "3.00",
            "minimum_opposing_level_strength": "70",
            "zone_reentry_same_zone_tolerance_pct": "0.50",
            "zone_reentry_departure_pct": "1.50",
            "zone_reentry_retest_distance_pct": "0.50",
            "leverage": "1.0",
            "synthetic_short": True,
            "short_funding_model": "excluded_research_only",
            "execution_authority": False,
            "paper_mutation_allowed": False,
            "live_authority": False,
        }
    )
    return profile


def _d(value: Any, default: str = "0") -> Decimal:
    try:
        return Decimal(str(value))
    except Exception:
        return Decimal(default)


def _snapshot(
    snapshots: dict[Any, dict[str, Any]],
    interval: int,
) -> dict[str, Any]:
    item = snapshots.get(interval) or snapshots.get(str(interval)) or {}
    return item if isinstance(item, dict) else {}


def _best_level(
    *,
    snapshots: dict[Any, dict[str, Any]],
    timeframes: list[int],
    direction: str,
    min_strength: Decimal,
    max_distance_pct: Decimal,
) -> dict[str, Any] | None:
    if direction not in {"long", "short"}:
        raise ValueError("direction must be long or short")

    prefix = (
        "nearest_support"
        if direction == "long"
        else "nearest_resistance"
    )
    candidates: list[dict[str, Any]] = []
    for interval in timeframes:
        snapshot = _snapshot(snapshots, interval)
        price = _d(snapshot.get(prefix))
        strength = _d(snapshot.get(f"{prefix}_strength"))
        distance = _d(
            snapshot.get(f"{prefix}_distance_pct"),
            "999",
        )
        if (
            price <= 0
            or strength < min_strength
            or distance > max_distance_pct
        ):
            continue
        candidates.append(
            {
                "timeframe_minutes": interval,
                "price": price,
                "strength": strength,
                "distance_pct": distance,
                "atr_14": _d(snapshot.get("atr_14")),
            }
        )

    if not candidates:
        return None

    return sorted(
        candidates,
        key=lambda item: (
            -item["strength"],
            item["distance_pct"],
            -item["timeframe_minutes"],
        ),
    )[0]


def _confirmation_flags(
    *,
    snapshots: dict[Any, dict[str, Any]],
    timeframes: list[int],
    direction: str,
) -> dict[str, bool]:
    rows = [_snapshot(snapshots, interval) for interval in timeframes]
    if direction == "long":
        return {
            "macd": any(
                _d(row.get("macd_histogram")) > 0
                for row in rows
            ),
            "momentum": any(
                _d(row.get("momentum_10_pct")) > 0
                for row in rows
            ),
            "rsi_divergence": any(
                row.get("rsi_divergence") == "bullish"
                for row in rows
            ),
            "liquidity_sweep": any(
                row.get("liquidity_sweep_reclaim") is True
                for row in rows
            ),
            "swing_structure": any(
                row.get("higher_low") is True
                for row in rows
            ),
            "market_structure_shift": any(
                row.get("market_structure_shift_bullish") is True
                for row in rows
            ),
            "vwap_reclaim": any(
                _d(row.get("close_price"))
                >= _d(row.get("vwap_20"))
                > 0
                for row in rows
            ),
        }

    if direction == "short":
        return {
            "macd": any(
                _d(row.get("macd_histogram")) < 0
                for row in rows
            ),
            "momentum": any(
                _d(row.get("momentum_10_pct")) < 0
                for row in rows
            ),
            "rsi_divergence": any(
                row.get("rsi_divergence") == "bearish"
                for row in rows
            ),
            "liquidity_sweep": any(
                row.get("liquidity_sweep_rejection") is True
                for row in rows
            ),
            "swing_structure": any(
                row.get("lower_high") is True
                for row in rows
            ),
            "market_structure_shift": any(
                row.get("market_structure_shift_bearish") is True
                for row in rows
            ),
            "vwap_rejection": any(
                0
                < _d(row.get("close_price"))
                <= _d(row.get("vwap_20"))
                for row in rows
            ),
        }

    raise ValueError("direction must be long or short")


def _trend_aligned(
    *,
    snapshots: dict[Any, dict[str, Any]],
    timeframe: int,
    direction: str,
) -> bool:
    snapshot = _snapshot(snapshots, timeframe)
    if snapshot.get("ema_200_warmup_complete") is not True:
        return False
    distance = _d(snapshot.get("ema_200_distance_pct"))
    return distance >= 0 if direction == "long" else distance <= 0


def _mean_reversion_context(
    *,
    snapshots: dict[Any, dict[str, Any]],
    timeframe: int,
    direction: str,
) -> bool:
    snapshot = _snapshot(snapshots, timeframe)
    close = _d(snapshot.get("close_price"))
    vwap = _d(snapshot.get("vwap_20"))
    rsi = _d(snapshot.get("rsi_14"), "50")
    if close <= 0 or vwap <= 0:
        return False
    if direction == "long":
        return close <= vwap and rsi <= Decimal("48")
    return close >= vwap and rsi >= Decimal("52")


def _opposing_room(
    *,
    snapshots: dict[Any, dict[str, Any]],
    timeframes: list[int],
    direction: str,
    current_price: Decimal,
    minimum_strength: Decimal,
) -> dict[str, Any] | None:
    if direction not in {"long", "short"}:
        raise ValueError("direction must be long or short")
    if current_price <= 0:
        return None

    levels_key = (
        "resistance_levels"
        if direction == "long"
        else "support_levels"
    )
    nearest_prefix = (
        "nearest_resistance"
        if direction == "long"
        else "nearest_support"
    )
    candidates: list[dict[str, Any]] = []

    for interval in timeframes:
        snapshot = _snapshot(snapshots, interval)
        raw_levels = snapshot.get(levels_key)
        if isinstance(raw_levels, list):
            for raw in raw_levels:
                if not isinstance(raw, dict):
                    continue
                price = _d(raw.get("price"))
                strength = _d(raw.get("strength"))
                if price <= 0 or strength < minimum_strength:
                    continue
                if (
                    direction == "long"
                    and price <= current_price
                ) or (
                    direction == "short"
                    and price >= current_price
                ):
                    continue
                distance = (
                    abs(price - current_price)
                    / current_price
                    * Decimal("100")
                )
                candidates.append(
                    {
                        "timeframe_minutes": interval,
                        "price": price,
                        "strength": strength,
                        "distance_pct": distance,
                        "source": "level_list",
                    }
                )

        price = _d(snapshot.get(nearest_prefix))
        strength = _d(
            snapshot.get(f"{nearest_prefix}_strength")
        )
        distance = (
            abs(price - current_price)
            / current_price
            * Decimal("100")
            if price > 0
            else Decimal("999")
        )
        if (
            price > 0
            and strength >= minimum_strength
            and distance >= 0
            and (
                (
                    direction == "long"
                    and price > current_price
                )
                or (
                    direction == "short"
                    and price < current_price
                )
            )
        ):
            candidates.append(
                {
                    "timeframe_minutes": interval,
                    "price": price,
                    "strength": strength,
                    "distance_pct": distance,
                    "source": "nearest_level",
                }
            )

    if not candidates:
        return None
    return min(
        candidates,
        key=lambda item: (
            item["distance_pct"],
            -item["strength"],
            -item["timeframe_minutes"],
        ),
    )


def _structure_event_tokens(
    *,
    snapshots: dict[Any, dict[str, Any]],
    timeframes: list[int],
    direction: str,
) -> list[str]:
    if direction not in {"long", "short"}:
        raise ValueError("direction must be long or short")

    tokens: list[str] = []
    for interval in timeframes:
        snapshot = _snapshot(snapshots, interval)
        source_time = str(
            snapshot.get("source_candle_open_time")
            or snapshot.get("calculated_at")
            or "unknown"
        )

        if direction == "long":
            if snapshot.get("liquidity_sweep_reclaim") is True:
                tokens.append(
                    "sweep:"
                    f"{interval}:{source_time}:"
                    f"{snapshot.get('liquidity_sweep_low')}"
                )
            if (
                snapshot.get("market_structure_shift_bullish")
                is True
            ):
                tokens.append(
                    "mss:"
                    f"{interval}:"
                    f"{snapshot.get('market_structure_shift_higher_low')}:"
                    f"{snapshot.get('market_structure_shift_break_level')}"
                )
        else:
            if snapshot.get("liquidity_sweep_rejection") is True:
                tokens.append(
                    "sweep:"
                    f"{interval}:{source_time}:"
                    f"{snapshot.get('liquidity_sweep_high')}"
                )
            if (
                snapshot.get("market_structure_shift_bearish")
                is True
            ):
                tokens.append(
                    "mss:"
                    f"{interval}:"
                    f"{snapshot.get('market_structure_shift_lower_high')}:"
                    f"{snapshot.get('market_structure_shift_bearish_break_level')}"
                )

    return sorted(set(tokens))


def _structural_reference(
    *,
    snapshots: dict[Any, dict[str, Any]],
    profile: dict[str, Any],
    direction: str,
    level: dict[str, Any],
) -> tuple[Decimal, str]:
    references: list[tuple[Decimal, str]] = [
        (level["price"], "support" if direction == "long" else "resistance")
    ]
    for interval in profile["confirmation_timeframes"]:
        snapshot = _snapshot(snapshots, interval)
        if direction == "long":
            for field, label in (
                ("liquidity_sweep_low", "liquidity_sweep_low"),
                (
                    "market_structure_shift_higher_low",
                    "market_structure_shift_higher_low",
                ),
                ("swing_low", "swing_low"),
            ):
                value = _d(snapshot.get(field))
                if value > 0:
                    references.append((value, label))
        else:
            for field, label in (
                ("liquidity_sweep_high", "liquidity_sweep_high"),
                (
                    "market_structure_shift_lower_high",
                    "market_structure_shift_lower_high",
                ),
                ("swing_high", "swing_high"),
            ):
                value = _d(snapshot.get(field))
                if value > 0:
                    references.append((value, label))

    return (
        min(references, key=lambda item: item[0])
        if direction == "long"
        else max(references, key=lambda item: item[0])
    )


def evaluate_directional_swing_setup(
    *,
    lineage: str,
    snapshots: dict[Any, dict[str, Any]],
    current_price: Decimal,
    event_context: dict[str, Any] | None = None,
    friction_pct_by_direction: dict[str, Decimal] | None = None,
    profile_override: dict[str, Any] | None = None,
) -> dict[str, Any]:
    profile = (
        deepcopy(profile_override)
        if profile_override is not None
        else get_directional_swing_profile(lineage)
    )
    if current_price <= 0:
        return {
            "eligible": False,
            "reason": "invalid_current_price",
            "policy_version": profile["policy_version"],
        }
    if (
        profile["requires_event_context"]
        and not (
            isinstance(event_context, dict)
            and event_context.get("active") is True
        )
    ):
        return {
            "eligible": False,
            "reason": "historical_event_context_required",
            "policy_version": profile["policy_version"],
        }

    min_strength = _d(profile["min_level_strength"])
    max_distance = _d(profile["max_level_distance_pct"])
    opposing_min_strength = _d(
        profile["minimum_opposing_level_strength"]
    )
    friction = friction_pct_by_direction or {}
    candidates: list[dict[str, Any]] = []
    rejection_reasons: list[str] = []

    for direction in ("long", "short"):
        level = _best_level(
            snapshots=snapshots,
            timeframes=profile["level_timeframes"],
            direction=direction,
            min_strength=min_strength,
            max_distance_pct=max_distance,
        )
        if level is None:
            rejection_reasons.append(
                f"{direction}:missing_entry_level"
            )
            continue

        opposing_room = _opposing_room(
            snapshots=snapshots,
            timeframes=profile["level_timeframes"],
            direction=direction,
            current_price=current_price,
            minimum_strength=opposing_min_strength,
        )
        if opposing_room is None:
            rejection_reasons.append(
                f"{direction}:missing_opposing_level"
            )
            continue
        direction_friction_pct = _d(
            friction.get(direction)
        )
        minimum_required_room_pct = max(
            _d(profile["minimum_gross_room_pct"]),
            direction_friction_pct
            + _d(profile["minimum_net_profit_pct"]),
        )
        if (
            opposing_room["distance_pct"]
            < minimum_required_room_pct
        ):
            rejection_reasons.append(
                f"{direction}:insufficient_economic_room"
            )
            continue

        flags = _confirmation_flags(
            snapshots=snapshots,
            timeframes=profile["confirmation_timeframes"],
            direction=direction,
        )
        confirmations = sum(1 for value in flags.values() if value)

        if confirmations < int(profile["min_confirmations"]):
            rejection_reasons.append(
                f"{direction}:insufficient_confirmations"
            )
            continue
        if profile["require_trend_alignment"] and not _trend_aligned(
            snapshots=snapshots,
            timeframe=int(profile["trend_timeframe"]),
            direction=direction,
        ):
            rejection_reasons.append(
                f"{direction}:trend_not_aligned"
            )
            continue
        if profile["require_sweep"] and not flags["liquidity_sweep"]:
            rejection_reasons.append(
                f"{direction}:required_sweep_missing"
            )
            continue
        if (
            profile["require_structure_shift"]
            and not flags["market_structure_shift"]
        ):
            rejection_reasons.append(
                f"{direction}:required_structure_shift_missing"
            )
            continue
        if (
            lineage == "balanced-day"
            and not _mean_reversion_context(
                snapshots=snapshots,
                timeframe=15,
                direction=direction,
            )
        ):
            rejection_reasons.append(
                f"{direction}:mean_reversion_context_missing"
            )
            continue
        if lineage == "news-reactive-day":
            event_snapshot = _snapshot(snapshots, 5)
            if event_snapshot.get("atr_expansion") is not True:
                rejection_reasons.append(
                    f"{direction}:atr_expansion_missing"
                )
                continue

        score = 2 + confirmations
        if level["strength"] >= Decimal("85"):
            score += 1

        reference, reference_kind = _structural_reference(
            snapshots=snapshots,
            profile=profile,
            direction=direction,
            level=level,
        )
        atr_snapshot = _snapshot(
            snapshots,
            int(profile["confirmation_timeframes"][-1]),
        )
        atr = _d(atr_snapshot.get("atr_14"))
        if atr <= 0:
            atr = level["atr_14"]
        buffer_usd = atr * _d(
            profile["structural_stop_atr_buffer"]
        )

        if direction == "long":
            structural_stop = reference - buffer_usd
            minimum_stop = current_price * (
                Decimal("1")
                - _d(profile["minimum_stop_distance_pct"])
                / Decimal("100")
            )
            stop = min(structural_stop, minimum_stop)
            stop_distance_pct = (
                (current_price - stop)
                / current_price
                * Decimal("100")
            )
        else:
            structural_stop = reference + buffer_usd
            minimum_stop = current_price * (
                Decimal("1")
                + _d(profile["minimum_stop_distance_pct"])
                / Decimal("100")
            )
            stop = max(structural_stop, minimum_stop)
            stop_distance_pct = (
                (stop - current_price)
                / current_price
                * Decimal("100")
            )

        if (
            stop <= 0
            or stop_distance_pct <= 0
            or stop_distance_pct
            > _d(profile["maximum_stop_distance_pct"])
        ):
            rejection_reasons.append(
                f"{direction}:invalid_structural_stop"
            )
            continue

        candidates.append(
            {
                "eligible": True,
                "direction": direction,
                "setup_score": score,
                "risk_per_trade_pct": profile[
                    "risk_per_trade_pct"
                ],
                "maximum_allocation_pct": profile[
                    "maximum_allocation_pct"
                ],
                "level": {
                    **level,
                    "price": str(level["price"]),
                    "strength": str(level["strength"]),
                    "distance_pct": str(level["distance_pct"]),
                    "atr_14": str(level["atr_14"]),
                },
                "confirmations": flags,
                "confirmation_count": confirmations,
                "economic_room": {
                    "distance_pct": str(
                        opposing_room["distance_pct"]
                    ),
                    "price": str(opposing_room["price"]),
                    "strength": str(
                        opposing_room["strength"]
                    ),
                    "timeframe_minutes": opposing_room[
                        "timeframe_minutes"
                    ],
                    "source": opposing_room["source"],
                    "friction_pct": str(
                        direction_friction_pct
                    ),
                    "minimum_net_profit_pct": profile[
                        "minimum_net_profit_pct"
                    ],
                    "minimum_required_room_pct": str(
                        minimum_required_room_pct
                    ),
                },
                "structure_event_tokens": (
                    _structure_event_tokens(
                        snapshots=snapshots,
                        timeframes=profile[
                            "confirmation_timeframes"
                        ],
                        direction=direction,
                    )
                ),
                "stop_loss_price_usd": str(stop),
                "stop_distance_pct": str(stop_distance_pct),
                "structural_reference_price_usd": str(reference),
                "structural_reference_kind": reference_kind,
                "atr_buffer_usd": str(buffer_usd),
                "policy_version": profile["policy_version"],
                "strategy_family": profile["strategy_family"],
            }
        )

    if not candidates:
        return {
            "eligible": False,
            "reason": (
                "insufficient_economic_room"
                if any(
                    "insufficient_economic_room" in value
                    for value in rejection_reasons
                )
                else "no_directional_setup"
            ),
            "rejection_reasons": rejection_reasons,
            "policy_version": profile["policy_version"],
        }

    candidates.sort(
        key=lambda item: (
            -int(item["setup_score"]),
            Decimal(item["level"]["distance_pct"]),
        )
    )
    if (
        len(candidates) >= 2
        and candidates[0]["setup_score"]
        == candidates[1]["setup_score"]
        and candidates[0]["direction"]
        != candidates[1]["direction"]
    ):
        return {
            "eligible": False,
            "reason": "directional_setup_tie_fail_closed",
            "policy_version": profile["policy_version"],
            "candidates": candidates,
        }

    return candidates[0]
