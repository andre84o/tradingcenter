"""S2: risk classes chosen by the system (owner decision 2026-10-27).

docs/architecture.md, "Risk classes"; app/services/risk_classes.py;
migration 117. The class, never the genome, sets the risk per trade and the
largest position; a class drawdown breach pauses the agent and marks the
strategy version failed in PAPER (v2, migration 118).
"""
import asyncio
import os
from datetime import datetime, timedelta, timezone
from decimal import Decimal
from uuid import uuid4

import pytest

from app.domain.models import TradeAction
from app.services import risk_classes as rc
from app.services.risk import RiskContext, evaluate_risk
from app.workers import colony

NOW = datetime(2026, 11, 30, 12, tzinfo=timezone.utc)
VERSION = "11111111-1111-1111-1111-111111111111"


def state(name="LOW", baseline="1000", peak=None, days_ago=1, version=VERSION):
    return {
        "id": 7,
        "risk_class": name,
        "baseline_net_equity_usd": Decimal(baseline),
        "peak_net_equity_usd": Decimal(peak) if peak else None,
        "strategy_version_id": version,
        "created_at": NOW - timedelta(days=days_ago),
    }


def decide(current, net, closed=0, peak=None, version=VERSION):
    return rc.evaluate_risk_class(
        current=current,
        peak_net_equity_usd=peak if peak is not None else (current or {}).get("peak_net_equity_usd"),
        net_equity_usd=net,
        strategy_version_id=version,
        closed_trades_since=closed,
        now=NOW,
    )


# Rules -----------------------------------------------------------------------

def test_class_limits_are_the_approved_values():
    assert (rc.LOW.risk_per_trade_pct, rc.LOW.max_position_pct, rc.LOW.max_drawdown_pct) == (
        Decimal("0.005"), Decimal("0.25"), Decimal("0.15"))
    assert (rc.NORMAL.risk_per_trade_pct, rc.NORMAL.max_position_pct, rc.NORMAL.max_drawdown_pct) == (
        Decimal("0.01"), Decimal("0.50"), Decimal("0.25"))
    assert (rc.HIGH.risk_per_trade_pct, rc.HIGH.max_position_pct, rc.HIGH.max_drawdown_pct) == (
        Decimal("0.02"), Decimal("0.75"), Decimal("0.35"))
    assert rc.RISK_CLASS_POLICY_VERSION == "risk-class-policy-v2"
    with pytest.raises(TypeError):
        rc.RISK_CLASSES["LOW"] = rc.HIGH


def test_a_new_agent_and_a_changed_strategy_start_in_low():
    first = decide(None, "1500")
    assert (first.action, first.risk_class, first.baseline_net_equity_usd) == (
        "initial", "LOW", Decimal("1500"))
    changed = decide(state("HIGH"), "1200", version="22222222-2222-2222-2222-222222222222")
    assert (changed.action, changed.risk_class, changed.previous_class) == (
        "strategy_changed", "LOW", "HIGH")


def test_failure_at_the_class_drawdown_from_the_peak_since_the_class_started():
    assert decide(state("LOW", peak="1200"), "1021").action == "keep"  # 14.9 %
    failed = decide(state("LOW", peak="1200"), "1020")  # 15 % from 1200
    assert (failed.action, failed.reason) == ("failed", "class_max_drawdown_breached")
    assert not failed.records_event
    assert decide(state("HIGH", baseline="1000"), "650").action == "failed"


def test_half_the_limit_moves_one_class_down_and_low_only_fails():
    demoted = decide(state("NORMAL"), "875")  # 12.5 % = half of 25 %
    assert (demoted.action, demoted.risk_class, demoted.baseline_net_equity_usd) == (
        "demoted", "LOW", Decimal("875"))
    assert decide(state("LOW"), "930").action == "keep"


def test_review_after_30_days_and_20_closed_trades():
    up = decide(state("LOW", days_ago=30), "1010", closed=20)
    assert (up.action, up.risk_class, up.baseline_net_equity_usd) == ("promoted", "NORMAL", Decimal("1010"))
    assert decide(state("LOW", days_ago=29), "1010", closed=40).action == "keep"
    assert decide(state("LOW", days_ago=60), "1010", closed=19).action == "keep"
    assert decide(state("HIGH", days_ago=30), "1010", closed=20).action == "keep"
    down = decide(state("NORMAL", days_ago=30), "990", closed=20)
    assert (down.action, down.risk_class) == ("demoted", "LOW")
    assert decide(state("LOW", days_ago=30), "990", closed=20).action == "keep"


def test_colony_caps_follow_the_classes_and_settings_only_tighten():
    agents = [
        {"risk_class": "LOW", "net_equity_usd": "1000"},
        {"risk_class": "HIGH", "net_equity_usd": "1000"},
        {"risk_class": None, "net_equity_usd": "5000"},
    ]
    loss, exposure = rc.derived_colony_caps(agents)
    assert loss == Decimal("0.05")  # mean 6.25 %, capped at the ceiling
    assert exposure == Decimal("0.50")
    assert rc.derived_colony_caps([{"risk_class": "LOW", "net_equity_usd": "1"}]) == (
        Decimal("0.0375"), Decimal("0.25"))
    assert rc.derived_colony_caps([]) == (Decimal("0"), Decimal("0"))
    assert rc.effective_colony_cap(Decimal("0.025"), "0") == Decimal("0.025")
    assert rc.effective_colony_cap(Decimal("0.025"), "0.01") == Decimal("0.01")
    assert rc.effective_colony_cap(Decimal("0.025"), "0.10") == Decimal("0.025")
    assert rc.effective_colony_cap(Decimal("0"), "0.03") == Decimal("0.03")


# Risk Guard ------------------------------------------------------------------

def context(risk_class=None):
    return RiskContext(
        agent_status="active",
        net_equity_usd=Decimal("100"),
        peak_net_equity_usd=Decimal("100"),
        cash_balance_usd=Decimal("100"),
        position_quantity=Decimal("0"),
        market_price_usd=Decimal("100"),
        last_trade_at=None,
        genome={
            "min_confidence": 0.30, "risk_per_trade_pct": 0.05, "max_position_pct": 0.75,
            "stop_loss_pct": 0.02, "take_profit_rr": 2.0, "max_drawdown_pct": 0.20,
            "cooldown_minutes": 30,
        },
        risk_class=risk_class,
    )


def size(risk_class=None):
    result = evaluate_risk(
        action=TradeAction.BUY, confidence=Decimal("0.70"),
        context=context(risk_class), fee_bps=Decimal("0"),
    )
    assert result.approved is True
    return result.approved_notional_usd


def test_the_class_replaces_the_genome_risk():
    assert size(None) == Decimal("75")  # genome: 75 % position
    assert size("LOW") == Decimal("25")
    assert size("NORMAL") == Decimal("50")
    assert size("HIGH") == Decimal("75")


def test_exits_are_never_sized_by_the_class():
    held = RiskContext(**{**context("LOW").__dict__, "position_quantity": Decimal("1")})
    result = evaluate_risk(action=TradeAction.CLOSE, confidence=Decimal("1"), context=held,
                           forced_exit_reason="risk_class_failure_exit")
    assert result.approved is True and result.approved_action == TradeAction.CLOSE


# Colony step -----------------------------------------------------------------

class FakeRepository:
    def __init__(self, states=None):
        self.states = states or {}
        self.events = []
        self.peaks = []
        self.paused = []
        self.verdicts = []
        self.open_positions = []

    async def get_risk_class_state(self, *, agent_id):
        return self.states.get(str(agent_id))

    async def count_closed_trades_since(self, *, agent_id, since):
        return 0

    async def record_risk_class_event(self, **values):
        self.events.append(values)
        return {"id": len(self.events)}

    async def raise_risk_class_peak(self, **values):
        self.peaks.append(values)

    async def get_open_positions(self, agent_id):
        return self.open_positions

    async def refresh_agent_equity(self, *, agent, exchange):
        return None

    async def pause_agent_for_risk_class(self, **values):
        self.paused.append(values)

    async def record_strategy_paper_verdict(self, **values):
        self.verdicts.append(values)
        return {"id": len(self.verdicts), **values}


def run(repository, agents):
    return asyncio.run(colony._process_risk_classes(
        repository=repository, agents=agents, exchange="kraken", settings=None,
    ))


def test_colony_classes_new_agents_and_keeps_existing_ones():
    new_id, kept_id = str(uuid4()), str(uuid4())
    repository = FakeRepository({kept_id: state("NORMAL", peak="1100")})
    agents = [
        {"id": new_id, "lineage": "a", "net_equity_usd": "1000", "strategy_version_id": VERSION},
        {"id": kept_id, "lineage": "b", "net_equity_usd": "1050", "strategy_version_id": VERSION},
        {"id": str(uuid4()), "lineage": "agent1", "net_equity_usd": "900",
         "genome": {"strategy_type": "autonomous_trader_v1"}},
    ]
    survivors, classes = run(repository, agents)
    assert [agent.get("risk_class") for agent in survivors] == ["LOW", "NORMAL", None]
    assert classes == {new_id: "LOW", kept_id: "NORMAL"}
    assert repository.events[0]["reason"] == "initial"
    assert repository.peaks == [{"agent_id": kept_id, "class_event_id": 7,
                                 "net_equity_usd": Decimal("1050")}]


def test_colony_pauses_an_agent_past_its_class_drawdown_and_fails_its_strategy():
    agent_id = str(uuid4())
    repository = FakeRepository({agent_id: state("LOW", peak="1000")})
    survivors, classes = run(repository, [
        {"id": agent_id, "lineage": "x", "net_equity_usd": "849", "strategy_version_id": VERSION},
    ])
    assert survivors == [] and classes == {}
    assert repository.paused[0]["reason"] == "class_max_drawdown_breached"
    assert repository.paused[0]["policy_version"] == rc.RISK_CLASS_POLICY_VERSION
    assert repository.verdicts[0]["strategy_version_id"] == VERSION
    assert repository.verdicts[0]["verdict"] == "failed_in_paper"


def test_flag_defaults_off():
    from app.config import Settings

    assert Settings(_env_file=None).paper_risk_classes_enabled is False
    assert colony._risk_classes_enabled(Settings(_env_file=None)) is False


# PostgreSQL ------------------------------------------------------------------

DATABASE_URL = os.getenv("TEST_DATABASE_URL")


@pytest.mark.skipif(not DATABASE_URL, reason="TEST_DATABASE_URL is not configured")
def test_postgres_events_are_append_only_and_peaks_only_rise():
    import psycopg
    from psycopg.types.json import Jsonb

    from app.services.postgres_repositories import PostgresColonyRepository

    repository = PostgresColonyRepository(database_url=DATABASE_URL)

    async def scenario():
        async with await psycopg.AsyncConnection.connect(DATABASE_URL) as conn:
            async with conn.cursor() as cur:
                await cur.execute(
                    """insert into public.agents (lineage, model_provider, model_name,
                           birth_capital_usd, gross_equity_usd, net_equity_usd,
                           peak_net_equity_usd, status, genome, execution_mode,
                           trading_style, max_holding_minutes)
                       values ('risk-class-test', 'shared-ai', 'intelligence-v1', 1000, 1000,
                               1000, 1000, 'active', %s, 'paper', 'day', 1080)
                       returning id""",
                    (Jsonb({"strategy_type": "weighted_signal_v1"}),),
                )
                (agent_id,) = await cur.fetchone()
            await conn.commit()
        assert await repository.get_risk_class_state(agent_id=agent_id) is None
        event = await repository.record_risk_class_event(
            agent_id=agent_id, risk_class="LOW", previous_class=None, reason="initial",
            policy_version=rc.RISK_CLASS_POLICY_VERSION, strategy_version_id=None,
            baseline_net_equity_usd=Decimal("1000"), evidence={"reason": "no_risk_class_yet"},
        )
        await repository.raise_risk_class_peak(
            agent_id=agent_id, class_event_id=event["id"], net_equity_usd=Decimal("1100"))
        await repository.raise_risk_class_peak(
            agent_id=agent_id, class_event_id=event["id"], net_equity_usd=Decimal("1050"))
        current = await repository.get_risk_class_state(agent_id=agent_id)
        closed = await repository.count_closed_trades_since(
            agent_id=agent_id, since=current["created_at"])
        async with await psycopg.AsyncConnection.connect(DATABASE_URL) as conn:
            async with conn.cursor() as cur:
                for statement in (
                    "update public.agent_risk_class_events set risk_class = 'HIGH' where agent_id = %s",
                    "delete from public.agent_risk_class_events where agent_id = %s",
                    "update public.agent_risk_class_peaks set peak_net_equity_usd = 1 where agent_id = %s",
                    "delete from public.agent_risk_class_peaks where agent_id = %s",
                ):
                    with pytest.raises(psycopg.errors.RaiseException):
                        await cur.execute(statement, (agent_id,))
                    await conn.rollback()
        async with await psycopg.AsyncConnection.connect(DATABASE_URL) as conn:
            async with conn.cursor() as cur:
                await cur.execute(
                    """insert into public.strategy_versions (lineage, version, strategy_type, config_snapshot)
                       values (%s, 'v1', 'research_rule_spec_v1', %s) returning id""",
                    (f"risk-class-test-{uuid4().hex[:8]}", Jsonb({"strategy_type": "research_rule_spec_v1"})),
                )
                (version_id,) = await cur.fetchone()
            await conn.commit()
        verdict = await repository.record_strategy_paper_verdict(
            strategy_version_id=version_id, agent_id=agent_id, verdict="failed_in_paper",
            policy_version=rc.RISK_CLASS_POLICY_VERSION, evidence={"drawdown_pct": "0.15"})
        await repository.pause_agent_for_risk_class(
            agent_id=agent_id, reason="class_max_drawdown_breached", evidence={"drawdown_pct": "0.15"},
            policy_version=rc.RISK_CLASS_POLICY_VERSION, transitioned_at=NOW)
        paused = await repository._fetchone(
            "select status, retired_at, lifecycle_state from public.agents where id = %s", (agent_id,))
        decision = await repository._fetchone(
            "select to_state, transition_applied, decision, policy_version"
            " from public.lifecycle_decisions where agent_id = %s", (agent_id,))
        with pytest.raises(Exception):
            await repository.pause_agent_for_risk_class(
                agent_id=agent_id, reason="again", evidence={},
                policy_version=rc.RISK_CLASS_POLICY_VERSION, transitioned_at=NOW)
        async with await psycopg.AsyncConnection.connect(DATABASE_URL) as conn:
            async with conn.cursor() as cur:
                for statement in (
                    "update public.strategy_paper_verdicts set verdict = 'failed_in_paper' where id = %s",
                    "delete from public.strategy_paper_verdicts where id = %s",
                ):
                    with pytest.raises(psycopg.errors.RaiseException):
                        await cur.execute(statement, (verdict["id"],))
                    await conn.rollback()
        return current, closed, paused, decision, verdict

    current, closed, paused, decision, verdict = asyncio.run(scenario())
    assert current["risk_class"] == "LOW"
    assert current["peak_net_equity_usd"] == Decimal("1100")
    assert closed == 0
    assert paused["status"] == "paused" and paused["retired_at"] is None
    assert paused["lifecycle_state"] is None  # legacy lifecycle agent: untouched
    assert decision == {"to_state": None, "transition_applied": False, "decision": "pause",
                        "policy_version": rc.RISK_CLASS_POLICY_VERSION}
    assert verdict["verdict"] == "failed_in_paper" and verdict["candidate_id"] is None


def test_a_failed_strategy_is_never_assignable_again():
    from app.services.operator_strategy import assignment_refusals

    base = dict(
        agent={"id": str(uuid4()), "status": "active", "execution_mode": "paper",
               "execution_role": "evolution", "agent_number": 7},
        candidate={"status": "validated", "strategy_type": "research_rule_spec_v1"},
        genome={"strategy_type": "research_rule_spec_v1", "rule_spec": {"direction": "long"}},
        open_positions=0, agent1_id=None, market_type="SPOT",
    )
    clean = assignment_refusals(**base)
    assert "strategy_failed_in_paper" not in clean
    assert "strategy_failed_in_paper" in assignment_refusals(**base, paper_verdict="failed_in_paper")
