from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime
from decimal import Decimal
from typing import Any, AsyncIterator, Protocol

from app.services.market_data.kraken import (
    KrakenMarketDataClient,
    MarketDataError,
)
from app.services.market_data.kraken_websocket import (
    KrakenWebSocketError,
    stream_kraken_tickers,
)


class MarketDataAdapterError(RuntimeError):
    pass


@dataclass(frozen=True)
class RealtimeTicker:
    exchange: str
    source: str
    symbol: str
    observed_at: datetime
    last_price: Decimal
    bid_price: Decimal
    ask_price: Decimal

    def as_record(self) -> dict[str, Any]:
        return {
            "exchange": self.exchange,
            "symbol": self.symbol,
            "observed_at": self.observed_at,
            "last_price": self.last_price,
            "bid_price": self.bid_price,
            "ask_price": self.ask_price,
            "source": self.source,
        }


class MarketDataAdapter(Protocol):
    provider: str

    async def fetch_ticker(
        self,
        symbol: str,
    ) -> dict[str, Any]:
        ...

    async def fetch_candles(
        self,
        symbol: str,
        *,
        interval_minutes: int = 1,
        limit: int = 5,
    ) -> list[dict[str, Any]]:
        ...

    async def fetch_order_book(
        self,
        symbol: str,
        *,
        levels: int = 10,
    ) -> dict[str, Any]:
        ...

    def stream_tickers(
        self,
        *,
        symbols: list[str],
    ) -> AsyncIterator[RealtimeTicker]:
        ...


class KrakenMarketDataAdapter:
    provider = "kraken"

    def __init__(
        self,
        *,
        api_url: str,
        websocket_url: str,
    ) -> None:
        self.api_url = api_url
        self.websocket_url = websocket_url
        self._client = KrakenMarketDataClient(api_url)

    async def fetch_ticker(
        self,
        symbol: str,
    ) -> dict[str, Any]:
        try:
            return await self._client.fetch_ticker(symbol)
        except MarketDataError as exc:
            raise MarketDataAdapterError(
                f"kraken ticker failed: {exc}"
            ) from exc

    async def fetch_candles(
        self,
        symbol: str,
        *,
        interval_minutes: int = 1,
        limit: int = 5,
    ) -> list[dict[str, Any]]:
        try:
            return await self._client.fetch_candles(
                symbol,
                interval_minutes=interval_minutes,
                limit=limit,
            )
        except MarketDataError as exc:
            raise MarketDataAdapterError(
                f"kraken candles failed: {exc}"
            ) from exc

    async def fetch_order_book(
        self,
        symbol: str,
        *,
        levels: int = 10,
    ) -> dict[str, Any]:
        try:
            return await self._client.fetch_order_book(
                symbol,
                levels=levels,
            )
        except MarketDataError as exc:
            raise MarketDataAdapterError(
                f"kraken order book failed: {exc}"
            ) from exc

    async def stream_tickers(
        self,
        *,
        symbols: list[str],
    ) -> AsyncIterator[RealtimeTicker]:
        try:
            async for ticker in stream_kraken_tickers(
                url=self.websocket_url,
                symbols=symbols,
            ):
                yield RealtimeTicker(
                    exchange=ticker.exchange,
                    source=ticker.source,
                    symbol=ticker.symbol,
                    observed_at=ticker.observed_at,
                    last_price=ticker.last_price,
                    bid_price=ticker.bid_price,
                    ask_price=ticker.ask_price,
                )
        except KrakenWebSocketError as exc:
            raise MarketDataAdapterError(
                f"kraken realtime stream failed: {exc}"
            ) from exc


def create_market_data_adapter(
    settings: Any,
) -> MarketDataAdapter:
    provider = str(
        settings.market_data_provider
    ).strip().lower()

    if provider == "kraken":
        return KrakenMarketDataAdapter(
            api_url=str(settings.kraken_api_url),
            websocket_url=str(settings.kraken_websocket_url),
        )

    raise MarketDataAdapterError(
        "Unsupported market-data provider adapter: "
        f"{provider or '<empty>'}"
    )


__all__ = [
    "KrakenMarketDataAdapter",
    "MarketDataAdapter",
    "MarketDataAdapterError",
    "RealtimeTicker",
    "create_market_data_adapter",
]
