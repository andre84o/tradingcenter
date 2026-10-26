"""Versioned feature providers for futures research strategies.

A provider computes features the Quant snapshot does not have (another
EMA length, an EMA's value some bars back, the closed candle's high,
another symbol's regime) from the same closed research candles, and
``futures_signals`` puts them into the base-interval snapshot before the
rules are evaluated. The rule evaluation reads a feature that is in the
snapshot as it is, so the rules compare them like any Quant feature.

``bear-rally-features-v1`` (Bear Rally Short, 1d; the owner's choice of
2026-10-26, from the VPS session's offline study):

* ``bear_rally_coin_regime``: close < EMA(L) and EMA(L) < EMA(L) of
  ``slope_bars`` candles earlier, on the symbol's own daily candles;
* ``bear_rally_market_regime``: the same on ``market_symbol`` (BTC/USD),
  the daily candle with the same open time (BTC/USD itself: its own);
* ``bear_rally_rejected_at_ema50``: high >= EMA(50) and close < EMA(50)
  on the candle just closed (a rejected rally);
* ``bear_rally_exit_above_ema20``: close > EMA(20), except on a candle
  where all three entry features hold. The rule evaluation lets a holding
  exit win over an entry on the same candle, and a rejected rally often
  closes above EMA20, so without the exception no position would ever open
  (the study checks the exit from the candle after the entry). A new entry
  signal while a position is open therefore keeps it instead of closing and
  reopening at about the same price;
* the numbers behind them (``bear_rally_ema``, ``bear_rally_ema_lag``,
  ``bear_rally_ema50``, ``bear_rally_market_close``,
  ``bear_rally_market_ema``, ``bear_rally_market_ema_lag``) for audit.

EMAs are ``ewm(span=L, adjust=False)`` over every loaded closed candle,
Quant's formula, from the first loaded candle on. EMA(L) counts once L
candles exist, its lagged value ``slope_bars`` candles later, EMA(50) once
50 exist; until then, and when the market symbol has no candle with the
same open time, a feature is None: the rule is unknown, so no entry. Research only: no PAPER, Risk Guard or LIVE
authority.
"""
from __future__ import annotations

from collections.abc import Mapping, Sequence
from typing import Any

import pandas as pd

BEAR_RALLY_FEATURES_V1 = "bear-rally-features-v1"
_PROVIDER_KEYS = {"version", "timeframe_minutes", "ema_length", "slope_bars", "market_symbol"}
_MARKET_SYMBOLS = ("BTC/USD",)
BEAR_RALLY_FEATURES = (
    "bear_rally_coin_regime",
    "bear_rally_market_regime",
    "bear_rally_rejected_at_ema50",
    "bear_rally_exit_above_ema20",
)


class FeatureProviderInvalid(ValueError):
    pass


def feature_provider_for_genome(genome: Mapping[str, Any]) -> dict[str, Any] | None:
    """The genome's ``research_feature_provider``, validated; None without one."""
    raw = genome.get("research_feature_provider")
    if raw is None:
        return None
    if not isinstance(raw, Mapping) or raw.get("version") != BEAR_RALLY_FEATURES_V1:
        raise FeatureProviderInvalid("version")
    unknown = set(raw) - _PROVIDER_KEYS
    if unknown:
        raise FeatureProviderInvalid(",".join(sorted(unknown)))
    values = {}
    for key, low, high in (("timeframe_minutes", 1440, 1440), ("ema_length", 20, 300),
                           ("slope_bars", 1, 100)):
        value = raw.get(key)
        if isinstance(value, bool) or not isinstance(value, int) or not low <= value <= high:
            raise FeatureProviderInvalid(key)
        values[key] = value
    if raw.get("market_symbol") not in _MARKET_SYMBOLS:
        raise FeatureProviderInvalid("market_symbol")
    return {"version": BEAR_RALLY_FEATURES_V1, **values, "market_symbol": raw["market_symbol"]}


def _series(rows: Sequence[Mapping[str, Any]]) -> tuple[list[Any], pd.Series, pd.Series]:
    """Open times (the rows' own objects), highs and closes, oldest first,
    one candle per open time."""
    by_time = {row["open_time"]: row for row in rows}
    times = sorted(by_time)
    highs = pd.Series([float(by_time[t]["high"]) for t in times], dtype="float64")
    closes = pd.Series([float(by_time[t]["close"]) for t in times], dtype="float64")
    return times, highs, closes


def _ema(closes: pd.Series, length: int, warm: int) -> pd.Series:
    ema = closes.ewm(span=length, adjust=False).mean()
    ema[pd.Series(range(len(closes))) < warm] = float("nan")
    return ema


def _below_and_falling(close: Any, ema: Any, ema_lag: Any) -> bool | None:
    if close is None or ema is None or ema_lag is None:
        return None
    return bool(close < ema and ema < ema_lag)


def _value(series: pd.Series, index: int) -> float | None:
    value = series.iloc[index]
    return None if pd.isna(value) else float(value)


def bear_rally_features(
    provider: Mapping[str, Any],
    *,
    rows: Sequence[Mapping[str, Any]],
    market_rows: Sequence[Mapping[str, Any]] | None,
) -> dict[Any, dict[str, Any]]:
    """The features of every closed daily candle, keyed by its open time."""
    length, lag = provider["ema_length"], provider["slope_bars"]
    times, highs, closes = _series(rows)
    if not times:
        return {}
    # EMA(L) is used once L candles exist; its lagged value lag candles later.
    ema = _ema(closes, length, length - 1)
    ema_lag = ema.shift(lag)
    ema50 = _ema(closes, 50, 49)
    ema20 = _ema(closes, 20, 19)
    market: dict[Any, tuple[float, float | None, float | None]] = {}
    if market_rows:
        m_times, _, m_closes = _series(market_rows)
        m_ema = _ema(m_closes, length, length - 1)
        m_lag = m_ema.shift(lag)
        market = {t: (float(m_closes.iloc[i]), _value(m_ema, i), _value(m_lag, i))
                  for i, t in enumerate(m_times)}
    out: dict[Any, dict[str, Any]] = {}
    for i, t in enumerate(times):
        close, high = float(closes.iloc[i]), float(highs.iloc[i])
        e, e_lag, e50, e20 = (_value(ema, i), _value(ema_lag, i), _value(ema50, i),
                              _value(ema20, i))
        m = market.get(t)
        coin = _below_and_falling(close, e, e_lag)
        market_regime = None if m is None else _below_and_falling(*m)
        rejected = None if e50 is None else bool(high >= e50 and close < e50)
        entry = coin is True and market_regime is True and rejected is True
        out[t] = {
            "bear_rally_coin_regime": coin,
            "bear_rally_market_regime": market_regime,
            "bear_rally_rejected_at_ema50": rejected,
            "bear_rally_exit_above_ema20": (
                None if e20 is None else bool(close > e20 and not entry)),
            "bear_rally_ema": e,
            "bear_rally_ema_lag": e_lag,
            "bear_rally_ema50": e50,
            "bear_rally_ema20": e20,
            "bear_rally_market_close": None if m is None else m[0],
            "bear_rally_market_ema": None if m is None else m[1],
            "bear_rally_market_ema_lag": None if m is None else m[2],
        }
    return out
