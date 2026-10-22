"""Agent #1 generations, activation, rollback and memory on PostgreSQL."""

import asyncio
import os
from datetime import datetime, timedelta, timezone
from uuid import uuid4

import pytest
from psycopg import AsyncConnection

from app.services.agent_strategy import SEED_AGENT_GENOMES
from app.services.autonomous_trader import (
    bootstrap_genome_from_seed,
    build_children,
    hypothesis_fingerprint,
)
from app.services.autonomous_trader_repository import (
    AutonomousTraderActivationRefused,
    PostgresAutonomousTraderRepository,
)
from pathlib import Path

DATABASE_URL = os.getenv("TEST_DATABASE_URL")
ROOT = Path(__file__).resolve().parents[1]
pg = pytest.mark.skipif(not DATABASE_URL, reason="TEST_DATABASE_URL is not configured")


def test_migration_is_registered_and_append_only():
    manifest = (ROOT / "postgres/migrations/manifest.txt").read_text()
    assert "105_agent1_autonomous_trader.sql" in manifest.splitlines()
    sql = (ROOT / "postgres/migrations/105_agent1_autonomous_trader.sql").read_text().lower()
    for table in ("genome_versions", "genome_events", "memory"):
        assert f"before update or delete on public.autonomous_trader_{table}" in sql
    for forbidden in ("update public.agents", "paper_accounts", "risk_policy_version text not null default"):
        assert forbidden not in sql


def seed_genome():
    return next(g for g in SEED_AGENT_GENOMES if g["lineage"] == "conservative-day")


async def _agent(cur) -> str:
    await cur.execute(
        """
        insert into public.agents (
            lineage, model_provider, model_name, birth_capital_usd,
            gross_equity_usd, net_equity_usd, peak_net_equity_usd, status,
            genome, execution_mode, trading_style, max_holding_minutes
        ) values ('conservative-day', 'shared-ai', 'intelligence-v1',
                  1000, 1000, 1000, 1000, 'active', '{}'::jsonb, 'paper',
                  'day', 1080)
        returning id
        """
    )
    return str((await cur.fetchone())[0])


@pg
def test_generations_activation_rollback_and_memory():
    async def scenario():
        async with await AsyncConnection.connect(DATABASE_URL, autocommit=True) as conn:
            async with conn.cursor() as cur:
                agent_id = await _agent(cur)
                other_id = await _agent(cur)
        repo = PostgresAutonomousTraderRepository(database_url=DATABASE_URL)
        g0 = bootstrap_genome_from_seed(seed_genome())

        first = await repo.ensure_bootstrap(agent_id=agent_id, genome=g0, source={"t": 1})
        again = await repo.ensure_bootstrap(agent_id=agent_id, genome=g0, source={"t": 2})
        assert first["id"] == again["id"] and first["generation"] == 0
        assert await repo.get_active_version(agent_id=other_id) is None

        hypothesis = {"kind": "stop_loss_dominated_losses", "moves": [
            {"parameter": "entry_threshold", "direction": "increase"},
            {"parameter": "stop_loss_pct", "direction": "increase"},
        ]}
        children = build_children(parent=g0, hypothesis=hypothesis)
        fingerprint = hypothesis_fingerprint(
            parent_fingerprint=first["genome_fingerprint"], hypothesis=hypothesis
        )
        run = await repo.create_candidates_and_queue(
            agent_id=agent_id, parent_version_id=first["id"], hypothesis=hypothesis,
            hypothesis_fingerprint=fingerprint, children=children,
        )
        assert run is not None and len(run["candidate_version_ids"]) == 2
        # The same hypothesis on the same parent is never queued twice.
        assert await repo.create_candidates_and_queue(
            agent_id=agent_id, parent_version_id=first["id"], hypothesis=hypothesis,
            hypothesis_fingerprint=fingerprint, children=children,
        ) is None
        assert (await repo.validation_budget(agent_id=agent_id))["open_runs"] == 1

        candidate = run["candidate_version_ids"][0]
        with pytest.raises(AutonomousTraderActivationRefused, match="not VALIDATED"):
            await repo.activate(agent_id=agent_id, version_id=candidate, actor="op", reason="t")

        claimed = await repo.claim_next_validation(agent_id=agent_id, worker_id="w1", lease_minutes=5)
        assert claimed["id"] == run["id"]
        assert await repo.claim_next_validation(agent_id=agent_id, worker_id="w2", lease_minutes=5) is None
        assert await repo.release_worker_leases(worker_id="w1") == 1
        # A failed run (e.g. a code bug) can be requeued by the operator only
        # while it is failed, and only for this agent.
        claimed = await repo.claim_next_validation(agent_id=agent_id, worker_id="w1", lease_minutes=5)
        assert await repo.requeue_failed_validation(agent_id=agent_id, run_id=claimed["id"]) is None
        await repo.fail_validation(run_id=claimed["id"], worker_id="w1", error="ValueError: x")
        assert await repo.requeue_failed_validation(agent_id=other_id, run_id=claimed["id"]) is None
        requeued = await repo.requeue_failed_validation(agent_id=agent_id, run_id=claimed["id"])
        assert requeued["status"] == "queued"
        claimed = await repo.claim_next_validation(agent_id=agent_id, worker_id="w1", lease_minutes=5)
        assert claimed["id"] == run["id"] and claimed["error"] is None
        await repo.complete_validation(
            run_id=claimed["id"], worker_id="w1", plan={"p": 1},
            result={"decision": "CHILD_CONFIRMED_ON_HOLDOUT_AGAINST_PARENT",
                    "classification": "SUCCESS"},
            validated_version_id=candidate,
        )
        # Validation alone never changes her active genome.
        assert (await repo.get_active_version(agent_id=agent_id))["id"] == first["id"]
        statuses = {str(v["id"]): v["status"] for v in await repo.list_versions(agent_id=agent_id)}
        assert statuses[str(candidate)] == "VALIDATED"
        assert statuses[str(run["candidate_version_ids"][1])] == "REJECTED"
        with pytest.raises(AutonomousTraderActivationRefused, match="not VALIDATED"):
            await repo.activate(agent_id=agent_id, version_id=run["candidate_version_ids"][1],
                                actor="op", reason="t")

        # An open position blocks activation.
        async with await AsyncConnection.connect(DATABASE_URL, autocommit=True) as conn:
            async with conn.cursor() as cur:
                await cur.execute(
                    """
                    with episode as (
                        insert into public.position_episodes
                          (agent_id, symbol, opened_at)
                        values (%s, 'BTC/USD', now()) returning id
                    )
                    insert into public.paper_positions (
                        agent_id, symbol, quantity, average_entry_price_usd,
                        max_exit_at, position_episode_id
                    ) select %s, 'BTC/USD', 1, 100,
                             now() + interval '1 day', id from episode
                    """,
                    (agent_id, agent_id),
                )
        with pytest.raises(AutonomousTraderActivationRefused, match="flat"):
            await repo.activate(agent_id=agent_id, version_id=candidate, actor="op", reason="t")
        async with await AsyncConnection.connect(DATABASE_URL, autocommit=True) as conn:
            async with conn.cursor() as cur:
                await cur.execute(
                    "update public.paper_positions set quantity = 0 where agent_id = %s",
                    (agent_id,),
                )

        g1 = await repo.activate(agent_id=agent_id, version_id=candidate, actor="op", reason="g1")
        assert g1["id"] == candidate and g1["generation"] == 1
        restored = await repo.rollback(agent_id=agent_id, actor="op", reason="back")
        assert restored["id"] == first["id"]
        assert restored["genome"] == g0
        with pytest.raises(AutonomousTraderActivationRefused):
            # The rejected sibling stays refused after the rollback.
            await repo.activate(agent_id=agent_id, version_id=run["candidate_version_ids"][1],
                                actor="op", reason="t")
        events = [e["event_type"] for e in await repo.get_events(agent_id=agent_id)]
        assert events.count("ACTIVATED") == 2 and "ROLLED_BACK" in events

        # Memory: one row per source, append-only.
        assert await repo.add_memory(agent_id=agent_id, memory_kind="lesson",
                                     source_kind="hypothesis", source_ref=fingerprint,
                                     content={"supported": True})
        assert not await repo.add_memory(agent_id=agent_id, memory_kind="lesson",
                                         source_kind="hypothesis", source_ref=fingerprint,
                                         content={"supported": False})
        assert len(await repo.list_memory(agent_id=agent_id)) == 1
        async with await AsyncConnection.connect(DATABASE_URL, autocommit=True) as conn:
            async with conn.cursor() as cur:
                for table in ("memory", "genome_versions", "genome_events"):
                    with pytest.raises(Exception, match="append-only"):
                        await cur.execute(
                            f"delete from public.autonomous_trader_{table} where agent_id = %s",
                            (agent_id,),
                        )

        # Evidence reads run against the real schema.
        review = await repo.get_hold_review(
            agent_id=agent_id, version_id=first["id"], exchange="kraken",
            since=datetime.now(timezone.utc) - timedelta(days=7),
            entry_threshold=0.48,
        )
        assert review["near_miss_holds"] == 0 and review["entries"] == 0
        assert await repo.get_closed_outcomes(agent_id=agent_id, genome_fingerprint="0" * 64) == []
        assert await repo.get_learning_references(agent_id=agent_id, lineage="conservative-day") == []

    asyncio.run(scenario())
