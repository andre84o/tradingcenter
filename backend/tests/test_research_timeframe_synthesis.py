import asyncio
from datetime import datetime, timezone

from app.config import Settings
from app.services.walk_forward_runner import (
    build_walk_forward_execution_protocol,
)
from app.services.research_timeframe_synthesis import (
    SYNTHETIC_TIMEFRAME_SOURCES,
    TIMEFRAME_SYNTHESIS_VERSION,
    aggregate_synthetic_candles,
    is_synthetic_timeframe,
    load_research_timeframe_candles,
    source_interval_for,
    synthesis_plan,
)


def _row(
    hour: int,
    *,
    open_value: str,
    high: str,
    low: str,
    close: str,
    volume: str = "1",
    trades: int = 1,
) -> dict:
    return {
        "open_time": datetime(
            2026,
            1,
            1,
            hour,
            0,
            tzinfo=timezone.utc,
        ),
        "open": open_value,
        "high": high,
        "low": low,
        "close": close,
        "volume_base": volume,
        "trade_count": trades,
    }


def test_timeframe_synthesis_policy_is_explicit_and_versioned() -> None:
    assert TIMEFRAME_SYNTHESIS_VERSION == (
        "research-timeframe-synthesis-v1"
    )
    assert SYNTHETIC_TIMEFRAME_SOURCES == {
        30: 15,
        180: 60,
    }
    assert source_interval_for(30) == 15
    assert source_interval_for(180) == 60
    assert source_interval_for(45) == 45
    assert is_synthetic_timeframe(180) is True
    assert is_synthetic_timeframe(60) is False

    plan = synthesis_plan(180)
    assert plan["required_source_candles"] == 3
    assert plan["bucket_alignment"] == "utc_epoch"
    assert plan["incomplete_bucket_policy"] == "drop"
    assert plan["persistence"] == "in_memory_only"
    assert plan["paper_authority"] is False
    assert plan["live_authority"] is False


def test_three_hour_synthesis_aggregates_complete_60m_bucket() -> None:
    result = aggregate_synthetic_candles(
        [
            _row(
                0,
                open_value="100",
                high="103",
                low="99",
                close="102",
                volume="2",
                trades=3,
            ),
            _row(
                1,
                open_value="102",
                high="106",
                low="101",
                close="105",
                volume="3",
                trades=4,
            ),
            _row(
                2,
                open_value="105",
                high="107",
                low="104",
                close="106",
                volume="5",
                trades=6,
            ),
        ],
        source_interval_minutes=60,
        target_interval_minutes=180,
    )

    assert len(result) == 1
    candle = result[0]
    assert candle["open"] == "100"
    assert candle["high"] == "107"
    assert candle["low"] == "99"
    assert candle["close"] == "106"
    assert candle["volume_base"] == "10"
    assert candle["trade_count"] == 13
    assert candle["source"] == "synthetic_180m_from_60m"
    assert candle["_timeframe_synthesis_version"] == (
        TIMEFRAME_SYNTHESIS_VERSION
    )


def test_three_hour_synthesis_drops_incomplete_or_gapped_bucket() -> None:
    result = aggregate_synthetic_candles(
        [
            _row(
                0,
                open_value="100",
                high="103",
                low="99",
                close="102",
            ),
            _row(
                2,
                open_value="102",
                high="106",
                low="101",
                close="105",
            ),
        ],
        source_interval_minutes=60,
        target_interval_minutes=180,
    )

    assert result == []


def test_arbitrary_synthesis_pair_is_rejected() -> None:
    with __import__("pytest").raises(
        ValueError,
        match="allow-listed",
    ):
        aggregate_synthetic_candles(
            [
                _row(
                    0,
                    open_value="100",
                    high="101",
                    low="99",
                    close="100",
                ),
            ],
            source_interval_minutes=15,
            target_interval_minutes=45,
        )


def test_shared_loader_fetches_native_source_for_three_hour_target() -> None:
    class Repository:
        def __init__(self) -> None:
            self.calls: list[dict] = []

        async def get_historical_candles_between(
            self,
            **kwargs,
        ):
            self.calls.append(kwargs)
            return [
                _row(
                    0,
                    open_value="100",
                    high="103",
                    low="99",
                    close="102",
                ),
                _row(
                    1,
                    open_value="102",
                    high="106",
                    low="101",
                    close="105",
                ),
                _row(
                    2,
                    open_value="105",
                    high="107",
                    low="104",
                    close="106",
                ),
            ]

    repository = Repository()
    loaded = asyncio.run(
        load_research_timeframe_candles(
            repository=repository,
            exchange="kraken",
            symbol="BTC/USD",
            target_interval_minutes=180,
            start=datetime(
                2026,
                1,
                1,
                0,
                0,
                tzinfo=timezone.utc,
            ),
            end=datetime(
                2026,
                1,
                1,
                3,
                0,
                tzinfo=timezone.utc,
            ),
        )
    )

    assert repository.calls[0]["interval_minutes"] == 60
    assert loaded["source_interval_minutes"] == 60
    assert loaded["synthetic"] is True
    assert len(loaded["rows"]) == 1
    assert loaded["rows"][0]["source"] == (
        "synthetic_180m_from_60m"
    )


def test_walk_forward_protocol_carries_synthesis_version() -> None:
    protocol = build_walk_forward_execution_protocol(
        Settings()
    )

    assert protocol["execution_version"] == (
        "walk-forward-execution-v2"
    )
    assert protocol["timeframe_synthesis_version"] == (
        TIMEFRAME_SYNTHESIS_VERSION
    )
    assert protocol["max_volume_participation_pct"] == "0.10"
