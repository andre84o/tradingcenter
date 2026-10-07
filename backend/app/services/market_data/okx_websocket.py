from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime
from decimal import Decimal
from typing import Any


class OKXVenueObserverError(RuntimeError):
    pass


@dataclass(frozen=True)
class OKXBookObservation:
    instrument_id: str
    observed_at: datetime
    best_bid: Decimal
    best_ask: Decimal
    bid_size_base: Decimal
    ask_size_base: Decimal
    bid_depth_quote: Decimal
    ask_depth_quote: Decimal
    depth_levels: int

    def as_record(self) -> dict[str, Any]:
        return {
            "venue": "okx",
            "instrument_id": self.instrument_id,
            "observed_at": self.observed_at,
            "best_bid": self.best_bid,
            "best_ask": self.best_ask,
            "bid_size_base": self.bid_size_base,
            "ask_size_base": self.ask_size_base,
            "bid_depth_quote": self.bid_depth_quote,
            "ask_depth_quote": self.ask_depth_quote,
            "depth_levels": self.depth_levels,
        }
