import asyncio
from datetime import datetime, timedelta, timezone
from decimal import Decimal
from types import SimpleNamespace

from app.services.market_data.adapter import RealtimeTicker
from app.workers import colony as colony_worker
from app.workers import realtime_execution


NOW = datetime(2026, 10, 4, 12, 0, tzinfo=timezone.utc)


class FakeMarketRepository:
    def __init__(self) -> None:
        self.saved_prices: list[dict] = []

    async def upsert_realtime_price(self, price: dict) -> int:
        self.saved_prices.append(price)
        return len(self.saved_prices)


class FakeRealtimeColonyRepository:
    def __init__(self, positions: list[dict]) -> None:
        self.positions = positions
        self.position_reads = 0

    async def get_realtime_open_positions(
        self,
        *,
        symbol: str,
    ) -> list[dict]:
        self.position_reads += 1
        return [
            row
            for row in self.positions
            if row["symbol"] == symbol
        ]


class FakeFallbackRepository:
    def __init__(
        self,
        *,
        fresh: bool,
        positions: list[dict],
        price: Decimal,
    ) -> None:
        self.fresh = fresh
        self.positions = positions
        self.price = price
        self.freshness_reads = 0
        self.position_reads = 0

    async def realtime_prices_fresh(
        self,
        *,
        exchange: str,
        symbols: list[str],
        max_age_seconds: int,
    ) -> bool:
        self.freshness_reads += 1
        assert exchange == "kraken"
        assert symbols == ["BTC/USD"]
        assert max_age_seconds == 30
        return self.fresh

    async def get_open_positions(
        self,
        agent_id: str,
    ) -> list[dict]:
        self.position_reads += 1
        return [
            row
            for row in self.positions
            if row["agent_id"] == agent_id
        ]

    async def get_latest_market_price(
        self,
        *,
        exchange: str,
        symbol: str,
    ) -> Decimal:
        assert exchange == "kraken"
        assert symbol == "BTC/USD"
        return self.price


def _position(
    *,
    agent_id: str = "agent-1",
    symbol: str = "BTC/USD",
    stop: str = "100",
    take: str = "120",
) -> dict:
    return {
        "agent_id": agent_id,
        "symbol": symbol,
        "stop_loss_price_usd": stop,
        "take_profit_price_usd": take,
        "max_exit_at": (NOW + timedelta(hours=1)).isoformat(),
    }


def test_realtime_worker_uses_provider_best_bid_for_protective_exit(
    monkeypatch,
) -> None:
    position = _position()
    market_repository = FakeMarketRepository()
    colony_repository = FakeRealtimeColonyRepository([position])
    settings = SimpleNamespace(
        realtime_price_persist_seconds=1.0,
        realtime_position_refresh_seconds=1.0,
    )
    captured: dict = {}

    async def fake_execute_paper_protective_exit(**kwargs) -> bool:
        captured.update(kwargs)
        return True

    monkeypatch.setattr(
        realtime_execution,
        "execute_paper_protective_exit",
        fake_execute_paper_protective_exit,
    )

    worker = realtime_execution.RealtimePaperExecutionWorker(
        settings=settings,
        market_repository=market_repository,
        colony_repository=colony_repository,
    )
    ticker = RealtimeTicker(
        exchange="example",
        source="example_ws",
        symbol="BTC/USD",
        observed_at=NOW,
        last_price=Decimal("99.50"),
        bid_price=Decimal("99"),
        ask_price=Decimal("100"),
    )

    closed = asyncio.run(worker.handle_ticker(ticker))

    assert closed == 1
    assert captured["trigger_price"] == Decimal("99")
    assert captured["execution_price"] == Decimal("99")
    assert captured["source"] == "example_ws"
    assert captured["exchange"] == "example"
    assert captured["market_reference"]["market_observation_id"] == 1
    assert captured["market_reference"]["bid_price_usd"] == "99"
    assert market_repository.saved_prices[0]["bid_price"] == Decimal("99")
    assert worker._positions["BTC/USD"] == []


def test_colony_skips_fallback_when_realtime_prices_are_fresh(
    monkeypatch,
) -> None:
    settings = SimpleNamespace(
        realtime_execution_enabled=True,
        market_data_symbol_list=["BTC/USD"],
        realtime_price_stale_seconds=30,
    )
    repository = FakeFallbackRepository(
        fresh=True,
        positions=[_position()],
        price=Decimal("99"),
    )

    monkeypatch.setattr(colony_worker, "get_settings", lambda: settings)

    closed = asyncio.run(
        colony_worker._process_protective_exits(
            repository=repository,
            agents=[{"id": "agent-1"}],
            exchange="kraken",
        )
    )

    assert closed == 0
    assert repository.freshness_reads == 1
    assert repository.position_reads == 0


def test_colony_uses_fallback_when_realtime_prices_are_stale(
    monkeypatch,
) -> None:
    settings = SimpleNamespace(
        realtime_execution_enabled=True,
        market_data_symbol_list=["BTC/USD"],
        realtime_price_stale_seconds=30,
    )
    repository = FakeFallbackRepository(
        fresh=False,
        positions=[_position()],
        price=Decimal("99"),
    )
    captured: dict = {}

    async def fake_execute_paper_protective_exit(**kwargs) -> bool:
        captured.update(kwargs)
        return True

    monkeypatch.setattr(colony_worker, "get_settings", lambda: settings)
    monkeypatch.setattr(
        colony_worker,
        "execute_paper_protective_exit",
        fake_execute_paper_protective_exit,
    )

    closed = asyncio.run(
        colony_worker._process_protective_exits(
            repository=repository,
            agents=[{"id": "agent-1"}],
            exchange="kraken",
        )
    )

    assert closed == 1
    assert repository.freshness_reads == 1
    assert repository.position_reads == 1
    assert captured["trigger_price"] == Decimal("99")
    assert captured["execution_price"] == Decimal("99")
    assert captured["source"] == "colony_fallback"
