"""Per-session cache of prepared replay series for backtest tests.

Preparing a replay (one Quant snapshot per evaluation point) is about 95 %
of ``run_multitimeframe_backtest``. It depends only on the candles and the
symbol/cadence/history arguments, never on the genome, the exit policy or
the entry risk plan. Tests that replay the same synthetic series many times
prepare it once per worker and pass a private copy as ``prepared=``, the
reuse path walk-forward uses; ``run_multitimeframe_backtest`` still checks
that the prepared series matches the run's symbol, timeframe, cadence and
history.
"""

from __future__ import annotations

import copy
import functools
from collections.abc import Callable
from typing import Any

from app.services.backtest import (
    PreparedMultitimeframeBacktest,
    prepare_multitimeframe_backtest,
)


@functools.lru_cache(maxsize=None)
def _prepare(
    factory: Callable[..., list[dict[str, Any]]],
    factory_args: tuple[Any, ...],
    interval: int,
    symbol: str,
    evaluation_interval_minutes: int,
    history_candles: int,
    min_candles: int,
) -> PreparedMultitimeframeBacktest:
    return prepare_multitimeframe_backtest(
        candle_sets={interval: factory(*factory_args)},
        symbol=symbol,
        base_interval_minutes=interval,
        evaluation_interval_minutes=evaluation_interval_minutes,
        history_candles=history_candles,
        min_candles=min_candles,
    )


def prepared_series(
    factory: Callable[..., list[dict[str, Any]]],
    *factory_args: Any,
    interval: int,
    symbol: str = "BTC/USD",
    evaluation_interval_minutes: int = 15,
    history_candles: int = 120,
    min_candles: int = 40,
) -> PreparedMultitimeframeBacktest:
    """A private copy of the prepared single-timeframe series built from
    ``factory(*factory_args)``; callers pass the same candles as
    ``candle_sets={interval: ...}``."""

    return copy.deepcopy(
        _prepare(
            factory,
            factory_args,
            interval,
            symbol,
            evaluation_interval_minutes,
            history_candles,
            min_candles,
        )
    )
