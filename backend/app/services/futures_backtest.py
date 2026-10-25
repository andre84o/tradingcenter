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
* The one exception is explicit: ``funding_model = "not_modelled"`` (the
  owner's decision 2026-10-25 for SHORT research on Kraken price history,
  which has no funding) charges no funding, refuses any funding rate passed
  in, and labels every result so it is never read as a funded futures run.
  With it, ``history_gaps = "carry"`` lets the replay continue over a
  missing exchange candle (nothing is filled or invented; a stop hit inside
  the gap fires on the next candle, as the SPOT research replay does) and
  counts the gaps in the result. OKX history keeps refusing any gap.

Amounts are in the contract's price currency (``BTC-USD`` -> USD). No
settlement FX (USDC/USD) is applied, so the result is research evidence on
returns, never a USD PAPER ledger figure.
"""
from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime, timedelta, timezone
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
# v2: optional exit management and risk sizing per signal (owner's SHORT
# strategies, 2026-10-25); a signal without them behaves exactly as in v1.
ENGINE_VERSION = "futures-backtest-v2"
FUNDING_PUBLISHED = "published"
FUNDING_NOT_MODELLED = "not_modelled"
FUNDING_MODELS = (FUNDING_PUBLISHED, FUNDING_NOT_MODELLED)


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
    """``open`` (with a stop-loss distance), ``close`` or ``partial`` (an exit
    signal that only takes the planned partial), decided on the close of the
    candle it is keyed by.

    The optional exit management (v2) is fixed at the open, in R = the
    entry's stop distance: ``partial_at_r``/``partial_fraction`` close part
    of the position when the mark reaches the level; ``lock_r`` then moves
    the stop to entry + lock_r R (never loosened); ``trail_distance_pct`` (of
    the entry price) trails the stop from the best mark extreme since entry
    once the excursion reached ``trail_activation_r`` R; ``risk_pct`` sizes
    the position so the stop loses that share of cash (capped by the
    margin budget)."""

    action: str
    stop_loss_pct: Decimal | None = None
    take_profit_pct: Decimal | None = None
    risk_pct: Decimal | None = None
    partial_at_r: Decimal | None = None
    partial_fraction: Decimal | None = None
    lock_r: Decimal | None = None
    trail_activation_r: Decimal | None = None
    trail_distance_pct: Decimal | None = None
    # Two-sided strategies (``FuturesBacktestConfig.both_sides``): the side
    # this signal belongs to. One-sided runs leave it None.
    side: PositionSide | None = None
    # A two-sided strategy's sides keep their own maximum hold.
    max_hold_minutes: int | None = None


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
    # "published": every settlement must be published (refuses otherwise);
    # "not_modelled": no funding at all, labelled (Kraken price history).
    funding_model: str = "published"
    # "refuse": any missing candle refuses; "carry": replay over gaps
    # (Kraken price history only, see the module docstring).
    history_gaps: str = "refuse"
    # Owner's decision 2026-10-25 ("alternativ 2"): one strategy with LONG and
    # SHORT rules. Each signal names its side; a held position is closed by
    # an open signal of the other side ("opposite_signal") and the new side
    # opens at the earliest on a later candle, never on the same one (no
    # implicit reversal). Opens of both sides on one candle cancel out.
    both_sides: bool = False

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
        funding_model: str = FUNDING_PUBLISHED,
        history_gaps: str = "refuse",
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
            funding_model=funding_model,
            history_gaps=history_gaps,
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
    # v2 exit management (see FuturesSignal); R = |entry - initial stop|.
    initial_contracts: Decimal = ZERO
    risk_distance: Decimal | None = None
    partial_at_r: Decimal | None = None
    partial_fraction: Decimal | None = None
    lock_r: Decimal | None = None
    trail_activation_r: Decimal | None = None
    trail_distance: Decimal | None = None
    max_hold_minutes: int | None = None
    partial_done: bool = False
    trail_active: bool = False
    extreme: Decimal | None = None
    partial_realized: Decimal = ZERO
    partial_fees: Decimal = ZERO
    partial_exits: list[dict[str, str]] = field(default_factory=list)


def _d(value: Any) -> Decimal:
    return value if isinstance(value, Decimal) else Decimal(str(value))


def _utc(value: datetime) -> datetime:
    # PostgreSQL returns timestamptz in the session time zone (the VPS uses
    # Europe/Stockholm). Two datetimes with the same tzinfo compare and
    # subtract by wall clock, so at the autumn DST change 02:00 CEST and
    # 02:00 CET look equal and the series looks unordered. UTC is unambiguous.
    if value.tzinfo is None:
        raise FuturesBacktestRefused("trade_history_naive_time", value.isoformat())
    return value.astimezone(timezone.utc)


def bars_from_rows(rows: Iterable[Mapping[str, Any]]) -> list[Bar]:
    return [
        Bar(
            open_time=_utc(row["open_time"]),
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
    if config.funding_model not in FUNDING_MODELS:
        raise FuturesBacktestRefused("funding_model_invalid", str(config.funding_model))
    if config.history_gaps not in ("refuse", "carry"):
        raise FuturesBacktestRefused("history_gaps_invalid", str(config.history_gaps))
    if config.history_gaps == "carry" and config.funding_model != FUNDING_NOT_MODELLED:
        # A funded run must see every settlement candle.
        raise FuturesBacktestRefused("history_gaps_need_unfunded_run")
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
    gaps = sum(
        1 for earlier, later in zip(trades, trades[1:])
        if later.open_time - earlier.open_time != step
    )
    if config.history_gaps == "refuse":
        _check_series(trades, step, "trade")
    elif any(later.open_time <= earlier.open_time for earlier, later in zip(trades, trades[1:])):
        raise FuturesBacktestRefused("trade_history_unordered")
    marks = {bar.open_time: bar for bar in mark_bars}
    missing = [bar.open_time for bar in trades if bar.open_time not in marks]
    if missing:
        raise FuturesBacktestRefused("mark_history_missing", missing[0].isoformat())
    times = {bar.open_time for bar in trades}
    outside = [key for key in signals if key not in times]
    if outside:
        raise FuturesBacktestRefused("signal_outside_history", min(outside).isoformat())
    funding_step = timedelta(minutes=config.funding_interval_minutes)
    if config.funding_model == FUNDING_NOT_MODELLED:
        if funding_rates:
            raise FuturesBacktestRefused("funding_model_conflict", "rates passed")
    else:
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
    if config.both_sides:
        for value in signals.values():
            for item in value if isinstance(value, tuple) else (value,):
                if item.side not in (PositionSide.LONG, PositionSide.SHORT):
                    raise FuturesBacktestRefused("signal_side_missing")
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
        net = realized + position.partial_realized - position.fees + position.funding
        closed.append({
            "side": side.value,
            "opened_at": position.opened_at.isoformat(),
            "closed_at": at.isoformat(),
            "contracts": str(position.initial_contracts or position.contracts),
            "contracts_at_close": str(position.contracts),
            "partial_exits": position.partial_exits,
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
            "fees": str(position.fees + exit_fee + position.partial_fees),
            "slippage": str(position.slippage),
            "funding": str(position.funding),
            "funding_events": position.funding_events,
            "net_pnl": str(net),
            "exit_reason": reason,
        })
        position = None

    def open_position(bar: Bar, signal: FuturesSignal) -> None:
        nonlocal cash, position, side, longs
        if config.both_sides:
            # Every closure reads the held position's side from here.
            side = signal.side
            longs = side is PositionSide.LONG
        at = bar.open_time + step
        if signal.stop_loss_pct is not None and signal.stop_loss_pct <= ZERO:
            rejections.append({"at": at.isoformat(), "reason": "protective_levels_invalid"})
            return
        if signal.stop_loss_pct is None and config.require_stop_loss:
            rejections.append({"at": at.isoformat(), "reason": "stop_loss_required"})
            return
        fill = _adverse(bar.close, slip, buying=longs)
        budget = cash * config.margin_fraction / (ONE + config.leverage * fee_rate)
        notional_cap = budget * config.leverage
        if signal.risk_pct is not None:
            if signal.risk_pct <= ZERO or signal.stop_loss_pct is None:
                rejections.append({"at": at.isoformat(), "reason": "risk_sizing_invalid"})
                return
            # The stop loses risk_pct of cash; never above the margin budget.
            notional_cap = min(
                notional_cap, cash * signal.risk_pct / signal.stop_loss_pct
            )
        contracts = contracts_for_base_quantity(spec, notional_cap / fill)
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
            initial_contracts=contracts,
            risk_distance=None if stop is None else abs(fill - stop),
            partial_at_r=signal.partial_at_r,
            partial_fraction=signal.partial_fraction,
            lock_r=signal.lock_r,
            trail_activation_r=signal.trail_activation_r,
            trail_distance=(
                None if signal.trail_distance_pct is None
                else fill * signal.trail_distance_pct / HUNDRED
            ),
            max_hold_minutes=signal.max_hold_minutes or config.max_hold_minutes,
        )

    def tighten(level: Decimal) -> None:
        assert position is not None
        if position.stop_loss is None or (
            (longs and level > position.stop_loss)
            or (not longs and level < position.stop_loss)
        ):
            position.stop_loss = level

    def partial(at: datetime, price: Decimal, reason: str) -> None:
        """Close the planned share at ``price``, then lock the stop."""
        nonlocal cash
        assert position is not None and position.risk_distance is not None
        position.partial_done = True
        reduce = contracts_for_base_quantity(
            spec, position.base_quantity * (position.partial_fraction or ZERO)
        )
        if ZERO < reduce < position.contracts:
            quantity = base_quantity_for_contracts(spec, reduce)
            fill = _adverse(price, slip, buying=not longs)
            fee = fee_amount(quantity * fill, fee_rate)
            realized = pnl_for(side, quantity, position.entry_price, fill) - fee
            cash += realized
            position.margin = position.margin * (position.contracts - reduce) / position.contracts
            position.contracts -= reduce
            position.base_quantity -= quantity
            position.slippage += abs(fill - price) * quantity
            position.partial_realized += realized
            position.partial_fees += fee
            position.partial_exits.append({
                "at": at.isoformat(), "reason": reason, "contracts": str(reduce),
                "exit_price": str(fill), "realized": str(realized), "fee": str(fee),
            })
        else:
            # One lot cannot be split: the whole position stays, the stop
            # is still locked.
            position.partial_exits.append({
                "at": at.isoformat(), "reason": "partial_below_lot",
                "contracts": "0",
            })
        if position.lock_r is not None:
            offset = position.lock_r * position.risk_distance
            tighten(position.entry_price + offset if longs else position.entry_price - offset)

    def manage(bar: Bar, mark: Bar) -> None:
        """v2 exit management after the stop/take/liquidation checks; the
        trail uses this bar's extreme from the next bar on."""
        assert position is not None
        risk = position.risk_distance
        if risk is None or risk <= ZERO:
            return
        if position.partial_at_r is not None and not position.partial_done:
            offset = position.partial_at_r * risk
            target = position.entry_price + offset if longs else position.entry_price - offset
            if (longs and mark.high >= target) or (not longs and mark.low <= target):
                partial(bar.open_time, target, "partial_take_profit")
        best = mark.high if longs else mark.low
        if position.extreme is None or (longs and best > position.extreme) or (
            not longs and best < position.extreme
        ):
            position.extreme = best
        if position.trail_distance is None:
            return
        excursion = (
            position.extreme - position.entry_price if longs
            else position.entry_price - position.extreme
        )
        if not position.trail_active and excursion >= (
            position.trail_activation_r or ZERO
        ) * risk:
            position.trail_active = True
        if position.trail_active:
            tighten(
                position.extreme - position.trail_distance if longs
                else position.extreme + position.trail_distance
            )

    def exit_signal(bar: Bar, signal: FuturesSignal) -> None:
        if signal.action == "close":
            close(bar.open_time + step, bar.close, "signal")
        elif (
            not position.partial_done and position.risk_distance
            and position.partial_fraction is not None
        ):
            partial(bar.open_time + step, bar.close, "partial_signal")

    def two_sided(bar: Bar, value: Any) -> None:
        items = value if isinstance(value, tuple) else (value,)
        for item in items:
            if item.action not in {"open", "close", "partial"}:
                raise FuturesBacktestRefused("signal_action_invalid", item.action)
        # Exits apply only to the held side's position.
        for item in items:
            if item.action != "open" and position is not None and item.side is position.side:
                exit_signal(bar, item)
        opens = {item.side: item for item in items if item.action == "open"}
        at = (bar.open_time + step).isoformat()
        if len(opens) > 1:
            rejections.append({"at": at, "reason": "both_sides_signalled"})
            return
        if not opens:
            return
        [(wanted, item)] = opens.items()
        if position is None:
            open_position(bar, item)
        elif position.side is not wanted:
            # Close first; the other side opens on a later candle only.
            close(bar.open_time + step, bar.close, "opposite_signal")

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
            if position is not None:
                manage(bar, mark)
        signal = signals.get(bar.open_time)
        if (
            position is not None
            and position.max_hold_minutes is not None
            and bar.open_time + step
            >= position.opened_at + timedelta(minutes=position.max_hold_minutes)
        ):
            close(bar.open_time + step, bar.close, "maximum_holding_time_exit")
        if signal is not None and config.both_sides:
            two_sided(bar, signal)
        elif signal is not None:
            if signal.action == "close" and position is not None:
                close(bar.open_time + step, bar.close, "signal")
            elif signal.action == "partial" and position is not None:
                if (
                    not position.partial_done and position.risk_distance
                    and position.partial_fraction is not None
                ):
                    partial(bar.open_time + step, bar.close, "partial_signal")
            elif signal.action == "open" and position is None:
                open_position(bar, signal)
            elif signal.action not in {"open", "close", "partial"}:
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
        "direction": "both" if config.both_sides else side.value,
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
            "funding_model": config.funding_model,
            "history_gaps": config.history_gaps,
            "history_gap_count": gaps,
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
        "exit_reasons": _exit_reasons(result["closed_trades"]),
        "by_side": _by_side(result["closed_trades"]),
        "partial_exits": sum(len(row.get("partial_exits") or []) for row in result["closed_trades"]),
    }


def _by_side(closed: Sequence[Mapping[str, Any]]) -> dict[str, dict[str, Any]]:
    """Trades, wins and net PnL per position side (a two-sided strategy is
    judged per side too, so one side cannot hide the other)."""
    out: dict[str, dict[str, Any]] = {}
    for row in closed:
        item = out.setdefault(str(row.get("side")), {"trades": 0, "wins": 0, "net_pnl_usd": ZERO})
        net = Decimal(row["net_pnl"])
        item["trades"] += 1
        item["wins"] += 1 if net > ZERO else 0
        item["net_pnl_usd"] += net
    return {key: {**value, "net_pnl_usd": str(value["net_pnl_usd"])}
            for key, value in sorted(out.items())}


SIDE_CHECK_VERSION = "two-sided-side-check-v1"


def side_check(windows: Sequence[Mapping[str, Any]]) -> dict[str, Any] | None:
    """Owner's rule for two-sided strategies (2026-10-25): every side that
    traded must be net positive over all windows together, so a good side
    cannot hide a losing one. None when no window carries per-side figures
    (a one-sided strategy)."""
    totals: dict[str, dict[str, Any]] = {}
    seen = False
    for window in windows:
        by_side = (window.get("strategy") or {}).get("by_side")
        if not isinstance(by_side, Mapping):
            continue
        seen = True
        for name, item in by_side.items():
            total = totals.setdefault(str(name), {"trades": 0, "wins": 0, "net_pnl_usd": ZERO})
            total["trades"] += int(item.get("trades") or 0)
            total["wins"] += int(item.get("wins") or 0)
            total["net_pnl_usd"] += Decimal(str(item.get("net_pnl_usd") or 0))
    if not seen:
        return None
    failing = sorted(name for name, item in totals.items() if item["net_pnl_usd"] < ZERO)
    return {
        "version": SIDE_CHECK_VERSION,
        "passed": not failing,
        "failing_sides": failing,
        "sides": {name: {"trades": item["trades"], "wins": item["wins"],
                         "net_pnl_usd": str(item["net_pnl_usd"])}
                  for name, item in sorted(totals.items())},
    }


def _exit_reasons(closed: Sequence[Mapping[str, Any]]) -> dict[str, int]:
    counts: dict[str, int] = {}
    for row in closed:
        reason = str(row.get("exit_reason") or "unknown")
        counts[reason] = counts.get(reason, 0) + 1
    return counts
