from bisect import bisect_left
from datetime import datetime, timedelta, timezone
from decimal import Decimal
from statistics import median
from typing import Any, Iterable

from app.domain.models import BacktestMode
from app.services.backtest import (
    PreparedMultitimeframeBacktest,
    run_multitimeframe_backtest,
)

ZERO = Decimal("0")
ONE_HUNDRED = Decimal("100")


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
