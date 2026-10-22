from __future__ import annotations

from dataclasses import asdict, dataclass
from datetime import datetime, timedelta, timezone
from decimal import Decimal
from statistics import median
from typing import Any, Iterable

from app.domain.models import BacktestMode
from app.services.backtest import (
    REPLAY_SEMANTICS_LIVE_ALIGNED,
    EntryGate,
    EntryRiskPlan,
    PreparedMultitimeframeBacktest,
    ProgressCallback,
    prepare_multitimeframe_backtest,
    replay_strategy_timeframes,
    run_multitimeframe_backtest,
)
from app.services.historical_structure_cache import (
    apply_historical_structure_cache,
)
from app.services.historical_liquidity import (
    DEFAULT_MAX_VOLUME_PARTICIPATION_PCT,
)
from app.services.selection_bias import (
    build_walk_forward_selection_bias_evidence,
)
ZERO = Decimal("0")
ONE = Decimal("1")
ONE_HUNDRED = Decimal("100")
BPS_DENOMINATOR = Decimal("10000")


WINDOW_ANCHOR_TRAIN = "train"
WINDOW_ANCHOR_TEST_START = "test_start"
WINDOW_ANCHORS = frozenset({WINDOW_ANCHOR_TRAIN, WINDOW_ANCHOR_TEST_START})


@dataclass(frozen=True)
class WalkForwardWindow:
    index: int
    train_start: datetime
    train_end: datetime
    purge_end: datetime
    test_start: datetime
    test_end: datetime
    embargo_end: datetime

    def as_dict(self) -> dict[str, Any]:
        payload = asdict(self)
        return {
            key: (
                value.isoformat()
                if isinstance(value, datetime)
                else value
            )
            for key, value in payload.items()
        }


def _utc(value: datetime) -> datetime:
    if value.tzinfo is None:
        return value.replace(tzinfo=timezone.utc)
    return value.astimezone(timezone.utc)


def _d(value: Any, default: str = "0") -> Decimal:
    try:
        return Decimal(str(value))
    except Exception:
        return Decimal(default)


def _pct(value: Decimal) -> str:
    return str(value.quantize(Decimal("0.00000001")))


def _time(value: Any) -> datetime:
    parsed = datetime.fromisoformat(
        str(value).replace("Z", "+00:00")
    )
    return _utc(parsed)


def _candle_close_time(
    candle: dict[str, Any],
    interval_minutes: int,
) -> datetime:
    return _time(candle["open_time"]) + timedelta(
        minutes=interval_minutes
    )


def build_walk_forward_windows(
    *,
    evaluation_start: datetime,
    evaluation_end: datetime,
    train_days: int,
    test_days: int,
    purge_minutes: int = 0,
    embargo_minutes: int = 0,
    anchor: str = "train",
) -> list[WalkForwardWindow]:
    """Build chronological rolling train/test windows without test overlap.

    ``anchor="train"`` (default): the first train span starts at
    ``evaluation_start``, so test windows begin ``train_days`` later.
    ``anchor="test_start"`` (Research Validation v2 blocks): the first train
    span ends at ``evaluation_start``, so the test windows tile the range
    itself. The train span is reserved and never evaluated (the frozen
    strategy is tested on test windows only); each window's indicator
    warmup is loaded from the real history before its test start.
    """

    start = _utc(evaluation_start)
    end = _utc(evaluation_end)
    if end <= start:
        raise ValueError(
            "evaluation_end must be later than evaluation_start"
        )
    if train_days <= 0:
        raise ValueError("train_days must be positive")
    if test_days <= 0:
        raise ValueError("test_days must be positive")
    if purge_minutes < 0:
        raise ValueError("purge_minutes cannot be negative")
    if embargo_minutes < 0:
        raise ValueError("embargo_minutes cannot be negative")
    if anchor not in WINDOW_ANCHORS:
        raise ValueError(f"unknown walk-forward anchor {anchor!r}")

    train_span = timedelta(days=train_days)
    test_span = timedelta(days=test_days)
    purge_span = timedelta(minutes=purge_minutes)
    embargo_span = timedelta(minutes=embargo_minutes)

    windows: list[WalkForwardWindow] = []
    train_end = start if anchor == "test_start" else start + train_span

    while True:
        train_start = train_end - train_span
        test_start = train_end + purge_span
        test_end = test_start + test_span
        if test_end > end:
            break

        windows.append(
            WalkForwardWindow(
                index=len(windows) + 1,
                train_start=train_start,
                train_end=train_end,
                purge_end=test_start,
                test_start=test_start,
                test_end=test_end,
                embargo_end=min(
                    end,
                    test_end + embargo_span,
                ),
            )
        )

        # Advance chronologically. The previous test may become historical
        # training data later, but the next test begins only after embargo
        # plus a fresh purge gap.
        train_end = test_end + embargo_span

    return windows


def _window_candles(
    *,
    candles: list[dict[str, Any]],
    interval_minutes: int,
    start: datetime,
    end: datetime,
) -> list[dict[str, Any]]:
    start = _utc(start)
    end = _utc(end)
    return [
        candle
        for candle in sorted(
            candles,
            key=lambda item: _time(item["open_time"]),
        )
        if _time(candle["open_time"]) >= start
        and _candle_close_time(
            candle,
            interval_minutes,
        )
        <= end
    ]


def _max_drawdown_pct(
    equity_curve: Iterable[Decimal],
) -> Decimal:
    peak = ZERO
    maximum = ZERO
    for equity in equity_curve:
        if equity > peak:
            peak = equity
        if peak <= ZERO:
            continue
        drawdown = (
            (peak - equity)
            / peak
            * ONE_HUNDRED
        )
        maximum = max(maximum, drawdown)
    return maximum


def buy_and_hold_benchmark(
    *,
    candles: list[dict[str, Any]],
    interval_minutes: int,
    start: datetime,
    end: datetime,
    initial_capital_usd: Decimal,
    fee_bps: Decimal = ZERO,
    slippage_bps: Decimal = ZERO,
) -> dict[str, Any]:
    rows = _window_candles(
        candles=candles,
        interval_minutes=interval_minutes,
        start=start,
        end=end,
    )
    if len(rows) < 2:
        raise ValueError(
            "Buy-and-hold benchmark needs at least two closed candles"
        )

    fee_rate = max(ZERO, fee_bps) / BPS_DENOMINATOR
    slippage_rate = (
        max(ZERO, slippage_bps) / BPS_DENOMINATOR
    )
    entry_market = _d(rows[0]["open"])
    exit_market = _d(rows[-1]["close"])
    if entry_market <= ZERO or exit_market <= ZERO:
        raise ValueError("Benchmark prices must be positive")

    entry_fill = entry_market * (ONE + slippage_rate)
    quantity = initial_capital_usd / (
        entry_fill * (ONE + fee_rate)
    )
    exit_fill = exit_market * (ONE - slippage_rate)
    ending = quantity * exit_fill * (ONE - fee_rate)

    curve = [initial_capital_usd]
    curve.extend(
        quantity * _d(row["close"])
        for row in rows
        if _d(row.get("close")) > ZERO
    )
    curve[-1] = ending

    return {
        "name": "buy_and_hold",
        "interval_minutes": interval_minutes,
        "entry_time": _time(
            rows[0]["open_time"]
        ).isoformat(),
        "exit_time": _candle_close_time(
            rows[-1],
            interval_minutes,
        ).isoformat(),
        "entry_market_price_usd": _pct(entry_market),
        "exit_market_price_usd": _pct(exit_market),
        "ending_net_equity_usd": _pct(ending),
        "return_pct": _pct(
            (
                ending / initial_capital_usd - ONE
            )
            * ONE_HUNDRED
        ),
        "max_drawdown_pct": _pct(
            _max_drawdown_pct(curve)
        ),
        "trade_count": 1,
        "wins": int(ending > initial_capital_usd),
        "losses": int(ending <= initial_capital_usd),
        "trade_pnl_usd": [
            _pct(ending - initial_capital_usd)
        ],
        "fee_bps": _pct(fee_bps),
        "slippage_bps": _pct(slippage_bps),
        "lookahead_free": True,
    }


def sma_trend_benchmark(
    *,
    candles: list[dict[str, Any]],
    interval_minutes: int,
    start: datetime,
    end: datetime,
    initial_capital_usd: Decimal,
    lookback: int = 20,
    fee_bps: Decimal = ZERO,
    slippage_bps: Decimal = ZERO,
) -> dict[str, Any]:
    """Long/flat baseline: prior close vs prior SMA, execute next bar open."""

    if lookback < 2:
        raise ValueError("lookback must be at least 2")

    ordered = sorted(
        candles,
        key=lambda item: _time(item["open_time"]),
    )
    start = _utc(start)
    end = _utc(end)
    fee_rate = max(ZERO, fee_bps) / BPS_DENOMINATOR
    slippage_rate = (
        max(ZERO, slippage_bps) / BPS_DENOMINATOR
    )

    cash = initial_capital_usd
    quantity = ZERO
    entry_equity = ZERO
    trade_count = 0
    wins = 0
    losses = 0
    first_entry_time: datetime | None = None
    trade_pnl_usd: list[Decimal] = []
    equity_curve = [initial_capital_usd]
    previous_closes: list[Decimal] = []
    last_window_close: Decimal | None = None
    last_window_close_time: datetime | None = None

    for row in ordered:
        open_time = _time(row["open_time"])
        close_time = _candle_close_time(
            row,
            interval_minutes,
        )
        close = _d(row.get("close"))
        open_price = _d(row.get("open"))
        if close <= ZERO or open_price <= ZERO:
            continue

        if open_time >= end:
            break

        in_window = (
            open_time >= start
            and close_time <= end
        )
        if in_window and len(previous_closes) >= lookback:
            history = previous_closes[-lookback:]
            sma = sum(history, ZERO) / Decimal(lookback)
            desired_long = history[-1] > sma

            if desired_long and quantity <= ZERO:
                fill = open_price * (ONE + slippage_rate)
                quantity = cash / (
                    fill * (ONE + fee_rate)
                )
                entry_equity = cash
                cash = ZERO
                trade_count += 1
                first_entry_time = (
                    first_entry_time or open_time
                )
            elif not desired_long and quantity > ZERO:
                fill = open_price * (ONE - slippage_rate)
                cash = quantity * fill * (ONE - fee_rate)
                quantity = ZERO
                trade_pnl = cash - entry_equity
                trade_pnl_usd.append(trade_pnl)
                if trade_pnl > ZERO:
                    wins += 1
                else:
                    losses += 1
                entry_equity = ZERO

        if in_window:
            marked = (
                cash
                if quantity <= ZERO
                else quantity * close
            )
            equity_curve.append(marked)
            last_window_close = close
            last_window_close_time = close_time

        previous_closes.append(close)

    if last_window_close is None or last_window_close_time is None:
        raise ValueError(
            "SMA trend benchmark has no closed candles in test window"
        )

    if quantity > ZERO:
        fill = last_window_close * (ONE - slippage_rate)
        cash = quantity * fill * (ONE - fee_rate)
        quantity = ZERO
        trade_pnl = cash - entry_equity
        trade_pnl_usd.append(trade_pnl)
        if trade_pnl > ZERO:
            wins += 1
        else:
            losses += 1
        equity_curve.append(cash)

    ending = cash
    return {
        "name": f"sma_trend_{lookback}",
        "interval_minutes": interval_minutes,
        "lookback": lookback,
        "signal_rule": (
            "previous_close_above_previous_sma"
        ),
        "execution_rule": "next_bar_open",
        "ending_net_equity_usd": _pct(ending),
        "return_pct": _pct(
            (
                ending / initial_capital_usd - ONE
            )
            * ONE_HUNDRED
        ),
        "max_drawdown_pct": _pct(
            _max_drawdown_pct(equity_curve)
        ),
        "trade_count": trade_count,
        "first_entry_time": (
            first_entry_time.isoformat()
            if first_entry_time is not None
            else None
        ),
        "wins": wins,
        "losses": losses,
        "trade_pnl_usd": [
            _pct(value)
            for value in trade_pnl_usd
        ],
        "fee_bps": _pct(fee_bps),
        "slippage_bps": _pct(slippage_bps),
        "lookahead_free": True,
    }


def classify_test_window_regime(
    *,
    candles: list[dict[str, Any]],
    interval_minutes: int,
    start: datetime,
    end: datetime,
    trend_threshold_pct: Decimal = Decimal("10"),
) -> dict[str, Any]:
    """Retrospective label for analysis only; never an entry feature."""

    rows = _window_candles(
        candles=candles,
        interval_minutes=interval_minutes,
        start=start,
        end=end,
    )
    if len(rows) < 2:
        return {
            "trend_regime": "unclassified",
            "window_return_pct": None,
            "realized_bar_volatility_pct": None,
            "retrospective_only": True,
        }

    first = _d(rows[0]["open"])
    last = _d(rows[-1]["close"])
    if first <= ZERO or last <= ZERO:
        raise ValueError("Regime prices must be positive")

    window_return = (
        last / first - ONE
    ) * ONE_HUNDRED
    if window_return >= trend_threshold_pct:
        trend = "bull"
    elif window_return <= -trend_threshold_pct:
        trend = "bear"
    else:
        trend = "range"

    returns: list[Decimal] = []
    previous = _d(rows[0]["close"])
    for row in rows[1:]:
        current = _d(row["close"])
        if previous > ZERO and current > ZERO:
            returns.append(
                (current / previous - ONE)
                * ONE_HUNDRED
            )
        previous = current

    volatility: Decimal | None = None
    if returns:
        mean = sum(returns, ZERO) / Decimal(len(returns))
        variance = (
            sum(
                (value - mean) ** 2
                for value in returns
            )
            / Decimal(len(returns))
        )
        volatility = variance.sqrt()

    return {
        "trend_regime": trend,
        "window_return_pct": _pct(window_return),
        "realized_bar_volatility_pct": (
            _pct(volatility)
            if volatility is not None
            else None
        ),
        "regime_interval_minutes": interval_minutes,
        "retrospective_only": True,
    }


def evaluate_walk_forward_window(
    *,
    window: WalkForwardWindow,
    candle_sets: dict[int, list[dict[str, Any]]],
    genome: dict[str, Any],
    symbol: str,
    base_interval_minutes: int,
    initial_capital_usd: Decimal,
    fee_bps: Decimal,
    slippage_bps: Decimal,
    mode: BacktestMode,
    evaluation_interval_minutes: int = 15,
    history_candles: int = 120,
    min_candles: int = 40,
    benchmark_interval_minutes: int = 240,
    benchmark_sma_lookback: int = 20,
    prepared: PreparedMultitimeframeBacktest | None = None,
    historical_structure_rows: (
        dict[int, list[dict[str, Any]]] | None
    ) = None,
    historical_structure_cache_mode: str = "off",
    progress_callback: ProgressCallback | None = None,
    skip_market_structure_intervals: set[int] | None = None,
    skip_price_action_intervals: set[int] | None = None,
    research_exit_policy: dict[str, Any] | None = None,
    entry_gate: EntryGate | None = None,
    entry_risk_plan: EntryRiskPlan | None = None,
    max_volume_participation_pct: Decimal = (
        DEFAULT_MAX_VOLUME_PARTICIPATION_PCT
    ),
    replay_semantics: str = REPLAY_SEMANTICS_LIVE_ALIGNED,
) -> dict[str, Any]:
    strategy_timeframes = replay_strategy_timeframes(
        genome,
        replay_semantics,
    )
    # Include execution-base candles even when they have zero scoring
    # weight. Required for next-bar fills, stops and stop-loss replay.
    required_timeframes = set(strategy_timeframes) | {
        base_interval_minutes
    }
    strategy_sets = {
        interval: candle_sets[interval]
        for interval in required_timeframes
        if interval in candle_sets
    }
    if set(strategy_sets) != required_timeframes:
        missing = sorted(
            required_timeframes - set(strategy_sets)
        )
        raise ValueError(
            "Walk-forward window is missing strategy data: "
            + ", ".join(f"{value}m" for value in missing)
        )

    if prepared is None:
        prepared = prepare_multitimeframe_backtest(
            candle_sets=strategy_sets,
            symbol=symbol,
            base_interval_minutes=base_interval_minutes,
            evaluation_interval_minutes=evaluation_interval_minutes,
            history_candles=history_candles,
            min_candles=min_candles,
            evaluation_start=window.test_start,
            evaluation_end=window.test_end,
            progress_callback=progress_callback,
            skip_market_structure_intervals=(
                skip_market_structure_intervals
            ),
            skip_price_action_intervals=(
                skip_price_action_intervals
            ),
        )

    structure_cache_stats = None
    if historical_structure_cache_mode != "off":
        prepared, cache_stats = apply_historical_structure_cache(
            prepared=prepared,
            rows_by_interval=(
                historical_structure_rows or {}
            ),
            mode=historical_structure_cache_mode,
            expected_history_candles=history_candles,
        )
        structure_cache_stats = cache_stats.as_dict()

    strategy = run_multitimeframe_backtest(
        candle_sets=strategy_sets,
        genome=genome,
        symbol=symbol,
        base_interval_minutes=base_interval_minutes,
        initial_capital_usd=initial_capital_usd,
        fee_bps=fee_bps,
        slippage_bps=slippage_bps,
        evaluation_interval_minutes=evaluation_interval_minutes,
        mode=mode,
        history_candles=history_candles,
        min_candles=min_candles,
        prepared=prepared,
        progress_callback=progress_callback,
        research_exit_policy=research_exit_policy,
        entry_gate=entry_gate,
        entry_risk_plan=entry_risk_plan,
        max_volume_participation_pct=(
            max_volume_participation_pct
        ),
        replay_semantics=replay_semantics,
    )

    base_candles = candle_sets.get(base_interval_minutes)
    if not base_candles:
        raise ValueError(
            "Walk-forward benchmark is missing base candles"
        )
    benchmark_candles = candle_sets.get(
        benchmark_interval_minutes
    )
    if not benchmark_candles:
        raise ValueError(
            "Walk-forward benchmark timeframe is missing"
        )

    buy_hold = buy_and_hold_benchmark(
        candles=base_candles,
        interval_minutes=base_interval_minutes,
        start=window.test_start,
        end=window.test_end,
        initial_capital_usd=initial_capital_usd,
        fee_bps=fee_bps,
        slippage_bps=slippage_bps,
    )
    sma = sma_trend_benchmark(
        candles=benchmark_candles,
        interval_minutes=benchmark_interval_minutes,
        start=window.test_start,
        end=window.test_end,
        initial_capital_usd=initial_capital_usd,
        lookback=benchmark_sma_lookback,
        fee_bps=fee_bps,
        slippage_bps=slippage_bps,
    )
    regime = classify_test_window_regime(
        candles=benchmark_candles,
        interval_minutes=benchmark_interval_minutes,
        start=window.test_start,
        end=window.test_end,
    )

    return {
        "window": window.as_dict(),
        "train_role": (
            "reserved_for_parameter_selection; "
            "v1 evaluates the frozen strategy only on test windows"
        ),
        "strategy": strategy,
        "benchmarks": {
            "buy_and_hold": buy_hold,
            "sma_trend": sma,
        },
        "regime": regime,
        "historical_structure_cache": structure_cache_stats,
        "lookahead_controls": {
            "purge_minutes": int(
                (
                    window.test_start
                    - window.train_end
                ).total_seconds()
                // 60
            ),
            "embargo_minutes": int(
                (
                    window.embargo_end
                    - window.test_end
                ).total_seconds()
                // 60
            ),
            "sma_signal_uses_prior_bars_only": True,
            "strategy_test_window_is_out_of_sample_partition": True,
            "research_exit_policy_is_frozen": (
                research_exit_policy is not None
            ),
            "research_entry_risk_is_frozen": (
                entry_risk_plan is not None
            ),
        },
    }


def _compound_return_pct(
    values: Iterable[Decimal],
) -> Decimal:
    growth = ONE
    for value in values:
        growth *= ONE + value / ONE_HUNDRED
    return (growth - ONE) * ONE_HUNDRED


def _mean(values: list[Decimal]) -> Decimal | None:
    if not values:
        return None
    return sum(values, ZERO) / Decimal(len(values))


def _aggregate_rows(
    rows: list[dict[str, Any]],
) -> dict[str, Any]:
    if not rows:
        return {
            "windows": 0,
            "compound_return_pct": None,
            "mean_return_pct": None,
            "positive_windows": 0,
            "worst_max_drawdown_pct": None,
            "trade_count": 0,
            "wins": 0,
            "losses": 0,
            "win_rate_pct": None,
            "gross_profit_usd": "0.00000000",
            "gross_loss_usd": "0.00000000",
            "net_pnl_usd": "0.00000000",
            "total_execution_cost_usd": "0.00000000",
            "positive_window_rate_pct": None,
            "worst_window_return_pct": None,
            "profit_factor": None,
        }

    returns = [
        _d(row.get("return_pct"))
        for row in rows
    ]
    drawdowns = [
        _d(row.get("max_drawdown_pct"))
        for row in rows
    ]
    mean_return = _mean(returns)

    wins = sum(
        int(row.get("wins") or 0)
        for row in rows
    )
    losses = sum(
        int(row.get("losses") or 0)
        for row in rows
    )
    completed = wins + losses

    pnl_values: list[Decimal] = []
    for row in rows:
        direct = row.get("trade_pnl_usd")
        if isinstance(direct, list):
            pnl_values.extend(
                _d(value)
                for value in direct
            )
            continue

        audit = row.get("trade_audit")
        if isinstance(audit, list):
            pnl_values.extend(
                _d(item.get("net_pnl_usd"))
                for item in audit
                if isinstance(item, dict)
            )

    gross_profit = sum(
        (
            value
            for value in pnl_values
            if value > ZERO
        ),
        ZERO,
    )
    gross_loss = abs(
        sum(
            (
                value
                for value in pnl_values
                if value < ZERO
            ),
            ZERO,
        )
    )
    profit_factor = (
        gross_profit / gross_loss
        if gross_loss > ZERO
        else None
    )
    net_pnl = sum(pnl_values, ZERO)
    execution_cost = sum(
        (
            _d(row.get("exchange_fee_usd"))
            + _d(row.get("slippage_cost_usd"))
            for row in rows
        ),
        ZERO,
    )
    positive_windows = sum(
        1 for value in returns if value > ZERO
    )

    return {
        "windows": len(rows),
        "compound_return_pct": _pct(
            _compound_return_pct(returns)
        ),
        "mean_return_pct": (
            _pct(mean_return)
            if mean_return is not None
            else None
        ),
        "median_return_pct": _pct(
            Decimal(str(median([
                float(value)
                for value in returns
            ])))
        ),
        "positive_windows": positive_windows,
        "positive_window_rate_pct": _pct(
            Decimal(positive_windows)
            / Decimal(len(rows))
            * ONE_HUNDRED
        ),
        "worst_window_return_pct": _pct(min(returns)),
        "worst_max_drawdown_pct": _pct(
            max(drawdowns)
        ),
        "trade_count": sum(
            int(row.get("trade_count") or 0)
            for row in rows
        ),
        "wins": wins,
        "losses": losses,
        "win_rate_pct": (
            _pct(
                Decimal(wins)
                / Decimal(completed)
                * ONE_HUNDRED
            )
            if completed > 0
            else None
        ),
        "gross_profit_usd": _pct(gross_profit),
        "gross_loss_usd": _pct(gross_loss),
        "net_pnl_usd": _pct(net_pnl),
        "total_execution_cost_usd": _pct(execution_cost),
        "profit_factor": (
            _pct(profit_factor)
            if profit_factor is not None
            else None
        ),
    }


def _summarize_structure_cache(
    results: list[dict[str, Any]],
) -> dict[str, Any]:
    rows = [
        item.get("historical_structure_cache")
        for item in results
        if isinstance(
            item.get("historical_structure_cache"),
            dict,
        )
    ]
    if not rows:
        return {
            "windows_with_cache_overlay": 0,
            "eligible_snapshots": 0,
            "cache_hits": 0,
            "cache_misses": 0,
            "fallback_snapshots": 0,
            "invalid_rows": 0,
            "hit_rate_pct": None,
            "by_interval": {},
        }

    eligible = sum(
        int(row.get("eligible_snapshots") or 0)
        for row in rows
    )
    hits = sum(
        int(row.get("cache_hits") or 0)
        for row in rows
    )
    by_interval: dict[str, dict[str, int]] = {}

    for row in rows:
        for interval, values in (
            row.get("by_interval") or {}
        ).items():
            target = by_interval.setdefault(
                str(interval),
                {
                    "eligible": 0,
                    "hits": 0,
                    "misses": 0,
                    "fallbacks": 0,
                },
            )
            if not isinstance(values, dict):
                continue
            for key in target:
                target[key] += int(
                    values.get(key) or 0
                )

    return {
        "windows_with_cache_overlay": len(rows),
        "modes": sorted(
            {
                str(row.get("mode"))
                for row in rows
                if row.get("mode")
            }
        ),
        "eligible_snapshots": eligible,
        "cache_hits": hits,
        "cache_misses": sum(
            int(row.get("cache_misses") or 0)
            for row in rows
        ),
        "fallback_snapshots": sum(
            int(row.get("fallback_snapshots") or 0)
            for row in rows
        ),
        "invalid_rows": sum(
            int(row.get("invalid_rows") or 0)
            for row in rows
        ),
        "hit_rate_pct": (
            round(hits / eligible * 100, 4)
            if eligible
            else 100.0
        ),
        "by_interval": by_interval,
    }


def summarize_walk_forward(
    results: list[dict[str, Any]],
    *,
    selection_trial_count: int = 1,
) -> dict[str, Any]:
    if not results:
        return {
            "window_count": 0,
            "windows": [],
            "strategy": _aggregate_rows([]),
            "buy_and_hold": _aggregate_rows([]),
            "sma_trend": _aggregate_rows([]),
            "paired_deltas": {},
            "regime_breakdown": {},
            "historical_structure_cache": (
                _summarize_structure_cache([])
            ),
            "selection_bias_evidence": (
                build_walk_forward_selection_bias_evidence(
                    [],
                    trial_count=selection_trial_count,
                )
            ),
        }

    vol_values = sorted(
        _d(item["regime"]["realized_bar_volatility_pct"])
        for item in results
        if item["regime"].get(
            "realized_bar_volatility_pct"
        )
        is not None
    )
    high_vol_threshold: Decimal | None = None
    if len(vol_values) >= 4:
        index = (
            (len(vol_values) * 3 + 3) // 4
        ) - 1
        high_vol_threshold = vol_values[
            max(0, min(index, len(vol_values) - 1))
        ]

    labeled_windows: list[dict[str, Any]] = []
    strategy_rows: list[dict[str, Any]] = []
    buy_hold_rows: list[dict[str, Any]] = []
    sma_rows: list[dict[str, Any]] = []

    strategy_minus_bh: list[Decimal] = []
    strategy_minus_sma: list[Decimal] = []

    for item in results:
        regime = dict(item["regime"])
        raw_vol = regime.get(
            "realized_bar_volatility_pct"
        )
        if high_vol_threshold is None or raw_vol is None:
            regime["volatility_regime"] = "unclassified"
        elif _d(raw_vol) >= high_vol_threshold:
            regime["volatility_regime"] = "high"
        else:
            regime["volatility_regime"] = "normal"

        labeled = {
            **item,
            "regime": regime,
        }
        labeled_windows.append(labeled)

        strategy = item["strategy"]
        buy_hold = item["benchmarks"]["buy_and_hold"]
        sma = item["benchmarks"]["sma_trend"]
        strategy_rows.append(strategy)
        buy_hold_rows.append(buy_hold)
        sma_rows.append(sma)

        strategy_return = _d(
            strategy["return_pct"]
        )
        strategy_minus_bh.append(
            strategy_return
            - _d(buy_hold["return_pct"])
        )
        strategy_minus_sma.append(
            strategy_return
            - _d(sma["return_pct"])
        )

    regime_groups: dict[str, list[dict[str, Any]]] = {}
    for item in labeled_windows:
        regime = item["regime"]
        key = (
            f"{regime['trend_regime']}:"
            f"{regime['volatility_regime']}"
        )
        regime_groups.setdefault(key, []).append(item)

    regime_breakdown: dict[str, Any] = {}
    for key, group in sorted(regime_groups.items()):
        strategy_returns = [
            _d(item["strategy"]["return_pct"])
            for item in group
        ]
        buy_returns = [
            _d(
                item["benchmarks"][
                    "buy_and_hold"
                ]["return_pct"]
            )
            for item in group
        ]
        strategy_mean = _mean(strategy_returns)
        buy_mean = _mean(buy_returns)
        regime_breakdown[key] = {
            "windows": len(group),
            "strategy_mean_return_pct": (
                _pct(strategy_mean)
                if strategy_mean is not None
                else None
            ),
            "buy_and_hold_mean_return_pct": (
                _pct(buy_mean)
                if buy_mean is not None
                else None
            ),
            "strategy_minus_buy_and_hold_mean_pct": (
                _pct(strategy_mean - buy_mean)
                if (
                    strategy_mean is not None
                    and buy_mean is not None
                )
                else None
            ),
            "strategy_trade_count": sum(
                int(
                    item["strategy"].get(
                        "trade_count"
                    )
                    or 0
                )
                for item in group
            ),
        }

    bh_delta_mean = _mean(strategy_minus_bh)
    sma_delta_mean = _mean(strategy_minus_sma)

    return {
        "window_count": len(labeled_windows),
        "volatility_labeling": {
            "method": (
                "top_quartile_of_retrospective_window_volatility"
            ),
            "high_volatility_threshold_pct": (
                _pct(high_vol_threshold)
                if high_vol_threshold is not None
                else None
            ),
            "minimum_windows_for_label": 4,
            "used_for_trading": False,
        },
        "strategy": _aggregate_rows(strategy_rows),
        "buy_and_hold": _aggregate_rows(buy_hold_rows),
        "sma_trend": _aggregate_rows(sma_rows),
        "paired_deltas": {
            "strategy_minus_buy_and_hold_mean_pct": (
                _pct(bh_delta_mean)
                if bh_delta_mean is not None
                else None
            ),
            "strategy_minus_sma_trend_mean_pct": (
                _pct(sma_delta_mean)
                if sma_delta_mean is not None
                else None
            ),
            "strategy_beats_buy_and_hold_windows": sum(
                1
                for value in strategy_minus_bh
                if value > ZERO
            ),
            "strategy_beats_sma_trend_windows": sum(
                1
                for value in strategy_minus_sma
                if value > ZERO
            ),
            "strategy_beats_buy_and_hold_window_rate_pct": _pct(
                Decimal(
                    sum(
                        1
                        for value in strategy_minus_bh
                        if value > ZERO
                    )
                )
                / Decimal(len(strategy_minus_bh))
                * ONE_HUNDRED
            ),
            "strategy_beats_sma_trend_window_rate_pct": _pct(
                Decimal(
                    sum(
                        1
                        for value in strategy_minus_sma
                        if value > ZERO
                    )
                )
                / Decimal(len(strategy_minus_sma))
                * ONE_HUNDRED
            ),
        },
        "regime_breakdown": regime_breakdown,
        "historical_structure_cache": (
            _summarize_structure_cache(
                labeled_windows
            )
        ),
        "selection_bias_evidence": (
            build_walk_forward_selection_bias_evidence(
                labeled_windows,
                trial_count=selection_trial_count,
            )
        ),
        "windows": labeled_windows,
        "methodology": {
            "window_order": "strictly_chronological",
            "test_windows_overlap": False,
            "train_parameters_mutated": False,
            "train_role": (
                "reserved for future candidate selection; "
                "current strategy parameters stay frozen"
            ),
            "regime_labels": "retrospective_analysis_only",
        },
    }
