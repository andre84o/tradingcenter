from bisect import bisect_left, bisect_right
from datetime import datetime, timedelta, timezone
from decimal import Decimal
from math import sqrt
from statistics import median
from typing import Any, Callable, Iterable

from app.domain.models import BacktestMode
from app.services.strategy_registry import (
    normalize_research_entry_risk,
)
from app.services.backtest import (
    PreparedMultitimeframeBacktest,
    quant_only_strategy_score,
    run_multitimeframe_backtest,
    weighted_timeframe_score,
)
from app.services.market_regime import (
    classify_point_in_time_regime,
)

ZERO = Decimal("0")
ONE_HUNDRED = Decimal("100")
EntryGate = Callable[[dict[str, Any]], bool]
EntryRiskPlan = Callable[[dict[str, Any]], dict[str, Any] | None]


def _d(value: Any, default: str = "0") -> Decimal:
    try:
        return Decimal(str(value))
    except Exception:
        return Decimal(default)


def _time(value: Any) -> datetime:
    parsed = datetime.fromisoformat(
        str(value).replace("Z", "+00:00")
    )
    if parsed.tzinfo is None:
        parsed = parsed.replace(tzinfo=timezone.utc)
    return parsed.astimezone(timezone.utc)


def _number(value: Decimal) -> str:
    return str(value.quantize(Decimal("0.00000001")))


def _mean(values: list[Decimal]) -> Decimal:
    if not values:
        return ZERO
    return sum(values, ZERO) / Decimal(len(values))


def _median(values: list[Decimal]) -> Decimal:
    if not values:
        return ZERO
    return Decimal(str(median(values)))


def _close_series(
    *,
    candles: list[dict[str, Any]],
    interval_minutes: int,
) -> tuple[list[datetime], list[Decimal]]:
    ordered = sorted(
        candles,
        key=lambda item: _time(item["open_time"]),
    )
    close_times = [
        _time(item["open_time"])
        + timedelta(minutes=interval_minutes)
        for item in ordered
    ]
    close_prices = [
        _d(item["close"])
        for item in ordered
    ]
    return close_times, close_prices


def _future_close(
    *,
    close_times: list[datetime],
    close_prices: list[Decimal],
    target: datetime,
    evaluation_end: datetime | None,
) -> tuple[datetime, Decimal] | None:
    index = bisect_left(close_times, target)
    if index >= len(close_times):
        return None

    close_time = close_times[index]
    if (
        evaluation_end is not None
        and close_time > evaluation_end
    ):
        return None

    return close_time, close_prices[index]


def _strategy_score(
    *,
    snapshots: dict[int, dict[str, Any]],
    genome: dict[str, Any],
    mode: BacktestMode,
) -> tuple[Decimal, Decimal]:
    quant_score = weighted_timeframe_score(
        snapshots=snapshots,
        genome=genome,
    )
    strategy_score = (
        quant_score
        if mode == BacktestMode.RESEARCH
        else quant_only_strategy_score(
            quant_score=quant_score,
            genome=genome,
        )
    )
    return quant_score, strategy_score


def _prepared_states(
    *,
    prepared: PreparedMultitimeframeBacktest,
    genome: dict[str, Any],
    mode: BacktestMode,
) -> list[dict[str, Any]]:
    states: list[dict[str, Any]] = []
    for candle, now, snapshots in (
        prepared.evaluation_points
    ):
        quant_score, strategy_score = _strategy_score(
            snapshots=snapshots,
            genome=genome,
            mode=mode,
        )
        states.append(
            {
                "now": now,
                "price": _d(candle["close"]),
                "quant_score": quant_score,
                "strategy_score": strategy_score,
                "timeframe_scores": {
                    str(interval): _d(
                        snapshot.get("score")
                    )
                    for interval, snapshot
                    in snapshots.items()
                },
            }
        )
    return states


def run_execution_cost_scenarios(
    *,
    candle_sets: dict[int, list[dict[str, Any]]],
    genome: dict[str, Any],
    symbol: str,
    base_interval_minutes: int,
    initial_capital_usd: Decimal,
    evaluation_interval_minutes: int,
    history_candles: int,
    min_candles: int,
    prepared: PreparedMultitimeframeBacktest,
    mode: BacktestMode = BacktestMode.FAITHFUL,
    scenarios: Iterable[
        tuple[str, Decimal, Decimal]
    ],
) -> list[dict[str, Any]]:
    outputs: list[dict[str, Any]] = []

    for name, fee_bps, slippage_bps in scenarios:
        result = run_multitimeframe_backtest(
            candle_sets=candle_sets,
            genome=genome,
            symbol=symbol,
            base_interval_minutes=base_interval_minutes,
            initial_capital_usd=initial_capital_usd,
            fee_bps=fee_bps,
            slippage_bps=slippage_bps,
            assumed_ai_cost_per_15m_usd=ZERO,
            evaluation_interval_minutes=(
                evaluation_interval_minutes
            ),
            mode=mode,
            history_candles=history_candles,
            min_candles=min_candles,
            prepared=prepared,
        )
        outputs.append(
            {
                "name": name,
                "fee_bps": str(fee_bps),
                "slippage_bps": str(slippage_bps),
                "result": result,
            }
        )

    return outputs


def analyze_signal_exit_delays(
    *,
    trade_audit: list[dict[str, Any]],
    base_candles: list[dict[str, Any]],
    base_interval_minutes: int,
    horizons_minutes: tuple[int, ...] = (
        15,
        30,
        60,
        120,
    ),
    evaluation_end: datetime | None = None,
) -> dict[str, Any]:
    close_times, close_prices = _close_series(
        candles=base_candles,
        interval_minutes=base_interval_minutes,
    )
    end = (
        evaluation_end.astimezone(timezone.utc)
        if evaluation_end is not None
        and evaluation_end.tzinfo is not None
        else evaluation_end
    )

    signal_trades = [
        item
        for item in trade_audit
        if item.get("exit_reason") == "signal_exit"
    ]
    horizon_results: dict[str, Any] = {}

    for horizon in horizons_minutes:
        improvements_pct: list[Decimal] = []
        gross_pnl_deltas: list[Decimal] = []

        for trade in signal_trades:
            exit_time = _time(trade["exit_time"])
            actual_exit = _d(
                trade["exit_market_price_usd"]
            )
            quantity = _d(trade["quantity"])
            if actual_exit <= ZERO:
                continue

            future = _future_close(
                close_times=close_times,
                close_prices=close_prices,
                target=exit_time
                + timedelta(minutes=horizon),
                evaluation_end=end,
            )
            if future is None:
                continue

            _, future_price = future
            improvement = (
                (future_price / actual_exit) - Decimal("1")
            ) * ONE_HUNDRED
            improvements_pct.append(improvement)
            gross_pnl_deltas.append(
                (future_price - actual_exit) * quantity
            )

        improved = sum(
            1 for value in improvements_pct if value > ZERO
        )
        worsened = sum(
            1 for value in improvements_pct if value < ZERO
        )
        flat = (
            len(improvements_pct) - improved - worsened
        )

        horizon_results[str(horizon)] = {
            "samples": len(improvements_pct),
            "improved_count": improved,
            "worsened_count": worsened,
            "flat_count": flat,
            "mean_exit_price_improvement_pct": _number(
                _mean(improvements_pct)
            ),
            "median_exit_price_improvement_pct": _number(
                _median(improvements_pct)
            ),
            "total_gross_pnl_delta_usd": _number(
                sum(gross_pnl_deltas, ZERO)
            ),
        }

    return {
        "signal_exit_count": len(signal_trades),
        "horizons_minutes": horizon_results,
    }


def analyze_entry_quality(
    *,
    trade_audit: list[dict[str, Any]],
    base_candles: list[dict[str, Any]],
    base_interval_minutes: int,
    horizons_minutes: tuple[int, ...] = (
        15,
        30,
        60,
        120,
    ),
    evaluation_end: datetime | None = None,
) -> dict[str, Any]:
    close_times, close_prices = _close_series(
        candles=base_candles,
        interval_minutes=base_interval_minutes,
    )
    end = (
        evaluation_end.astimezone(timezone.utc)
        if evaluation_end is not None
        and evaluation_end.tzinfo is not None
        else evaluation_end
    )

    horizon_results: dict[str, Any] = {}
    for horizon in horizons_minutes:
        returns: list[Decimal] = []

        for trade in trade_audit:
            entry_time = _time(trade["entry_time"])
            entry_price = _d(
                trade["entry_market_price_usd"]
            )
            if entry_price <= ZERO:
                continue

            future = _future_close(
                close_times=close_times,
                close_prices=close_prices,
                target=entry_time
                + timedelta(minutes=horizon),
                evaluation_end=end,
            )
            if future is None:
                continue

            _, future_price = future
            returns.append(
                (
                    (future_price / entry_price)
                    - Decimal("1")
                )
                * ONE_HUNDRED
            )

        positive = sum(
            1 for value in returns if value > ZERO
        )
        negative = sum(
            1 for value in returns if value < ZERO
        )
        flat = len(returns) - positive - negative

        horizon_results[str(horizon)] = {
            "samples": len(returns),
            "positive_count": positive,
            "negative_count": negative,
            "flat_count": flat,
            "positive_rate_pct": _number(
                (
                    Decimal(positive)
                    / Decimal(len(returns))
                    * ONE_HUNDRED
                )
                if returns
                else ZERO
            ),
            "mean_forward_return_pct": _number(
                _mean(returns)
            ),
            "median_forward_return_pct": _number(
                _median(returns)
            ),
        }

    winners = [
        item
        for item in trade_audit
        if _d(item.get("net_pnl_usd")) > ZERO
    ]
    losers = [
        item
        for item in trade_audit
        if _d(item.get("net_pnl_usd")) <= ZERO
    ]

    def mean_field(
        items: list[dict[str, Any]],
        field: str,
    ) -> Decimal:
        return _mean(
            [
                _d(item.get(field))
                for item in items
            ]
        )

    timeframe_keys = sorted(
        {
            str(key)
            for item in trade_audit
            for key in (
                item.get("entry_timeframe_scores")
                or {}
            )
        },
        key=int,
    )
    timeframe_comparison: dict[str, Any] = {}

    for timeframe in timeframe_keys:
        winner_scores = [
            _d(
                (
                    item.get("entry_timeframe_scores")
                    or {}
                ).get(timeframe)
            )
            for item in winners
            if timeframe
            in (
                item.get("entry_timeframe_scores")
                or {}
            )
        ]
        loser_scores = [
            _d(
                (
                    item.get("entry_timeframe_scores")
                    or {}
                ).get(timeframe)
            )
            for item in losers
            if timeframe
            in (
                item.get("entry_timeframe_scores")
                or {}
            )
        ]
        timeframe_comparison[timeframe] = {
            "winner_mean": _number(
                _mean(winner_scores)
            ),
            "loser_mean": _number(
                _mean(loser_scores)
            ),
            "winner_samples": len(winner_scores),
            "loser_samples": len(loser_scores),
        }

    return {
        "trade_count": len(trade_audit),
        "winner_count": len(winners),
        "loser_count": len(losers),
        "horizons_minutes": horizon_results,
        "entry_score_comparison": {
            "winner_mean": _number(
                mean_field(winners, "entry_score")
            ),
            "loser_mean": _number(
                mean_field(losers, "entry_score")
            ),
        },
        "entry_quant_score_comparison": {
            "winner_mean": _number(
                mean_field(
                    winners,
                    "entry_quant_score",
                )
            ),
            "loser_mean": _number(
                mean_field(
                    losers,
                    "entry_quant_score",
                )
            ),
        },
        "entry_timeframe_score_comparison": (
            timeframe_comparison
        ),
    }


def analyze_pre_entry_trajectory(
    *,
    prepared: PreparedMultitimeframeBacktest,
    genome: dict[str, Any],
    mode: BacktestMode,
    trade_audit: list[dict[str, Any]],
    offsets_minutes: tuple[int, ...] = (
        60,
        30,
        15,
        0,
    ),
) -> dict[str, Any]:
    states = _prepared_states(
        prepared=prepared,
        genome=genome,
        mode=mode,
    )
    times = [item["now"] for item in states]
    samples: list[dict[str, Any]] = []

    for trade in trade_audit:
        entry_time = _time(trade["entry_time"])
        points: dict[str, Any] = {}

        for offset in offsets_minutes:
            target = entry_time - timedelta(
                minutes=offset
            )
            index = bisect_right(times, target) - 1
            if index < 0:
                continue

            state = states[index]
            points[str(offset)] = {
                "time": state["now"].isoformat(),
                "price": _number(state["price"]),
                "strategy_score": _number(
                    state["strategy_score"]
                ),
                "quant_score": _number(
                    state["quant_score"]
                ),
                "timeframe_scores": {
                    key: _number(value)
                    for key, value in (
                        state["timeframe_scores"].items()
                    )
                },
            }

        current = points.get("0")
        earlier = points.get("60")
        runup = None
        if (
            current is not None
            and earlier is not None
            and _d(earlier["price"]) > ZERO
        ):
            runup = (
                (
                    _d(current["price"])
                    / _d(earlier["price"])
                )
                - Decimal("1")
            ) * ONE_HUNDRED

        samples.append(
            {
                "entry_time": entry_time.isoformat(),
                "net_pnl_usd": str(
                    trade.get("net_pnl_usd", "0")
                ),
                "winner": (
                    _d(trade.get("net_pnl_usd")) > ZERO
                ),
                "pre_entry_runup_60m_pct": (
                    _number(runup)
                    if runup is not None
                    else None
                ),
                "points": points,
            }
        )

    winners = [
        item for item in samples if item["winner"]
    ]
    losers = [
        item for item in samples if not item["winner"]
    ]

    def cohort_summary(
        cohort: list[dict[str, Any]],
    ) -> dict[str, Any]:
        offsets: dict[str, Any] = {}
        for offset in offsets_minutes:
            key = str(offset)
            states_at_offset = [
                item["points"][key]
                for item in cohort
                if key in item["points"]
            ]
            timeframe_keys = sorted(
                {
                    timeframe
                    for point in states_at_offset
                    for timeframe in (
                        point["timeframe_scores"]
                    )
                },
                key=int,
            )
            offsets[key] = {
                "samples": len(states_at_offset),
                "strategy_score_mean": _number(
                    _mean(
                        [
                            _d(point["strategy_score"])
                            for point in states_at_offset
                        ]
                    )
                ),
                "quant_score_mean": _number(
                    _mean(
                        [
                            _d(point["quant_score"])
                            for point in states_at_offset
                        ]
                    )
                ),
                "timeframe_score_means": {
                    timeframe: _number(
                        _mean(
                            [
                                _d(
                                    point[
                                        "timeframe_scores"
                                    ][timeframe]
                                )
                                for point
                                in states_at_offset
                                if timeframe in point[
                                    "timeframe_scores"
                                ]
                            ]
                        )
                    )
                    for timeframe in timeframe_keys
                },
            }

        runups = [
            _d(item["pre_entry_runup_60m_pct"])
            for item in cohort
            if item["pre_entry_runup_60m_pct"]
            is not None
        ]
        return {
            "trades": len(cohort),
            "mean_pre_entry_runup_60m_pct": _number(
                _mean(runups)
            ),
            "offsets": offsets,
        }

    return {
        "offsets_minutes": list(offsets_minutes),
        "winner": cohort_summary(winners),
        "loser": cohort_summary(losers),
        "samples": samples,
    }


def _rising_score_gate(
    context: dict[str, Any],
) -> bool:
    history = context["history"]
    if not history:
        return False
    return _d(context["strategy_score"]) > _d(
        history[-1]["strategy_score"]
    )


def _fresh_signal_gate(
    context: dict[str, Any],
    *,
    max_age_minutes: int = 30,
) -> bool:
    history = context["history"]
    threshold = _d(context["entry_threshold"])
    cadence = int(
        context["evaluation_interval_minutes"]
    )
    consecutive_prior = 0
    for item in reversed(history):
        if _d(item["strategy_score"]) < threshold:
            break
        consecutive_prior += 1

    return (
        consecutive_prior * cadence
        <= max_age_minutes
    )


def _confirmation_15m_gate(
    context: dict[str, Any],
) -> bool:
    scores = context["timeframe_scores"]
    if "15" not in scores:
        return False
    return _d(scores["15"]) > ZERO


def _runup_guard_gate(
    context: dict[str, Any],
    *,
    lookback_minutes: int = 60,
    max_runup_pct: Decimal = Decimal("1"),
) -> bool:
    history = context["history"]
    now = context["now"]
    current_price = _d(context["price"])
    target = now - timedelta(
        minutes=lookback_minutes
    )

    candidate = None
    for item in reversed(history):
        if item["now"] <= target:
            candidate = item
            break

    if candidate is None:
        return False

    prior_price = _d(candidate["price"])
    if prior_price <= ZERO:
        return False

    runup = (
        (current_price / prior_price)
        - Decimal("1")
    ) * ONE_HUNDRED
    return runup <= max_runup_pct


def entry_gate_variants() -> list[
    tuple[str, EntryGate | None]
]:
    return [
        ("A_baseline", None),
        ("B_score_rising", _rising_score_gate),
        (
            "C_fresh_signal_30m",
            lambda context: _fresh_signal_gate(
                context,
                max_age_minutes=30,
            ),
        ),
        (
            "D_15m_confirmation",
            _confirmation_15m_gate,
        ),
        (
            "E_60m_runup_max_1pct",
            lambda context: _runup_guard_gate(
                context,
                lookback_minutes=60,
                max_runup_pct=Decimal("1"),
            ),
        ),
    ]


def run_entry_gate_experiments(
    *,
    candle_sets: dict[int, list[dict[str, Any]]],
    genome: dict[str, Any],
    symbol: str,
    base_interval_minutes: int,
    initial_capital_usd: Decimal,
    fee_bps: Decimal,
    slippage_bps: Decimal,
    evaluation_interval_minutes: int,
    history_candles: int,
    min_candles: int,
    prepared: PreparedMultitimeframeBacktest,
    mode: BacktestMode = BacktestMode.FAITHFUL,
) -> list[dict[str, Any]]:
    outputs: list[dict[str, Any]] = []

    for name, gate in entry_gate_variants():
        result = run_multitimeframe_backtest(
            candle_sets=candle_sets,
            genome=genome,
            symbol=symbol,
            base_interval_minutes=base_interval_minutes,
            initial_capital_usd=initial_capital_usd,
            fee_bps=fee_bps,
            slippage_bps=slippage_bps,
            assumed_ai_cost_per_15m_usd=ZERO,
            evaluation_interval_minutes=(
                evaluation_interval_minutes
            ),
            mode=mode,
            history_candles=history_candles,
            min_candles=min_candles,
            prepared=prepared,
            entry_gate=gate,
        )
        outputs.append(
            {
                "name": name,
                "result": result,
            }
        )

    return outputs


def build_price_runup_gate(
    *,
    base_candles: list[dict[str, Any]],
    base_interval_minutes: int,
    lookback_minutes: int,
    max_runup_pct: Decimal,
) -> EntryGate:
    if lookback_minutes <= 0:
        raise ValueError("lookback_minutes must be positive")
    if max_runup_pct < ZERO:
        raise ValueError("max_runup_pct cannot be negative")

    close_times, close_prices = _close_series(
        candles=base_candles,
        interval_minutes=base_interval_minutes,
    )

    def gate(context: dict[str, Any]) -> bool:
        now = _time(context["now"])
        current_price = _d(context["price"])
        target = now - timedelta(minutes=lookback_minutes)
        index = bisect_right(close_times, target) - 1

        if index < 0 or current_price <= ZERO:
            return False

        prior_price = close_prices[index]
        if prior_price <= ZERO:
            return False

        runup_pct = (
            (current_price / prior_price) - Decimal("1")
        ) * ONE_HUNDRED
        return runup_pct <= max_runup_pct

    return gate


def run_runup_parameter_sweep(
    *,
    candle_sets: dict[int, list[dict[str, Any]]],
    genome: dict[str, Any],
    symbol: str,
    base_interval_minutes: int,
    initial_capital_usd: Decimal,
    evaluation_interval_minutes: int,
    history_candles: int,
    min_candles: int,
    prepared: PreparedMultitimeframeBacktest,
    mode: BacktestMode,
    lookbacks_minutes: Iterable[int],
    max_runups_pct: Iterable[Decimal],
    cost_scenarios: Iterable[
        tuple[str, Decimal, Decimal]
    ],
) -> list[dict[str, Any]]:
    base_candles = candle_sets[base_interval_minutes]
    outputs: list[dict[str, Any]] = []

    for lookback_minutes in lookbacks_minutes:
        for max_runup_pct in max_runups_pct:
            gate = build_price_runup_gate(
                base_candles=base_candles,
                base_interval_minutes=base_interval_minutes,
                lookback_minutes=lookback_minutes,
                max_runup_pct=max_runup_pct,
            )

            for (
                cost_name,
                fee_bps,
                slippage_bps,
            ) in cost_scenarios:
                result = run_multitimeframe_backtest(
                    candle_sets=candle_sets,
                    genome=genome,
                    symbol=symbol,
                    base_interval_minutes=(
                        base_interval_minutes
                    ),
                    initial_capital_usd=(
                        initial_capital_usd
                    ),
                    fee_bps=fee_bps,
                    slippage_bps=slippage_bps,
                    assumed_ai_cost_per_15m_usd=ZERO,
                    evaluation_interval_minutes=(
                        evaluation_interval_minutes
                    ),
                    mode=mode,
                    history_candles=history_candles,
                    min_candles=min_candles,
                    prepared=prepared,
                    entry_gate=gate,
                )
                outputs.append(
                    {
                        "symbol": symbol,
                        "lookback_minutes": (
                            lookback_minutes
                        ),
                        "max_runup_pct": str(
                            max_runup_pct
                        ),
                        "cost_scenario": cost_name,
                        "fee_bps": str(fee_bps),
                        "slippage_bps": str(
                            slippage_bps
                        ),
                        "return_pct": result[
                            "return_pct"
                        ],
                        "max_drawdown_pct": result[
                            "max_drawdown_pct"
                        ],
                        "trade_count": result[
                            "trade_count"
                        ],
                        "wins": result["wins"],
                        "losses": result["losses"],
                        "entry_gate_rejections": result[
                            "entry_gate_rejections"
                        ],
                        "exchange_fee_usd": result[
                            "exchange_fee_usd"
                        ],
                        "slippage_cost_usd": result[
                            "slippage_cost_usd"
                        ],
                    }
                )

    return outputs


def summarize_runup_sweep(
    rows: list[dict[str, Any]],
) -> list[dict[str, Any]]:
    groups: dict[
        tuple[int, str, str],
        list[dict[str, Any]],
    ] = {}

    for row in rows:
        key = (
            int(row["lookback_minutes"]),
            str(row["max_runup_pct"]),
            str(row["cost_scenario"]),
        )
        groups.setdefault(key, []).append(row)

    summary: list[dict[str, Any]] = []
    for (
        lookback_minutes,
        max_runup_pct,
        cost_scenario,
    ), items in groups.items():
        returns = [
            _d(item["return_pct"])
            for item in items
        ]
        drawdowns = [
            _d(item["max_drawdown_pct"])
            for item in items
        ]
        positive_windows = sum(
            1 for value in returns if value > ZERO
        )
        summary.append(
            {
                "lookback_minutes": lookback_minutes,
                "max_runup_pct": max_runup_pct,
                "cost_scenario": cost_scenario,
                "windows": len(items),
                "positive_windows": positive_windows,
                "mean_return_pct": _number(
                    _mean(returns)
                ),
                "median_return_pct": _number(
                    _median(returns)
                ),
                "worst_return_pct": _number(
                    min(returns) if returns else ZERO
                ),
                "mean_drawdown_pct": _number(
                    _mean(drawdowns)
                ),
                "total_trades": sum(
                    int(item["trade_count"])
                    for item in items
                ),
            }
        )

    return sorted(
        summary,
        key=lambda item: (
            str(item["cost_scenario"]),
            -_d(item["mean_return_pct"]),
            _d(item["mean_drawdown_pct"]),
        ),
    )


MARKET_STRUCTURE_GATE_MODES = (
    "strong_support_near",
    "no_near_strong_resistance",
    "support_stronger_than_resistance",
    "support_confirmed_timeframes",
    "structure_confluence",
)


def _market_structure_snapshot(
    context: dict[str, Any],
    interval: int,
) -> dict[str, Any]:
    snapshots = context.get("snapshots") or {}
    snapshot = (
        snapshots.get(interval)
        or snapshots.get(str(interval))
        or {}
    )
    return (
        snapshot
        if isinstance(snapshot, dict)
        else {}
    )


def _optional_decimal(
    value: Any,
) -> Decimal | None:
    if value is None:
        return None
    try:
        parsed = Decimal(str(value))
    except Exception:
        return None
    return parsed


def build_market_structure_entry_gate(
    *,
    mode: str,
    base_gate: EntryGate | None = None,
    timeframes: tuple[int, ...] = (15, 60),
    min_strength: Decimal = Decimal("70"),
    max_support_distance_pct: Decimal = Decimal("1"),
    max_resistance_distance_pct: Decimal = Decimal("0.75"),
) -> EntryGate:
    if mode not in MARKET_STRUCTURE_GATE_MODES:
        raise ValueError(
            f"Unknown market-structure gate mode: {mode}"
        )
    if not timeframes:
        raise ValueError(
            "Market-structure gate requires timeframes"
        )
    if min_strength < ZERO or min_strength > ONE_HUNDRED:
        raise ValueError(
            "min_strength must be between 0 and 100"
        )
    if max_support_distance_pct < ZERO:
        raise ValueError(
            "max_support_distance_pct cannot be negative"
        )
    if max_resistance_distance_pct < ZERO:
        raise ValueError(
            "max_resistance_distance_pct cannot be negative"
        )

    def support_state(
        snapshot: dict[str, Any],
    ) -> tuple[Decimal | None, Decimal | None]:
        return (
            _optional_decimal(
                snapshot.get(
                    "nearest_support_strength"
                )
            ),
            _optional_decimal(
                snapshot.get(
                    "nearest_support_distance_pct"
                )
            ),
        )

    def resistance_state(
        snapshot: dict[str, Any],
    ) -> tuple[Decimal | None, Decimal | None]:
        return (
            _optional_decimal(
                snapshot.get(
                    "nearest_resistance_strength"
                )
            ),
            _optional_decimal(
                snapshot.get(
                    "nearest_resistance_distance_pct"
                )
            ),
        )

    def strong_support_near(
        snapshot: dict[str, Any],
    ) -> bool:
        strength, distance = support_state(
            snapshot
        )
        return (
            strength is not None
            and distance is not None
            and strength >= min_strength
            and distance <= max_support_distance_pct
        )

    def near_strong_resistance(
        snapshot: dict[str, Any],
    ) -> bool:
        strength, distance = resistance_state(
            snapshot
        )
        return (
            strength is not None
            and distance is not None
            and strength >= min_strength
            and distance
            <= max_resistance_distance_pct
        )

    def gate(context: dict[str, Any]) -> bool:
        if (
            base_gate is not None
            and not bool(base_gate(context))
        ):
            return False

        selected = [
            _market_structure_snapshot(
                context,
                interval,
            )
            for interval in timeframes
        ]
        supports = [
            state
            for state in (
                support_state(snapshot)
                for snapshot in selected
            )
            if state[0] is not None
        ]
        resistances = [
            state
            for state in (
                resistance_state(snapshot)
                for snapshot in selected
            )
            if state[0] is not None
        ]

        has_strong_support_near = any(
            strong_support_near(snapshot)
            for snapshot in selected
        )
        has_near_strong_resistance = any(
            near_strong_resistance(snapshot)
            for snapshot in selected
        )

        support_strengths = [
            strength
            for strength, _ in supports
            if strength is not None
        ]
        resistance_strengths = [
            strength
            for strength, _ in resistances
            if strength is not None
        ]
        strongest_support = (
            max(support_strengths)
            if support_strengths
            else None
        )
        strongest_resistance = (
            max(resistance_strengths)
            if resistance_strengths
            else None
        )
        support_advantage = (
            strongest_support is not None
            and (
                strongest_resistance is None
                or strongest_support
                > strongest_resistance
            )
        )
        support_confirmed = all(
            strong_support_near(snapshot)
            for snapshot in selected
        )

        if mode == "strong_support_near":
            return has_strong_support_near
        if mode == "no_near_strong_resistance":
            return not has_near_strong_resistance
        if mode == "support_stronger_than_resistance":
            return support_advantage
        if mode == "support_confirmed_timeframes":
            return support_confirmed

        return (
            has_strong_support_near
            and not has_near_strong_resistance
            and support_advantage
        )

    return gate


def market_structure_entry_gate_variants(
    *,
    base_gate: EntryGate | None,
    timeframes: tuple[int, ...] = (15, 60),
    min_strength: Decimal = Decimal("70"),
    max_support_distance_pct: Decimal = Decimal("1"),
    max_resistance_distance_pct: Decimal = Decimal("0.75"),
) -> list[tuple[str, EntryGate | None]]:
    def build(mode: str) -> EntryGate:
        return build_market_structure_entry_gate(
            mode=mode,
            base_gate=base_gate,
            timeframes=timeframes,
            min_strength=min_strength,
            max_support_distance_pct=(
                max_support_distance_pct
            ),
            max_resistance_distance_pct=(
                max_resistance_distance_pct
            ),
        )

    return [
        ("A_runup_baseline", base_gate),
        (
            "B_strong_support_near",
            build("strong_support_near"),
        ),
        (
            "C_no_near_strong_resistance",
            build("no_near_strong_resistance"),
        ),
        (
            "D_support_stronger_than_resistance",
            build(
                "support_stronger_than_resistance"
            ),
        ),
        (
            "E_support_confirmed_15m_60m",
            build("support_confirmed_timeframes"),
        ),
        (
            "F_structure_confluence",
            build("structure_confluence"),
        ),
    ]



def build_resistance_room_entry_gate(
    *,
    base_gate: EntryGate | None,
    timeframes: tuple[int, ...] = (5, 15),
    min_distance_pct: Decimal,
) -> EntryGate:
    if not timeframes:
        raise ValueError(
            "Resistance-room gate requires timeframes"
        )
    if min_distance_pct < ZERO:
        raise ValueError(
            "min_distance_pct cannot be negative"
        )

    def gate(context: dict[str, Any]) -> bool:
        if (
            base_gate is not None
            and not bool(base_gate(context))
        ):
            return False

        distances: list[Decimal] = []
        for interval in timeframes:
            snapshot = _market_structure_snapshot(
                context,
                interval,
            )
            distance = _optional_decimal(
                snapshot.get(
                    "nearest_resistance_distance_pct"
                )
            )
            if (
                distance is not None
                and distance >= ZERO
            ):
                distances.append(distance)

        if not distances:
            return False

        return min(distances) >= min_distance_pct

    return gate


def build_room_bounce_entry_gate(
    *,
    base_gate: EntryGate | None,
    resistance_timeframes: tuple[int, ...] = (
        5,
        15,
    ),
    min_resistance_distance_pct: Decimal = (
        Decimal("0.10")
    ),
    max_15m_range_position_pct: Decimal = (
        Decimal("90")
    ),
    min_1m_macd_pct: Decimal = Decimal("0.05"),
    min_1m_momentum_pct: Decimal = Decimal("0.15"),
) -> EntryGate:
    if (
        max_15m_range_position_pct < ZERO
        or max_15m_range_position_pct
        > ONE_HUNDRED
    ):
        raise ValueError(
            "max_15m_range_position_pct must be "
            "between 0 and 100"
        )

    room_gate = build_resistance_room_entry_gate(
        base_gate=base_gate,
        timeframes=resistance_timeframes,
        min_distance_pct=(
            min_resistance_distance_pct
        ),
    )

    def gate(context: dict[str, Any]) -> bool:
        if not bool(room_gate(context)):
            return False

        one = _market_structure_snapshot(
            context,
            1,
        )
        fifteen = _market_structure_snapshot(
            context,
            15,
        )

        one_close = _optional_decimal(
            one.get("close_price")
        )
        one_macd = _optional_decimal(
            one.get("macd")
        )
        one_momentum = _optional_decimal(
            one.get("momentum_10_pct")
        )
        support = _optional_decimal(
            fifteen.get("support_20")
        )
        resistance = _optional_decimal(
            fifteen.get("resistance_20")
        )
        close = _optional_decimal(
            fifteen.get("close_price")
        )

        if (
            one_close is None
            or one_close <= ZERO
            or one_macd is None
            or one_momentum is None
            or support is None
            or resistance is None
            or close is None
            or resistance <= support
        ):
            return False

        macd_pct = (
            one_macd
            / one_close
            * ONE_HUNDRED
        )
        range_position_pct = (
            (close - support)
            / (resistance - support)
            * ONE_HUNDRED
        )

        return (
            macd_pct >= min_1m_macd_pct
            and one_momentum
            >= min_1m_momentum_pct
            and range_position_pct
            <= max_15m_range_position_pct
        )

    return gate


def build_structure_risk_plan(
    *,
    timeframes: tuple[int, ...] = (15, 60, 240, 1440),
    min_support_strength: Decimal = Decimal("70"),
    min_resistance_strength: Decimal = Decimal("45"),
    stop_buffer_pct: Decimal = Decimal("0.25"),
    stop_buffer_atr_multiple: Decimal | None = None,
    target_buffer_pct: Decimal = Decimal("0.10"),
    min_reward_risk: Decimal = Decimal("0"),
) -> EntryRiskPlan:
    if not timeframes:
        raise ValueError("Structure risk plan requires timeframes")
    if not ZERO <= min_support_strength <= ONE_HUNDRED:
        raise ValueError("min_support_strength must be between 0 and 100")
    if not ZERO <= min_resistance_strength <= ONE_HUNDRED:
        raise ValueError("min_resistance_strength must be between 0 and 100")
    if stop_buffer_pct < ZERO or target_buffer_pct < ZERO:
        raise ValueError("Structure buffers cannot be negative")
    if (
        stop_buffer_atr_multiple is not None
        and stop_buffer_atr_multiple < ZERO
    ):
        raise ValueError(
            "stop_buffer_atr_multiple cannot be negative"
        )
    if min_reward_risk < ZERO:
        raise ValueError("min_reward_risk cannot be negative")

    hundred = Decimal("100")

    def plan(context: dict[str, Any]) -> dict[str, Any]:
        entry_price = _optional_decimal(context.get("price"))
        if entry_price is None or entry_price <= ZERO:
            return {"approved": False, "reason": "invalid_entry_price"}

        supports: list[tuple[Decimal, int, Decimal, Decimal]] = []
        resistances: list[tuple[Decimal, int, Decimal, Decimal]] = []

        for interval in timeframes:
            snapshot = _market_structure_snapshot(context, interval)
            support = _optional_decimal(snapshot.get("nearest_support"))
            support_strength = _optional_decimal(
                snapshot.get("nearest_support_strength")
            )
            if (
                support is not None
                and support_strength is not None
                and ZERO < support < entry_price
                and support_strength >= min_support_strength
            ):
                supports.append(
                    (entry_price - support, interval, support, support_strength)
                )

            resistance = _optional_decimal(
                snapshot.get("nearest_resistance")
            )
            resistance_strength = _optional_decimal(
                snapshot.get("nearest_resistance_strength")
            )
            if (
                resistance is not None
                and resistance_strength is not None
                and resistance > entry_price
                and resistance_strength >= min_resistance_strength
            ):
                resistances.append(
                    (
                        resistance - entry_price,
                        interval,
                        resistance,
                        resistance_strength,
                    )
                )

        if not supports:
            return {"approved": False, "reason": "no_meaningful_support"}
        if not resistances:
            return {"approved": False, "reason": "no_meaningful_resistance"}

        _, support_tf, support_price, support_strength = min(
            supports, key=lambda item: item[0]
        )
        _, resistance_tf, resistance_price, resistance_strength = min(
            resistances, key=lambda item: item[0]
        )

        support_snapshot = _market_structure_snapshot(
            context,
            support_tf,
        )
        support_atr = _optional_decimal(
            support_snapshot.get("atr_14")
        )
        if stop_buffer_atr_multiple is not None:
            if support_atr is None or support_atr <= ZERO:
                return {
                    "approved": False,
                    "reason": "missing_atr_for_structure_stop",
                }
            stop_buffer_usd = (
                support_atr
                * stop_buffer_atr_multiple
            )
            stop_buffer_mode = "atr"
        else:
            stop_buffer_usd = (
                support_price
                * stop_buffer_pct
                / hundred
            )
            stop_buffer_mode = "percent"

        stop_loss_price = (
            support_price - stop_buffer_usd
        )
        take_profit_price = resistance_price * (
            Decimal("1") - target_buffer_pct / hundred
        )
        risk = entry_price - stop_loss_price
        reward = take_profit_price - entry_price
        if risk <= ZERO:
            return {"approved": False, "reason": "invalid_structure_stop"}
        if reward <= ZERO:
            return {"approved": False, "reason": "invalid_structure_target"}

        reward_risk = reward / risk
        stop_loss_pct = risk / entry_price
        if reward_risk < min_reward_risk:
            return {
                "approved": False,
                "reason": "reward_risk_below_minimum",
                "reward_risk": reward_risk,
                "minimum_reward_risk": min_reward_risk,
                "support_price_usd": support_price,
                "resistance_price_usd": resistance_price,
                "support_timeframe_minutes": support_tf,
                "resistance_timeframe_minutes": resistance_tf,
            }

        return {
            "approved": True,
            "reason": "approved_structure_risk_plan",
            "stop_loss_price_usd": stop_loss_price,
            "take_profit_price_usd": take_profit_price,
            "stop_loss_pct": stop_loss_pct,
            "take_profit_rr": reward_risk,
            "reward_risk": reward_risk,
            "minimum_reward_risk": min_reward_risk,
            "support_price_usd": support_price,
            "support_strength": support_strength,
            "support_timeframe_minutes": support_tf,
            "resistance_price_usd": resistance_price,
            "resistance_strength": resistance_strength,
            "resistance_timeframe_minutes": resistance_tf,
            "stop_buffer_mode": stop_buffer_mode,
            "stop_buffer_pct": (
                stop_buffer_pct
                if stop_buffer_mode == "percent"
                else None
            ),
            "stop_buffer_atr_multiple": (
                stop_buffer_atr_multiple
                if stop_buffer_mode == "atr"
                else None
            ),
            "stop_buffer_atr_14": (
                support_atr
                if stop_buffer_mode == "atr"
                else None
            ),
            "stop_buffer_usd": stop_buffer_usd,
            "target_buffer_pct": target_buffer_pct,
        }

    return plan


def build_breakout_retest_risk_plan(
    *,
    timeframe_minutes: int,
    buffer_atr_multiple: Decimal = Decimal("0.25"),
    take_profit_rr: Decimal = Decimal("2"),
) -> EntryRiskPlan:
    if timeframe_minutes <= 0:
        raise ValueError("timeframe_minutes must be positive")
    if buffer_atr_multiple < ZERO:
        raise ValueError("buffer_atr_multiple cannot be negative")
    if take_profit_rr <= ZERO:
        raise ValueError("take_profit_rr must be positive")

    def plan(context: dict[str, Any]) -> dict[str, Any]:
        entry_price = _optional_decimal(context.get("price"))
        if entry_price is None or entry_price <= ZERO:
            return {"approved": False, "reason": "invalid_entry_price"}

        snapshot = _market_structure_snapshot(
            context,
            timeframe_minutes,
        )
        if snapshot.get("breakout_retest_confirmation") is not True:
            return {
                "approved": False,
                "reason": "missing_breakout_retest_confirmation",
            }
        level = _optional_decimal(
            snapshot.get("breakout_retest_level")
        )
        atr = _optional_decimal(snapshot.get("atr_14"))
        if level is None or level <= ZERO or level >= entry_price:
            return {
                "approved": False,
                "reason": "invalid_breakout_retest_level",
            }
        if buffer_atr_multiple > ZERO and (
            atr is None or atr <= ZERO
        ):
            return {
                "approved": False,
                "reason": "missing_atr_for_breakout_buffer",
            }

        buffer_usd = (atr or ZERO) * buffer_atr_multiple
        stop_loss_price = level - buffer_usd
        risk = entry_price - stop_loss_price
        if stop_loss_price <= ZERO or risk <= ZERO:
            return {
                "approved": False,
                "reason": "invalid_breakout_structure_stop",
            }

        take_profit_price = entry_price + risk * take_profit_rr
        return {
            "approved": True,
            "reason": "approved_breakout_retest_risk_plan",
            "stop_loss_price_usd": stop_loss_price,
            "take_profit_price_usd": take_profit_price,
            "stop_loss_pct": risk / entry_price,
            "take_profit_rr": take_profit_rr,
            "reward_risk": take_profit_rr,
            "breakout_retest_level": level,
            "breakout_timeframe_minutes": timeframe_minutes,
            "buffer_atr_14": atr,
            "buffer_atr_multiple": buffer_atr_multiple,
            "buffer_usd": buffer_usd,
        }

    return plan


def build_liquidity_sweep_risk_plan(
    *,
    timeframe_minutes: int,
    buffer_atr_multiple: Decimal = Decimal("0.10"),
    take_profit_rr: Decimal = Decimal("2"),
) -> EntryRiskPlan:
    if timeframe_minutes <= 0:
        raise ValueError("timeframe_minutes must be positive")
    if buffer_atr_multiple < ZERO:
        raise ValueError("buffer_atr_multiple cannot be negative")
    if take_profit_rr <= ZERO:
        raise ValueError("take_profit_rr must be positive")

    def plan(context: dict[str, Any]) -> dict[str, Any]:
        entry_price = _optional_decimal(context.get("price"))
        if entry_price is None or entry_price <= ZERO:
            return {"approved": False, "reason": "invalid_entry_price"}

        snapshot = _market_structure_snapshot(
            context,
            timeframe_minutes,
        )
        if snapshot.get("liquidity_sweep_reclaim") is not True:
            return {
                "approved": False,
                "reason": "missing_liquidity_sweep_reclaim",
            }
        sweep_low = _optional_decimal(
            snapshot.get("liquidity_sweep_low")
        )
        atr = _optional_decimal(snapshot.get("atr_14"))
        if (
            sweep_low is None
            or sweep_low <= ZERO
            or sweep_low >= entry_price
        ):
            return {
                "approved": False,
                "reason": "invalid_liquidity_sweep_low",
            }
        if buffer_atr_multiple > ZERO and (
            atr is None or atr <= ZERO
        ):
            return {
                "approved": False,
                "reason": "missing_atr_for_sweep_buffer",
            }

        buffer_usd = (atr or ZERO) * buffer_atr_multiple
        stop_loss_price = sweep_low - buffer_usd
        risk = entry_price - stop_loss_price
        if stop_loss_price <= ZERO or risk <= ZERO:
            return {
                "approved": False,
                "reason": "invalid_liquidity_sweep_stop",
            }

        take_profit_price = entry_price + risk * take_profit_rr
        return {
            "approved": True,
            "reason": "approved_liquidity_sweep_risk_plan",
            "stop_loss_price_usd": stop_loss_price,
            "take_profit_price_usd": take_profit_price,
            "stop_loss_pct": risk / entry_price,
            "take_profit_rr": take_profit_rr,
            "reward_risk": take_profit_rr,
            "liquidity_sweep_low": sweep_low,
            "sweep_timeframe_minutes": timeframe_minutes,
            "buffer_atr_14": atr,
            "buffer_atr_multiple": buffer_atr_multiple,
            "buffer_usd": buffer_usd,
        }

    return plan


def build_atr_entry_risk_plan(
    *,
    timeframe_minutes: int,
    atr_multiple: Decimal,
    take_profit_rr: Decimal | None,
) -> EntryRiskPlan:
    """ATR stop at entry. ``take_profit_rr`` None means no fixed target."""
    if timeframe_minutes <= 0:
        raise ValueError("timeframe_minutes must be positive")
    if atr_multiple <= ZERO:
        raise ValueError("atr_multiple must be positive")
    if take_profit_rr is not None and take_profit_rr <= ZERO:
        raise ValueError("take_profit_rr must be positive")

    def plan(context: dict[str, Any]) -> dict[str, Any]:
        entry_price = _optional_decimal(context.get("price"))
        if entry_price is None or entry_price <= ZERO:
            return {"approved": False, "reason": "invalid_entry_price"}

        snapshot = _market_structure_snapshot(
            context,
            timeframe_minutes,
        )
        atr = _optional_decimal(snapshot.get("atr_14"))
        if atr is None or atr <= ZERO:
            return {
                "approved": False,
                "reason": "missing_atr_for_dynamic_stop",
            }

        risk = atr * atr_multiple
        if risk <= ZERO or risk >= entry_price:
            return {
                "approved": False,
                "reason": "invalid_atr_stop_distance",
            }

        stop_loss_price = entry_price - risk
        take_profit_price = (
            entry_price + risk * take_profit_rr
            if take_profit_rr is not None
            else None
        )
        return {
            "approved": True,
            "reason": "approved_atr_entry_risk_plan",
            "stop_loss_price_usd": stop_loss_price,
            "take_profit_price_usd": take_profit_price,
            "stop_loss_pct": risk / entry_price,
            "take_profit_rr": take_profit_rr,
            "reward_risk": take_profit_rr,
            "atr_14": atr,
            "atr_timeframe_minutes": timeframe_minutes,
            "atr_multiple": atr_multiple,
        }

    return plan


_PRIOR_HIGH_REFERENCES = {"prior_high_20": 20, "prior_high_10": 10}
# Bumped when the prior-high semantics change; part of the validation
# checkpoint fingerprint of genomes that use a prior-high reference.
# v2: candle and snapshot times compared as instants (v1 compared text and
# rejected every entry when the database returned non-UTC offsets).
PRIOR_HIGH_REFERENCE_VERSION = "prior-high-reference-v2"


def _utc_instant(value: Any) -> datetime | None:
    if isinstance(value, datetime):
        parsed = value
    elif isinstance(value, str) and value:
        try:
            parsed = datetime.fromisoformat(value.replace("Z", "+00:00"))
        except ValueError:
            return None
    else:
        return None
    if parsed.tzinfo is None:
        parsed = parsed.replace(tzinfo=timezone.utc)
    return parsed.astimezone(timezone.utc)


def _prior_high(
    context: dict[str, Any],
    timeframe_minutes: int,
    snapshot: dict[str, Any],
    bars: int = 20,
) -> Decimal | None:
    """Highest high of the ``bars`` closed candles before the latest one.

    The history must end on the snapshot's source candle, so the reference
    never mixes two different "latest" candles; anything else is None.
    """
    history = (context.get("feature_history") or {}).get(timeframe_minutes)
    if not isinstance(history, (list, tuple)) or len(history) < bars + 1:
        return None
    latest = history[-1]
    if not isinstance(latest, dict):
        return None
    # Compare instants, not text: PostgreSQL returns candle times in the
    # session time zone (+02:00 on the VPS) while the snapshot records UTC.
    latest_open = _utc_instant(latest.get("open_time"))
    if latest_open is None or latest_open != _utc_instant(
        snapshot.get("source_candle_open_time")
    ):
        return None
    highs = [_optional_decimal(row.get("high")) for row in history[-(bars + 1):-1]]
    if any(value is None or not value.is_finite() for value in highs):
        return None
    return max(value for value in highs if value is not None)


def build_structure_20_atr_entry_risk_plan(
    *,
    timeframe_minutes: int,
    reference: str,
    buffer_atr_multiple: Decimal,
    min_distance_atr: Decimal,
    max_distance_atr: Decimal,
    take_profit_rr: Decimal | None,
    cap_distance_atr: Decimal | None = None,
) -> EntryRiskPlan:
    """Research-only structure stop, on a closed 20-bar range.

    ``high_20``/``low_20`` read the Quant snapshot's range (which includes
    the latest closed candle). ``prior_high_20`` / ``prior_high_10`` are the
    highest high of the 20 / 10 closed candles before the latest one, from
    the replay's feature history (the breakout level). Missing references,
    invalid long stops or out-of-range ATR distances reject the entry.
    With ``cap_distance_atr`` a structure stop farther away than that is
    raised to entry - cap x ATR (the tighter of the two) before the range
    check; a stop closer than ``min_distance_atr`` still rejects.
    """
    if reference not in {"high_20", "low_20", *_PRIOR_HIGH_REFERENCES}:
        raise ValueError("invalid structure reference")
    if timeframe_minutes <= 0 or buffer_atr_multiple < ZERO:
        raise ValueError("invalid structure parameters")
    if min_distance_atr <= ZERO or max_distance_atr < min_distance_atr:
        raise ValueError("invalid structure ATR range")
    if cap_distance_atr is not None and not (
        min_distance_atr <= cap_distance_atr <= max_distance_atr
    ):
        raise ValueError("invalid structure ATR cap")

    def plan(context: dict[str, Any]) -> dict[str, Any]:
        price = _optional_decimal(context.get("price"))
        snapshot = _market_structure_snapshot(context, timeframe_minutes)
        atr = _optional_decimal(snapshot.get("atr_14"))
        if reference in _PRIOR_HIGH_REFERENCES:
            boundary = _prior_high(
                context,
                timeframe_minutes,
                snapshot,
                _PRIOR_HIGH_REFERENCES[reference],
            )
        else:
            boundary = _optional_decimal(
                snapshot.get(
                    "resistance_20" if reference == "high_20" else "support_20"
                )
            )
        if (
            price is None or atr is None or boundary is None
            or not price.is_finite() or not atr.is_finite() or not boundary.is_finite()
            or price <= ZERO or atr <= ZERO or boundary <= ZERO
        ):
            return {"approved": False, "reason": "missing_structure_atr_reference"}
        stop = boundary - buffer_atr_multiple * atr
        capped = False
        if cap_distance_atr is not None and price - stop > cap_distance_atr * atr:
            stop = price - cap_distance_atr * atr
            capped = True
        risk = price - stop
        if stop <= ZERO or risk <= ZERO or risk >= price:
            return {"approved": False, "reason": "invalid_long_structure_stop"}
        distance = risk / atr
        if not min_distance_atr <= distance <= max_distance_atr:
            return {"approved": False, "reason": "structure_stop_outside_atr_bounds"}
        return {
            "approved": True,
            "reason": "approved_research_structure_20_atr_stop",
            "stop_loss_price_usd": stop,
            "stop_loss_pct": risk / price,
            "take_profit_price_usd": (
                price + risk * take_profit_rr if take_profit_rr is not None else None
            ),
            "take_profit_rr": take_profit_rr,
            "reward_risk": take_profit_rr,
            "atr_14": atr,
            "atr_timeframe_minutes": timeframe_minutes,
            "structure_reference": reference,
            "structure_reference_price_usd": boundary,
            "structure_stop_distance_atr": distance,
            **(
                {"structure_stop_capped": capped}
                if cap_distance_atr is not None else {}
            ),
        }

    return plan


def build_research_entry_risk_plan(
    spec: dict[str, Any] | None,
) -> EntryRiskPlan | None:
    """EntryRiskPlan for a normalized genome ``research_entry_risk`` spec."""
    if spec is None:
        return None
    normalized = normalize_research_entry_risk(spec)
    take_profit_rr = normalized["take_profit_rr"]
    if normalized["policy_version"] == "structure-20-atr-research-v1":
        return build_structure_20_atr_entry_risk_plan(
            timeframe_minutes=int(normalized["atr_timeframe_minutes"]),
            reference=str(normalized["reference"]),
            buffer_atr_multiple=Decimal(normalized["buffer_atr_multiple"]),
            min_distance_atr=Decimal(normalized["min_distance_atr"]),
            max_distance_atr=Decimal(normalized["max_distance_atr"]),
            take_profit_rr=(
                None if take_profit_rr is None else Decimal(take_profit_rr)
            ),
            cap_distance_atr=(
                None if normalized.get("cap_distance_atr") is None
                else Decimal(normalized["cap_distance_atr"])
            ),
        )
    return build_atr_entry_risk_plan(
        timeframe_minutes=int(normalized["atr_timeframe_minutes"]),
        atr_multiple=Decimal(normalized["atr_multiple"]),
        take_profit_rr=(
            None if take_profit_rr is None else Decimal(take_profit_rr)
        ),
    )


def build_support_invalidation_risk_plan(
    *,
    timeframes: tuple[int, ...],
    min_support_strength: Decimal = Decimal("70"),
    buffer_atr_multiple: Decimal = Decimal("0.25"),
    take_profit_rr: Decimal = Decimal("2"),
) -> EntryRiskPlan:
    if not timeframes:
        raise ValueError("Support invalidation plan requires timeframes")
    if not ZERO <= min_support_strength <= ONE_HUNDRED:
        raise ValueError(
            "min_support_strength must be between 0 and 100"
        )
    if buffer_atr_multiple < ZERO:
        raise ValueError("buffer_atr_multiple cannot be negative")
    if take_profit_rr <= ZERO:
        raise ValueError("take_profit_rr must be positive")

    def plan(context: dict[str, Any]) -> dict[str, Any]:
        entry_price = _optional_decimal(context.get("price"))
        if entry_price is None or entry_price <= ZERO:
            return {"approved": False, "reason": "invalid_entry_price"}

        candidates: list[
            tuple[Decimal, int, Decimal, Decimal, Decimal]
        ] = []
        for interval in timeframes:
            snapshot = _market_structure_snapshot(
                context,
                interval,
            )
            support = _optional_decimal(
                snapshot.get("nearest_support")
            )
            strength = _optional_decimal(
                snapshot.get("nearest_support_strength")
            )
            atr = _optional_decimal(snapshot.get("atr_14"))
            if (
                support is None
                or strength is None
                or support <= ZERO
                or support >= entry_price
                or strength < min_support_strength
            ):
                continue
            if buffer_atr_multiple > ZERO and (
                atr is None or atr <= ZERO
            ):
                continue
            candidates.append(
                (
                    entry_price - support,
                    interval,
                    support,
                    strength,
                    atr or ZERO,
                )
            )

        if not candidates:
            return {
                "approved": False,
                "reason": "no_support_invalidation_reference",
            }

        _, interval, support, strength, atr = min(
            candidates,
            key=lambda item: item[0],
        )
        buffer_usd = atr * buffer_atr_multiple
        stop_loss_price = support - buffer_usd
        risk = entry_price - stop_loss_price
        if stop_loss_price <= ZERO or risk <= ZERO:
            return {
                "approved": False,
                "reason": "invalid_support_invalidation_stop",
            }

        take_profit_price = (
            entry_price + risk * take_profit_rr
        )
        return {
            "approved": True,
            "reason": "approved_support_invalidation_risk_plan",
            "stop_loss_price_usd": stop_loss_price,
            "take_profit_price_usd": take_profit_price,
            "stop_loss_pct": risk / entry_price,
            "take_profit_rr": take_profit_rr,
            "reward_risk": take_profit_rr,
            "support_price_usd": support,
            "support_strength": strength,
            "support_timeframe_minutes": interval,
            "buffer_atr_14": atr,
            "buffer_atr_multiple": buffer_atr_multiple,
            "buffer_usd": buffer_usd,
        }

    return plan


def build_market_structure_shift_risk_plan(
    *,
    timeframe_minutes: int,
    buffer_atr_multiple: Decimal = Decimal("0.25"),
    take_profit_rr: Decimal = Decimal("2"),
) -> EntryRiskPlan:
    if timeframe_minutes <= 0:
        raise ValueError("timeframe_minutes must be positive")
    if buffer_atr_multiple < ZERO:
        raise ValueError("buffer_atr_multiple cannot be negative")
    if take_profit_rr <= ZERO:
        raise ValueError("take_profit_rr must be positive")

    def plan(context: dict[str, Any]) -> dict[str, Any]:
        entry_price = _optional_decimal(context.get("price"))
        if entry_price is None or entry_price <= ZERO:
            return {"approved": False, "reason": "invalid_entry_price"}

        snapshot = _market_structure_snapshot(
            context,
            timeframe_minutes,
        )
        if snapshot.get("market_structure_shift_bullish") is not True:
            return {
                "approved": False,
                "reason": "missing_bullish_market_structure_shift",
            }
        higher_low = _optional_decimal(
            snapshot.get("market_structure_shift_higher_low")
        )
        atr = _optional_decimal(snapshot.get("atr_14"))
        if (
            higher_low is None
            or higher_low <= ZERO
            or higher_low >= entry_price
        ):
            return {
                "approved": False,
                "reason": "invalid_market_structure_shift_higher_low",
            }
        if buffer_atr_multiple > ZERO and (
            atr is None or atr <= ZERO
        ):
            return {
                "approved": False,
                "reason": "missing_atr_for_market_structure_shift_buffer",
            }

        buffer_usd = (atr or ZERO) * buffer_atr_multiple
        stop_loss_price = higher_low - buffer_usd
        risk = entry_price - stop_loss_price
        if stop_loss_price <= ZERO or risk <= ZERO:
            return {
                "approved": False,
                "reason": "invalid_market_structure_shift_stop",
            }

        take_profit_price = entry_price + risk * take_profit_rr
        return {
            "approved": True,
            "reason": "approved_market_structure_shift_risk_plan",
            "stop_loss_price_usd": stop_loss_price,
            "take_profit_price_usd": take_profit_price,
            "stop_loss_pct": risk / entry_price,
            "take_profit_rr": take_profit_rr,
            "reward_risk": take_profit_rr,
            "market_structure_shift_higher_low": higher_low,
            "market_structure_shift_break_level": (
                snapshot.get("market_structure_shift_break_level")
            ),
            "market_structure_shift_timeframe_minutes": (
                timeframe_minutes
            ),
            "buffer_atr_14": atr,
            "buffer_atr_multiple": buffer_atr_multiple,
            "buffer_usd": buffer_usd,
        }

    return plan


def build_higher_low_risk_plan(
    *,
    timeframes: tuple[int, ...],
    buffer_atr_multiple: Decimal = Decimal("0.25"),
    take_profit_rr: Decimal = Decimal("2"),
) -> EntryRiskPlan:
    if not timeframes:
        raise ValueError("Higher-low risk plan requires timeframes")
    if buffer_atr_multiple < ZERO:
        raise ValueError("buffer_atr_multiple cannot be negative")
    if take_profit_rr <= ZERO:
        raise ValueError("take_profit_rr must be positive")

    def plan(context: dict[str, Any]) -> dict[str, Any]:
        entry_price = _optional_decimal(context.get("price"))
        if entry_price is None or entry_price <= ZERO:
            return {"approved": False, "reason": "invalid_entry_price"}

        candidates: list[
            tuple[Decimal, int, Decimal, Decimal]
        ] = []
        for interval in timeframes:
            snapshot = _market_structure_snapshot(
                context,
                interval,
            )
            if snapshot.get("higher_low") is not True:
                continue
            swing_low = _optional_decimal(
                snapshot.get("swing_low")
            )
            atr = _optional_decimal(snapshot.get("atr_14"))
            if (
                swing_low is None
                or swing_low <= ZERO
                or swing_low >= entry_price
            ):
                continue
            if buffer_atr_multiple > ZERO and (
                atr is None or atr <= ZERO
            ):
                continue
            candidates.append(
                (
                    entry_price - swing_low,
                    interval,
                    swing_low,
                    atr or ZERO,
                )
            )

        if not candidates:
            return {
                "approved": False,
                "reason": "no_confirmed_higher_low_reference",
            }

        _, interval, swing_low, atr = min(
            candidates,
            key=lambda item: item[0],
        )
        buffer_usd = atr * buffer_atr_multiple
        stop_loss_price = swing_low - buffer_usd
        risk = entry_price - stop_loss_price
        if stop_loss_price <= ZERO or risk <= ZERO:
            return {
                "approved": False,
                "reason": "invalid_higher_low_stop",
            }

        take_profit_price = (
            entry_price + risk * take_profit_rr
        )
        return {
            "approved": True,
            "reason": "approved_higher_low_risk_plan",
            "stop_loss_price_usd": stop_loss_price,
            "take_profit_price_usd": take_profit_price,
            "stop_loss_pct": risk / entry_price,
            "take_profit_rr": take_profit_rr,
            "reward_risk": take_profit_rr,
            "higher_low_price_usd": swing_low,
            "higher_low_timeframe_minutes": interval,
            "buffer_atr_14": atr,
            "buffer_atr_multiple": buffer_atr_multiple,
            "buffer_usd": buffer_usd,
        }

    return plan


SUPPORT_ENTRY_CONFIRMATION_MODES = (
    "1m_momentum_positive",
    "5m_momentum_positive",
    "15m_quant_positive",
    "1m_above_vwap",
    "15m_macd_hist_positive",
    "fast_bounce_confirmation",
    "multi_tf_momentum_confirmation",
)


def build_support_entry_confirmation_gate(
    *,
    mode: str,
    base_gate: EntryGate | None,
) -> EntryGate:
    if mode not in SUPPORT_ENTRY_CONFIRMATION_MODES:
        raise ValueError(
            f"Unknown support-entry confirmation mode: {mode}"
        )

    def snapshot(
        context: dict[str, Any],
        interval: int,
    ) -> dict[str, Any]:
        return _market_structure_snapshot(
            context,
            interval,
        )

    def positive(
        item: dict[str, Any],
        field: str,
    ) -> bool:
        value = _optional_decimal(item.get(field))
        return value is not None and value > ZERO

    def above_vwap(
        item: dict[str, Any],
    ) -> bool:
        close = _optional_decimal(
            item.get("close_price")
        )
        vwap = _optional_decimal(
            item.get("vwap_20")
        )
        return (
            close is not None
            and vwap is not None
            and vwap > ZERO
            and close > vwap
        )

    def gate(context: dict[str, Any]) -> bool:
        if (
            base_gate is not None
            and not bool(base_gate(context))
        ):
            return False

        one_minute = snapshot(context, 1)
        five_minute = snapshot(context, 5)
        fifteen_minute = snapshot(context, 15)

        if mode == "1m_momentum_positive":
            return positive(
                one_minute,
                "momentum_10_pct",
            )
        if mode == "5m_momentum_positive":
            return positive(
                five_minute,
                "momentum_10_pct",
            )
        if mode == "15m_quant_positive":
            return positive(
                fifteen_minute,
                "score",
            )
        if mode == "1m_above_vwap":
            return above_vwap(one_minute)
        if mode == "15m_macd_hist_positive":
            return positive(
                fifteen_minute,
                "macd_histogram",
            )
        if mode == "fast_bounce_confirmation":
            return (
                positive(
                    one_minute,
                    "momentum_10_pct",
                )
                and above_vwap(one_minute)
            )

        return (
            positive(
                one_minute,
                "momentum_10_pct",
            )
            and positive(
                five_minute,
                "momentum_10_pct",
            )
        )

    return gate


def support_entry_confirmation_gate_variants(
    *,
    base_gate: EntryGate,
) -> list[tuple[str, EntryGate]]:
    def build(mode: str) -> EntryGate:
        return build_support_entry_confirmation_gate(
            mode=mode,
            base_gate=base_gate,
        )

    return [
        (
            "A_strong_support_baseline",
            base_gate,
        ),
        (
            "B_1m_momentum_positive",
            build("1m_momentum_positive"),
        ),
        (
            "C_5m_momentum_positive",
            build("5m_momentum_positive"),
        ),
        (
            "D_15m_quant_positive",
            build("15m_quant_positive"),
        ),
        (
            "E_1m_above_vwap",
            build("1m_above_vwap"),
        ),
        (
            "F_15m_macd_hist_positive",
            build("15m_macd_hist_positive"),
        ),
        (
            "G_fast_bounce_confirmation",
            build("fast_bounce_confirmation"),
        ),
        (
            "H_multi_tf_momentum_confirmation",
            build("multi_tf_momentum_confirmation"),
        ),
    ]

FIRST_HIT_PROFIT_R = (
    Decimal("0.25"),
    Decimal("0.5"),
    Decimal("0.75"),
    Decimal("1"),
)
FIRST_HIT_ADVERSE_R = (
    Decimal("0.25"),
    Decimal("0.5"),
    Decimal("1"),
)


def _r_label(value: Decimal) -> str:
    normalized = format(
        value.normalize(),
        "f",
    )
    return f"{normalized}R"


def trade_audit_entry_candidates(
    *,
    trade_audit: list[dict[str, Any]],
    symbol: str,
    month: str | None = None,
) -> list[dict[str, Any]]:
    outputs: list[dict[str, Any]] = []

    for trade in trade_audit:
        entry_price = _optional_decimal(
            trade.get("entry_market_price_usd")
        )
        stop_price = _optional_decimal(
            trade.get("stop_loss_price_usd")
        )
        if (
            entry_price is None
            or entry_price <= ZERO
        ):
            continue

        one_r = (
            entry_price - stop_price
            if stop_price is not None
            and ZERO < stop_price < entry_price
            else None
        )
        regime = (
            trade.get("entry_market_regime")
            or {}
        )
        row = {
            "time": str(trade["entry_time"]),
            "price": _number(entry_price),
            "symbol": symbol,
            "regime": str(
                regime.get("regime")
                or "unknown"
            ),
            "source": "actual_entry",
            "net_pnl_usd": trade.get(
                "net_pnl_usd"
            ),
            "exit_reason": trade.get(
                "exit_reason"
            ),
            "one_r_usd": (
                _number(one_r)
                if one_r is not None
                and one_r > ZERO
                else None
            ),
        }
        if month is not None:
            row["month"] = month
        outputs.append(row)

    return outputs


def analyze_candidate_first_hits(
    *,
    candidates: list[dict[str, Any]],
    base_candles: list[dict[str, Any]],
    base_interval_minutes: int,
    initial_risk_pct: Decimal,
    max_hold_minutes: int,
    evaluation_end: datetime | None = None,
    profit_levels: tuple[Decimal, ...] = (
        FIRST_HIT_PROFIT_R
    ),
    adverse_levels: tuple[Decimal, ...] = (
        FIRST_HIT_ADVERSE_R
    ),
) -> list[dict[str, Any]]:
    if base_interval_minutes <= 0:
        raise ValueError(
            "base_interval_minutes must be positive"
        )
    if initial_risk_pct <= ZERO:
        raise ValueError(
            "initial_risk_pct must be positive"
        )
    if max_hold_minutes <= 0:
        raise ValueError(
            "max_hold_minutes must be positive"
        )
    if (
        not profit_levels
        or not adverse_levels
        or any(level <= ZERO for level in profit_levels)
        or any(level <= ZERO for level in adverse_levels)
    ):
        raise ValueError(
            "First-hit R levels must be positive"
        )

    ordered = sorted(
        base_candles,
        key=lambda item: _time(item["open_time"]),
    )
    close_times = [
        _time(item["open_time"])
        + timedelta(minutes=base_interval_minutes)
        for item in ordered
    ]
    end_limit = (
        _time(evaluation_end)
        if evaluation_end is not None
        else None
    )
    outputs: list[dict[str, Any]] = []

    for candidate in candidates:
        entry_time = _time(candidate["time"])
        entry_price = _d(candidate["price"])
        if entry_price <= ZERO:
            continue

        candidate_one_r = _optional_decimal(
            candidate.get("one_r_usd")
        )
        one_r = (
            candidate_one_r
            if candidate_one_r is not None
            and candidate_one_r > ZERO
            else entry_price * initial_risk_pct
        )
        horizon_end = entry_time + timedelta(
            minutes=max_hold_minutes
        )
        if (
            end_limit is not None
            and horizon_end > end_limit
        ):
            horizon_end = end_limit

        start = bisect_right(
            close_times,
            entry_time,
        )
        end = bisect_right(
            close_times,
            horizon_end,
        )
        profit_hits: dict[
            Decimal,
            datetime | None,
        ] = {
            level: None
            for level in profit_levels
        }
        adverse_hits: dict[
            Decimal,
            datetime | None,
        ] = {
            level: None
            for level in adverse_levels
        }

        for candle_index in range(start, end):
            candle = ordered[candle_index]
            candle_time = close_times[candle_index]
            high = _d(candle.get("high"))
            low = _d(candle.get("low"))

            for level in profit_levels:
                if profit_hits[level] is not None:
                    continue
                threshold = (
                    entry_price + one_r * level
                )
                if high >= threshold:
                    profit_hits[level] = candle_time

            for level in adverse_levels:
                if adverse_hits[level] is not None:
                    continue
                threshold = (
                    entry_price - one_r * level
                )
                if low <= threshold:
                    adverse_hits[level] = candle_time

        full_stop_time = adverse_hits.get(
            Decimal("1")
        )
        full_profit_time = profit_hits.get(
            Decimal("1")
        )

        profit_races: dict[str, str] = {}
        for level in profit_levels:
            label = _r_label(level)
            profit_time = profit_hits[level]
            if profit_time is None:
                outcome = (
                    "stop_first"
                    if full_stop_time is not None
                    else "neither"
                )
            elif full_stop_time is None:
                outcome = "profit_first"
            elif profit_time < full_stop_time:
                outcome = "profit_first"
            elif profit_time == full_stop_time:
                outcome = (
                    "stop_first_same_candle"
                )
            else:
                outcome = "stop_first"
            profit_races[label] = outcome

        adverse_races: dict[str, str] = {}
        for level in adverse_levels:
            label = _r_label(level)
            adverse_time = adverse_hits[level]
            if adverse_time is None:
                outcome = (
                    "profit_first"
                    if full_profit_time is not None
                    else "neither"
                )
            elif full_profit_time is None:
                outcome = "adverse_first"
            elif adverse_time < full_profit_time:
                outcome = "adverse_first"
            elif adverse_time == full_profit_time:
                outcome = (
                    "adverse_first_same_candle"
                )
            else:
                outcome = "profit_first"
            adverse_races[label] = outcome

        outputs.append(
            {
                **candidate,
                "one_r_usd": _number(one_r),
                "max_hold_minutes": max_hold_minutes,
                "analysis_end": (
                    horizon_end.isoformat()
                ),
                "horizon_truncated": (
                    horizon_end
                    < entry_time
                    + timedelta(
                        minutes=max_hold_minutes
                    )
                ),
                "profit_hit_minutes": {
                    _r_label(level): (
                        int(
                            (
                                hit_time
                                - entry_time
                            ).total_seconds()
                            // 60
                        )
                        if hit_time is not None
                        else None
                    )
                    for level, hit_time
                    in profit_hits.items()
                },
                "adverse_hit_minutes": {
                    _r_label(level): (
                        int(
                            (
                                hit_time
                                - entry_time
                            ).total_seconds()
                            // 60
                        )
                        if hit_time is not None
                        else None
                    )
                    for level, hit_time
                    in adverse_hits.items()
                },
                "profit_before_full_stop": (
                    profit_races
                ),
                "adverse_before_full_profit": (
                    adverse_races
                ),
                "same_candle_policy": (
                    "adverse_first_conservative"
                ),
            }
        )

    return outputs


def summarize_candidate_first_hits(
    samples: list[dict[str, Any]],
) -> list[dict[str, Any]]:
    grouped: dict[
        tuple[str, str],
        list[dict[str, Any]],
    ] = {}
    for sample in samples:
        key = (
            str(sample.get("symbol") or "unknown"),
            str(sample.get("regime") or "unknown"),
        )
        grouped.setdefault(key, []).append(sample)

    outputs: list[dict[str, Any]] = []
    for (symbol, regime), items in sorted(
        grouped.items()
    ):
        profit_summary: dict[str, Any] = {}
        for level in FIRST_HIT_PROFIT_R:
            label = _r_label(level)
            counts = {
                "profit_first": 0,
                "stop_first": 0,
                "stop_first_same_candle": 0,
                "neither": 0,
            }
            touched = 0
            for item in items:
                if (
                    (
                        item.get("profit_hit_minutes")
                        or {}
                    ).get(label)
                    is not None
                ):
                    touched += 1
                outcome = (
                    item.get(
                        "profit_before_full_stop"
                    )
                    or {}
                ).get(label, "neither")
                counts[outcome] = (
                    counts.get(outcome, 0) + 1
                )
            profit_summary[label] = {
                **counts,
                "profit_touched": touched,
                "profit_first_rate_pct": _number(
                    Decimal(
                        counts["profit_first"]
                    )
                    / Decimal(len(items))
                    * ONE_HUNDRED
                    if items
                    else ZERO
                ),
            }

        adverse_summary: dict[str, Any] = {}
        for level in FIRST_HIT_ADVERSE_R:
            label = _r_label(level)
            counts = {
                "adverse_first": 0,
                "profit_first": 0,
                "adverse_first_same_candle": 0,
                "neither": 0,
            }
            touched = 0
            for item in items:
                if (
                    (
                        item.get("adverse_hit_minutes")
                        or {}
                    ).get(label)
                    is not None
                ):
                    touched += 1
                outcome = (
                    item.get(
                        "adverse_before_full_profit"
                    )
                    or {}
                ).get(label, "neither")
                counts[outcome] = (
                    counts.get(outcome, 0) + 1
                )
            adverse_summary[label] = {
                **counts,
                "adverse_touched": touched,
            }

        outputs.append(
            {
                "symbol": symbol,
                "regime": regime,
                "candidates": len(items),
                "truncated_horizons": sum(
                    1
                    for item in items
                    if item.get(
                        "horizon_truncated"
                    )
                ),
                "profit_before_full_stop": (
                    profit_summary
                ),
                "adverse_before_full_profit": (
                    adverse_summary
                ),
            }
        )

    return outputs


REWARD_RISK_BUCKETS = (
    "lt_0_5",
    "0_5_to_1",
    "1_to_1_5",
    "1_5_to_2",
    "2_to_3",
    "gte_3",
)


def reward_risk_bucket(
    value: Decimal,
) -> str:
    if value < Decimal("0.5"):
        return "lt_0_5"
    if value < Decimal("1"):
        return "0_5_to_1"
    if value < Decimal("1.5"):
        return "1_to_1_5"
    if value < Decimal("2"):
        return "1_5_to_2"
    if value < Decimal("3"):
        return "2_to_3"
    return "gte_3"


def collect_entry_reward_risk_candidates(
    *,
    prepared: PreparedMultitimeframeBacktest,
    genome: dict[str, Any],
    entry_gate: EntryGate,
    risk_plan: EntryRiskPlan,
    mode: BacktestMode = BacktestMode.FAITHFUL,
) -> list[dict[str, Any]]:
    entry_threshold = _d(
        genome.get("entry_threshold"),
        "0.35",
    )
    history: list[dict[str, Any]] = []
    samples: list[dict[str, Any]] = []

    for current, now, snapshots in (
        prepared.evaluation_points
    ):
        quant_score = weighted_timeframe_score(
            snapshots=snapshots,
            genome=genome,
        )
        score = (
            quant_score
            if mode == BacktestMode.RESEARCH
            else quant_only_strategy_score(
                quant_score=quant_score,
                genome=genome,
            )
        )
        price = _d(current.get("close"))
        timeframe_scores = {
            str(interval): float(
                snapshot.get("score") or 0
            )
            for interval, snapshot
            in snapshots.items()
        }
        context = {
            "now": now,
            "price": price,
            "strategy_score": score,
            "quant_score": quant_score,
            "timeframe_scores": timeframe_scores,
            "snapshots": dict(snapshots),
            "entry_threshold": entry_threshold,
            "evaluation_interval_minutes": (
                prepared.evaluation_interval_minutes
            ),
            "history": tuple(history[-8:]),
        }
        history.append(
            {
                "now": now,
                "price": price,
                "strategy_score": score,
                "quant_score": quant_score,
                "timeframe_scores": timeframe_scores,
            }
        )

        if score < entry_threshold:
            continue
        if not bool(entry_gate(context)):
            continue

        result = risk_plan(context) or {}
        raw_rr = result.get("reward_risk")
        reward_risk = (
            _optional_decimal(raw_rr)
            if raw_rr is not None
            else None
        )
        regime = classify_point_in_time_regime(
            snapshots
        )
        samples.append(
            {
                "time": now.isoformat(),
                "price": _number(price),
                "strategy_score": _number(score),
                "quant_score": _number(quant_score),
                "approved": bool(
                    result.get("approved")
                ),
                "reason": str(
                    result.get("reason")
                    or "unknown"
                ),
                "reward_risk": (
                    _number(reward_risk)
                    if reward_risk is not None
                    else None
                ),
                "reward_risk_bucket": (
                    reward_risk_bucket(reward_risk)
                    if reward_risk is not None
                    else "unavailable"
                ),
                "regime": regime.get(
                    "regime",
                    "unknown",
                ),
            }
        )

    return samples


def summarize_entry_reward_risk_candidates(
    samples: list[dict[str, Any]],
) -> list[dict[str, Any]]:
    grouped: dict[
        tuple[str, str],
        list[dict[str, Any]],
    ] = {}
    for sample in samples:
        key = (
            str(sample.get("symbol") or "unknown"),
            str(sample.get("regime") or "unknown"),
        )
        grouped.setdefault(key, []).append(sample)

    outputs: list[dict[str, Any]] = []
    for (symbol, regime), items in sorted(
        grouped.items()
    ):
        buckets = {
            name: 0
            for name in (
                *REWARD_RISK_BUCKETS,
                "unavailable",
            )
        }
        reasons: dict[str, int] = {}
        rr_values: list[Decimal] = []

        for item in items:
            bucket = str(
                item.get("reward_risk_bucket")
                or "unavailable"
            )
            buckets[bucket] = (
                buckets.get(bucket, 0) + 1
            )
            reason = str(
                item.get("reason") or "unknown"
            )
            reasons[reason] = (
                reasons.get(reason, 0) + 1
            )
            if item.get("reward_risk") is not None:
                rr_values.append(
                    _d(item["reward_risk"])
                )

        outputs.append(
            {
                "symbol": symbol,
                "regime": regime,
                "candidates": len(items),
                "with_reward_risk": len(rr_values),
                "mean_reward_risk": (
                    _number(_mean(rr_values))
                    if rr_values
                    else None
                ),
                "median_reward_risk": (
                    _number(_median(rr_values))
                    if rr_values
                    else None
                ),
                "buckets": buckets,
                "reasons": dict(
                    sorted(reasons.items())
                ),
            }
        )

    return outputs


FROZEN_ROOM_OOS_DISTANCE_PCT = Decimal("0.05")


def summarize_frozen_room_oos(
    rows: list[dict[str, Any]],
) -> dict[str, Any]:
    by_variant = summarize_market_structure_experiments(
        rows
    )
    indexed = {
        str(row["variant"]): row
        for row in by_variant
    }
    baseline = indexed.get("BASELINE")
    frozen = indexed.get("ROOM_0_05pct")

    comparison = None
    if baseline is not None and frozen is not None:
        comparison = {
            "mean_return_delta_pct": _number(
                _d(frozen["mean_return_pct"])
                - _d(baseline["mean_return_pct"])
            ),
            "mean_drawdown_delta_pct": _number(
                _d(frozen["mean_drawdown_pct"])
                - _d(baseline["mean_drawdown_pct"])
            ),
            "trade_count_delta": (
                int(frozen["total_trades"])
                - int(baseline["total_trades"])
            ),
            "win_rate_delta_pct": _number(
                _d(frozen["win_rate_pct"])
                - _d(baseline["win_rate_pct"])
            ),
            "positive_window_delta": (
                int(frozen["positive_windows"])
                - int(baseline["positive_windows"])
            ),
        }

    return {
        "frozen_rule": {
            "name": "ROOM_0_05pct",
            "closest_local_resistance_timeframes": [
                5,
                15,
            ],
            "minimum_distance_pct": _number(
                FROZEN_ROOM_OOS_DISTANCE_PCT
            ),
        },
        "variants": by_variant,
        "comparison": comparison,
        "interpretation_note": (
            "This helper summarizes a frozen out-of-sample "
            "comparison only. It must not be used to tune "
            "the 0.05% threshold on the validation windows."
        ),
    }


def summarize_market_structure_experiments(
    rows: list[dict[str, Any]],
) -> list[dict[str, Any]]:
    grouped: dict[
        str,
        list[dict[str, Any]],
    ] = {}
    for row in rows:
        grouped.setdefault(
            str(row["variant"]),
            [],
        ).append(row)

    summary: list[dict[str, Any]] = []
    for variant, items in grouped.items():
        returns = [
            _d(item.get("return_pct"))
            for item in items
        ]
        drawdowns = [
            _d(item.get("max_drawdown_pct"))
            for item in items
        ]
        total_trades = sum(
            int(item.get("trade_count") or 0)
            for item in items
        )
        total_wins = sum(
            int(item.get("wins") or 0)
            for item in items
        )
        total_losses = sum(
            int(item.get("losses") or 0)
            for item in items
        )
        total_net_pnl = sum(
            (
                _d(item.get("net_trade_pnl_usd"))
                for item in items
            ),
            ZERO,
        )

        summary.append(
            {
                "variant": variant,
                "windows": len(items),
                "positive_windows": sum(
                    1
                    for value in returns
                    if value > ZERO
                ),
                "mean_return_pct": _number(
                    _mean(returns)
                ),
                "median_return_pct": _number(
                    _median(returns)
                ),
                "worst_return_pct": _number(
                    min(returns)
                    if returns
                    else ZERO
                ),
                "mean_drawdown_pct": _number(
                    _mean(drawdowns)
                ),
                "total_trades": total_trades,
                "wins": total_wins,
                "losses": total_losses,
                "win_rate_pct": _number(
                    (
                        Decimal(total_wins)
                        / Decimal(total_trades)
                        * ONE_HUNDRED
                    )
                    if total_trades
                    else ZERO
                ),
                "total_net_trade_pnl_usd": (
                    _number(total_net_pnl)
                ),
                "mean_net_pnl_per_trade_usd": (
                    _number(
                        total_net_pnl
                        / Decimal(total_trades)
                    )
                    if total_trades
                    else _number(ZERO)
                ),
                "entry_gate_rejections": sum(
                    int(
                        item.get(
                            "entry_gate_rejections"
                        )
                        or 0
                    )
                    for item in items
                ),
            }
        )

    order = {
        name: index
        for index, name in enumerate(
            (
                "A_runup_baseline",
                "B_strong_support_near",
                "C_no_near_strong_resistance",
                "D_support_stronger_than_resistance",
                "E_support_confirmed_15m_60m",
                "F_structure_confluence",
                "A_strong_support_baseline",
                "B_1m_momentum_positive",
                "C_5m_momentum_positive",
                "D_15m_quant_positive",
                "E_1m_above_vwap",
                "F_15m_macd_hist_positive",
                "G_fast_bounce_confirmation",
                "H_multi_tf_momentum_confirmation",
            )
        )
    }
    return sorted(
        summary,
        key=lambda item: order.get(
            str(item["variant"]),
            999,
        ),
    )


ENTRY_PROFILE_METRICS = (
    "quant_score",
    "rsi_14",
    "macd_pct",
    "macd_histogram_atr",
    "atr_pct",
    "momentum_10_pct",
    "vwap_distance_pct",
    "volatility_20_pct",
    "support_distance_pct",
    "resistance_distance_pct",
    "range_position_pct",
    "nearest_support_strength",
    "nearest_support_distance_pct",
    "nearest_resistance_strength",
    "nearest_resistance_distance_pct",
)


def _entry_snapshot_features(
    snapshot: dict[str, Any],
) -> dict[str, Decimal]:
    close = _d(snapshot.get("close_price"))
    atr = _d(snapshot.get("atr_14"))
    vwap = _d(snapshot.get("vwap_20"))
    support = _d(snapshot.get("support_20"))
    resistance = _d(snapshot.get("resistance_20"))
    macd = _d(snapshot.get("macd"))
    macd_histogram = _d(
        snapshot.get("macd_histogram")
    )

    macd_pct = (
        macd / close * ONE_HUNDRED
        if close > ZERO
        else ZERO
    )
    macd_histogram_atr = (
        macd_histogram / atr
        if atr > ZERO
        else ZERO
    )
    atr_pct = (
        atr / close * ONE_HUNDRED
        if close > ZERO
        else ZERO
    )
    vwap_distance_pct = (
        (close / vwap - Decimal("1"))
        * ONE_HUNDRED
        if vwap > ZERO
        else ZERO
    )
    support_distance_pct = (
        (close - support) / close
        * ONE_HUNDRED
        if close > ZERO
        else ZERO
    )
    resistance_distance_pct = (
        (resistance - close) / close
        * ONE_HUNDRED
        if close > ZERO
        else ZERO
    )
    price_range = resistance - support
    range_position_pct = (
        (close - support)
        / price_range
        * ONE_HUNDRED
        if price_range > ZERO
        else Decimal("50")
    )

    return {
        "quant_score": _d(snapshot.get("score")),
        "rsi_14": _d(snapshot.get("rsi_14")),
        "macd_pct": macd_pct,
        "macd_histogram_atr": (
            macd_histogram_atr
        ),
        "atr_pct": atr_pct,
        "momentum_10_pct": _d(
            snapshot.get("momentum_10_pct")
        ),
        "vwap_distance_pct": vwap_distance_pct,
        "volatility_20_pct": _d(
            snapshot.get("volatility_20_pct")
        ),
        "support_distance_pct": (
            support_distance_pct
        ),
        "resistance_distance_pct": (
            resistance_distance_pct
        ),
        "range_position_pct": range_position_pct,
        "nearest_support_strength": _d(
            snapshot.get("nearest_support_strength")
        ),
        "nearest_support_distance_pct": _d(
            snapshot.get("nearest_support_distance_pct")
        ),
        "nearest_resistance_strength": _d(
            snapshot.get("nearest_resistance_strength")
        ),
        "nearest_resistance_distance_pct": _d(
            snapshot.get("nearest_resistance_distance_pct")
        ),
    }


ENTRY_STRUCTURE_REPORT_TIMEFRAMES = (
    1,
    5,
    15,
    60,
    240,
    1440,
)


def _structure_number_or_none(
    value: Any,
) -> str | None:
    parsed = _optional_decimal(value)
    return (
        _number(parsed)
        if parsed is not None
        else None
    )


def _serialize_structure_levels(
    raw_levels: Any,
) -> list[dict[str, Any]]:
    if not isinstance(raw_levels, list):
        return []

    rows: list[dict[str, Any]] = []
    for level in raw_levels:
        if not isinstance(level, dict):
            continue
        rows.append(
            {
                "price": _structure_number_or_none(
                    level.get("price")
                ),
                "zone_low": _structure_number_or_none(
                    level.get("zone_low")
                ),
                "zone_high": _structure_number_or_none(
                    level.get("zone_high")
                ),
                "strength": _structure_number_or_none(
                    level.get("strength")
                ),
                "strength_label": level.get(
                    "strength_label"
                ),
                "distance_pct": (
                    _structure_number_or_none(
                        level.get("distance_pct")
                    )
                ),
                "touches": int(
                    level.get("touches") or 0
                ),
                "role_reversal": bool(
                    level.get("role_reversal")
                ),
                "last_touch_open_time": level.get(
                    "last_touch_open_time"
                ),
                "source": level.get("source"),
            }
        )
    return rows


def collect_entry_structure_snapshots(
    *,
    prepared: PreparedMultitimeframeBacktest,
    trade_audit: list[dict[str, Any]],
    report_timeframes: tuple[int, ...] = (
        ENTRY_STRUCTURE_REPORT_TIMEFRAMES
    ),
    support_gate_timeframes: tuple[int, ...] = (
        15,
        60,
    ),
    support_min_strength: Decimal = Decimal(
        "70"
    ),
    support_max_distance_pct: Decimal = Decimal(
        "1"
    ),
) -> list[dict[str, Any]]:
    snapshots_by_time = {
        now: snapshots
        for _, now, snapshots in (
            prepared.evaluation_points
        )
    }
    rows: list[dict[str, Any]] = []

    for trade in trade_audit:
        entry_time = _time(trade["entry_time"])
        snapshots = snapshots_by_time.get(entry_time)
        if snapshots is None:
            continue

        entry_price = _optional_decimal(
            trade.get("entry_market_price_usd")
        )
        net_pnl = _d(trade.get("net_pnl_usd"))
        qualifying_support_timeframes: list[
            int
        ] = []
        timeframe_rows: dict[str, Any] = {}

        for interval in report_timeframes:
            snapshot = (
                snapshots.get(interval)
                or snapshots.get(str(interval))
            )
            if not isinstance(snapshot, dict):
                continue

            support_price = _optional_decimal(
                snapshot.get("nearest_support")
            )
            support_strength = _optional_decimal(
                snapshot.get(
                    "nearest_support_strength"
                )
            )
            support_distance = _optional_decimal(
                snapshot.get(
                    "nearest_support_distance_pct"
                )
            )
            resistance_price = _optional_decimal(
                snapshot.get(
                    "nearest_resistance"
                )
            )
            resistance_strength = _optional_decimal(
                snapshot.get(
                    "nearest_resistance_strength"
                )
            )
            resistance_distance = _optional_decimal(
                snapshot.get(
                    "nearest_resistance_distance_pct"
                )
            )

            gate_qualified = (
                interval in support_gate_timeframes
                and support_strength is not None
                and support_distance is not None
                and support_strength
                >= support_min_strength
                and support_distance
                <= support_max_distance_pct
            )
            if gate_qualified:
                qualifying_support_timeframes.append(
                    interval
                )

            timeframe_rows[str(interval)] = {
                "close_price_usd": (
                    _structure_number_or_none(
                        snapshot.get("close_price")
                    )
                ),
                "market_structure_version": (
                    snapshot.get(
                        "market_structure_version"
                    )
                ),
                "nearest_support": {
                    "price_usd": (
                        _number(support_price)
                        if support_price is not None
                        else None
                    ),
                    "strength": (
                        _number(support_strength)
                        if support_strength is not None
                        else None
                    ),
                    "distance_pct": (
                        _number(support_distance)
                        if support_distance is not None
                        else None
                    ),
                    "entry_gate_qualified": (
                        gate_qualified
                    ),
                },
                "nearest_resistance": {
                    "price_usd": (
                        _number(resistance_price)
                        if resistance_price is not None
                        else None
                    ),
                    "strength": (
                        _number(resistance_strength)
                        if resistance_strength is not None
                        else None
                    ),
                    "distance_pct": (
                        _number(resistance_distance)
                        if resistance_distance is not None
                        else None
                    ),
                },
                "support_levels": (
                    _serialize_structure_levels(
                        snapshot.get(
                            "support_levels"
                        )
                    )
                ),
                "resistance_levels": (
                    _serialize_structure_levels(
                        snapshot.get(
                            "resistance_levels"
                        )
                    )
                ),
            }

        rows.append(
            {
                "entry_time": entry_time.isoformat(),
                "entry_price_usd": (
                    _number(entry_price)
                    if entry_price is not None
                    else None
                ),
                "outcome": (
                    "winner"
                    if net_pnl > ZERO
                    else "loser"
                ),
                "net_pnl_usd": _number(net_pnl),
                "exit_reason": trade.get(
                    "exit_reason"
                ),
                "support_gate_timeframes": list(
                    support_gate_timeframes
                ),
                "support_gate_min_strength": (
                    _number(support_min_strength)
                ),
                "support_gate_max_distance_pct": (
                    _number(
                        support_max_distance_pct
                    )
                ),
                "qualifying_support_timeframes": (
                    qualifying_support_timeframes
                ),
                "timeframes": timeframe_rows,
            }
        )

    return rows


def collect_entry_indicator_samples(
    *,
    prepared: PreparedMultitimeframeBacktest,
    trade_audit: list[dict[str, Any]],
) -> list[dict[str, Any]]:
    snapshots_by_time = {
        now: snapshots
        for _, now, snapshots in (
            prepared.evaluation_points
        )
    }
    samples: list[dict[str, Any]] = []

    for trade in trade_audit:
        entry_time = _time(trade["entry_time"])
        snapshots = snapshots_by_time.get(entry_time)
        if snapshots is None:
            continue

        net_pnl = _d(trade.get("net_pnl_usd"))
        sample = {
            "entry_time": entry_time.isoformat(),
            "outcome": (
                "winner"
                if net_pnl > ZERO
                else "loser"
            ),
            "net_pnl_usd": _number(net_pnl),
            "timeframes": {},
        }

        for interval, snapshot in sorted(
            snapshots.items()
        ):
            raw_features = _entry_snapshot_features(
                snapshot
            )
            sample["timeframes"][str(interval)] = {
                key: _number(value)
                for key, value
                in raw_features.items()
            }

        samples.append(sample)

    return samples


def _standardized_mean_difference(
    winners: list[Decimal],
    losers: list[Decimal],
) -> Decimal | None:
    if len(winners) < 2 or len(losers) < 2:
        return None

    winner_mean = float(_mean(winners))
    loser_mean = float(_mean(losers))
    winner_values = [float(value) for value in winners]
    loser_values = [float(value) for value in losers]

    winner_variance = sum(
        (value - winner_mean) ** 2
        for value in winner_values
    ) / (len(winner_values) - 1)
    loser_variance = sum(
        (value - loser_mean) ** 2
        for value in loser_values
    ) / (len(loser_values) - 1)

    pooled_numerator = (
        (len(winners) - 1) * winner_variance
        + (len(losers) - 1) * loser_variance
    )
    pooled_denominator = (
        len(winners) + len(losers) - 2
    )
    if pooled_denominator <= 0:
        return None

    pooled_std = sqrt(
        pooled_numerator / pooled_denominator
    )
    if pooled_std <= 0:
        return None

    return Decimal(
        str(
            (winner_mean - loser_mean)
            / pooled_std
        )
    )


def summarize_entry_indicator_samples(
    samples: list[dict[str, Any]],
) -> dict[str, Any]:
    groups: dict[
        str,
        dict[str, list[Decimal]],
    ] = {}

    for sample in samples:
        outcome = str(sample.get("outcome"))
        if outcome not in ("winner", "loser"):
            continue

        for interval, features in (
            sample.get("timeframes") or {}
        ).items():
            for metric in ENTRY_PROFILE_METRICS:
                if metric not in features:
                    continue
                key = f"{interval}m.{metric}"
                group = groups.setdefault(
                    key,
                    {
                        "winner": [],
                        "loser": [],
                    },
                )
                group[outcome].append(
                    _d(features[metric])
                )

    feature_summary: dict[str, Any] = {}
    ranked: list[dict[str, Any]] = []

    for key, group in sorted(groups.items()):
        winners = group["winner"]
        losers = group["loser"]
        winner_mean = _mean(winners)
        loser_mean = _mean(losers)
        winner_median = _median(winners)
        loser_median = _median(losers)
        effect = _standardized_mean_difference(
            winners,
            losers,
        )

        feature_summary[key] = {
            "winner_samples": len(winners),
            "loser_samples": len(losers),
            "winner_mean": _number(winner_mean),
            "loser_mean": _number(loser_mean),
            "winner_median": _number(
                winner_median
            ),
            "loser_median": _number(
                loser_median
            ),
            "mean_difference": _number(
                winner_mean - loser_mean
            ),
            "standardized_mean_difference": (
                _number(effect)
                if effect is not None
                else None
            ),
        }

        if effect is not None:
            ranked.append(
                {
                    "feature": key,
                    "direction": (
                        "winner_higher"
                        if effect > ZERO
                        else "winner_lower"
                    ),
                    "standardized_mean_difference": (
                        _number(effect)
                    ),
                    "absolute_effect": abs(effect),
                    "winner_mean": _number(
                        winner_mean
                    ),
                    "loser_mean": _number(
                        loser_mean
                    ),
                    "winner_samples": len(winners),
                    "loser_samples": len(losers),
                }
            )

    ranked.sort(
        key=lambda item: item["absolute_effect"],
        reverse=True,
    )
    top_separators = []
    for item in ranked[:16]:
        cleaned = dict(item)
        cleaned.pop("absolute_effect", None)
        top_separators.append(cleaned)

    winners = sum(
        1
        for sample in samples
        if sample.get("outcome") == "winner"
    )
    losers = sum(
        1
        for sample in samples
        if sample.get("outcome") == "loser"
    )

    return {
        "trade_count": len(samples),
        "winner_count": winners,
        "loser_count": losers,
        "feature_summary": feature_summary,
        "top_separators": top_separators,
        "interpretation_note": (
            "Exploratory winner/loser separation only. "
            "Do not convert a separator into a trading "
            "rule without an independent validation run."
        ),
    }


def analyze_entry_indicator_profiles(
    *,
    prepared: PreparedMultitimeframeBacktest,
    trade_audit: list[dict[str, Any]],
) -> dict[str, Any]:
    samples = collect_entry_indicator_samples(
        prepared=prepared,
        trade_audit=trade_audit,
    )
    return {
        "samples": samples,
        "summary": summarize_entry_indicator_samples(
            samples
        ),
    }



def evaluate_directional_hypotheses(
    *,
    summary: dict[str, Any],
    hypotheses: dict[str, str],
    min_group_samples: int = 2,
) -> dict[str, Any]:
    if min_group_samples < 1:
        raise ValueError(
            "min_group_samples must be at least 1"
        )

    feature_summary = (
        summary.get("feature_summary") or {}
    )
    rows: list[dict[str, Any]] = []
    evaluated = 0
    replicated = 0

    for feature, expected_direction in hypotheses.items():
        if expected_direction not in (
            "winner_higher",
            "winner_lower",
        ):
            raise ValueError(
                "Expected direction must be "
                "winner_higher or winner_lower"
            )

        stats = feature_summary.get(feature)
        if not stats:
            rows.append(
                {
                    "feature": feature,
                    "expected_direction": (
                        expected_direction
                    ),
                    "status": "missing_feature",
                    "replicated": None,
                }
            )
            continue

        winner_samples = int(
            stats.get("winner_samples") or 0
        )
        loser_samples = int(
            stats.get("loser_samples") or 0
        )
        difference = _d(
            stats.get("mean_difference")
        )

        if (
            winner_samples < min_group_samples
            or loser_samples < min_group_samples
        ):
            rows.append(
                {
                    "feature": feature,
                    "expected_direction": (
                        expected_direction
                    ),
                    "winner_samples": winner_samples,
                    "loser_samples": loser_samples,
                    "mean_difference": _number(
                        difference
                    ),
                    "status": (
                        "insufficient_samples"
                    ),
                    "replicated": None,
                }
            )
            continue

        if difference > ZERO:
            observed_direction = "winner_higher"
        elif difference < ZERO:
            observed_direction = "winner_lower"
        else:
            observed_direction = "flat"

        is_replicated = (
            observed_direction == expected_direction
        )
        evaluated += 1
        replicated += int(is_replicated)

        rows.append(
            {
                "feature": feature,
                "expected_direction": (
                    expected_direction
                ),
                "observed_direction": (
                    observed_direction
                ),
                "winner_samples": winner_samples,
                "loser_samples": loser_samples,
                "winner_mean": stats.get(
                    "winner_mean"
                ),
                "loser_mean": stats.get(
                    "loser_mean"
                ),
                "mean_difference": _number(
                    difference
                ),
                "standardized_mean_difference": (
                    stats.get(
                        "standardized_mean_difference"
                    )
                ),
                "status": "evaluated",
                "replicated": is_replicated,
            }
        )

    return {
        "hypothesis_count": len(hypotheses),
        "evaluated_count": evaluated,
        "replicated_count": replicated,
        "replication_rate_pct": _number(
            (
                Decimal(replicated)
                / Decimal(evaluated)
                * ONE_HUNDRED
            )
            if evaluated
            else ZERO
        ),
        "rows": rows,
        "interpretation_note": (
            "Directional replication is an exploratory "
            "out-of-sample diagnostic. Correlated features "
            "must not be treated as independent statistical "
            "tests or converted directly into trading rules."
        ),
    }
