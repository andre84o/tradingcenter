"""Futures LONG/SHORT backtest engine on OKX history (P8c1).

docs/multi-venue-inventory.md, "Futures- och SHORT-backtest (P8c1)". A pure
replay of precomputed open/close signals on closed OKX FUTURES candles. It
reuses the futures PAPER contract math (``futures_paper_model``: PnL,
initial margin, liquidation price; ``okx_futures``: contract size and
maintenance tiers) and charges the P8b backtest fee. It reads no database
and has no PAPER, Risk Guard, permission or LIVE authority; wiring it into
candidate validation is P8c2.

Owner's decisions 2026-10-24:

* SHORT only for a strategy that says ``direction = short``; a LONG strategy
  is never mirrored (``FuturesBacktestConfig.direction`` fixes the side).
* Leverage 1x by default, at most 3 (and never above the instrument or tier).
* Fills at the signal candle's close, moved against the trader by
  ``slippage_bps``, as taker. Stop-loss, take-profit and liquidation are
  decided on mark candles; a liquidation loses the position's isolated
  margin. A missing mark candle or a missing published funding rate refuses
  the backtest; no rate is never read as zero funding.

Amounts are in the contract's price currency (``BTC-USD`` -> USD). No
settlement FX (USDC/USD) is applied, so the result is research evidence on
returns, never a USD PAPER ledger figure.
"""
from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime, timedelta
from decimal import Decimal
from typing import Any, Iterable, Mapping, Sequence

from app.domain.trading import PositionSide
from app.services.backtest_fees import backtest_fee
from app.services.futures_paper_model import (
    effective_leverage_cap,
    fee_amount,
    initial_margin,
    liquidation_price,
    pnl_for,
)
from app.services.futures_paper_types import FuturesExecutionError
from app.services.market_data.okx_futures import (
    FuturesInstrumentSpec,
    OKXFuturesError,
    PositionTier,
    base_quantity_for_contracts,
    contracts_for_base_quantity,
    maintenance_margin_rate_for,
)

ZERO = Decimal("0")
ONE = Decimal("1")
HUNDRED = Decimal("100")
BPS = Decimal("10000")
ENGINE_VERSION = "futures-backtest-v1"


class FuturesBacktestRefused(ValueError):
    """The inputs cannot give an honest result: fail closed."""

    def __init__(self, reason_code: str, detail: str = "") -> None:
        super().__init__(f"{reason_code}: {detail}" if detail else reason_code)
        self.reason_code = reason_code
        self.detail = detail


@dataclass(frozen=True)
class Bar:
    open_time: datetime
    open: Decimal
    high: Decimal
    low: Decimal
    close: Decimal


@dataclass(frozen=True)
class FuturesSignal:
    """``open`` (with a stop-loss distance) or ``close``, decided on the
    close of the candle it is keyed by."""

    action: str
    stop_loss_pct: Decimal | None = None
    take_profit_pct: Decimal | None = None


@dataclass(frozen=True)
class FuturesBacktestConfig:
    direction: PositionSide
    initial_capital: Decimal
    interval_minutes: int
    funding_interval_minutes: int
    fee_bps: Decimal
    slippage_bps: Decimal
    liquidation_fee_rate: Decimal = ZERO
    leverage: Decimal = ONE
    margin_fraction: Decimal = ONE
    # Close at the first candle close at or after opened_at + this.
    max_hold_minutes: int | None = None
    # Benchmarks (buy-and-hold, SMA trend) hold without a stop; a strategy
    # never does (P5).
    require_stop_loss: bool = True

    @classmethod
    def from_settings(
        cls,
        settings: Any,
        *,
        direction: PositionSide,
        initial_capital: Decimal,
        interval_minutes: int,
        funding_interval_minutes: int,
        leverage: Decimal = ONE,
        margin_fraction: Decimal = ONE,
        max_hold_minutes: int | None = None,
    ) -> "FuturesBacktestConfig":
        # The P8b fee owner refuses when PAPER_FUTURES_TAKER_FEE_RATE is unset.
        fee = backtest_fee(settings, venue="okx", market_type="FUTURES")
        return cls(
            direction=PositionSide(direction),
            initial_capital=Decimal(initial_capital),
            interval_minutes=int(interval_minutes),
            funding_interval_minutes=int(funding_interval_minutes),
            fee_bps=fee.fee_bps,
            slippage_bps=Decimal(str(settings.paper_futures_slippage_bps)),
            liquidation_fee_rate=Decimal(
                str(settings.paper_futures_liquidation_fee_rate)
            ),
            leverage=Decimal(leverage),
            margin_fraction=Decimal(margin_fraction),
            max_hold_minutes=max_hold_minutes,
        )


@dataclass
class _Position:
    side: PositionSide
    opened_at: datetime
    contracts: Decimal
    base_quantity: Decimal
    entry_price: Decimal
    margin: Decimal
    liquidation_price: Decimal | None
    stop_loss: Decimal | None
    take_profit: Decimal | None
    fees: Decimal
    funding: Decimal = ZERO
    # Cost of the adverse fill against the candle price (already in PnL).
    slippage: Decimal = ZERO
    funding_events: list[dict[str, str]] = field(default_factory=list)


def _d(value: Any) -> Decimal:
    return value if isinstance(value, Decimal) else Decimal(str(value))


def bars_from_rows(rows: Iterable[Mapping[str, Any]]) -> list[Bar]:
    return [
        Bar(
            open_time=row["open_time"],
            open=_d(row["open"]),
            high=_d(row["high"]),
            low=_d(row["low"]),
            close=_d(row["close"]),
        )
        for row in rows
    ]


def _check_series(bars: Sequence[Bar], step: timedelta, name: str) -> None:
    for earlier, later in zip(bars, bars[1:]):
        if later.open_time - earlier.open_time != step:
            raise FuturesBacktestRefused(
                f"{name}_history_gap", earlier.open_time.isoformat()
            )


def _check_funding(
    funding: Mapping[datetime, Decimal],
    *,
    start: datetime,
    end: datetime,
    interval: timedelta,
) -> None:
    """Every settlement inside the history must be published."""
    times = sorted(funding)
    if not times or times[0] > start + interval or times[-1] < end - interval:
        raise FuturesBacktestRefused("funding_history_gap", "coverage")
    for earlier, later in zip(times, times[1:]):
        if later - earlier > interval:
            raise FuturesBacktestRefused("funding_history_gap", earlier.isoformat())


def _adverse(price: Decimal, slip: Decimal, *, buying: bool) -> Decimal:
    return price * (ONE + slip) if buying else price * (ONE - slip)


def _validate(config: FuturesBacktestConfig, spec: FuturesInstrumentSpec) -> None:
    if config.direction not in (PositionSide.LONG, PositionSide.SHORT):
        raise FuturesBacktestRefused("direction_invalid")
    if config.initial_capital <= ZERO:
        raise FuturesBacktestRefused("capital_invalid")
    if not ZERO < config.margin_fraction <= ONE:
        raise FuturesBacktestRefused("margin_fraction_invalid")
    if config.interval_minutes <= 0 or config.funding_interval_minutes <= 0:
        raise FuturesBacktestRefused("interval_invalid")
    if config.funding_interval_minutes % config.interval_minutes:
        # Funding is settled at a candle boundary and priced on its mark open.
        raise FuturesBacktestRefused("funding_interval_not_on_candle_grid")
    if config.fee_bps < ZERO or config.slippage_bps < ZERO:
        raise FuturesBacktestRefused("cost_invalid")
    if spec.contract_type != "linear":
        raise FuturesBacktestRefused("contract_type_not_supported")
    if config.max_hold_minutes is not None and config.max_hold_minutes <= 0:
        raise FuturesBacktestRefused("max_hold_invalid")


def run_futures_backtest(
    *,
    config: FuturesBacktestConfig,
    spec: FuturesInstrumentSpec,
    tiers: Sequence[PositionTier],
    trade_bars: Sequence[Bar],
    mark_bars: Sequence[Bar],
    funding_rates: Mapping[datetime, Decimal],
    signals: Mapping[datetime, FuturesSignal],
) -> dict[str, Any]:
    _validate(config, spec)
    if not trade_bars:
        raise FuturesBacktestRefused("trade_history_missing")
    if not tiers:
        raise FuturesBacktestRefused("tiers_missing")
    step = timedelta(minutes=config.interval_minutes)
    trades = sorted(trade_bars, key=lambda bar: bar.open_time)
    _check_series(trades, step, "trade")
    marks = {bar.open_time: bar for bar in mark_bars}
    missing = [bar.open_time for bar in trades if bar.open_time not in marks]
    if missing:
        raise FuturesBacktestRefused("mark_history_missing", missing[0].isoformat())
    times = {bar.open_time for bar in trades}
    outside = [key for key in signals if key not in times]
    if outside:
        raise FuturesBacktestRefused("signal_outside_history", min(outside).isoformat())
    funding_step = timedelta(minutes=config.funding_interval_minutes)
    _check_funding(
        funding_rates,
        start=trades[0].open_time,
        end=trades[-1].open_time + step,
        interval=funding_step,
    )
    off_grid = [
        key for key in funding_rates
        if trades[0].open_time <= key <= trades[-1].open_time and key not in times
    ]
    if off_grid:
        raise FuturesBacktestRefused(
            "funding_interval_not_on_candle_grid", min(off_grid).isoformat()
        )

    side = config.direction
    longs = side is PositionSide.LONG
    fee_rate = config.fee_bps / BPS
    slip = config.slippage_bps / BPS
    cash = config.initial_capital
    position: _Position | None = None
    closed: list[dict[str, Any]] = []
    rejections: list[dict[str, str]] = []
    equity_curve: list[tuple[datetime, Decimal]] = []

    def close(at: datetime, price: Decimal, reason: str) -> None:
        nonlocal cash, position
        assert position is not None
        if reason == "liquidation":
            # Isolated margin: the position loses its margin, no more.
            fill = position.liquidation_price or price
            notional = position.base_quantity * fill
            exit_fee = min(
                fee_amount(notional, config.liquidation_fee_rate), position.margin
            )
            realized = -position.margin
        else:
            fill = _adverse(price, slip, buying=not longs)
            position.slippage += abs(fill - price) * position.base_quantity
            notional = position.base_quantity * fill
            exit_fee = fee_amount(notional, fee_rate)
            realized = (
                pnl_for(side, position.base_quantity, position.entry_price, fill)
                - exit_fee
            )
        cash += realized
        net = realized - position.fees + position.funding
        closed.append({
            "side": side.value,
            "opened_at": position.opened_at.isoformat(),
            "closed_at": at.isoformat(),
            "contracts": str(position.contracts),
            "base_quantity": str(position.base_quantity),
            "entry_price": str(position.entry_price),
            "exit_price": str(fill),
            "liquidation_price": (
                str(position.liquidation_price) if position.liquidation_price else None
            ),
            "stop_loss_price": (
                str(position.stop_loss) if position.stop_loss is not None else None
            ),
            "take_profit_price": (
                str(position.take_profit) if position.take_profit else None
            ),
            "margin": str(position.margin),
            "fees": str(position.fees + exit_fee),
            "slippage": str(position.slippage),
            "funding": str(position.funding),
            "funding_events": position.funding_events,
            "net_pnl": str(net),
            "exit_reason": reason,
        })
        position = None

    def open_position(bar: Bar, signal: FuturesSignal) -> None:
        nonlocal cash, position
        at = bar.open_time + step
        if signal.stop_loss_pct is not None and signal.stop_loss_pct <= ZERO:
            rejections.append({"at": at.isoformat(), "reason": "protective_levels_invalid"})
            return
        if signal.stop_loss_pct is None and config.require_stop_loss:
            rejections.append({"at": at.isoformat(), "reason": "stop_loss_required"})
            return
        fill = _adverse(bar.close, slip, buying=longs)
        budget = cash * config.margin_fraction / (ONE + config.leverage * fee_rate)
        contracts = contracts_for_base_quantity(
            spec, budget * config.leverage / fill
        )
        if contracts <= ZERO:
            rejections.append({"at": at.isoformat(), "reason": "size_below_minimum"})
            return
        try:
            cap = effective_leverage_cap(None, spec, tiers, contracts)
            mmr = maintenance_margin_rate_for(list(tiers), contracts)
        except (FuturesExecutionError, OKXFuturesError) as exc:
            raise FuturesBacktestRefused("tiers_missing", str(exc)) from exc
        if not ONE <= config.leverage <= cap:
            raise FuturesBacktestRefused("leverage_out_of_range", str(cap))
        quantity = base_quantity_for_contracts(spec, contracts)
        notional = quantity * fill
        margin = initial_margin(notional, config.leverage)
        entry_fee = fee_amount(notional, fee_rate)
        liquidation = liquidation_price(side, quantity, fill, margin, mmr)
        stop = None
        if signal.stop_loss_pct is not None:
            pct = signal.stop_loss_pct / HUNDRED
            stop = fill * (ONE - pct) if longs else fill * (ONE + pct)
        take = None
        if signal.take_profit_pct is not None and signal.take_profit_pct > ZERO:
            tp = signal.take_profit_pct / HUNDRED
            take = fill * (ONE + tp) if longs else fill * (ONE - tp)
        # P5 rule: the stop lies between the liquidation price and the entry.
        if stop is not None and liquidation is not None and (
            (longs and stop <= liquidation) or (not longs and stop >= liquidation)
        ) or (take is not None and take <= ZERO) or (
            signal.take_profit_pct is not None and signal.take_profit_pct <= ZERO
        ):
            rejections.append(
                {"at": at.isoformat(), "reason": "protective_levels_invalid"}
            )
            return
        cash -= entry_fee
        position = _Position(
            side=side, opened_at=at, contracts=contracts, base_quantity=quantity,
            entry_price=fill, margin=margin, liquidation_price=liquidation,
            stop_loss=stop, take_profit=take, fees=entry_fee,
            slippage=abs(fill - bar.close) * quantity,
        )

    for bar in trades:
        mark = marks[bar.open_time]
        if position is not None:
            rate = funding_rates.get(bar.open_time)
            if rate is not None and bar.open_time >= position.opened_at:
                # Same sign rule as futures_paper_model.funding_payment: a
                # positive rate makes a LONG pay and a SHORT receive.
                sign = ONE if longs else -ONE
                amount = -sign * position.base_quantity * mark.open * _d(rate)
                cash += amount
                position.funding += amount
                position.funding_events.append({
                    "at": bar.open_time.isoformat(),
                    "rate": str(rate),
                    "mark": str(mark.open),
                    "amount": str(amount),
                })
            liq = position.liquidation_price
            gapped = liq is not None and (
                (longs and mark.open <= liq) or (not longs and mark.open >= liq)
            )
            stop_hit = position.stop_loss is not None and (
                (longs and mark.low <= position.stop_loss)
                or (not longs and mark.high >= position.stop_loss)
            )
            take_hit = position.take_profit is not None and (
                (longs and mark.high >= position.take_profit)
                or (not longs and mark.low <= position.take_profit)
            )
            if gapped:
                close(bar.open_time, mark.open, "liquidation")
            elif stop_hit:
                # A gap through the stop fills at the trade open, not the stop.
                beyond = (longs and bar.open < position.stop_loss) or (
                    not longs and bar.open > position.stop_loss
                )
                close(
                    bar.open_time,
                    bar.open if beyond else position.stop_loss,
                    "stop_loss",
                )
            elif take_hit:
                close(bar.open_time, position.take_profit, "take_profit")
        signal = signals.get(bar.open_time)
        if (
            position is not None
            and config.max_hold_minutes is not None
            and bar.open_time + step
            >= position.opened_at + timedelta(minutes=config.max_hold_minutes)
        ):
            close(bar.open_time + step, bar.close, "maximum_holding_time_exit")
        if signal is not None:
            if signal.action == "close" and position is not None:
                close(bar.open_time + step, bar.close, "signal")
            elif signal.action == "open" and position is None:
                open_position(bar, signal)
            elif signal.action not in {"open", "close"}:
                raise FuturesBacktestRefused("signal_action_invalid", signal.action)
        unrealized = ZERO
        if position is not None:
            unrealized = pnl_for(
                side, position.base_quantity, position.entry_price, mark.close
            )
        equity_curve.append((bar.open_time + step, cash + unrealized))

    if position is not None:
        close(trades[-1].open_time + step, trades[-1].close, "end_of_data")
        equity_curve[-1] = (equity_curve[-1][0], cash)

    peak = config.initial_capital
    drawdown = ZERO
    for _, equity in equity_curve:
        peak = max(peak, equity)
        if peak > ZERO:
            drawdown = max(drawdown, (peak - equity) / peak * HUNDRED)
    nets = [Decimal(row["net_pnl"]) for row in closed]
    return {
        "engine_version": ENGINE_VERSION,
        "symbol": spec.internal_symbol,
        "instrument_id": spec.instrument_id,
        "direction": side.value,
        "initial_capital": str(config.initial_capital),
        "final_equity": str(cash),
        "return_pct": str((cash - config.initial_capital) / config.initial_capital * HUNDRED),
        "max_drawdown_pct": str(drawdown),
        "trades": len(closed),
        "wins": sum(1 for value in nets if value > ZERO),
        "liquidations": sum(1 for row in closed if row["exit_reason"] == "liquidation"),
        "fees_total": str(sum((Decimal(row["fees"]) for row in closed), ZERO)),
        "slippage_total": str(sum((Decimal(row["slippage"]) for row in closed), ZERO)),
        "funding_total": str(sum((Decimal(row["funding"]) for row in closed), ZERO)),
        "closed_trades": closed,
        "rejections": rejections,
        "equity_curve": [(at.isoformat(), str(value)) for at, value in equity_curve],
        "assumptions": {
            "accounting_currency": spec.price_currency,
            "settlement_currency": spec.settle_currency,
            "settlement_fx": "not_applied",
            "fill": "signal_candle_close_adverse_slippage_taker",
            "protective_and_liquidation_price": "mark_candles",
            "liquidation_loss": "isolated_margin",
            "fee_bps": str(config.fee_bps),
            "slippage_bps": str(config.slippage_bps),
            "liquidation_fee_rate": str(config.liquidation_fee_rate),
            "leverage": str(config.leverage),
            "max_hold_minutes": config.max_hold_minutes,
            "margin_fraction": str(config.margin_fraction),
            "contract": {
                "contract_value": str(spec.contract_value),
                "contract_multiplier": str(spec.contract_multiplier),
                "lot_size": str(spec.lot_size),
                "min_size": str(spec.min_size),
            },
        },
    }


def window_metrics(result: Mapping[str, Any]) -> dict[str, Any]:
    """One window's row in the walk-forward shape the challenger gate reads
    (``walk_forward._aggregate_rows``: return, drawdown, trades, PnL).

    ``trade_pnl_usd``, ``exchange_fee_usd`` and ``slippage_cost_usd`` are
    the keys the summary's profit factor, gross/net PnL and execution cost
    are computed from; amounts are in the price currency."""
    nets = [Decimal(row["net_pnl"]) for row in result["closed_trades"]]
    gross_profit = sum((value for value in nets if value > ZERO), ZERO)
    gross_loss = sum((-value for value in nets if value < ZERO), ZERO)
    return {
        "return_pct": result["return_pct"],
        "max_drawdown_pct": result["max_drawdown_pct"],
        "trade_count": result["trades"],
        "wins": result["wins"],
        "losses": sum(1 for value in nets if value < ZERO),
        "gross_profit_usd": str(gross_profit),
        "gross_loss_usd": str(gross_loss),
        "net_pnl_usd": str(Decimal(result["final_equity"]) - Decimal(result["initial_capital"])),
        "total_execution_cost_usd": str(
            Decimal(result["fees_total"]) + Decimal(result["slippage_total"])
        ),
        "trade_pnl_usd": [str(value) for value in nets],
        "exchange_fee_usd": result["fees_total"],
        "slippage_cost_usd": result["slippage_total"],
        "funding_total": result["funding_total"],
        "liquidations": result["liquidations"],
    }
