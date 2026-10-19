"""Public OKX EEA spot tickers, only explicit /USDC identities."""
from __future__ import annotations

import json
from datetime import datetime, timezone
from decimal import Decimal
from typing import AsyncIterator, Any

from websockets.asyncio.client import connect

from app.services.market_data.adapter import RealtimeTicker
from app.services.market_data.okx import (
    OKXMarketDataError,
    instrument_for,
    _decimal,
    _time,
)


def parse_okx_ticker_update(
    payload: dict[str, Any],
    symbol_by_instrument: dict[str, str],
) -> list[RealtimeTicker]:
    if payload.get("event") == "error":
        raise OKXMarketDataError(
            "OKX WebSocket subscription rejected: "
            + str(payload.get("msg") or payload.get("code"))
        )
    if payload.get("arg", {}).get("channel") != "tickers":
        return []
    rows = payload.get("data")
    if not isinstance(rows, list):
        raise OKXMarketDataError("OKX ticker update missing data")
    result = []
    for row in rows:
        if not isinstance(row, dict):
            raise OKXMarketDataError("Malformed OKX ticker update")
        instrument = str(row.get("instId") or "")
        symbol = symbol_by_instrument.get(instrument)
        if symbol is None:
            raise OKXMarketDataError("Unexpected OKX ticker instrument")
        bid = _decimal(row.get("bidPx"), positive=True)
        ask = _decimal(row.get("askPx"), positive=True)
        last = _decimal(row.get("last"), positive=True)
        if ask < bid:
            raise OKXMarketDataError("Crossed OKX ticker")
        result.append(RealtimeTicker(
            exchange="okx",
            source="okx_ws_v5_tickers",
            symbol=symbol,
            observed_at=_time(row.get("ts")),
            last_price=last, bid_price=bid, ask_price=ask,
        ))
    return result


async def stream_okx_tickers(
    *, url: str, symbols: list[str],
) -> AsyncIterator[RealtimeTicker]:
    mapping = {instrument_for(sym): sym for sym in symbols}
    if not mapping:
        raise OKXMarketDataError("At least one OKX ticker symbol required")
    async with connect(
        url,
        ping_interval=20,
        ping_timeout=20,
        close_timeout=5,
        max_queue=2048,
    ) as ws:
        await ws.send(json.dumps({
            "id": "tradingcenter-market",
            "op": "subscribe",
            "args": [
                {"channel": "tickers", "instId": inst}
                for inst in mapping
            ],
        }))
        async for message in ws:
            try:
                payload = json.loads(
                    message.decode("utf-8")
                    if isinstance(message, bytes) else message
                )
            except (TypeError, UnicodeError, json.JSONDecodeError) as exc:
                raise OKXMarketDataError("Malformed OKX WebSocket JSON") from exc
            if not isinstance(payload, dict):
                raise OKXMarketDataError("Malformed OKX WebSocket response")
            for ticker in parse_okx_ticker_update(payload, mapping):
                yield ticker
