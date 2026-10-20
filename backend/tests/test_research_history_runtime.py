"""PAPER and Shadow evaluate a rule-spec genome on its research history.

Decision 2026-10-20: trend-following v3 was validated on 240 closed daily
candles per snapshot (research_history_candles), so EMA200 completes its
warm-up. PAPER's runtime snapshots use 120, where
ema_200_warmup_complete is never true and v3 could never buy.
"""

import asyncio
from datetime import UTC, datetime, timedelta
from decimal import Decimal
from types import SimpleNamespace

import pytest

from app.domain.models import TradeAction
from app.services.quant import compute_quant_snapshot
from app.services.research_history_runtime import (
    research_history_requirement,
    research_history_snapshots,
)
from app.services.strategy_registry import evaluate_registered_strategy
from app.workers import colony as colony_worker
from app.workers import paper_shadow as shadow_worker
from tests.test_paper_research_max_hold import _trend_v3_genome

AS_OF = datetime(2026, 10, 20, 6, tzinfo=UTC)
TODAY = AS_OF.replace(hour=0)


def _daily_candles(count: int) -> list[dict]:
    """``count`` closed rising daily candles plus today's forming one."""
    candles = []
    for index in range(count + 1):
        open_time = TODAY - timedelta(days=count - index)
        price = Decimal("100") + Decimal(index)
        candles.append(
            {
                "open_time": open_time,
                "open": price,
                "high": price + 1,
                "low": price - 1,
                "close": price + Decimal("0.5"),
                "vwap": price,
                "volume_base": Decimal("10"),
                "trade_count": 10,
            }
        )
    return candles


class FakeQuantRepository:
    def __init__(self, candles):
        self.candles = candles
        self.calls = 0

    async def get_candles(self, *, exchange, symbol, interval_minutes, limit):
        self.calls += 1
        return self.candles[-limit:]


def _runtime_snapshots() -> dict:
    runtime = compute_quant_snapshot(
        candles=_daily_candles(400)[-121:],
        order_book_imbalance=0.1,
        exchange="kraken",
        symbol="BTC/USD",
        interval_minutes=1440,
        min_candles=40,
        as_of=AS_OF,
    )
    return {"1440": runtime, "1": {"close_price": 500.0}}


def test_requirement_only_for_rule_spec_with_a_longer_window():
    assert research_history_requirement(
        _trend_v3_genome(), runtime_history_candles=120
    ) == {"history_candles": 240, "timeframes": (1440,)}
    assert research_history_requirement(
        _trend_v3_genome(), runtime_history_candles=240
    ) is None
    without = dict(_trend_v3_genome())
    del without["research_history_candles"]
    assert research_history_requirement(
        without, runtime_history_candles=120
    ) is None
    assert research_history_requirement(
        {"strategy_type": "weighted_signal_v1", "research_history_candles": 240},
        runtime_history_candles=120,
    ) is None
    with pytest.raises(ValueError, match="research_history_candles"):
        research_history_requirement(
            {**_trend_v3_genome(), "research_history_candles": 5000},
            runtime_history_candles=120,
        )


def test_v3_can_buy_on_its_history_but_not_on_the_runtime_window():
    genome = _trend_v3_genome()
    runtime = _runtime_snapshots()
    assert runtime["1440"]["ema_200_warmup_complete"] is False
    assert evaluate_registered_strategy(
        genome=genome, snapshots=runtime
    ).action != TradeAction.BUY

    snapshots, audit = asyncio.run(
        research_history_snapshots(
            requirement=research_history_requirement(
                genome, runtime_history_candles=120
            ),
            symbol="BTC/USD",
            exchange="kraken",
            runtime_snapshots=runtime,
            quant_repository=FakeQuantRepository(_daily_candles(400)),
            min_candles=40,
            as_of=AS_OF,
        )
    )

    assert audit["timeframes"] == {"1440": "computed"}
    daily = snapshots["1440"]
    assert daily["ema_200_warmup_complete"] is True
    assert daily["ema_200_distance_pct"] > 0
    # The same function on the last 240 closed candles, as replay computes it.
    expected = compute_quant_snapshot(
        candles=_daily_candles(400)[-241:-1],
        order_book_imbalance=0.1,
        exchange="kraken",
        symbol="BTC/USD",
        interval_minutes=1440,
        min_candles=40,
        as_of=AS_OF,
    )
    assert daily["ema_200_distance_pct"] == expected["ema_200_distance_pct"]
    assert daily["atr_14"] == expected["atr_14"]
    # Other timeframes stay the runtime ones.
    assert snapshots["1"] == {"close_price": 500.0}
    assert evaluate_registered_strategy(
        genome=genome, snapshots=snapshots
    ).action == TradeAction.BUY


def test_insufficient_history_bootstraps_then_keeps_the_runtime_snapshot():
    genome = _trend_v3_genome()
    requirement = research_history_requirement(genome, runtime_history_candles=120)
    runtime = _runtime_snapshots()
    repository = FakeQuantRepository(_daily_candles(150))
    fetched = []

    class MarketData:
        async def fetch_candles(self, symbol, *, interval_minutes, limit):
            fetched.append((symbol, interval_minutes, limit))
            return _daily_candles(300)

    class MarketRepository:
        async def upsert_candles(self, candles):
            repository.candles = candles

    snapshots, audit = asyncio.run(
        research_history_snapshots(
            requirement=requirement,
            symbol="BTC/USD",
            exchange="kraken",
            runtime_snapshots=runtime,
            quant_repository=repository,
            min_candles=40,
            as_of=AS_OF,
            market_data=MarketData(),
            market_repository=MarketRepository(),
        )
    )
    assert fetched == [("BTC/USD", 1440, 242)]
    assert audit["timeframes"]["1440"] == "computed"
    assert snapshots["1440"]["ema_200_warmup_complete"] is True

    short = FakeQuantRepository(_daily_candles(150))
    snapshots, audit = asyncio.run(
        research_history_snapshots(
            requirement=requirement,
            symbol="BTC/USD",
            exchange="kraken",
            runtime_snapshots=runtime,
            quant_repository=short,
            min_candles=40,
            as_of=AS_OF,
        )
    )
    assert audit["timeframes"]["1440"] == "insufficient_history:150/240"
    assert snapshots["1440"] is runtime["1440"]


def test_int_keyed_runtime_snapshot_is_replaced():
    runtime = {1440: {"ema_200_warmup_complete": False}}
    snapshots, _ = asyncio.run(
        research_history_snapshots(
            requirement={"history_candles": 240, "timeframes": (1440,)},
            symbol="BTC/USD",
            exchange="kraken",
            runtime_snapshots=runtime,
            quant_repository=FakeQuantRepository(_daily_candles(400)),
            min_candles=40,
            as_of=AS_OF,
        )
    )
    assert 1440 not in snapshots
    assert snapshots["1440"]["ema_200_warmup_complete"] is True


def _patch_sources(monkeypatch, module, candles):
    repository = FakeQuantRepository(candles)
    monkeypatch.setattr(module, "create_quant_repository", lambda s: repository)
    monkeypatch.setattr(module, "create_market_data_adapter", lambda s: None)
    monkeypatch.setattr(module, "create_market_data_repository", lambda s: None)
    return repository


SETTINGS = SimpleNamespace(quant_history_candles=120, quant_min_candles=40)


def test_colony_gives_only_rule_spec_agents_their_history(monkeypatch):
    repository = _patch_sources(monkeypatch, colony_worker, _daily_candles(400))
    run = {
        "id": "run-1",
        "quant_context": {"BTC/USD": _runtime_snapshots()},
    }
    agents = [
        {"id": "v3", "genome": _trend_v3_genome()},
        {"id": "weighted", "genome": {"strategy_type": "weighted_signal_v1"}},
        {"id": "other-v3", "genome": _trend_v3_genome()},
    ]

    runs = asyncio.run(
        colony_worker._research_history_intelligence_runs(
            agents=agents,
            intelligence_run=run,
            symbols=["BTC/USD"],
            exchange="kraken",
            runtime_history_candles=120,
            min_candles=40,
            settings=SETTINGS,
            now=AS_OF,
        )
    )

    assert set(runs) == {"v3", "other-v3"}
    context = runs["v3"]["quant_context"]["BTC/USD"]
    assert context["1440"]["ema_200_warmup_complete"] is True
    assert runs["v3"]["research_history"]["BTC/USD"]["history_candles"] == 240
    # The shared run is untouched and the computation is shared per cycle.
    assert run["quant_context"]["BTC/USD"]["1440"][
        "ema_200_warmup_complete"
    ] is False
    assert repository.calls == 1


def test_shadow_evaluates_v3_on_the_same_history(monkeypatch):
    _patch_sources(monkeypatch, shadow_worker, _daily_candles(400))
    run = {
        "id": "run-1",
        "completed_at": AS_OF,
        "quant_context": {"BTC/USD": _runtime_snapshots()},
    }
    sources: dict = {}

    evaluated = asyncio.run(
        shadow_worker._research_history_run(
            genome=_trend_v3_genome(),
            symbol="BTC/USD",
            exchange="kraken",
            intelligence_run=run,
            settings=SETTINGS,
            sources=sources,
            cache={},
        )
    )
    assert evaluated["quant_context"]["BTC/USD"]["1440"][
        "ema_200_warmup_complete"
    ] is True
    weighted = asyncio.run(
        shadow_worker._research_history_run(
            genome={"strategy_type": "weighted_signal_v1"},
            symbol="BTC/USD",
            exchange="kraken",
            intelligence_run=run,
            settings=SETTINGS,
            sources={},
            cache={},
        )
    )
    assert weighted is run
