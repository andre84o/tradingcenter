from datetime import datetime, timezone

from app.services.backtest import (
    PreparedMultitimeframeBacktest,
)
from app.services.backtest_cache import (
    load_prepared_backtest_cache,
    prepared_backtest_fingerprint,
    prepared_cache_path,
    save_prepared_backtest_cache,
)


def _candles() -> dict[int, list[dict]]:
    return {
        1: [
            {
                "open_time": "2026-01-01T00:00:00+00:00",
                "open": "100",
                "high": "101",
                "low": "99",
                "close": "100.5",
                "vwap": "100.2",
                "volume_base": "10",
                "trade_count": 2,
            }
        ]
    }


def _fingerprint(
    candles: dict[int, list[dict]],
) -> str:
    return prepared_backtest_fingerprint(
        symbol="BTC/USD",
        candle_sets=candles,
        base_interval_minutes=1,
        evaluation_interval_minutes=15,
        history_candles=120,
        min_candles=40,
        evaluation_start=datetime(
            2026,
            1,
            1,
            tzinfo=timezone.utc,
        ),
        evaluation_end=datetime(
            2026,
            2,
            1,
            tzinfo=timezone.utc,
        ),
    )


def test_prepared_cache_fingerprint_changes_with_candles() -> None:
    candles = _candles()
    original = _fingerprint(candles)
    candles[1][0]["close"] = "101"
    changed = _fingerprint(candles)

    assert original != changed


def test_prepared_cache_fingerprint_changes_with_profile() -> None:
    candles = _candles()
    common = {
        "symbol": "BTC/USD",
        "candle_sets": candles,
        "base_interval_minutes": 1,
        "evaluation_interval_minutes": 15,
        "history_candles": 120,
        "min_candles": 40,
        "evaluation_start": datetime(
            2026,
            1,
            1,
            tzinfo=timezone.utc,
        ),
        "evaluation_end": datetime(
            2026,
            2,
            1,
            tzinfo=timezone.utc,
        ),
    }

    full = prepared_backtest_fingerprint(
        **common,
        profile="full",
    )
    lean = prepared_backtest_fingerprint(
        **common,
        profile="trend-pullback-lean",
    )

    assert full != lean


def test_prepared_cache_round_trip(tmp_path) -> None:
    candles = _candles()
    fingerprint = _fingerprint(candles)
    path = prepared_cache_path(
        cache_dir=tmp_path,
        symbol="BTC/USD",
        fingerprint=fingerprint,
    )
    point_time = datetime(
        2026,
        1,
        1,
        0,
        15,
        tzinfo=timezone.utc,
    )
    prepared = PreparedMultitimeframeBacktest(
        symbol="BTC/USD",
        base_interval_minutes=1,
        evaluation_interval_minutes=15,
        history_candles=120,
        min_candles=40,
        ordered_sets=candles,
        evaluation_points=[
            (
                candles[1][0],
                point_time,
                {1: {"score": 0.2}},
            )
        ],
        quant_snapshot_computations=1,
        vwap_estimated=False,
        evaluation_start=datetime(
            2026,
            1,
            1,
            tzinfo=timezone.utc,
        ),
        evaluation_end=datetime(
            2026,
            2,
            1,
            tzinfo=timezone.utc,
        ),
    )

    save_prepared_backtest_cache(
        path=path,
        fingerprint=fingerprint,
        prepared=prepared,
    )
    loaded = load_prepared_backtest_cache(
        path=path,
        fingerprint=fingerprint,
        ordered_sets=candles,
    )

    assert loaded is not None
    assert loaded.symbol == "BTC/USD"
    assert loaded.ordered_sets is candles
    assert loaded.evaluation_points[0][1] == point_time
    assert loaded.quant_snapshot_computations == 1


def test_prepared_cache_rejects_wrong_fingerprint(
    tmp_path,
) -> None:
    candles = _candles()
    fingerprint = _fingerprint(candles)
    path = prepared_cache_path(
        cache_dir=tmp_path,
        symbol="BTC/USD",
        fingerprint=fingerprint,
    )
    prepared = PreparedMultitimeframeBacktest(
        symbol="BTC/USD",
        base_interval_minutes=1,
        evaluation_interval_minutes=15,
        history_candles=120,
        min_candles=40,
        ordered_sets=candles,
        evaluation_points=[],
        quant_snapshot_computations=0,
        vwap_estimated=False,
        evaluation_start=None,
        evaluation_end=None,
    )
    save_prepared_backtest_cache(
        path=path,
        fingerprint=fingerprint,
        prepared=prepared,
    )

    loaded = load_prepared_backtest_cache(
        path=path,
        fingerprint="different",
        ordered_sets=candles,
    )

    assert loaded is None
