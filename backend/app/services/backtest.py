from datetime import datetime, timedelta, timezone
from decimal import Decimal
from typing import Any
from uuid import uuid4

from app.domain.models import PaperOrderRequest, TradeAction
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
    ordered = sorted(candles, key=lambda item: _time(item["open_time"]))
    if len(ordered) < min_candles + 1:
        raise ValueError(
            f"Backtest needs at least {min_candles + 1} candles"
        )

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
    last_ai_bucket: int | None = None

    entry_threshold = _d(genome.get("entry_threshold"), "0.35")
    exit_threshold = _d(genome.get("exit_threshold"), "0.30")
    max_hold_minutes = (
        4320
        if str(genome.get("trading_style") or "day") == "swing"
        else 1080
    )

    for index in range(min_candles - 1, len(ordered)):
        current = ordered[index]
        now = _time(current["open_time"]) + timedelta(
            minutes=interval_minutes
        )
        price = _d(current["close"])

        ai_bucket = int(now.timestamp() // (15 * 60))
        if ai_bucket != last_ai_bucket:
            total_ai_cost += assumed_ai_cost_per_15m_usd
            last_ai_bucket = ai_bucket

        gross_equity = cash + quantity * price
        net_equity = max(ZERO, gross_equity - total_ai_cost)
        peak_net = max(peak_net, net_equity)
        if peak_net > ZERO:
            max_drawdown = max(
                max_drawdown,
                (peak_net - net_equity) / peak_net,
            )

        window = ordered[
            max(0, index - history_candles + 1) : index + 1
        ]
        snapshot = compute_quant_snapshot(
            candles=window,
            order_book_imbalance=0.0,
            exchange="backtest",
            symbol=symbol,
            interval_minutes=interval_minutes,
            min_candles=min_candles,
            as_of=now,
        )
        score = _d(snapshot["score"])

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

    if quantity > ZERO:
        current = ordered[-1]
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
        quantity = ZERO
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

    return {
        "signal_source": "historical_quant_only",
        "symbol": symbol,
        "interval_minutes": interval_minutes,
        "candle_count": len(ordered),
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
    }
