from bisect import bisect_left, bisect_right
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from decimal import Decimal
from typing import Any, Callable
from uuid import uuid4

from app.domain.models import BacktestMode, PaperOrderRequest, TradeAction
from app.services.paper import execute_paper_order, paper_fill_price
from app.services.market_regime import classify_point_in_time_regime
from app.services.feature_history import build_feature_history
from app.services.feature_history_contract import (
    history_requirement_manifest,
    history_requirement_manifest_fingerprint,
)
from app.services.historical_liquidity import (
    DEFAULT_MAX_VOLUME_PARTICIPATION_PCT,
    limit_fill_to_candle_liquidity,
)
from app.services.quant import (
    compute_quant_snapshot,
    compute_quant_snapshot_from_prepared_frame,
    prepare_quant_frame,
)
from app.services.risk import RiskContext, evaluate_risk
from app.services.agent_strategy import (
    SCORE_NORMALIZATION_ACTIVE_V2,
    SCORE_NORMALIZATION_LEGACY_V1,
    evaluate_higher_timeframe_entry_filter,
    evaluate_primary_timeframe_entry_filter,
    evaluate_required_component_gate,
    score_agent,
)
from app.services.research_feature_engine import (
    history_requirements_for_genome,
)
from app.services.strategy_registry import (
    WEIGHTED_SIGNAL_V1,
    evaluate_registered_strategy,
    get_strategy_definition,
    normalize_research_exit_policy,
    required_timeframes_for_genome,
    research_max_hold_minutes_for_genome,
)

ZERO = Decimal("0")
ONE = Decimal("1")
ProgressCallback = Callable[[dict[str, Any]], None]
EntryGate = Callable[[dict[str, Any]], bool]
EntryRiskPlan = Callable[[dict[str, Any]], dict[str, Any] | None]


@dataclass(slots=True)
class PreparedMultitimeframeBacktest:
    symbol: str
    base_interval_minutes: int
    evaluation_interval_minutes: int
    history_candles: int
    min_candles: int
    ordered_sets: dict[int, list[dict[str, Any]]]
    evaluation_points: list[
        tuple[
            dict[str, Any],
            datetime,
            dict[int, dict[str, Any]],
        ]
    ]
    quant_snapshot_computations: int
    vwap_estimated: bool
    evaluation_start: datetime | None
    evaluation_end: datetime | None


def _d(value: Any, default: str = "0") -> Decimal:
    try:
        return Decimal(str(value))
    except Exception:
        return Decimal(default)


def _time(value: Any) -> datetime:
    parsed = datetime.fromisoformat(str(value).replace("Z", "+00:00"))
    if parsed.tzinfo is None:
        parsed = parsed.replace(tzinfo=timezone.utc)
    return parsed


def _ordered_candles(
    candles: list[dict[str, Any]],
) -> list[dict[str, Any]]:
    return sorted(candles, key=lambda item: _time(item["open_time"]))


def _utc_time(value: datetime | None) -> datetime | None:
    if value is None:
        return None
    if value.tzinfo is None:
        return value.replace(tzinfo=timezone.utc)
    return value.astimezone(timezone.utc)


def _money(value: Decimal) -> str:
    return str(value.quantize(Decimal("0.00000001")))


def _metric(value: Decimal) -> str:
    return str(value.quantize(Decimal("0.00000001")))


def _pending_liquidity_quantity(
    order: dict[str, Any],
    *,
    fill_price_usd: Decimal,
) -> Decimal:
    if fill_price_usd <= ZERO:
        return ZERO
    action = order.get("action")
    if action == TradeAction.BUY:
        return max(
            ZERO,
            _d(order.get("remaining_notional_usd")),
        ) / fill_price_usd
    return max(
        ZERO,
        _d(order.get("remaining_quantity")),
    )


def _candle_close_time(
    candle: dict[str, Any],
    interval_minutes: int,
) -> datetime:
    return _time(candle["open_time"]) + timedelta(
        minutes=interval_minutes
    )


def _detect_intrabar_protective_exit(
    *,
    base_candles: list[dict[str, Any]],
    base_close_times: list[datetime],
    after: datetime,
    through: datetime,
    base_interval_minutes: int = 1,
    stop_loss: Decimal | None,
    take_profit: Decimal | None,
) -> dict[str, Any] | None:
    start = bisect_right(base_close_times, after)
    end = bisect_right(base_close_times, through)

    for index in range(start, end):
        candle = base_candles[index]
        candle_open = _d(candle.get("open"))
        candle_high = _d(candle.get("high"))
        candle_low = _d(candle.get("low"))

        stop_touched = (
            stop_loss is not None
            and candle_low <= stop_loss
        )
        take_touched = (
            take_profit is not None
            and candle_high >= take_profit
        )

        if not stop_touched and not take_touched:
            continue

        both_touched = stop_touched and take_touched
        if stop_touched:
            market_price = (
                min(stop_loss, candle_open)
                if stop_loss is not None
                else candle_open
            )
            reason = "stop_loss_exit"
        else:
            market_price = take_profit
            reason = "take_profit_exit"

        return {
            "reason": reason,
            "trigger_time": base_close_times[index],
            "market_price_usd": market_price,
            "base_candle_open_time": _time(
                candle["open_time"]
            ).isoformat(),
            "base_candle_interval_minutes": (
                base_interval_minutes
            ),
            "stop_touched": stop_touched,
            "take_profit_touched": take_touched,
            "both_touched": both_touched,
            "tie_break_rule": (
                "stop_first_conservative"
                if both_touched
                else None
            ),
            "trigger_time_resolution": "base_candle_close",
        }

    return None


def _detect_intrabar_trailing_exit(
    *,
    base_candles: list[dict[str, Any]],
    base_close_times: list[datetime],
    after: datetime,
    through: datetime,
    entry_price: Decimal,
    activation_pct: Decimal,
    trail_pct: Decimal,
    prior_high: Decimal | None,
) -> tuple[dict[str, Any] | None, Decimal | None]:
    """Research-only trailing exit using prior closed base-candle highs."""

    if entry_price <= ZERO:
        raise ValueError("Trailing research entry price must be positive")
    if (
        activation_pct <= ZERO
        or activation_pct >= ONE
        or trail_pct <= ZERO
        or trail_pct >= ONE
    ):
        raise ValueError(
            "Trailing research activation/trail must be fractions > 0 and < 1"
        )

    start = bisect_right(base_close_times, after)
    end = bisect_right(base_close_times, through)
    high_water = prior_high
    activation_price = entry_price * (ONE + activation_pct)

    for index in range(start, end):
        candle = base_candles[index]
        candle_open = _d(candle.get("open"))
        candle_high = _d(candle.get("high"))
        candle_low = _d(candle.get("low"))

        if (
            high_water is not None
            and high_water >= activation_price
        ):
            stop_price = high_water * (ONE - trail_pct)
            if candle_low <= stop_price:
                market_price = min(stop_price, candle_open)
                return (
                    {
                        "reason": "research_trailing_stop_exit",
                        "trigger_time": base_close_times[index],
                        "market_price_usd": market_price,
                        "base_candle_open_time": _time(
                            candle["open_time"]
                        ).isoformat(),
                        "base_candle_interval_minutes": 1,
                        "activation_pct": str(activation_pct),
                        "trail_pct": str(trail_pct),
                        "entry_reference_price_usd": str(entry_price),
                        "prior_high_water_usd": str(high_water),
                        "trailing_stop_price_usd": str(stop_price),
                        "gap_through": candle_open < stop_price,
                        "lookahead_rule": (
                            "prior_closed_base_candles_only"
                        ),
                        "trigger_time_resolution": "base_candle_close",
                    },
                    high_water,
                )

        if candle_high > ZERO and (
            high_water is None
            or candle_high > high_water
        ):
            high_water = candle_high

    return None, high_water


RESEARCH_EXIT_POLICY_V2_VERSION = "research-exit-policy-v2"


def _new_research_exit_v2_state(
    *,
    entry_price: Decimal,
    initial_stop: Decimal | None,
    atr_value: Decimal | None,
) -> dict[str, Any]:
    """Per-trade state for the v2 research exit policy (long only).

    ``r_unit`` is the initial risk per unit, entry minus initial stop.
    Without a valid initial stop the R-based mechanisms stay disabled.
    """
    r_unit = (
        entry_price - initial_stop
        if initial_stop is not None
        and ZERO < initial_stop < entry_price
        else None
    )
    return {
        "entry_price": entry_price,
        "initial_stop": initial_stop,
        "r_unit": r_unit,
        "stop": initial_stop,
        "stop_source": "initial" if initial_stop is not None else None,
        "high_water": None,
        "partial_done": False,
        "breakeven_done": False,
        "atr_value": atr_value,
        "events": [],
    }


_V2_STOP_REASONS = {
    "initial": "stop_loss_exit",
    "breakeven": "research_breakeven_stop_exit",
    "pct_trail": "research_trailing_stop_exit",
    "atr_trail": "research_atr_trailing_stop_exit",
}


def _scan_research_exit_v2(
    *,
    base_candles: list[dict[str, Any]],
    base_close_times: list[datetime],
    after: datetime,
    through: datetime,
    state: dict[str, Any],
    policy: dict[str, Any],
    take_profit: Decimal | None,
    allow_partial: bool,
) -> dict[str, Any] | None:
    """Walk closed base candles in (after, through] for one v2 trade.

    Per candle, in this order: the effective stop known from earlier
    candles (initial, breakeven or trail, whichever is highest), then the
    fixed take-profit, then the scale-out trigger, then the breakeven
    trigger, then the trail update from the new high. A stop raised in a
    candle applies from the next candle, so no candle uses its own high to
    stop itself out (no intrabar look-ahead). The stop only ever rises.

    Returns the first event that needs an order: ``kind == "exit"`` for a
    full close or ``kind == "partial"`` for a scale-out, the latter with
    ``resume_after`` so the caller can continue the scan for the rest.
    """
    entry = state["entry_price"]
    r_unit = state["r_unit"]
    partial = policy.get("partial_exit")
    breakeven = policy.get("breakeven")
    atr_trail = policy.get("atr_trail")
    pct_activation = (
        _d(policy["activation_pct"])
        if policy.get("activation_pct") is not None
        else None
    )
    pct_trail = (
        _d(policy["trail_pct"])
        if policy.get("trail_pct") is not None
        else None
    )

    start = bisect_right(base_close_times, after)
    end = bisect_right(base_close_times, through)
    for index in range(start, end):
        candle = base_candles[index]
        candle_open = _d(candle.get("open"))
        candle_high = _d(candle.get("high"))
        candle_low = _d(candle.get("low"))
        close_time = base_close_times[index]
        open_iso = _time(candle["open_time"]).isoformat()

        stop = state["stop"]
        stop_touched = stop is not None and candle_low <= stop
        take_touched = (
            take_profit is not None and candle_high >= take_profit
        )
        if stop_touched:
            source = state["stop_source"]
            return {
                "kind": "exit",
                "reason": _V2_STOP_REASONS.get(source, "stop_loss_exit"),
                "trigger_time": close_time,
                "market_price_usd": min(stop, candle_open),
                "base_candle_open_time": open_iso,
                "stop_price_usd": str(stop),
                "stop_source": source,
                "gap_through": candle_open < stop,
                "take_profit_touched": take_touched,
                "both_touched": take_touched,
                "tie_break_rule": (
                    "stop_first_conservative" if take_touched else None
                ),
                "policy_version": RESEARCH_EXIT_POLICY_V2_VERSION,
                "lookahead_rule": "stop_from_prior_closed_base_candles_only",
                "trigger_time_resolution": "base_candle_close",
            }
        if take_touched:
            return {
                "kind": "exit",
                "reason": "take_profit_exit",
                "trigger_time": close_time,
                "market_price_usd": take_profit,
                "base_candle_open_time": open_iso,
                "stop_price_usd": str(stop) if stop is not None else None,
                "stop_source": state["stop_source"],
                "policy_version": RESEARCH_EXIT_POLICY_V2_VERSION,
                "trigger_time_resolution": "base_candle_close",
            }

        partial_event: dict[str, Any] | None = None
        if (
            allow_partial
            and partial is not None
            and r_unit is not None
            and not state["partial_done"]
        ):
            trigger_r = _d(partial["trigger_r"])
            trigger_price = entry + trigger_r * r_unit
            if candle_high >= trigger_price:
                state["partial_done"] = True
                partial_event = {
                    "kind": "partial",
                    "event": "partial_exit",
                    "trigger_time": close_time,
                    "market_price_usd": trigger_price,
                    "base_candle_open_time": open_iso,
                    "partial_exit_r": str(trigger_r),
                    "partial_exit_fraction": str(partial["fraction"]),
                    "partial_exit_price": str(trigger_price),
                    "resume_after": close_time,
                }

        if (
            breakeven is not None
            and r_unit is not None
            and not state["breakeven_done"]
        ):
            trigger_r = _d(breakeven["trigger_r"])
            if candle_high >= entry + trigger_r * r_unit:
                state["breakeven_done"] = True
                new_stop = entry + _d(breakeven["offset_r"]) * r_unit
                raised = state["stop"] is None or new_stop > state["stop"]
                if raised:
                    state["stop"] = new_stop
                    state["stop_source"] = "breakeven"
                state["events"].append(
                    {
                        "event": "breakeven",
                        "time": close_time.isoformat(),
                        "breakeven_triggered_at_r": str(trigger_r),
                        "breakeven_stop_price": str(new_stop),
                        "stop_raised": raised,
                    }
                )

        if candle_high > ZERO and (
            state["high_water"] is None
            or candle_high > state["high_water"]
        ):
            state["high_water"] = candle_high
        high_water = state["high_water"]
        if high_water is not None:
            candidate: Decimal | None = None
            source: str | None = None
            if atr_trail is not None:
                atr_value = state["atr_value"]
                activation_r = atr_trail.get("activation_r")
                # With activation_r the trail waits until the high is that
                # many R above the entry; without a valid R it never starts.
                trail_active = activation_r is None or (
                    r_unit is not None
                    and high_water >= entry + _d(activation_r) * r_unit
                )
                if (
                    trail_active
                    and atr_value is not None
                    and atr_value > ZERO
                ):
                    candidate = (
                        high_water
                        - _d(atr_trail["atr_multiple"]) * atr_value
                    )
                    source = "atr_trail"
            elif pct_activation is not None and pct_trail is not None:
                if high_water >= entry * (ONE + pct_activation):
                    candidate = high_water * (ONE - pct_trail)
                    source = "pct_trail"
            if (
                candidate is not None
                and candidate > ZERO
                and (state["stop"] is None or candidate > state["stop"])
            ):
                state["stop"] = candidate
                state["stop_source"] = source
                if source == "atr_trail":
                    state["events"].append(
                        {
                            "event": "atr_trail_update",
                            "time": close_time.isoformat(),
                            "high_water_usd": str(high_water),
                            "atr_value": str(state["atr_value"]),
                            "atr_trail_stop_price": str(candidate),
                        }
                    )

        if partial_event is not None:
            return partial_event

    return None


def _trade_path_metrics(
    *,
    trade: dict[str, Any],
    base_candles: list[dict[str, Any]],
    base_close_times: list[datetime],
) -> dict[str, Any]:
    entry_time = _time(trade["entry_time"])
    exit_time = _time(trade["exit_time"])
    entry_price = _d(
        trade.get("entry_fill_price_usd")
        or trade.get("entry_market_price_usd")
    )
    exit_reason = str(trade.get("exit_reason") or "")
    exit_price = _d(
        trade.get("exit_market_price_usd")
    )

    if entry_price <= ZERO or exit_time <= entry_time:
        return {
            "mfe_pct": "0.00000000",
            "mae_pct": "0.00000000",
            "mfe_r": None,
            "mae_r": None,
            "time_to_mfe_minutes": 0,
            "time_to_mae_minutes": 0,
        }

    start = bisect_right(base_close_times, entry_time)
    end = bisect_right(base_close_times, exit_time)

    max_price = entry_price
    min_price = entry_price
    max_time = entry_time
    min_time = entry_time

    for index in range(start, end):
        candle = base_candles[index]
        close_time = base_close_times[index]
        high = _d(candle.get("high"))
        low = _d(candle.get("low"))

        if (
            close_time == exit_time
            and exit_reason == "stop_loss_exit"
        ):
            high = _d(candle.get("open"))
            low = exit_price
        elif (
            close_time == exit_time
            and exit_reason == "take_profit_exit"
        ):
            high = exit_price
            low = _d(candle.get("open"))

        if high > max_price:
            max_price = high
            max_time = close_time
        if low < min_price:
            min_price = low
            min_time = close_time

    mfe = max(ZERO, max_price - entry_price)
    mae = max(ZERO, entry_price - min_price)
    mfe_pct = (mfe / entry_price) * Decimal("100")
    mae_pct = (mae / entry_price) * Decimal("100")

    stop = (
        _d(trade.get("stop_loss_price_usd"))
        if trade.get("stop_loss_price_usd") is not None
        else None
    )
    initial_risk = (
        entry_price - stop
        if stop is not None and stop < entry_price
        else None
    )

    return {
        "max_favorable_price_usd": _money(max_price),
        "max_adverse_price_usd": _money(min_price),
        "mfe_pct": _metric(mfe_pct),
        "mae_pct": _metric(mae_pct),
        "mfe_r": (
            _metric(mfe / initial_risk)
            if initial_risk is not None
            and initial_risk > ZERO
            else None
        ),
        "mae_r": (
            _metric(mae / initial_risk)
            if initial_risk is not None
            and initial_risk > ZERO
            else None
        ),
        "initial_risk_per_unit_usd": (
            _money(initial_risk)
            if initial_risk is not None
            and initial_risk > ZERO
            else None
        ),
        "time_to_mfe_minutes": max(
            0,
            int(
                (max_time - entry_time).total_seconds()
                // 60
            ),
        ),
        "time_to_mae_minutes": max(
            0,
            int(
                (min_time - entry_time).total_seconds()
                // 60
            ),
        ),
    }


def _post_exit_metrics(
    *,
    trade: dict[str, Any],
    base_candles: list[dict[str, Any]],
    base_close_times: list[datetime],
    horizons_minutes: tuple[int, ...] = (15, 60, 240),
    evaluation_end: datetime | None = None,
) -> dict[str, Any]:
    exit_time = _time(trade["exit_time"])
    exit_price = _d(
        trade.get("exit_fill_price_usd")
        or trade.get("exit_market_price_usd")
    )
    if exit_price <= ZERO:
        return {}

    outputs: dict[str, Any] = {}
    start = bisect_right(base_close_times, exit_time)

    for horizon in horizons_minutes:
        target = exit_time + timedelta(minutes=horizon)
        if evaluation_end is not None and target > evaluation_end:
            outputs[str(horizon)] = {"available": False}
            continue

        target_index = bisect_left(
            base_close_times,
            target,
        )
        if target_index >= len(base_close_times):
            outputs[str(horizon)] = {"available": False}
            continue

        if base_close_times[target_index] < target:
            outputs[str(horizon)] = {"available": False}
            continue

        window = base_candles[
            start : target_index + 1
        ]
        if not window:
            outputs[str(horizon)] = {"available": False}
            continue

        close_price = _d(
            base_candles[target_index].get("close")
        )
        max_high = max(
            _d(candle.get("high"))
            for candle in window
        )
        min_low = min(
            _d(candle.get("low"))
            for candle in window
        )

        outputs[str(horizon)] = {
            "available": True,
            "close_return_pct": _metric(
                (
                    close_price / exit_price
                    - Decimal("1")
                )
                * Decimal("100")
            ),
            "max_up_pct": _metric(
                max(
                    ZERO,
                    (max_high / exit_price - Decimal("1"))
                    * Decimal("100"),
                )
            ),
            "max_down_pct": _metric(
                max(
                    ZERO,
                    (Decimal("1") - min_low / exit_price)
                    * Decimal("100"),
                )
            ),
            "samples": len(window),
        }

    return outputs


def _build_trade_audit_record(
    *,
    entry: dict[str, Any],
    fill: Any,
    exit_time: datetime,
    exit_market_price: Decimal,
    exit_score: Decimal,
    exit_quant_score: Decimal,
    exit_timeframe_scores: dict[str, float],
    exit_reason: str,
    exit_strategy_snapshot: dict[str, Any] | None = None,
    exit_intrabar: dict[str, Any] | None = None,
) -> tuple[dict[str, Any], Decimal]:
    entry_time = entry.get("entry_time", exit_time)
    quantity = _d(
        entry.get("quantity"),
        str(fill.quantity),
    )
    entry_market_price = _d(
        entry.get("entry_market_price_usd"),
        str(fill.average_entry_price_before_usd),
    )
    entry_fill_price = _d(
        entry.get("entry_fill_price_usd"),
        str(fill.average_entry_price_before_usd),
    )
    entry_cash_before = _d(
        entry.get("cash_balance_before_usd"),
        str(fill.cash_balance_before_usd),
    )
    entry_fee = _d(entry.get("entry_fee_usd"))
    entry_slippage = _d(
        entry.get("entry_slippage_cost_usd")
    )
    prior_exit_quantity = _d(
        entry.get("partial_exit_quantity")
    )
    prior_exit_market_value = _d(
        entry.get("partial_exit_market_value_usd")
    )
    prior_exit_fill_value = _d(
        entry.get("partial_exit_fill_value_usd")
    )
    prior_exit_fee = _d(
        entry.get("partial_exit_fee_usd")
    )
    prior_exit_slippage = _d(
        entry.get("partial_exit_slippage_cost_usd")
    )
    total_exit_quantity = (
        prior_exit_quantity + fill.quantity
    )
    effective_exit_market_price = exit_market_price
    effective_exit_fill_price = fill.fill_price_usd
    if total_exit_quantity > ZERO:
        effective_exit_market_price = (
            prior_exit_market_value
            + exit_market_price * fill.quantity
        ) / total_exit_quantity
        effective_exit_fill_price = (
            prior_exit_fill_value
            + fill.fill_price_usd * fill.quantity
        ) / total_exit_quantity

    gross_pnl = (
        effective_exit_market_price - entry_market_price
    ) * quantity
    net_pnl = (
        fill.cash_balance_after_usd - entry_cash_before
    )
    holding_minutes = max(
        0,
        int(
            (exit_time - entry_time).total_seconds()
            // 60
        ),
    )

    record = {
        "entry_time": entry_time.isoformat(),
        "entry_market_price_usd": _money(
            entry_market_price
        ),
        "entry_fill_price_usd": _money(
            entry_fill_price
        ),
        "entry_score": str(
            _d(entry.get("entry_score"))
        ),
        "entry_quant_score": str(
            _d(entry.get("entry_quant_score"))
        ),
        "entry_timeframe_scores": (
            entry.get("entry_timeframe_scores")
            or {}
        ),
        "entry_risk_plan": entry.get(
            "entry_risk_plan"
        ),
        "entry_market_regime": entry.get(
            "entry_market_regime"
        ),
        "entry_strategy_snapshot": entry.get(
            "entry_strategy_snapshot"
        ),
        "stop_loss_price_usd": (
            _money(
                _d(entry.get("stop_loss_price_usd"))
            )
            if entry.get("stop_loss_price_usd")
            is not None
            else None
        ),
        "take_profit_price_usd": (
            _money(
                _d(entry.get("take_profit_price_usd"))
            )
            if entry.get("take_profit_price_usd")
            is not None
            else None
        ),
        "exit_time": exit_time.isoformat(),
        "exit_market_price_usd": _money(
            effective_exit_market_price
        ),
        "exit_fill_price_usd": _money(
            effective_exit_fill_price
        ),
        "exit_score": str(exit_score),
        "exit_quant_score": str(exit_quant_score),
        "exit_timeframe_scores": dict(
            exit_timeframe_scores
        ),
        "exit_strategy_snapshot": exit_strategy_snapshot,
        "exit_reason": exit_reason,
        "exit_intrabar": exit_intrabar,
        "holding_minutes": holding_minutes,
        "quantity": _money(quantity),
        "gross_pnl_usd": _money(gross_pnl),
        "exchange_fee_usd": _money(
            entry_fee
            + prior_exit_fee
            + fill.exchange_fee_usd
        ),
        "slippage_cost_usd": _money(
            entry_slippage
            + prior_exit_slippage
            + fill.slippage_cost_usd
        ),
        "net_pnl_usd": _money(net_pnl),
    }
    return record, net_pnl


def _timeframe_weights(
    *,
    genome: dict[str, Any],
    timeframes: list[int],
) -> dict[int, Decimal]:
    configured = genome.get("timeframe_weights") or {}
    weights = {
        interval: max(
            ZERO,
            _d(configured.get(str(interval)), "0"),
        )
        for interval in timeframes
    }

    if sum(weights.values(), ZERO) <= ZERO:
        equal = ONE / Decimal(len(timeframes))
        return {interval: equal for interval in timeframes}

    return weights


def weighted_timeframe_score(
    *,
    snapshots: dict[int, dict[str, Any]],
    genome: dict[str, Any],
) -> Decimal:
    if not snapshots:
        return ZERO

    timeframes = sorted(snapshots)
    weights = _timeframe_weights(
        genome=genome,
        timeframes=timeframes,
    )
    numerator = ZERO
    denominator = ZERO

    for interval, snapshot in snapshots.items():
        weight = weights.get(interval, ZERO)
        if weight <= ZERO:
            continue
        score = max(
            -ONE,
            min(ONE, _d(snapshot.get("score"), "0")),
        )
        numerator += score * weight
        denominator += weight

    if denominator <= ZERO:
        return ZERO

    return max(-ONE, min(ONE, numerator / denominator))


# Only the deterministic Quant component is historically reconstructable.
# News, Macro and the legacy Chief/reserve are neutral and unavailable.
FAITHFUL_HISTORICAL_COMPONENT_AVAILABILITY: dict[str, bool] = {
    "quant": True,
    "news": False,
    "macro": False,
    "chief": False,
}


# Replay decision semantics, frozen into every walk-forward execution
# protocol. v1 is the pre-alignment replay (Python-Chief reserve kept in the
# legacy denominator, no live entry vetoes, RESEARCH on raw Quant); protocols
# that predate the key keep v1 so in-flight and historical experiments stay
# reproducible. v2 replays the live weighted decision: genome score with the
# live denominator, required-component gate and higher-timeframe filter.
REPLAY_SEMANTICS_LEGACY = "replay-decision-semantics-v1"
REPLAY_SEMANTICS_LIVE_ALIGNED = "replay-decision-semantics-v2"
REPLAY_SEMANTICS_VERSIONS = frozenset(
    {REPLAY_SEMANTICS_LEGACY, REPLAY_SEMANTICS_LIVE_ALIGNED}
)
# The live Claude Critic veto depends on an LLM output that has no
# point-in-time history, so replay never applies it.
REPLAY_CRITIC_VETO = "not_replayable_no_historical_llm_output"


def quant_only_strategy_score(
    *,
    quant_score: Decimal,
    genome: dict[str, Any],
    replay_semantics: str = REPLAY_SEMANTICS_LEGACY,
) -> Decimal:
    if replay_semantics == REPLAY_SEMANTICS_LIVE_ALIGNED:
        # Same denominator as the live Python-Chief runtime; the
        # required-component gate is a BUY veto in the replay loop, as live.
        return score_agent(
            genome=genome,
            quant=quant_score,
            news=None,
            macro=None,
            chief=None,
            component_availability=dict(
                FAITHFUL_HISTORICAL_COMPONENT_AVAILABILITY
            ),
            normalization_policy=_replay_normalization_policy(genome),
            exclude_python_chief_reserve=True,
        ).score
    if replay_semantics != REPLAY_SEMANTICS_LEGACY:
        raise ValueError(
            f"Unsupported replay decision semantics: {replay_semantics}"
        )
    weights = genome.get("weights") or {}
    quant_weight = _d(weights.get("quant"), "1")
    if (
        str(genome.get("score_normalization_policy") or "").strip()
        == SCORE_NORMALIZATION_ACTIVE_V2
    ):
        # active-contributors-v2 rescales over historically available
        # contributors only (Quant). required-component-gate-v1 is always
        # enforced under v2, so a lineage that requires News/Macro can
        # never reach a BUY in a faithful replay. The veto is BUY-only:
        # positive scores are capped at zero while exit scores are kept.
        gate = evaluate_required_component_gate(
            genome=genome,
            normalization_policy=SCORE_NORMALIZATION_ACTIVE_V2,
            contribution_available=dict(
                FAITHFUL_HISTORICAL_COMPONENT_AVAILABILITY
            ),
        )
        denominator = abs(quant_weight)
        if denominator <= ZERO:
            return ZERO
        score = score_agent(
            genome=genome,
            quant=quant_score,
            news=None,
            macro=None,
            chief=None,
            component_availability=dict(
                FAITHFUL_HISTORICAL_COMPONENT_AVAILABILITY
            ),
            normalization_policy=SCORE_NORMALIZATION_ACTIVE_V2,
            exclude_python_chief_reserve=False,
        ).score
        if gate["mode"] == "enforced" and not gate["passed"]:
            score = min(score, ZERO)
        return score

    return score_agent(
        genome=genome,
        quant=quant_score,
        news=None,
        macro=None,
        chief=None,
        component_availability=dict(
            FAITHFUL_HISTORICAL_COMPONENT_AVAILABILITY
        ),
        normalization_policy=SCORE_NORMALIZATION_LEGACY_V1,
        # replay-decision-semantics-v1 keeps the pre-availability-fix chief
        # reserve in the legacy denominator.
        exclude_python_chief_reserve=False,
    ).score


def replay_strategy_timeframes(
    genome: dict[str, Any],
    replay_semantics: str,
) -> tuple[int, ...]:
    """Timeframes a replay needs; legacy replay never read the HTF filter."""
    if replay_semantics == REPLAY_SEMANTICS_LEGACY:
        return required_timeframes_for_genome(
            {
                key: value
                for key, value in genome.items()
                if key != "higher_timeframe_entry_filter"
            }
        )
    return required_timeframes_for_genome(genome)


def _replay_normalization_policy(genome: dict[str, Any]) -> str:
    policy = str(
        genome.get("score_normalization_policy")
        or SCORE_NORMALIZATION_LEGACY_V1
    ).strip()
    if policy not in {
        SCORE_NORMALIZATION_LEGACY_V1,
        SCORE_NORMALIZATION_ACTIVE_V2,
    }:
        policy = SCORE_NORMALIZATION_LEGACY_V1
    return policy


def weighted_replay_decision(
    *,
    genome: dict[str, Any],
    quant_score: Decimal,
    snapshots: dict[Any, dict[str, Any]],
    mode: BacktestMode,
    replay_semantics: str,
    research_raw_quant_score: bool = False,
) -> dict[str, Any]:
    """Score and BUY-only entry vetoes of a weighted_signal_v1 replay step.

    ``research_raw_quant_score`` is an explicit RESEARCH-only opt-out for
    isolating the multi-timeframe Quant signal: it skips the genome score
    and every agent veto, so its results are not agent-architecture
    evidence.
    """
    if replay_semantics == REPLAY_SEMANTICS_LEGACY:
        return {
            "score": (
                quant_score
                if mode == BacktestMode.RESEARCH
                else quant_only_strategy_score(
                    quant_score=quant_score,
                    genome=genome,
                )
            ),
            "score_source": (
                "raw_quant"
                if mode == BacktestMode.RESEARCH
                else "genome_legacy_replay"
            ),
            "entry_vetoes": [],
        }
    if replay_semantics != REPLAY_SEMANTICS_LIVE_ALIGNED:
        raise ValueError(
            f"Unsupported replay decision semantics: {replay_semantics}"
        )
    if research_raw_quant_score:
        if mode != BacktestMode.RESEARCH:
            raise ValueError(
                "research_raw_quant_score is allowed only in research mode"
            )
        return {
            "score": quant_score,
            "score_source": "raw_quant_signal_isolation",
            "entry_vetoes": [],
        }

    policy = _replay_normalization_policy(genome)
    score = quant_only_strategy_score(
        quant_score=quant_score,
        genome=genome,
        replay_semantics=REPLAY_SEMANTICS_LIVE_ALIGNED,
    )
    entry_vetoes: list[str] = []
    gate = evaluate_required_component_gate(
        genome=genome,
        normalization_policy=policy,
        contribution_available=dict(
            FAITHFUL_HISTORICAL_COMPONENT_AVAILABILITY
        ),
    )
    if gate["mode"] == "enforced" and not gate["passed"]:
        entry_vetoes.append("required_component_gate")
    higher_timeframe = evaluate_higher_timeframe_entry_filter(
        genome=genome,
        symbol_snapshots=snapshots,
    )
    if higher_timeframe["enabled"] and not higher_timeframe["passed"]:
        entry_vetoes.append("higher_timeframe_filter")
    primary_timeframe = evaluate_primary_timeframe_entry_filter(
        genome=genome,
        symbol_snapshots=snapshots,
        entry_threshold=_d(genome.get("entry_threshold"), "0.35"),
    )
    if primary_timeframe["enabled"] and not primary_timeframe["passed"]:
        entry_vetoes.append("primary_timeframe_filter")
    # The News entry filter never vetoes in replay: News has no
    # point-in-time history (FAITHFUL_HISTORICAL_COMPONENT_AVAILABILITY),
    # and live unavailable News does not veto either.
    return {
        "score": score,
        "score_source": "genome_live_aligned",
        "entry_vetoes": entry_vetoes,
        "required_component_gate": gate,
        "higher_timeframe_entry_filter": higher_timeframe,
        "primary_timeframe_entry_filter": primary_timeframe,
    }


def _strategy_audit_snapshot(
    *,
    strategy_type: str,
    signal: Any | None,
    as_of: datetime,
    current_price: Decimal,
    quant_score: Decimal,
    timeframe_scores: dict[str, float],
    snapshots: dict[int, dict[str, Any]],
    source: str,
) -> dict[str, Any]:
    snapshot = (
        dict(signal.snapshot)
        if signal is not None
        and isinstance(signal.snapshot, dict)
        else {"strategy_type": strategy_type}
    )
    source_open_times = {
        str(interval): item.get("source_candle_open_time")
        for interval, item in snapshots.items()
        if isinstance(item, dict)
    }
    source_close_times: dict[str, str] = {}
    for interval, value in source_open_times.items():
        if value is None:
            continue
        source_close_times[interval] = (
            _time(value)
            + timedelta(minutes=int(interval))
        ).isoformat()

    snapshot["audit"] = {
        "point_in_time": True,
        "as_of": as_of.isoformat(),
        "current_price_usd": _money(current_price),
        "source": source,
        "signal_action": (
            signal.action.value
            if signal is not None
            else None
        ),
        "signal_score": (
            str(signal.score)
            if signal is not None
            else None
        ),
        "signal_confidence": (
            str(signal.confidence)
            if signal is not None
            else None
        ),
        "quant_score": str(quant_score),
        "timeframe_scores": dict(timeframe_scores),
        "source_candle_open_times": source_open_times,
        "source_candle_close_times": source_close_times,
    }
    return snapshot


def _replay_strategy_state_at_time(
    *,
    prepared: PreparedMultitimeframeBacktest,
    genome: dict[str, Any],
    context_timeframes: list[int],
    weighted_timeframes: list[int],
    as_of: datetime,
    current_price: Decimal,
    mode: BacktestMode,
    replay_semantics: str = REPLAY_SEMANTICS_LEGACY,
    research_raw_quant_score: bool = False,
) -> dict[str, Any]:
    snapshots: dict[int, dict[str, Any]] = {}
    for interval in context_timeframes:
        candles = prepared.ordered_sets[interval]
        open_times = [
            _time(item["open_time"])
            for item in candles
        ]
        close_before = as_of - timedelta(minutes=interval)
        end = bisect_right(open_times, close_before)
        if end < prepared.min_candles:
            raise ValueError(
                "Exit-time replay lost required closed-candle "
                f"history for {interval}m"
            )
        start = max(
            0,
            end - prepared.history_candles,
        )
        snapshots[interval] = compute_quant_snapshot(
            candles=candles[start:end],
            # No historical order book: see docs/architecture.md,
            # "Kända begränsningar i replay".
            order_book_imbalance=0.0,
            exchange="backtest",
            symbol=prepared.symbol,
            interval_minutes=interval,
            min_candles=prepared.min_candles,
            as_of=as_of,
        )

    weighted_snapshots = {
        interval: snapshots[interval]
        for interval in weighted_timeframes
    }
    quant_score = weighted_timeframe_score(
        snapshots=weighted_snapshots,
        genome=genome,
    )
    timeframe_scores = {
        str(interval): float(snapshot["score"])
        for interval, snapshot
        in weighted_snapshots.items()
    }

    feature_history: dict[
        int,
        list[dict[str, Any]],
    ] = {}
    history_requirements = history_requirements_for_genome(
        genome
    )
    if history_requirements:
        manifest = history_requirement_manifest(genome)
        fingerprint = (
            history_requirement_manifest_fingerprint(
                manifest
            )
        )
        cutoffs = {
            interval: snapshots.get(
                interval,
                {},
            ).get("source_candle_open_time")
            for interval in history_requirements
        }
        candle_open_times = {
            interval: [
                _time(item["open_time"])
                for item in prepared.ordered_sets.get(
                    interval,
                    [],
                )
            ]
            for interval in history_requirements
        }
        history_build = build_feature_history(
            requirement_manifest=manifest,
            requirement_fingerprint=fingerprint,
            candle_sets=prepared.ordered_sets,
            cutoff_open_times=cutoffs,
            candle_open_times=candle_open_times,
        )
        if history_build["ok"]:
            feature_history = history_build[
                "feature_history"
            ]

    signal = evaluate_registered_strategy(
        genome=genome,
        snapshots=snapshots,
        current_price=current_price,
        feature_history=feature_history,
    )
    score = (
        signal.score
        if signal is not None
        else weighted_replay_decision(
            genome=genome,
            quant_score=quant_score,
            snapshots=snapshots,
            mode=mode,
            replay_semantics=replay_semantics,
            research_raw_quant_score=research_raw_quant_score,
        )["score"]
    )
    strategy_type = get_strategy_definition(
        genome
    ).strategy_type
    return {
        "strategy_snapshot": _strategy_audit_snapshot(
            strategy_type=strategy_type,
            signal=signal,
            as_of=as_of,
            current_price=current_price,
            quant_score=quant_score,
            timeframe_scores=timeframe_scores,
            snapshots=snapshots,
            source="exit_time_closed_candle_replay",
        ),
        "strategy_score": score,
        "quant_score": quant_score,
        "timeframe_scores": timeframe_scores,
    }


def _emit_progress(
    callback: ProgressCallback | None,
    *,
    phase: str,
    completed: int,
    total: int,
) -> None:
    if callback is None:
        return

    callback(
        {
            "phase": phase,
            "completed": completed,
            "total": total,
            "percent": (
                round((completed / total) * 100, 1)
                if total > 0
                else 100.0
            ),
        }
    )


def prepare_multitimeframe_backtest(
    *,
    candle_sets: dict[int, list[dict[str, Any]]],
    symbol: str,
    base_interval_minutes: int,
    evaluation_interval_minutes: int = 15,
    history_candles: int = 120,
    min_candles: int = 40,
    evaluation_start: datetime | None = None,
    evaluation_end: datetime | None = None,
    progress_callback: ProgressCallback | None = None,
    progress_every: int = 100,
    skip_market_structure_intervals: set[int] | None = None,
    skip_price_action_intervals: set[int] | None = None,
) -> PreparedMultitimeframeBacktest:
    if not candle_sets:
        raise ValueError("Backtest requires candle data")
    if evaluation_interval_minutes <= 0:
        raise ValueError("evaluation_interval_minutes must be positive")
    if progress_every <= 0:
        raise ValueError("progress_every must be positive")
    if base_interval_minutes not in candle_sets:
        raise ValueError(
            "Base timeframe must exist in the supplied candle sets"
        )
    window_start = _utc_time(evaluation_start)
    window_end = _utc_time(evaluation_end)
    if (
        window_start is not None
        and window_end is not None
        and window_end <= window_start
    ):
        raise ValueError(
            "evaluation_end must be later than evaluation_start"
        )

    skip_market_structure = {
        int(interval)
        for interval in (
            skip_market_structure_intervals or set()
        )
    }
    skip_price_action = {
        int(interval)
        for interval in (
            skip_price_action_intervals or set()
        )
    }

    ordered_sets = {
        int(interval): _ordered_candles(candles)
        for interval, candles in candle_sets.items()
        if candles
    }
    if set(ordered_sets) != set(candle_sets):
        raise ValueError("Every timeframe must contain candle data")

    for interval, candles in ordered_sets.items():
        if len(candles) < min_candles:
            raise ValueError(
                f"Backtest needs at least {min_candles} candles "
                f"for {interval}m"
            )

    base_candles = ordered_sets[base_interval_minutes]
    if len(base_candles) < min_candles + 1:
        raise ValueError(
            f"Backtest needs at least {min_candles + 1} base candles"
        )

    open_times = {
        interval: [
            _time(item["open_time"])
            for item in candles
        ]
        for interval, candles in ordered_sets.items()
    }

    # Historical preparation repeatedly evaluates overlapping rolling
    # candle windows. Normalize each complete timeframe once, then slice the
    # already-typed pandas frame for each Quant snapshot. If normalization
    # would drop/reorder rows beyond the existing chronological ordering,
    # fall back to the public per-snapshot path so semantics stay unchanged.
    prepared_frames = {}
    for interval, candles in ordered_sets.items():
        frame = prepare_quant_frame(candles)
        frame_open_times = [
            value.to_pydatetime()
            for value in frame["open_time"]
        ]
        if (
            len(frame) == len(candles)
            and frame_open_times == open_times[interval]
        ):
            prepared_frames[interval] = frame

    first_ready_at = max(
        open_times[interval][min_candles - 1]
        + timedelta(minutes=interval)
        for interval in ordered_sets
    )

    due_points: list[tuple[dict[str, Any], datetime]] = []
    last_due_at: datetime | None = None
    for current in base_candles:
        now = _time(current["open_time"]) + timedelta(
            minutes=base_interval_minutes
        )
        if now < first_ready_at:
            continue
        if window_start is not None and now <= window_start:
            continue
        if window_end is not None and now > window_end:
            break
        if (
            last_due_at is not None
            and now
            < last_due_at
            + timedelta(minutes=evaluation_interval_minutes)
        ):
            continue
        due_points.append((current, now))
        last_due_at = now

    if not due_points:
        raise ValueError(
            "No overlapping period has enough closed candles "
            "for every timeframe"
        )

    snapshot_cache: dict[
        tuple[int, int],
        dict[str, Any],
    ] = {}
    evaluation_points: list[
        tuple[
            dict[str, Any],
            datetime,
            dict[int, dict[str, Any]],
        ]
    ] = []
    quant_snapshot_computations = 0
    total = len(due_points)

    _emit_progress(
        progress_callback,
        phase="quant_precompute",
        completed=0,
        total=total,
    )

    for index, (current, now) in enumerate(due_points, start=1):
        snapshots: dict[int, dict[str, Any]] = {}

        for interval, candles in ordered_sets.items():
            close_before = now - timedelta(minutes=interval)
            end = bisect_right(
                open_times[interval],
                close_before,
            )
            if end < min_candles:
                raise ValueError(
                    "Prepared evaluation point lost required "
                    f"history for {interval}m"
                )

            cache_key = (interval, end)
            snapshot = snapshot_cache.get(cache_key)
            if snapshot is None:
                start = max(0, end - history_candles)
                prepared_frame = prepared_frames.get(
                    interval
                )
                if prepared_frame is not None:
                    snapshot = (
                        compute_quant_snapshot_from_prepared_frame(
                            frame=prepared_frame.iloc[start:end],
                            # No historical order book: see
                            # docs/architecture.md, "Kända
                            # begränsningar i replay".
                            order_book_imbalance=0.0,
                            exchange="backtest",
                            symbol=symbol,
                            interval_minutes=interval,
                            min_candles=min_candles,
                            include_market_structure=(
                                interval
                                not in skip_market_structure
                            ),
                            include_price_action=(
                                interval
                                not in skip_price_action
                            ),
                        )
                    )
                else:
                    snapshot = compute_quant_snapshot(
                        candles=candles[start:end],
                        # No historical order book: see docs/architecture.md,
                        # "Kända begränsningar i replay".
                        order_book_imbalance=0.0,
                        exchange="backtest",
                        symbol=symbol,
                        interval_minutes=interval,
                        min_candles=min_candles,
                        as_of=now,
                        include_market_structure=(
                            interval
                            not in skip_market_structure
                        ),
                        include_price_action=(
                            interval
                            not in skip_price_action
                        ),
                    )
                snapshot_cache[cache_key] = snapshot
                quant_snapshot_computations += 1

            snapshots[interval] = snapshot

        evaluation_points.append(
            (current, now, snapshots)
        )

        if (
            index == total
            or index % progress_every == 0
        ):
            _emit_progress(
                progress_callback,
                phase="quant_precompute",
                completed=index,
                total=total,
            )

    vwap_estimated = any(
        bool(candle.get("_vwap_estimated"))
        for candles in ordered_sets.values()
        for candle in candles
    )

    return PreparedMultitimeframeBacktest(
        symbol=symbol,
        base_interval_minutes=base_interval_minutes,
        evaluation_interval_minutes=evaluation_interval_minutes,
        history_candles=history_candles,
        min_candles=min_candles,
        ordered_sets=ordered_sets,
        evaluation_points=evaluation_points,
        quant_snapshot_computations=quant_snapshot_computations,
        vwap_estimated=vwap_estimated,
        evaluation_start=window_start,
        evaluation_end=window_end,
    )


def slice_prepared_multitimeframe_backtest(
    *,
    prepared: PreparedMultitimeframeBacktest,
    evaluation_start: datetime,
    evaluation_end: datetime,
) -> PreparedMultitimeframeBacktest:
    window_start = _utc_time(evaluation_start)
    window_end = _utc_time(evaluation_end)
    if (
        window_start is None
        or window_end is None
        or window_end <= window_start
    ):
        raise ValueError(
            "Prepared slice requires a valid evaluation window"
        )

    points = [
        point
        for point in prepared.evaluation_points
        if point[1] > window_start
        and point[1] <= window_end
    ]
    if not points:
        raise ValueError(
            "Prepared slice contains no evaluation points"
        )

    return PreparedMultitimeframeBacktest(
        symbol=prepared.symbol,
        base_interval_minutes=(
            prepared.base_interval_minutes
        ),
        evaluation_interval_minutes=(
            prepared.evaluation_interval_minutes
        ),
        history_candles=prepared.history_candles,
        min_candles=prepared.min_candles,
        ordered_sets=prepared.ordered_sets,
        evaluation_points=points,
        quant_snapshot_computations=0,
        vwap_estimated=prepared.vwap_estimated,
        evaluation_start=window_start,
        evaluation_end=window_end,
    )


def _entry_risk_rejection_detail(
    *,
    now: datetime,
    price: Decimal,
    genome: dict[str, Any],
    snapshots: dict[int, dict[str, Any]],
    feature_history: dict[int, list[dict[str, Any]]],
    rejected_plan: dict[str, Any] | None,
) -> dict[str, Any]:
    """Research replay diagnostics only; never changes the risk decision."""
    plan = rejected_plan if isinstance(rejected_plan, dict) else {}
    detail: dict[str, Any] = {
        "timestamp": now.isoformat(),
        "rejection_reason": str(plan.get("reason") or "entry_risk_plan_not_approved"),
        "entry_price": str(price),
        "atr_value": None,
        "prior_high": None,
        "stop_distance_atr": None,
    }
    spec = genome.get("research_entry_risk")
    if not isinstance(spec, dict):
        return detail
    interval = spec.get("atr_timeframe_minutes")
    if isinstance(interval, bool) or not isinstance(interval, int):
        return detail
    snapshot = snapshots.get(interval) or snapshots.get(str(interval)) or {}

    def finite_decimal(value: Any) -> Decimal | None:
        if value is None or isinstance(value, bool):
            return None
        try:
            parsed = Decimal(str(value))
        except (ArithmeticError, TypeError, ValueError):
            return None
        return parsed if parsed.is_finite() else None

    atr = finite_decimal(snapshot.get("atr_14"))
    detail["atr_value"] = str(atr) if atr is not None else None

    reference = str(spec.get("reference") or "")
    if not reference:
        return detail
    detail["structure_reference"] = reference
    boundary = None
    if reference in {"prior_high_10", "prior_high_20"}:
        # Use the exact same point-in-time reference as the risk plan,
        # including UTC instant comparison for PostgreSQL timestamps.
        from app.services.backtest_analysis import _prior_high

        boundary = _prior_high(
            {"feature_history": feature_history},
            interval,
            snapshot,
            bars=int(reference.rsplit("_", 1)[-1]),
        )
        detail["prior_high"] = (
            str(boundary) if boundary is not None else None
        )
    elif reference in {"high_20", "low_20"}:
        boundary = finite_decimal(
            snapshot.get(
                "resistance_20" if reference == "high_20" else "support_20"
            )
        )
    detail["structure_reference_price"] = (
        str(boundary) if boundary is not None else None
    )
    buffer = finite_decimal(spec.get("buffer_atr_multiple"))
    if boundary is not None and atr is not None and atr > ZERO and buffer is not None:
        stop = boundary - buffer * atr
        cap = finite_decimal(spec.get("cap_distance_atr"))
        if cap is not None and price - stop > cap * atr:
            stop = price - cap * atr
        detail["stop_distance_atr"] = str((price - stop) / atr)
    return detail


def run_multitimeframe_backtest(
    *,
    candle_sets: dict[int, list[dict[str, Any]]],
    genome: dict[str, Any],
    symbol: str,
    base_interval_minutes: int,
    initial_capital_usd: Decimal,
    fee_bps: Decimal,
    slippage_bps: Decimal,
    assumed_ai_cost_per_15m_usd: Decimal = Decimal("0"),
    evaluation_interval_minutes: int = 15,
    mode: BacktestMode = BacktestMode.FAITHFUL,
    history_candles: int = 120,
    min_candles: int = 40,
    evaluation_start: datetime | None = None,
    evaluation_end: datetime | None = None,
    prepared: PreparedMultitimeframeBacktest | None = None,
    progress_callback: ProgressCallback | None = None,
    progress_every: int = 250,
    entry_gate: EntryGate | None = None,
    entry_risk_plan: EntryRiskPlan | None = None,
    research_exit_policy: dict[str, Any] | None = None,
    max_volume_participation_pct: Decimal = (
        DEFAULT_MAX_VOLUME_PARTICIPATION_PCT
    ),
    replay_semantics: str = REPLAY_SEMANTICS_LIVE_ALIGNED,
    research_raw_quant_score: bool = False,
) -> dict[str, Any]:
    if not candle_sets:
        raise ValueError("Backtest requires candle data")
    if replay_semantics not in REPLAY_SEMANTICS_VERSIONS:
        raise ValueError(
            f"Unsupported replay decision semantics: {replay_semantics}"
        )
    if research_raw_quant_score and mode != BacktestMode.RESEARCH:
        raise ValueError(
            "research_raw_quant_score is allowed only in research mode"
        )
    if evaluation_interval_minutes <= 0:
        raise ValueError("evaluation_interval_minutes must be positive")
    if progress_every <= 0:
        raise ValueError("progress_every must be positive")
    if base_interval_minutes not in candle_sets:
        raise ValueError(
            "Base timeframe must exist in the supplied candle sets"
        )
    if (
        max_volume_participation_pct <= ZERO
        or max_volume_participation_pct > ONE
    ):
        raise ValueError(
            "max_volume_participation_pct must be > 0 and <= 1"
        )

    frozen_research_exit_policy: dict[str, Any] | None = None
    research_trailing_activation_pct: Decimal | None = None
    research_trailing_trail_pct: Decimal | None = None
    research_exit_v2: dict[str, Any] | None = None
    if (
        isinstance(research_exit_policy, dict)
        and research_exit_policy.get("policy_version")
        == RESEARCH_EXIT_POLICY_V2_VERSION
    ):
        research_exit_v2 = normalize_research_exit_policy(
            research_exit_policy
        )
        frozen_research_exit_policy = dict(research_exit_v2)
    elif research_exit_policy is not None:
        if not isinstance(research_exit_policy, dict):
            raise ValueError(
                "research_exit_policy must be a mapping"
            )
        if (
            str(research_exit_policy.get("policy_version") or "")
            != "profit-protection-trailing-v1"
        ):
            raise ValueError(
                "Unsupported research exit policy version"
            )
        research_trailing_activation_pct = _d(
            research_exit_policy.get("activation_pct")
        )
        research_trailing_trail_pct = _d(
            research_exit_policy.get("trail_pct")
        )
        if (
            research_trailing_activation_pct <= ZERO
            or research_trailing_activation_pct >= ONE
            or research_trailing_trail_pct <= ZERO
            or research_trailing_trail_pct >= ONE
        ):
            raise ValueError(
                "Research trailing activation/trail must be "
                "fractions > 0 and < 1"
            )
        frozen_research_exit_policy = {
            **research_exit_policy,
            "activation_pct": str(
                research_trailing_activation_pct
            ),
            "trail_pct": str(
                research_trailing_trail_pct
            ),
        }

    available_timeframes = sorted(
        int(interval)
        for interval, candles in candle_sets.items()
        if candles
    )
    if len(available_timeframes) != len(candle_sets):
        raise ValueError("Every timeframe must contain candle data")

    definition = get_strategy_definition(genome)
    if definition.research_only and mode != BacktestMode.RESEARCH:
        raise ValueError(
            f"{definition.strategy_type} is research-only; use mode=research"
        )

    weights = _timeframe_weights(
        genome=genome,
        timeframes=available_timeframes,
    )
    weighted_timeframes = [
        interval
        for interval in available_timeframes
        if weights[interval] > ZERO
    ]
    if not weighted_timeframes:
        raise ValueError("Genome has no usable timeframe weights")

    strategy_timeframes = replay_strategy_timeframes(
        genome,
        replay_semantics,
    )
    missing_strategy_timeframes = [
        interval
        for interval in strategy_timeframes
        if interval not in available_timeframes
    ]
    if missing_strategy_timeframes:
        raise ValueError(
            "Strategy is missing required timeframe data: "
            + ", ".join(
                f"{interval}m"
                for interval in missing_strategy_timeframes
            )
        )

    # The base is execution evidence, not necessarily a scoring interval.
    # Direct replay (without a prepared cache) must also retain it.
    context_timeframes = sorted(
        set(weighted_timeframes)
        | set(strategy_timeframes)
        | {base_interval_minutes}
    )
    selected_candle_sets = {
        interval: candle_sets[interval]
        for interval in context_timeframes
    }

    if prepared is None:
        prepared = prepare_multitimeframe_backtest(
            candle_sets=selected_candle_sets,
            symbol=symbol,
            base_interval_minutes=base_interval_minutes,
            evaluation_interval_minutes=evaluation_interval_minutes,
            history_candles=history_candles,
            min_candles=min_candles,
            evaluation_start=evaluation_start,
            evaluation_end=evaluation_end,
            progress_callback=progress_callback,
            progress_every=progress_every,
        )
    else:
        if prepared.symbol != symbol:
            raise ValueError(
                "Prepared backtest symbol does not match run symbol"
            )
        if (
            prepared.base_interval_minutes
            != base_interval_minutes
        ):
            raise ValueError(
                "Prepared backtest base timeframe does not match"
            )
        if (
            prepared.evaluation_interval_minutes
            != evaluation_interval_minutes
        ):
            raise ValueError(
                "Prepared backtest evaluation cadence does not match"
            )
        if prepared.history_candles != history_candles:
            raise ValueError(
                "Prepared backtest history length does not match"
            )
        if prepared.min_candles != min_candles:
            raise ValueError(
                "Prepared backtest minimum candle count does not match"
            )
        if not set(context_timeframes).issubset(
            prepared.ordered_sets
        ):
            raise ValueError(
                "Prepared backtest is missing a strategy timeframe"
            )

    ordered_sets = prepared.ordered_sets
    base_candles = ordered_sets[base_interval_minutes]
    base_close_times = [
        _candle_close_time(
            candle,
            base_interval_minutes,
        )
        for candle in base_candles
    ]

    agent_id = uuid4()
    cash = initial_capital_usd
    quantity = ZERO
    average_entry = ZERO
    opened_at: datetime | None = None
    stop_loss: Decimal | None = None
    take_profit: Decimal | None = None
    last_trade_at: datetime | None = None
    last_protective_check_at: datetime | None = None
    research_trailing_high_water: Decimal | None = None
    research_exit_v2_state: dict[str, Any] | None = None
    research_partial_exit_count = 0
    research_breakeven_count = 0
    research_atr_trail_update_count = 0
    pending_liquidity_order: dict[str, Any] | None = None

    peak_net = initial_capital_usd
    max_drawdown = ZERO
    total_ai_cost = ZERO
    total_fee = ZERO
    total_slippage = ZERO
    fills = 0
    liquidity_constrained_fill_count = 0
    liquidity_no_fill_count = 0
    liquidity_pending_order_count = 0
    liquidity_carried_fill_count = 0
    liquidity_cancelled_remainder_quantity = ZERO
    closed_trades = 0
    wins = 0
    losses = 0
    evaluated_steps = 0
    first_evaluated_at: datetime | None = None
    last_evaluated_at: datetime | None = None
    latest_timeframe_scores: dict[str, float] = {}
    quant_scores: list[Decimal] = []
    strategy_scores: list[Decimal] = []
    entry_signal_count = 0
    exit_signal_count = 0
    entry_gate_rejections = 0
    entry_required_component_vetoes = 0
    entry_higher_timeframe_vetoes = 0
    entry_primary_timeframe_vetoes = 0
    entry_risk_plan_rejections = 0
    entry_risk_plan_rejections_detail: list[dict[str, Any]] = []
    evaluation_history: list[dict[str, Any]] = []
    trade_audit: list[dict[str, Any]] = []
    exit_reason_counts: dict[str, int] = {}
    open_trade: dict[str, Any] | None = None
    last_evaluated_candle: dict[str, Any] | None = None
    last_score = ZERO
    last_quant_score = ZERO
    last_timeframe_scores: dict[str, float] = {}
    last_registered_signal: Any | None = None
    last_prepared_snapshots: dict[int, dict[str, Any]] = {}

    entry_threshold = _d(genome.get("entry_threshold"), "0.35")
    exit_threshold = _d(genome.get("exit_threshold"), "0.30")
    style_max_hold_minutes = (
        4320
        if str(genome.get("trading_style") or "day") == "swing"
        else 1080
    )
    if (
        genome.get("research_max_hold_minutes") is not None
        and mode != BacktestMode.RESEARCH
    ):
        raise ValueError(
            "research_max_hold_minutes is allowed only in research mode"
        )
    max_hold_minutes = research_max_hold_minutes_for_genome(
        genome, default=style_max_hold_minutes
    )

    history_requirements = history_requirements_for_genome(
        genome
    )
    history_requirement_manifest_value = (
        history_requirement_manifest(genome)
        if history_requirements
        else None
    )
    history_requirement_fingerprint_value = (
        history_requirement_manifest_fingerprint(
            history_requirement_manifest_value
        )
        if history_requirement_manifest_value
        is not None
        else None
    )
    history_open_times = {
        interval: [
            _time(item["open_time"])
            for item in prepared.ordered_sets.get(
                interval,
                [],
            )
        ]
        for interval in history_requirements
    }

    total_steps = len(prepared.evaluation_points)
    _emit_progress(
        progress_callback,
        phase="strategy_replay",
        completed=0,
        total=total_steps,
    )

    for step_index, (
        current,
        now,
        prepared_snapshots,
    ) in enumerate(
        prepared.evaluation_points,
        start=1,
    ):
        snapshots = {
            interval: prepared_snapshots[interval]
            for interval in weighted_timeframes
        }

        quant_score = weighted_timeframe_score(
            snapshots=snapshots,
            genome=genome,
        )
        price = _d(current["close"])
        feature_history: dict[
            int,
            list[dict[str, Any]],
        ] = {}
        if (
            history_requirement_manifest_value
            is not None
            and history_requirement_fingerprint_value
            is not None
        ):
            history_cutoffs = {
                interval: (
                    prepared_snapshots.get(
                        interval,
                        {},
                    ).get(
                        "source_candle_open_time"
                    )
                )
                for interval in history_requirements
            }
            history_build = build_feature_history(
                requirement_manifest=(
                    history_requirement_manifest_value
                ),
                requirement_fingerprint=(
                    history_requirement_fingerprint_value
                ),
                candle_sets=prepared.ordered_sets,
                cutoff_open_times=history_cutoffs,
                candle_open_times=history_open_times,
            )
            if history_build["ok"]:
                feature_history = history_build[
                    "feature_history"
                ]

        registered_signal = evaluate_registered_strategy(
            genome=genome,
            snapshots=prepared_snapshots,
            current_price=price,
            feature_history=feature_history,
        )
        if registered_signal is None:
            weighted_decision = weighted_replay_decision(
                genome=genome,
                quant_score=quant_score,
                snapshots=prepared_snapshots,
                mode=mode,
                replay_semantics=replay_semantics,
                research_raw_quant_score=research_raw_quant_score,
            )
            score = weighted_decision["score"]
            entry_vetoes = weighted_decision["entry_vetoes"]
            entry_candidate = (
                score >= entry_threshold
                and not entry_vetoes
            )
            if score >= entry_threshold:
                if "required_component_gate" in entry_vetoes:
                    entry_required_component_vetoes += 1
                if "higher_timeframe_filter" in entry_vetoes:
                    entry_higher_timeframe_vetoes += 1
                if "primary_timeframe_filter" in entry_vetoes:
                    entry_primary_timeframe_vetoes += 1
            exit_candidate = score <= -exit_threshold
            signal_confidence = abs(score)
        else:
            score = registered_signal.score
            entry_candidate = (
                registered_signal.action == TradeAction.BUY
            )
            exit_candidate = (
                registered_signal.action == TradeAction.SELL
            )
            signal_confidence = registered_signal.confidence

        quant_scores.append(quant_score)
        strategy_scores.append(score)
        if entry_candidate:
            entry_signal_count += 1
        if exit_candidate:
            exit_signal_count += 1
        latest_timeframe_scores = {
            str(interval): float(snapshot["score"])
            for interval, snapshot in snapshots.items()
        }
        last_evaluated_candle = current
        last_score = score
        last_quant_score = quant_score
        last_timeframe_scores = dict(
            latest_timeframe_scores
        )
        last_registered_signal = registered_signal
        last_prepared_snapshots = dict(
            prepared_snapshots
        )
        evaluated_steps += 1
        if (
            step_index == total_steps
            or step_index % progress_every == 0
        ):
            _emit_progress(
                progress_callback,
                phase="strategy_replay",
                completed=step_index,
                total=total_steps,
            )
        first_evaluated_at = first_evaluated_at or now
        last_evaluated_at = now
        total_ai_cost += assumed_ai_cost_per_15m_usd

        gate_context = {
            "now": now,
            "price": price,
            "strategy_score": score,
            "quant_score": quant_score,
            "timeframe_scores": dict(
                latest_timeframe_scores
            ),
            "snapshots": dict(
                prepared_snapshots
            ),
            "entry_threshold": entry_threshold,
            "evaluation_interval_minutes": (
                evaluation_interval_minutes
            ),
            "history": tuple(
                evaluation_history[-8:]
            ),
            "registered_strategy": (
                registered_signal.snapshot
                if registered_signal is not None
                else None
            ),
            "feature_history": dict(feature_history),
        }
        evaluation_history.append(
            {
                "now": now,
                "price": price,
                "strategy_score": score,
                "quant_score": quant_score,
                "timeframe_scores": dict(
                    latest_timeframe_scores
                ),
            }
        )
        forced_reason: str | None = None
        forced_exit_time: datetime | None = None
        forced_market_price: Decimal | None = None
        forced_intrabar: dict[str, Any] | None = None
        candidate_risk_plan: dict[str, Any] | None = None

        if quantity > ZERO and opened_at is not None:
            scan_after = (
                last_protective_check_at
                or opened_at
            )
            v2_exit_hit: dict[str, Any] | None = None
            if (
                research_exit_v2 is not None
                and research_exit_v2_state is not None
            ):
                # Scale-outs are executed inline and the scan resumes after
                # the trigger candle; the first full exit ends the loop.
                while quantity > ZERO:
                    v2_event = _scan_research_exit_v2(
                        base_candles=base_candles,
                        base_close_times=base_close_times,
                        after=scan_after,
                        through=now,
                        state=research_exit_v2_state,
                        policy=research_exit_v2,
                        take_profit=take_profit,
                        allow_partial=pending_liquidity_order is None,
                    )
                    if v2_event is None:
                        break
                    if v2_event["kind"] == "exit":
                        v2_exit_hit = v2_event
                        break
                    partial_price = _d(v2_event["market_price_usd"])
                    sell_quantity = quantity * _d(
                        v2_event["partial_exit_fraction"]
                    )
                    partial_fill = execute_paper_order(
                        PaperOrderRequest(
                            agent_id=agent_id,
                            symbol=symbol,
                            action=TradeAction.SELL,
                            market_price_usd=partial_price,
                            notional_usd=sell_quantity
                            * paper_fill_price(
                                partial_price,
                                TradeAction.SELL,
                                slippage_bps,
                            ),
                            cash_balance_usd=cash,
                            position_quantity=quantity,
                            average_entry_price_usd=average_entry,
                            fee_bps=fee_bps,
                            slippage_bps=slippage_bps,
                            trading_style=str(
                                genome.get("trading_style") or "day"
                            ),
                        )
                    )
                    scan_after = v2_event["resume_after"]
                    if not partial_fill.filled:
                        continue
                    cash = partial_fill.cash_balance_after_usd
                    quantity = partial_fill.position_quantity_after
                    average_entry = (
                        partial_fill.average_entry_price_after_usd
                    )
                    total_fee += partial_fill.exchange_fee_usd
                    total_slippage += partial_fill.slippage_cost_usd
                    fills += 1
                    research_partial_exit_count += 1
                    if open_trade is not None:
                        for key, value in (
                            ("partial_exit_quantity", partial_fill.quantity),
                            (
                                "partial_exit_market_value_usd",
                                partial_price * partial_fill.quantity,
                            ),
                            (
                                "partial_exit_fill_value_usd",
                                partial_fill.fill_price_usd
                                * partial_fill.quantity,
                            ),
                            (
                                "partial_exit_fee_usd",
                                partial_fill.exchange_fee_usd,
                            ),
                            (
                                "partial_exit_slippage_cost_usd",
                                partial_fill.slippage_cost_usd,
                            ),
                        ):
                            open_trade[key] = (
                                _d(open_trade.get(key)) + value
                            )
                    research_exit_v2_state["events"].append(
                        {
                            "event": "partial_exit",
                            "time": v2_event["trigger_time"].isoformat(),
                            "partial_exit_r": v2_event["partial_exit_r"],
                            "partial_exit_fraction": (
                                v2_event["partial_exit_fraction"]
                            ),
                            "partial_exit_price": (
                                v2_event["partial_exit_price"]
                            ),
                            "quantity": str(partial_fill.quantity),
                            "fill_price_usd": str(
                                partial_fill.fill_price_usd
                            ),
                            "exchange_fee_usd": str(
                                partial_fill.exchange_fee_usd
                            ),
                            "remaining_quantity": str(quantity),
                        }
                    )
                if quantity <= ZERO:
                    # Defensive: a scale-out never closes the position
                    # because the fraction is strictly below 1.
                    raise ValueError(
                        "Research partial exit closed the whole position"
                    )
                standard_protective_hit = v2_exit_hit
            else:
                standard_protective_hit = (
                    _detect_intrabar_protective_exit(
                        base_candles=base_candles,
                        base_close_times=base_close_times,
                        after=scan_after,
                        through=now,
                        base_interval_minutes=(
                            base_interval_minutes
                        ),
                        stop_loss=stop_loss,
                        take_profit=take_profit,
                    )
                )

            trailing_hit: dict[str, Any] | None = None
            updated_trailing_high = research_trailing_high_water
            if (
                research_exit_v2 is None
                and frozen_research_exit_policy is not None
                and research_trailing_activation_pct is not None
                and research_trailing_trail_pct is not None
            ):
                entry_reference = _d(
                    (open_trade or {}).get(
                        "entry_fill_price_usd"
                    )
                    or average_entry
                )
                (
                    trailing_hit,
                    updated_trailing_high,
                ) = _detect_intrabar_trailing_exit(
                    base_candles=base_candles,
                    base_close_times=base_close_times,
                    after=scan_after,
                    through=now,
                    entry_price=entry_reference,
                    activation_pct=(
                        research_trailing_activation_pct
                    ),
                    trail_pct=research_trailing_trail_pct,
                    prior_high=research_trailing_high_water,
                )

            hits = [
                row
                for row in (
                    standard_protective_hit,
                    trailing_hit,
                )
                if row is not None
            ]
            protective_hit = (
                min(
                    hits,
                    key=lambda row: (
                        _time(row["trigger_time"]),
                        _d(row["market_price_usd"]),
                    ),
                )
                if hits
                else None
            )

            if protective_hit is not None:
                forced_reason = str(
                    protective_hit["reason"]
                )
                forced_exit_time = protective_hit[
                    "trigger_time"
                ]
                forced_market_price = _d(
                    protective_hit[
                        "market_price_usd"
                    ]
                )
                forced_intrabar = {
                    key: (
                        value.isoformat()
                        if isinstance(value, datetime)
                        else value
                    )
                    for key, value
                    in protective_hit.items()
                    if key != "market_price_usd"
                }
            else:
                last_protective_check_at = now
                research_trailing_high_water = (
                    updated_trailing_high
                )
                if (
                    research_exit_v2_state is not None
                    and research_exit_v2 is not None
                    and research_exit_v2.get("atr_trail") is not None
                ):
                    # ATR as of this close is used for later candles only.
                    atr_snapshot = prepared_snapshots.get(
                        int(research_exit_v2["atr_trail"]["atr_timeframe"])
                    ) or {}
                    atr_now = (
                        _d(atr_snapshot.get("atr_14"))
                        if atr_snapshot.get("atr_14") is not None
                        else None
                    )
                    if atr_now is not None and atr_now > ZERO:
                        research_exit_v2_state["atr_value"] = atr_now

            if (
                forced_reason is None
                and now
                >= opened_at
                + timedelta(
                    minutes=max_hold_minutes
                )
            ):
                forced_reason = (
                    "maximum_holding_time_exit"
                )

        equity_mark_price = (
            forced_market_price
            if forced_market_price is not None
            else price
        )
        gross_equity = (
            cash + quantity * equity_mark_price
        )
        # Trading equity excludes AI platform overhead. The accumulated
        # AI cost is still emitted separately for system-wide reporting.
        net_equity = max(ZERO, gross_equity)
        peak_net = max(peak_net, net_equity)
        if peak_net > ZERO:
            max_drawdown = max(
                max_drawdown,
                (peak_net - net_equity) / peak_net,
            )

        pending_continuation = False
        if (
            forced_reason is not None
            and pending_liquidity_order is not None
        ):
            pending_action = pending_liquidity_order["action"]
            pending_market_price = (
                forced_market_price
                if forced_market_price is not None
                else price
            )
            pending_fill_price = paper_fill_price(
                pending_market_price,
                pending_action,
                slippage_bps,
            )
            liquidity_cancelled_remainder_quantity += (
                _pending_liquidity_quantity(
                    pending_liquidity_order,
                    fill_price_usd=pending_fill_price,
                )
            )
            pending_liquidity_order = None

        if forced_reason is not None:
            requested_action = TradeAction.CLOSE
            confidence = ONE
        elif pending_liquidity_order is not None:
            requested_action = pending_liquidity_order["action"]
            confidence = ONE
            pending_continuation = True
            stored_risk_plan = pending_liquidity_order.get(
                "candidate_risk_plan"
            )
            candidate_risk_plan = (
                dict(stored_risk_plan)
                if isinstance(stored_risk_plan, dict)
                else None
            )
        elif quantity <= ZERO and entry_candidate:
            entry_allowed = (
                entry_gate is None
                or bool(entry_gate(gate_context))
            )
            if not entry_allowed:
                entry_gate_rejections += 1
                requested_action = TradeAction.HOLD
                confidence = ONE - min(
                    ONE,
                    abs(score),
                )
            else:
                if entry_risk_plan is not None:
                    candidate_risk_plan = entry_risk_plan(
                        gate_context
                    )
                    if (
                        not candidate_risk_plan
                        or not bool(
                            candidate_risk_plan.get(
                                "approved"
                            )
                        )
                    ):
                        entry_risk_plan_rejections += 1
                        if len(entry_risk_plan_rejections_detail) < 10:
                            entry_risk_plan_rejections_detail.append(
                                _entry_risk_rejection_detail(
                                    now=now,
                                    price=price,
                                    genome=genome,
                                    snapshots=prepared_snapshots,
                                    feature_history=feature_history,
                                    rejected_plan=candidate_risk_plan,
                                )
                            )
                        requested_action = TradeAction.HOLD
                        confidence = ONE - min(
                            ONE,
                            abs(score),
                        )
                    else:
                        requested_action = TradeAction.BUY
                        confidence = signal_confidence
                else:
                    requested_action = TradeAction.BUY
                    confidence = signal_confidence
        elif quantity > ZERO and exit_candidate:
            requested_action = TradeAction.SELL
            confidence = signal_confidence
        else:
            requested_action = TradeAction.HOLD
            confidence = ONE - min(ONE, abs(score))

        execution_time = (
            forced_exit_time
            if forced_exit_time is not None
            else now
        )
        execution_price = (
            forced_market_price
            if forced_market_price is not None
            else price
        )

        risk_genome = genome
        if (
            requested_action == TradeAction.BUY
            and candidate_risk_plan is not None
        ):
            risk_genome = {
                **genome,
                "stop_loss_pct": str(
                    candidate_risk_plan[
                        "stop_loss_pct"
                    ]
                ),
            }
            # A plan without a fixed target keeps the genome
            # take_profit_rr for Risk Guard sizing; the fill below then
            # sets no take-profit price.
            if candidate_risk_plan.get("take_profit_rr") is not None:
                risk_genome["take_profit_rr"] = str(
                    candidate_risk_plan["take_profit_rr"]
                )

        approval = None
        if pending_continuation:
            approved_action = requested_action
            pending_fill_price = paper_fill_price(
                execution_price,
                approved_action,
                slippage_bps,
            )
            if approved_action == TradeAction.BUY:
                approved_notional_usd = max(
                    ZERO,
                    _d(
                        pending_liquidity_order.get(
                            "remaining_notional_usd"
                        )
                    ),
                )
            else:
                approved_notional_usd = (
                    _pending_liquidity_quantity(
                        pending_liquidity_order,
                        fill_price_usd=pending_fill_price,
                    )
                    * pending_fill_price
                )
            approved_stop_loss_price_usd = (
                pending_liquidity_order.get(
                    "stop_loss_price_usd"
                )
            )
            approved_take_profit_price_usd = (
                pending_liquidity_order.get(
                    "take_profit_price_usd"
                )
            )
        else:
            context = RiskContext(
                agent_status="active",
                net_equity_usd=net_equity,
                peak_net_equity_usd=peak_net,
                cash_balance_usd=cash,
                position_quantity=quantity,
                market_price_usd=execution_price,
                last_trade_at=last_trade_at,
                genome=risk_genome,
            )
            approval = evaluate_risk(
                action=requested_action,
                confidence=confidence,
                context=context,
                fee_bps=fee_bps,
                forced_exit_reason=forced_reason,
                now=execution_time,
            )

            if (
                not approval.approved
                or approval.approved_action is None
            ):
                continue

            approved_action = approval.approved_action
            approved_notional_usd = approval.approved_notional_usd
            approved_stop_loss_price_usd = (
                approval.stop_loss_price_usd
            )
            approved_take_profit_price_usd = (
                approval.take_profit_price_usd
            )

        entry_audit_context: dict[str, Any] | None = None
        if approved_action == TradeAction.BUY:
            if pending_continuation:
                raw_entry_context = pending_liquidity_order.get(
                    "entry_context"
                )
                entry_audit_context = (
                    dict(raw_entry_context)
                    if isinstance(raw_entry_context, dict)
                    else {}
                )
            else:
                entry_audit_context = {
                    "entry_score": score,
                    "entry_quant_score": quant_score,
                    "entry_timeframe_scores": dict(
                        latest_timeframe_scores
                    ),
                    "entry_market_regime": (
                        classify_point_in_time_regime(
                            prepared_snapshots
                        )
                    ),
                    "entry_strategy_snapshot": (
                        registered_signal.snapshot
                        if registered_signal is not None
                        else None
                    ),
                }

        exit_audit_context: dict[str, Any] | None = None
        if (
            approved_action in {
                TradeAction.SELL,
                TradeAction.CLOSE,
            }
            and forced_reason is None
        ):
            if pending_continuation:
                raw_exit_context = pending_liquidity_order.get(
                    "exit_context"
                )
                exit_audit_context = (
                    dict(raw_exit_context)
                    if isinstance(raw_exit_context, dict)
                    else {}
                )
            else:
                exit_audit_context = {
                    "exit_score": score,
                    "exit_quant_score": quant_score,
                    "exit_timeframe_scores": dict(
                        latest_timeframe_scores
                    ),
                    "exit_strategy_snapshot": (
                        _strategy_audit_snapshot(
                            strategy_type=definition.strategy_type,
                            signal=registered_signal,
                            as_of=execution_time,
                            current_price=execution_price,
                            quant_score=quant_score,
                            timeframe_scores=(
                                latest_timeframe_scores
                            ),
                            snapshots=prepared_snapshots,
                            source="strategy_evaluation",
                        )
                    ),
                }

        execution_action = approved_action
        execution_notional_usd = approved_notional_usd
        liquidity_fill = None
        if forced_reason is None:
            expected_fill_price = paper_fill_price(
                execution_price,
                approved_action,
                slippage_bps,
            )
            liquidity_fill = limit_fill_to_candle_liquidity(
                action=approved_action,
                quantity_price_usd=expected_fill_price,
                requested_notional_usd=(
                    approved_notional_usd
                ),
                position_quantity=quantity,
                candle_volume_base=current.get(
                    "volume_base",
                    "0",
                ),
                max_volume_participation_pct=(
                    max_volume_participation_pct
                ),
            )
            if not liquidity_fill.fill_available:
                liquidity_no_fill_count += 1
                if not pending_continuation:
                    pending_liquidity_order = {
                        "action": approved_action,
                        "remaining_notional_usd": (
                            approved_notional_usd
                            if approved_action == TradeAction.BUY
                            else None
                        ),
                        "remaining_quantity": (
                            liquidity_fill.requested_quantity
                            if approved_action != TradeAction.BUY
                            else None
                        ),
                        "stop_loss_price_usd": (
                            approved_stop_loss_price_usd
                        ),
                        "take_profit_price_usd": (
                            approved_take_profit_price_usd
                        ),
                        "candidate_risk_plan": (
                            dict(candidate_risk_plan)
                            if isinstance(
                                candidate_risk_plan,
                                dict,
                            )
                            else None
                        ),
                        "entry_context": entry_audit_context,
                        "exit_context": exit_audit_context,
                    }
                    liquidity_pending_order_count += 1
                continue

            execution_action = liquidity_fill.execution_action
            execution_notional_usd = (
                liquidity_fill.filled_notional_usd
            )
            if liquidity_fill.partial_fill:
                liquidity_constrained_fill_count += 1

        fill = execute_paper_order(
            PaperOrderRequest(
                agent_id=agent_id,
                symbol=symbol,
                action=execution_action,
                market_price_usd=execution_price,
                notional_usd=execution_notional_usd,
                cash_balance_usd=cash,
                position_quantity=quantity,
                average_entry_price_usd=average_entry,
                fee_bps=fee_bps,
                slippage_bps=slippage_bps,
                trading_style=str(
                    genome.get("trading_style") or "day"
                ),
            )
        )
        if not fill.filled:
            continue

        was_open = quantity > ZERO
        cash = fill.cash_balance_after_usd
        quantity = fill.position_quantity_after
        average_entry = fill.average_entry_price_after_usd
        total_fee += fill.exchange_fee_usd
        total_slippage += fill.slippage_cost_usd
        fills += 1
        last_trade_at = execution_time

        if liquidity_fill is not None:
            if pending_continuation:
                liquidity_carried_fill_count += 1

            if liquidity_fill.partial_fill:
                if pending_continuation:
                    next_pending = dict(
                        pending_liquidity_order
                    )
                else:
                    next_pending = {
                        "action": approved_action,
                        "stop_loss_price_usd": (
                            approved_stop_loss_price_usd
                        ),
                        "take_profit_price_usd": (
                            approved_take_profit_price_usd
                        ),
                        "candidate_risk_plan": (
                            dict(candidate_risk_plan)
                            if isinstance(
                                candidate_risk_plan,
                                dict,
                            )
                            else None
                        ),
                        "entry_context": entry_audit_context,
                        "exit_context": exit_audit_context,
                    }
                    liquidity_pending_order_count += 1

                if approved_action == TradeAction.BUY:
                    next_pending[
                        "remaining_notional_usd"
                    ] = max(
                        ZERO,
                        approved_notional_usd
                        - execution_notional_usd,
                    )
                    next_pending["remaining_quantity"] = None
                else:
                    next_pending["remaining_notional_usd"] = None
                    next_pending["remaining_quantity"] = (
                        liquidity_fill.remaining_quantity
                    )
                pending_liquidity_order = next_pending
            elif pending_continuation:
                pending_liquidity_order = None

        if fill.action == TradeAction.BUY:
            opened_at = opened_at or execution_time
            last_protective_check_at = execution_time
            if not was_open:
                research_trailing_high_water = None
                research_exit_v2_state = None
            stop_loss = (
                _d(
                    candidate_risk_plan[
                        "stop_loss_price_usd"
                    ]
                )
                if candidate_risk_plan is not None
                else (
                    _d(approved_stop_loss_price_usd)
                    if approved_stop_loss_price_usd is not None
                    else None
                )
            )
            if candidate_risk_plan is not None:
                # None must stay None: _d(None) would be 0 and every
                # candle high would then count as a take-profit touch.
                plan_take_profit = candidate_risk_plan.get(
                    "take_profit_price_usd"
                )
                take_profit = (
                    _d(plan_take_profit)
                    if plan_take_profit is not None
                    else None
                )
            else:
                take_profit = (
                    _d(approved_take_profit_price_usd)
                    if approved_take_profit_price_usd is not None
                    else None
                )
            if not was_open:
                risk_plan_audit = None
                if candidate_risk_plan is not None:
                    risk_plan_audit = {
                        key: (
                            str(value)
                            if isinstance(value, Decimal)
                            else value
                        )
                        for key, value
                        in candidate_risk_plan.items()
                    }
                audit_context = entry_audit_context or {}
                open_trade = {
                    "entry_time": execution_time,
                    "entry_market_price_usd": execution_price,
                    "entry_fill_price_usd": (
                        fill.fill_price_usd
                    ),
                    "entry_score": audit_context.get(
                        "entry_score",
                        score,
                    ),
                    "entry_quant_score": audit_context.get(
                        "entry_quant_score",
                        quant_score,
                    ),
                    "entry_timeframe_scores": dict(
                        audit_context.get(
                            "entry_timeframe_scores",
                            latest_timeframe_scores,
                        )
                    ),
                    "quantity": fill.quantity,
                    "entry_fee_usd": (
                        fill.exchange_fee_usd
                    ),
                    "entry_slippage_cost_usd": (
                        fill.slippage_cost_usd
                    ),
                    "cash_balance_before_usd": (
                        fill.cash_balance_before_usd
                    ),
                    "stop_loss_price_usd": stop_loss,
                    "take_profit_price_usd": take_profit,
                    "entry_risk_plan": risk_plan_audit,
                    "entry_market_regime": (
                        audit_context.get(
                            "entry_market_regime"
                        )
                    ),
                    "entry_strategy_snapshot": (
                        audit_context.get(
                            "entry_strategy_snapshot"
                        )
                    ),
                }
                if research_exit_v2 is not None:
                    entry_atr: Decimal | None = None
                    if research_exit_v2.get("atr_trail") is not None:
                        atr_snapshot = prepared_snapshots.get(
                            int(
                                research_exit_v2["atr_trail"][
                                    "atr_timeframe"
                                ]
                            )
                        ) or {}
                        if atr_snapshot.get("atr_14") is not None:
                            entry_atr = _d(atr_snapshot.get("atr_14"))
                    research_exit_v2_state = (
                        _new_research_exit_v2_state(
                            entry_price=_d(fill.fill_price_usd),
                            initial_stop=stop_loss,
                            atr_value=entry_atr,
                        )
                    )
            elif open_trade is not None:
                previous_quantity = _d(
                    open_trade.get("quantity")
                )
                combined_quantity = (
                    previous_quantity + fill.quantity
                )
                if combined_quantity > ZERO:
                    previous_market_price = _d(
                        open_trade.get(
                            "entry_market_price_usd"
                        )
                    )
                    previous_fill_price = _d(
                        open_trade.get(
                            "entry_fill_price_usd"
                        )
                    )
                    open_trade[
                        "entry_market_price_usd"
                    ] = (
                        (
                            previous_market_price
                            * previous_quantity
                        )
                        + (
                            execution_price
                            * fill.quantity
                        )
                    ) / combined_quantity
                    open_trade[
                        "entry_fill_price_usd"
                    ] = (
                        (
                            previous_fill_price
                            * previous_quantity
                        )
                        + (
                            fill.fill_price_usd
                            * fill.quantity
                        )
                    ) / combined_quantity
                open_trade["quantity"] = combined_quantity
                open_trade["entry_fee_usd"] = (
                    _d(open_trade.get("entry_fee_usd"))
                    + fill.exchange_fee_usd
                )
                open_trade["entry_slippage_cost_usd"] = (
                    _d(
                        open_trade.get(
                            "entry_slippage_cost_usd"
                        )
                    )
                    + fill.slippage_cost_usd
                )
        elif (
            was_open
            and fill.action in {
                TradeAction.SELL,
                TradeAction.CLOSE,
            }
            and quantity > ZERO
            and open_trade is not None
        ):
            open_trade["partial_exit_quantity"] = (
                _d(open_trade.get("partial_exit_quantity"))
                + fill.quantity
            )
            open_trade["partial_exit_market_value_usd"] = (
                _d(
                    open_trade.get(
                        "partial_exit_market_value_usd"
                    )
                )
                + execution_price * fill.quantity
            )
            open_trade["partial_exit_fill_value_usd"] = (
                _d(
                    open_trade.get(
                        "partial_exit_fill_value_usd"
                    )
                )
                + fill.fill_price_usd * fill.quantity
            )
            open_trade["partial_exit_fee_usd"] = (
                _d(open_trade.get("partial_exit_fee_usd"))
                + fill.exchange_fee_usd
            )
            open_trade[
                "partial_exit_slippage_cost_usd"
            ] = (
                _d(
                    open_trade.get(
                        "partial_exit_slippage_cost_usd"
                    )
                )
                + fill.slippage_cost_usd
            )
        elif was_open and quantity <= ZERO:
            reason = forced_reason or "signal_exit"
            exit_score = score
            exit_quant_score = quant_score
            exit_timeframe_scores = dict(
                latest_timeframe_scores
            )
            if forced_exit_time is not None:
                replayed_exit_state = (
                    _replay_strategy_state_at_time(
                        prepared=prepared,
                        genome=genome,
                        context_timeframes=context_timeframes,
                        weighted_timeframes=weighted_timeframes,
                        as_of=execution_time,
                        current_price=execution_price,
                        mode=mode,
                        replay_semantics=replay_semantics,
                        research_raw_quant_score=(
                            research_raw_quant_score
                        ),
                    )
                )
                exit_strategy_snapshot = replayed_exit_state[
                    "strategy_snapshot"
                ]
                exit_score = replayed_exit_state[
                    "strategy_score"
                ]
                exit_quant_score = replayed_exit_state[
                    "quant_score"
                ]
                exit_timeframe_scores = replayed_exit_state[
                    "timeframe_scores"
                ]
            elif exit_audit_context is not None:
                exit_score = _d(
                    exit_audit_context.get(
                        "exit_score",
                        score,
                    )
                )
                exit_quant_score = _d(
                    exit_audit_context.get(
                        "exit_quant_score",
                        quant_score,
                    )
                )
                exit_timeframe_scores = dict(
                    exit_audit_context.get(
                        "exit_timeframe_scores",
                        latest_timeframe_scores,
                    )
                )
                raw_exit_snapshot = exit_audit_context.get(
                    "exit_strategy_snapshot"
                )
                exit_strategy_snapshot = (
                    dict(raw_exit_snapshot)
                    if isinstance(raw_exit_snapshot, dict)
                    else None
                )
            else:
                exit_strategy_snapshot = (
                    _strategy_audit_snapshot(
                        strategy_type=definition.strategy_type,
                        signal=registered_signal,
                        as_of=execution_time,
                        current_price=execution_price,
                        quant_score=quant_score,
                        timeframe_scores=(
                            latest_timeframe_scores
                        ),
                        snapshots=prepared_snapshots,
                        source="strategy_evaluation",
                    )
                )

            record, net_pnl = _build_trade_audit_record(
                entry=open_trade or {},
                fill=fill,
                exit_time=execution_time,
                exit_market_price=execution_price,
                exit_score=exit_score,
                exit_quant_score=exit_quant_score,
                exit_timeframe_scores=(
                    exit_timeframe_scores
                ),
                exit_reason=reason,
                exit_strategy_snapshot=(
                    exit_strategy_snapshot
                ),
                exit_intrabar=forced_intrabar,
            )
            if research_exit_v2_state is not None:
                record["research_exit_events"] = list(
                    research_exit_v2_state["events"]
                )
                research_breakeven_count += sum(
                    1
                    for item in research_exit_v2_state["events"]
                    if item["event"] == "breakeven"
                )
                research_atr_trail_update_count += sum(
                    1
                    for item in research_exit_v2_state["events"]
                    if item["event"] == "atr_trail_update"
                )
            trade_audit.append(record)
            exit_reason_counts[reason] = (
                exit_reason_counts.get(reason, 0) + 1
            )
            closed_trades += 1
            if net_pnl > ZERO:
                wins += 1
            else:
                losses += 1
            open_trade = None
            opened_at = None
            stop_loss = None
            take_profit = None
            last_protective_check_at = None
            research_trailing_high_water = None
            research_exit_v2_state = None

    if evaluated_steps == 0:
        raise ValueError(
            "No overlapping period has enough closed candles "
            "for every weighted timeframe"
        )

    if pending_liquidity_order is not None:
        if (
            last_evaluated_candle is None
            or last_evaluated_at is None
        ):
            raise ValueError(
                "Pending liquidity order has no evaluated candle"
            )
        pending_market_price = _d(
            last_evaluated_candle["close"]
        )
        pending_fill_price = paper_fill_price(
            pending_market_price,
            pending_liquidity_order["action"],
            slippage_bps,
        )
        liquidity_cancelled_remainder_quantity += (
            _pending_liquidity_quantity(
                pending_liquidity_order,
                fill_price_usd=pending_fill_price,
            )
        )
        pending_liquidity_order = None

    if quantity > ZERO:
        if (
            last_evaluated_candle is None
            or last_evaluated_at is None
        ):
            raise ValueError(
                "Open position has no evaluated candle"
            )

        current = last_evaluated_candle
        now = last_evaluated_at
        price = _d(current["close"])
        fill = execute_paper_order(
            PaperOrderRequest(
                agent_id=agent_id,
                symbol=symbol,
                action=TradeAction.CLOSE,
                market_price_usd=price,
                cash_balance_usd=cash,
                position_quantity=quantity,
                average_entry_price_usd=average_entry,
                fee_bps=fee_bps,
                slippage_bps=slippage_bps,
                trading_style=str(
                    genome.get("trading_style") or "day"
                ),
            )
        )
        cash = fill.cash_balance_after_usd
        total_fee += fill.exchange_fee_usd
        total_slippage += fill.slippage_cost_usd
        fills += 1

        exit_strategy_snapshot = _strategy_audit_snapshot(
            strategy_type=definition.strategy_type,
            signal=last_registered_signal,
            as_of=now,
            current_price=price,
            quant_score=last_quant_score,
            timeframe_scores=last_timeframe_scores,
            snapshots=last_prepared_snapshots,
            source="strategy_evaluation",
        )
        record, net_pnl = _build_trade_audit_record(
            entry=open_trade or {},
            fill=fill,
            exit_time=now,
            exit_market_price=price,
            exit_score=last_score,
            exit_quant_score=last_quant_score,
            exit_timeframe_scores=last_timeframe_scores,
            exit_reason="end_of_backtest",
            exit_strategy_snapshot=(
                exit_strategy_snapshot
            ),
        )
        if research_exit_v2_state is not None:
            record["research_exit_events"] = list(
                research_exit_v2_state["events"]
            )
            research_breakeven_count += sum(
                1
                for item in research_exit_v2_state["events"]
                if item["event"] == "breakeven"
            )
            research_atr_trail_update_count += sum(
                1
                for item in research_exit_v2_state["events"]
                if item["event"] == "atr_trail_update"
            )
        trade_audit.append(record)
        exit_reason_counts["end_of_backtest"] = (
            exit_reason_counts.get(
                "end_of_backtest",
                0,
            )
            + 1
        )
        closed_trades += 1
        if net_pnl > ZERO:
            wins += 1
        else:
            losses += 1

    for trade in trade_audit:
        trade["path_metrics"] = _trade_path_metrics(
            trade=trade,
            base_candles=base_candles,
            base_close_times=base_close_times,
        )
        trade["post_exit"] = _post_exit_metrics(
            trade=trade,
            base_candles=base_candles,
            base_close_times=base_close_times,
            evaluation_end=prepared.evaluation_end,
        )

    ending_net = max(ZERO, cash)
    return_pct = (
        (ending_net - initial_capital_usd)
        / initial_capital_usd
        * Decimal("100")
    )

    quant_min = min(quant_scores)
    quant_max = max(quant_scores)
    quant_mean = sum(quant_scores, ZERO) / Decimal(len(quant_scores))
    strategy_min = min(strategy_scores)
    strategy_max = max(strategy_scores)
    strategy_mean = (
        sum(strategy_scores, ZERO)
        / Decimal(len(strategy_scores))
    )
    entry_gap = max(ZERO, entry_threshold - strategy_max)
    exit_gap = max(ZERO, exit_threshold + strategy_min)
    vwap_estimated = prepared.vwap_estimated
    signal_source = (
        f"historical_registered_{definition.strategy_type}"
        if definition.strategy_type
        != WEIGHTED_SIGNAL_V1.strategy_type
        else (
            "historical_multitimeframe_weighted_research"
            if (
                mode == BacktestMode.RESEARCH
                and replay_semantics
                == REPLAY_SEMANTICS_LIVE_ALIGNED
                and not research_raw_quant_score
            )
            else "historical_multitimeframe_quant_research"
            if mode == BacktestMode.RESEARCH
            else "historical_multitimeframe_quant_faithful"
        )
    )
    total_holding_minutes = sum(
        int(item["holding_minutes"])
        for item in trade_audit
    )
    average_holding_minutes = (
        total_holding_minutes / len(trade_audit)
        if trade_audit
        else 0.0
    )
    gross_trade_pnl = sum(
        (
            _d(item["gross_pnl_usd"])
            for item in trade_audit
        ),
        ZERO,
    )
    net_trade_pnl = sum(
        (
            _d(item["net_pnl_usd"])
            for item in trade_audit
        ),
        ZERO,
    )

    return {
        "equity_metric_version": "trading-excluding-ai-v2",
        "ai_cost_accounting": "platform_expense_only",
        "signal_source": signal_source,
        "strategy_type": definition.strategy_type,
        "strategy_research_only": definition.research_only,
        "backtest_mode": mode.value,
        "replay_decision_semantics": {
            "version": replay_semantics,
            "research_raw_quant_score": research_raw_quant_score,
            "critic_veto": REPLAY_CRITIC_VETO,
            "required_component_vetoes": (
                entry_required_component_vetoes
            ),
            "higher_timeframe_vetoes": entry_higher_timeframe_vetoes,
            "primary_timeframe_vetoes": entry_primary_timeframe_vetoes,
        },
        "symbol": symbol,
        "evaluation_interval_minutes": evaluation_interval_minutes,
        "quant_only_component_scaling": (
            mode == BacktestMode.FAITHFUL
        ),
        "interval_minutes": base_interval_minutes,
        "timeframes": weighted_timeframes,
        "context_timeframes": context_timeframes,
        "timeframe_weights": {
            str(interval): float(weights[interval])
            for interval in weighted_timeframes
        },
        "latest_timeframe_scores": latest_timeframe_scores,
        "score_diagnostics": {
            "quant_score_min": str(
                quant_min.quantize(Decimal("0.00000001"))
            ),
            "quant_score_max": str(
                quant_max.quantize(Decimal("0.00000001"))
            ),
            "quant_score_mean": str(
                quant_mean.quantize(Decimal("0.00000001"))
            ),
            "strategy_score_min": str(
                strategy_min.quantize(Decimal("0.00000001"))
            ),
            "strategy_score_max": str(
                strategy_max.quantize(Decimal("0.00000001"))
            ),
            "strategy_score_mean": str(
                strategy_mean.quantize(Decimal("0.00000001"))
            ),
            "entry_threshold": str(entry_threshold),
            "exit_threshold": str(exit_threshold),
            "entry_signal_count": entry_signal_count,
            "exit_signal_count": exit_signal_count,
            "closest_entry_gap": str(
                entry_gap.quantize(Decimal("0.00000001"))
            ),
            "closest_exit_gap": str(
                exit_gap.quantize(Decimal("0.00000001"))
            ),
        },
        "candle_count": len(base_candles),
        "candle_counts": {
            str(interval): len(ordered_sets[interval])
            for interval in weighted_timeframes
        },
        "context_candle_counts": {
            str(interval): len(ordered_sets[interval])
            for interval in context_timeframes
        },
        "evaluated_steps": evaluated_steps,
        "entry_gate_enabled": entry_gate is not None,
        "entry_gate_rejections": entry_gate_rejections,
        "entry_risk_plan_enabled": (
            entry_risk_plan is not None
        ),
        "entry_risk_plan_rejections": (
            entry_risk_plan_rejections
        ),
        **(
            {
                "entry_risk_plan_rejections_detail": (
                    entry_risk_plan_rejections_detail
                ),
                "entry_risk_plan_rejections_omitted_count": (
                    entry_risk_plan_rejections
                    - len(entry_risk_plan_rejections_detail)
                ),
            }
            if entry_risk_plan is not None
            else {}
        ),
        "max_hold_minutes": max_hold_minutes,
        "evaluation_window_started_at": (
            prepared.evaluation_start.isoformat()
            if prepared.evaluation_start
            else None
        ),
        "evaluation_window_ended_at": (
            prepared.evaluation_end.isoformat()
            if prepared.evaluation_end
            else None
        ),
        "quant_precomputed": True,
        "quant_snapshot_computations": (
            prepared.quant_snapshot_computations
        ),
        "evaluation_started_at": (
            first_evaluated_at.isoformat()
            if first_evaluated_at
            else None
        ),
        "evaluation_ended_at": (
            last_evaluated_at.isoformat()
            if last_evaluated_at
            else None
        ),
        "initial_capital_usd": str(initial_capital_usd),
        "ending_net_equity_usd": str(
            ending_net.quantize(Decimal("0.00000001"))
        ),
        "return_pct": str(return_pct.quantize(Decimal("0.00000001"))),
        "max_drawdown_pct": str(
            (max_drawdown * Decimal("100")).quantize(
                Decimal("0.00000001")
            )
        ),
        "trade_count": closed_trades,
        "fill_count": fills,
        "liquidity_model": {
            "version": "base-candle-volume-participation-v1",
            "max_volume_participation_pct": str(
                max_volume_participation_pct
            ),
            "constrained_fill_count": (
                liquidity_constrained_fill_count
            ),
            "no_fill_count": liquidity_no_fill_count,
            "pending_order_count": liquidity_pending_order_count,
            "carried_fill_count": liquidity_carried_fill_count,
            "cancelled_remainder_quantity": str(
                liquidity_cancelled_remainder_quantity.quantize(
                    Decimal("0.00000001")
                )
            ),
            "protective_exit_liquidity_capped": False,
            "execution_authority": False,
        },
        "wins": wins,
        "losses": losses,
        "exit_reason_counts": exit_reason_counts,
        "average_holding_minutes": round(
            average_holding_minutes,
            2,
        ),
        "gross_trade_pnl_usd": _money(
            gross_trade_pnl
        ),
        "net_trade_pnl_usd": _money(
            net_trade_pnl
        ),
        "trade_audit": trade_audit,
        "exchange_fee_usd": str(
            total_fee.quantize(Decimal("0.00000001"))
        ),
        "slippage_cost_usd": str(
            total_slippage.quantize(Decimal("0.00000001"))
        ),
        "ai_cost_usd": str(
            total_ai_cost.quantize(Decimal("0.00000001"))
        ),
        "protective_exit_model": (
            "base_candle_high_low_stop_first"
        ),
        "research_exit_policy": (
            dict(frozen_research_exit_policy)
            if frozen_research_exit_policy is not None
            else None
        ),
        # Present only for a v2 policy, so every other replay result keeps
        # its exact key set.
        **(
            {
                "research_exit_v2_counts": {
                    "partial_exits": research_partial_exit_count,
                    "breakeven_moves": research_breakeven_count,
                    "atr_trail_updates": research_atr_trail_update_count,
                }
            }
            if research_exit_v2 is not None
            else {}
        ),
        "protective_exit_time_resolution_minutes": (
            base_interval_minutes
        ),
        "historical_order_book_available": False,
        "historical_ai_context_available": False,
        "historical_vwap_estimated": vwap_estimated,
    }


def run_backtest(
    *,
    candles: list[dict[str, Any]],
    genome: dict[str, Any],
    symbol: str,
    interval_minutes: int,
    initial_capital_usd: Decimal,
    fee_bps: Decimal,
    slippage_bps: Decimal,
    assumed_ai_cost_per_15m_usd: Decimal = Decimal("0"),
    history_candles: int = 120,
    min_candles: int = 40,
    max_volume_participation_pct: Decimal = (
        DEFAULT_MAX_VOLUME_PARTICIPATION_PCT
    ),
) -> dict[str, Any]:
    compatibility_genome = {
        **genome,
        "timeframe_weights": {str(interval_minutes): 1.0},
    }
    result = run_multitimeframe_backtest(
        candle_sets={interval_minutes: candles},
        genome=compatibility_genome,
        symbol=symbol,
        base_interval_minutes=interval_minutes,
        initial_capital_usd=initial_capital_usd,
        fee_bps=fee_bps,
        slippage_bps=slippage_bps,
        assumed_ai_cost_per_15m_usd=assumed_ai_cost_per_15m_usd,
        evaluation_interval_minutes=interval_minutes,
        history_candles=history_candles,
        min_candles=min_candles,
        max_volume_participation_pct=(
            max_volume_participation_pct
        ),
    )
    result["signal_source"] = "historical_quant_only"
    return result
