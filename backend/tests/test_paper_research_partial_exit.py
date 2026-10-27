"""PAPER runs a validated partial exit (scale-out) next to the ATR trail.

Owner decision 2026-10-26: PAPER learns Multi-factor A 4h partial (#364,
50 % at +1.5R, 3 ATR trail after +1R), behind
PAPER_RESEARCH_PARTIAL_EXIT_ENABLED (off = refused as before). The trigger
is fixed at the BUY, entry + trigger_r × R, R = entry − initial stop
(replay's r_unit), stored on the position (migration 115), and the
protective exit sells the fraction once on the live bid at or above it.
"""

import asyncio
import os
import sys
from decimal import Decimal
from pathlib import Path
from uuid import uuid4

import psycopg
import pytest

from app.config import get_settings
from app.domain.models import PaperOrderRequest, TradeAction
from app.services import paper_research_exits
from app.services.backtest import _new_research_exit_v2_state
from app.services.colony_repository import ColonyRepositoryError
from app.services.paper import execute_paper_order, paper_fill_price
from app.services.paper_activation import paper_runtime_compatibility
from app.services.paper_protective_execution import (
    attach_research_partial_exit_state,
    execute_paper_protective_exit,
    research_partial_exit_reached,
)
from app.services.paper_research_exits import (
    RESEARCH_PARTIAL_EXIT,
    paper_atr_trail,
    paper_entry_risk_plan,
    paper_partial_exit,
    partial_exit_trigger_price,
)
from app.services.postgres_repositories import PostgresColonyRepository
from app.services.risk import RiskContext, evaluate_risk
from app.services.strategy_lab_paper_capabilities import genome_blockers
from app.workers.colony import _execute_approved, _risk_context, _with_entry_risk_plan
from tests.test_paper_research_atr_trail import _kraken_market_reference

DATABASE_URL = os.getenv("TEST_DATABASE_URL")
ROOT = Path(__file__).resolve().parents[1]
D = Decimal


def _partial_genome() -> dict:
    sys.path.insert(0, str(ROOT / "scripts"))
    import run_multi_factor_trend_candidates as runner

    [candidate] = [
        c for c in runner.build_candidates(runner.ISOLATED_SPEC_VERSION)
        if c["lineage"] == "multi-factor-trend-a-4h-partial"
    ]
    return candidate["genome"]


@pytest.fixture
def enabled(monkeypatch):
    monkeypatch.setattr(paper_research_exits, "partial_exit_enabled_setting", lambda: True)


# --- Which genomes PAPER runs -----------------------------------------------------

def test_off_by_default_the_partial_genome_is_refused_as_before():
    genome = _partial_genome()
    with pytest.raises(ValueError, match="research_exit_policy_not_paper_supported:partial_exit"):
        paper_atr_trail(genome)
    assert paper_runtime_compatibility(genome=genome, strategy_type="research_rule_spec_v1") == (
        False, ["research_exit_policy_not_paper_supported:partial_exit"])
    assert "partial_exit" not in paper_entry_risk_plan(
        genome=genome, price=D("100"), snapshots={"240": {"atr_14": "2"}})


def test_enabled_paper_runs_364_as_validated(enabled):
    genome = _partial_genome()
    assert paper_runtime_compatibility(
        genome=genome, strategy_type="research_rule_spec_v1") == (True, [])
    assert genome_blockers(genome) == []  # Strategy Lab's "PAPER-klar"
    trail = paper_atr_trail(genome)
    assert (trail["atr_multiple"], trail["activation_r"]) == (D("3.0"), D("1.0"))
    assert paper_partial_exit(genome) == {
        "version": "paper-research-partial-exit-v1",
        "trigger_r": D("1.5"),
        "fraction": D("0.5"),
    }
    plan = paper_entry_risk_plan(genome=genome, price=D("100"), snapshots={"240": {"atr_14": "2"}})
    assert plan["approved"] is True
    assert plan["partial_exit"] == {
        "version": "paper-research-partial-exit-v1", "trigger_r": "1.5", "fraction": "0.5"}


def test_enabled_still_refuses_other_exit_mechanisms(enabled):
    genome = _partial_genome()
    genome = {**genome, "research_exit_policy": {
        **genome["research_exit_policy"], "breakeven": {"trigger_r": 1.0, "offset_r": 0.0}}}
    assert paper_runtime_compatibility(genome=genome, strategy_type="research_rule_spec_v1") == (
        False, ["research_exit_policy_not_paper_supported:breakeven"])
    # A partial exit without the ATR trail is not the validated shape either.
    no_trail = {**genome, "research_exit_policy": {
        "policy_version": "research-exit-policy-v2",
        "partial_exit": {"trigger_r": 1.5, "fraction": 0.5}}}
    with pytest.raises(ValueError, match="no_atr_trail"):
        paper_partial_exit(no_trail)


# --- The trigger and the order ----------------------------------------------------

def test_the_trigger_is_replays_r_multiple():
    state = _new_research_exit_v2_state(entry_price=D("100.05"), initial_stop=D("95"), atr_value=None)
    replay = state["entry_price"] + D("1.5") * state["r_unit"]
    assert partial_exit_trigger_price(entry_price="100.05", initial_stop="95", trigger_r="1.5") == replay
    # Without a valid R replay never scales out; PAPER stores no trigger.
    for stop in ("100.05", "101", "0", None):
        assert partial_exit_trigger_price(entry_price="100.05", initial_stop=stop, trigger_r="1.5") is None


def test_risk_guard_approves_exactly_the_fraction():
    context = RiskContext(
        agent_status="active", net_equity_usd=D("1000"), peak_net_equity_usd=D("1000"),
        cash_balance_usd=D("500"), position_quantity=D("4"), market_price_usd=D("110"),
        last_trade_at=None, genome={}, critic_high_risk_size_multiplier=D("1"))
    approval = evaluate_risk(
        action=TradeAction.SELL, confidence=D("1"), context=context, fee_bps=D("40"),
        forced_exit_reason=RESEARCH_PARTIAL_EXIT, forced_exit_fraction=D("0.5"),
        slippage_bps=D("5"))
    assert approval.approved and approval.approved_action == TradeAction.SELL
    assert approval.reason == RESEARCH_PARTIAL_EXIT
    fill = execute_paper_order(PaperOrderRequest(
        agent_id=uuid4(), symbol="BTC/USD", action=TradeAction.SELL, market_price_usd=D("110"),
        notional_usd=approval.approved_notional_usd, cash_balance_usd=D("500"),
        position_quantity=D("4"), average_entry_price_usd=D("100"), fee_bps=D("40"),
        slippage_bps=D("5"), trading_style="swing"))
    assert fill.quantity == D("2") and fill.position_quantity_after == D("2")
    assert fill.fill_price_usd == paper_fill_price(D("110"), TradeAction.SELL, D("5"))
    assert fill.average_entry_price_after_usd == D("100")
    for bad in (D("0"), D("1"), D("1.5")):
        assert evaluate_risk(
            action=TradeAction.SELL, confidence=D("1"), context=context,
            forced_exit_reason=RESEARCH_PARTIAL_EXIT, forced_exit_fraction=bad,
        ).reason == "invalid_forced_exit_fraction"


def test_the_realtime_precheck_reads_the_cached_trigger():
    row = {"research_partial_exit_price_usd": "107.625", "research_partial_exit_at": None}
    assert research_partial_exit_reached(position=row, trigger_price=D("107.625"))
    assert not research_partial_exit_reached(position=row, trigger_price=D("107.6"))
    assert not research_partial_exit_reached(
        position={**row, "research_partial_exit_at": "2026-10-26T12:00:00Z"}, trigger_price=D("120"))
    assert not research_partial_exit_reached(position={}, trigger_price=D("120"))


def test_migration_115_is_registered_and_additive():
    manifest = (ROOT / "postgres/migrations/manifest.txt").read_text().split()
    assert manifest.index("115_paper_research_partial_exit.sql") == (
        manifest.index("114_operator_strategy_assignments.sql") + 1
    )
    sql = (ROOT / "postgres/migrations/115_paper_research_partial_exit.sql").read_text().lower()
    assert "add column if not exists research_partial_exit_price_usd" in sql
    assert "add column if not exists research_partial_exit_at timestamptz" in sql
    for forbidden in ("drop ", "risk_guard", "agent_trading_permissions", "update public"):
        assert forbidden not in sql


# --- Against PostgreSQL -----------------------------------------------------------

@pytest.mark.skipif(not DATABASE_URL, reason="TEST_DATABASE_URL is not configured")
def test_paper_scales_out_once_then_trails_the_rest(enabled):
    asyncio.run(_exercise_partial_exit())


async def _exercise_partial_exit() -> None:
    colony = PostgresColonyRepository(database_url=DATABASE_URL)
    settings = get_settings().model_copy(update={
        "paper_research_partial_exit_enabled": True, "market_data_provider": "kraken"})
    genome = {**_partial_genome(), "lineage": f"ci-partial-{uuid4().hex[:10]}"}
    agents = await colony.ensure_seed_agents(
        seed_genomes=[genome], birth_capital_usd=D("1000"),
        day_max_hold_minutes=1080, swing_max_hold_minutes=43200)
    agent = next(row for row in agents if row["lineage"] == genome["lineage"])
    price = D("100")
    context, _ = await _risk_context(repository=colony, agent=agent, symbol="BTC/USD", price=price)
    context = _with_entry_risk_plan(
        context=context, action=TradeAction.BUY, price=price,
        symbol_snapshots={"240": {"atr_14": "2"}})
    approval = evaluate_risk(
        action=TradeAction.BUY, confidence=D("1"), context=context, fee_bps=D("0"))
    assert approval.approved, approval.reason
    decision_id = await colony.save_decision(
        agent_id=agent["id"], symbol="BTC/USD", action=TradeAction.BUY, confidence=D("1"),
        rationale="partial exit e2e", strategy_score=D("1"), strategy_snapshot={},
        intelligence_run_id=None, market_snapshot={"price_usd": "100", "source": "pytest"})
    await colony.save_risk_evaluation(
        decision_id=decision_id, agent_id=agent["id"], symbol="BTC/USD",
        approval=approval, snapshot={"test": "paper-research-partial-exit"})
    assert await _execute_approved(
        repository=colony, agent=agent, symbol="BTC/USD", price=price,
        decision_id=decision_id, approval=approval,
        market_reference=_kraken_market_reference("BTC/USD", price)) is True

    # Equity is revalued from this exchange's latest price after each exit.
    exchange = f"ci-partial-{uuid4().hex[:8]}"

    async def exit_at(bid: str) -> bool:
        async with await psycopg.AsyncConnection.connect(DATABASE_URL) as conn:
            await conn.execute(
                """insert into public.market_snapshots (exchange, symbol, last_price, bid_price,
                       ask_price, vwap_24h, low_24h, high_24h, open_24h, source)
                   values (%s, 'BTC/USD', %s, %s, %s, %s, %s, %s, %s, 'pytest')""",
                (exchange, *([bid] * 7)))
        current = await colony.get_position(agent_id=agent["id"], symbol="BTC/USD")
        refreshed = await colony.get_agent(agent["id"])
        return await execute_paper_protective_exit(
            repository=colony, agent=refreshed, position=current, exchange=exchange,
            trigger_price=D(bid), execution_price=D(bid), settings=settings,
            source="pytest", market_reference=_kraken_market_reference("BTC/USD", D(bid)),
            execution_context=_context(D(bid)))

    try:
        position = await colony.get_position(agent_id=agent["id"], symbol="BTC/USD")
        entry = D(str(position["average_entry_price_usd"]))
        stop = D(str(position["stop_loss_price_usd"]))
        quantity = D(str(position["quantity"]))
        trigger = entry + D("1.5") * (entry - stop)
        state = await colony.get_research_partial_exit_state(agent_id=agent["id"], symbol="BTC/USD")
        assert D(str(state["research_partial_exit_price_usd"])) == trigger
        assert state["research_partial_exit_at"] is None

        rows = [r for r in await attach_research_partial_exit_state(
            repository=colony,
            positions=await colony.get_realtime_open_positions(symbol="BTC/USD"),
            settings=settings) if str(r["agent_id"]) == str(agent["id"])]
        assert D(str(rows[0]["research_partial_exit_price_usd"])) == trigger

        below = str((trigger - D("0.01")).quantize(D("0.01")))
        assert await exit_at(below) is False
        at = str(trigger.quantize(D("0.01"), rounding="ROUND_UP"))
        assert await exit_at(at) is True
        position = await colony.get_position(agent_id=agent["id"], symbol="BTC/USD")
        assert D(str(position["quantity"])) == quantity / 2
        assert D(str(position["stop_loss_price_usd"])) == stop  # the trail's, unchanged
        assert D(str(position["average_entry_price_usd"])) == entry
        state = await colony.get_research_partial_exit_state(agent_id=agent["id"], symbol="BTC/USD")
        assert state["research_partial_exit_at"] is not None
        async with await psycopg.AsyncConnection.connect(DATABASE_URL) as conn:
            cur = await conn.execute(
                """select d.action::text, d.rationale_summary, f.side, f.quantity
                     from public.agent_decisions d
                     join public.execution_fills f on f.decision_id = d.id
                    where d.agent_id = %s order by f.created_at""", (agent["id"],))
            fills = await cur.fetchall()
        assert [(f[0], f[1], f[2]) for f in fills] == [
            ("buy", "partial exit e2e", "buy"), ("sell", RESEARCH_PARTIAL_EXIT, "sell")]
        assert D(str(fills[1][3])) == quantity / 2

        # Once per position: a higher price does not scale out again.
        assert await exit_at(str(trigger + D("20"))) is False
        # The stop still closes the rest.
        assert await exit_at(str(stop - D("0.01"))) is True
        assert await colony.get_position(agent_id=agent["id"], symbol="BTC/USD") is None
    finally:
        async with await psycopg.AsyncConnection.connect(DATABASE_URL) as conn:
            await conn.execute("delete from public.paper_positions where agent_id = %s", (agent["id"],))
            await conn.execute("delete from public.market_snapshots where exchange = %s", (exchange,))
            await conn.execute("update public.agents set status = 'paused' where id = %s", (agent["id"],))


def _context(price):
    from app.services.execution_context import build_spot_execution_context

    return build_spot_execution_context(
        venue="kraken", symbol="BTC/USD", reference={"last_price": price, "source": "kraken"})


@pytest.mark.skipif(not DATABASE_URL, reason="TEST_DATABASE_URL is not configured")
def test_a_second_scale_out_fails_the_whole_fill(enabled):
    asyncio.run(_exercise_double_take())


async def _exercise_double_take() -> None:
    from app.services.risk import RiskApproval

    colony = PostgresColonyRepository(database_url=DATABASE_URL)
    genome = {**_partial_genome(), "lineage": f"ci-partial2-{uuid4().hex[:10]}"}
    agents = await colony.ensure_seed_agents(
        seed_genomes=[genome], birth_capital_usd=D("1000"),
        day_max_hold_minutes=1080, swing_max_hold_minutes=43200)
    agent = next(row for row in agents if row["lineage"] == genome["lineage"])
    try:
        episode = uuid4()
        async with await psycopg.AsyncConnection.connect(DATABASE_URL) as conn:
            await conn.execute(
                """insert into public.position_episodes (id, agent_id, symbol, opened_at)
                   values (%s, %s, 'BTC/USD', now())""", (episode, agent["id"]))
            await conn.execute(
                """insert into public.paper_positions (agent_id, symbol, quantity,
                       average_entry_price_usd, opened_at, max_exit_at, stop_loss_price_usd,
                       research_partial_exit_price_usd, research_partial_exit_at, position_episode_id)
                   values (%s, 'BTC/USD', 2, 100, now(), now() + interval '1 day', 95, 107.5,
                           now(), %s)""", (agent["id"], episode))
        fill = execute_paper_order(PaperOrderRequest(
            agent_id=agent["id"], symbol="BTC/USD", action=TradeAction.SELL,
            market_price_usd=D("108"), notional_usd=D("108"), cash_balance_usd=D("1000"),
            position_quantity=D("2"), average_entry_price_usd=D("100"), fee_bps=D("0"),
            slippage_bps=D("0"), trading_style="swing"))
        approval = RiskApproval(
            approved=True, requested_action=TradeAction.SELL, approved_action=TradeAction.SELL,
            reason=RESEARCH_PARTIAL_EXIT, confidence=D("1"), drawdown_pct=D("0"),
            requested_notional_usd=D("108"), approved_notional_usd=D("108"),
            stop_loss_price_usd=None, take_profit_price_usd=None)
        decision_id = await colony.save_decision(
            agent_id=agent["id"], symbol="BTC/USD", action=TradeAction.SELL, confidence=D("1"),
            rationale=RESEARCH_PARTIAL_EXIT, strategy_score=D("0"), strategy_snapshot={},
            intelligence_run_id=None, market_snapshot={"price_usd": "108", "source": "pytest"})
        with pytest.raises(ColonyRepositoryError, match="already taken"):
            await colony.apply_fill(decision_id=decision_id, agent=agent, fill=fill, approval=approval)
        position = await colony.get_position(agent_id=agent["id"], symbol="BTC/USD")
        assert D(str(position["quantity"])) == D("2")  # rolled back
    finally:
        async with await psycopg.AsyncConnection.connect(DATABASE_URL) as conn:
            await conn.execute("delete from public.paper_positions where agent_id = %s", (agent["id"],))
            await conn.execute("update public.agents set status = 'paused' where id = %s", (agent["id"],))
