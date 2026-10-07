import asyncio
from datetime import datetime, timezone
from decimal import Decimal
from types import SimpleNamespace

import pytest

from app.services.market_data.okx_websocket import (
    OKXVenueObserverError,
    build_observation,
    build_subscription,
)
from app.workers import okx_venue_observer


def _row(*, bid: str, ask: str, ts: str) -> tuple[dict, dict]:
    bbo = {
        "bids": [[bid, "1.5", "0", "1"]],
        "asks": [[ask, "0.5", "0", "1"]],
        "ts": ts,
    }
    book = {
        "bids": [
            [bid, "1.5", "0", "1"],
            ["99.9", "2", "0", "1"],
        ],
        "asks": [
            [ask, "0.5", "0", "1"],
            ["100.2", "3", "0", "1"],
        ],
        "ts": ts,
    }
    return bbo, book


def test_build_subscription_uses_public_bbo_and_books5() -> None:
    payload = build_subscription(
        ["BTC-USDT", "ETH-USDT", "BTC-USDT"]
    )

    assert payload["id"] == "tradingcenter1"
    assert payload["op"] == "subscribe"
    assert payload["args"] == [
        {"channel": "bbo-tbt", "instId": "BTC-USDT"},
        {"channel": "books5", "instId": "BTC-USDT"},
        {"channel": "bbo-tbt", "instId": "ETH-USDT"},
        {"channel": "books5", "instId": "ETH-USDT"},
    ]


def test_build_observation_preserves_depth_and_spread() -> None:
    bbo, book = _row(
        bid="100",
        ask="100.1",
        ts="1791360000000",
    )

    observation = build_observation(
        instrument_id="BTC-USDT",
        bbo_row=bbo,
        book_row=book,
    )
    record = observation.as_record()

    assert record["venue"] == "okx"
    assert record["base_asset"] == "BTC"
    assert record["quote_asset"] == "USDT"
    assert record["best_bid"] == Decimal("100")
    assert record["best_ask"] == Decimal("100.1")
    assert record["bid_depth_quote"] == Decimal("349.80")
    assert record["ask_depth_quote"] == Decimal("350.65")
    assert record["depth_levels"] == 2
    assert record["bids"] == [
        ["100", "1.5"],
        ["99.9", "2"],
    ]
    assert record["asks"] == [
        ["100.1", "0.5"],
        ["100.2", "3"],
    ]
    assert record["provenance"]["execution_authority"] is False
    assert record["observed_at"] == datetime(
        2026,
        10,
        7,
        8,
        0,
        tzinfo=timezone.utc,
    )


def test_build_observation_rejects_crossed_bbo() -> None:
    bbo, book = _row(
        bid="101",
        ask="100",
        ts="1791360000000",
    )

    with pytest.raises(
        OKXVenueObserverError,
        match="crossed BBO",
    ):
        build_observation(
            instrument_id="BTC-USDT",
            bbo_row=bbo,
            book_row=book,
        )


class FakeRepository:
    def __init__(self) -> None:
        self.rows = []

    async def save_observation(self, row):
        self.rows.append(row)


def test_worker_throttles_persistence(monkeypatch) -> None:
    bbo, book = _row(
        bid="100",
        ask="100.1",
        ts="1791360000000",
    )
    observation = build_observation(
        instrument_id="BTC-USDT",
        bbo_row=bbo,
        book_row=book,
    )
    repository = FakeRepository()
    worker = okx_venue_observer.OKXVenueObserverWorker(
        settings=SimpleNamespace(
            okx_venue_observer_persist_seconds=10.0,
        ),
        repository=repository,
    )

    times = iter([100.0, 105.0, 111.0])
    monkeypatch.setattr(
        okx_venue_observer.time,
        "monotonic",
        lambda: next(times),
    )

    assert asyncio.run(
        worker.handle_observation(observation)
    ) is True
    assert asyncio.run(
        worker.handle_observation(observation)
    ) is False
    assert asyncio.run(
        worker.handle_observation(observation)
    ) is True
    assert len(repository.rows) == 2
