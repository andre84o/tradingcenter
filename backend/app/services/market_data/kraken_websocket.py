from __future__ import annotations

import json
from dataclasses import dataclass
from datetime import datetime, timezone
from decimal import Decimal, InvalidOperation
from typing import Any, AsyncIterator

from websockets.asyncio.client import connect


class KrakenWebSocketError(RuntimeError):
    pass


@dataclass(frozen=True)
class KrakenTicker:
    symbol: str
    observed_at: datetime
    last_price: Decimal
    bid_price: Decimal
    ask_price: Decimal

    @property
    def exchange(self) -> str:
        return "kraken"

    @property
    def source(self) -> str:
        return "kraken_ws_v2"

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


def build_ticker_subscription(symbols: list[str]) -> dict[str, Any]:
    normalized = list(
        dict.fromkeys(
            symbol.strip().upper()
            for symbol in symbols
            if symbol.strip()
        )
    )
    if not normalized:
        raise KrakenWebSocketError(
            "Kraken WebSocket subscription requires symbols"
        )
    return {
        "method": "subscribe",
        "params": {
            "channel": "ticker",
            "symbol": normalized,
            "event_trigger": "bbo",
            "snapshot": True,
        },
    }


def _positive_decimal(value: Any, *, field: str) -> Decimal:
    try:
        parsed = Decimal(str(value))
    except (InvalidOperation, TypeError, ValueError) as exc:
        raise KrakenWebSocketError(
            f"Kraken ticker has invalid {field}"
        ) from exc
    if parsed <= 0:
        raise KrakenWebSocketError(
            f"Kraken ticker has non-positive {field}"
        )
    return parsed


def _timestamp(value: Any) -> datetime:
    if not value:
        return datetime.now(timezone.utc)
    try:
        parsed = datetime.fromisoformat(
            str(value).replace("Z", "+00:00")
        )
    except ValueError as exc:
        raise KrakenWebSocketError(
            "Kraken ticker has invalid timestamp"
        ) from exc
    if parsed.tzinfo is None:
        parsed = parsed.replace(tzinfo=timezone.utc)
    return parsed.astimezone(timezone.utc)


def parse_ticker_message(
    payload: dict[str, Any],
) -> list[KrakenTicker]:
    if payload.get("channel") != "ticker":
        return []
    if payload.get("type") not in {"snapshot", "update"}:
        return []

    data = payload.get("data")
    if not isinstance(data, list):
        raise KrakenWebSocketError(
            "Kraken ticker data must be a list"
        )

    tickers: list[KrakenTicker] = []
    for row in data:
        if not isinstance(row, dict):
            raise KrakenWebSocketError(
                "Kraken ticker row must be an object"
            )
        symbol = str(row.get("symbol") or "").strip().upper()
        if not symbol:
            raise KrakenWebSocketError(
                "Kraken ticker row is missing symbol"
            )
        tickers.append(
            KrakenTicker(
                symbol=symbol,
                observed_at=_timestamp(row.get("timestamp")),
                last_price=_positive_decimal(
                    row.get("last"),
                    field="last",
                ),
                bid_price=_positive_decimal(
                    row.get("bid"),
                    field="bid",
                ),
                ask_price=_positive_decimal(
                    row.get("ask"),
                    field="ask",
                ),
            )
        )
    return tickers


async def stream_kraken_tickers(
    *,
    url: str,
    symbols: list[str],
) -> AsyncIterator[KrakenTicker]:
    subscription = build_ticker_subscription(symbols)

    async with connect(
        url,
        ping_interval=20,
        ping_timeout=20,
        close_timeout=5,
        max_queue=1024,
    ) as websocket:
        await websocket.send(json.dumps(subscription))

        async for raw_message in websocket:
            if isinstance(raw_message, bytes):
                raw_message = raw_message.decode("utf-8")
            try:
                payload = json.loads(raw_message)
            except (json.JSONDecodeError, TypeError) as exc:
                raise KrakenWebSocketError(
                    "Kraken WebSocket returned invalid JSON"
                ) from exc
            if not isinstance(payload, dict):
                continue

            if payload.get("method") == "subscribe":
                if payload.get("success") is False:
                    raise KrakenWebSocketError(
                        "Kraken ticker subscription failed: "
                        f"{payload.get('error') or 'unknown error'}"
                    )
                continue

            for ticker in parse_ticker_message(payload):
                yield ticker
