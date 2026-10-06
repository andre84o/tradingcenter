from __future__ import annotations

from bisect import bisect_right
from collections import Counter
from datetime import datetime, timedelta, timezone
from decimal import Decimal
from typing import Any, Callable

from app.services.backtest import PreparedMultitimeframeBacktest
from app.services.directional_swing_policy import (
    evaluate_directional_swing_setup,
    get_directional_swing_profile,
)


ZERO = Decimal("0")
ONE = Decimal("1")
ONE_HUNDRED = Decimal("100")
BPS = Decimal("10000")
EventContextProvider = Callable[[datetime], dict[str, Any] | None]


def _d(value: Any, default: str = "0") -> Decimal:
    try:
        return Decimal(str(value))
    except Exception:
        return Decimal(default)


def _time(value: Any) -> datetime:
    if isinstance(value, datetime):
        parsed = value
    else:
        parsed = datetime.fromisoformat(
            str(value).replace("Z", "+00:00")
        )
    if parsed.tzinfo is None:
        parsed = parsed.replace(tzinfo=timezone.utc)
    return parsed.astimezone(timezone.utc)


def _close_time(
    candle: dict[str, Any],
    interval_minutes: int,
) -> datetime:
    return _time(candle["open_time"]) + timedelta(
        minutes=interval_minutes
    )


def _pct(value: Decimal) -> str:
    return str(value.quantize(Decimal("0.00000001")))


def _money(value: Decimal) -> str:
    return str(value.quantize(Decimal("0.00000001")))


def _entry_fill_price(
    *,
    market_price: Decimal,
    direction: str,
    slippage_bps: Decimal,
) -> Decimal:
    slip = slippage_bps / BPS
    if direction == "long":
        return market_price * (ONE + slip)
    if direction == "short":
        return market_price * (ONE - slip)
    raise ValueError("direction must be long or short")


def _exit_fill_price(
    *,
    market_price: Decimal,
    direction: str,
    slippage_bps: Decimal,
) -> Decimal:
    slip = slippage_bps / BPS
    if direction == "long":
        return market_price * (ONE - slip)
    if direction == "short":
        return market_price * (ONE + slip)
    raise ValueError("direction must be long or short")


def _break_even_market_price(
    *,
    entry_fill_price: Decimal,
    direction: str,
    fee_bps: Decimal,
    slippage_bps: Decimal,
) -> Decimal:
    fee = fee_bps / BPS
    slip = slippage_bps / BPS
    if direction == "long":
        return (
            entry_fill_price
            * (ONE + fee)
            / ((ONE - slip) * (ONE - fee))
        )
    if direction == "short":
        return (
            entry_fill_price
            * (ONE - fee)
            / ((ONE + slip) * (ONE + fee))
        )
    raise ValueError("direction must be long or short")


def _gross_move_pct(
    *,
    direction: str,
    entry_market_price: Decimal,
    market_price: Decimal,
) -> Decimal:
    if entry_market_price <= ZERO:
        return ZERO
    if direction == "long":
        return (
            market_price / entry_market_price - ONE
        ) * ONE_HUNDRED
    if direction == "short":
        return (
            ONE - market_price / entry_market_price
        ) * ONE_HUNDRED
    raise ValueError("direction must be long or short")


def _unrealized_net_pnl(
    *,
    position: dict[str, Any],
    market_price: Decimal,
    fee_bps: Decimal,
    slippage_bps: Decimal,
) -> Decimal:
    direction = str(position["direction"])
    quantity = _d(position["quantity"])
    entry_fill = _d(position["entry_fill_price_usd"])
    exit_fill = _exit_fill_price(
        market_price=market_price,
        direction=direction,
        slippage_bps=slippage_bps,
    )
    if direction == "long":
        gross = quantity * (exit_fill - entry_fill)
    else:
        gross = quantity * (entry_fill - exit_fill)
    exit_fee = (
        quantity
        * exit_fill
        * fee_bps
        / BPS
    )
    return gross - exit_fee


def _close_position(
    *,
    position: dict[str, Any],
    market_price: Decimal,
    closed_at: datetime,
    reason: str,
    capital_after_entry_fee: Decimal,
    fee_bps: Decimal,
    slippage_bps: Decimal,
    trigger_meta: dict[str, Any] | None = None,
) -> tuple[Decimal, dict[str, Any]]:
    direction = str(position["direction"])
    quantity = _d(position["quantity"])
    entry_fill = _d(position["entry_fill_price_usd"])
    entry_fee = _d(position["entry_fee_usd"])
    exit_fill = _exit_fill_price(
        market_price=market_price,
        direction=direction,
        slippage_bps=slippage_bps,
    )
    exit_notional = quantity * exit_fill
    exit_fee = exit_notional * fee_bps / BPS
    if direction == "long":
        gross = quantity * (exit_fill - entry_fill)
    else:
        gross = quantity * (entry_fill - exit_fill)

    capital_after = (
        capital_after_entry_fee
        + gross
        - exit_fee
    )
    net_trade_pnl = gross - entry_fee - exit_fee
    entry_notional = _d(position["entry_notional_usd"])
    net_return_pct = (
        net_trade_pnl / entry_notional * ONE_HUNDRED
        if entry_notional > ZERO
        else ZERO
    )
    holding_minutes = Decimal(
        str(
            (
                closed_at - _time(position["opened_at"])
            ).total_seconds()
            / 60.0
        )
    )
    exit_slippage = abs(
        exit_fill - market_price
    ) * quantity

    trade = {
        **position,
        "closed_at": closed_at.isoformat(),
        "exit_reason": reason,
        "exit_market_price_usd": _money(market_price),
        "exit_fill_price_usd": _money(exit_fill),
        "exit_fee_usd": _money(exit_fee),
        "exit_slippage_cost_usd": _money(exit_slippage),
        "gross_pnl_usd": _money(gross),
        "net_pnl_usd": _money(net_trade_pnl),
        "net_return_pct": _pct(net_return_pct),
        "holding_minutes": _pct(holding_minutes),
        "capital_after_usd": _money(capital_after),
        "trigger_meta": trigger_meta or {},
    }
    return capital_after, trade


def _trailing_stop_price(
    *,
    position: dict[str, Any],
    profile: dict[str, Any],
) -> Decimal | None:
    direction = str(position["direction"])
    entry_market = _d(position["entry_market_price_usd"])
    break_even = _d(position["break_even_market_price_usd"])
    high_water = _d(position.get("high_water_usd"))
    low_water = _d(position.get("low_water_usd"))
    activation = _d(
        profile["profit_protection_activation_pct"]
    ) / ONE_HUNDRED
    tight_activation = _d(
        profile["profit_trail_tight_activation_pct"]
    ) / ONE_HUNDRED
    normal_trail = _d(profile["profit_trail_pct"]) / ONE_HUNDRED
    tight_trail = (
        _d(profile["profit_trail_tight_pct"])
        / ONE_HUNDRED
    )

    if direction == "long":
        if high_water < entry_market * (ONE + activation):
            return None
        trail = (
            tight_trail
            if high_water
            >= entry_market * (ONE + tight_activation)
            else normal_trail
        )
        return max(
            high_water * (ONE - trail),
            break_even,
        )

    if low_water <= ZERO or low_water > entry_market * (
        ONE - activation
    ):
        return None
    trail = (
        tight_trail
        if low_water
        <= entry_market * (ONE - tight_activation)
        else normal_trail
    )
    return min(
        low_water * (ONE + trail),
        break_even,
    )


def _scan_intrabar_exit(
    *,
    position: dict[str, Any],
    base_candles: list[dict[str, Any]],
    base_close_times: list[datetime],
    after: datetime,
    through: datetime,
    base_interval_minutes: int,
    profile: dict[str, Any],
) -> dict[str, Any] | None:
    start = bisect_right(base_close_times, after)
    end = bisect_right(base_close_times, through)
    direction = str(position["direction"])
    entry_market = _d(position["entry_market_price_usd"])
    stop_loss = _d(position["stop_loss_price_usd"])
    break_even = _d(position["break_even_market_price_usd"])
    hard_capture = (
        _d(profile["hard_profit_capture_pct"])
        / ONE_HUNDRED
    )
    target = (
        entry_market * (ONE + hard_capture)
        if direction == "long"
        else entry_market * (ONE - hard_capture)
    )
    opened_at = _time(position["opened_at"])
    recovery_at = opened_at + timedelta(
        minutes=int(profile["recovery_start_minutes"])
    )
    deadline = opened_at + timedelta(
        minutes=int(profile["max_hold_minutes"])
    )

    for index in range(start, end):
        candle = base_candles[index]
        close_time = base_close_times[index]
        candle_open = _d(candle.get("open"))
        candle_high = _d(candle.get("high"))
        candle_low = _d(candle.get("low"))
        candle_close = _d(candle.get("close"))

        trailing_stop = _trailing_stop_price(
            position=position,
            profile=profile,
        )

        if direction == "long":
            structural_hit = candle_low <= stop_loss
            hard_target_hit = candle_high >= target
            trailing_hit = (
                trailing_stop is not None
                and candle_low <= trailing_stop
            )
        else:
            structural_hit = candle_high >= stop_loss
            hard_target_hit = candle_low <= target
            trailing_hit = (
                trailing_stop is not None
                and candle_high >= trailing_stop
            )

        if structural_hit:
            market_price = (
                min(stop_loss, candle_open)
                if direction == "long"
                else max(stop_loss, candle_open)
            )
            return {
                "reason": "structural_stop_exit",
                "market_price_usd": market_price,
                "closed_at": close_time,
                "meta": {
                    "stop_loss_price_usd": str(stop_loss),
                    "tie_break_rule": "structural_stop_first_conservative",
                },
            }

        if hard_target_hit:
            return {
                "reason": "hard_profit_capture_exit",
                "market_price_usd": target,
                "closed_at": close_time,
                "meta": {
                    "target_pct": profile[
                        "hard_profit_capture_pct"
                    ],
                },
            }

        if trailing_hit and trailing_stop is not None:
            market_price = (
                min(trailing_stop, candle_open)
                if direction == "long"
                else max(trailing_stop, candle_open)
            )
            return {
                "reason": "profit_protection_exit",
                "market_price_usd": market_price,
                "closed_at": close_time,
                "meta": {
                    "trailing_stop_price_usd": str(
                        trailing_stop
                    ),
                    "break_even_floor_price_usd": str(
                        break_even
                    ),
                },
            }

        if close_time >= recovery_at:
            recovered = (
                candle_high >= break_even
                if direction == "long"
                else candle_low <= break_even
            )
            if recovered:
                return {
                    "reason": "break_even_recovery_exit",
                    "market_price_usd": break_even,
                    "closed_at": close_time,
                    "meta": {
                        "recovery_start_minutes": profile[
                            "recovery_start_minutes"
                        ],
                    },
                }

        if close_time >= deadline:
            return {
                "reason": "max_hold_8d_exit",
                "market_price_usd": candle_close,
                "closed_at": close_time,
                "meta": {
                    "max_hold_minutes": profile[
                        "max_hold_minutes"
                    ],
                },
            }

        if direction == "long":
            if candle_high > _d(position.get("high_water_usd")):
                position["high_water_usd"] = str(candle_high)
        else:
            low_water = _d(position.get("low_water_usd"))
            if low_water <= ZERO or candle_low < low_water:
                position["low_water_usd"] = str(candle_low)

    return None


def _opposing_level_exit(
    *,
    direction: str,
    snapshots: dict[Any, dict[str, Any]],
    profile: dict[str, Any],
    gross_move_pct: Decimal,
) -> bool:
    if gross_move_pct < Decimal("2"):
        return False
    for interval in profile["level_timeframes"]:
        snapshot = (
            snapshots.get(interval)
            or snapshots.get(str(interval))
            or {}
        )
        if direction == "long":
            strength = _d(
                snapshot.get("nearest_resistance_strength")
            )
            distance = _d(
                snapshot.get("nearest_resistance_distance_pct"),
                "999",
            )
        else:
            strength = _d(
                snapshot.get("nearest_support_strength")
            )
            distance = _d(
                snapshot.get("nearest_support_distance_pct"),
                "999",
            )
        if strength >= Decimal("70") and distance <= Decimal("0.50"):
            return True
    return False


def _structure_reversal_exit(
    *,
    direction: str,
    snapshots: dict[Any, dict[str, Any]],
    profile: dict[str, Any],
) -> bool:
    for interval in profile["confirmation_timeframes"]:
        snapshot = (
            snapshots.get(interval)
            or snapshots.get(str(interval))
            or {}
        )
        if (
            direction == "long"
            and snapshot.get(
                "market_structure_shift_bearish"
            )
            is True
        ):
            return True
        if (
            direction == "short"
            and snapshot.get(
                "market_structure_shift_bullish"
            )
            is True
        ):
            return True
    return False


def round_trip_friction_pct(
    *,
    direction: str,
    market_price: Decimal,
    fee_bps: Decimal,
    slippage_bps: Decimal,
) -> Decimal:
    entry_fill = _entry_fill_price(
        market_price=market_price,
        direction=direction,
        slippage_bps=slippage_bps,
    )
    break_even = _break_even_market_price(
        entry_fill_price=entry_fill,
        direction=direction,
        fee_bps=fee_bps,
        slippage_bps=slippage_bps,
    )
    return _gross_move_pct(
        direction=direction,
        entry_market_price=market_price,
        market_price=break_even,
    )


def _risk_based_allocation_pct(
    *,
    setup: dict[str, Any],
    market_price: Decimal,
    fee_bps: Decimal,
    slippage_bps: Decimal,
) -> dict[str, Decimal]:
    direction = str(setup["direction"])
    stop_price = _d(setup["stop_loss_price_usd"])
    risk_pct = _d(setup["risk_per_trade_pct"])
    max_allocation = _d(setup["maximum_allocation_pct"])
    if (
        market_price <= ZERO
        or stop_price <= ZERO
        or risk_pct <= ZERO
        or max_allocation <= ZERO
    ):
        return {
            "allocation_pct": ZERO,
            "estimated_stop_loss_fraction": ZERO,
        }

    entry_fill = _entry_fill_price(
        market_price=market_price,
        direction=direction,
        slippage_bps=slippage_bps,
    )
    exit_fill = _exit_fill_price(
        market_price=stop_price,
        direction=direction,
        slippage_bps=slippage_bps,
    )
    quantity_per_notional = ONE / entry_fill
    entry_fee_fraction = fee_bps / BPS
    exit_fee_fraction = (
        quantity_per_notional
        * exit_fill
        * fee_bps
        / BPS
    )
    if direction == "long":
        adverse_move_fraction = max(
            ZERO,
            quantity_per_notional
            * (entry_fill - exit_fill),
        )
    elif direction == "short":
        adverse_move_fraction = max(
            ZERO,
            quantity_per_notional
            * (exit_fill - entry_fill),
        )
    else:
        raise ValueError("direction must be long or short")

    stop_loss_fraction = (
        adverse_move_fraction
        + entry_fee_fraction
        + exit_fee_fraction
    )
    if stop_loss_fraction <= ZERO:
        return {
            "allocation_pct": ZERO,
            "estimated_stop_loss_fraction": ZERO,
        }

    allocation = min(
        max_allocation,
        risk_pct / stop_loss_fraction,
    )
    return {
        "allocation_pct": allocation,
        "estimated_stop_loss_fraction": stop_loss_fraction,
    }


def _zone_distance_pct(
    *,
    price: Decimal,
    level_price: Decimal,
) -> Decimal:
    if price <= ZERO or level_price <= ZERO:
        return Decimal("999")
    return (
        abs(price - level_price)
        / level_price
        * ONE_HUNDRED
    )


def _build_zone_lock(
    *,
    trade: dict[str, Any],
) -> dict[str, Any] | None:
    if trade.get("exit_reason") not in {
        "structural_stop_exit",
        "structure_reversal_exit",
    }:
        return None
    setup = trade.get("setup")
    if not isinstance(setup, dict):
        return None
    level = setup.get("level")
    if not isinstance(level, dict):
        return None
    level_price = _d(level.get("price"))
    if level_price <= ZERO:
        return None
    return {
        "direction": str(trade.get("direction") or ""),
        "level_price_usd": str(level_price),
        "level_timeframe_minutes": level.get(
            "timeframe_minutes"
        ),
        "entry_structure_event_tokens": list(
            setup.get("structure_event_tokens") or []
        ),
        "exit_reason": trade.get("exit_reason"),
        "locked_at": trade.get("closed_at"),
        "departed": False,
    }


def _update_zone_lock_departure(
    *,
    zone_locks: dict[str, dict[str, Any]],
    current_price: Decimal,
    profile: dict[str, Any],
) -> None:
    threshold = _d(
        profile["zone_reentry_departure_pct"]
    )
    for lock in zone_locks.values():
        if lock.get("departed") is True:
            continue
        distance = _zone_distance_pct(
            price=current_price,
            level_price=_d(lock.get("level_price_usd")),
        )
        if distance >= threshold:
            lock["departed"] = True
            lock["departed_distance_pct"] = str(distance)


def _zone_reentry_decision(
    *,
    setup: dict[str, Any],
    zone_locks: dict[str, dict[str, Any]],
    profile: dict[str, Any],
) -> dict[str, Any]:
    direction = str(setup["direction"])
    lock = zone_locks.get(direction)
    if lock is None:
        return {"blocked": False, "release_reason": None}

    current_level = _d(
        (setup.get("level") or {}).get("price")
    )
    locked_level = _d(lock.get("level_price_usd"))
    zone_delta = _zone_distance_pct(
        price=current_level,
        level_price=locked_level,
    )
    if zone_delta > _d(
        profile["zone_reentry_same_zone_tolerance_pct"]
    ):
        return {
            "blocked": False,
            "release_reason": "new_zone",
            "zone_delta_pct": str(zone_delta),
        }

    old_tokens = set(
        str(value)
        for value in (
            lock.get("entry_structure_event_tokens")
            or []
        )
    )
    new_tokens = set(
        str(value)
        for value in (
            setup.get("structure_event_tokens")
            or []
        )
    )
    if new_tokens.difference(old_tokens):
        return {
            "blocked": False,
            "release_reason": "new_structure_event",
            "new_event_tokens": sorted(
                new_tokens.difference(old_tokens)
            ),
        }

    current_level_distance = _d(
        (setup.get("level") or {}).get("distance_pct"),
        "999",
    )
    if (
        lock.get("departed") is True
        and current_level_distance
        <= _d(
            profile["zone_reentry_retest_distance_pct"]
        )
    ):
        return {
            "blocked": False,
            "release_reason": "departed_then_retested",
            "retest_distance_pct": str(
                current_level_distance
            ),
        }

    return {
        "blocked": True,
        "release_reason": None,
        "zone_delta_pct": str(zone_delta),
        "departed": bool(lock.get("departed")),
        "current_level_distance_pct": str(
            current_level_distance
        ),
    }


def _open_position(
    *,
    setup: dict[str, Any],
    lineage: str,
    now: datetime,
    market_price: Decimal,
    capital: Decimal,
    fee_bps: Decimal,
    slippage_bps: Decimal,
) -> tuple[Decimal, dict[str, Any]]:
    direction = str(setup["direction"])
    sizing = _risk_based_allocation_pct(
        setup=setup,
        market_price=market_price,
        fee_bps=fee_bps,
        slippage_bps=slippage_bps,
    )
    allocation = sizing["allocation_pct"]
    if allocation <= ZERO:
        raise ValueError(
            "risk-based allocation must be positive"
        )
    notional = capital * allocation
    fill_price = _entry_fill_price(
        market_price=market_price,
        direction=direction,
        slippage_bps=slippage_bps,
    )
    quantity = notional / fill_price
    entry_fee = notional * fee_bps / BPS
    entry_slippage = abs(
        fill_price - market_price
    ) * quantity
    capital_after_fee = capital - entry_fee
    break_even = _break_even_market_price(
        entry_fill_price=fill_price,
        direction=direction,
        fee_bps=fee_bps,
        slippage_bps=slippage_bps,
    )

    frozen_setup = {
        **setup,
        "allocation_pct": str(allocation),
        "sizing": {
            "method": "cost_aware_stop_risk_v1",
            "risk_per_trade_pct": setup[
                "risk_per_trade_pct"
            ],
            "maximum_allocation_pct": setup[
                "maximum_allocation_pct"
            ],
            "allocation_pct": str(allocation),
            "risk_budget_usd": _money(
                capital
                * _d(setup["risk_per_trade_pct"])
            ),
            "estimated_stop_loss_fraction": str(
                sizing["estimated_stop_loss_fraction"]
            ),
            "estimated_stop_loss_usd": _money(
                notional
                * sizing[
                    "estimated_stop_loss_fraction"
                ]
            ),
        },
    }

    position = {
        "lineage": lineage,
        "direction": direction,
        "opened_at": now.isoformat(),
        "entry_market_price_usd": _money(market_price),
        "entry_fill_price_usd": _money(fill_price),
        "entry_notional_usd": _money(notional),
        "quantity": str(quantity),
        "entry_fee_usd": _money(entry_fee),
        "entry_slippage_cost_usd": _money(entry_slippage),
        "stop_loss_price_usd": setup[
            "stop_loss_price_usd"
        ],
        "break_even_market_price_usd": _money(
            break_even
        ),
        "high_water_usd": _money(market_price),
        "low_water_usd": _money(market_price),
        "setup": frozen_setup,
    }
    return capital_after_fee, position


def run_directional_swing_research(
    *,
    prepared: PreparedMultitimeframeBacktest,
    lineage: str,
    initial_capital_usd: Decimal,
    fee_bps: Decimal,
    slippage_bps: Decimal,
    event_context_provider: EventContextProvider | None = None,
    entry_window_end: datetime | None = None,
    profile_override: dict[str, Any] | None = None,
) -> dict[str, Any]:
    if initial_capital_usd <= ZERO:
        raise ValueError("initial_capital_usd must be positive")
    if fee_bps < ZERO or slippage_bps < ZERO:
        raise ValueError("fee/slippage must be non-negative")
    if prepared.base_interval_minutes <= 0:
        raise ValueError("prepared base interval must be positive")
    normalized_entry_window_end = (
        _time(entry_window_end)
        if entry_window_end is not None
        else None
    )

    profile = (
        dict(profile_override)
        if profile_override is not None
        else get_directional_swing_profile(lineage)
    )
    base_interval = prepared.base_interval_minutes
    base_candles = prepared.ordered_sets[base_interval]
    base_close_times = [
        _close_time(candle, base_interval)
        for candle in base_candles
    ]

    capital = initial_capital_usd
    peak_equity = initial_capital_usd
    max_drawdown = ZERO
    position: dict[str, Any] | None = None
    last_scan_at: datetime | None = None
    trades: list[dict[str, Any]] = []
    setup_rejections: Counter[str] = Counter()
    setup_rejection_details: Counter[str] = Counter()
    direction_entries: Counter[str] = Counter()
    zone_locks: dict[str, dict[str, Any]] = {}
    zone_lock_events: list[dict[str, Any]] = []
    exit_reasons: Counter[str] = Counter()
    total_entry_fees = ZERO
    total_exit_fees = ZERO
    total_slippage = ZERO

    for current, now, snapshots in prepared.evaluation_points:
        price = _d(current.get("close"))
        exited_this_step = False
        _update_zone_lock_departure(
            zone_locks=zone_locks,
            current_price=price,
            profile=profile,
        )

        if position is not None:
            scan_after = (
                last_scan_at
                or _time(position["opened_at"])
            )
            hit = _scan_intrabar_exit(
                position=position,
                base_candles=base_candles,
                base_close_times=base_close_times,
                after=scan_after,
                through=now,
                base_interval_minutes=base_interval,
                profile=profile,
            )
            last_scan_at = now
            if hit is not None:
                capital, trade = _close_position(
                    position=position,
                    market_price=_d(hit["market_price_usd"]),
                    closed_at=_time(hit["closed_at"]),
                    reason=str(hit["reason"]),
                    capital_after_entry_fee=capital,
                    fee_bps=fee_bps,
                    slippage_bps=slippage_bps,
                    trigger_meta=hit.get("meta"),
                )
                trades.append(trade)
                exit_reasons[trade["exit_reason"]] += 1
                lock = _build_zone_lock(trade=trade)
                if lock is not None:
                    zone_locks[trade["direction"]] = lock
                    zone_lock_events.append(
                        {
                            "event": "locked",
                            **lock,
                        }
                    )
                total_exit_fees += _d(trade["exit_fee_usd"])
                total_slippage += _d(
                    trade["exit_slippage_cost_usd"]
                )
                position = None
                last_scan_at = None
                exited_this_step = True

        if position is not None:
            direction = str(position["direction"])
            gross_move = _gross_move_pct(
                direction=direction,
                entry_market_price=_d(
                    position["entry_market_price_usd"]
                ),
                market_price=price,
            )
            opened_at = _time(position["opened_at"])
            age_minutes = Decimal(
                str((now - opened_at).total_seconds() / 60.0)
            )

            evaluation_exit_reason: str | None = None
            if _opposing_level_exit(
                direction=direction,
                snapshots=snapshots,
                profile=profile,
                gross_move_pct=gross_move,
            ):
                evaluation_exit_reason = (
                    "opposing_level_profit_exit"
                )
            elif _structure_reversal_exit(
                direction=direction,
                snapshots=snapshots,
                profile=profile,
            ):
                evaluation_exit_reason = "structure_reversal_exit"
            elif (
                age_minutes
                >= Decimal(str(7 * 24 * 60))
            ):
                net_if_exit = _unrealized_net_pnl(
                    position=position,
                    market_price=price,
                    fee_bps=fee_bps,
                    slippage_bps=slippage_bps,
                )
                net_trade_if_exit = (
                    net_if_exit
                    - _d(position["entry_fee_usd"])
                )
                notional = _d(
                    position["entry_notional_usd"]
                )
                net_pct = (
                    net_trade_if_exit / notional * ONE_HUNDRED
                    if notional > ZERO
                    else ZERO
                )
                if net_pct >= Decimal("-0.25"):
                    evaluation_exit_reason = (
                        "late_minimal_loss_exit"
                    )

            if evaluation_exit_reason is not None:
                capital, trade = _close_position(
                    position=position,
                    market_price=price,
                    closed_at=now,
                    reason=evaluation_exit_reason,
                    capital_after_entry_fee=capital,
                    fee_bps=fee_bps,
                    slippage_bps=slippage_bps,
                )
                trades.append(trade)
                exit_reasons[trade["exit_reason"]] += 1
                lock = _build_zone_lock(trade=trade)
                if lock is not None:
                    zone_locks[trade["direction"]] = lock
                    zone_lock_events.append(
                        {
                            "event": "locked",
                            **lock,
                        }
                    )
                total_exit_fees += _d(trade["exit_fee_usd"])
                total_slippage += _d(
                    trade["exit_slippage_cost_usd"]
                )
                position = None
                last_scan_at = None
                exited_this_step = True

        entry_window_open = (
            normalized_entry_window_end is None
            or now <= normalized_entry_window_end
        )
        if (
            position is None
            and not exited_this_step
            and entry_window_open
        ):
            event_context = (
                event_context_provider(now)
                if event_context_provider is not None
                else None
            )
            friction_pct_by_direction = {
                direction: round_trip_friction_pct(
                    direction=direction,
                    market_price=price,
                    fee_bps=fee_bps,
                    slippage_bps=slippage_bps,
                )
                for direction in ("long", "short")
            }
            setup = evaluate_directional_swing_setup(
                lineage=lineage,
                snapshots=snapshots,
                current_price=price,
                event_context=event_context,
                friction_pct_by_direction=(
                    friction_pct_by_direction
                ),
                profile_override=profile,
            )
            if setup.get("eligible") is True:
                reentry = _zone_reentry_decision(
                    setup=setup,
                    zone_locks=zone_locks,
                    profile=profile,
                )
                if reentry["blocked"]:
                    setup_rejections[
                        "zone_reentry_locked"
                    ] += 1
                    setup_rejection_details[
                        f"{setup['direction']}:zone_reentry_locked"
                    ] += 1
                else:
                    release_reason = reentry.get(
                        "release_reason"
                    )
                    if release_reason is not None:
                        released = zone_locks.pop(
                            str(setup["direction"]),
                            None,
                        )
                        zone_lock_events.append(
                            {
                                "event": "released",
                                "direction": setup[
                                    "direction"
                                ],
                                "reason": release_reason,
                                "released_lock": released,
                                "at": now.isoformat(),
                            }
                        )
                    capital, position = _open_position(
                        setup=setup,
                        lineage=lineage,
                        now=now,
                        market_price=price,
                        capital=capital,
                        fee_bps=fee_bps,
                        slippage_bps=slippage_bps,
                    )
                    total_entry_fees += _d(
                        position["entry_fee_usd"]
                    )
                    total_slippage += _d(
                        position["entry_slippage_cost_usd"]
                    )
                    direction_entries[
                        str(position["direction"])
                    ] += 1
                    last_scan_at = now
            else:
                setup_rejections[
                    str(setup.get("reason") or "unknown")
                ] += 1
                for reason in set(
                    str(value)
                    for value in (
                        setup.get("rejection_reasons")
                        or []
                    )
                ):
                    setup_rejection_details[reason] += 1

        equity = capital
        if position is not None:
            equity += _unrealized_net_pnl(
                position=position,
                market_price=price,
                fee_bps=fee_bps,
                slippage_bps=slippage_bps,
            )
        peak_equity = max(peak_equity, equity)
        if peak_equity > ZERO:
            drawdown = (
                peak_equity - equity
            ) / peak_equity * ONE_HUNDRED
            max_drawdown = max(max_drawdown, drawdown)

    if position is not None:
        scan_after = (
            last_scan_at
            or _time(position["opened_at"])
        )
        through = base_close_times[-1]
        hit = _scan_intrabar_exit(
            position=position,
            base_candles=base_candles,
            base_close_times=base_close_times,
            after=scan_after,
            through=through,
            base_interval_minutes=base_interval,
            profile=profile,
        )
        if hit is not None:
            close_price = _d(hit["market_price_usd"])
            close_time = _time(hit["closed_at"])
            reason = str(hit["reason"])
            meta = hit.get("meta")
        else:
            close_price = _d(base_candles[-1].get("close"))
            close_time = through
            reason = "end_of_data_exit"
            meta = {
                "warning": (
                    "exit tail ended before another policy exit"
                )
            }

        capital, trade = _close_position(
            position=position,
            market_price=close_price,
            closed_at=close_time,
            reason=reason,
            capital_after_entry_fee=capital,
            fee_bps=fee_bps,
            slippage_bps=slippage_bps,
            trigger_meta=meta,
        )
        trades.append(trade)
        exit_reasons[trade["exit_reason"]] += 1
        total_exit_fees += _d(trade["exit_fee_usd"])
        total_slippage += _d(
            trade["exit_slippage_cost_usd"]
        )
        position = None

    wins = sum(
        1 for trade in trades
        if _d(trade["net_pnl_usd"]) > ZERO
    )
    losses = sum(
        1 for trade in trades
        if _d(trade["net_pnl_usd"]) < ZERO
    )
    flats = len(trades) - wins - losses
    return_pct = (
        (capital / initial_capital_usd - ONE)
        * ONE_HUNDRED
    )
    mean_holding = (
        sum(
            (_d(trade["holding_minutes"]) for trade in trades),
            ZERO,
        )
        / Decimal(len(trades))
        if trades
        else ZERO
    )
    mean_allocation = (
        sum(
            (
                _d(
                    (trade.get("setup") or {}).get(
                        "allocation_pct"
                    )
                )
                for trade in trades
            ),
            ZERO,
        )
        / Decimal(len(trades))
        if trades
        else ZERO
    )
    peak_equity = max(peak_equity, capital)
    if peak_equity > ZERO:
        max_drawdown = max(
            max_drawdown,
            (peak_equity - capital)
            / peak_equity
            * ONE_HUNDRED,
        )

    return {
        "research_only": True,
        "policy_version": profile["policy_version"],
        "lineage": lineage,
        "strategy_family": profile["strategy_family"],
        "execution_authority": False,
        "paper_mutation_allowed": False,
        "live_authority": False,
        "directions": ["long", "short"],
        "synthetic_short": True,
        "short_funding_model": "excluded_research_only",
        "leverage": "1.0",
        "minimum_hold_minutes": 0,
        "max_hold_minutes": profile["max_hold_minutes"],
        "recovery_start_minutes": profile[
            "recovery_start_minutes"
        ],
        "entry_window_end": (
            normalized_entry_window_end.isoformat()
            if normalized_entry_window_end is not None
            else None
        ),
        "initial_capital_usd": _money(initial_capital_usd),
        "final_capital_usd": _money(capital),
        "return_pct": _pct(return_pct),
        "max_drawdown_pct": _pct(max_drawdown),
        "trade_count": len(trades),
        "wins": wins,
        "losses": losses,
        "flats": flats,
        "win_rate_pct": _pct(
            Decimal(wins) / Decimal(len(trades)) * ONE_HUNDRED
            if trades
            else ZERO
        ),
        "mean_holding_minutes": _pct(mean_holding),
        "mean_allocation_pct": _pct(
            mean_allocation * ONE_HUNDRED
        ),
        "direction_entries": dict(sorted(direction_entries.items())),
        "exit_reason_counts": dict(sorted(exit_reasons.items())),
        "setup_rejection_counts": dict(
            sorted(setup_rejections.items())
        ),
        "setup_rejection_detail_counts": dict(
            sorted(setup_rejection_details.items())
        ),
        "zone_lock_events": zone_lock_events,
        "remaining_zone_locks": zone_locks,
        "risk_per_trade_pct": profile[
            "risk_per_trade_pct"
        ],
        "maximum_allocation_pct": profile[
            "maximum_allocation_pct"
        ],
        "minimum_net_profit_pct": profile[
            "minimum_net_profit_pct"
        ],
        "minimum_gross_room_pct": profile[
            "minimum_gross_room_pct"
        ],
        "total_entry_fees_usd": _money(total_entry_fees),
        "total_exit_fees_usd": _money(total_exit_fees),
        "total_slippage_cost_usd": _money(total_slippage),
        "trades": trades,
        "warnings": [
            (
                "SHORT results are synthetic directional research only; "
                "borrow, funding, liquidation and exchange margin rules "
                "are intentionally excluded."
            ),
            (
                "No result from this runner grants PAPER, Risk Guard, "
                "promotion or LIVE authority."
            ),
        ],
    }
