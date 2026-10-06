from __future__ import annotations

from app.config import Settings
from app.services.experiment_validation_protocol import (
    build_historical_validation_protocol,
)


def test_build_historical_validation_protocol_uses_frozen_shape() -> None:
    settings = Settings(
        research_validation_start_date="2019-01-01",
        research_validation_end_date="2026-07-01",
        research_walk_forward_train_days=120,
        research_walk_forward_test_days=30,
        research_walk_forward_purge_minutes=240,
        research_walk_forward_embargo_days=2,
    )

    protocol = build_historical_validation_protocol(
        settings=settings,
        symbol="BTC/USD",
        evaluation_start="2019-01-01T00:00:00+00:00",
        evaluation_end="2026-07-01T00:00:00+00:00",
    )

    assert protocol == {
        "symbol": "BTC/USD",
        "evaluation_start": "2019-01-01T00:00:00+00:00",
        "evaluation_end": "2026-07-01T00:00:00+00:00",
        "train_days": 120,
        "test_days": 30,
        "purge_minutes": 240,
        "embargo_days": 2,
        "benchmark_interval_minutes": 240,
        "benchmark_sma_lookback": 20,
        "structure_cache_mode": "require",
    }
