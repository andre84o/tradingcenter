"""Phase C builds futures PAPER execution but activates nothing.

docs/okx-futures-long-short.md, "What phase C does not do".
"""
import asyncio
import re
from pathlib import Path
from types import SimpleNamespace

import pytest

from app.config import Settings
from app.domain.trading import MarketType
from app.services.execution import (
    ExecutionVenueCapabilityError,
    ExecutionVenueError,
    PaperExecutionVenue,
    create_execution_venue,
)
from app.services.futures_paper_engine import FuturesPaperExecutionEngine
from app.services.futures_paper_types import (
    FuturesExecutionError,
    FuturesOrderRequest,
    OrderOrigin,
    RejectCode,
)
from app.domain.trading import PositionEffect, PositionSide
from app.workers import futures_paper as worker

APP = Path("app")
REPO = Path("..")


def test_futures_execution_flag_defaults_off():
    assert Settings.model_fields["paper_futures_execution_enabled"].default is False
    assert Settings.model_fields["paper_futures_taker_fee_rate"].default is None
    assert Settings.model_fields["paper_futures_maker_fee_rate"].default is None


def test_no_runtime_path_calls_the_futures_engine():
    # Only the maintenance worker builds the engine; no colony, API route,
    # advisor, evolution or promotion code can create a futures order.
    users = sorted(
        str(path)
        for path in APP.rglob("*.py")
        if "FuturesPaperExecutionEngine" in path.read_text()
    )
    assert users == [
        "app/services/futures_paper_engine.py",
        "app/workers/futures_paper.py",
    ]
    for path in APP.rglob("*.py"):
        text = path.read_text()
        if path.name.startswith("futures_") or path.name == "futures_paper.py":
            continue
        assert ".execute(FuturesOrderRequest" not in text
        assert "FuturesOrderRequest(" not in text, path


WORKER_REFERENCE = re.compile(
    r"app[./]workers[./]futures_paper|workers/futures_paper\.py"
    r"|tradingcenter-futures"
)


def test_no_systemd_unit_or_deploy_step_starts_the_worker():
    # The worker module or a futures unit must not appear in deploy/. Reading
    # the futures_paper_* tables (the read-only inventory mode) is allowed.
    for path in (REPO / "deploy").rglob("*"):
        if path.is_file():
            text = path.read_text(errors="ignore")
            assert not WORKER_REFERENCE.search(text), path
    assert not list((REPO / "deploy").rglob("*futures*"))


def test_worker_reference_pattern_catches_a_start():
    assert WORKER_REFERENCE.search("ExecStart=python -m app.workers.futures_paper")
    assert WORKER_REFERENCE.search("tradingcenter-futures-paper.service")
    assert not WORKER_REFERENCE.search("to_regclass('public.futures_paper_ledger_entries')")


def test_no_live_venue_and_paper_venue_is_spot_only():
    venue = PaperExecutionVenue()
    assert venue.capabilities.supported_market_types == frozenset({MarketType.SPOT})
    with pytest.raises(ExecutionVenueCapabilityError):
        venue.capabilities.validate(
            action=__import__("app.domain.models", fromlist=["TradeAction"]).TradeAction.BUY,
            order_type="market",
            market_type=MarketType.FUTURES,
        )
    with pytest.raises(ExecutionVenueError):
        create_execution_venue(
            SimpleNamespace(exchange_provider="okx", execution_mode="live")
        )


def test_no_okx_write_endpoint_is_reachable():
    source = (APP / "services/market_data/okx_futures.py").read_text()
    assert "/api/v5/trade" not in source
    assert '"POST"' not in source and "'POST'" not in source


def _engine(**settings):
    base = dict(
        execution_mode="paper", live_trading_enabled=False,
        exchange_provider="paper", paper_futures_execution_enabled=True,
    )
    base.update(settings)
    return FuturesPaperExecutionEngine(
        settings=SimpleNamespace(**base), repository=None,
        colony_repository=None, market_data=None, spot_exchange="kraken",
    )


def _request(**overrides):
    values = dict(
        agent_id="a", symbol="BTC/USD:XPERP", side=PositionSide.LONG,
        effect=PositionEffect.OPEN, contracts=__import__("decimal").Decimal("1"),
        idempotency_key="k", decision_id="d",
    )
    values.update(overrides)
    return FuturesOrderRequest(**values)


@pytest.mark.parametrize(
    "settings",
    [
        {"execution_mode": "live"},
        {"live_trading_enabled": True},
        {"exchange_provider": "okx"},
    ],
)
def test_engine_refuses_anything_but_paper(settings):
    with pytest.raises(FuturesExecutionError) as error:
        asyncio.run(_engine(**settings).execute(_request()))
    assert error.value.code == RejectCode.LIVE_NOT_SUPPORTED


def test_callers_cannot_submit_a_liquidation():
    with pytest.raises(FuturesExecutionError) as error:
        asyncio.run(_engine().execute(_request(
            effect=PositionEffect.CLOSE, origin=OrderOrigin.LIQUIDATION,
            decision_id=None,
        )))
    assert error.value.code == RejectCode.INVALID_INTENT


def test_worker_settles_funding_but_skips_liquidation_without_positions():
    calls = []

    class Repo:
        async def list_open_futures_positions(self, agent_id=None):
            return []

    class Market:
        async def market_inputs(self, symbol, *, now):
            calls.append(symbol)

    class Engine:
        repository = Repo()

        async def accrue_funding(self, *, now):
            calls.append("funding")
            return {"applied": 1, "pending": [], "skipped": []}

        async def run_liquidations(self, *, now):
            raise AssertionError("nothing is open")

    report = asyncio.run(worker.run_cycle(
        settings=SimpleNamespace(okx_futures_symbol_list=["BTC/USD:XPERP"]),
        engine=Engine(), market_data=Market(), now=None,
    ))
    # Funding still settles episodes closed before their funding was settled.
    assert calls == ["BTC/USD:XPERP", "funding"]
    assert report["funding"]["applied"] == 1
    assert report["liquidation"] is None


def test_worker_funding_failure_never_skips_liquidation():
    class Repo:
        async def list_open_futures_positions(self, agent_id=None):
            return ["open"]

    class Engine:
        repository = Repo()

        async def accrue_funding(self, *, now):
            raise RuntimeError("db")

        async def run_liquidations(self, *, now):
            return {"checked": 1}

    class Market:
        async def market_inputs(self, symbol, *, now):
            return None

    report = asyncio.run(worker.run_cycle(
        settings=SimpleNamespace(okx_futures_symbol_list=[]),
        engine=Engine(), market_data=Market(), now=None,
    ))
    assert report["funding"] == {"error": "RuntimeError"}
    assert report["liquidation"] == {"checked": 1}


def test_reconcile_script_is_read_only():
    source = Path("scripts/futures_paper_reconcile.py").read_text().lower()
    for verb in ("insert ", "update ", "delete ", ".apply(", "lock_agent"):
        assert verb not in source
