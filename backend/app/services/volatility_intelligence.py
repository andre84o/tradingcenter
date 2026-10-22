"""Volatility Intelligence v1: under which realized-volatility states a
tested strategy made or lost money.

Research only. The volatility values come from the Quant indicator code
(``quant.quant_volatility_series``: ``volatility_20_pct``, ``atr_14``,
``bollinger_bandwidth_pct``, the same normalization and formulas as the Quant
snapshot), evaluated on closed candles of the strategy's own timeframe.
Nothing here enters the Quant score, an order decision, Risk Guard, PAPER or
LIVE, and no value is a registered strategy feature: the states are labels
for analysing stored test results.

Point in time. Every label of a trade is read from the last candle that had
closed when the trade was entered (``close_time <= entry_time``). The rolling
percentile of a candle ranks its value only against the values of the
candles before it (at most ``PERCENTILE_LOOKBACK_DAYS``, capped at
``MAX_PERCENTILE_LOOKBACK_BARS``); a candle with fewer earlier values than
``min_percentile_observations`` has no percentile and its state is
``unknown``. Later candles never change an earlier label. This is unlike the
walk-forward window regime (``walk_forward.classify_test_window_regime``),
which is a retrospective label of a whole test window and must never be read
as an entry signal; it is not used here.

Realized, not implied. v1 measures realized volatility from candles only.
Implied volatility needs a point-in-time options data source TradingCenter
does not have, so no implied figure is produced or estimated.

Units. ``volatility_20_pct`` is per bar of the timeframe (population standard
deviation of 20 log returns, percent). ``volatility_daily_pct`` and
``volatility_annualized_pct`` scale it by the square root of time (crypto
trades 24/7: 1440 minutes a day, 365 days a year), the same square-root-of-
time normalization the Market Regime Engine uses to compare timeframes.

States per candle:

- ``compressed`` / ``normal`` / ``expanded``: the volatility percentile at or
  below ``COMPRESSED_PERCENTILE``, between, or at or above
  ``EXPANDED_PERCENTILE``; ``unknown`` without a percentile;
- trend ``rising`` / ``falling`` / ``stable``: ``volatility_20_pct`` against
  its value ``VOLATILITY_CHANGE_BARS`` candles earlier (the change rate);
- ``squeeze``: the Bollinger bandwidth percentile at or below
  ``SQUEEZE_PERCENTILE`` (compressed bands).

The existing Market Regime Engine label stored with each trade
(``entry_market_regime.volatility_state``, ``market-regime-v2``, computed at
the decision) is reported next to them, unchanged.

Per group of trades (state, trend, squeeze, market-regime state) the profile
reports net PnL after fees and slippage, costs, win rate, profit factor, mean
and worst trade return (percent of the window equity before the entry), the
realized-PnL drawdown of the group's trades in order, and how many
walk-forward test windows were positive (out-of-sample stability: every test
window is outside its training period). Ratios are only reported from
``MIN_GROUP_TRADES`` trades on; a smaller group is ``INSUFFICIENT_DATA`` and
shows its counts only.
"""

from __future__ import annotations

import json
import math
from bisect import bisect_left, bisect_right, insort
from dataclasses import dataclass
from datetime import datetime, timedelta
from hashlib import sha256
from statistics import median
from typing import Any, Iterable

from app.services.quant import QUANT_VOLATILITY_WARMUPS, quant_volatility_series
from app.services.research_trade_sample import SampleTrade, TradeSample, parse_time

VOLATILITY_INTELLIGENCE_VERSION = "volatility-intelligence-v1"

PERCENTILE_LOOKBACK_DAYS = 90
MAX_PERCENTILE_LOOKBACK_BARS = 10_000
MIN_PERCENTILE_OBSERVATIONS = 30
COMPRESSED_PERCENTILE = 20.0
EXPANDED_PERCENTILE = 80.0
SQUEEZE_PERCENTILE = 20.0
VOLATILITY_CHANGE_BARS = 20
RISING_CHANGE_RATIO = 1.25
FALLING_CHANGE_RATIO = 0.8
MIN_GROUP_TRADES = 10
MINUTES_PER_DAY = 1440
MINUTES_PER_YEAR = 365 * MINUTES_PER_DAY
# A trade whose last closed candle is older than this many bars sits in a
# data gap: its label is unknown rather than stale.
MAX_STALE_BARS = 2

STATES = ("compressed", "normal", "expanded", "unknown")
TRENDS = ("rising", "stable", "falling", "unknown")

AUTHORITY = {
    "research_only": True,
    "decision_effect": "none",
    "quant_score_effect": False,
    "risk_guard_effect": False,
    "paper_mutation": False,
    "live_execution": False,
    "registered_strategy_feature": False,
}


class VolatilityIntelligenceError(ValueError):
    pass


def lookback_bars(interval_minutes: int, days: int = PERCENTILE_LOOKBACK_DAYS) -> int:
    if interval_minutes <= 0:
        raise VolatilityIntelligenceError("interval_minutes must be positive")
    return max(
        MIN_PERCENTILE_OBSERVATIONS,
        min(MAX_PERCENTILE_LOOKBACK_BARS, round(days * MINUTES_PER_DAY / interval_minutes)),
    )


def warmup_bars(interval_minutes: int) -> int:
    """Closed candles needed before the first labelled candle: the
    percentile history plus the indicator warm-up."""
    return lookback_bars(interval_minutes) + max(QUANT_VOLATILITY_WARMUPS.values()) + VOLATILITY_CHANGE_BARS


def rolling_percentile(
    values: list[float | None],
    *,
    lookback: int,
    min_observations: int,
) -> list[float | None]:
    """Percentile rank (0-100) of each value among the values before it.

    Only earlier observations (at most ``lookback`` candles back) take part,
    so a value never depends on a later candle. Ties count half. ``None``
    when the value is missing or fewer than ``min_observations`` earlier
    values exist.
    """
    if lookback <= 0 or min_observations <= 0:
        raise VolatilityIntelligenceError("lookback and min_observations must be positive")
    window: list[float] = []
    out: list[float | None] = []
    for index, value in enumerate(values):
        if value is not None and len(window) >= min_observations:
            below = bisect_left(window, value)
            equal = bisect_right(window, value) - below
            out.append((below + 0.5 * equal) / len(window) * 100.0)
        else:
            out.append(None)
        if value is not None:
            insort(window, value)
        leaving = index - lookback + 1
        if leaving >= 0 and values[leaving] is not None:
            del window[bisect_left(window, values[leaving])]
    return out


def _state(percentile: float | None) -> str:
    if percentile is None:
        return "unknown"
    if percentile <= COMPRESSED_PERCENTILE:
        return "compressed"
    if percentile >= EXPANDED_PERCENTILE:
        return "expanded"
    return "normal"


def _trend(ratio: float | None) -> str:
    if ratio is None:
        return "unknown"
    if ratio >= RISING_CHANGE_RATIO:
        return "rising"
    if ratio <= FALLING_CHANGE_RATIO:
        return "falling"
    return "stable"


@dataclass
class VolatilitySeries:
    """Point-in-time volatility per closed candle of one symbol and
    timeframe. Index ``i`` uses candles ``0..i`` only."""

    symbol: str
    interval_minutes: int
    close_times: list[datetime]
    rows: list[dict[str, Any]]
    lookback_bars: int
    gaps: int

    def at(self, when: datetime) -> dict[str, Any] | None:
        """The observation of the last candle closed at or before ``when``;
        None when there is none or it is older than ``MAX_STALE_BARS``."""
        index = bisect_right(self.close_times, when) - 1
        if index < 0:
            return None
        if when - self.close_times[index] > timedelta(minutes=self.interval_minutes * MAX_STALE_BARS):
            return None
        return self.rows[index]

    def latest(self) -> dict[str, Any] | None:
        return self.rows[-1] if self.rows else None

    def between(self, start: datetime | None, end: datetime | None) -> list[dict[str, Any]]:
        lo = 0 if start is None else bisect_right(self.close_times, start)
        hi = len(self.rows) if end is None else bisect_right(self.close_times, end)
        return self.rows[lo:hi]


def _round(value: float | None, digits: int = 6) -> float | None:
    return None if value is None or not math.isfinite(value) else round(value, digits)


def build_volatility_series(
    candles: list[dict[str, Any]],
    *,
    symbol: str,
    interval_minutes: int,
    percentile_lookback_days: int = PERCENTILE_LOOKBACK_DAYS,
) -> VolatilitySeries:
    """Point-in-time realized-volatility observations of closed candles."""
    if interval_minutes <= 0:
        raise VolatilityIntelligenceError("interval_minutes must be positive")
    series = quant_volatility_series(candles)
    lookback = lookback_bars(interval_minutes, percentile_lookback_days)
    min_obs = max(MIN_PERCENTILE_OBSERVATIONS, lookback // 2)
    volatility = series["volatility_20_pct"]
    bandwidth = series["bollinger_bandwidth_pct"]
    vol_percentile = rolling_percentile(volatility, lookback=lookback, min_observations=min_obs)
    band_percentile = rolling_percentile(bandwidth, lookback=lookback, min_observations=min_obs)
    step = timedelta(minutes=interval_minutes)
    daily = math.sqrt(MINUTES_PER_DAY / interval_minutes)
    yearly = math.sqrt(MINUTES_PER_YEAR / interval_minutes)
    close_times: list[datetime] = []
    rows: list[dict[str, Any]] = []
    gaps = 0
    for index, open_time in enumerate(series["open_time"]):
        if index and open_time - series["open_time"][index - 1] != step:
            gaps += 1
        close_time = open_time + step
        vol = volatility[index]
        earlier = volatility[index - VOLATILITY_CHANGE_BARS] if index >= VOLATILITY_CHANGE_BARS else None
        ratio = vol / earlier if vol is not None and earlier else None
        close_times.append(close_time)
        rows.append({
            "close_time": close_time.isoformat(),
            "volatility_20_pct": _round(vol),
            "volatility_daily_pct": _round(vol * daily if vol is not None else None),
            "volatility_annualized_pct": _round(vol * yearly if vol is not None else None),
            "atr_pct": _round(series["atr_pct"][index]),
            "bollinger_bandwidth_pct": _round(bandwidth[index]),
            "volatility_percentile": _round(vol_percentile[index], 2),
            "bandwidth_percentile": _round(band_percentile[index], 2),
            "volatility_change_ratio": _round(ratio),
            "state": _state(vol_percentile[index]),
            "trend": _trend(ratio),
            "squeeze": (
                band_percentile[index] <= SQUEEZE_PERCENTILE
                if band_percentile[index] is not None
                else None
            ),
        })
    return VolatilitySeries(
        symbol=symbol,
        interval_minutes=interval_minutes,
        close_times=close_times,
        rows=rows,
        lookback_bars=lookback,
        gaps=gaps,
    )


def classify_trade(trade: SampleTrade, series: VolatilitySeries) -> dict[str, Any]:
    """The point-in-time volatility labels of one trade at its entry."""
    observation = series.at(trade.entry_time)
    regime = trade.entry_market_regime or {}
    market_state = str(regime.get("volatility_state") or "unknown")
    if market_state not in STATES:
        market_state = "unknown"
    squeeze = (observation or {}).get("squeeze")
    return {
        "state": (observation or {}).get("state") or "unknown",
        "trend": (observation or {}).get("trend") or "unknown",
        "squeeze": "squeeze" if squeeze is True else "no_squeeze" if squeeze is False else "unknown",
        "market_regime_volatility_state": market_state,
        "as_of_close_time": (observation or {}).get("close_time"),
    }


def _drawdown_usd(pnls: Iterable[float]) -> float:
    peak = equity = worst = 0.0
    for pnl in pnls:
        equity += pnl
        peak = max(peak, equity)
        worst = max(worst, peak - equity)
    return worst


def group_metrics(
    trades: list[SampleTrade],
    *,
    min_trades: int = MIN_GROUP_TRADES,
) -> dict[str, Any]:
    """Facts of a group of real trades; ratios only from ``min_trades`` on."""
    ordered = sorted(trades, key=lambda t: (t.entry_time, t.window_index, t.sequence))
    net = sum(t.net_pnl_usd for t in ordered)
    gross = sum(t.gross_pnl_usd for t in ordered)
    costs = sum(t.costs_usd for t in ordered)
    wins = sum(1 for t in ordered if t.net_pnl_usd > 0)
    by_window: dict[int, float] = {}
    for trade in ordered:
        by_window[trade.window_index] = by_window.get(trade.window_index, 0.0) + trade.net_pnl_usd
    out: dict[str, Any] = {
        "status": "READY" if len(ordered) >= min_trades else "INSUFFICIENT_DATA",
        "trades": len(ordered),
        "wins": wins,
        "losses": len(ordered) - wins,
        "net_pnl_usd": round(net, 8),
        "gross_pnl_usd": round(gross, 8),
        "fees_and_slippage_usd": round(costs, 8),
        "windows_with_trades": len(by_window),
        "positive_windows": sum(1 for value in by_window.values() if value > 0),
    }
    if len(ordered) < min_trades:
        return out
    returns = [t.return_fraction * 100.0 for t in ordered]
    gross_profit = sum(t.net_pnl_usd for t in ordered if t.net_pnl_usd > 0)
    gross_loss = -sum(t.net_pnl_usd for t in ordered if t.net_pnl_usd < 0)
    out.update({
        "win_rate_pct": round(wins * 100.0 / len(ordered), 4),
        "profit_factor": round(gross_profit / gross_loss, 6) if gross_loss > 0 else None,
        "mean_trade_return_pct": round(sum(returns) / len(returns), 6),
        "median_trade_return_pct": round(median(returns), 6),
        "worst_trade_return_pct": round(min(returns), 6),
        "expectancy_usd": round(net / len(ordered), 8),
        "realized_drawdown_usd": round(_drawdown_usd(t.net_pnl_usd for t in ordered), 8),
        "cost_share_of_gross_pnl": round(costs / abs(gross), 6) if gross else None,
        "positive_window_share": round(out["positive_windows"] / len(by_window), 4) if by_window else None,
    })
    return out


def _grouped(
    trades: list[SampleTrade],
    labels: list[dict[str, Any]],
    key: str,
    order: Iterable[str],
    *,
    min_trades: int,
) -> dict[str, Any]:
    buckets: dict[str, list[SampleTrade]] = {}
    for trade, label in zip(trades, labels):
        buckets.setdefault(str(label[key]), []).append(trade)
    names = [name for name in order if name in buckets] + sorted(set(buckets) - set(order))
    return {name: group_metrics(buckets[name], min_trades=min_trades) for name in names}


def _verdicts(groups: dict[str, Any]) -> tuple[list[str], list[str]]:
    worked, failed = [], []
    for name, row in groups.items():
        if name == "unknown" or row["status"] != "READY":
            continue
        share = row.get("positive_window_share")
        if row["net_pnl_usd"] > 0 and (share is None or share >= 0.5):
            worked.append(name)
        elif row["net_pnl_usd"] <= 0:
            failed.append(name)
    return worked, failed


def market_state_share(series: VolatilitySeries, windows: list[Any]) -> dict[str, Any]:
    """How the test windows' candles were spread over the states (the
    market's own volatility, independent of the strategy's trades)."""
    counts = {name: 0 for name in STATES}
    total = 0
    for window in windows:
        for row in series.between(window.test_start, window.test_end):
            counts[row["state"]] += 1
            total += 1
    return {
        "candles": total,
        "share": {name: round(count / total, 4) for name, count in counts.items()} if total else None,
    }


def candle_digest(candles: list[dict[str, Any]]) -> dict[str, Any]:
    digest = sha256()
    for row in candles:
        digest.update(f"{row.get('open_time')}|{row.get('high')}|{row.get('low')}|{row.get('close')}\n".encode())
    return {
        "count": len(candles),
        "first_open_time": str(candles[0].get("open_time")) if candles else None,
        "last_open_time": str(candles[-1].get("open_time")) if candles else None,
        "sha256": digest.hexdigest(),
    }


def trade_digest(sample: TradeSample) -> str:
    digest = sha256()
    for trade in sample.trades:
        digest.update(
            f"{trade.window_index}|{trade.entry_time.isoformat()}|{trade.exit_time.isoformat()}|"
            f"{trade.net_pnl_usd!r}|{trade.costs_usd!r}\n".encode()
        )
    digest.update(json.dumps(sample.issues, sort_keys=True, default=str).encode())
    return digest.hexdigest()


def fingerprint(payload: dict[str, Any]) -> str:
    return sha256(json.dumps(payload, sort_keys=True, separators=(",", ":"), default=str).encode()).hexdigest()


def parameters() -> dict[str, Any]:
    return {
        "percentile_lookback_days": PERCENTILE_LOOKBACK_DAYS,
        "max_percentile_lookback_bars": MAX_PERCENTILE_LOOKBACK_BARS,
        "min_percentile_observations": MIN_PERCENTILE_OBSERVATIONS,
        "compressed_percentile": COMPRESSED_PERCENTILE,
        "expanded_percentile": EXPANDED_PERCENTILE,
        "squeeze_percentile": SQUEEZE_PERCENTILE,
        "volatility_change_bars": VOLATILITY_CHANGE_BARS,
        "rising_change_ratio": RISING_CHANGE_RATIO,
        "falling_change_ratio": FALLING_CHANGE_RATIO,
        "min_group_trades": MIN_GROUP_TRADES,
        "max_stale_bars": MAX_STALE_BARS,
        "warmups": dict(QUANT_VOLATILITY_WARMUPS),
    }


def build_volatility_profile(
    *,
    experiment: dict[str, Any],
    sample: TradeSample,
    candles: list[dict[str, Any]],
    interval_minutes: int,
    candle_source: dict[str, Any] | None = None,
    min_trades: int = MIN_GROUP_TRADES,
) -> dict[str, Any]:
    """The volatility profile of one stored experiment (one symbol)."""
    symbol = str(experiment.get("symbol") or "")
    base = {
        "version": VOLATILITY_INTELLIGENCE_VERSION,
        "experiment_id": str(experiment.get("id")),
        "symbol": symbol,
        "timeframe_minutes": interval_minutes,
        "evaluation_start": _iso(experiment.get("evaluation_start")),
        "evaluation_end": _iso(experiment.get("evaluation_end")),
        "volatility_kind": "realized",
        "implied_volatility": {
            "included": False,
            "reason": "no point-in-time options data source",
        },
        "parameters": parameters(),
        "candle_source": dict(candle_source or {}),
        "candles": candle_digest(candles),
        "trade_sample": {"issues": sample.issues, "trade_count": len(sample.trades)},
        "authority": dict(AUTHORITY),
    }
    base["input_fingerprint"] = fingerprint({
        "version": VOLATILITY_INTELLIGENCE_VERSION,
        "parameters": base["parameters"],
        "experiment_id": base["experiment_id"],
        "timeframe_minutes": interval_minutes,
        "candles": base["candles"],
        "trades": trade_digest(sample),
        "min_trades": min_trades,
    })
    if not sample.usable:
        return {**base, "status": "INSUFFICIENT_DATA", "reasons": [i["code"] for i in sample.fatal] or ["no_windows"]}
    if not candles:
        return {**base, "status": "INSUFFICIENT_DATA", "reasons": ["no_candles"]}
    try:
        series = build_volatility_series(candles, symbol=symbol, interval_minutes=interval_minutes)
    except Exception as exc:  # noqa: BLE001 - malformed candles are a data problem
        return {**base, "status": "INSUFFICIENT_DATA", "reasons": [f"invalid_candles: {type(exc).__name__}"]}
    trades = sorted(sample.trades, key=lambda t: (t.entry_time, t.window_index, t.sequence))
    labels = [classify_trade(trade, series) for trade in trades]
    by_state = _grouped(trades, labels, "state", STATES, min_trades=min_trades)
    by_trend = _grouped(trades, labels, "trend", TRENDS, min_trades=min_trades)
    by_squeeze = _grouped(trades, labels, "squeeze", ("squeeze", "no_squeeze", "unknown"), min_trades=min_trades)
    by_market = _grouped(trades, labels, "market_regime_volatility_state", STATES, min_trades=min_trades)
    overall = group_metrics(trades, min_trades=min_trades)
    worked, failed = _verdicts(by_state)
    comparison = {}
    if overall.get("mean_trade_return_pct") is not None:
        for name, row in by_state.items():
            if row.get("mean_trade_return_pct") is not None:
                comparison[name] = {
                    "mean_trade_return_minus_all_pct": round(
                        row["mean_trade_return_pct"] - overall["mean_trade_return_pct"], 6
                    ),
                    "share_of_trades": round(row["trades"] / overall["trades"], 4),
                }
    labelled = sum(1 for label in labels if label["state"] != "unknown")
    status = "READY" if overall["status"] == "READY" and labelled >= min_trades else "INSUFFICIENT_DATA"
    windows = [w for w in sample.windows if w.test_start is not None]
    return {
        **base,
        "status": status,
        "reasons": [] if status == "READY" else (
            ["too_few_trades"] if overall["status"] != "READY" else ["too_few_labelled_trades"]
        ),
        "series": {
            "candles": len(series.rows),
            "gaps": series.gaps,
            "percentile_lookback_bars": series.lookback_bars,
            "percentile_lookback_days_effective": round(series.lookback_bars * interval_minutes / MINUTES_PER_DAY, 3),
        },
        "period_end_observation": series.latest(),
        "market_state_share": market_state_share(series, windows),
        "overall": overall,
        "labelled_trades": labelled,
        "by_state": by_state,
        "by_trend": by_trend,
        "by_squeeze": by_squeeze,
        "by_market_regime_volatility_state": by_market,
        "comparison_to_all_trades": comparison,
        "states_worked": worked if status == "READY" else [],
        "states_failed": failed if status == "READY" else [],
        "window_count": len(sample.windows),
    }


def current_volatility(
    candles: list[dict[str, Any]],
    *,
    symbol: str,
    interval_minutes: int,
) -> dict[str, Any]:
    """The latest point-in-time observation of stored closed candles."""
    series = build_volatility_series(candles, symbol=symbol, interval_minutes=interval_minutes)
    return {
        "version": VOLATILITY_INTELLIGENCE_VERSION,
        "symbol": symbol,
        "timeframe_minutes": interval_minutes,
        "observation": series.latest(),
        "candles": len(series.rows),
        "gaps": series.gaps,
        "authority": dict(AUTHORITY),
    }


def _iso(value: Any) -> str | None:
    parsed = parse_time(value) if value is not None else None
    return parsed.isoformat() if parsed else None


def summary_for_learning(report: dict[str, Any]) -> dict[str, Any]:
    """What Strategy Lab Learning keeps of a profile: the states and a
    reference to the stored report (never the holdout, see the caller)."""
    return {
        "report_id": report.get("id"),
        "experiment_id": report.get("experiment_id"),
        "version": report.get("version") or report.get("report_version"),
        "input_fingerprint": report.get("input_fingerprint"),
        "status": report.get("status"),
        "states_worked": list(report.get("states_worked") or []),
        "states_failed": list(report.get("states_failed") or []),
    }


__all__ = [
    "AUTHORITY",
    "VOLATILITY_INTELLIGENCE_VERSION",
    "VolatilitySeries",
    "build_volatility_profile",
    "build_volatility_series",
    "classify_trade",
    "current_volatility",
    "group_metrics",
    "lookback_bars",
    "rolling_percentile",
    "summary_for_learning",
    "warmup_bars",
]
