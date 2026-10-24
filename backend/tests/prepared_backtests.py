"""Per-worker cache of prepared replay series for backtest tests.

Preparing a replay (one Quant snapshot per evaluation point) is about 95 %
of ``run_multitimeframe_backtest``. It depends only on the candles and the
symbol/cadence/history arguments, never on the genome, the exit policy or
the entry risk plan. Tests that replay the same synthetic series many times
prepare it once per worker and pass a private copy as ``prepared=``, the
reuse path walk-forward uses; ``run_multitimeframe_backtest`` still checks
that the prepared series matches the run's symbol, timeframe, cadence and
history. The cache key is the candle data itself, so modules that build the
same series with their own helpers share one preparation; keep such modules
in one ``xdist_group`` (``REPLAY_GROUP``) so it happens once per run.
"""

from __future__ import annotations

import copy
import json
from typing import Any

import pytest

from app.services.backtest import (
    PreparedMultitimeframeBacktest,
    prepare_multitimeframe_backtest,
)

REPLAY_GROUP = pytest.mark.xdist_group("prepared_replay_series")

_CACHE: dict[tuple[Any, ...], PreparedMultitimeframeBacktest] = {}


def prepared_series(
    candles: list[dict[str, Any]],
    *,
    interval: int,
    symbol: str = "BTC/USD",
    evaluation_interval_minutes: int = 15,
    history_candles: int = 120,
    min_candles: int = 40,
) -> PreparedMultitimeframeBacktest:
    """A private copy of the prepared single-timeframe series for
    ``candles``; callers pass the same list as ``candle_sets={interval: ...}``."""

    key = (
        json.dumps(candles, sort_keys=True, default=str),
        interval,
        symbol,
        evaluation_interval_minutes,
        history_candles,
        min_candles,
    )
    if key not in _CACHE:
        _CACHE[key] = prepare_multitimeframe_backtest(
            candle_sets={interval: candles},
            symbol=symbol,
            base_interval_minutes=interval,
            evaluation_interval_minutes=evaluation_interval_minutes,
            history_candles=history_candles,
            min_candles=min_candles,
        )
    return copy.deepcopy(_CACHE[key])
