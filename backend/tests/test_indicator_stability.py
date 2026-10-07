from datetime import datetime, timedelta, timezone

from app.services.indicator_stability import analyze_indicator_stability


def _candles(count: int) -> list[dict]:
    start = datetime(2026, 1, 1, tzinfo=timezone.utc)
    rows = []
    for index in range(count):
        base = 100 + index * 0.05
        wave = ((index % 17) - 8) * 0.03
        close = base + wave
        rows.append(
            {
                "open_time": (
                    start + timedelta(hours=index)
                ).isoformat(),
                "open": str(base),
                "high": str(max(base, close) + 0.4),
                "low": str(min(base, close) - 0.4),
                "close": str(close),
                "vwap": str((base + close) / 2),
                "volume_base": str(100 + index % 23),
                "trade_count": 10 + index % 7,
            }
        )
    return rows


def test_indicator_stability_compares_same_cutoff_across_histories() -> None:
    result = analyze_indicator_stability(
        candles=_candles(1000),
        exchange="kraken",
        symbol="BTC/USD",
        interval_minutes=60,
    )

    assert result["version"] == "indicator-stability-v1"
    assert result["baseline_history_candles"] == 1000
    assert result["history_lengths"] == [60, 120, 250, 500, 1000]
    assert result["status"] in {"PASS", "WARNING", "FAIL"}
    assert {row["indicator"] for row in result["indicators"]} >= {
        "rsi_14",
        "ema_200",
        "macd",
        "atr_14",
    }
    assert result["authority"]["execution_authority"] is False

    rows = {row["indicator"]: row for row in result["indicators"]}
    assert [
        sample["history_candles"]
        for sample in rows["ema_200"]["samples"]
    ] == [500, 1000]
    assert [
        sample["history_candles"]
        for sample in rows["ema_200_distance_pct"]["samples"]
    ] == [500, 1000]


def test_indicator_stability_fails_closed_on_short_history() -> None:
    result = analyze_indicator_stability(
        candles=_candles(50),
        exchange="kraken",
        symbol="BTC/USD",
        interval_minutes=60,
    )

    assert result["status"] == "INSUFFICIENT_HISTORY"
    assert result["indicators"] == []
