"""Public OKX EEA USDC market data. No order submission or LIVE authority.

Prices and depth are quoted in USDC, *not* USD. This adapter deliberately
accepts only explicit /USDC symbols to prevent rewriting historic Kraken/USD
market data under a misleading instrument identity.
"""
from __future__ import annotations

from datetime import datetime, timezone
from decimal import Decimal, InvalidOperation
from typing import Any

import httpx


class OKXMarketDataError(RuntimeError):
    pass


INSTRUMENTS = {
    "BTC/USDC": "BTC-USDC",
    "ETH/USDC": "ETH-USDC",
}

BARS = {
    1: "1m", 5: "5m", 15: "15m", 30: "30m",
    60: "1H", 120: "2H", 240: "4H", 360: "6Hutc",
    720: "12Hutc", 1440: "1Dutc", 10080: "1Wutc",
}


def instrument_for(symbol: str) -> str:
    try:
        return INSTRUMENTS[symbol.strip().upper()]
    except KeyError as exc:
        raise OKXMarketDataError(
            f"Unsupported OKX EEA USDC symbol: {symbol}"
        ) from exc


def _decimal(value: Any, *, positive: bool = False) -> Decimal:
    try:
        result = Decimal(str(value))
    except (TypeError, ValueError, InvalidOperation) as exc:
        raise OKXMarketDataError("Invalid OKX numeric value") from exc
    if not result.is_finite() or (positive and result <= 0):
        raise OKXMarketDataError("Invalid OKX numeric value")
    return result


def _time(value: Any) -> datetime:
    try:
        return datetime.fromtimestamp(int(value) / 1000, tz=timezone.utc)
    except (ValueError, TypeError, OverflowError) as exc:
        raise OKXMarketDataError("Invalid OKX timestamp") from exc


def _data(payload: Any) -> list[Any]:
    if not isinstance(payload, dict) or str(payload.get("code")) != "0":
        raise OKXMarketDataError(
            f"OKX public API failed: {str(payload.get('msg', 'unknown'))[:160] if isinstance(payload, dict) else 'invalid payload'}"
        )
    items = payload.get("data")
    if not isinstance(items, list) or not items:
        raise OKXMarketDataError("OKX public API returned no data")
    return items


def parse_ticker(symbol: str, payload: Any) -> dict[str, Any]:
    item = _data(payload)[0]
    if not isinstance(item, dict) or item.get("instId") != instrument_for(symbol):
        raise OKXMarketDataError("OKX ticker instrument mismatch")
    last = _decimal(item.get("last"), positive=True)
    bid = _decimal(item.get("bidPx"), positive=True)
    ask = _decimal(item.get("askPx"), positive=True)
    volume = _decimal(item.get("vol24h"))
    quote_volume = _decimal(item.get("volCcy24h"))
    if volume < 0 or quote_volume < 0 or ask < bid:
        raise OKXMarketDataError("Invalid OKX ticker prices or volume")
    vwap = quote_volume / volume if volume > 0 and quote_volume > 0 else last
    return {
        "exchange": "okx", "symbol": symbol,
        "observed_at": _time(item.get("ts")).isoformat(),
        "last_price": str(last),
        "bid_price": str(bid), "ask_price": str(ask),
        "volume_24h_base": str(volume), "vwap_24h": str(vwap),
        "low_24h": str(_decimal(item.get("low24h"), positive=True)),
        "high_24h": str(_decimal(item.get("high24h"), positive=True)),
        "open_24h": str(_decimal(item.get("open24h"), positive=True)),
    }


def parse_candles(
    symbol: str,
    payload: Any,
    *,
    interval_minutes: int,
    limit: int,
) -> list[dict[str, Any]]:
    instrument_for(symbol)
    if interval_minutes not in BARS or not 1 <= limit <= 300:
        raise OKXMarketDataError("Invalid OKX candle interval or limit")
    parsed = []
    for row in _data(payload):
        if not isinstance(row, list) or len(row) < 9:
            raise OKXMarketDataError("Invalid OKX candle")
        # The current, unfinished bar is never training/decision evidence.
        if str(row[8]) != "1":
            continue
        opened = _time(row[0])
        opening, high, low, close = (
            _decimal(value, positive=True) for value in row[1:5]
        )
        base_volume = _decimal(row[5])
        # OKX volCcyQuote (index 7) explicitly uses the quote currency.
        quote_volume = _decimal(row[7])
        if (
            base_volume <= 0 or quote_volume <= 0
            or high < max(opening, close)
            or low > min(opening, close) or high < low
        ):
            continue
        parsed.append({
            "exchange": "okx", "symbol": symbol,
            "interval_minutes": interval_minutes,
            "open_time": opened.isoformat(),
            "open": str(opening), "high": str(high),
            "low": str(low), "close": str(close),
            "vwap": str(quote_volume / base_volume),
            "volume_base": str(base_volume),
            # Public OKX candlesticks do not expose number of trades.
            "trade_count": 0,
            "updated_at": datetime.now(timezone.utc).isoformat(),
        })
    parsed.sort(key=lambda row: row["open_time"])
    return parsed[-limit:]


def parse_order_book(
    symbol: str,
    payload: Any,
    *,
    levels: int,
) -> dict[str, Any]:
    instrument_for(symbol)
    if not 1 <= levels <= 400:
        raise OKXMarketDataError("Invalid OKX order-book depth")
    book = _data(payload)[0]
    if not isinstance(book, dict):
        raise OKXMarketDataError("Invalid OKX order book")
    timestamp = _time(book.get("ts"))
    def parse_side(raw: Any) -> list[dict[str, Any]]:
        if not isinstance(raw, list) or not raw:
            raise OKXMarketDataError("Missing OKX depth")
        side = []
        for row in raw[:levels]:
            if not isinstance(row, list) or len(row) < 2:
                raise OKXMarketDataError("Invalid OKX depth row")
            price = _decimal(row[0], positive=True)
            quantity = _decimal(row[1])
            if quantity < 0:
                raise OKXMarketDataError("Negative OKX depth quantity")
            side.append({
                "price": str(price), "volume": str(quantity),
                "timestamp": int(timestamp.timestamp()),
            })
        return side
    bids, asks = parse_side(book.get("bids")), parse_side(book.get("asks"))
    best_bid = _decimal(bids[0]["price"])
    best_ask = _decimal(asks[0]["price"])
    if best_ask < best_bid:
        raise OKXMarketDataError("Crossed OKX order book")
    bid_depth = sum((_decimal(x["price"]) * _decimal(x["volume"]) for x in bids), Decimal(0))
    ask_depth = sum((_decimal(x["price"]) * _decimal(x["volume"]) for x in asks), Decimal(0))
    total = bid_depth + ask_depth
    return {
        "exchange": "okx", "symbol": symbol,
        "observed_at": timestamp.isoformat(),
        "best_bid": str(best_bid), "best_ask": str(best_ask),
        "spread_usd": str(best_ask - best_bid),
        "bid_depth_usd": str(bid_depth), "ask_depth_usd": str(ask_depth),
        "imbalance": str((bid_depth - ask_depth) / total if total else Decimal(0)),
        "levels": min(levels, len(bids), len(asks)),
        "bids": bids, "asks": asks,
    }


class OKXMarketDataClient:
    def __init__(self, base_url: str = "https://eea.okx.com") -> None:
        self.base_url = base_url.rstrip("/")

    async def _get(self, path: str, params: dict[str, Any]) -> Any:
        try:
            async with httpx.AsyncClient(timeout=15.0) as client:
                response = await client.get(
                    f"{self.base_url}{path}",
                    params=params,
                    headers={"Accept": "application/json",
                             "User-Agent": "TradingCenter/1.0"},
                )
                response.raise_for_status()
                payload = response.json()
        except (httpx.HTTPError, ValueError) as exc:
            raise OKXMarketDataError(
                f"OKX EEA market-data request failed: {path}"
            ) from exc
        return payload

    async def fetch_ticker(self, symbol: str) -> dict[str, Any]:
        return parse_ticker(
            symbol,
            await self._get(
                "/api/v5/market/ticker",
                {"instId": instrument_for(symbol)},
            ),
        )

    async def fetch_candles(
        self,
        symbol: str,
        *,
        interval_minutes: int = 1,
        limit: int = 5,
    ) -> list[dict[str, Any]]:
        if interval_minutes not in BARS or not 1 <= limit <= 300:
            raise OKXMarketDataError("Unsupported OKX candle request")
        return parse_candles(
            symbol,
            await self._get(
                "/api/v5/market/candles",
                {
                    "instId": instrument_for(symbol),
                    "bar": BARS[interval_minutes],
                    "limit": str(limit),
                },
            ),
            interval_minutes=interval_minutes,
            limit=limit,
        )

    async def fetch_order_book(
        self, symbol: str, *, levels: int = 10,
    ) -> dict[str, Any]:
        if not 1 <= levels <= 400:
            raise OKXMarketDataError("Invalid OKX depth")
        return parse_order_book(
            symbol,
            await self._get(
                "/api/v5/market/books",
                {"instId": instrument_for(symbol), "sz": str(levels)},
            ),
            levels=levels,
        )
