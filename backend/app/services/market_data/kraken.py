from datetime import datetime, timezone
from decimal import Decimal
from typing import Any

import httpx


class MarketDataError(RuntimeError):
    pass


KRAKEN_PAIRS = {
    "BTC/USD": "XBTUSD",
    "ETH/USD": "ETHUSD",
    "XRP/USD": "XRPUSD",
    "DOGE/USD": "XDGUSD",
}


def _decimal(value: Any) -> Decimal:
    return Decimal(str(value))


def _first_result(payload: dict[str, Any]) -> Any:
    errors = payload.get("error") or []
    if errors:
        raise MarketDataError(f"Kraken returned errors: {', '.join(map(str, errors))}")

    result = payload.get("result")
    if not isinstance(result, dict) or not result:
        raise MarketDataError("Kraken returned an empty result")

    for key, value in result.items():
        if key != "last":
            return value

    raise MarketDataError("Kraken returned no market result")


def parse_ticker(
    *,
    symbol: str,
    payload: dict[str, Any],
    observed_at: datetime,
) -> dict[str, Any]:
    data = _first_result(payload)

    return {
        "exchange": "kraken",
        "symbol": symbol,
        "observed_at": observed_at.isoformat(),
        "last_price": str(_decimal(data["c"][0])),
        "bid_price": str(_decimal(data["b"][0])),
        "ask_price": str(_decimal(data["a"][0])),
        "volume_24h_base": str(_decimal(data["v"][1])),
        "vwap_24h": str(_decimal(data["p"][1])),
        "low_24h": str(_decimal(data["l"][1])),
        "high_24h": str(_decimal(data["h"][1])),
        "open_24h": str(_decimal(data["o"])),
    }


def parse_candles(
    *,
    symbol: str,
    payload: dict[str, Any],
    interval_minutes: int,
    limit: int,
) -> list[dict[str, Any]]:
    rows = _first_result(payload)
    if not isinstance(rows, list):
        raise MarketDataError("Kraken returned invalid OHLC data")

    candles: list[dict[str, Any]] = []

    for row in rows[-limit:]:
        if not isinstance(row, list) or len(row) < 8:
            raise MarketDataError("Kraken returned an invalid OHLC row")

        open_time = datetime.fromtimestamp(int(row[0]), tz=timezone.utc)
        open_price = _decimal(row[1])
        high_price = _decimal(row[2])
        low_price = _decimal(row[3])
        close_price = _decimal(row[4])
        vwap = _decimal(row[5])
        volume_base = _decimal(row[6])
        trade_count = int(row[7])

        # Kraken may include the current empty interval with valid OHLC
        # prices but zero VWAP/volume/trades. It is not a usable candle
        # and violates the persisted candle contract (vwap > 0).
        if (
            open_price <= 0
            or high_price <= 0
            or low_price <= 0
            or close_price <= 0
            or vwap <= 0
        ):
            continue

        candles.append(
            {
                "exchange": "kraken",
                "symbol": symbol,
                "interval_minutes": interval_minutes,
                "open_time": open_time.isoformat(),
                "open": str(open_price),
                "high": str(high_price),
                "low": str(low_price),
                "close": str(close_price),
                "vwap": str(vwap),
                "volume_base": str(volume_base),
                "trade_count": trade_count,
                "updated_at": datetime.now(timezone.utc).isoformat(),
            }
        )

    return candles


def parse_order_book(
    *,
    symbol: str,
    payload: dict[str, Any],
    observed_at: datetime,
    levels: int,
) -> dict[str, Any]:
    data = _first_result(payload)
    raw_bids = data.get("bids") or []
    raw_asks = data.get("asks") or []

    if not raw_bids or not raw_asks:
        raise MarketDataError("Kraken returned an empty order book")

    bids = [
        {
            "price": str(_decimal(level[0])),
            "volume": str(_decimal(level[1])),
            "timestamp": int(level[2]),
        }
        for level in raw_bids[:levels]
    ]
    asks = [
        {
            "price": str(_decimal(level[0])),
            "volume": str(_decimal(level[1])),
            "timestamp": int(level[2]),
        }
        for level in raw_asks[:levels]
    ]

    bid_depth = sum(
        _decimal(level["price"]) * _decimal(level["volume"])
        for level in bids
    )
    ask_depth = sum(
        _decimal(level["price"]) * _decimal(level["volume"])
        for level in asks
    )
    total_depth = bid_depth + ask_depth
    imbalance = (
        (bid_depth - ask_depth) / total_depth
        if total_depth > 0
        else Decimal("0")
    )

    best_bid = _decimal(bids[0]["price"])
    best_ask = _decimal(asks[0]["price"])

    return {
        "exchange": "kraken",
        "symbol": symbol,
        "observed_at": observed_at.isoformat(),
        "best_bid": str(best_bid),
        "best_ask": str(best_ask),
        "spread_usd": str(best_ask - best_bid),
        "bid_depth_usd": str(bid_depth),
        "ask_depth_usd": str(ask_depth),
        "imbalance": str(imbalance),
        "levels": min(levels, len(bids), len(asks)),
        "bids": bids,
        "asks": asks,
    }


class KrakenMarketDataClient:
    def __init__(self, base_url: str = "https://api.kraken.com/0") -> None:
        self.base_url = base_url.rstrip("/")

    def _pair(self, symbol: str) -> str:
        try:
            return KRAKEN_PAIRS[symbol]
        except KeyError as exc:
            raise MarketDataError(f"Unsupported Kraken symbol: {symbol}") from exc

    async def _get(
        self,
        endpoint: str,
        *,
        params: dict[str, Any],
    ) -> dict[str, Any]:
        try:
            async with httpx.AsyncClient(timeout=15.0) as client:
                response = await client.get(
                    f"{self.base_url}/{endpoint}",
                    params=params,
                    headers={
                        "Accept": "application/json",
                        "User-Agent": "TradingCenter/0.1",
                    },
                )
                response.raise_for_status()
        except httpx.HTTPError as exc:
            raise MarketDataError(
                f"Kraken request failed for {endpoint}"
            ) from exc

        payload = response.json()
        if not isinstance(payload, dict):
            raise MarketDataError("Kraken returned invalid JSON")

        return payload

    async def fetch_ticker(self, symbol: str) -> dict[str, Any]:
        observed_at = datetime.now(timezone.utc)
        payload = await self._get(
            "public/Ticker",
            params={"pair": self._pair(symbol)},
        )
        return parse_ticker(
            symbol=symbol,
            payload=payload,
            observed_at=observed_at,
        )

    async def fetch_candles(
        self,
        symbol: str,
        *,
        interval_minutes: int = 1,
        limit: int = 5,
    ) -> list[dict[str, Any]]:
        payload = await self._get(
            "public/OHLC",
            params={
                "pair": self._pair(symbol),
                "interval": interval_minutes,
            },
        )
        return parse_candles(
            symbol=symbol,
            payload=payload,
            interval_minutes=interval_minutes,
            limit=limit,
        )

    async def fetch_order_book(
        self,
        symbol: str,
        *,
        levels: int = 10,
    ) -> dict[str, Any]:
        observed_at = datetime.now(timezone.utc)
        payload = await self._get(
            "public/Depth",
            params={
                "pair": self._pair(symbol),
                "count": levels,
            },
        )
        return parse_order_book(
            symbol=symbol,
            payload=payload,
            observed_at=observed_at,
            levels=levels,
        )
