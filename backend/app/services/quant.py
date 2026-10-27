from datetime import datetime, timedelta, timezone
from typing import Any

import numpy as np
import pandas as pd

from app.services.clock import utc_now
from app.services.market_structure import (
    compute_market_structure,
    extract_confirmed_pivots,
)
from app.services.price_action import compute_price_action_features


class QuantComputationError(ValueError):
    pass


_REQUIRED_CANDLE_FIELDS = {
    "open_time",
    "open",
    "high",
    "low",
    "close",
    "vwap",
    "volume_base",
}
_NUMERIC_CANDLE_FIELDS = (
    "open",
    "high",
    "low",
    "close",
    "vwap",
    "volume_base",
)


def _clip(
    value: float,
    lower: float = -1.0,
    upper: float = 1.0,
) -> float:
    return float(np.clip(value, lower, upper))


def _clean_number(value: float, name: str) -> float:
    if not np.isfinite(value):
        raise QuantComputationError(f"{name} is not finite")
    return float(value)


def _rsi_gains_losses(close: pd.Series) -> tuple[pd.Series, pd.Series]:
    """Per-candle gains and losses of ``close`` (the first is NaN). The
    element-wise steps run in numpy: the same IEEE operations as
    ``diff().clip()``, without pandas' per-call overhead."""
    values = close.to_numpy(dtype=float)
    delta = np.empty_like(values)
    delta[:1] = np.nan
    np.subtract(values[1:], values[:-1], out=delta[1:])
    gains = np.where(delta < 0, 0.0, delta)
    losses = -np.where(delta > 0, 0.0, delta)
    return pd.Series(gains, index=close.index), pd.Series(losses, index=close.index)


def _rsi_from_gains_losses(gains: pd.Series, losses: pd.Series, period: int) -> pd.Series:
    if period < 2:
        raise ValueError("RSI period must be at least 2")
    avg_gain = gains.ewm(alpha=1 / period, adjust=False, min_periods=period).mean().to_numpy()
    avg_loss = losses.ewm(alpha=1 / period, adjust=False, min_periods=period).mean().to_numpy()
    with np.errstate(divide="ignore", invalid="ignore"):
        rs = avg_gain / np.where(avg_loss == 0, np.nan, avg_loss)
        series = 100.0 - (100.0 / (1.0 + rs))
    series = np.where(avg_loss != 0, series, np.where(avg_gain > 0, 100.0, 50.0))
    return pd.Series(series, index=gains.index, dtype=float)


def _rsi_series(close: pd.Series, period: int) -> pd.Series:
    if period < 2:
        raise ValueError("RSI period must be at least 2")
    gains, losses = _rsi_gains_losses(close)
    return _rsi_from_gains_losses(gains, losses, period)



def _rsi_14_series(close: pd.Series) -> pd.Series:
    return _rsi_series(close, 14)

def _rsi_14(close: pd.Series) -> float:
    series = _rsi_14_series(close)
    return float(series.iloc[-1])


def _bollinger_bands(
    close: pd.Series,
) -> tuple[pd.Series, pd.Series, pd.Series]:
    middle = close.rolling(window=20, min_periods=20).mean()
    std = close.rolling(window=20, min_periods=20).std(ddof=0)
    return middle, middle + std * 2.0, middle - std * 2.0


def _true_range_series(
    high: pd.Series,
    low: pd.Series,
    close: pd.Series,
) -> pd.Series:
    previous_close = close.shift(1)
    return pd.concat(
        [
            high - low,
            (high - previous_close).abs(),
            (low - previous_close).abs(),
        ],
        axis=1,
    ).max(axis=1)


def _atr_14_series(
    high: pd.Series,
    low: pd.Series,
    close: pd.Series,
) -> pd.Series:
    """Wilder-style ATR(14) on closed candles (EWM alpha 1/14)."""
    true_range = _true_range_series(high, low, close)
    return true_range.ewm(
        alpha=1 / 14,
        adjust=False,
        min_periods=14,
    ).mean()


def _log_returns(close: pd.Series) -> pd.Series:
    return np.log(close / close.shift(1))


def _dmi_14_series(
    high: pd.Series,
    low: pd.Series,
    close: pd.Series,
) -> tuple[pd.Series, pd.Series, pd.Series]:
    """Wilder ADX(14): 14 smoothed TR/DM periods, then 14 DX values.

    The values are written into float64 arrays and wrapped as Series once:
    a per-element ``Series.iloc[i] = ...`` went through pandas' indexing
    machinery on every step and was about half of a quant snapshot's cost
    (the futures research signal pass computes one per evaluation point).
    Same arithmetic in the same order, so the result is bit-identical."""
    period = 14
    size = len(close)
    result_values = np.full(size, np.nan, dtype=float)
    plus_values = np.full(size, np.nan, dtype=float)
    minus_values = np.full(size, np.nan, dtype=float)

    def wrap() -> tuple[pd.Series, pd.Series, pd.Series]:
        return (
            pd.Series(result_values, index=close.index, dtype=float),
            pd.Series(plus_values, index=close.index, dtype=float),
            pd.Series(minus_values, index=close.index, dtype=float),
        )

    if size < period + 1:
        return wrap()

    highs = high.to_numpy(dtype=float)
    lows = low.to_numpy(dtype=float)
    closes = close.to_numpy(dtype=float)
    up = np.diff(highs)
    down = -np.diff(lows)
    plus_dm = np.where((up > down) & (up > 0), up, 0.0)
    minus_dm = np.where((down > up) & (down > 0), down, 0.0)
    tr = np.maximum.reduce((
        highs[1:] - lows[1:],
        np.abs(highs[1:] - closes[:-1]),
        np.abs(lows[1:] - closes[:-1]),
    ))

    smoothed_tr = float(tr[:period].sum())
    smoothed_plus = float(plus_dm[:period].sum())
    smoothed_minus = float(minus_dm[:period].sum())
    dx: list[float] = []
    for i in range(period, size):
        if i > period:
            smoothed_tr += float(tr[i - 1]) - smoothed_tr / period
            smoothed_plus += float(plus_dm[i - 1]) - smoothed_plus / period
            smoothed_minus += float(minus_dm[i - 1]) - smoothed_minus / period
        if smoothed_tr > 0:
            plus_values[i] = 100.0 * smoothed_plus / smoothed_tr
            minus_values[i] = 100.0 * smoothed_minus / smoothed_tr
        else:
            plus_values[i] = 0.0
            minus_values[i] = 0.0
        # Both DI values share the same TR denominator; it cancels in DX.
        di_sum = smoothed_plus + smoothed_minus
        dx.append(
            100.0 * abs(smoothed_plus - smoothed_minus) / di_sum
            if smoothed_tr > 0 and di_sum > 0
            else 0.0
        )
        if len(dx) == period:
            result_values[i] = sum(dx) / period
        elif len(dx) > period:
            result_values[i] = (
                (float(result_values[i - 1]) * (period - 1) + dx[-1])
                / period
            )
    return wrap()


def _adx_14_series(high: pd.Series, low: pd.Series, close: pd.Series) -> pd.Series:
    return _dmi_14_series(high, low, close)[0]


def _choppiness_14_series(
    high: pd.Series,
    low: pd.Series,
    close: pd.Series,
) -> pd.Series:
    """Choppiness Index(14) on closed candles, 0..100.

    100 * log10(sum of the last 14 true ranges / (14-bar highest high -
    14-bar lowest low)) / log10(14). The first true range needs a previous
    close, so the first value is at the 15th candle; a flat 14-bar range
    has no defined value (NaN), never a synthetic one.
    """
    true_range = _true_range_series(high, low, close)
    true_range.iloc[:1] = np.nan
    tr_sum = true_range.rolling(window=14, min_periods=14).sum()
    span = (
        high.rolling(window=14, min_periods=14).max()
        - low.rolling(window=14, min_periods=14).min()
    )
    ratio = tr_sum / span.where(span > 0)
    return 100.0 * np.log10(ratio) / np.log10(14)


def _sma_200_series(close: pd.Series) -> pd.Series:
    """Simple 200-bar moving average of closes; NaN before 200 bars."""
    return close.rolling(window=200, min_periods=200).mean()


QUANT_RESEARCH_FEATURE_WARMUPS = {
    "bollinger_bandwidth_pct": 20,
    "ema_50_distance_pct": 50,
    "ema_50": 50,
    "adx_14": 28,
    "plus_di_14": 15,
    "minus_di_14": 15,
    "ema_20": 20,
    "rsi_7": 8,
    "rsi_9": 10,
    "rsi_10": 11,
    "rsi_12": 13,
    "choppiness_14": 15,
    # SMA 200 (owner decision 2026-10-27: SMA 200 replaces EMA 200 in new
    # strategy versions; EMA 200 stays for every existing one).
    "sma_200": 200,
    "sma_200_distance_pct": 200,
}


def quant_research_feature_series(
    candles: list[dict[str, Any]],
    feature: str,
) -> list[float | None] | None:
    """Point-in-time Quant-derived values for rolling research features.

    Use the same indicator implementations as Quant snapshots. Unsupported
    contextual features are not manufactured from OHLC data.
    """
    warmup = QUANT_RESEARCH_FEATURE_WARMUPS.get(feature)
    if warmup is None:
        return None
    close = pd.to_numeric(
        pd.Series([row.get("close") for row in candles]), errors="coerce"
    )
    if feature == "bollinger_bandwidth_pct":
        middle, upper, lower = _bollinger_bands(close)
        result = (upper - lower) / middle.where(middle > 0) * 100.0
    elif feature in {"rsi_7", "rsi_9", "rsi_10", "rsi_12"}:
        result = _rsi_series(close, int(feature.split("_")[1]))
    elif feature == "ema_20":
        result = close.ewm(span=20, adjust=False).mean()
    elif feature in {"ema_50", "ema_50_distance_pct"}:
        ema = close.ewm(span=50, adjust=False).mean()
        result = (
            ema
            if feature == "ema_50"
            else (close - ema) / ema.where(ema > 0) * 100.0
        )
    elif feature in {"sma_200", "sma_200_distance_pct"}:
        sma = _sma_200_series(close)
        result = (
            sma
            if feature == "sma_200"
            else (close - sma) / sma.where(sma > 0) * 100.0
        )
    else:
        high = pd.to_numeric(
            pd.Series([row.get("high") for row in candles]), errors="coerce"
        )
        low = pd.to_numeric(
            pd.Series([row.get("low") for row in candles]), errors="coerce"
        )
        if feature == "choppiness_14":
            result = _choppiness_14_series(high, low, close)
        else:
            adx, plus_di, minus_di = _dmi_14_series(high, low, close)
            result = {"adx_14": adx, "plus_di_14": plus_di, "minus_di_14": minus_di}[feature]
    result.iloc[:warmup - 1] = np.nan
    return [
        float(value) if pd.notna(value) and np.isfinite(value) else None
        for value in result
    ]


def prepare_quant_frame(
    candles: list[dict[str, Any]],
) -> pd.DataFrame:
    """Normalize a candle sequence once for repeated Quant snapshots.

    The returned frame has the same normalization semantics used by
    compute_quant_snapshot: invalid rows are dropped, timestamps are sorted,
    duplicate open times keep the last row and OHLC/VWAP/volume values are
    numeric. Historical backtests can prepare one frame per timeframe and
    slice it repeatedly instead of rebuilding the same pandas representation
    for every evaluation point.
    """

    if not candles:
        raise QuantComputationError("No candles supplied")

    frame = pd.DataFrame(candles).copy()
    missing = _REQUIRED_CANDLE_FIELDS.difference(frame.columns)
    if missing:
        raise QuantComputationError(
            f"Missing candle fields: {', '.join(sorted(missing))}"
        )

    frame["open_time"] = pd.to_datetime(
        frame["open_time"],
        utc=True,
        errors="coerce",
        format="mixed",
    )

    for column in _NUMERIC_CANDLE_FIELDS:
        frame[column] = pd.to_numeric(
            frame[column],
            errors="coerce",
        )

    return (
        frame.dropna(subset=list(_REQUIRED_CANDLE_FIELDS))
        .sort_values("open_time")
        .drop_duplicates(subset=["open_time"], keep="last")
    )


# Closed candles before each volatility value is used. volatility_20_pct
# needs 20 log returns (21 closes) and the Bollinger bandwidth 20 closes.
# ATR(14) is an EWM whose value depends on where its history starts, so it is
# only used after 4 x 14 candles, when the start weighs less than 2 %.
QUANT_VOLATILITY_WARMUPS = {
    "volatility_20_pct": 21,
    "atr_14": 56,
    "bollinger_bandwidth_pct": 20,
}


def quant_volatility_series(
    candles: list[dict[str, Any]],
) -> dict[str, list[Any]]:
    """Point-in-time realized-volatility values for every closed candle.

    Research only (Volatility Intelligence): the same normalization
    (``prepare_quant_frame``) and the same indicator code as the Quant
    snapshot (``_log_returns``, ``_atr_14_series``, ``_bollinger_bands``),
    evaluated at each candle on that candle and its predecessors only. A
    value inside its warm-up (``QUANT_VOLATILITY_WARMUPS``) is ``None``.
    Units: ``volatility_20_pct`` is the population standard deviation of
    the last 20 per-bar log returns in percent of one bar of the candles'
    own timeframe; ``atr_pct`` is ATR(14) in percent of the close; the
    bandwidth is (upper - lower) / middle in percent. Nothing here enters
    the Quant score.
    """
    frame = prepare_quant_frame(candles)
    close = frame["close"].astype(float)
    high = frame["high"].astype(float)
    low = frame["low"].astype(float)

    returns = _log_returns(close).to_numpy(dtype=float)
    volatility = np.full(len(close), np.nan)
    window = QUANT_VOLATILITY_WARMUPS["volatility_20_pct"] - 1
    if len(returns) > window:
        # Same statistic as the snapshot: population std (ddof=0) of the
        # last 20 log returns, evaluated at every candle.
        trailing = np.lib.stride_tricks.sliding_window_view(
            returns[1:], window
        )
        volatility[window:] = trailing.std(axis=1, ddof=0) * 100.0

    atr = _atr_14_series(high, low, close).to_numpy(dtype=float)
    atr[: QUANT_VOLATILITY_WARMUPS["atr_14"] - 1] = np.nan
    middle, upper, lower = _bollinger_bands(close)
    bandwidth = (
        (upper - lower) / middle.where(middle > 0) * 100.0
    ).to_numpy(dtype=float)
    close_values = close.to_numpy(dtype=float)
    atr_pct = np.where(close_values > 0, atr / close_values * 100.0, np.nan)

    def clean(values: np.ndarray) -> list[float | None]:
        return [
            float(value) if np.isfinite(value) else None
            for value in values
        ]

    return {
        "open_time": [
            value.to_pydatetime() for value in frame["open_time"]
        ],
        "close": clean(close_values),
        "volatility_20_pct": clean(volatility),
        "atr_14": clean(atr),
        "atr_pct": clean(atr_pct),
        "bollinger_bandwidth_pct": clean(bandwidth),
    }


# Display warm-ups for the chart series (bars needed before a value is
# shown). EMA uses ewm(span, adjust=False) like the snapshot, which has a
# value from the first bar; it is shown from bar N on. SMA 200 has none
# before 200 bars.
CHART_INDICATOR_WARMUPS: dict[str, int] = {
    "ema_20": 20,
    "ema_50": 50,
    "sma_200": 200,
    "rsi_14": 15,
    "adx_14": 28,
    "atr_14": 14,
}


def chart_indicator_series(
    candles: list[dict[str, Any]],
) -> dict[str, list[Any]]:
    """The strategies' indicators for every closed candle, for display.

    Same normalization (``prepare_quant_frame``) and the same indicator code
    as the Quant snapshot (EMA ``ewm(span, adjust=False)``, ``_sma_200_series``,
    ``_rsi_14_series``, ``_adx_14_series``, ``_atr_14_series``), so the
    dashboard chart shows the
    values the agents' rules read. A value inside its warm-up
    (``CHART_INDICATOR_WARMUPS``) is ``None``. Display only: nothing here
    enters a decision.
    """
    frame = prepare_quant_frame(candles)
    close = frame["close"].astype(float)
    high = frame["high"].astype(float)
    low = frame["low"].astype(float)
    series = {
        "ema_20": close.ewm(span=20, adjust=False).mean(),
        "ema_50": close.ewm(span=50, adjust=False).mean(),
        "sma_200": _sma_200_series(close),
        "rsi_14": _rsi_14_series(close),
        "adx_14": _adx_14_series(high, low, close),
        "atr_14": _atr_14_series(high, low, close),
    }
    result: dict[str, list[Any]] = {
        "open_time": [value.to_pydatetime() for value in frame["open_time"]],
    }
    for key, values in series.items():
        array = values.to_numpy(dtype=float).copy()
        array[: CHART_INDICATOR_WARMUPS[key] - 1] = np.nan
        result[key] = [
            float(value) if np.isfinite(value) else None for value in array
        ]
    return result


def _validate_quant_request(
    *,
    interval_minutes: int,
    min_candles: int,
) -> None:
    if interval_minutes <= 0:
        raise QuantComputationError(
            "interval_minutes must be positive"
        )
    if min_candles < 35:
        raise QuantComputationError(
            "min_candles must be at least 35 for MACD warm-up"
        )


def _compute_quant_snapshot_from_frame(
    *,
    frame: pd.DataFrame,
    order_book_imbalance: float,
    exchange: str,
    symbol: str,
    interval_minutes: int,
    min_candles: int,
    include_market_structure: bool,
    include_price_action: bool,
) -> dict[str, Any]:
    if len(frame) < min_candles:
        raise QuantComputationError(
            f"Need at least {min_candles} closed candles, got {len(frame)}"
        )

    close = frame["close"].astype(float)
    high = frame["high"].astype(float)
    low = frame["low"].astype(float)
    volume = frame["volume_base"].astype(float)
    candle_vwap = frame["vwap"].astype(float)

    ema_200_series = close.ewm(span=200, adjust=False).mean()
    ema_50_series = close.ewm(span=50, adjust=False).mean()
    ema_20_series = close.ewm(span=20, adjust=False).mean()
    (
        bollinger_middle_series,
        bollinger_upper_series,
        bollinger_lower_series,
    ) = _bollinger_bands(close)

    ema_12 = close.ewm(span=12, adjust=False).mean()
    ema_26 = close.ewm(span=26, adjust=False).mean()
    macd_series = ema_12 - ema_26
    macd_signal_series = macd_series.ewm(
        span=9,
        adjust=False,
    ).mean()
    macd_histogram_series = (
        macd_series - macd_signal_series
    )

    atr_series = _atr_14_series(high, low, close)

    tail_20 = frame.tail(20)
    volume_20 = tail_20["volume_base"].astype(float)
    vwap_values_20 = tail_20["vwap"].astype(float)
    volume_sum = float(volume_20.sum())
    vwap_20 = (
        float((vwap_values_20 * volume_20).sum())
        / volume_sum
        if volume_sum > 0
        else float(close.iloc[-1])
    )

    momentum_10_pct = float(
        (close.iloc[-1] / close.iloc[-11] - 1.0)
        * 100.0
    )

    log_returns = _log_returns(close).dropna()
    volatility_20_pct = float(
        log_returns.tail(20).std(ddof=0) * 100.0
    )

    support_20 = float(low.tail(20).min())
    resistance_20 = float(high.tail(20).max())
    close_price = float(close.iloc[-1])
    ema_200 = float(ema_200_series.iloc[-1])
    sma_200_value = _sma_200_series(close).iloc[-1]
    sma_200 = (
        float(sma_200_value)
        if pd.notna(sma_200_value) and np.isfinite(sma_200_value)
        else None
    )
    ema_200_distance_pct = (
        ((close_price - ema_200) / ema_200) * 100.0
        if ema_200 > 0
        else 0.0
    )
    bollinger_middle_20 = float(
        bollinger_middle_series.iloc[-1]
    )
    bollinger_upper_20 = float(
        bollinger_upper_series.iloc[-1]
    )
    bollinger_lower_20 = float(
        bollinger_lower_series.iloc[-1]
    )
    bollinger_bandwidth_pct = (
        ((bollinger_upper_20 - bollinger_lower_20) / bollinger_middle_20)
        * 100.0
        if bollinger_middle_20 > 0
        else 0.0
    )
    previous_volume_mean_20 = float(
        volume.iloc[-21:-1].mean()
    )
    volume_ratio_20 = (
        float(volume.iloc[-1]) / previous_volume_mean_20
        if previous_volume_mean_20 > 0
        else 0.0
    )
    adx_series, plus_di_series, minus_di_series = _dmi_14_series(high, low, close)
    choppiness_series = _choppiness_14_series(high, low, close)
    adx_14 = adx_series.iloc[-1]
    rsi_gains, rsi_losses = _rsi_gains_losses(close)
    rsi_series = _rsi_from_gains_losses(rsi_gains, rsi_losses, 14)
    rsi_14 = float(rsi_series.iloc[-1])
    macd = float(macd_series.iloc[-1])
    macd_signal = float(macd_signal_series.iloc[-1])
    macd_histogram = float(
        macd_histogram_series.iloc[-1]
    )
    atr_14 = float(atr_series.iloc[-1])
    confirmed_pivots = None
    pivot_tolerance = None
    if include_market_structure or include_price_action:
        (
            confirmed_pivots,
            pivot_tolerance,
        ) = extract_confirmed_pivots(
            frame=frame,
            atr_14=atr_14,
        )

    market_structure = (
        compute_market_structure(
            frame=frame,
            atr_14=atr_14,
            interval_minutes=interval_minutes,
            confirmed_pivots=confirmed_pivots,
            pivot_tolerance=pivot_tolerance,
        )
        if include_market_structure
        else {}
    )
    price_action = (
        compute_price_action_features(
            frame=frame,
            atr_14=atr_14,
            atr_series=atr_series,
            rsi_series=rsi_series,
            confirmed_pivots=confirmed_pivots,
            pivot_tolerance=pivot_tolerance,
        )
        if include_price_action
        else {}
    )
    if include_price_action:
        price_action["range_high"] = resistance_20
        price_action["range_low"] = support_20
        if include_market_structure:
            has_support = (
                market_structure.get("nearest_support")
                is not None
            )
            has_resistance = (
                market_structure.get("nearest_resistance")
                is not None
            )
            if has_support and has_resistance:
                price_action["support_resistance"] = "both"
            elif has_support:
                price_action["support_resistance"] = (
                    "support_only"
                )
            elif has_resistance:
                price_action["support_resistance"] = (
                    "resistance_only"
                )
            else:
                price_action["support_resistance"] = "none"

    rsi_component = _clip(
        (rsi_14 - 50.0) / 20.0
    )
    macd_component = _clip(
        macd_histogram / atr_14
        if atr_14 > 0
        else 0.0
    )

    atr_pct = (
        (atr_14 / close_price) * 100.0
        if close_price > 0
        else 0.0
    )
    momentum_scale = max(
        atr_pct * 2.0,
        0.01,
    )
    momentum_component = _clip(
        momentum_10_pct / momentum_scale
    )

    vwap_component = _clip(
        (close_price - vwap_20) / atr_14
        if atr_14 > 0
        else 0.0
    )
    order_book_component = _clip(
        float(order_book_imbalance)
    )

    score = _clip(
        (
            rsi_component
            + macd_component
            + momentum_component
            + vwap_component
            + order_book_component
        )
        / 5.0
    )

    if score >= 0.25:
        bias = "bullish"
    elif score <= -0.25:
        bias = "bearish"
    else:
        bias = "neutral"

    source_time = (
        frame["open_time"]
        .iloc[-1]
        .to_pydatetime()
    )

    values = {
        "rsi_14": rsi_14,
        "ema_200": ema_200,
        "ema_200_distance_pct": ema_200_distance_pct,
        "bollinger_middle_20": bollinger_middle_20,
        "bollinger_upper_20": bollinger_upper_20,
        "bollinger_lower_20": bollinger_lower_20,
        "bollinger_bandwidth_pct": bollinger_bandwidth_pct,
        "volume_ratio_20": volume_ratio_20,
        "macd": macd,
        "macd_signal": macd_signal,
        "macd_histogram": macd_histogram,
        "atr_14": atr_14,
        "vwap_20": vwap_20,
        "momentum_10_pct": momentum_10_pct,
        "volatility_20_pct": volatility_20_pct,
        "support_20": support_20,
        "resistance_20": resistance_20,
        "order_book_imbalance": float(
            order_book_imbalance
        ),
        "score": score,
    }

    for name, value in values.items():
        values[name] = _clean_number(
            value,
            name,
        )

    return {
        "exchange": exchange,
        "symbol": symbol,
        "interval_minutes": interval_minutes,
        "calculated_at": (
            utc_now().isoformat()
        ),
        "source_candle_open_time": (
            source_time.isoformat()
        ),
        "input_candle_count": int(len(frame)),
        "close_price": close_price,
        **values,
        # Research-only snapshot fields: these do not enter Quant score.
        "ema_20": float(ema_20_series.iloc[-1]) if len(frame) >= 20 else None,
        # ATR units to nearest confirmed resistance; missing pivot fails closed.
        "nearest_resistance_distance_atr": (
            float(market_structure["nearest_resistance_distance_pct"])
            * close_price / (100.0 * atr_14)
            if atr_14 > 0 and close_price > 0
            and market_structure.get("nearest_resistance_distance_pct") is not None
            else None
        ),
        "plus_di_14": (
            float(plus_di_series.iloc[-1])
            if len(frame) >= 15 and pd.notna(plus_di_series.iloc[-1]) else None
        ),
        "minus_di_14": (
            float(minus_di_series.iloc[-1])
            if len(frame) >= 15 and pd.notna(minus_di_series.iloc[-1]) else None
        ),
        "choppiness_14": (
            float(choppiness_series.iloc[-1])
            if len(frame) >= 15 and pd.notna(choppiness_series.iloc[-1])
            and np.isfinite(choppiness_series.iloc[-1]) else None
        ),
        **{
            f"rsi_{period}": (
                float(_rsi_from_gains_losses(rsi_gains, rsi_losses, period).iloc[-1])
                if len(frame) >= period + 1 else None
            )
            for period in (7, 9, 10, 12)
        },
        "ema_50": (
            float(ema_50_series.iloc[-1])
            if len(frame) >= 50 and float(ema_50_series.iloc[-1]) > 0
            else None
        ),
        "sma_200": sma_200,
        "sma_200_distance_pct": (
            (close_price - sma_200) / sma_200 * 100.0
            if sma_200 is not None and sma_200 > 0
            else None
        ),
        "sma_200_warmup_complete": sma_200 is not None,
        "ema_50_distance_pct": (
            float((close_price - float(ema_50_series.iloc[-1]))
                  / float(ema_50_series.iloc[-1]) * 100.0)
            if len(frame) >= 50 and float(ema_50_series.iloc[-1]) > 0
            else None
        ),
        "adx_14": (
            float(adx_14)
            if pd.notna(adx_14) and np.isfinite(adx_14)
            else None
        ),
        "ema_200_warmup_complete": len(frame) >= 200,
        "bollinger_breakout_up": close_price > bollinger_upper_20,
        "bollinger_breakout_down": close_price < bollinger_lower_20,
        **market_structure,
        **price_action,
        "bias": bias,
    }


def compute_quant_snapshot_from_prepared_frame(
    *,
    frame: pd.DataFrame,
    order_book_imbalance: float,
    exchange: str,
    symbol: str,
    interval_minutes: int,
    min_candles: int = 40,
    include_market_structure: bool = True,
    include_price_action: bool = True,
) -> dict[str, Any]:
    """Compute a snapshot from an already-normalized, closed-candle frame."""

    _validate_quant_request(
        interval_minutes=interval_minutes,
        min_candles=min_candles,
    )
    if frame.empty:
        raise QuantComputationError(
            "No candles supplied"
        )

    missing = _REQUIRED_CANDLE_FIELDS.difference(
        frame.columns
    )
    if missing:
        raise QuantComputationError(
            f"Missing candle fields: {', '.join(sorted(missing))}"
        )

    return _compute_quant_snapshot_from_frame(
        frame=frame,
        order_book_imbalance=order_book_imbalance,
        exchange=exchange,
        symbol=symbol,
        interval_minutes=interval_minutes,
        min_candles=min_candles,
        include_market_structure=(
            include_market_structure
        ),
        include_price_action=include_price_action,
    )


def compute_quant_snapshot(
    *,
    candles: list[dict[str, Any]],
    order_book_imbalance: float,
    exchange: str,
    symbol: str,
    interval_minutes: int,
    min_candles: int = 40,
    as_of: datetime | None = None,
    include_market_structure: bool = True,
    include_price_action: bool = True,
) -> dict[str, Any]:
    _validate_quant_request(
        interval_minutes=interval_minutes,
        min_candles=min_candles,
    )

    frame = prepare_quant_frame(candles)

    now = as_of or utc_now()
    if now.tzinfo is None:
        now = now.replace(tzinfo=timezone.utc)

    close_before = pd.Timestamp(now) - pd.Timedelta(
        int(interval_minutes),
        unit="min",
    )
    frame = frame[
        frame["open_time"] <= close_before
    ]

    return _compute_quant_snapshot_from_frame(
        frame=frame,
        order_book_imbalance=order_book_imbalance,
        exchange=exchange,
        symbol=symbol,
        interval_minutes=interval_minutes,
        min_candles=min_candles,
        include_market_structure=(
            include_market_structure
        ),
        include_price_action=include_price_action,
    )
