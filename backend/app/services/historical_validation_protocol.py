from __future__ import annotations

from typing import Any

from app.config import Settings


BENCHMARK_INTERVAL_MINUTES = 240
BENCHMARK_SMA_LOOKBACK = 20
STRUCTURE_CACHE_MODE = "require"


def build_historical_validation_protocol(
    *,
    settings: Settings,
    symbol: str,
    evaluation_start: str,
    evaluation_end: str,
) -> dict[str, Any]:
    return {
        "symbol": symbol,
        "evaluation_start": evaluation_start,
        "evaluation_end": evaluation_end,
        "train_days": int(
            settings.research_walk_forward_train_days
        ),
        "test_days": int(
            settings.research_walk_forward_test_days
        ),
        "purge_minutes": int(
            settings.research_walk_forward_purge_minutes
        ),
        "embargo_days": int(
            settings.research_walk_forward_embargo_days
        ),
        "benchmark_interval_minutes": BENCHMARK_INTERVAL_MINUTES,
        "benchmark_sma_lookback": BENCHMARK_SMA_LOOKBACK,
        "structure_cache_mode": STRUCTURE_CACHE_MODE,
    }


__all__ = [
    "BENCHMARK_INTERVAL_MINUTES",
    "BENCHMARK_SMA_LOOKBACK",
    "STRUCTURE_CACHE_MODE",
    "build_historical_validation_protocol",
]
