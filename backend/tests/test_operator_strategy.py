"""Operator strategy assignment (migration 114): give a PAPER agent a
validated research strategy without the Champion path, and take it back."""

import asyncio
import importlib.util
import os
import sys
from argparse import Namespace
from pathlib import Path
from types import SimpleNamespace
from uuid import uuid4

import pytest

from app.services import operator_strategy
from app.services.operator_strategy import (
    OPERATOR_ROLE,
    assignment_refusals,
    attach_operator_assignments,
    operator_paper_authorized,
)
from app.services.strategy_lab_spec import compile_genome, normalize_proposal
from tests.strategy_lab_fakes import UNIVERSE, raw_proposal

ROOT = Path(__file__).resolve().parents[1]
DATABASE_URL = os.getenv("TEST_DATABASE_URL")
pg = pytest.mark.skipif(not DATABASE_URL, reason="TEST_DATABASE_URL is not configured")

sys.path.insert(0, str(ROOT / "scripts"))
_SPEC = importlib.util.spec_from_file_location("assign_agent_strategy", ROOT / "scripts/assign_agent_strategy.py")
script = importlib.util.module_from_spec(_SPEC)
_SPEC.loader.exec_module(script)


def lab_genome(**risk):
    base = {"stop": {"type": "atr", "atr_multiple": 2}, "take_profit_rr": 2, "max_hold_hours": 48,
            "trailing_stop": {"atr_multiple": 3, "activation_r": 1}}
    base.update(risk)
    spec = normalize_proposal(raw_proposal(timeframes=[240], risk=base),
                              universe={"BTC/USD": [240], "ETH/USD": [240]}, evidence_refs={"R1"})["spec"]
    return compile_genome(spec, timeframe=240, lineage="strategy-lab-test")


def agent(**changes):
    row = {"id": uuid4(), "agent_number": 4, "status": "active", "execution_mode": "paper",
           "execution_role": "evolution", "strategy_version_id": None, "genome": {"lineage": "macro-swing"},
           "trading_style": "swing", "max_holding_minutes": 4320}
    row.update(changes)
    return row


def candidate(**changes):
    row = {"id": uuid4(), "strategy_number": 75, "status": "challenger",
           "strategy_type": "research_rule_spec_v1", "lineage": "trend-following-1d", "genome": lab_genome()}
    row.update(changes)
    return row


# --- authority ----------------------------------------------------------------------

def test_paper_runs_an_assigned_strategy_only_with_the_flag_and_the_matching_version():
    version = uuid4()
    row = agent(execution_role=OPERATOR_ROLE, strategy_version_id=version)
    attach_operator_assignments([row], {str(row["id"]): version})
    assert operator_paper_authorized(row, enabled=True) is True
    assert operator_paper_authorized(row, enabled=False) is False
    assert operator_paper_authorized({**row, "strategy_version_id": uuid4()}, enabled=True) is False
    assert operator_paper_authorized({**row, "execution_role": "evolution"}, enabled=True) is False
    assert operator_paper_authorized({**row, "status": "paused"}, enabled=True) is False
    attach_operator_assignments([row], {})
    assert operator_paper_authorized(row, enabled=True) is False


def test_the_colony_reads_no_assignment_when_off_or_unreadable(monkeypatch):
    from app.workers import colony

    off = SimpleNamespace(paper_operator_strategy_execution_enabled=False, database_backend="postgres",
                          database_url="postgresql://x")
    assert asyncio.run(colony._operator_assignments(off)) == {}

    class Broken:
        def __init__(self, **_):
            pass

        async def active_assignments(self):
            raise RuntimeError("relation operator_strategy_assignments does not exist")

    monkeypatch.setattr(colony, "PostgresOperatorStrategyRepository", Broken)
    on = SimpleNamespace(paper_operator_strategy_execution_enabled=True, database_backend="postgres",
                         database_url="postgresql://x")
    assert asyncio.run(colony._operator_assignments(on)) == {}


def test_feature_history_accepts_an_authorized_operator_agent_only(monkeypatch):
    from app.services import paper_feature_history

    version = uuid4()
    row = agent(execution_role=OPERATOR_ROLE, strategy_version_id=version,
                operator_assignment_strategy_version_id=version)
    monkeypatch.setattr("app.config.get_settings",
                        lambda: SimpleNamespace(paper_operator_strategy_execution_enabled=True))
    assert paper_feature_history._authority_failure_reason(row) is None
    monkeypatch.setattr("app.config.get_settings",
                        lambda: SimpleNamespace(paper_operator_strategy_execution_enabled=False))
    assert paper_feature_history._authority_failure_reason(row) == "paper_feature_history_unavailable"
    # A Champion keeps its own unchanged check.
    assert paper_feature_history._authority_failure_reason(agent(execution_role="champion")) \
        == "strategy_version_mismatch"


# --- refusals ------------------------------------------------------------------------

def refusals(**changes):
    values = {"agent": agent(), "candidate": candidate(), "genome": lab_genome(), "open_positions": 0,
              "agent1_id": None, "market_type": "SPOT"}
    values.update(changes)
    return assignment_refusals(**values)


def test_a_validated_paper_ready_strategy_on_a_flat_agent_is_allowed():
    assert refusals() == []


@pytest.mark.parametrize("changes, reason", [
    ({"agent": agent(agent_number=1)}, "agent1_is_reserved_for_the_autonomous_trader"),
    ({"agent": agent(execution_role="champion")}, "agent_is_the_champion"),
    ({"agent": agent(status="paused")}, "agent_not_active_paper"),
    ({"open_positions": 2}, "agent_has_open_positions:2"),
    ({"candidate": candidate(status="rejected")}, "strategy_not_validated:rejected"),
    ({"candidate": candidate(strategy_type="weighted_signal_v1")}, "only_research_rule_spec_v1"),
    ({"market_type": "FUTURES"}, "market_not_supported_yet:FUTURES"),
    ({"agent": None}, "agent_not_found"),
    ({"candidate": None}, "strategy_not_found"),
])
def test_refusals(changes, reason):
    assert reason in refusals(**changes)


def test_a_strategy_paper_cannot_run_as_validated_is_refused():
    reasons = refusals(genome=lab_genome(breakeven={"trigger_r": 1, "offset_r": 0}))
    assert any(r.startswith("paper_cannot_run:research_exit_policy_not_paper_supported") for r in reasons)
    short = lab_genome()
    short["rule_spec"]["direction"] = "short"
    assert "direction_not_supported_yet:short" in refusals(genome=short)
    assert "agent1_is_reserved_for_the_autonomous_trader" in refusals(
        agent=agent(agent_number=7, id="ABC"), agent1_id="abc")


# --- script ----------------------------------------------------------------------------

class Repo:
    def __init__(self, plan):
        self._plan = plan
        self.assigned = []
        self.reverted = []

    async def plan(self, *, agent_number, strategy_number):
        return self._plan

    async def assign(self, **kwargs):
        self.assigned.append(kwargs)
        return {"id": 1, "status": "active"}

    async def revert(self, **kwargs):
        self.reverted.append(kwargs)
        return {"id": 1, "status": "reverted"}


def args(command="assign", **values):
    base = dict(command=command, agent_number=4, strategy_number=75, operator="andre",
                motivation="Ellen gets trend-following v3", operator_approved=False)
    base.update(values)
    return Namespace(**base)


def plan(**changes):
    value = {"agent": agent(), "open_positions": 0, "active_assignment": None, "candidate": candidate(),
             "strategy_version": {"id": uuid4(), "config_snapshot": lab_genome(), "market_type": "SPOT"}}
    value.update(changes)
    return value


def test_the_script_is_a_dry_run_without_the_operators_approval():
    repo = Repo(plan())
    report = asyncio.run(script.run(args(), repository=repo))
    assert report["refusals"] == [] and report["written"] is False and repo.assigned == []
    assert report["new_plan"]["kind"] == "rule_spec"


def test_the_script_assigns_with_approval_and_the_strategys_hold_limit():
    repo = Repo(plan())
    report = asyncio.run(script.run(args(operator_approved=True), repository=repo))
    assert report["written"] is True
    [call] = repo.assigned
    assert call["operator"] == "andre" and call["max_holding_minutes"] == 48 * 60


def test_the_script_refuses_without_writing():
    repo = Repo(plan(open_positions=1))
    report = asyncio.run(script.run(args(operator_approved=True, motivation="kort"), repository=repo))
    assert report["written"] is False and repo.assigned == []
    assert "agent_has_open_positions:1" in report["refusals"]
    assert "motivation_must_be_at_least_10_characters" in report["refusals"]
    again = asyncio.run(script.run(args(operator_approved=True),
                                   repository=Repo(plan(active_assignment={"id": 9}))))
    assert "agent_already_has_an_active_assignment:revert_first" in again["refusals"]


def test_revert_needs_an_active_assignment_and_a_flat_agent():
    repo = Repo(plan(active_assignment={"id": 9}))
    report = asyncio.run(script.run(args("revert", operator_approved=True), repository=repo))
    assert report["written"] is True and repo.reverted
    none = asyncio.run(script.run(args("revert", operator_approved=True), repository=Repo(plan())))
    assert none["refusals"] == ["no_active_assignment"] and none["written"] is False


# --- migration -------------------------------------------------------------------------

def test_migration_114_is_registered_and_widens_the_roles():
    manifest = (ROOT / "postgres/migrations/manifest.txt").read_text().split()
    assert manifest[manifest.index("114_operator_strategy_assignments.sql") - 1].startswith("113_")
    sql = (ROOT / "postgres/migrations/114_operator_strategy_assignments.sql").read_text().lower()
    assert "check (execution_role in ('evolution', 'champion', 'operator'))" in sql
    assert "check (parent_execution_role in ('evolution', 'champion', 'operator'))" in sql
    assert "where status = 'active'" in sql
    for forbidden in ("risk_guard", "live", "agent_trading_permissions", "champion_history"):
        assert forbidden not in sql.split("begin;", 1)[1], forbidden


# --- PostgreSQL ------------------------------------------------------------------------

@pg
def test_postgres_assign_and_revert_round_trip():
    from psycopg import AsyncConnection
    from psycopg.types.json import Jsonb

    from app.services.operator_strategy import OperatorStrategyError, PostgresOperatorStrategyRepository

    genome = lab_genome()
    seed = {"lineage": "macro-swing", "entry_threshold": 0.35}

    async def scenario():
        async with await AsyncConnection.connect(DATABASE_URL, autocommit=True) as conn:
            async with conn.cursor() as cur:
                await cur.execute(
                    """
                    insert into public.agents (lineage, model_provider, model_name, birth_capital_usd,
                        gross_equity_usd, net_equity_usd, peak_net_equity_usd, status, genome,
                        execution_mode, trading_style, max_holding_minutes)
                    values ('macro-swing', 'shared-ai', 'intelligence-v1', 100, 100, 100, 100, 'active',
                            %s, 'paper', 'swing', 4320)
                    returning id, agent_number
                    """,
                    (Jsonb(seed),),
                )
                agent_id, agent_number = await cur.fetchone()
                candidate_id = uuid4()
                await cur.execute(
                    """
                    insert into public.strategy_candidates (id, origin_type, title, strategy_type, lineage,
                        hypothesis, genome, evidence, status)
                    values (%s, 'manual', 'operator test', 'research_rule_spec_v1', 'operator-test-lineage',
                            '{}'::jsonb, %s, '{}'::jsonb, 'validated')
                    returning strategy_number
                    """,
                    (candidate_id, Jsonb(genome)),
                )
                (strategy_number,) = await cur.fetchone()
        repo = PostgresOperatorStrategyRepository(database_url=DATABASE_URL)
        before = await repo.plan(agent_number=agent_number, strategy_number=strategy_number)
        assert before["strategy_version"] is None and before["open_positions"] == 0
        assignment = await repo.assign(
            agent_id=agent_id, candidate=before["candidate"], strategy_version=None,
            operator="andre", motivation="round trip test", max_holding_minutes=2880,
        )
        after = await repo.plan(agent_number=agent_number, strategy_number=strategy_number)
        assert after["agent"]["execution_role"] == "operator"
        assert after["agent"]["genome"]["rule_spec"] == genome["rule_spec"]
        assert after["agent"]["max_holding_minutes"] == 2880
        assert str(after["agent"]["strategy_version_id"]) == str(assignment["strategy_version_id"])
        assert (await repo.active_assignments())[str(agent_id)] == assignment["strategy_version_id"]
        with pytest.raises(OperatorStrategyError):
            await repo.assign(agent_id=agent_id, candidate=after["candidate"],
                              strategy_version=after["strategy_version"], operator="andre",
                              motivation="second assignment", max_holding_minutes=None)
        reverted = await repo.revert(agent_id=agent_id, operator="andre")
        assert reverted["status"] == "reverted" and reverted["reverted_at"] is not None
        restored = await repo.plan(agent_number=agent_number, strategy_number=None)
        assert restored["agent"]["genome"] == seed and restored["agent"]["execution_role"] == "evolution"
        assert restored["agent"]["strategy_version_id"] is None
        assert str(agent_id) not in await repo.active_assignments()

    asyncio.run(scenario())


def test_agent1_only_with_the_owners_flag_and_never_with_the_autonomous_trader_on():
    selma = agent(agent_number=1)
    assert "agent1_is_reserved_for_the_autonomous_trader" in refusals(agent=selma)
    assert refusals(agent=selma, include_agent1=True) == []
    assert refusals(agent=selma, include_agent1=True, agent1_trader_enabled=True) == [
        "agent1_autonomous_trader_is_enabled"]
    # The flag changes nothing for any other agent.
    assert refusals(include_agent1=True) == []


def test_the_script_passes_the_agent1_flag(monkeypatch):
    repo = Repo(plan(agent=agent(agent_number=1)))
    refused = asyncio.run(script.run(args(operator_approved=True), repository=repo))
    assert "agent1_is_reserved_for_the_autonomous_trader" in refused["refusals"] and not repo.assigned
    allowed = asyncio.run(script.run(args(operator_approved=True, include_agent1=True), repository=repo))
    assert allowed["written"] is True and len(repo.assigned) == 1
