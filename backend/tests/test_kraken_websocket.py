from datetime import timezone
from decimal import Decimal

import pytest

from app.services.market_data.kraken_websocket import (
    KrakenWebSocketError,
    build_ticker_subscription,
    parse_ticker_message,
)


def test_build_ticker_subscription_uses_bbo_updates() -> None:
    payload = build_ticker_subscription(
        ["BTC/USD", "ETH/USD", "BTC/USD"]
    )

    assert payload == {
        "method": "subscribe",
        "params": {
            "channel": "ticker",
            "symbol": ["BTC/USD", "ETH/USD"],
            "event_trigger": "bbo",
            "snapshot": True,
        },
    }


def test_parse_ticker_message() -> None:
    rows = parse_ticker_message(
        {
            "channel": "ticker",
            "type": "update",
            "data": [
                {
                    "symbol": "BTC/USD",
                    "last": 85123.4,
                    "bid": 85122.9,
                    "ask": 85123.8,
                    "timestamp": "2026-10-04T12:34:56.123456Z",
                }
            ],
        }
    )

    assert len(rows) == 1
    ticker = rows[0]
    assert ticker.symbol == "BTC/USD"
    assert ticker.last_price == Decimal("85123.4")
    assert ticker.bid_price == Decimal("85122.9")
    assert ticker.ask_price == Decimal("85123.8")
    assert ticker.observed_at.tzinfo == timezone.utc


def test_parse_ignores_non_ticker_messages() -> None:
    assert parse_ticker_message(
        {"channel": "heartbeat", "type": "update"}
    ) == []


def test_parse_rejects_non_positive_price() -> None:
    with pytest.raises(KrakenWebSocketError):
        parse_ticker_message(
            {
                "channel": "ticker",
                "type": "update",
                "data": [
                    {
                        "symbol": "BTC/USD",
                        "last": 0,
                        "bid": 1,
                        "ask": 2,
                    }
                ],
            }
        )
