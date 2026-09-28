from datetime import datetime, timezone

import pytest

from app.services.historical_data import (
    HistoricalDataError,
    iter_kraken_ohlcvt_rows,
    parse_kraken_ohlcvt_row,
)


def test_parse_kraken_ohlcvt_row() -> None:
    candle = parse_kraken_ohlcvt_row(
        [
            "1767225600",
            "100",
            "110",
            "90",
            "105",
            "12.5",
            "123",
        ],
        exchange="kraken",
        symbol="BTC/USD",
        interval_minutes=1,
    )

    assert candle["symbol"] == "BTC/USD"
    assert candle["interval_minutes"] == 1
    assert candle["trade_count"] == 123
    assert candle["volume_base"] == "12.5"
    assert candle["source"] == "kraken_ohlcvt_csv"
    assert candle["open_time"] == datetime.fromtimestamp(
        1767225600,
        tz=timezone.utc,
    ).isoformat()


def test_parse_kraken_ohlcvt_rejects_bad_prices() -> None:
    with pytest.raises(HistoricalDataError):
        parse_kraken_ohlcvt_row(
            [
                "1767225600",
                "0",
                "110",
                "90",
                "105",
                "12.5",
                "123",
            ],
            exchange="kraken",
            symbol="BTC/USD",
            interval_minutes=1,
        )



def test_iter_kraken_ohlcvt_rows_filters_window() -> None:
    rows = [
        [
            "1774915140",
            "100",
            "101",
            "99",
            "100",
            "1",
            "10",
        ],
        [
            "1774915200",
            "101",
            "102",
            "100",
            "101",
            "1",
            "11",
        ],
        [
            "1774915260",
            "102",
            "103",
            "101",
            "102",
            "1",
            "12",
        ],
    ]

    start = datetime(
        2026,
        3,
        31,
        0,
        0,
        tzinfo=timezone.utc,
    )
    end = datetime(
        2026,
        3,
        31,
        0,
        1,
        tzinfo=timezone.utc,
    )
    candles = list(
        iter_kraken_ohlcvt_rows(
            rows,
            exchange="kraken",
            symbol="BTC/USD",
            interval_minutes=1,
            start=start,
            end=end,
        )
    )

    assert len(candles) == 1
    assert candles[0]["open_time"] == start.isoformat()


def test_iter_kraken_ohlcvt_rows_rejects_bad_window() -> None:
    point = datetime(
        2026,
        3,
        31,
        tzinfo=timezone.utc,
    )

    with pytest.raises(
        HistoricalDataError,
        match="end must be after start",
    ):
        list(
            iter_kraken_ohlcvt_rows(
                [],
                exchange="kraken",
                symbol="BTC/USD",
                interval_minutes=1,
                start=point,
                end=point,
            )
        )
