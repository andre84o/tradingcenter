"""quant._dmi_14_series fills numpy arrays instead of Series.iloc per step
(2026-10-25, about half of a quant snapshot's cost). The values must be
bit-identical to the former implementation, kept here verbatim as the
reference, so every stored snapshot, research checkpoint and PAPER
decision stays the same."""

import numpy as np
import pandas as pd
import pytest

from app.services.quant import _adx_14_series, _dmi_14_series


def _reference_dmi_14_series(high, low, close):
    period = 14
    result = pd.Series(np.nan, index=close.index, dtype=float)
    plus_di = pd.Series(np.nan, index=close.index, dtype=float)
    minus_di = pd.Series(np.nan, index=close.index, dtype=float)
    if len(close) < period + 1:
        return result, plus_di, minus_di
    highs = high.to_numpy(dtype=float)
    lows = low.to_numpy(dtype=float)
    closes = close.to_numpy(dtype=float)
    up = np.diff(highs)
    down = -np.diff(lows)
    plus_dm = np.where((up > down) & (up > 0), up, 0.0)
    minus_dm = np.where((down > up) & (down > 0), down, 0.0)
    tr = np.maximum.reduce((highs[1:] - lows[1:], np.abs(highs[1:] - closes[:-1]), np.abs(lows[1:] - closes[:-1])))
    smoothed_tr = float(tr[:period].sum())
    smoothed_plus = float(plus_dm[:period].sum())
    smoothed_minus = float(minus_dm[:period].sum())
    dx = []
    for i in range(period, len(close)):
        if i > period:
            smoothed_tr += float(tr[i - 1]) - smoothed_tr / period
            smoothed_plus += float(plus_dm[i - 1]) - smoothed_plus / period
            smoothed_minus += float(minus_dm[i - 1]) - smoothed_minus / period
        if smoothed_tr > 0:
            plus_di.iloc[i] = 100.0 * smoothed_plus / smoothed_tr
            minus_di.iloc[i] = 100.0 * smoothed_minus / smoothed_tr
        else:
            plus_di.iloc[i] = 0.0
            minus_di.iloc[i] = 0.0
        di_sum = smoothed_plus + smoothed_minus
        dx.append(100.0 * abs(smoothed_plus - smoothed_minus) / di_sum if smoothed_tr > 0 and di_sum > 0 else 0.0)
        if len(dx) == period:
            result.iloc[i] = sum(dx) / period
        elif len(dx) > period:
            result.iloc[i] = (float(result.iloc[i - 1]) * (period - 1) + dx[-1]) / period
    return result, plus_di, minus_di


def _frame(size, seed, flat=False):
    rng = np.random.default_rng(seed)
    close = np.full(size, 100.0) if flat else 100 * np.exp(np.cumsum(rng.normal(0, 0.01, size)))
    spread = 0.0 if flat else np.abs(rng.normal(0, 0.006, size)) * close
    index = pd.date_range("2024-01-01", periods=size, freq="15min", tz="UTC")
    return (pd.Series(close + spread, index=index), pd.Series(close - spread, index=index),
            pd.Series(close, index=index))


@pytest.mark.parametrize("size, seed, flat", [
    (0, 1, False), (5, 1, False), (14, 2, False), (15, 3, False), (28, 4, False),
    (29, 5, False), (260, 6, False), (1000, 7, False), (300, 8, True),
])
def test_dmi_is_bit_identical_to_the_former_implementation(size, seed, flat):
    high, low, close = _frame(size, seed, flat)
    new = _dmi_14_series(high, low, close)
    old = _reference_dmi_14_series(high, low, close)
    for fresh, before in zip(new, old):
        assert fresh.index.equals(before.index) and fresh.dtype == before.dtype
        assert np.array_equal(fresh.to_numpy(), before.to_numpy(), equal_nan=True)
    assert np.array_equal(_adx_14_series(high, low, close).to_numpy(), old[0].to_numpy(), equal_nan=True)
