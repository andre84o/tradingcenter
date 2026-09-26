from bisect import bisect_right
from datetime import datetime, timedelta, timezone
from decimal import Decimal
from typing import Any
from uuid import uuid4

from app.domain.models import BacktestMode, PaperOrderRequest, TradeAction
from app.services.paper import execute_paper_order
from app.services.quant import compute_quant_snapshot
from app.services.risk import RiskContext, evaluate_risk

ZERO = Decimal("0")
ONE = Decimal("1")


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


def quant_only_strategy_score(
    *,
    quant_score: Decimal,
    genome: dict[str, Any],
) -> Decimal:
    weights = genome.get("weights") or {}
    quant_weight = _d(weights.get("quant"), "1")
    denominator = sum(
        (
            abs(_d(weights.get(role), "1"))
            for role in ("quant", "news", "macro", "chief")
        ),
        ZERO,
    )
    if denominator <= ZERO:
        denominator = ONE

    score = quant_score * quant_weight / denominator
    return max(-ONE, min(ONE, score))


def _closed_window(
    *,
    candles: list[dict[str, Any]],
    open_times: list[datetime],
    now: datetime,
    interval_minutes: int,
    history_candles: int,
    min_candles: int,
) -> list[dict[str, Any]] | None:
    close_before = now - timedelta(minutes=interval_minutes)
    end = bisect_right(open_times, close_before)

    if end < min_candles:
        return None

    start = max(0, end - history_candles)
    return candles[start:end]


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
) -> dict[str, Any]:
    if not candle_sets:
        raise ValueError("Backtest requires candle data")
    if evaluation_interval_minutes <= 0:
        raise ValueError("evaluation_interval_minutes must be positive")

    if base_interval_minutes not in candle_sets:
        raise ValueError(
            "Base timeframe must exist in the supplied candle sets"
        )

    ordered_sets = {
        int(interval): _ordered_candles(candles)
        for interval, candles in candle_sets.items()
        if candles
    }
    if set(ordered_sets) != set(candle_sets):
        raise ValueError("Every timeframe must contain candle data")

    required_timeframes = sorted(ordered_sets)
    weights = _timeframe_weights(
        genome=genome,
        timeframes=required_timeframes,
    )
    weighted_timeframes = [
        interval
        for interval in required_timeframes
        if weights[interval] > ZERO
    ]
    if not weighted_timeframes:
        raise ValueError("Genome has no usable timeframe weights")

    for interval in weighted_timeframes:
        if len(ordered_sets[interval]) < min_candles:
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

    agent_id = uuid4()
    cash = initial_capital_usd
    quantity = ZERO
    average_entry = ZERO
    opened_at: datetime | None = None
    stop_loss: Decimal | None = None
    take_profit: Decimal | None = None
    last_trade_at: datetime | None = None

    peak_net = initial_capital_usd
    max_drawdown = ZERO
    total_ai_cost = ZERO
    total_fee = ZERO
    total_slippage = ZERO
    fills = 0
    closed_trades = 0
    wins = 0
    losses = 0
    evaluated_steps = 0
    last_evaluation_at: datetime | None = None
    first_evaluated_at: datetime | None = None
    last_evaluated_at: datetime | None = None
    latest_timeframe_scores: dict[str, float] = {}
    quant_scores: list[Decimal] = []
    strategy_scores: list[Decimal] = []
    entry_signal_count = 0
    exit_signal_count = 0

    entry_threshold = _d(genome.get("entry_threshold"), "0.35")
    exit_threshold = _d(genome.get("exit_threshold"), "0.30")
    max_hold_minutes = (
        4320
        if str(genome.get("trading_style") or "day") == "swing"
        else 1080
    )

    for current in base_candles:
        now = _time(current["open_time"]) + timedelta(
            minutes=base_interval_minutes
        )

        snapshots: dict[int, dict[str, Any]] = {}
        ready = True

        for interval in weighted_timeframes:
            window = _closed_window(
                candles=ordered_sets[interval],
                open_times=open_times[interval],
                now=now,
                interval_minutes=interval,
                history_candles=history_candles,
                min_candles=min_candles,
            )
            if window is None:
                ready = False
                break

            snapshots[interval] = compute_quant_snapshot(
                candles=window,
                order_book_imbalance=0.0,
                exchange="backtest",
                symbol=symbol,
                interval_minutes=interval,
                min_candles=min_candles,
                as_of=now,
            )

        if not ready:
            continue

        if (
            last_evaluation_at is not None
            and now
            < last_evaluation_at
            + timedelta(minutes=evaluation_interval_minutes)
        ):
            continue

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
        quant_scores.append(quant_score)
        strategy_scores.append(score)
        if score >= entry_threshold:
            entry_signal_count += 1
        if score <= -exit_threshold:
            exit_signal_count += 1
        latest_timeframe_scores = {
            str(interval): float(snapshot["score"])
            for interval, snapshot in snapshots.items()
        }
        evaluated_steps += 1
        first_evaluated_at = first_evaluated_at or now
        last_evaluated_at = now
        last_evaluation_at = now
        total_ai_cost += assumed_ai_cost_per_15m_usd

        price = _d(current["close"])
        gross_equity = cash + quantity * price
        net_equity = max(ZERO, gross_equity - total_ai_cost)
        peak_net = max(peak_net, net_equity)
        if peak_net > ZERO:
            max_drawdown = max(
                max_drawdown,
                (peak_net - net_equity) / peak_net,
            )

        forced_reason: str | None = None
        if quantity > ZERO:
            if stop_loss is not None and price <= stop_loss:
                forced_reason = "stop_loss_exit"
            elif take_profit is not None and price >= take_profit:
                forced_reason = "take_profit_exit"
            elif (
                opened_at is not None
                and now >= opened_at + timedelta(minutes=max_hold_minutes)
            ):
                forced_reason = "maximum_holding_time_exit"

        if forced_reason is not None:
            requested_action = TradeAction.CLOSE
            confidence = ONE
        elif quantity <= ZERO and score >= entry_threshold:
            requested_action = TradeAction.BUY
            confidence = abs(score)
        elif quantity > ZERO and score <= -exit_threshold:
            requested_action = TradeAction.SELL
            confidence = abs(score)
        else:
            requested_action = TradeAction.HOLD
            confidence = ONE - min(ONE, abs(score))

        context = RiskContext(
            agent_status="active",
            net_equity_usd=net_equity,
            peak_net_equity_usd=peak_net,
            cash_balance_usd=cash,
            position_quantity=quantity,
            market_price_usd=price,
            last_trade_at=last_trade_at,
            genome=genome,
        )
        approval = evaluate_risk(
            action=requested_action,
            confidence=confidence,
            context=context,
            fee_bps=fee_bps,
            forced_exit_reason=forced_reason,
            now=now,
        )

        if not approval.approved or approval.approved_action is None:
            continue

        fill = execute_paper_order(
            PaperOrderRequest(
                agent_id=agent_id,
                symbol=symbol,
                action=approval.approved_action,
                market_price_usd=price,
                notional_usd=approval.approved_notional_usd,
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
        last_trade_at = now

        if fill.action == TradeAction.BUY:
            opened_at = opened_at or now
            stop_loss = approval.stop_loss_price_usd
            take_profit = approval.take_profit_price_usd
        elif was_open and quantity <= ZERO:
            closed_trades += 1
            if fill.realized_pnl_usd > ZERO:
                wins += 1
            else:
                losses += 1
            opened_at = None
            stop_loss = None
            take_profit = None

    if evaluated_steps == 0:
        raise ValueError(
            "No overlapping period has enough closed candles "
            "for every weighted timeframe"
        )

    if quantity > ZERO:
        current = base_candles[-1]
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
        closed_trades += 1
        if fill.realized_pnl_usd > ZERO:
            wins += 1
        else:
            losses += 1

    ending_net = max(ZERO, cash - total_ai_cost)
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
    vwap_estimated = any(
        bool(candle.get("_vwap_estimated"))
        for candles in ordered_sets.values()
        for candle in candles
    )
    signal_source = (
        "historical_multitimeframe_quant_research"
        if mode == BacktestMode.RESEARCH
        else "historical_multitimeframe_quant_faithful"
    )

    return {
        "signal_source": signal_source,
        "backtest_mode": mode.value,
        "symbol": symbol,
        "evaluation_interval_minutes": evaluation_interval_minutes,
        "quant_only_component_scaling": (
            mode == BacktestMode.FAITHFUL
        ),
        "interval_minutes": base_interval_minutes,
        "timeframes": weighted_timeframes,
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
        "evaluated_steps": evaluated_steps,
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
        "wins": wins,
        "losses": losses,
        "exchange_fee_usd": str(
            total_fee.quantize(Decimal("0.00000001"))
        ),
        "slippage_cost_usd": str(
            total_slippage.quantize(Decimal("0.00000001"))
        ),
        "ai_cost_usd": str(
            total_ai_cost.quantize(Decimal("0.00000001"))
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
    )
    result["signal_source"] = "historical_quant_only"
    return result
