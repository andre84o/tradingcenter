from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from decimal import Decimal, InvalidOperation
from hashlib import sha256
import json
from statistics import median
from typing import Any, Iterable

from app.services.loss_path_analyzer import (
    ANALYZER_VERSION as LOSS_PATH_ANALYZER_VERSION,
    estimate_break_even_mfe_pct,
)


REPLAY_VERSION = "fixed-entry-counterfactual-replay-v1"
REPLAY_POLICY_VERSION = "frozen-friction-conservative-intrabar-v1"
GRID_VERSION = "friction-relative-exit-grid-v1"
MULTIPLE_COMPARISONS_METHOD = "deterministic_grid_no_inference_v1"

ZERO = Decimal("0")
ONE = Decimal("1")
ONE_HUNDRED = Decimal("100")
BPS = Decimal("10000")
EPSILON = Decimal("0.00000001")

ACTIVATION_MULTIPLIERS = (
    Decimal("1.00"),
    Decimal("1.25"),
    Decimal("1.50"),
    Decimal("2.00"),
)
PROFIT_LOCK_RETENTION_FRACTIONS = (
    Decimal("0.25"),
    Decimal("0.50"),
    Decimal("0.75"),
)
TRAIL_DISTANCE_MULTIPLIERS = (
    Decimal("0.25"),
    Decimal("0.50"),
    Decimal("0.75"),
    Decimal("1.00"),
)
TAKE_PROFIT_MULTIPLIERS = (
    Decimal("1.00"),
    Decimal("1.25"),
    Decimal("1.50"),
    Decimal("2.00"),
    Decimal("2.50"),
    Decimal("3.00"),
)


@dataclass(frozen=True)
class ExitPolicyVariant:
    variant_id: str
    family: str
    parameters: dict[str, str]


@dataclass(frozen=True)
class SimulationResult:
    activated: bool
    activation_at: datetime | None
    exited_by_policy: bool
    exit_at: datetime
    exit_market_price: Decimal | None
    exit_reason: str
    intrabar_ambiguous: bool = False
    intrabar_ambiguous_reason: str | None = None


def _d(value: Any) -> Decimal | None:
    if value is None or isinstance(value, bool):
        return None
    try:
        parsed = Decimal(str(value))
    except (InvalidOperation, TypeError, ValueError):
        return None
    return parsed if parsed.is_finite() else None


def _require_decimal(value: Any, name: str) -> Decimal:
    parsed = _d(value)
    if parsed is None:
        raise ValueError(f"{name} must be a finite number")
    return parsed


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


def _metric(value: Decimal | None) -> str | None:
    if value is None:
        return None
    return str(value.quantize(Decimal("0.00000001")))


def _minutes(delta: timedelta) -> str:
    seconds = Decimal(str(delta.total_seconds()))
    return _metric(seconds / Decimal("60")) or "0.00000000"


def _fingerprint(value: Any) -> str:
    payload = json.dumps(
        value,
        sort_keys=True,
        separators=(",", ":"),
        default=str,
    )
    return sha256(payload.encode("utf-8")).hexdigest()


def _candle_open_time(candle: dict[str, Any]) -> datetime:
    return _time(candle["open_time"])


def _candle_close_time(candle: dict[str, Any]) -> datetime:
    return _candle_open_time(candle) + timedelta(minutes=1)


def _canonical_path(
    candles: Iterable[dict[str, Any]],
    *,
    opened_at: datetime,
    closed_at: datetime,
) -> list[dict[str, Any]]:
    rows = sorted(
        (dict(item) for item in candles),
        key=_candle_open_time,
    )
    return [
        row
        for row in rows
        if (
            _candle_close_time(row) > opened_at
            and _candle_close_time(row) <= closed_at
        )
    ]


def path_fingerprint(candles: list[dict[str, Any]]) -> str:
    payload = [
        {
            "open_time": _candle_open_time(row).isoformat(),
            "open": str(row.get("open")),
            "high": str(row.get("high")),
            "low": str(row.get("low")),
            "close": str(row.get("close")),
        }
        for row in candles
    ]
    return _fingerprint(payload)


def _market_price_for_return(
    entry_fill_price: Decimal,
    market_return_pct: Decimal,
) -> Decimal:
    return entry_fill_price * (
        ONE + market_return_pct / ONE_HUNDRED
    )


def _counterfactual_net_return_pct(
    *,
    entry_fill_price: Decimal,
    exit_market_price: Decimal,
    fee_bps: Decimal,
    slippage_bps: Decimal,
) -> tuple[Decimal, Decimal]:
    fee = fee_bps / BPS
    slippage = slippage_bps / BPS
    exit_fill = exit_market_price * (ONE - slippage)
    entry_cash_per_unit = entry_fill_price * (ONE + fee)
    exit_cash_per_unit = exit_fill * (ONE - fee)
    net_return = (
        (exit_cash_per_unit - entry_cash_per_unit)
        / entry_cash_per_unit
        * ONE_HUNDRED
    )
    return net_return, exit_fill


def validate_frozen_friction(
    *,
    fee_bps: Decimal,
    slippage_bps: Decimal,
    stored_break_even_mfe_pct: Decimal,
) -> Decimal:
    expected = estimate_break_even_mfe_pct(
        fee_bps=fee_bps,
        slippage_bps=slippage_bps,
    )
    if abs(expected - stored_break_even_mfe_pct) > EPSILON:
        raise ValueError(
            "Frozen loss-path friction does not reproduce "
            "stored break-even"
        )
    return expected


def build_exit_policy_grid(
    friction_pct: Decimal,
) -> list[ExitPolicyVariant]:
    if friction_pct <= ZERO:
        raise ValueError("friction_pct must be positive")

    variants: list[ExitPolicyVariant] = []

    for multiplier in ACTIVATION_MULTIPLIERS:
        activation = friction_pct * multiplier
        variants.append(
            ExitPolicyVariant(
                variant_id=f"breakeven:a{multiplier}",
                family="cost_aware_breakeven",
                parameters={
                    "activation_multiplier": str(multiplier),
                    "activation_return_pct": _metric(activation) or "0",
                    "stop_return_pct": _metric(friction_pct) or "0",
                },
            )
        )

    for multiplier in ACTIVATION_MULTIPLIERS[1:]:
        activation = friction_pct * multiplier
        excess = activation - friction_pct
        for retention in PROFIT_LOCK_RETENTION_FRACTIONS:
            lock_return = friction_pct + excess * retention
            variants.append(
                ExitPolicyVariant(
                    variant_id=(
                        f"profit_lock:a{multiplier}:r{retention}"
                    ),
                    family="profit_lock",
                    parameters={
                        "activation_multiplier": str(multiplier),
                        "activation_return_pct": (
                            _metric(activation) or "0"
                        ),
                        "retention_fraction": str(retention),
                        "lock_return_pct": (
                            _metric(lock_return) or "0"
                        ),
                    },
                )
            )

    for multiplier in ACTIVATION_MULTIPLIERS:
        activation = friction_pct * multiplier
        for distance_multiplier in TRAIL_DISTANCE_MULTIPLIERS:
            distance = friction_pct * distance_multiplier
            variants.append(
                ExitPolicyVariant(
                    variant_id=(
                        f"trailing:a{multiplier}:"
                        f"d{distance_multiplier}"
                    ),
                    family="trailing_stop",
                    parameters={
                        "activation_multiplier": str(multiplier),
                        "activation_return_pct": (
                            _metric(activation) or "0"
                        ),
                        "trail_distance_multiplier": str(
                            distance_multiplier
                        ),
                        "trail_distance_pct": (
                            _metric(distance) or "0"
                        ),
                        "floor_return_pct": (
                            _metric(friction_pct) or "0"
                        ),
                    },
                )
            )

    for multiplier in TAKE_PROFIT_MULTIPLIERS:
        target = friction_pct * multiplier
        variants.append(
            ExitPolicyVariant(
                variant_id=f"take_profit:t{multiplier}",
                family="take_profit_sensitivity",
                parameters={
                    "target_multiplier": str(multiplier),
                    "target_return_pct": _metric(target) or "0",
                },
            )
        )

    return variants


def _fallback(
    *,
    actual_exit_at: datetime,
    activated: bool = False,
    activation_at: datetime | None = None,
    ambiguous: bool = False,
    reason: str | None = None,
) -> SimulationResult:
    return SimulationResult(
        activated=activated,
        activation_at=activation_at,
        exited_by_policy=False,
        exit_at=actual_exit_at,
        exit_market_price=None,
        exit_reason="actual_exit_fallback",
        intrabar_ambiguous=ambiguous,
        intrabar_ambiguous_reason=reason,
    )


def _stop_exit(
    *,
    candle: dict[str, Any],
    market_price: Decimal,
    reason: str,
    activation_at: datetime,
    ambiguous: bool = False,
    ambiguous_reason: str | None = None,
) -> SimulationResult:
    return SimulationResult(
        activated=True,
        activation_at=activation_at,
        exited_by_policy=True,
        exit_at=_candle_close_time(candle),
        exit_market_price=market_price,
        exit_reason=reason,
        intrabar_ambiguous=ambiguous,
        intrabar_ambiguous_reason=ambiguous_reason,
    )


def _result_net_return(
    result: SimulationResult,
    *,
    actual_return_pct: Decimal,
    entry_fill_price: Decimal,
    fee_bps: Decimal,
    slippage_bps: Decimal,
) -> Decimal:
    if not result.exited_by_policy:
        return actual_return_pct
    if result.exit_market_price is None:
        raise ValueError("Policy exit is missing market price")
    value, _ = _counterfactual_net_return_pct(
        entry_fill_price=entry_fill_price,
        exit_market_price=result.exit_market_price,
        fee_bps=fee_bps,
        slippage_bps=slippage_bps,
    )
    return value


def _worse_result(
    left: SimulationResult,
    right: SimulationResult,
    *,
    actual_return_pct: Decimal,
    entry_fill_price: Decimal,
    fee_bps: Decimal,
    slippage_bps: Decimal,
    ambiguous_reason: str,
) -> SimulationResult:
    left_return = _result_net_return(
        left,
        actual_return_pct=actual_return_pct,
        entry_fill_price=entry_fill_price,
        fee_bps=fee_bps,
        slippage_bps=slippage_bps,
    )
    right_return = _result_net_return(
        right,
        actual_return_pct=actual_return_pct,
        entry_fill_price=entry_fill_price,
        fee_bps=fee_bps,
        slippage_bps=slippage_bps,
    )
    chosen = left if left_return <= right_return else right
    return SimulationResult(
        activated=chosen.activated,
        activation_at=chosen.activation_at,
        exited_by_policy=chosen.exited_by_policy,
        exit_at=chosen.exit_at,
        exit_market_price=chosen.exit_market_price,
        exit_reason=chosen.exit_reason,
        intrabar_ambiguous=True,
        intrabar_ambiguous_reason=ambiguous_reason,
    )


def _simulate_fixed_stop(
    *,
    path: list[dict[str, Any]],
    activation_price: Decimal,
    stop_price: Decimal,
    actual_exit_at: datetime,
    actual_return_pct: Decimal,
    entry_fill_price: Decimal,
    fee_bps: Decimal,
    slippage_bps: Decimal,
    exit_reason: str,
) -> SimulationResult:
    def walk(
        index: int,
        *,
        active: bool,
        activation_at: datetime | None,
    ) -> SimulationResult:
        for i in range(index, len(path)):
            candle = path[i]
            open_price = _require_decimal(candle.get("open"), "open")
            high = _require_decimal(candle.get("high"), "high")
            low = _require_decimal(candle.get("low"), "low")
            close_time = _candle_close_time(candle)
            open_time = _candle_open_time(candle)

            if active:
                assert activation_at is not None
                if open_price <= stop_price:
                    return _stop_exit(
                        candle=candle,
                        market_price=open_price,
                        reason=exit_reason,
                        activation_at=activation_at,
                    )
                if low <= stop_price:
                    return _stop_exit(
                        candle=candle,
                        market_price=stop_price,
                        reason=exit_reason,
                        activation_at=activation_at,
                    )
                continue

            if open_price >= activation_price:
                activation_at = open_time
                active = True
                if low <= stop_price:
                    return _stop_exit(
                        candle=candle,
                        market_price=stop_price,
                        reason=exit_reason,
                        activation_at=activation_at,
                    )
                continue

            if high < activation_price:
                continue

            activation_at = close_time
            if low <= stop_price:
                immediate = _stop_exit(
                    candle=candle,
                    market_price=stop_price,
                    reason=exit_reason,
                    activation_at=activation_at,
                    ambiguous=True,
                    ambiguous_reason=(
                        "activation_and_stop_same_candle"
                    ),
                )
                continued = walk(
                    i + 1,
                    active=True,
                    activation_at=activation_at,
                )
                return _worse_result(
                    immediate,
                    continued,
                    actual_return_pct=actual_return_pct,
                    entry_fill_price=entry_fill_price,
                    fee_bps=fee_bps,
                    slippage_bps=slippage_bps,
                    ambiguous_reason=(
                        "activation_and_stop_same_candle"
                    ),
                )
            active = True

        return _fallback(
            actual_exit_at=actual_exit_at,
            activated=active,
            activation_at=activation_at,
        )

    return walk(0, active=False, activation_at=None)


def _simulate_trailing(
    *,
    path: list[dict[str, Any]],
    activation_price: Decimal,
    floor_price: Decimal,
    trail_distance_pct: Decimal,
    actual_exit_at: datetime,
    actual_return_pct: Decimal,
    entry_fill_price: Decimal,
    fee_bps: Decimal,
    slippage_bps: Decimal,
) -> SimulationResult:
    distance_ratio = trail_distance_pct / ONE_HUNDRED

    def stop_for_peak(peak: Decimal) -> Decimal:
        return max(
            floor_price,
            peak * (ONE - distance_ratio),
        )

    def walk(
        index: int,
        *,
        active: bool,
        activation_at: datetime | None,
        peak: Decimal | None,
    ) -> SimulationResult:
        for i in range(index, len(path)):
            candle = path[i]
            open_price = _require_decimal(candle.get("open"), "open")
            high = _require_decimal(candle.get("high"), "high")
            low = _require_decimal(candle.get("low"), "low")
            close_time = _candle_close_time(candle)
            open_time = _candle_open_time(candle)

            if not active:
                if open_price >= activation_price:
                    active = True
                    activation_at = open_time
                    peak = open_price
                elif high >= activation_price:
                    activation_at = close_time
                    new_peak = high
                    new_stop = stop_for_peak(new_peak)
                    if low <= new_stop:
                        immediate = _stop_exit(
                            candle=candle,
                            market_price=new_stop,
                            reason="trailing_stop_exit",
                            activation_at=activation_at,
                            ambiguous=True,
                            ambiguous_reason=(
                                "activation_and_trailing_stop_same_candle"
                            ),
                        )
                        continued = walk(
                            i + 1,
                            active=True,
                            activation_at=activation_at,
                            peak=new_peak,
                        )
                        return _worse_result(
                            immediate,
                            continued,
                            actual_return_pct=actual_return_pct,
                            entry_fill_price=entry_fill_price,
                            fee_bps=fee_bps,
                            slippage_bps=slippage_bps,
                            ambiguous_reason=(
                                "activation_and_trailing_stop_same_candle"
                            ),
                        )
                    active = True
                    peak = new_peak
                    continue
                else:
                    continue

            assert active
            assert activation_at is not None
            assert peak is not None
            prior_stop = stop_for_peak(peak)
            if open_price <= prior_stop:
                return _stop_exit(
                    candle=candle,
                    market_price=open_price,
                    reason="trailing_stop_exit",
                    activation_at=activation_at,
                )
            if low <= prior_stop:
                return _stop_exit(
                    candle=candle,
                    market_price=prior_stop,
                    reason="trailing_stop_exit",
                    activation_at=activation_at,
                )

            if high <= peak:
                continue

            new_peak = high
            new_stop = stop_for_peak(new_peak)
            if low <= new_stop:
                immediate = _stop_exit(
                    candle=candle,
                    market_price=new_stop,
                    reason="trailing_stop_exit",
                    activation_at=activation_at,
                    ambiguous=True,
                    ambiguous_reason=(
                        "new_peak_and_trailing_stop_same_candle"
                    ),
                )
                continued = walk(
                    i + 1,
                    active=True,
                    activation_at=activation_at,
                    peak=new_peak,
                )
                return _worse_result(
                    immediate,
                    continued,
                    actual_return_pct=actual_return_pct,
                    entry_fill_price=entry_fill_price,
                    fee_bps=fee_bps,
                    slippage_bps=slippage_bps,
                    ambiguous_reason=(
                        "new_peak_and_trailing_stop_same_candle"
                    ),
                )
            peak = new_peak

        return _fallback(
            actual_exit_at=actual_exit_at,
            activated=active,
            activation_at=activation_at,
        )

    return walk(
        0,
        active=False,
        activation_at=None,
        peak=None,
    )


def _simulate_take_profit(
    *,
    path: list[dict[str, Any]],
    target_price: Decimal,
    actual_exit_at: datetime,
) -> SimulationResult:
    for candle in path:
        open_price = _require_decimal(candle.get("open"), "open")
        high = _require_decimal(candle.get("high"), "high")
        if open_price >= target_price:
            return SimulationResult(
                activated=True,
                activation_at=_candle_open_time(candle),
                exited_by_policy=True,
                exit_at=_candle_open_time(candle),
                exit_market_price=target_price,
                exit_reason="take_profit_exit",
            )
        if high >= target_price:
            return SimulationResult(
                activated=True,
                activation_at=_candle_close_time(candle),
                exited_by_policy=True,
                exit_at=_candle_close_time(candle),
                exit_market_price=target_price,
                exit_reason="take_profit_exit",
            )
    return _fallback(actual_exit_at=actual_exit_at)


def validate_source_trade_path(
    *,
    source_trade: dict[str, Any],
    observation: dict[str, Any],
    candles: Iterable[dict[str, Any]],
) -> list[dict[str, Any]]:
    if not source_trade.get("path_complete"):
        raise ValueError("Replay source trade path is not complete")

    opened_at = _time(observation["opened_at"])
    closed_at = _time(observation["closed_at"])
    entry_price = _require_decimal(
        observation.get("average_entry_price_usd"),
        "average_entry_price_usd",
    )
    path = _canonical_path(
        candles,
        opened_at=opened_at,
        closed_at=closed_at,
    )
    expected_samples = int(source_trade.get("candle_samples") or 0)
    if expected_samples <= 0 or len(path) != expected_samples:
        raise ValueError(
            "Replay path does not match frozen source candle count"
        )

    peak_row = max(
        path,
        key=lambda row: _require_decimal(row.get("high"), "high"),
    )
    peak_price = _require_decimal(peak_row.get("high"), "high")
    low_price = min(
        _require_decimal(row.get("low"), "low")
        for row in path
    )
    mfe = max(
        ZERO,
        (peak_price / entry_price - ONE) * ONE_HUNDRED,
    )
    mae = max(
        ZERO,
        (ONE - low_price / entry_price) * ONE_HUNDRED,
    )
    stored_mfe = _require_decimal(
        source_trade.get("market_path_mfe_pct"),
        "source market_path_mfe_pct",
    )
    stored_mae = _require_decimal(
        source_trade.get("market_path_mae_pct"),
        "source market_path_mae_pct",
    )
    if abs(mfe - stored_mfe) > Decimal("0.00000002"):
        raise ValueError(
            "Replay path MFE differs from frozen loss-path source"
        )
    if abs(mae - stored_mae) > Decimal("0.00000002"):
        raise ValueError(
            "Replay path MAE differs from frozen loss-path source"
        )

    stored_mfe_at = source_trade.get("mfe_at")
    if stored_mfe_at:
        peak_at = _candle_close_time(peak_row)
        if peak_at != _time(stored_mfe_at):
            raise ValueError(
                "Replay path MFE time differs from frozen source"
            )

    source_final = _require_decimal(
        source_trade.get("final_return_pct"),
        "source final_return_pct",
    )
    observation_final = _require_decimal(
        observation.get("net_return_pct"),
        "observation net_return_pct",
    )
    if abs(source_final - observation_final) > EPSILON:
        raise ValueError(
            "Replay actual return differs from frozen source"
        )

    return path


def _simulate_variant(
    *,
    variant: ExitPolicyVariant,
    path: list[dict[str, Any]],
    observation: dict[str, Any],
    source_trade: dict[str, Any],
    fee_bps: Decimal,
    slippage_bps: Decimal,
    friction_pct: Decimal,
) -> dict[str, Any]:
    entry_price = _require_decimal(
        observation.get("average_entry_price_usd"),
        "average_entry_price_usd",
    )
    actual_return = _require_decimal(
        observation.get("net_return_pct"),
        "net_return_pct",
    )
    opened_at = _time(observation["opened_at"])
    actual_exit_at = _time(observation["closed_at"])
    mfe_at = (
        _time(source_trade["mfe_at"])
        if source_trade.get("mfe_at")
        else None
    )

    params = variant.parameters
    if variant.family == "cost_aware_breakeven":
        activation_return = _require_decimal(
            params["activation_return_pct"],
            "activation_return_pct",
        )
        stop_return = _require_decimal(
            params["stop_return_pct"],
            "stop_return_pct",
        )
        simulation = _simulate_fixed_stop(
            path=path,
            activation_price=_market_price_for_return(
                entry_price,
                activation_return,
            ),
            stop_price=_market_price_for_return(
                entry_price,
                stop_return,
            ),
            actual_exit_at=actual_exit_at,
            actual_return_pct=actual_return,
            entry_fill_price=entry_price,
            fee_bps=fee_bps,
            slippage_bps=slippage_bps,
            exit_reason="cost_aware_breakeven_exit",
        )
    elif variant.family == "profit_lock":
        activation_return = _require_decimal(
            params["activation_return_pct"],
            "activation_return_pct",
        )
        lock_return = _require_decimal(
            params["lock_return_pct"],
            "lock_return_pct",
        )
        simulation = _simulate_fixed_stop(
            path=path,
            activation_price=_market_price_for_return(
                entry_price,
                activation_return,
            ),
            stop_price=_market_price_for_return(
                entry_price,
                lock_return,
            ),
            actual_exit_at=actual_exit_at,
            actual_return_pct=actual_return,
            entry_fill_price=entry_price,
            fee_bps=fee_bps,
            slippage_bps=slippage_bps,
            exit_reason="profit_lock_exit",
        )
    elif variant.family == "trailing_stop":
        activation_return = _require_decimal(
            params["activation_return_pct"],
            "activation_return_pct",
        )
        trail_distance = _require_decimal(
            params["trail_distance_pct"],
            "trail_distance_pct",
        )
        simulation = _simulate_trailing(
            path=path,
            activation_price=_market_price_for_return(
                entry_price,
                activation_return,
            ),
            floor_price=_market_price_for_return(
                entry_price,
                friction_pct,
            ),
            trail_distance_pct=trail_distance,
            actual_exit_at=actual_exit_at,
            actual_return_pct=actual_return,
            entry_fill_price=entry_price,
            fee_bps=fee_bps,
            slippage_bps=slippage_bps,
        )
    elif variant.family == "take_profit_sensitivity":
        target_return = _require_decimal(
            params["target_return_pct"],
            "target_return_pct",
        )
        simulation = _simulate_take_profit(
            path=path,
            target_price=_market_price_for_return(
                entry_price,
                target_return,
            ),
            actual_exit_at=actual_exit_at,
        )
    else:
        raise ValueError(
            f"Unsupported replay family={variant.family}"
        )

    counterfactual_return = _result_net_return(
        simulation,
        actual_return_pct=actual_return,
        entry_fill_price=entry_price,
        fee_bps=fee_bps,
        slippage_bps=slippage_bps,
    )
    exit_fill: Decimal | None = None
    if simulation.exited_by_policy:
        assert simulation.exit_market_price is not None
        _, exit_fill = _counterfactual_net_return_pct(
            entry_fill_price=entry_price,
            exit_market_price=simulation.exit_market_price,
            fee_bps=fee_bps,
            slippage_bps=slippage_bps,
        )

    improvement = counterfactual_return - actual_return
    activation_at = simulation.activation_at
    activation_time = (
        activation_at - opened_at
        if activation_at is not None
        else None
    )
    cf_holding = simulation.exit_at - opened_at
    actual_holding = actual_exit_at - opened_at

    return {
        "trade_learning_outcome_id": str(observation["id"]),
        "symbol": observation.get("symbol"),
        "variant_id": variant.variant_id,
        "family": variant.family,
        "parameters": dict(variant.parameters),
        "actual_net_return_pct": _metric(actual_return),
        "counterfactual_net_return_pct": _metric(
            counterfactual_return
        ),
        "improvement_pct_points": _metric(improvement),
        "saved_loss": improvement > EPSILON,
        "became_profitable": (
            actual_return <= ZERO
            and counterfactual_return > ZERO
        ),
        "policy_activated": simulation.activated,
        "policy_triggered_exit": simulation.exited_by_policy,
        "activation_at": (
            activation_at.isoformat()
            if activation_at is not None
            else None
        ),
        "activation_time_minutes": (
            _minutes(activation_time)
            if activation_time is not None
            else None
        ),
        "mfe_at": (
            mfe_at.isoformat()
            if mfe_at is not None
            else None
        ),
        "time_to_mfe_minutes": source_trade.get(
            "time_to_mfe_minutes"
        ),
        "activation_before_mfe": (
            activation_at <= mfe_at
            if activation_at is not None and mfe_at is not None
            else None
        ),
        "counterfactual_exit_at": simulation.exit_at.isoformat(),
        "counterfactual_exit_reason": simulation.exit_reason,
        "counterfactual_exit_market_price": (
            _metric(simulation.exit_market_price)
            if simulation.exit_market_price is not None
            else None
        ),
        "counterfactual_exit_fill_price": _metric(exit_fill),
        "counterfactual_holding_minutes": _minutes(cf_holding),
        "holding_time_change_minutes": _minutes(
            cf_holding - actual_holding
        ),
        "intrabar_ambiguous": simulation.intrabar_ambiguous,
        "intrabar_ambiguous_reason": (
            simulation.intrabar_ambiguous_reason
        ),
    }


def _aggregate_variant(
    variant: ExitPolicyVariant,
    rows: list[dict[str, Any]],
) -> dict[str, Any]:
    improvements = [
        _require_decimal(
            row["improvement_pct_points"],
            "improvement_pct_points",
        )
        for row in rows
    ]
    counterfactual_returns = [
        _require_decimal(
            row["counterfactual_net_return_pct"],
            "counterfactual_net_return_pct",
        )
        for row in rows
    ]
    total = len(rows)
    activated = sum(
        1 for row in rows if row["policy_activated"]
    )
    improved = sum(
        1
        for value in improvements
        if value > EPSILON
    )
    worsened = sum(
        1
        for value in improvements
        if value < -EPSILON
    )
    became_profitable = sum(
        1 for row in rows if row["became_profitable"]
    )
    ambiguous = sum(
        1 for row in rows if row["intrabar_ambiguous"]
    )

    return {
        "variant_id": variant.variant_id,
        "family": variant.family,
        "parameters": dict(variant.parameters),
        "trades_total": total,
        "activated_count": activated,
        "activation_coverage_pct": _metric(
            (
                Decimal(activated)
                / Decimal(total)
                * ONE_HUNDRED
            )
            if total
            else ZERO
        ),
        "trades_improved": improved,
        "losses_saved": improved,
        "trades_worsened": worsened,
        "trades_unchanged": total - improved - worsened,
        "became_profitable": became_profitable,
        "mean_improvement_pct_points": _metric(
            (
                sum(improvements, ZERO)
                / Decimal(total)
            )
            if total
            else ZERO
        ),
        "median_improvement_pct_points": _metric(
            Decimal(str(median(improvements)))
            if improvements
            else ZERO
        ),
        "worst_case_improvement_pct_points": _metric(
            min(improvements) if improvements else ZERO
        ),
        "best_case_improvement_pct_points": _metric(
            max(improvements) if improvements else ZERO
        ),
        "mean_counterfactual_return_pct": _metric(
            (
                sum(counterfactual_returns, ZERO)
                / Decimal(total)
            )
            if total
            else ZERO
        ),
        "median_counterfactual_return_pct": _metric(
            Decimal(str(median(counterfactual_returns)))
            if counterfactual_returns
            else ZERO
        ),
        "intrabar_ambiguous_count": ambiguous,
        "intrabar_ambiguous_pct": _metric(
            (
                Decimal(ambiguous)
                / Decimal(total)
                * ONE_HUNDRED
            )
            if total
            else ZERO
        ),
        "recovery_breadth": improved - worsened,
    }


def _ranking_key(row: dict[str, Any]) -> tuple[Any, ...]:
    return (
        -int(row["recovery_breadth"]),
        -_require_decimal(
            row["median_improvement_pct_points"],
            "median_improvement_pct_points",
        ),
        -_require_decimal(
            row["worst_case_improvement_pct_points"],
            "worst_case_improvement_pct_points",
        ),
        -int(row["became_profitable"]),
        int(row["intrabar_ambiguous_count"]),
        -_require_decimal(
            row["mean_improvement_pct_points"],
            "mean_improvement_pct_points",
        ),
        -_require_decimal(
            row["activation_coverage_pct"],
            "activation_coverage_pct",
        ),
        str(row["variant_id"]),
    )


def run_fixed_entry_counterfactual_replay(
    *,
    source_analysis_run_id: str,
    source_result: dict[str, Any],
    observations_by_id: dict[str, dict[str, Any]],
    candles_by_trade_id: dict[str, list[dict[str, Any]]],
    source_result_fingerprint: str,
    market_data_provider: str,
) -> dict[str, Any]:
    if (
        source_result.get("analyzer_version")
        != LOSS_PATH_ANALYZER_VERSION
    ):
        raise ValueError(
            "Replay requires a Loss/Path Failure Analyzer v1 source"
        )

    fee_bps = _require_decimal(
        source_result.get("fee_bps"),
        "source fee_bps",
    )
    slippage_bps = _require_decimal(
        source_result.get("slippage_bps"),
        "source slippage_bps",
    )
    stored_break_even = _require_decimal(
        source_result.get("estimated_break_even_mfe_pct"),
        "source estimated_break_even_mfe_pct",
    )
    friction = validate_frozen_friction(
        fee_bps=fee_bps,
        slippage_bps=slippage_bps,
        stored_break_even_mfe_pct=stored_break_even,
    )

    source_trades = [
        dict(row)
        for row in source_result.get("trade_paths") or []
        if (
            isinstance(row, dict)
            and row.get("path_complete")
            and row.get("primary_failure")
            == "PROFIT_GIVEBACK_LOSS"
        )
    ]
    if not source_trades:
        raise ValueError(
            "Source run contains no complete PROFIT_GIVEBACK_LOSS trades"
        )

    variants = build_exit_policy_grid(friction)
    per_trade_results: list[dict[str, Any]] = []
    path_fingerprints: dict[str, str] = {}

    for source_trade in source_trades:
        trade_id = str(
            source_trade.get("trade_learning_outcome_id") or ""
        )
        if not trade_id:
            raise ValueError(
                "Source trade is missing trade_learning_outcome_id"
            )
        observation = observations_by_id.get(trade_id)
        if observation is None:
            raise ValueError(
                f"Missing PAPER observation for source trade {trade_id}"
            )
        path = validate_source_trade_path(
            source_trade=source_trade,
            observation=observation,
            candles=candles_by_trade_id.get(trade_id, []),
        )
        path_fingerprints[trade_id] = path_fingerprint(path)

        for variant in variants:
            per_trade_results.append(
                _simulate_variant(
                    variant=variant,
                    path=path,
                    observation=observation,
                    source_trade=source_trade,
                    fee_bps=fee_bps,
                    slippage_bps=slippage_bps,
                    friction_pct=friction,
                )
            )

    by_variant: dict[str, list[dict[str, Any]]] = {}
    variant_lookup = {
        variant.variant_id: variant
        for variant in variants
    }
    for row in per_trade_results:
        by_variant.setdefault(
            str(row["variant_id"]),
            [],
        ).append(row)

    aggregates = [
        _aggregate_variant(
            variant_lookup[variant_id],
            rows,
        )
        for variant_id, rows in sorted(by_variant.items())
    ]
    ranked_variants = sorted(
        aggregates,
        key=_ranking_key,
    )
    for index, row in enumerate(ranked_variants, start=1):
        row["recovery_rank"] = index

    family_best: list[dict[str, Any]] = []
    families = sorted(
        {variant.family for variant in variants}
    )
    for family in families:
        candidates = [
            row
            for row in ranked_variants
            if row["family"] == family
        ]
        best = min(candidates, key=_ranking_key)
        family_best.append(
            {
                "family": family,
                "best_variant_id": best["variant_id"],
                "best_variant_recovery_rank": best["recovery_rank"],
                "best_variant_metrics": {
                    key: best[key]
                    for key in (
                        "activation_coverage_pct",
                        "trades_improved",
                        "losses_saved",
                        "trades_worsened",
                        "became_profitable",
                        "mean_improvement_pct_points",
                        "median_improvement_pct_points",
                        "worst_case_improvement_pct_points",
                        "best_case_improvement_pct_points",
                        "intrabar_ambiguous_count",
                        "recovery_breadth",
                    )
                },
            }
        )
    family_best.sort(
        key=lambda item: _ranking_key(
            next(
                row
                for row in ranked_variants
                if row["variant_id"]
                == item["best_variant_id"]
            )
        )
    )
    for index, row in enumerate(family_best, start=1):
        row["recovery_family_rank"] = index

    lineage = source_result.get("lineage")
    symbol = source_result.get("symbol")
    observation_start = source_result.get("observation_start")
    observation_end = source_result.get("observation_end")

    replay_input = {
        "source_analysis_run_id": source_analysis_run_id,
        "source_result_fingerprint": source_result_fingerprint,
        "market_data_provider": market_data_provider,
        "fee_bps": _metric(fee_bps),
        "slippage_bps": _metric(slippage_bps),
        "break_even_mfe_pct": _metric(friction),
        "grid_version": GRID_VERSION,
        "path_fingerprints": dict(sorted(path_fingerprints.items())),
    }

    return {
        "analyzer_version": REPLAY_VERSION,
        "analysis_policy_version": REPLAY_POLICY_VERSION,
        "feature_registry_version": GRID_VERSION,
        "strategy_version": str(
            source_result.get("strategy_version")
            or lineage
            or "unknown"
        ),
        "data_source": "paper",
        "lineage": lineage,
        "symbol": symbol,
        "observation_start": observation_start,
        "observation_end": observation_end,
        "sample_size": len(source_trades),
        "winner_count": 0,
        "loser_count": len(source_trades),
        "flat_count": 0,
        "features_tested": len(variants),
        "comparisons_performed": (
            len(variants) * len(source_trades)
        ),
        "multiple_comparisons_method": (
            MULTIPLE_COMPARISONS_METHOD
        ),
        "evidence_quality": "weak",
        "source_analysis_run_id": source_analysis_run_id,
        "source_analyzer_version": LOSS_PATH_ANALYZER_VERSION,
        "source_result_fingerprint": source_result_fingerprint,
        "replay_input_fingerprint": _fingerprint(replay_input),
        "frozen_friction": {
            "fee_bps": _metric(fee_bps),
            "slippage_bps": _metric(slippage_bps),
            "break_even_mfe_pct": _metric(friction),
        },
        "market_data_provider": market_data_provider,
        "grid_version": GRID_VERSION,
        "policy_families": [
            "cost_aware_breakeven",
            "profit_lock",
            "trailing_stop",
            "take_profit_sensitivity",
        ],
        "variant_count": len(variants),
        "trade_count": len(source_trades),
        "per_trade_results": per_trade_results,
        "variant_recovery_ranking": ranked_variants,
        "family_recovery_ranking": family_best,
        "ranking_policy": (
            "recovery_breadth_then_median_then_worst_case_"
            "then_profitability_then_ambiguity_then_mean_"
            "then_coverage_v1"
        ),
        "ranking_scope": (
            "loss_only_hypothesis_recovery_not_strategy_selection"
        ),
        "authority": {
            "execution_authority": False,
            "paper_mutation_allowed": False,
            "candidate_creation_allowed": False,
            "automatic_experiment_start_allowed": False,
            "promotion_allowed": False,
        },
        "next_stage": "full_historical_walk_forward_required",
        "warnings": [
            "Replay uses only PROFIT_GIVEBACK_LOSS trades and is selection-biased by design.",
            "Recovery ranking cannot establish strategy-level performance.",
            "Full historical walk-forward must include winners, losers, capital reuse, cooldown, exposure, and later entries.",
            "Intrabar high/low ordering is unknown in 1m OHLC; ambiguous stop cases use the worse deterministic branch.",
            "earlier_signal_exit is intentionally excluded because v1 has no score path.",
            "No candidate, PAPER mutation, promotion, or automatic downstream experiment is created.",
        ],
        "feature_findings": [],
    }


def fingerprint_source_result(
    source_result: dict[str, Any],
) -> str:
    return _fingerprint(source_result)
