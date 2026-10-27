"""P1 venue identity: the ExecutionContext and the mandatory check before a
SPOT PAPER fill (docs/multi-venue-masterplan.md section 2,
docs/multi-venue-inventory.md "ExecutionContext").

Unit tests cover the contract, every refusal code, the unchanged Kraken
golden path (same PaperFill as the pre-P1 computation), the realtime exit
path and the two-way provider preflight. The PostgreSQL test
(TEST_DATABASE_URL) shows that the OKX cutover guard ignores FUTURES rows and
that the Kraken direction blocks USDC SPOT positions.
"""
import asyncio
import os
from contextlib import asynccontextmanager
from datetime import datetime, timedelta, timezone
from decimal import Decimal
from types import SimpleNamespace
from uuid import uuid4

import pytest

from app.domain.models import ExecutionMode, PaperOrderRequest, TradeAction
from app.domain.trading import MarketType
from app.services.colony_repository import ColonyRepositoryError
from app.services.execution import PaperExecutionVenue, create_execution_venue
from app.services.execution_context import (
    EXECUTION_CONTEXT_VERSION,
    ExecutionContext,
    VenueIntegrityError,
    assert_execution_matches_context,
    assert_spot_venue_preflight,
    build_spot_execution_context,
    market_type_for_source,
    spot_symbol_venue_compatible,
    venue_for_source,
)
from app.services.market_data.adapter import RealtimeTicker
from app.services.paper import execute_paper_order
from app.services.postgres_repositories import PostgresColonyRepository
from app.workers import colony as colony_worker
from app.workers import realtime_execution

D = Decimal
DATABASE_URL = os.getenv("TEST_DATABASE_URL")
pg = pytest.mark.skipif(
    not DATABASE_URL, reason="TEST_DATABASE_URL is not configured"
)
NOW = datetime.now(timezone.utc)

KRAKEN_WS_REFERENCE = {
    "last_price": D("100.10"),
    "bid_price": D("100.00"),
    "ask_price": D("100.20"),
    "observed_at": NOW,
    "source": "kraken_ws_v2",
    "market_observation_id": 7,
}
# market_snapshots fallback: source is the exchange key, no observation id.
KRAKEN_REST_REFERENCE = {
    "last_price": D("100.10"),
    "bid_price": D("100.00"),
    "ask_price": D("100.20"),
    "observed_at": NOW,
    "source": "kraken",
    "market_observation_id": None,
}
OKX_REFERENCE = {
    "last_price": D("99.98"),
    "bid_price": D("98.9802"),
    "ask_price": D("101.0202"),
    "observed_at": NOW,
    "source": "okx_ws_v5_tickers",
    "market_observation_id": 11,
    "quote_currency": "USDC",
    "account_currency": "USD",
    "native_last_price_usdc": "100",
    "native_bid_price_usdc": "99",
    "native_ask_price_usdc": "101",
    "fx_usdcusd_bid": "0.9998",
    "fx_usdcusd_ask": "1.0002",
    "fx_source": "kraken_public_USDCUSD",
    "fx_observed_at": NOW.isoformat(),
    "quote_conversion_version": "okx-usdc-usd-risk-v1",
}


def _settings(provider="kraken", fee="40", slippage="5"):
    return SimpleNamespace(
        execution_mode=ExecutionMode.PAPER,
        exchange_provider="paper",
        market_data_provider=provider,
        paper_fee_bps=D(fee),
        paper_slippage_bps=D(slippage),
        critic_high_risk_size_multiplier=D("0.50"),
        realtime_price_persist_seconds=1,
        realtime_position_refresh_seconds=1,
    )


def _context(venue="kraken", symbol="BTC/USD", reference=None):
    return build_spot_execution_context(
        venue=venue,
        symbol=symbol,
        reference=reference or KRAKEN_WS_REFERENCE,
    )


def _approval(action, notional="100"):
    return SimpleNamespace(
        approved=True,
        approved_action=action,
        approved_notional_usd=D(notional),
    )


class FillRepository:
    def __init__(self, *, cash="1000", position=None, reference=None):
        self.cash = D(cash)
        self.position = position
        self.reference = reference
        self.applied = []

    async def get_account(self, agent_id):
        return {"cash_balance_usd": self.cash}

    async def get_position(self, *, agent_id, symbol):
        return self.position

    async def apply_fill(self, *, decision_id, agent, fill, approval):
        self.applied.append(
            {
                "decision_id": decision_id,
                "agent": agent,
                "fill": fill,
                "approval": approval,
            }
        )

    async def get_latest_market_reference(self, *, exchange, symbol):
        return dict(self.reference)


AGENT = {"id": str(uuid4()), "trading_style": "day"}


# Contract -------------------------------------------------------------------


def test_source_identity_is_explicit_and_unknown_sources_have_no_venue():
    assert venue_for_source("kraken_ws_v2") == "kraken"
    assert venue_for_source("kraken") == "kraken"
    assert venue_for_source("okx_ws_v5_tickers") == "okx"
    assert venue_for_source("okx_ws_v5_bbo_books5") == "okx"
    assert venue_for_source("okx") == "okx"
    assert venue_for_source("okx_rest_public") == "okx"
    assert market_type_for_source("okx_rest_public") == MarketType.FUTURES
    for unknown in ("", None, "pytest", "kraken_public_USDCUSD", "binance"):
        assert venue_for_source(unknown) is None


def test_spot_symbol_table():
    assert spot_symbol_venue_compatible("kraken", "BTC/USD")
    assert spot_symbol_venue_compatible("kraken", "XRP/USD")
    assert not spot_symbol_venue_compatible("kraken", "BTC/USDC")
    assert not spot_symbol_venue_compatible("kraken", "BTC/USD:XPERP")
    assert spot_symbol_venue_compatible("okx", "BTC/USDC")
    assert spot_symbol_venue_compatible("okx", "ETH/USDC")
    assert not spot_symbol_venue_compatible("okx", "BTC/USD")
    assert not spot_symbol_venue_compatible("okx", "SOL/USDC")
    assert not spot_symbol_venue_compatible("okx", "BTC/USD:XPERP")
    assert not spot_symbol_venue_compatible("binance", "BTC/USD")
    assert not spot_symbol_venue_compatible("kraken", "BTCUSD")


def test_snapshot_round_trip_is_json_safe_and_versioned():
    import json

    for venue, symbol, reference in (
        ("kraken", "BTC/USD", KRAKEN_WS_REFERENCE),
        ("okx", "BTC/USDC", OKX_REFERENCE),
    ):
        context = _context(venue, symbol, reference)
        snapshot = json.loads(json.dumps(context.to_snapshot()))
        assert snapshot["protocol_version"] == EXECUTION_CONTEXT_VERSION
        assert ExecutionContext.from_snapshot(snapshot) == context
    kraken = _context()
    assert kraken.fx == {} and kraken.quote_currency == "USD"
    assert kraken.account_currency == "USD"
    okx = _context("okx", "BTC/USDC", OKX_REFERENCE)
    assert okx.quote_currency == "USDC"
    assert okx.fx["fx_usdcusd_bid"] == "0.9998"
    assert okx.bid == D("98.9802")  # the USD execution reference
    with pytest.raises(VenueIntegrityError) as unknown:
        ExecutionContext.from_snapshot(
            {**kraken.to_snapshot(), "protocol_version": "v0"}
        )
    assert unknown.value.code == "execution_context_version_unknown"
    with pytest.raises(VenueIntegrityError) as missing:
        ExecutionContext.from_snapshot({})
    assert missing.value.code == "execution_context_missing"


# Refusals -------------------------------------------------------------------


def _code(context, **kwargs):
    params = {
        "venue": "kraken",
        "symbol": "BTC/USD",
        "market_type": MarketType.SPOT,
    }
    params.update(kwargs)
    with pytest.raises(VenueIntegrityError) as raised:
        assert_execution_matches_context(context, **params)
    return raised.value.code


def test_every_mismatch_is_refused_with_its_code():
    kraken = _context()
    okx = _context("okx", "BTC/USDC", OKX_REFERENCE)
    # A Kraken price never executes on OKX, and the other way round.
    assert _code(kraken, venue="okx") == "venue_mismatch"
    assert _code(okx, venue="kraken", symbol="BTC/USDC") == "venue_mismatch"
    assert _code(kraken, venue="") == "venue_mismatch"
    assert _code(kraken, symbol="ETH/USD") == "symbol_mismatch"
    assert _code(kraken, market_type=MarketType.FUTURES) == (
        "market_type_mismatch"
    )
    assert _code(
        _context(symbol="BTC/USD:XPERP"), symbol="BTC/USD:XPERP"
    ) == "symbol_not_tradable_on_venue"
    assert _code(
        _context(symbol="BTC/USDC"), symbol="BTC/USDC"
    ) == "symbol_not_tradable_on_venue"
    assert _code(
        _context(reference={**KRAKEN_WS_REFERENCE, "source": "pytest"})
    ) == "price_source_venue_mismatch"
    assert _code(
        _context(reference={**KRAKEN_WS_REFERENCE, "source": None})
    ) == "price_source_venue_mismatch"
    # A Kraken-labelled context carrying an OKX observation.
    assert _code(
        _context(reference={**KRAKEN_WS_REFERENCE, "source": "okx"})
    ) == "price_source_venue_mismatch"
    # OKX futures prices never price a SPOT order.
    assert _code(
        _context(
            "okx",
            "BTC/USDC",
            {**OKX_REFERENCE, "source": "okx_rest_public"},
        ),
        venue="okx",
        symbol="BTC/USDC",
    ) == "market_type_mismatch"
    assert _code(None) == "execution_context_missing"
    assert _code(kraken.to_snapshot()) == "execution_context_missing"
    stale_version = ExecutionContext(
        **{
            **{
                name: getattr(kraken, name)
                for name in kraken.__dataclass_fields__
            },
            "protocol_version": "venue-execution-context-v0",
        }
    )
    assert _code(stale_version) == "execution_context_version_unknown"
    no_fx = _context(
        "okx",
        "BTC/USDC",
        {
            key: value
            for key, value in OKX_REFERENCE.items()
            if not key.startswith(("native_", "fx_", "quote_conversion"))
        },
    )
    assert _code(no_fx, venue="okx", symbol="BTC/USDC") == (
        "fx_reference_missing"
    )
    # The order price must be the context's own executable side.
    assert _code(
        kraken, action=TradeAction.BUY, execution_price=D("100.21")
    ) == "execution_price_mismatch"
    assert _code(
        kraken, action=TradeAction.BUY, execution_price=None
    ) == "execution_price_mismatch"


def test_matching_contexts_pass():
    for reference in (KRAKEN_WS_REFERENCE, KRAKEN_REST_REFERENCE):
        context = _context(reference=reference)
        assert_execution_matches_context(
            context, venue="KRAKEN", symbol="BTC/USD",
            market_type=MarketType.SPOT,
            action=TradeAction.BUY, execution_price=D("100.20"),
        )
        assert_execution_matches_context(
            context, venue="kraken", symbol="BTC/USD",
            market_type=MarketType.SPOT,
            action=TradeAction.CLOSE, execution_price=D("100.00"),
        )
    last_only = _context(
        reference={"last_price": D("50"), "source": "kraken"}
    )
    assert_execution_matches_context(
        last_only, venue="kraken", symbol="BTC/USD",
        market_type=MarketType.SPOT,
        action=TradeAction.SELL, execution_price=D("50"),
    )
    assert_execution_matches_context(
        _context("okx", "BTC/USDC", OKX_REFERENCE),
        venue="okx", symbol="BTC/USDC", market_type=MarketType.SPOT,
        action=TradeAction.CLOSE, execution_price=D("98.9802"),
    )


# Venue ----------------------------------------------------------------------


def _venue_fill(*, context, settings, action=TradeAction.BUY, price=None,
                symbol="BTC/USD", position=None, venue=None):
    repository = FillRepository(position=position)
    venue = venue or create_execution_venue(settings)
    executed = asyncio.run(
        venue.execute_approved(
            repository=repository,
            agent=AGENT,
            symbol=symbol,
            market_price_usd=price,
            decision_id=uuid4(),
            approval=_approval(action),
            settings=settings,
            execution_context=context,
        )
    )
    return executed, repository.applied


def test_venue_takes_its_venue_from_the_market_data_provider():
    assert create_execution_venue(_settings()).market_venue == "kraken"
    assert create_execution_venue(_settings("okx")).market_venue == "okx"
    assert PaperExecutionVenue().configured_market_venue(
        _settings("okx")
    ) == "okx"


@pytest.mark.parametrize(
    "settings_provider,context_args,symbol,price,code",
    [
        ("okx", ("kraken", "BTC/USD", KRAKEN_WS_REFERENCE), "BTC/USD",
         "100.20", "venue_mismatch"),
        ("kraken", ("okx", "BTC/USDC", OKX_REFERENCE), "BTC/USDC",
         "101.0202", "venue_mismatch"),
        ("kraken", ("kraken", "BTC/USD", KRAKEN_WS_REFERENCE), "ETH/USD",
         "100.20", "symbol_mismatch"),
        ("kraken", ("kraken", "BTC/USD:XPERP", KRAKEN_WS_REFERENCE),
         "BTC/USD:XPERP", "100.20", "symbol_not_tradable_on_venue"),
        ("kraken", ("kraken", "BTC/USDC", KRAKEN_WS_REFERENCE), "BTC/USDC",
         "100.20", "symbol_not_tradable_on_venue"),
        ("kraken", ("kraken", "BTC/USD",
                    {**KRAKEN_WS_REFERENCE, "source": "unknown_feed"}),
         "BTC/USD", "100.20", "price_source_venue_mismatch"),
        ("kraken", None, "BTC/USD", "100.20", "execution_context_missing"),
        ("kraken", ("kraken", "BTC/USD", KRAKEN_WS_REFERENCE), "BTC/USD",
         "99.00", "execution_price_mismatch"),
    ],
)
def test_venue_refuses_and_never_fills(
    capsys, settings_provider, context_args, symbol, price, code,
):
    context = _context(*context_args) if context_args else None
    executed, applied = _venue_fill(
        context=context,
        settings=_settings(settings_provider),
        symbol=symbol,
        price=D(price),
    )
    assert executed is False
    assert applied == []
    assert f"NO_EXECUTION venue_integrity code={code}" in (
        capsys.readouterr().out
    )


def test_venue_execution_context_is_a_required_keyword():
    with pytest.raises(TypeError, match="execution_context"):
        asyncio.run(
            create_execution_venue(_settings()).execute_approved(
                repository=FillRepository(),
                agent=AGENT,
                symbol="BTC/USD",
                market_price_usd=D("100.20"),
                decision_id=uuid4(),
                approval=_approval(TradeAction.BUY),
                settings=_settings(),
            )
        )


# Kraken golden path: identical fills through the colony decision path -------


def _pre_p1_fill(*, action, price, notional="100", position=None):
    """The fill the venue computed before P1 (no context involved)."""
    quantity = D(position["quantity"]) if position else D("0")
    entry = (
        D(position["average_entry_price_usd"]) if position else D("0")
    )
    return execute_paper_order(
        PaperOrderRequest(
            agent_id=AGENT["id"],
            symbol="BTC/USD",
            action=action,
            market_price_usd=price,
            notional_usd=D(notional),
            cash_balance_usd=D("1000"),
            position_quantity=quantity,
            average_entry_price_usd=entry,
            fee_bps=D("40"),
            slippage_bps=D("5"),
            trading_style="day",
        )
    )


@pytest.mark.parametrize(
    "reference", [KRAKEN_WS_REFERENCE, KRAKEN_REST_REFERENCE],
    ids=["kraken_ws_v2", "kraken_rest_fallback"],
)
@pytest.mark.parametrize(
    "action,expected_price,position",
    [
        (TradeAction.BUY, D("100.20"), None),
        (TradeAction.SELL, D("100.00"),
         {"quantity": "2", "average_entry_price_usd": "90"}),
        (TradeAction.CLOSE, D("100.00"),
         {"quantity": "2", "average_entry_price_usd": "90"}),
    ],
)
def test_kraken_colony_path_fills_exactly_as_before(
    monkeypatch, reference, action, expected_price, position,
):
    settings = _settings()
    monkeypatch.setattr(colony_worker, "get_settings", lambda: settings)
    repository = FillRepository(position=position, reference=reference)

    async def decide_and_execute():
        price, market_reference = await colony_worker._latest_market_reference(
            repository=repository, exchange="kraken", symbol="BTC/USD",
        )
        executed = await colony_worker._execute_approved(
            repository=repository,
            agent=AGENT,
            symbol="BTC/USD",
            price=price,
            decision_id="decision-1",
            approval=_approval(action),
            market_reference=market_reference,
        )
        return executed, market_reference

    executed, market_reference = asyncio.run(decide_and_execute())

    assert executed is True
    assert len(repository.applied) == 1
    fill = repository.applied[0]["fill"]
    # The amounts are exactly as before; since S2 the fill also records
    # which fee it charged (legacy model: PAPER_FEE_BPS).
    assert fill == _pre_p1_fill(
        action=action, price=expected_price, position=position,
    ).model_copy(update={"fee_source": "PAPER_FEE_BPS"})
    # The context recorded with the decision is this exact reference.
    stored = market_reference["execution_context"]
    assert stored["venue"] == "kraken"
    assert stored["price_source"] == reference["source"]
    assert stored["market_observation_id"] == (
        reference["market_observation_id"]
    )
    # The pre-P1 keys of the market snapshot are unchanged.
    assert market_reference["source"] == reference["source"]
    assert market_reference["price_usd"] == "100.10"
    assert market_reference["bid_price_usd"] == "100.00"
    assert market_reference["ask_price_usd"] == "100.20"


def test_colony_execute_refuses_without_recorded_context(monkeypatch, capsys):
    settings = _settings()
    monkeypatch.setattr(colony_worker, "get_settings", lambda: settings)
    repository = FillRepository()
    for market_reference in (
        None,
        {"price_usd": "100", "source": "kraken"},
        {"price_usd": "100", "source": "kraken",
         "execution_context": {"protocol_version": "v0"}},
    ):
        assert asyncio.run(
            colony_worker._execute_approved(
                repository=repository,
                agent=AGENT,
                symbol="BTC/USD",
                price=D("100"),
                decision_id="decision-1",
                approval=_approval(TradeAction.BUY),
                market_reference=market_reference,
            )
        ) is False
    assert repository.applied == []
    output = capsys.readouterr().out
    assert "code=execution_context_missing" in output
    assert "code=execution_context_version_unknown" in output


def test_colony_refuses_a_kraken_reference_while_okx_is_the_venue(
    monkeypatch, capsys,
):
    settings = _settings("okx")
    monkeypatch.setattr(colony_worker, "get_settings", lambda: settings)
    repository = FillRepository(reference=KRAKEN_WS_REFERENCE)

    async def run():
        price, market_reference = await colony_worker._latest_market_reference(
            repository=repository, exchange="kraken", symbol="BTC/USD",
        )
        return await colony_worker._execute_approved(
            repository=repository, agent=AGENT, symbol="BTC/USD",
            price=price, decision_id="d", approval=_approval(TradeAction.BUY),
            market_reference=market_reference,
        )

    assert asyncio.run(run()) is False
    assert repository.applied == []
    assert "code=venue_mismatch" in capsys.readouterr().out


def test_execution_context_does_not_change_the_decision_fingerprint():
    # The runtime decision fingerprint is built from the Intelligence run and
    # Quant snapshot references only; the market snapshot is not an input.
    quant = {"BTC/USD": {"60": {"id": 1, "calculated_at": NOW}}}
    first = colony_worker._runtime_decision_context(
        intelligence_run_id="run-1", quant_context=quant,
    )
    second = colony_worker._runtime_decision_context(
        intelligence_run_id="run-1", quant_context=quant,
    )
    assert first["decision_context_fingerprint"] == (
        second["decision_context_fingerprint"]
    )
    import inspect

    source = inspect.getsource(colony_worker._runtime_decision_context)
    assert "market" not in source


# Realtime exit path ---------------------------------------------------------


class RealtimeRepository(FillRepository):
    def __init__(self, position_row):
        super().__init__(
            position={
                "quantity": position_row["quantity"],
                "average_entry_price_usd": (
                    position_row["average_entry_price_usd"]
                ),
            }
        )
        self.rows = [position_row]
        self.decisions = []

    async def get_realtime_open_positions(self, *, symbol):
        return [row for row in self.rows if row["symbol"] == symbol]

    async def get_last_trade_at(self, agent_id):
        return None

    async def save_decision(self, **kwargs):
        self.decisions.append(kwargs)
        return uuid4()

    async def save_risk_evaluation(self, **kwargs):
        return None

    async def refresh_agent_equity(self, **kwargs):
        return None

    async def normalize_paper_market_reference(
        self, *, exchange, symbol, reference,
    ):
        return {**reference, **{
            key: value for key, value in OKX_REFERENCE.items()
            if key not in {"source", "observed_at", "market_observation_id"}
        }}


class MarketRepository:
    async def upsert_realtime_price(self, price):
        return 42


def _realtime_row(symbol):
    agent_id = str(uuid4())
    return {
        "agent_id": agent_id,
        "id": agent_id,
        "symbol": symbol,
        "quantity": D("1"),
        "average_entry_price_usd": D("100"),
        "stop_loss_price_usd": D("99.5"),
        "take_profit_price_usd": None,
        "max_exit_at": (NOW + timedelta(hours=1)).isoformat(),
        "status": "active",
        "net_equity_usd": D("1000"),
        "peak_net_equity_usd": D("1000"),
        "genome": {},
        "trading_style": "day",
        "strategy_version_id": None,
    }


def _ticker(exchange, source, symbol, bid):
    return RealtimeTicker(
        exchange=exchange, source=source, symbol=symbol,
        observed_at=NOW, last_price=D("99.40"),
        bid_price=D(bid), ask_price=D("99.60"),
    )


def test_realtime_kraken_exit_validates_and_fills_unchanged():
    repository = RealtimeRepository(_realtime_row("BTC/USD"))
    worker = realtime_execution.RealtimePaperExecutionWorker(
        settings=_settings(),
        market_repository=MarketRepository(),
        colony_repository=repository,
    )
    closed = asyncio.run(
        worker.handle_ticker(_ticker("kraken", "kraken_ws_v2", "BTC/USD", "99.30"))
    )
    assert closed == 1
    fill = repository.applied[0]["fill"]
    assert fill.market_price_usd == D("99.30")
    assert fill.fill_price_usd == D("99.30") * (1 - D("5") / D("10000"))
    snapshot = repository.decisions[0]["market_snapshot"]
    assert snapshot["execution_context"]["venue"] == "kraken"
    assert snapshot["execution_context"]["price_source"] == "kraken_ws_v2"
    assert snapshot["execution_context"]["market_observation_id"] == 42


def test_realtime_exit_refuses_a_ticker_from_another_venue(capsys):
    repository = RealtimeRepository(_realtime_row("BTC/USD"))
    worker = realtime_execution.RealtimePaperExecutionWorker(
        settings=_settings("okx"),
        market_repository=MarketRepository(),
        colony_repository=repository,
    )
    closed = asyncio.run(
        worker.handle_ticker(_ticker("kraken", "kraken_ws_v2", "BTC/USD", "99.30"))
    )
    assert closed == 0
    assert repository.applied == []
    # Refused before a forced-exit decision is written.
    assert repository.decisions == []
    assert "code=venue_mismatch" in capsys.readouterr().out


def test_realtime_okx_exit_carries_fx_and_validates_on_okx():
    repository = RealtimeRepository(_realtime_row("BTC/USDC"))
    worker = realtime_execution.RealtimePaperExecutionWorker(
        settings=_settings("okx"),
        market_repository=MarketRepository(),
        colony_repository=repository,
    )
    closed = asyncio.run(
        worker.handle_ticker(
            _ticker("okx", "okx_ws_v5_tickers", "BTC/USDC", "99")
        )
    )
    assert closed == 1
    stored = repository.decisions[0]["market_snapshot"]["execution_context"]
    assert stored["venue"] == "okx"
    assert stored["fx"]["fx_usdcusd_bid"] == "0.9998"
    assert repository.applied[0]["fill"].market_price_usd == D("98.9802")


# Two-way provider preflight -------------------------------------------------


class PreflightRepository:
    def __init__(self):
        self.calls = []

    async def assert_okx_paper_cutover_ready(self):
        self.calls.append(("okx_cutover",))

    async def assert_spot_positions_venue_compatible(self, *, venue):
        self.calls.append(("spot_venue", venue))


def test_preflight_runs_both_directions():
    kraken = PreflightRepository()
    asyncio.run(assert_spot_venue_preflight(kraken, "Kraken"))
    assert kraken.calls == [("spot_venue", "kraken")]
    okx = PreflightRepository()
    asyncio.run(assert_spot_venue_preflight(okx, "okx"))
    assert okx.calls == [("okx_cutover",), ("spot_venue", "okx")]
    with pytest.raises(VenueIntegrityError) as raised:
        asyncio.run(assert_spot_venue_preflight(PreflightRepository(), "x"))
    assert raised.value.code == "venue_mismatch"


def _repo_with_rows(rows):
    repo = PostgresColonyRepository(database_url="postgresql://test")
    queries = []

    async def fetchall(query, params=()):
        queries.append(query)
        return rows

    repo._fetchall = fetchall
    return repo, queries


def test_postgres_spot_preflight_blocks_incompatible_symbols():
    repo, queries = _repo_with_rows([{"symbol": "BTC/USDC"}])
    with pytest.raises(ColonyRepositoryError, match="BTC/USDC"):
        asyncio.run(repo.assert_spot_positions_venue_compatible(venue="kraken"))
    assert "market_type = 'SPOT'" in queries[0]
    asyncio.run(repo.assert_spot_positions_venue_compatible(venue="okx"))

    repo, _ = _repo_with_rows([{"symbol": "BTC/USD"}])
    asyncio.run(repo.assert_spot_positions_venue_compatible(venue="kraken"))
    with pytest.raises(ColonyRepositoryError, match="BTC/USD"):
        asyncio.run(repo.assert_spot_positions_venue_compatible(venue="okx"))


def test_okx_cutover_guard_counts_only_spot_rows():
    repo = PostgresColonyRepository(
        database_url="postgresql://test", paper_fx_converter=object(),
    )
    queries = []

    async def fetchone(query, params=()):
        queries.append(query)
        return {"incompatible_positions": 0, "unsettled_orders": 0}

    repo._fetchone = fetchone
    asyncio.run(repo.assert_okx_paper_cutover_ready())
    assert queries[0].count("market_type = 'SPOT'") == 2


def test_colony_and_realtime_start_use_the_two_way_preflight():
    import inspect

    colony_source = inspect.getsource(colony_worker)
    realtime_source = inspect.getsource(realtime_execution.run_forever)
    assert "await assert_spot_venue_preflight(colony, exchange)" in (
        colony_source
    )
    assert "assert_spot_venue_preflight(" in realtime_source
    assert "assert_okx_paper_cutover_ready" not in realtime_source


# PostgreSQL ------------------------------------------------------------------


async def _seed_positions(conn, agent_id, spot_symbol, futures_symbol):
    now = datetime.now(timezone.utc)
    await conn.execute(
        """
        insert into public.agents (
          id, lineage, model_provider, model_name, birth_capital_usd,
          gross_equity_usd, net_equity_usd, peak_net_equity_usd
        ) values (%s, 'momentum-day', 'python', 'weighted', 1000, 1000,
                  1000, 1000)
        """,
        (agent_id,),
    )
    spot_episode = uuid4()
    await conn.execute(
        "insert into public.position_episodes (id, agent_id, symbol, "
        "opened_at) values (%s, %s, %s, %s)",
        (spot_episode, agent_id, spot_symbol, now),
    )
    await conn.execute(
        """
        insert into public.paper_positions (
          agent_id, symbol, quantity, average_entry_price_usd, opened_at,
          max_exit_at, position_episode_id
        ) values (%s, %s, 1, 100, %s, %s, %s)
        """,
        (agent_id, spot_symbol, now, now + timedelta(days=1), spot_episode),
    )
    futures_episode = uuid4()
    await conn.execute(
        """
        insert into public.position_episodes (
          id, agent_id, symbol, opened_at, market_type, position_side,
          venue, instrument_id
        ) values (%s, %s, %s, %s, 'FUTURES', 'SHORT', 'okx', 'X-TEST')
        """,
        (futures_episode, agent_id, futures_symbol, now),
    )
    await conn.execute(
        """
        insert into public.paper_positions (
          agent_id, symbol, quantity, average_entry_price_usd, opened_at,
          max_exit_at, position_episode_id, market_type, position_side,
          venue, instrument_id, contract_quantity, contract_size,
          leverage, initial_margin_usd, maintenance_margin_usd,
          instrument_metadata_fingerprint, price_currency,
          settle_currency, average_entry_price_native
        ) values (
          %s, %s, 0.1, 1000, %s, %s, %s, 'FUTURES', 'SHORT', 'okx',
          'X-TEST', 100, 0.001, 2, 50, 1, 'fp', 'USD', 'USD', 1000
        )
        """,
        (agent_id, futures_symbol, now, now + timedelta(days=1),
         futures_episode),
    )


@pg
def test_postgres_two_way_preflight_and_okx_guard_ignore_futures_rows():
    """One rolled-back transaction: other tests' rows are flattened inside
    it, only this test's SPOT and FUTURES rows are open, nothing commits."""
    from psycopg import AsyncConnection
    from psycopg.rows import dict_row

    async def run():
        conn = await AsyncConnection.connect(
            DATABASE_URL, row_factory=dict_row
        )
        try:
            await conn.execute(
                "update public.paper_positions set quantity = 0 "
                "where quantity > 0 and market_type = 'SPOT'"
            )
            await conn.execute(
                "update public.paper_entry_control set entries_paused = false"
            )
            repo = PostgresColonyRepository(
                database_url=DATABASE_URL, paper_fx_converter=object(),
            )

            @asynccontextmanager
            async def same_transaction():
                yield conn

            repo._connection = same_transaction
            unsettled = await repo._fetchone(
                """
                select count(*) as n from public.execution_orders
                 where execution_mode = 'paper' and market_type = 'SPOT'
                   and status not in ('filled', 'cancelled', 'canceled',
                                      'rejected', 'expired')
                """
            )
            tag = uuid4().hex[:6].upper()
            futures_symbol = f"F{tag}/USD:XPERP"

            # An open OKX SPOT position next to a FUTURES position.
            okx_agent = uuid4()
            await _seed_positions(conn, okx_agent, "BTC/USDC", futures_symbol)

            # Provenance: the context is stored inside the existing
            # market_snapshot jsonb; the decision row is otherwise unchanged.
            context = _context("okx", "BTC/USDC", OKX_REFERENCE)
            decision_id = await repo.save_decision(
                agent_id=okx_agent,
                symbol="BTC/USDC",
                action=TradeAction.HOLD,
                confidence=D("0.5"),
                rationale="p1 provenance",
                strategy_score=D("0"),
                strategy_snapshot={},
                intelligence_run_id=None,
                market_snapshot={
                    "price_usd": "99.98",
                    "source": "okx_ws_v5_tickers",
                    "market_observation_id": None,
                    "execution_context": context.to_snapshot(),
                },
            )
            row = await repo._fetchone(
                "select market_snapshot, market_observation_id "
                "from public.agent_decisions where id = %s",
                (decision_id,),
            )
            assert row["market_observation_id"] is None
            assert ExecutionContext.from_snapshot(
                row["market_snapshot"]["execution_context"]
            ) == context
            with pytest.raises(ColonyRepositoryError, match="BTC/USDC"):
                await assert_spot_venue_preflight(repo, "kraken")
            await repo.assert_spot_positions_venue_compatible(venue="okx")
            if int(unsettled["n"]) == 0:
                # The FUTURES row does not block the spot cutover.
                await assert_spot_venue_preflight(repo, "okx")

            # A Kraken SPOT position blocks OKX; Kraken accepts it.
            await conn.execute(
                "update public.paper_positions set quantity = 0 "
                "where symbol = 'BTC/USDC'"
            )
            await _seed_positions(
                conn, uuid4(), f"K{tag}/USD", f"G{tag}/USD:XPERP"
            )
            await assert_spot_venue_preflight(repo, "kraken")
            with pytest.raises(ColonyRepositoryError, match="legacy"):
                await repo.assert_okx_paper_cutover_ready()
            with pytest.raises(ColonyRepositoryError, match=f"K{tag}/USD"):
                await repo.assert_spot_positions_venue_compatible(venue="okx")
        finally:
            await conn.rollback()
            await conn.close()

    asyncio.run(run())
