from bisect import bisect_right
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from decimal import Decimal
from typing import Any, Callable
from uuid import uuid4

from app.domain.models import BacktestMode, PaperOrderRequest, TradeAction
from app.services.paper import execute_paper_order
from app.services.quant import compute_quant_snapshot
from app.services.risk import RiskContext, evaluate_risk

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

    gross_pnl = (
        exit_market_price - entry_market_price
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
            exit_market_price
        ),
        "exit_fill_price_usd": _money(
            fill.fill_price_usd
        ),
        "exit_score": str(exit_score),
        "exit_quant_score": str(exit_quant_score),
        "exit_timeframe_scores": dict(
            exit_timeframe_scores
        ),
        "exit_reason": exit_reason,
        "holding_minutes": holding_minutes,
        "quantity": _money(quantity),
        "gross_pnl_usd": _money(gross_pnl),
        "exchange_fee_usd": _money(
            entry_fee + fill.exchange_fee_usd
        ),
        "slippage_cost_usd": _money(
            entry_slippage + fill.slippage_cost_usd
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
                snapshot = compute_quant_snapshot(
                    candles=candles[start:end],
                    order_book_imbalance=0.0,
                    exchange="backtest",
                    symbol=symbol,
                    interval_minutes=interval,
                    min_candles=min_candles,
                    as_of=now,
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
) -> dict[str, Any]:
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

    required_timeframes = sorted(
        int(interval)
        for interval, candles in candle_sets.items()
        if candles
    )
    if len(required_timeframes) != len(candle_sets):
        raise ValueError("Every timeframe must contain candle data")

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

    selected_candle_sets = {
        interval: candle_sets[interval]
        for interval in weighted_timeframes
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
        if not set(weighted_timeframes).issubset(
            prepared.ordered_sets
        ):
            raise ValueError(
                "Prepared backtest is missing a weighted timeframe"
            )

    ordered_sets = prepared.ordered_sets
    base_candles = ordered_sets[base_interval_minutes]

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
    first_evaluated_at: datetime | None = None
    last_evaluated_at: datetime | None = None
    latest_timeframe_scores: dict[str, float] = {}
    quant_scores: list[Decimal] = []
    strategy_scores: list[Decimal] = []
    entry_signal_count = 0
    exit_signal_count = 0
    entry_gate_rejections = 0
    entry_risk_plan_rejections = 0
    evaluation_history: list[dict[str, Any]] = []
    trade_audit: list[dict[str, Any]] = []
    exit_reason_counts: dict[str, int] = {}
    open_trade: dict[str, Any] | None = None
    last_evaluated_candle: dict[str, Any] | None = None
    last_score = ZERO
    last_quant_score = ZERO
    last_timeframe_scores: dict[str, float] = {}

    entry_threshold = _d(genome.get("entry_threshold"), "0.35")
    exit_threshold = _d(genome.get("exit_threshold"), "0.30")
    max_hold_minutes = (
        4320
        if str(genome.get("trading_style") or "day") == "swing"
        else 1080
    )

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
        last_evaluated_candle = current
        last_score = score
        last_quant_score = quant_score
        last_timeframe_scores = dict(
            latest_timeframe_scores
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

        price = _d(current["close"])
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
        gross_equity = cash + quantity * price
        net_equity = max(ZERO, gross_equity - total_ai_cost)
        peak_net = max(peak_net, net_equity)
        if peak_net > ZERO:
            max_drawdown = max(
                max_drawdown,
                (peak_net - net_equity) / peak_net,
            )

        forced_reason: str | None = None
        candidate_risk_plan: dict[str, Any] | None = None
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
                        requested_action = TradeAction.HOLD
                        confidence = ONE - min(
                            ONE,
                            abs(score),
                        )
                    else:
                        requested_action = TradeAction.BUY
                        confidence = abs(score)
                else:
                    requested_action = TradeAction.BUY
                    confidence = abs(score)
        elif quantity > ZERO and score <= -exit_threshold:
            requested_action = TradeAction.SELL
            confidence = abs(score)
        else:
            requested_action = TradeAction.HOLD
            confidence = ONE - min(ONE, abs(score))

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
                "take_profit_rr": str(
                    candidate_risk_plan[
                        "take_profit_rr"
                    ]
                ),
            }

        context = RiskContext(
            agent_status="active",
            net_equity_usd=net_equity,
            peak_net_equity_usd=peak_net,
            cash_balance_usd=cash,
            position_quantity=quantity,
            market_price_usd=price,
            last_trade_at=last_trade_at,
            genome=risk_genome,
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
            stop_loss = (
                _d(
                    candidate_risk_plan[
                        "stop_loss_price_usd"
                    ]
                )
                if candidate_risk_plan is not None
                else approval.stop_loss_price_usd
            )
            take_profit = (
                _d(
                    candidate_risk_plan[
                        "take_profit_price_usd"
                    ]
                )
                if candidate_risk_plan is not None
                else approval.take_profit_price_usd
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
                open_trade = {
                    "entry_time": now,
                    "entry_market_price_usd": price,
                    "entry_fill_price_usd": (
                        fill.fill_price_usd
                    ),
                    "entry_score": score,
                    "entry_quant_score": quant_score,
                    "entry_timeframe_scores": dict(
                        latest_timeframe_scores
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
                }
        elif was_open and quantity <= ZERO:
            reason = forced_reason or "signal_exit"
            record, net_pnl = _build_trade_audit_record(
                entry=open_trade or {},
                fill=fill,
                exit_time=now,
                exit_market_price=price,
                exit_score=score,
                exit_quant_score=quant_score,
                exit_timeframe_scores=(
                    latest_timeframe_scores
                ),
                exit_reason=reason,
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

    if evaluated_steps == 0:
        raise ValueError(
            "No overlapping period has enough closed candles "
            "for every weighted timeframe"
        )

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

        record, net_pnl = _build_trade_audit_record(
            entry=open_trade or {},
            fill=fill,
            exit_time=now,
            exit_market_price=price,
            exit_score=last_score,
            exit_quant_score=last_quant_score,
            exit_timeframe_scores=last_timeframe_scores,
            exit_reason="end_of_backtest",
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
    vwap_estimated = prepared.vwap_estimated
    signal_source = (
        "historical_multitimeframe_quant_research"
        if mode == BacktestMode.RESEARCH
        else "historical_multitimeframe_quant_faithful"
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
        "entry_gate_enabled": entry_gate is not None,
        "entry_gate_rejections": entry_gate_rejections,
        "entry_risk_plan_enabled": (
            entry_risk_plan is not None
        ),
        "entry_risk_plan_rejections": (
            entry_risk_plan_rejections
        ),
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
