from datetime import datetime, timezone
from decimal import Decimal

from app.services.market_data.kraken import (
    parse_candles,
    parse_order_book,
    parse_ticker,
)


OBSERVED_AT = datetime(2026, 9, 26, tzinfo=timezone.utc)


def test_parse_ticker() -> None:
    payload = {
        "error": [],
        "result": {
            "XXBTZUSD": {
                "a": ["84045.4", "1", "1.0"],
                "b": ["84045.3", "1", "1.0"],
                "c": ["84046.1", "0.001"],
                "v": ["4.1", "3038.9"],
                "p": ["84067.7", "84103.0"],
                "t": [740, 130626],
                "l": ["84038.1", "83163.6"],
                "h": ["84130.4", "85247.4"],
                "o": "84090.5",
            }
        },
    }

    ticker = parse_ticker(
        symbol="BTC/USD",
        payload=payload,
        observed_at=OBSERVED_AT,
    )

    assert Decimal(ticker["last_price"]) == Decimal("84046.1")
    assert Decimal(ticker["volume_24h_base"]) == Decimal("3038.9")


def test_parse_candles_keeps_latest_rows() -> None:
    payload = {
        "error": [],
        "result": {
            "XXBTZUSD": [
                [1, "100", "110", "90", "105", "102", "1.5", 10],
                [2, "105", "115", "100", "112", "108", "2.5", 20],
            ],
            "last": 2,
        },
    }

    candles = parse_candles(
        symbol="BTC/USD",
        payload=payload,
        interval_minutes=1,
        limit=1,
    )

    assert len(candles) == 1
    assert candles[0]["close"] == "112"
    assert candles[0]["trade_count"] == 20


def test_parse_order_book_calculates_spread_and_imbalance() -> None:
    payload = {
        "error": [],
        "result": {
            "XXBTZUSD": {
                "bids": [
                    ["100", "2", 1],
                    ["99", "1", 1],
                ],
                "asks": [
                    ["101", "1", 1],
                    ["102", "1", 1],
                ],
            }
        },
    }

    book = parse_order_book(
        symbol="BTC/USD",
        payload=payload,
        observed_at=OBSERVED_AT,
        levels=2,
    )

    assert Decimal(book["spread_usd"]) == Decimal("1")
    assert Decimal(book["bid_depth_usd"]) == Decimal("299")
    assert Decimal(book["ask_depth_usd"]) == Decimal("203")
    assert Decimal("-1") <= Decimal(book["imbalance"]) <= Decimal("1")


def test_parse_candles_skips_empty_current_interval() -> None:
    payload = {
        "error": [],
        "result": {
            "XXBTZUSD": [
                [1, "100", "110", "90", "105", "102", "1.5", 10],
                [2, "105", "105", "105", "105", "0", "0", 0],
            ],
            "last": 2,
        },
    }

    candles = parse_candles(
        symbol="BTC/USD",
        payload=payload,
        interval_minutes=1,
        limit=2,
    )

    assert len(candles) == 1
    assert candles[0]["open_time"].startswith("1970-01-01T00:00:01")
    assert candles[0]["vwap"] == "102"
