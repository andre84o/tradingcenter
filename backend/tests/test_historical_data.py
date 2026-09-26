from datetime import datetime, timezone

import pytest

from app.services.historical_data import (
    HistoricalDataError,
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
