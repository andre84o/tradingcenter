"""OKX history for research (P7): candles and funding, public endpoints only.

docs/multi-venue-inventory.md, "OKX-historik (P7)". Reads closed OKX
candles (trade prices for SPOT and FUTURES, mark and index prices for
FUTURES) and published funding rates, page by page backwards in time, for
``backend/scripts/import_okx_history.py``. Read-only, allow-listed paths,
no credentials. Only confirmed (closed) candles are kept; nothing is filled,
interpolated or converted: prices stay in the instrument's own currency.
"""
from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime, timezone
from decimal import Decimal, InvalidOperation
from typing import Any, AsyncIterator, Awaitable, Callable, Mapping

from app.services.market_data.okx import BARS
from app.services.market_data.okx_futures import OKXFuturesError, _OKXHttp

HISTORY_PATHS = frozenset({
    "/api/v5/market/history-candles",
    "/api/v5/market/history-mark-price-candles",
    "/api/v5/market/history-index-candles",
    "/api/v5/public/funding-rate-history",
})
CANDLE_PATHS = {
    "trade": "/api/v5/market/history-candles",
    "mark": "/api/v5/market/history-mark-price-candles",
    "index": "/api/v5/market/history-index-candles",
}
PAGE_LIMIT = 100
# OKX allows 20 history-candle and 10 funding-history requests per 2 s.
CANDLE_PAGE_PAUSE_SECONDS = 0.15
FUNDING_PAGE_PAUSE_SECONDS = 0.25
MAX_PAGES = 100_000
SOURCE = "okx_public_history_v1"


def _ms(value: datetime) -> int:
    return int(value.timestamp() * 1000)


def _time(value: Any) -> datetime:
    try:
        return datetime.fromtimestamp(int(str(value)) / 1000, tz=timezone.utc)
    except (TypeError, ValueError) as exc:
        raise OKXFuturesError("invalid_history", f"invalid OKX time: {value!r}") from exc


def _dec(value: Any) -> Decimal | None:
    if value is None or str(value).strip() == "":
        return None
    try:
        parsed = Decimal(str(value))
    except InvalidOperation as exc:
        raise OKXFuturesError("invalid_history", f"invalid OKX number: {value!r}") from exc
    if not parsed.is_finite():
        raise OKXFuturesError("invalid_history", f"invalid OKX number: {value!r}")
    return parsed


def _data(payload: Any) -> list[Any]:
    if not isinstance(payload, dict) or str(payload.get("code")) != "0":
        code = payload.get("code") if isinstance(payload, dict) else None
        raise OKXFuturesError(f"okx_code_{code}", "OKX history request refused")
    data = payload.get("data")
    if not isinstance(data, list):
        raise OKXFuturesError("invalid_history", "OKX history without data")
    return data


@dataclass(frozen=True)
class HistoryTarget:
    """What one import reads: an instrument, a price kind and an interval."""

    market_type: str           # SPOT | FUTURES
    internal_symbol: str       # BTC/USDC, BTC/USD:XPERP
    instrument_id: str         # OKX instId the request uses
    price_kind: str            # trade | mark | index
    price_currency: str
    interval_minutes: int

    def __post_init__(self) -> None:
        if self.market_type not in {"SPOT", "FUTURES"}:
            raise ValueError("market_type must be SPOT or FUTURES")
        if self.price_kind not in CANDLE_PATHS:
            raise ValueError("price_kind must be trade, mark or index")
        if self.market_type == "SPOT" and self.price_kind != "trade":
            raise ValueError("SPOT has trade candles only")
        if (":" in self.internal_symbol) != (self.market_type == "FUTURES"):
            raise ValueError("a FUTURES symbol has ':' and a SPOT symbol none")
        if self.interval_minutes not in BARS:
            raise ValueError(f"unsupported OKX interval: {self.interval_minutes}")

    @property
    def bar(self) -> str:
        return BARS[self.interval_minutes]


def parse_history_candles(
    target: HistoryTarget, payload: Any
) -> tuple[list[dict[str, Any]], int]:
    """Closed candles of one page and the number of rows skipped.

    Trade rows are ``[ts, o, h, l, c, vol, volCcy, volCcyQuote, confirm]``
    (SPOT: ``vol`` is base; FUTURES: ``vol`` is contracts and ``volCcy``
    base); mark and index rows are ``[ts, o, h, l, c, confirm]``. An
    unfinished bar (``confirm != 1``) or an inconsistent OHLC row is
    skipped and counted, never repaired.
    """
    trade = target.price_kind == "trade"
    width = 9 if trade else 6
    rows: list[dict[str, Any]] = []
    skipped = 0
    for raw in _data(payload):
        if not isinstance(raw, list) or len(raw) < width:
            raise OKXFuturesError("invalid_history", "malformed OKX candle row")
        if str(raw[width - 1]) != "1":
            skipped += 1
            continue
        opening, high, low, close = (_dec(value) for value in raw[1:5])
        if (
            None in (opening, high, low, close)
            or min(opening, high, low, close) <= 0
            or high < max(opening, close)
            or low > min(opening, close)
        ):
            skipped += 1
            continue
        row: dict[str, Any] = {
            "venue": "okx",
            "market_type": target.market_type,
            "instrument_id": target.instrument_id,
            "internal_symbol": target.internal_symbol,
            "price_kind": target.price_kind,
            "price_currency": target.price_currency,
            "interval_minutes": target.interval_minutes,
            "open_time": _time(raw[0]),
            "open": opening, "high": high, "low": low, "close": close,
            "volume_base": None,
            "volume_quote": None,
            "volume_contracts": None,
            "source": SOURCE,
        }
        if trade:
            first, ccy, quote = _dec(raw[5]), _dec(raw[6]), _dec(raw[7])
            if target.market_type == "SPOT":
                row["volume_base"] = first
            else:
                row["volume_contracts"] = first
                row["volume_base"] = ccy
            row["volume_quote"] = quote
            if row["volume_base"] is None or row["volume_base"] < 0:
                skipped += 1
                continue
        rows.append(row)
    return rows, skipped


def parse_funding_history(
    *, instrument_id: str, internal_symbol: str, payload: Any
) -> list[dict[str, Any]]:
    """Published funding rates of one page; another instrument is refused."""
    rows = []
    for raw in _data(payload):
        if not isinstance(raw, Mapping):
            raise OKXFuturesError("invalid_history", "malformed OKX funding row")
        if raw.get("instId") != instrument_id:
            raise OKXFuturesError("instrument_mismatch", "funding for another instrument")
        rate = _dec(raw.get("fundingRate"))
        if rate is None:
            raise OKXFuturesError("invalid_history", "funding row without a rate")
        rows.append({
            "venue": "okx",
            "instrument_id": instrument_id,
            "internal_symbol": internal_symbol,
            "funding_time": _time(raw.get("fundingTime")),
            "funding_rate": rate,
            "realized_rate": _dec(raw.get("realizedRate")),
            "method": str(raw.get("method") or "") or None,
            "source": SOURCE,
        })
    return rows


async def iter_pages_backwards(
    *,
    start: datetime,
    end: datetime,
    fetch: Callable[[int], Awaitable[list[tuple[datetime, Any]]]],
) -> AsyncIterator[list[Any]]:
    """Walk OKX ``after`` pagination from ``end`` back to ``start``.

    ``fetch(after_ms)`` returns ``(time, row)`` pairs older than ``after``.
    Yields the rows with ``start <= time < end``; stops at an empty page,
    at ``start``, or fails if a page makes no progress.
    """
    if start >= end:
        raise ValueError("start must be before end")
    after = _ms(end)
    for _ in range(MAX_PAGES):
        page = await fetch(after)
        if not page:
            return
        times = [at for at, _ in page]
        oldest = min(times)
        if _ms(oldest) >= after:
            raise OKXFuturesError("no_progress", "OKX pagination did not move back")
        yield [row for at, row in page if start <= at < end]
        if oldest <= start:
            return
        after = _ms(oldest)
    raise OKXFuturesError("too_many_pages", "OKX history import exceeded MAX_PAGES")


class OKXHistoryClient(_OKXHttp):
    """Public OKX history endpoints (no credentials, allow-listed paths)."""

    async def candles(
        self,
        target: HistoryTarget,
        *,
        start: datetime,
        end: datetime,
        stats: dict[str, int] | None = None,
    ) -> AsyncIterator[list[dict[str, Any]]]:
        """Pages of closed candles ``start <= open_time < end``, newest
        first. ``stats["skipped"]`` counts unfinished or invalid rows."""
        path = CANDLE_PATHS[target.price_kind]
        counters = stats if stats is not None else {}
        counters.setdefault("skipped", 0)

        async def fetch(after: int) -> list[tuple[datetime, Any]]:
            payload = await self._request(
                path,
                {
                    "instId": target.instrument_id,
                    "bar": target.bar,
                    "after": str(after),
                    "limit": str(PAGE_LIMIT),
                },
                allowed=HISTORY_PATHS,
            )
            await self._sleep(CANDLE_PAGE_PAUSE_SECONDS)
            rows, skipped = parse_history_candles(target, payload)
            counters["skipped"] += skipped
            kept = {row["open_time"]: row for row in rows}
            # Every raw row moves the cursor, a skipped one yields nothing.
            return [
                (_time(raw[0]), kept.get(_time(raw[0])))
                for raw in _data(payload)
            ]

        async for page in iter_pages_backwards(start=start, end=end, fetch=fetch):
            yield [row for row in page if row is not None]

    async def funding(
        self,
        *,
        instrument_id: str,
        internal_symbol: str,
        start: datetime,
        end: datetime,
    ) -> AsyncIterator[list[dict[str, Any]]]:
        async def fetch(after: int) -> list[tuple[datetime, Any]]:
            payload = await self._request(
                "/api/v5/public/funding-rate-history",
                {"instId": instrument_id, "after": str(after), "limit": str(PAGE_LIMIT)},
                allowed=HISTORY_PATHS,
            )
            await self._sleep(FUNDING_PAGE_PAUSE_SECONDS)
            rows = parse_funding_history(
                instrument_id=instrument_id,
                internal_symbol=internal_symbol,
                payload=payload,
            )
            return [(row["funding_time"], row) for row in rows]

        async for page in iter_pages_backwards(start=start, end=end, fetch=fetch):
            yield page


__all__ = [
    "CANDLE_PATHS",
    "HISTORY_PATHS",
    "HistoryTarget",
    "OKXHistoryClient",
    "iter_pages_backwards",
    "parse_funding_history",
    "parse_history_candles",
]
