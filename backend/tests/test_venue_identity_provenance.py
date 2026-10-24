"""P2 venue identity and provenance (docs/multi-venue-inventory.md, P2).

Migration 109 adds venue/market type/instrument/protocol columns to
decisions and risk evaluations, links an order to the risk evaluation that
approved it, stores every FX quote used for a USD valuation and records
observation receive times. The Risk Guard refuses entries while the colony's
SPOT exposure is valued at a stale price. Nothing is backfilled or inferred.
"""
import asyncio
import os
from contextlib import asynccontextmanager
from datetime import datetime, timedelta, timezone
from decimal import Decimal
from pathlib import Path
from types import SimpleNamespace
from uuid import uuid4

import pytest

from app.domain.models import TradeAction
from app.services.colony_repository import ColonyRepositoryError
from app.services.execution_context import (
    EXECUTION_CONTEXT_VERSION,
    build_spot_execution_context,
    decision_venue_columns,
    venue_instrument_id,
)
from app.services.postgres_repositories import PostgresColonyRepository
from app.services.risk import RiskContext, evaluate_risk
from app.workers import colony as colony_worker

D = Decimal
ROOT = Path(__file__).resolve().parents[1]
MIGRATIONS = ROOT / "postgres" / "migrations"
DATABASE_URL = os.getenv("TEST_DATABASE_URL")
pg = pytest.mark.skipif(
    not DATABASE_URL, reason="TEST_DATABASE_URL is not configured"
)
NOW = datetime.now(timezone.utc)
KRAKEN_REFERENCE = {
    "last_price": D("100.10"),
    "bid_price": D("100.00"),
    "ask_price": D("100.20"),
    "observed_at": NOW,
    "source": "kraken_ws_v2",
    "market_observation_id": 7,
}
OKX_REFERENCE = {
    **KRAKEN_REFERENCE,
    "source": "okx_ws_v5_tickers",
    "quote_conversion_version": "okx-usdc-usd-paper-v1",
}


# Migration contract ----------------------------------------------------------

def test_migration_109_is_additive_and_ordered_after_108():
    sql = (MIGRATIONS / "109_venue_identity_and_provenance.sql").read_text()
    manifest = (MIGRATIONS / "manifest.txt").read_text().split()
    assert manifest.index("109_venue_identity_and_provenance.sql") == (
        manifest.index("108_futures_paper_execution.sql") + 1
    )
    for fragment in (
        "%1$s_venue_identity_check",
        "array['agent_decisions', 'risk_evaluations']",
        "execution_protocol_version",
        "risk_evaluation_id bigint",
        "references public.risk_evaluations(id)",
        "create table if not exists public.fx_observations",
        "unique (source, base_currency, quote_currency, observed_at)",
        "check (bid <= ask)",
        "alter table public.realtime_market_observations",
    ):
        assert fragment in sql
    lowered = sql.lower()
    # Nothing is backfilled or dropped: legacy rows keep NULL.
    assert "update public." not in lowered
    assert "drop table" not in lowered
    assert "drop column" not in lowered
    # FUTURES shape is untouched: SPOT may name kraken/okx, nothing else.
    assert lowered.count("venue in ('kraken', 'okx')") == 2
    assert lowered.count("venue in (''kraken'', ''okx'')") == 2


# Decision venue columns ------------------------------------------------------

def test_decision_venue_columns_come_from_the_execution_context():
    kraken = build_spot_execution_context(
        venue="kraken", symbol="BTC/USD", reference=KRAKEN_REFERENCE,
    )
    assert decision_venue_columns(
        {"execution_context": kraken.to_snapshot()}
    ) == {
        "venue": "kraken",
        "market_type": "SPOT",
        "instrument_id": "XBTUSD",
        "execution_protocol_version": EXECUTION_CONTEXT_VERSION,
    }
    okx = build_spot_execution_context(
        venue="okx", symbol="BTC/USDC", reference=OKX_REFERENCE,
    )
    columns = decision_venue_columns({"execution_context": okx.to_snapshot()})
    assert columns["venue"] == "okx"
    assert columns["instrument_id"] == "BTC-USDC"


@pytest.mark.parametrize(
    "snapshot",
    [
        None,
        {},
        {"execution_context": None},
        {"execution_context": {"protocol_version": "unknown-v0"}},
        {"execution_context": "kraken"},
    ],
)
def test_missing_or_unreadable_context_never_infers_a_venue(snapshot):
    assert set(decision_venue_columns(snapshot).values()) == {None}


def test_unknown_symbol_has_no_instrument_id():
    assert venue_instrument_id("kraken", "NOPE/USD") is None
    assert venue_instrument_id("binance", "BTC/USD") is None


# Stale exposure gate ---------------------------------------------------------

def _context(**overrides):
    values = {
        "agent_status": "active",
        "net_equity_usd": D("100"),
        "peak_net_equity_usd": D("100"),
        "cash_balance_usd": D("100"),
        "position_quantity": D("0"),
        "market_price_usd": D("100"),
        "last_trade_at": None,
        "genome": {
            "min_confidence": 0.30,
            "risk_per_trade_pct": 0.01,
            "max_position_pct": 0.20,
            "stop_loss_pct": 0.02,
            "take_profit_rr": 2.0,
            "max_drawdown_pct": 0.20,
            "cooldown_minutes": 30,
        },
        "colony_current_net_equity_usd": D("500"),
        "colony_total_exposure_usd": D("0"),
        "colony_max_total_exposure_pct": D("0.60"),
    }
    values.update(overrides)
    return RiskContext(**values)


def test_entry_is_refused_while_exposure_has_a_stale_price():
    result = evaluate_risk(
        action=TradeAction.BUY,
        confidence=D("0.90"),
        context=_context(colony_exposure_stale_symbols=("ETH/USD",)),
    )
    assert result.approved is False
    assert result.reason == "colony_exposure_price_stale"


def test_fresh_exposure_and_disabled_cap_are_unchanged():
    fresh = evaluate_risk(
        action=TradeAction.BUY, confidence=D("0.90"), context=_context(),
    )
    assert fresh.approved is True
    disabled = evaluate_risk(
        action=TradeAction.BUY,
        confidence=D("0.90"),
        context=_context(
            colony_max_total_exposure_pct=D("0"),
            colony_exposure_stale_symbols=("ETH/USD",),
        ),
    )
    assert disabled.approved is True


def test_stale_exposure_never_blocks_an_exit():
    result = evaluate_risk(
        action=TradeAction.SELL,
        confidence=D("0.10"),
        context=_context(
            position_quantity=D("0.25"),
            colony_exposure_stale_symbols=("ETH/USD",),
        ),
    )
    assert result.approved is True
    assert result.approved_action != TradeAction.BUY


class _ExposureRepository:
    def __init__(self, stale):
        self.stale = stale
        self.calls = []

    async def get_colony_risk_net_equity(self, *, risk_date):
        return D("500")

    async def get_colony_total_exposure_usd(self, *, exchange):
        return D("100")

    async def get_stale_spot_exposure_symbols(self, *, exchange, max_age_seconds):
        self.calls.append((exchange, max_age_seconds))
        return list(self.stale)


def _colony_settings(exposure_pct="0.5"):
    return SimpleNamespace(
        colony_max_daily_loss_pct=D("0"),
        colony_max_total_exposure_pct=D(exposure_pct),
        spot_valuation_max_price_age_seconds=120,
    )


def test_colony_snapshot_reports_stale_exposure_symbols():
    repository = _ExposureRepository(["ETH/USD"])
    snapshot = asyncio.run(colony_worker._colony_risk_snapshot(
        repository=repository, settings=_colony_settings(), exchange="kraken",
    ))
    assert snapshot["stale_exposure_symbols"] == ["ETH/USD"]
    assert repository.calls == [("kraken", 120)]


def test_colony_snapshot_skips_the_age_read_without_an_exposure_cap():
    repository = _ExposureRepository(["ETH/USD"])
    snapshot = asyncio.run(colony_worker._colony_risk_snapshot(
        repository=repository,
        settings=_colony_settings("0"),
        exchange="kraken",
    ))
    assert not snapshot.get("stale_exposure_symbols")
    assert repository.calls == []


def test_stale_symbols_include_missing_and_old_prices():
    repository = PostgresColonyRepository(database_url="postgresql://test")

    async def fetchall(query, params=()):
        return [{"symbol": "BTC/USD"}, {"symbol": "ETH/USD"}, {"symbol": "SOL/USD"}]

    async def reference(*, exchange, symbol):
        if symbol == "BTC/USD":
            return {"observed_at": datetime.now(timezone.utc)}
        if symbol == "ETH/USD":
            return {"observed_at": datetime.now(timezone.utc) - timedelta(minutes=5)}
        raise ColonyRepositoryError("no price")

    repository._fetchall = fetchall
    repository.get_latest_market_reference = reference
    assert asyncio.run(repository.get_stale_spot_exposure_symbols(
        exchange="kraken", max_age_seconds=120,
    )) == ["ETH/USD", "SOL/USD"]


# PostgreSQL -------------------------------------------------------------------

@pg
def test_postgres_decision_risk_evaluation_and_fx_provenance():
    """One rolled-back transaction; nothing commits."""
    from psycopg import AsyncConnection
    from psycopg.errors import CheckViolation
    from psycopg.rows import dict_row

    async def run():
        conn = await AsyncConnection.connect(DATABASE_URL, row_factory=dict_row)
        try:
            repo = PostgresColonyRepository(database_url=DATABASE_URL)

            @asynccontextmanager
            async def same_transaction():
                yield conn

            repo._connection = same_transaction
            agent_id = uuid4()
            await conn.execute(
                """
                insert into public.agents (
                  id, lineage, model_provider, model_name, birth_capital_usd,
                  gross_equity_usd, net_equity_usd, peak_net_equity_usd
                ) values (%s, 'momentum-day', 'python', 'weighted', 1000,
                          1000, 1000, 1000)
                """,
                (agent_id,),
            )
            context = build_spot_execution_context(
                venue="kraken", symbol="BTC/USD", reference=KRAKEN_REFERENCE,
            )
            decision_id = await repo.save_decision(
                agent_id=agent_id,
                symbol="BTC/USD",
                action=TradeAction.BUY,
                confidence=D("0.7"),
                rationale="p2 provenance",
                strategy_score=D("0"),
                strategy_snapshot={},
                intelligence_run_id=None,
                market_snapshot={
                    "price_usd": "100.10",
                    "execution_context": context.to_snapshot(),
                },
            )
            await repo.save_risk_evaluation(
                decision_id=decision_id,
                agent_id=agent_id,
                symbol="BTC/USD",
                approval=evaluate_risk(
                    action=TradeAction.BUY,
                    confidence=D("0.90"),
                    context=_context(),
                ),
                snapshot={},
            )
            for table, key in (
                ("agent_decisions", "id"),
                ("risk_evaluations", "decision_id"),
            ):
                row = await repo._fetchone(
                    f"select venue, market_type, instrument_id, "
                    f"execution_protocol_version from public.{table} "
                    f"where {key} = %s",
                    (decision_id,),
                )
                assert row == {
                    "venue": "kraken",
                    "market_type": "SPOT",
                    "instrument_id": "XBTUSD",
                    "execution_protocol_version": EXECUTION_CONTEXT_VERSION,
                }

            # FX quotes are stored once per source, pair and time.
            observed = datetime(2026, 10, 24, 12, tzinfo=timezone.utc)
            first = await repo.save_fx_observation(
                base_currency="USDC", quote_currency="USD",
                bid=D("0.9999"), ask=D("1.0001"),
                observed_at=observed, source="test_fx",
            )
            second = await repo.save_fx_observation(
                base_currency="USDC", quote_currency="USD",
                bid=D("0.9999"), ask=D("1.0001"),
                observed_at=observed, source="test_fx",
            )
            assert first == second

            # A venue outside kraken/okx cannot be recorded.
            await conn.execute("savepoint bad_venue")
            with pytest.raises(CheckViolation):
                await conn.execute(
                    "update public.agent_decisions set venue = 'binance' "
                    "where id = %s",
                    (decision_id,),
                )
            await conn.execute("rollback to savepoint bad_venue")
        finally:
            await conn.rollback()
            await conn.close()

    asyncio.run(run())
