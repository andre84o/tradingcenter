"""P5: futures stop-loss / take-profit (migration 110).

docs/okx-futures-long-short.md, "Stop-loss and take-profit (P5)". An add
must leave the position with a stop-loss between its liquidation price and
mark (a take-profit is optional, on the other side of mark); the monitor
closes on mark without a flag, permission or agent decision, before the
liquidation check.
"""
import asyncio
from dataclasses import replace
from datetime import timedelta
from decimal import Decimal
from pathlib import Path
from types import SimpleNamespace

import pytest

from app.domain.trading import PositionEffect, PositionSide
from app.services.futures_paper_engine import _protective_trigger
from app.services.futures_paper_model import FuturesExecutionParams
from app.services.futures_paper_types import (
    OrderOrigin,
    RejectCode,
    request_fingerprint,
)
from app.workers import futures_paper as worker
from tests.test_futures_risk_guard import (
    NOW,
    check,
    inputs,
    market,
    plan,
    position,
    pre,
    request,
)

D = Decimal
MIGRATION = Path("postgres/migrations/110_futures_protective_exits.sql")
SHORT_OPEN = request(side=PositionSide.SHORT)


def test_migration_110_is_additive_and_ordered():
    sql = MIGRATION.read_text()
    manifest = Path("postgres/migrations/manifest.txt").read_text().split()
    assert manifest[-1] == "110_futures_protective_exits.sql"
    assert manifest.index("110_futures_protective_exits.sql") == (
        manifest.index("109_venue_identity_and_provenance.sql") + 1
    )
    for fragment in (
        "stop_loss_price_native numeric(30, 12)",
        "take_profit_price_native numeric(30, 12)",
        "origin in ('agent_decision', 'liquidation', 'protective_exit')",
        "references public.futures_market_snapshots(id)",
        "market_type = 'FUTURES' or futures_market_snapshot_id is null",
    ):
        assert fragment in sql
    lowered = sql.lower()
    assert "update public." not in lowered and "drop column" not in lowered


# Levels on adds ---------------------------------------------------------------

def test_an_add_needs_a_stop_loss():
    unprotected = plan()
    unprotected = replace(
        unprotected,
        position_after=replace(
            unprotected.position_after, stop_loss_price_native=None
        ),
    )
    assert check(unprotected).reason == RejectCode.STOP_LOSS_REQUIRED


@pytest.mark.parametrize(
    "the_plan, approved",
    [
        # LONG, mark 50 000, liquidation 30 000.
        (plan(stop_loss=D("45000"), take_profit=D("60000")), True),
        (plan(stop_loss=D("50000")), False),  # not below mark
        (plan(stop_loss=D("29000")), False),  # below liquidation
        (plan(stop_loss=D("45000"), take_profit=D("49000")), False),
        # SHORT, liquidation 70 000.
        (plan(SHORT_OPEN, stop_loss=D("55000"), take_profit=D("40000")), True),
        (plan(SHORT_OPEN, stop_loss=D("49000")), False),
        (plan(SHORT_OPEN, stop_loss=D("71000")), False),
        (plan(SHORT_OPEN, stop_loss=D("55000"), take_profit=D("51000")), False),
    ],
)
def test_levels_must_bracket_mark_inside_liquidation(the_plan, approved):
    decision = check(the_plan)
    if approved:
        assert decision.approved, decision
    else:
        assert decision.reason == RejectCode.PROTECTIVE_LEVELS_INVALID


def test_reduces_never_carry_levels_and_protective_exits_only_close():
    reduce = replace(
        request(effect=PositionEffect.REDUCE, leverage=None),
        stop_loss_price_native=D("40000"),
    )
    assert pre(reduce).reason == RejectCode.INVALID_INTENT
    protective_reduce = replace(
        request(effect=PositionEffect.REDUCE, leverage=None),
        origin=OrderOrigin.PROTECTIVE_EXIT,
    )
    assert pre(protective_reduce).reason == RejectCode.INVALID_INTENT
    protective_close = replace(
        request(effect=PositionEffect.CLOSE, leverage=None),
        origin=OrderOrigin.PROTECTIVE_EXIT,
    )
    assert pre(protective_close).approved


def test_fingerprint_unchanged_without_levels():
    base = request()
    assert request_fingerprint(base) == request_fingerprint(
        replace(base, stop_loss_price_native=None, take_profit_price_native=None)
    )
    assert request_fingerprint(base) != request_fingerprint(
        replace(base, stop_loss_price_native=D("45000"))
    )


# Trigger ----------------------------------------------------------------------

PARAMS = FuturesExecutionParams()


def _position(side, stop, take):
    return replace(
        position(side=side),
        stop_loss_price_native=D(stop) if stop else None,
        take_profit_price_native=D(take) if take else None,
    )


def _at(mark, age=1):
    return inputs(
        market=replace(
            market(), mark_price=D(mark), mark_observed_at=NOW - timedelta(seconds=age)
        )
    )


@pytest.mark.parametrize(
    "side, stop, take, mark, reason",
    [
        (PositionSide.LONG, "45000", "60000", "45000", "stop_loss"),
        (PositionSide.LONG, "45000", "60000", "60000", "take_profit"),
        (PositionSide.LONG, "45000", "60000", "50000", None),
        (PositionSide.SHORT, "55000", "40000", "55000", "stop_loss"),
        (PositionSide.SHORT, "55000", "40000", "40000", "take_profit"),
        (PositionSide.SHORT, "55000", None, "50000", None),
    ],
)
def test_trigger_on_mark(side, stop, take, mark, reason):
    trigger = _protective_trigger(_position(side, stop, take), _at(mark), PARAMS, NOW)
    if reason is None:
        assert trigger is None
    else:
        assert trigger["reason"] == reason and trigger["mark"] == mark


def test_stale_or_missing_mark_is_unknown_never_a_trigger():
    pos = _position(PositionSide.LONG, "45000", None)
    assert _protective_trigger(pos, _at("40000", age=600), PARAMS, NOW) == {
        "unknown": RejectCode.MARKET_STALE.value
    }
    assert _protective_trigger(pos, None, PARAMS, NOW) == {
        "unknown": RejectCode.MARKET_MISSING.value
    }


# Worker -----------------------------------------------------------------------

def test_worker_runs_protective_exits_before_liquidation():
    calls = []

    class Repo:
        async def list_open_futures_positions(self, agent_id=None):
            return ["open"]

    class Market:
        async def market_inputs(self, symbol, *, now):
            return None

    class Engine:
        repository = Repo()

        async def accrue_funding(self, *, now):
            return {}

        async def run_protective_exits(self, *, now):
            calls.append("protective")
            raise RuntimeError("boom")

        async def run_liquidations(self, *, now):
            calls.append("liquidation")
            return {"checked": 1}

    report = asyncio.run(worker.run_cycle(
        settings=SimpleNamespace(okx_futures_symbol_list=[]),
        engine=Engine(), market_data=Market(), now=None,
    ))
    # A failing protective step never skips the liquidation check.
    assert calls == ["protective", "liquidation"]
    assert report["protective_exits"] == {"error": "RuntimeError"}
    assert report["liquidation"] == {"checked": 1}
