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
from app.services.market_data.okx import (
    OKXMarketDataClient,
    OKXMarketDataError,
    instrument_for,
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


class OKXMarketDataAdapter:
    """OKX EEA public data, strictly USDC-quoted and non-executing."""

    provider = "okx"

    def __init__(self, *, api_url: str, websocket_url: str) -> None:
        self.websocket_url = websocket_url
        self._client = OKXMarketDataClient(api_url)

    async def fetch_ticker(self, symbol: str) -> dict[str, Any]:
        try:
            return await self._client.fetch_ticker(symbol)
        except OKXMarketDataError as exc:
            raise MarketDataAdapterError(f"okx ticker failed: {exc}") from exc

    async def fetch_candles(
        self,
        symbol: str,
        *,
        interval_minutes: int = 1,
        limit: int = 5,
    ) -> list[dict[str, Any]]:
        try:
            return await self._client.fetch_candles(
                symbol, interval_minutes=interval_minutes, limit=limit
            )
        except OKXMarketDataError as exc:
            raise MarketDataAdapterError(f"okx candles failed: {exc}") from exc

    async def fetch_order_book(
        self,
        symbol: str,
        *,
        levels: int = 10,
    ) -> dict[str, Any]:
        try:
            return await self._client.fetch_order_book(symbol, levels=levels)
        except OKXMarketDataError as exc:
            raise MarketDataAdapterError(f"okx book failed: {exc}") from exc

    async def stream_tickers(
        self, *, symbols: list[str],
    ) -> AsyncIterator[RealtimeTicker]:
        from app.services.market_data.okx_ticker_websocket import (
            stream_okx_tickers,
        )
        try:
            async for ticker in stream_okx_tickers(
                url=self.websocket_url, symbols=symbols,
            ):
                yield ticker
        except OKXMarketDataError as exc:
            raise MarketDataAdapterError(f"okx websocket failed: {exc}") from exc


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

    if provider == "okx":
        # USDC-quoted prices must not be valued against legacy USD PAPER
        # cash/positions until the quote-accounting cutover is designed and
        # existing positions are reconciled. This public adapter can be
        # tested independently but cannot activate unsafe PAPER execution.
        execution_mode = getattr(
            settings.execution_mode, "value", settings.execution_mode
        )
        if str(execution_mode).lower() in {"paper", "live"}:
            raise MarketDataAdapterError(
                "OKX USDC PAPER cutover blocked: legacy account balances "
                "and open position prices are denominated in USD"
            )
        # Fail closed instead of using Kraken/USD identities for USDC prices.
        for symbol in settings.market_data_symbol_list:
            try:
                instrument_for(symbol)
            except OKXMarketDataError as exc:
                raise MarketDataAdapterError(str(exc)) from exc
        return OKXMarketDataAdapter(
            api_url=str(settings.okx_api_url),
            websocket_url=str(settings.okx_websocket_url),
        )

    raise MarketDataAdapterError(
        "Unsupported market-data provider adapter: "
        f"{provider or '<empty>'}"
    )


__all__ = [
    "KrakenMarketDataAdapter",
    "OKXMarketDataAdapter",
    "MarketDataAdapter",
    "MarketDataAdapterError",
    "RealtimeTicker",
    "create_market_data_adapter",
]
