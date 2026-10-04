from datetime import datetime, timedelta, timezone

import pytest

from app.services.backtest import (
    PreparedMultitimeframeBacktest,
)
from app.services.historical_structure_cache import (
    apply_historical_structure_cache,
)
from app.services.market_structure import (
    MARKET_STRUCTURE_VERSION,
)


def _prepared() -> PreparedMultitimeframeBacktest:
    now = datetime(
        2026,
        1,
        1,
        12,
        0,
        tzinfo=timezone.utc,
    )
    source_time = now - timedelta(minutes=15)
    current = {
        "open_time": (
            now - timedelta(minutes=1)
        ).isoformat(),
        "close": "100",
    }
    snapshot = {
        "source_candle_open_time": (
            source_time.isoformat()
        ),
        "close_price": 99.0,
        "score": 0.2,
        "support_levels": [
            {
                "price": 90.0,
                "strength": 40.0,
                "distance_pct": 9.0,
            }
        ],
        "resistance_levels": [],
        "nearest_support": 90.0,
        "nearest_support_distance_pct": 9.0,
        "candle_direction": "bullish",
    }
    return PreparedMultitimeframeBacktest(
        symbol="BTC/USD",
        base_interval_minutes=1,
        evaluation_interval_minutes=15,
        history_candles=120,
        min_candles=40,
        ordered_sets={
            1: [current],
            15: [
                {
                    "open_time": source_time.isoformat(),
                    "close": "99",
                }
            ],
        },
        evaluation_points=[
            (
                current,
                now,
                {
                    1: {
                        "source_candle_open_time": (
                            now - timedelta(minutes=1)
                        ).isoformat(),
                        "close_price": 100.0,
                        "score": 0.1,
                    },
                    15: snapshot,
                },
            )
        ],
        quant_snapshot_computations=2,
        vwap_estimated=True,
        evaluation_start=now - timedelta(hours=1),
        evaluation_end=now,
    )


def _cache_row(
    *,
    source_time: datetime | None = None,
    version: str = MARKET_STRUCTURE_VERSION,
    history_candles: int = 120,
) -> dict:
    if source_time is None:
        source_time = datetime(
            2026,
            1,
            1,
            11,
            45,
            tzinfo=timezone.utc,
        )
    return {
        "exchange": "kraken",
        "symbol": "BTC/USD",
        "interval_minutes": 15,
        "source_candle_open_time": source_time.isoformat(),
        "reference_close_price": "99",
        "atr_14": "2",
        "market_structure_version": version,
        "history_candles": history_candles,
        "input_candle_count": 120,
        "levels": [
            {
                "price": 99.5,
                "strength": 82.0,
                "role_at_reference": "resistance",
            },
            {
                "price": 102.0,
                "strength": 70.0,
                "role_at_reference": "resistance",
            },
        ],
        "level_count": 2,
        "source": "kraken_ohlcvt_precomputed",
    }


def test_cache_overlay_matches_exact_source_candle_and_rebases() -> None:
    prepared = _prepared()

    overlaid, stats = apply_historical_structure_cache(
        prepared=prepared,
        rows_by_interval={
            15: [_cache_row()],
        },
        mode="prefer",
    )

    snapshot = overlaid.evaluation_points[0][2][15]
    assert snapshot["market_structure_source"] == (
        "historical_market_structure_cache"
    )
    assert snapshot["nearest_support"] == 99.5
    assert snapshot["nearest_support_distance_pct"] == 0.5
    assert snapshot["nearest_resistance"] == 102.0
    assert snapshot["nearest_resistance_distance_pct"] == 2.0
    assert snapshot["market_structure_rebased_to_price"] == 100.0
    assert snapshot["support_resistance"] == "both"

    values = stats.as_dict()
    assert values["cache_hits"] == 1
    assert values["cache_misses"] == 0
    assert values["fallback_snapshots"] == 0
    assert values["hit_rate_pct"] == 100.0


def test_cache_overlay_preserves_existing_structure_label() -> None:
    prepared = _prepared()
    current, now, snapshots = prepared.evaluation_points[0]
    snapshots = {
        **snapshots,
        15: {
            **snapshots[15],
            "support_resistance": "support_only",
        },
    }
    prepared.evaluation_points = [
        (current, now, snapshots)
    ]

    overlaid, _ = apply_historical_structure_cache(
        prepared=prepared,
        rows_by_interval={15: [_cache_row()]},
        mode="require",
    )

    snapshot = overlaid.evaluation_points[0][2][15]
    assert snapshot["support_resistance"] == "support_only"


def test_cache_overlay_never_uses_stale_prior_row_as_match() -> None:
    prepared = _prepared()
    stale_time = datetime(
        2026,
        1,
        1,
        11,
        30,
        tzinfo=timezone.utc,
    )

    overlaid, stats = apply_historical_structure_cache(
        prepared=prepared,
        rows_by_interval={
            15: [
                _cache_row(source_time=stale_time),
            ],
        },
        mode="prefer",
    )

    snapshot = overlaid.evaluation_points[0][2][15]
    assert snapshot.get("market_structure_source") is None
    assert snapshot["nearest_support"] == 90.0
    assert stats.cache_hits == 0
    assert stats.cache_misses == 1
    assert stats.fallback_snapshots == 1


def test_cache_overlay_require_mode_fails_on_exact_match_miss() -> None:
    prepared = _prepared()

    with pytest.raises(
        ValueError,
        match="cache miss",
    ):
        apply_historical_structure_cache(
            prepared=prepared,
            rows_by_interval={15: []},
            mode="require",
        )


def test_cache_overlay_rejects_wrong_version_and_falls_back() -> None:
    prepared = _prepared()

    overlaid, stats = apply_historical_structure_cache(
        prepared=prepared,
        rows_by_interval={
            15: [
                _cache_row(version="future-version"),
            ],
        },
        mode="prefer",
    )

    snapshot = overlaid.evaluation_points[0][2][15]
    assert snapshot["nearest_support"] == 90.0
    assert stats.invalid_rows == 1
    assert stats.cache_misses == 1
    assert stats.fallback_snapshots == 1


def test_cache_overlay_rejects_wrong_history_length() -> None:
    prepared = _prepared()

    _, stats = apply_historical_structure_cache(
        prepared=prepared,
        rows_by_interval={
            15: [
                _cache_row(history_candles=240),
            ],
        },
        mode="prefer",
    )

    assert stats.invalid_rows == 1
    assert stats.cache_hits == 0


def test_cache_overlay_blocks_future_structure_source() -> None:
    prepared = _prepared()
    current, now, snapshots = (
        prepared.evaluation_points[0]
    )
    snapshots = {
        **snapshots,
        15: {
            **snapshots[15],
            "source_candle_open_time": (
                now - timedelta(minutes=5)
            ).isoformat(),
        },
    }
    prepared.evaluation_points = [
        (current, now, snapshots)
    ]

    with pytest.raises(
        ValueError,
        match="future 15m data",
    ):
        apply_historical_structure_cache(
            prepared=prepared,
            rows_by_interval={15: []},
            mode="prefer",
        )


def test_cache_overlay_off_keeps_prepared_object_unchanged() -> None:
    prepared = _prepared()

    same, stats = apply_historical_structure_cache(
        prepared=prepared,
        rows_by_interval={15: [_cache_row()]},
        mode="off",
    )

    assert same is prepared
    assert stats.cache_hits == 0
    assert stats.eligible_snapshots == 0


def test_cache_overlay_rejects_unknown_mode() -> None:
    with pytest.raises(
        ValueError,
        match="off, prefer or require",
    ):
        apply_historical_structure_cache(
            prepared=_prepared(),
            rows_by_interval={},
            mode="magic",
        )
