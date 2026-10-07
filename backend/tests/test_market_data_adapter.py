from datetime import datetime, timezone
from decimal import Decimal
from types import SimpleNamespace

import pytest

from app.services.market_data.adapter import (
    KrakenMarketDataAdapter,
    MarketDataAdapterError,
    RealtimeTicker,
    create_market_data_adapter,
)


def _settings(
    provider: str = "kraken",
) -> SimpleNamespace:
    return SimpleNamespace(
        market_data_provider=provider,
        kraken_api_url="https://api.kraken.com/0",
        kraken_websocket_url="wss://ws.kraken.com/v2",
    )


def test_factory_keeps_kraken_behind_adapter_boundary() -> None:
    adapter = create_market_data_adapter(_settings())

    assert isinstance(adapter, KrakenMarketDataAdapter)
    assert adapter.provider == "kraken"


def test_factory_fails_closed_for_unimplemented_provider() -> None:
    with pytest.raises(
        MarketDataAdapterError,
        match="coinbase",
    ):
        create_market_data_adapter(
            _settings("coinbase")
        )


def test_realtime_ticker_uses_canonical_record_shape() -> None:
    ticker = RealtimeTicker(
        exchange="example",
        source="example_ws",
        symbol="BTC/USD",
        observed_at=datetime(
            2026,
            10,
            7,
            tzinfo=timezone.utc,
        ),
        last_price=Decimal("100"),
        bid_price=Decimal("99.9"),
        ask_price=Decimal("100.1"),
    )

    assert ticker.as_record() == {
        "exchange": "example",
        "symbol": "BTC/USD",
        "observed_at": ticker.observed_at,
        "last_price": Decimal("100"),
        "bid_price": Decimal("99.9"),
        "ask_price": Decimal("100.1"),
        "source": "example_ws",
    }
