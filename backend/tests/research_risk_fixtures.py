"""Synthetic walk-forward windows with trade audits and candles for the
research risk analysis tests (deterministic, no database)."""

from __future__ import annotations

import random
from datetime import datetime, timedelta, timezone

FEE_BPS = 10
SLIP_BPS = 5
CAPITAL = 100.0
REGIMES = ("trend_up", "range", "volatile")


def candles(start: datetime, days: int, *, seed: int = 7, interval_minutes: int = 60, volume: float = 50.0):
    rng = random.Random(seed)
    price = 100.0
    rows = []
    for i in range(days * 24 * 60 // interval_minutes):
        open_time = start + timedelta(minutes=interval_minutes * i)
        change = rng.gauss(0.0002, 0.006)
        close = max(1.0, price * (1 + change))
        high, low = max(price, close) * 1.001, min(price, close) * 0.999
        rows.append({
            "open_time": open_time.isoformat(), "open": price, "high": high, "low": low, "close": close,
            "volume_base": volume, "vwap": (high + low + close) / 3, "trade_count": 10,
        })
        price = close
    return rows


_CLOSES: dict[tuple, dict[datetime, float]] = {}


def _close_at(rows, moment, interval_minutes=60):
    """Close of the candle that closes at ``moment`` (trades start on the hour)."""
    key = (rows[0]["open_time"], rows[0]["close"], rows[-1]["close"], len(rows), interval_minutes)
    index = _CLOSES.get(key)
    if index is None:
        index = {
            datetime.fromisoformat(r["open_time"]) + timedelta(minutes=interval_minutes): r["close"] for r in rows
        }
        _CLOSES[key] = index
    return index[moment]


def trade(entry_time, exit_time, entry_mkt, exit_mkt, equity, *, regime="trend_up", point_in_time=True,
          fraction=0.99, intrabar=False):
    entry_fill = entry_mkt * (1 + SLIP_BPS / 10_000)
    quantity = equity * fraction / entry_fill
    exit_fill = exit_mkt * (1 - SLIP_BPS / 10_000)
    fee = quantity * (entry_fill + exit_fill) * FEE_BPS / 10_000
    slip = quantity * (entry_fill - entry_mkt) + quantity * (exit_mkt - exit_fill)
    net = quantity * (exit_fill - entry_fill) - fee
    return {
        "entry_time": entry_time.isoformat(), "exit_time": exit_time.isoformat(),
        "entry_market_price_usd": str(entry_mkt), "entry_fill_price_usd": str(entry_fill),
        "exit_market_price_usd": str(exit_mkt), "exit_fill_price_usd": str(exit_fill),
        "quantity": str(quantity), "exchange_fee_usd": str(fee), "slippage_cost_usd": str(slip),
        "gross_pnl_usd": str(quantity * (exit_mkt - entry_mkt)), "net_pnl_usd": str(net),
        "exit_reason": "stop_loss_exit" if intrabar else "rule_exit", "exit_intrabar": intrabar,
        "entry_market_regime": {"primary_regime": regime, "point_in_time_only": point_in_time}
        if regime is not None else None,
    }


def window(rows, start: datetime, days: int, *, index: int = 1, every_hours: int = 30, hold_hours: int = 20,
           regimes=REGIMES, seed: int = 1, regime_drift=None):
    """One walk-forward window result: trades back to back on the candles.
    ``regime_drift`` maps a regime to a price drift added to its trades'
    exit (a strategy that works or fails in that regime)."""
    rng = random.Random(seed)
    end = start + timedelta(days=days)
    equity = CAPITAL
    audit = []
    t = start + timedelta(hours=2)
    k = 0
    while t + timedelta(hours=hold_hours) < end:
        exit_time = t + timedelta(hours=hold_hours)
        entry_mkt = _close_at(rows, t)
        exit_mkt = _close_at(rows, exit_time)
        regime = regimes[k % len(regimes)] if regimes else None
        drift = (regime_drift or {}).get(regime, 0.0)
        exit_mkt = exit_mkt * (1 + drift + rng.gauss(0, 0.001))
        row = trade(t, exit_time, entry_mkt, exit_mkt, equity, regime=regime)
        audit.append(row)
        equity += float(row["net_pnl_usd"])
        t = exit_time + timedelta(hours=every_hours - hold_hours)
        k += 1
    return {
        "window": {"index": index, "test_start": start.isoformat(), "test_end": end.isoformat()},
        "strategy": {
            "initial_capital_usd": str(CAPITAL),
            "return_pct": str((equity / CAPITAL - 1) * 100),
            "trade_count": len(audit), "trade_audit": audit,
            "liquidity_model": {"max_volume_participation_pct": "0.10"},
        },
    }


def block_results(start: datetime, *, windows: int = 4, days: int = 90, seed: int = 1, regime_drift=None,
                  every_hours: int = 30):
    rows = candles(start, windows * (days + 8) + 2, seed=seed)
    out = []
    for i in range(windows):
        ws = start + timedelta(days=i * (days + 8))
        out.append(window(rows, ws, days, index=i + 1, seed=seed + i, regime_drift=regime_drift,
                          every_hours=every_hours))
    return out, rows


UTC = timezone.utc
