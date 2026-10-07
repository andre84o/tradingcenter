from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime, timezone
from decimal import Decimal
from typing import Any


ZERO = Decimal("0")
BPS = Decimal("10000")


class OKXVenueObserverError(RuntimeError):
    pass


def split_instrument_id(value: str) -> tuple[str, str]:
    parts = value.strip().upper().split("-")
    if len(parts) != 2 or not all(parts):
        raise OKXVenueObserverError(
            "OKX spot instrument must use BASE-QUOTE"
        )
    return parts[0], parts[1]


def _levels(
    row: dict[str, Any],
    side: str,
) -> list[tuple[Decimal, Decimal]]:
    raw = row.get(side)
    if not isinstance(raw, list) or not raw:
        raise OKXVenueObserverError(
            f"OKX {side} are missing"
        )

    result: list[tuple[Decimal, Decimal]] = []
    for level in raw:
        if not isinstance(level, list) or len(level) < 2:
            raise OKXVenueObserverError(
                f"OKX {side} level is invalid"
            )
        price = Decimal(str(level[0]))
        size = Decimal(str(level[1]))
        if price <= ZERO or size < ZERO:
            raise OKXVenueObserverError(
                f"OKX {side} values are invalid"
            )
        result.append((price, size))
    return result


def _timestamp_ms(value: Any) -> datetime:
    try:
        millis = int(str(value))
    except (TypeError, ValueError) as exc:
        raise OKXVenueObserverError(
            "OKX timestamp is invalid"
        ) from exc

    return datetime.fromtimestamp(
        millis / 1000,
        tz=timezone.utc,
    )


@dataclass(frozen=True)
class OKXBookObservation:
    instrument_id: str
    observed_at: datetime
    bbo_observed_at: datetime
    book_observed_at: datetime
    best_bid: Decimal
    best_ask: Decimal
    bid_size_base: Decimal
    ask_size_base: Decimal
    bid_depth_quote: Decimal
    ask_depth_quote: Decimal
    depth_levels: int
    bids: tuple[tuple[Decimal, Decimal], ...]
    asks: tuple[tuple[Decimal, Decimal], ...]

    def as_record(self) -> dict[str, Any]:
        base, quote = split_instrument_id(
            self.instrument_id
        )
        mid = (
            self.best_bid + self.best_ask
        ) / Decimal("2")
        spread = self.best_ask - self.best_bid

        return {
            "venue": "okx",
            "instrument_id": self.instrument_id,
            "base_asset": base,
            "quote_asset": quote,
            "observed_at": self.observed_at,
            "bbo_observed_at": self.bbo_observed_at,
            "book_observed_at": self.book_observed_at,
            "best_bid": self.best_bid,
            "best_ask": self.best_ask,
            "mid_price": mid,
            "spread_quote": spread,
            "spread_bps": spread / mid * BPS,
            "bid_size_base": self.bid_size_base,
            "ask_size_base": self.ask_size_base,
            "bid_depth_quote": self.bid_depth_quote,
            "ask_depth_quote": self.ask_depth_quote,
            "depth_levels": self.depth_levels,
            "bids": [
                [str(price), str(size)]
                for price, size in self.bids
            ],
            "asks": [
                [str(price), str(size)]
                for price, size in self.asks
            ],
            "source": "okx_ws_v5_bbo_books5",
            "provenance": {
                "descriptive_only": True,
                "execution_authority": False,
                "channels": ["bbo-tbt", "books5"],
                "depth_quote_asset": quote,
            },
        }


def build_subscription(
    instruments: list[str],
) -> dict[str, Any]:
    normalized = list(
        dict.fromkeys(
            value.strip().upper()
            for value in instruments
            if value.strip()
        )
    )
    if not normalized:
        raise OKXVenueObserverError(
            "OKX observer requires instruments"
        )

    args: list[dict[str, str]] = []
    for instrument in normalized:
        split_instrument_id(instrument)
        args.append(
            {
                "channel": "bbo-tbt",
                "instId": instrument,
            }
        )
        args.append(
            {
                "channel": "books5",
                "instId": instrument,
            }
        )

    return {
        "id": "tradingcenter1",
        "op": "subscribe",
        "args": args,
    }


def build_observation(
    *,
    instrument_id: str,
    bbo_row: dict[str, Any],
    book_row: dict[str, Any],
) -> OKXBookObservation:
    bids = _levels(bbo_row, "bids")
    asks = _levels(bbo_row, "asks")
    depth_bids = _levels(book_row, "bids")
    depth_asks = _levels(book_row, "asks")

    if asks[0][0] < bids[0][0]:
        raise OKXVenueObserverError(
            "OKX crossed BBO"
        )

    bbo_at = _timestamp_ms(bbo_row.get("ts"))
    book_at = _timestamp_ms(book_row.get("ts"))
    observed_at = max(bbo_at, book_at)

    return OKXBookObservation(
        instrument_id=instrument_id.strip().upper(),
        observed_at=observed_at,
        bbo_observed_at=bbo_at,
        book_observed_at=book_at,
        best_bid=bids[0][0],
        best_ask=asks[0][0],
        bid_size_base=bids[0][1],
        ask_size_base=asks[0][1],
        bid_depth_quote=sum(
            (
                price * size
                for price, size in depth_bids
            ),
            ZERO,
        ),
        ask_depth_quote=sum(
            (
                price * size
                for price, size in depth_asks
            ),
            ZERO,
        ),
        depth_levels=min(
            len(depth_bids),
            len(depth_asks),
        ),
        bids=tuple(depth_bids),
        asks=tuple(depth_asks),
    )
