"""Autonomous replacement (migration 119, owner decision 2026-10-27): an
agent the risk classes paused gets the next validated strategy, the
failed one's assignment is closed, and with no strategy it waits."""

import asyncio
import os
from datetime import datetime, timedelta, timezone
from pathlib import Path
from types import SimpleNamespace
from uuid import uuid4

import pytest
from psycopg.types.json import Jsonb

from app.config import Settings
from app.services import autonomous_replacement as ar
from app.services.operator_strategy import OperatorStrategyError
from tests.test_operator_strategy import lab_genome

ROOT = Path(__file__).resolve().parents[1]
DATABASE_URL = os.getenv("TEST_DATABASE_URL")
pg = pytest.mark.skipif(not DATABASE_URL, reason="TEST_DATABASE_URL is not configured")
NOW = datetime(2026, 10, 27, 20, 0, tzinfo=timezone.utc)


def paused_agent(**changes):
    row = {"id": uuid4(), "agent_number": 4, "status": "paused", "execution_mode": "paper",
           "execution_role": "operator", "strategy_version_id": uuid4(), "genome": {"lineage": "x"},
           "trading_style": "swing", "max_holding_minutes": 4320, "open_positions": 0}
    row.update(changes)
    return row


def pool_row(**changes):
    row = {"id": uuid4(), "strategy_number": 75, "status": "validated", "strategy_type": "research_rule_spec_v1",
           "lineage": "pool", "genome": lab_genome(), "updated_at": NOW, "strategy_version_id": None,
           "market_type": None, "config_snapshot": None, "challenger_id": None, "shadow_completed": False,
           "promotion_decision": None, "paper_verdict": None}
    row.update(changes)
    return row


# --- ranking and choice -----------------------------------------------------------------

def test_evidence_tiers_and_ranking():
    validated_old = pool_row(updated_at=NOW - timedelta(days=3))
    validated_new = pool_row()
    challenger = pool_row(status="challenger", challenger_id=uuid4(), updated_at=NOW - timedelta(days=9))
    shadowed = pool_row(status="challenger", challenger_id=uuid4(), shadow_completed=True,
                        updated_at=NOW - timedelta(days=30))
    promoted = pool_row(status="promoted", challenger_id=uuid4(), shadow_completed=True,
                        promotion_decision="PROMOTED", updated_at=NOW - timedelta(days=60))
    failed = pool_row(status="promoted", promotion_decision="PROMOTED", paper_verdict="failed_in_paper")
    rejected = pool_row(status="rejected")
    ranked = ar.rank_candidates([validated_old, validated_new, challenger, shadowed, promoted, failed, rejected])
    assert [r["id"] for r in ranked] == [promoted["id"], shadowed["id"], challenger["id"],
                                         validated_new["id"], validated_old["id"]]
    assert [r["evidence_tier"] for r in ranked][:2] == ["promoted", "shadow_completed"]
    assert ar.evidence_tier(failed) is None and ar.evidence_tier(rejected) is None


def test_a_strategy_an_active_agent_trades_is_never_given_twice():
    used_version = uuid4()
    in_use = pool_row(strategy_version_id=used_version, config_snapshot=lab_genome())
    free = pool_row()
    ranked = ar.rank_candidates([in_use, free], in_use={str(used_version)})
    assert [r["id"] for r in ranked] == [free["id"]]
    assert ar.rank_candidates([free], in_use={str(free["id"])}) == []


def test_choice_passes_the_unchanged_assignment_refusals():
    short = pool_row(genome={**lab_genome(), "rule_spec": {**lab_genome()["rule_spec"], "direction": "short"}})
    futures = pool_row(market_type="FUTURES", strategy_version_id=uuid4(), config_snapshot=lab_genome(),
                       status="challenger", challenger_id=uuid4())
    good = pool_row(updated_at=NOW - timedelta(days=5))
    choice = ar.choose_replacement(agent=paused_agent(), candidates=[short, futures, good])
    assert choice["candidate"]["id"] == good["id"]
    assert {s["candidate_id"] for s in choice["skipped"]} == {str(short["id"]), str(futures["id"])}
    assert any("direction_not_supported_yet:short" in s["refusals"] for s in choice["skipped"])
    assert any("market_not_supported_yet:FUTURES" in s["refusals"] for s in choice["skipped"])


def test_no_strategy_means_waiting_and_agent_refusals_stop_the_search():
    assert ar.choose_replacement(agent=paused_agent(), candidates=[])["reason"] == ar.NO_STRATEGY
    champion = ar.choose_replacement(agent=paused_agent(execution_role="champion"), candidates=[pool_row()])
    assert champion["candidate"] is None and champion["reason"] == "agent_is_the_champion"
    agent1 = ar.choose_replacement(agent=paused_agent(agent_number=1), candidates=[pool_row()])
    assert agent1["candidate"] is None and agent1["reason"].startswith("agent1_")
    positions = ar.choose_replacement(agent=paused_agent(), candidates=[pool_row()], open_positions=2)
    assert positions["reason"] == "agent_has_open_positions:2"
    active = ar.choose_replacement(agent=paused_agent(status="active"), candidates=[pool_row()])
    assert active["candidate"] is not None, "allow_paused also allows an active agent"


# --- the colony pass ---------------------------------------------------------------------

class FakeRepository:
    def __init__(self, paused, pool, in_use=()):
        self.paused, self.pool, self.in_use = paused, pool, set(in_use)
        self.waiting, self.replaced = [], []
        self.fail_with = None

    async def paused_for_risk_class(self):
        return self.paused

    async def candidate_pool(self):
        return self.pool

    async def in_use_strategies(self):
        return self.in_use

    async def note_waiting(self, **kw):
        self.waiting.append(kw)
        return kw

    async def replace(self, **kw):
        if self.fail_with:
            raise OperatorStrategyError(self.fail_with)
        self.replaced.append(kw)
        return {"id": len(self.replaced), "strategy_version_id": uuid4()}


def settings(**values):
    base = dict(paper_autonomous_replacement_enabled=True, database_backend="postgres",
                database_url="postgresql://x", agent1_autonomous_trader_agent_id=None,
                agent1_autonomous_trader_enabled=False)
    base.update(values)
    return SimpleNamespace(**base)


def test_the_pass_replaces_each_paused_agent_once_and_never_shares_a_strategy():
    a, b = paused_agent(agent_number=4), paused_agent(agent_number=3)
    only = pool_row()
    repo = FakeRepository([a, b], [only])
    out = asyncio.run(ar.run_autonomous_replacements(settings(), repository=repo, now=NOW))
    assert [o["status"] for o in out] == ["replaced", "waiting"]
    assert out[0]["candidate_id"] == str(only["id"]) and out[0]["evidence_tier"] == "validated"
    assert out[1]["reason"] == ar.NO_STRATEGY
    assert repo.replaced[0]["max_holding_minutes"] == 48 * 60
    assert repo.waiting[0]["agent_id"] == b["id"]
    assert repo.waiting[0]["failed_strategy_version_id"] == b["strategy_version_id"]


def test_a_refused_write_leaves_the_agent_waiting_with_the_reason():
    repo = FakeRepository([paused_agent()], [pool_row()])
    repo.fail_with = "agent_has_open_positions"
    out = asyncio.run(ar.run_autonomous_replacements(settings(), repository=repo, now=NOW))
    assert out == [{"agent_id": out[0]["agent_id"], "status": "waiting", "reason": "agent_has_open_positions"}]
    assert repo.waiting[0]["reason"] == "agent_has_open_positions"


def test_off_or_not_postgres_does_nothing():
    assert asyncio.run(ar.run_autonomous_replacements(settings(paper_autonomous_replacement_enabled=False))) == []
    assert asyncio.run(ar.run_autonomous_replacements(settings(database_backend="supabase"))) == []
    assert Settings().paper_autonomous_replacement_enabled is False


def test_migration_119_is_registered_and_additive():
    manifest = (ROOT / "postgres/migrations/manifest.txt").read_text().split()
    assert manifest[manifest.index("119_autonomous_replacement.sql") - 1] == "118_strategy_paper_verdicts.sql"
    sql = (ROOT / "postgres/migrations/119_autonomous_replacement.sql").read_text().lower()
    assert "check (status in ('active', 'reverted', 'replaced'))" in sql
    assert "where status = 'waiting'" in sql
    body = sql.split("begin;", 1)[1]
    for forbidden in ("risk_guard", "live", "agent_trading_permissions", "champion_history", "drop table",
                      "agent_risk_class_events", "strategy_paper_verdicts"):
        assert forbidden not in body, forbidden


# --- PostgreSQL -------------------------------------------------------------------------

async def _agent(cur, *, status="paused", genome=None, version_id=None, role="operator"):
    await cur.execute(
        """
        insert into public.agents (lineage, model_provider, model_name, birth_capital_usd, gross_equity_usd,
            net_equity_usd, peak_net_equity_usd, status, genome, execution_mode, execution_role,
            strategy_version_id, trading_style, max_holding_minutes, lifecycle_state,
            lifecycle_policy_version)
        values ('replacement-test', 'shared-ai', 'intelligence-v1', 100, 90, 90, 100, %s, %s, 'paper', %s,
                %s, 'swing', 4320, 'ACTIVE', 'agent-lifecycle-v1')
        returning id, agent_number
        """,
        (status, Jsonb(genome or {"lineage": "replacement-test"}), role, version_id),
    )
    return await cur.fetchone()


async def _candidate(cur, *, status="validated", genome=None, lineage=None):
    from psycopg.types.json import Jsonb

    candidate_id = uuid4()
    await cur.execute(
        """
        insert into public.strategy_candidates (id, origin_type, title, strategy_type, lineage, hypothesis,
            genome, evidence, status)
        values (%s, 'manual', 'replacement test', 'research_rule_spec_v1', %s, '{}'::jsonb, %s, '{}'::jsonb, %s)
        """,
        (candidate_id, lineage or f"replacement-{candidate_id.hex[:8]}", Jsonb(genome or lab_genome()), status),
    )
    return candidate_id


async def _version(cur, candidate_id, genome):
    from psycopg.types.json import Jsonb

    await cur.execute(
        """
        insert into public.strategy_versions (lineage, version, strategy_type, source_candidate_id, config_snapshot)
        values (%s, %s, 'research_rule_spec_v1', %s, %s) returning id
        """,
        (f"replacement-{uuid4().hex[:8]}", f"candidate-{candidate_id}", candidate_id, Jsonb(genome)),
    )
    return (await cur.fetchone())[0]


async def _pause(cur, agent_id, *, policy="risk-class-policy-v2"):
    # Before the scenario's fixed clock (NOW), so the replacement's resume
    # row (written at NOW + minutes) is the newest decision whatever the
    # wall-clock time of the test run.
    await cur.execute(
        """
        insert into public.lifecycle_decisions (agent_id, from_state, to_state, transition_applied, decision,
            reason, policy_version, metrics_snapshot, evidence_quality, created_at)
        values (%s, 'ACTIVE', null, false, 'pause', 'class_max_drawdown_breached', %s, '{}'::jsonb,
                'NOT_APPLICABLE', %s)
        """,
        (agent_id, policy, NOW - timedelta(hours=1)),
    )


@pg
def test_postgres_a_paused_agent_gets_the_next_strategy_and_waits_without_one():
    from psycopg import AsyncConnection
    from psycopg.types.json import Jsonb

    failed_genome = lab_genome(take_profit_rr=3)
    next_genome = lab_genome()

    async def scenario():
        async with await AsyncConnection.connect(DATABASE_URL, autocommit=True) as conn:
            async with conn.cursor() as cur:
                # agent_number is trigger-assigned: on a fresh database the
                # scenario's agent would be #1, which the unchanged refusals
                # reserve for the autonomous trader. Take #1 first.
                await _agent(cur, status="active", role="evolution")
                failed_candidate = await _candidate(cur, genome=failed_genome)
                failed_version = await _version(cur, failed_candidate, failed_genome)
                agent_id, agent_number = await _agent(cur, genome=failed_genome, version_id=failed_version)
                await cur.execute(
                    """
                    insert into public.operator_strategy_assignments (agent_id, strategy_version_id, candidate_id,
                        operator, motivation, previous_genome, previous_execution_role)
                    values (%s, %s, %s, 'andre', 'the failed one', '{}'::jsonb, 'evolution') returning id
                    """,
                    (agent_id, failed_version, failed_candidate),
                )
                (old_assignment_id,) = await cur.fetchone()
                await cur.execute(
                    """
                    insert into public.strategy_paper_verdicts (strategy_version_id, candidate_id, agent_id, verdict,
                        policy_version, evidence)
                    values (%s, %s, %s, 'failed_in_paper', 'risk-class-policy-v2', '{}'::jsonb)
                    """,
                    (failed_version, failed_candidate, agent_id),
                )
                await _pause(cur, agent_id)
                # Paused by something else (an operator pause, an older policy): never touched.
                other_id, _ = await _agent(cur)
                await _pause(cur, other_id, policy="operator-pause-v1")
                # A retired agent is terminal.
                retired_id, _ = await _agent(cur)
                await cur.execute(
                    "update public.agents set lifecycle_state = 'RETIRED', retired_at = now() where id = %s",
                    (retired_id,),
                )
                await _pause(cur, retired_id)

        repo = ar.PostgresAutonomousReplacementRepository(database_url=DATABASE_URL)
        paused = await repo.paused_for_risk_class()
        assert [p["id"] for p in paused if p["id"] in (agent_id, other_id, retired_id)] == [agent_id]
        pool = await repo.candidate_pool()
        assert next((c for c in pool if c["id"] == failed_candidate), None)["paper_verdict"] == "failed_in_paper"

        # Other tests leave their own paused agents in the shared database:
        # this scenario only looks at its agent (the real pass takes all).
        async def mine():
            return [p for p in await repo.paused_for_risk_class() if p["id"] == agent_id]

        my_candidates = {failed_candidate}

        async def my_pool():
            return [c for c in await repo.candidate_pool() if c["id"] in my_candidates]

        only_mine = SimpleNamespace(
            paused_for_risk_class=mine, in_use_strategies=repo.in_use_strategies,
            note_waiting=repo.note_waiting, replace=repo.replace, candidate_pool=my_pool,
        )
        # Nothing but the failed strategy: waiting, counted per cycle.
        with_pool_empty = SimpleNamespace(
            paused_for_risk_class=mine, in_use_strategies=repo.in_use_strategies,
            note_waiting=repo.note_waiting, replace=repo.replace,
            candidate_pool=lambda: _only(pool, failed_candidate),
        )
        first = await ar.run_autonomous_replacements(settings(), repository=with_pool_empty, now=NOW)
        second = await ar.run_autonomous_replacements(settings(), repository=with_pool_empty,
                                                      now=NOW + timedelta(minutes=1))
        assert [o["status"] for o in first if o["agent_id"] == str(agent_id)] == ["waiting"]
        assert [o["status"] for o in second if o["agent_id"] == str(agent_id)] == ["waiting"]
        async with await AsyncConnection.connect(DATABASE_URL, autocommit=True) as conn:
            async with conn.cursor() as cur:
                await cur.execute(
                    "select status, checks, last_reason, failed_strategy_version_id"
                    " from public.agent_strategy_replacements where agent_id = %s",
                    (agent_id,),
                )
                rows = await cur.fetchall()
                assert rows == [("waiting", 2, ar.NO_STRATEGY, failed_version)]
                await cur.execute("select status from public.agents where id = %s", (agent_id,))
                assert (await cur.fetchone())[0] == "paused"
                # Now a validated strategy appears.
                next_candidate = await _candidate(cur, genome=next_genome)
        my_candidates.add(next_candidate)

        out = await ar.run_autonomous_replacements(settings(), repository=only_mine, now=NOW + timedelta(minutes=2))
        mine = [o for o in out if o["agent_id"] == str(agent_id)]
        assert mine and mine[0]["status"] == "replaced" and mine[0]["candidate_id"] == str(next_candidate)
        async with await AsyncConnection.connect(DATABASE_URL, autocommit=True) as conn:
            async with conn.cursor() as cur:
                await cur.execute(
                    "select status, execution_role, strategy_version_id, genome, max_holding_minutes"
                    " from public.agents where id = %s", (agent_id,),
                )
                status, role, version_id, genome, hold = await cur.fetchone()
                assert status == "active" and role == "operator" and hold == 48 * 60
                assert genome["rule_spec"] == next_genome["rule_spec"]
                assert str(version_id) == mine[0]["strategy_version_id"] and version_id != failed_version
                await cur.execute(
                    "select id, status, reverted_by, operator, provenance from public.operator_strategy_assignments"
                    " where agent_id = %s order by id", (agent_id,),
                )
                rows = await cur.fetchall()
                assert rows[0][0] == old_assignment_id
                assert rows[0][1] == "replaced" and rows[0][2] == ar.SYSTEM_ACTOR
                assert rows[1][1] == "active" and rows[1][3] == ar.SYSTEM_ACTOR
                assert rows[1][4]["system_decision"]["failed_strategy_version_id"] == str(failed_version)
                assert rows[1][4]["system_decision"]["evidence_tier"] == "validated"
                assert rows[1][0] == mine[0]["assignment_id"]
                await cur.execute(
                    "select status, assignment_id, replacement_candidate_id from public.agent_strategy_replacements"
                    " where agent_id = %s", (agent_id,),
                )
                assert await cur.fetchall() == [("replaced", rows[1][0], next_candidate)]
                await cur.execute(
                    "select decision, transition_applied, to_state from public.lifecycle_decisions"
                    " where agent_id = %s order by created_at desc limit 1", (agent_id,),
                )
                assert await cur.fetchone() == ("resume", False, None)
                await cur.execute(
                    "select strategy_version_id from public.strategy_paper_verdicts where agent_id = %s",
                    (agent_id,),
                )
                assert [r[0] for r in await cur.fetchall()] == [failed_version], "no verdict on the new strategy"
        # Resumed: not paused for the risk class any more, and its new strategy is in use.
        assert agent_id not in [p["id"] for p in await repo.paused_for_risk_class()]
        assert str(version_id) in await repo.in_use_strategies()
        # The same agent cannot be replaced twice: replace() needs a paused agent.
        with pytest.raises(OperatorStrategyError):
            await repo.replace(agent_id=agent_id, candidate=next(c for c in pool if c["id"] == failed_candidate),
                              max_holding_minutes=None, evidence={}, now=NOW)

    def _only(rows, candidate_id):
        async def go():
            return [r for r in rows if r["id"] == candidate_id]
        return go()

    asyncio.run(scenario())
