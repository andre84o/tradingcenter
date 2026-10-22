"""PAPER executes research_entry_risk (ATR entry stop) for rule-spec Champions.

Decision 2026-10-20, step two of three: the stop is entry price minus
atr_multiple x ATR(14) on the spec's timeframe, sizing uses that distance,
and a plan without take_profit_rr sets no take-profit price. The colony
builds a plan for every BUY of such a genome; an unapproved plan rejects
the entry.
"""

import asyncio
import os
from datetime import datetime, timezone
from decimal import Decimal
from uuid import uuid4

import psycopg
import pytest

from app.domain.models import TradeAction
from app.services.paper_activation import paper_runtime_compatibility
from app.services.paper_research_exits import paper_entry_risk_plan
from app.services.postgres_repositories import PostgresColonyRepository
from app.services.risk import RiskContext, evaluate_risk
from app.workers.colony import (
    _execute_approved,
    _risk_context,
    _with_entry_risk_plan,
)
from tests.test_paper_research_max_hold import _trend_v3_genome

DATABASE_URL = os.getenv("TEST_DATABASE_URL")

NOW = datetime(2026, 10, 20, 12, tzinfo=timezone.utc)
PRICE = Decimal("100")
# Trend-following v3: 3 x ATR(14) on 1440, no fixed target.
SNAPSHOTS = {"1440": {"atr_14": "2.5"}, "15": {"atr_14": "0.2"}}

def _kraken_market_reference(symbol, price):
    """A Kraken REST-fallback reference with its venue execution context."""
    from app.services.execution_context import build_spot_execution_context

    return {
        "price_usd": str(price),
        "source": "kraken",
        "execution_context": build_spot_execution_context(
            venue="kraken",
            symbol=symbol,
            reference={"last_price": price, "source": "kraken"},
        ).to_snapshot(),
    }



def _context(genome: dict, plan: dict | None = None) -> RiskContext:
    return RiskContext(
        agent_status="active",
        net_equity_usd=Decimal("1000"),
        peak_net_equity_usd=Decimal("1000"),
        cash_balance_usd=Decimal("1000"),
        position_quantity=Decimal("0"),
        market_price_usd=PRICE,
        last_trade_at=None,
        genome=genome,
        entry_risk_plan=plan,
    )


def _buy(genome: dict, plan: dict | None = None):
    return evaluate_risk(
        action=TradeAction.BUY,
        confidence=Decimal("1"),
        context=_context(genome, plan),
        fee_bps=Decimal("10"),
        now=NOW,
    )


def test_plan_uses_atr_on_the_spec_timeframe():
    plan = paper_entry_risk_plan(
        genome=_trend_v3_genome(), price=PRICE, snapshots=SNAPSHOTS
    )

    assert plan["approved"] is True
    assert plan["stop_loss_price_usd"] == Decimal("92.5")
    assert plan["take_profit_price_usd"] is None
    assert plan["stop_loss_pct"] == Decimal("0.075")
    assert plan["atr_timeframe_minutes"] == 1440
    assert plan["version"] == "paper-research-entry-risk-v1"


def test_risk_guard_stops_and_sizes_on_the_atr_plan():
    genome = _trend_v3_genome()
    plan = paper_entry_risk_plan(genome=genome, price=PRICE, snapshots=SNAPSHOTS)

    approval = _buy(genome, plan)

    assert approval.approved is True
    assert approval.stop_loss_price_usd == Decimal("92.5")
    assert approval.take_profit_price_usd is None
    # risk 1 % of 1000 over a 7.5 % stop = 133.33; entry_cash_pct and
    # max_position_pct 0.5 allow 500, so the risk budget binds.
    assert approval.requested_notional_usd.quantize(Decimal("0.01")) == (
        Decimal("133.33")
    )
    audit = approval.audit_snapshot["research_entry_risk_plan"]
    assert audit["stop_loss_pct"] == "0.075"
    assert audit["atr_14"] == "2.5"


def test_missing_atr_or_bad_distance_rejects_the_entry():
    genome = _trend_v3_genome()

    no_atr = paper_entry_risk_plan(
        genome=genome, price=PRICE, snapshots={"15": {"atr_14": "0.2"}}
    )
    rejected = _buy(genome, no_atr)
    assert rejected.approved is False
    assert rejected.reason == "missing_atr_for_dynamic_stop"
    too_wide = paper_entry_risk_plan(
        genome=genome, price=PRICE, snapshots={"1440": {"atr_14": "40"}}
    )
    assert _buy(genome, too_wide).reason == "invalid_atr_stop_distance"


def test_entry_risk_on_a_weighted_genome_is_refused():
    genome = {
        "strategy_type": "weighted_signal_v1",
        "research_entry_risk": _trend_v3_genome()["research_entry_risk"],
    }
    plan = paper_entry_risk_plan(genome=genome, price=PRICE, snapshots=SNAPSHOTS)

    assert plan["approved"] is False
    assert _buy(genome, plan).reason == (
        "research_entry_risk_not_paper_supported"
    )
    compatible, reasons = paper_runtime_compatibility(
        genome=genome, strategy_type="weighted_signal_v1"
    )
    assert compatible is False
    assert "research_entry_risk_not_paper_supported" in reasons


def test_genomes_without_the_field_are_unchanged():
    genome = {
        key: value
        for key, value in _trend_v3_genome().items()
        if key != "research_entry_risk"
    }

    assert paper_entry_risk_plan(
        genome=genome, price=PRICE, snapshots=SNAPSHOTS
    ) is None
    approval = _buy(genome)
    # The genome's 3 % stop and 2.2 R target, as before.
    assert approval.stop_loss_price_usd == Decimal("97.00")
    assert approval.take_profit_price_usd == Decimal("106.6000")
    assert "research_entry_risk_plan" not in approval.audit_snapshot


def test_entry_risk_alone_is_paper_compatible():
    genome = {
        key: value
        for key, value in _trend_v3_genome().items()
        if key != "research_exit_policy"
    }

    assert paper_runtime_compatibility(
        genome=genome, strategy_type="research_rule_spec_v1"
    ) == (True, [])


def test_invalid_entry_risk_spec_fails_activation():
    genome = {
        **_trend_v3_genome(),
        "research_entry_risk": {"policy_version": "atr-entry-risk-v9"},
    }

    compatible, reasons = paper_runtime_compatibility(
        genome=genome, strategy_type="research_rule_spec_v1"
    )
    assert compatible is False
    assert "invalid_research_entry_risk" in reasons
    plan = paper_entry_risk_plan(genome=genome, price=PRICE, snapshots=SNAPSHOTS)
    assert plan["reason"] == "invalid_research_entry_risk"


# --- Colony wiring and persistence (PostgreSQL) -----------------------------


def test_colony_attaches_the_plan_only_to_buys_of_such_genomes():
    genome = _trend_v3_genome()
    context = _context(genome)

    buy = _with_entry_risk_plan(
        context=context,
        action=TradeAction.BUY,
        price=PRICE,
        symbol_snapshots=SNAPSHOTS,
    )
    assert buy.entry_risk_plan["stop_loss_price_usd"] == Decimal("92.5")
    assert _with_entry_risk_plan(
        context=context,
        action=TradeAction.SELL,
        price=PRICE,
        symbol_snapshots=SNAPSHOTS,
    ) is context
    plain = _context({"strategy_type": "weighted_signal_v1"})
    assert _with_entry_risk_plan(
        context=plain,
        action=TradeAction.BUY,
        price=PRICE,
        symbol_snapshots=SNAPSHOTS,
    ) is plain
    # Missing snapshots still produce a plan, unapproved: the entry fails.
    empty = _with_entry_risk_plan(
        context=context,
        action=TradeAction.BUY,
        price=PRICE,
        symbol_snapshots=None,
    )
    assert empty.entry_risk_plan["approved"] is False


@pytest.mark.skipif(
    not DATABASE_URL, reason="TEST_DATABASE_URL is not configured"
)
def test_atr_stop_and_no_target_are_persisted_on_the_paper_position():
    asyncio.run(_exercise_persistence())


async def _exercise_persistence() -> None:
    colony = PostgresColonyRepository(database_url=DATABASE_URL)
    genome = {
        **_trend_v3_genome(),
        "lineage": f"ci-entry-risk-{uuid4().hex[:10]}",
    }
    genome.pop("research_exit_policy")
    agents = await colony.ensure_seed_agents(
        seed_genomes=[genome],
        birth_capital_usd=Decimal("1000"),
        day_max_hold_minutes=1080,
        swing_max_hold_minutes=4320,
    )
    agent = next(row for row in agents if row["lineage"] == genome["lineage"])

    context, _ = await _risk_context(
        repository=colony, agent=agent, symbol="BTC/USD", price=PRICE
    )
    context = _with_entry_risk_plan(
        context=context,
        action=TradeAction.BUY,
        price=PRICE,
        symbol_snapshots=SNAPSHOTS,
    )
    approval = evaluate_risk(
        action=TradeAction.BUY,
        confidence=Decimal("1"),
        context=context,
        fee_bps=Decimal("0"),
    )
    assert approval.approved is True

    decision_id = await colony.save_decision(
        agent_id=agent["id"],
        symbol="BTC/USD",
        action=TradeAction.BUY,
        confidence=Decimal("1"),
        rationale="entry risk e2e",
        strategy_score=Decimal("1"),
        strategy_snapshot={},
        intelligence_run_id=None,
        market_snapshot={"price_usd": "100", "source": "pytest"},
    )
    await colony.save_risk_evaluation(
        decision_id=decision_id,
        agent_id=agent["id"],
        symbol="BTC/USD",
        approval=approval,
        snapshot={"test": "paper-research-entry-risk"},
    )
    assert await _execute_approved(
        repository=colony,
        agent=agent,
        symbol="BTC/USD",
        price=PRICE,
        decision_id=decision_id,
        approval=approval,
        market_reference=_kraken_market_reference("BTC/USD", PRICE),
    ) is True

    try:
        position = await colony.get_position(
            agent_id=agent["id"], symbol="BTC/USD"
        )
        assert Decimal(str(position["stop_loss_price_usd"])) == Decimal("92.5")
        assert position["take_profit_price_usd"] is None
    finally:
        # Other repository tests assume no open positions in the database.
        async with await psycopg.AsyncConnection.connect(DATABASE_URL) as conn:
            await conn.execute(
                "delete from public.paper_positions where agent_id = %s",
                (agent["id"],),
            )
            await conn.execute(
                "update public.agents set status = 'paused' where id = %s",
                (agent["id"],),
            )
