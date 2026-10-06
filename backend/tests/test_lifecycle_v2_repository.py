import asyncio
import os
from datetime import datetime, timezone
from decimal import Decimal
from uuid import uuid4

import pytest

from app.services.colony_repository import ColonyRepositoryError
from app.services.lifecycle_v2 import LifecycleEvaluation
from app.services.postgres_repositories import PostgresColonyRepository


DATABASE_URL = os.getenv("TEST_DATABASE_URL")

pytestmark = pytest.mark.skipif(
    not DATABASE_URL,
    reason="TEST_DATABASE_URL is not configured",
)


def test_explicit_policy_migration_is_atomic_and_audited() -> None:
    asyncio.run(_exercise_policy_migration())


async def _exercise_policy_migration() -> None:
    assert DATABASE_URL is not None
    repo = PostgresColonyRepository(database_url=DATABASE_URL)
    lineage = f"lifecycle-migration-{uuid4().hex[:10]}"
    agents = await repo.ensure_seed_agents(
        seed_genomes=[
            {
                "lineage": lineage,
                "trading_style": "day",
                "component_weights": {},
                "timeframe_weights": {},
            }
        ],
        birth_capital_usd=Decimal("100"),
        day_max_hold_minutes=1080,
        swing_max_hold_minutes=4320,
    )
    agent = next(row for row in agents if row["lineage"] == lineage)

    await repo.migrate_agent_to_lifecycle_v1(
        agent_id=agent["id"],
        migrated_by="pytest",
        reason="Lifecycle v1 integration test",
    )
    migrated = await repo.get_agent(agent["id"])

    assert migrated["lifecycle_state"] == "ACTIVE"
    assert (
        migrated["lifecycle_policy_version"]
        == "lifecycle-policy-v1"
    )
    assert (
        migrated["risk_policy_version"]
        == "risk-guard-recovery-v1"
    )

    rows = await repo._fetchall(
        """
        select policy_domain, from_policy_version, to_policy_version
          from public.agent_policy_migrations
         where agent_id = %s
         order by id asc
        """,
        (agent["id"],),
    )
    assert rows == [
        {
            "policy_domain": "lifecycle",
            "from_policy_version": "legacy-lifecycle-v0",
            "to_policy_version": "lifecycle-policy-v1",
        },
        {
            "policy_domain": "risk_guard",
            "from_policy_version": "legacy-risk-v0",
            "to_policy_version": "risk-guard-recovery-v1",
        },
    ]

    with pytest.raises(
        ColonyRepositoryError,
        match="not an unmigrated legacy agent",
    ):
        await repo.migrate_agent_to_lifecycle_v1(
            agent_id=agent["id"],
            migrated_by="pytest",
            reason="must not run twice",
        )


def test_active_to_probation_transition_persists_baseline_and_audit() -> None:
    asyncio.run(_exercise_probation_transition())


async def _exercise_probation_transition() -> None:
    assert DATABASE_URL is not None
    repo = PostgresColonyRepository(database_url=DATABASE_URL)
    lineage = f"lifecycle-transition-{uuid4().hex[:10]}"
    agents = await repo.ensure_seed_agents(
        seed_genomes=[
            {
                "lineage": lineage,
                "trading_style": "day",
                "component_weights": {},
                "timeframe_weights": {},
            }
        ],
        birth_capital_usd=Decimal("100"),
        day_max_hold_minutes=1080,
        swing_max_hold_minutes=4320,
    )
    agent = next(row for row in agents if row["lineage"] == lineage)
    await repo.migrate_agent_to_lifecycle_v1(
        agent_id=agent["id"],
        migrated_by="pytest",
        reason="transition test setup",
    )

    transitioned_at = datetime(
        2026, 10, 4, 12, 0, tzinfo=timezone.utc
    )
    evaluation = LifecycleEvaluation(
        from_state="ACTIVE",
        to_state="PROBATION",
        decision="ENTER_PROBATION",
        reason="NEGATIVE_EDGE_EVIDENCE",
        evidence_quality="RELIABLE",
        evidence_block_reason=None,
        probation_evidence_status="COLLECTING",
        metrics_snapshot={
            "total_completed_episode_count": 20,
            "net_equity_usd": "80.00000000",
            "peak_net_equity_usd": "100.00000000",
            "current_drawdown_pct": "0.20000000",
            "full_20_expectancy_r": "-0.20000000",
            "evaluation_outcome_ids": [
                "11111111-1111-4111-8111-111111111111"
            ],
        },
    )
    await repo.apply_lifecycle_transition(
        agent_id=agent["id"],
        evaluation=evaluation,
        transitioned_at=transitioned_at,
    )

    updated = await repo.get_agent(agent["id"])
    assert updated["lifecycle_state"] == "PROBATION"
    assert updated["status"] == "active"
    assert updated["probation_started_at"] == transitioned_at
    assert updated["probation_start_completed_episode_count"] == 20
    assert Decimal(
        str(updated["probation_start_net_equity_usd"])
    ) == Decimal("80")
    assert Decimal(
        str(updated["probation_start_peak_equity_usd"])
    ) == Decimal("100")
    assert Decimal(
        str(updated["probation_start_drawdown_pct"])
    ) == Decimal("0.2")
    assert (
        updated["probation_trigger_reason"]
        == "NEGATIVE_EDGE_EVIDENCE"
    )

    decisions = await repo._fetchall(
        """
        select from_state, to_state, decision, reason,
               policy_version, transition_applied
          from public.lifecycle_decisions
         where agent_id = %s
         order by created_at asc, id asc
        """,
        (agent["id"],),
    )
    assert len(decisions) == 1
    assert decisions[0]["from_state"] == "ACTIVE"
    assert decisions[0]["to_state"] == "PROBATION"
    assert decisions[0]["transition_applied"] is True
    assert decisions[0]["policy_version"] == "lifecycle-policy-v1"


def test_v1_clone_inherits_policy_versions_and_starts_active() -> None:
    asyncio.run(_exercise_v1_clone())


async def _exercise_v1_clone() -> None:
    assert DATABASE_URL is not None
    repo = PostgresColonyRepository(database_url=DATABASE_URL)
    lineage = f"lifecycle-clone-{uuid4().hex[:10]}"
    agents = await repo.ensure_seed_agents(
        seed_genomes=[
            {
                "lineage": lineage,
                "trading_style": "day",
                "component_weights": {},
                "timeframe_weights": {},
                "entry_cash_pct": 0.08,
            }
        ],
        birth_capital_usd=Decimal("100"),
        day_max_hold_minutes=1080,
        swing_max_hold_minutes=4320,
    )
    parent = next(row for row in agents if row["lineage"] == lineage)
    await repo.migrate_agent_to_lifecycle_v1(
        agent_id=parent["id"],
        migrated_by="pytest",
        reason="clone inheritance test",
    )
    await repo._execute(
        """
        update public.agents
           set gross_equity_usd = 300,
               net_equity_usd = 300,
               peak_net_equity_usd = 300
         where id = %s
        """,
        (parent["id"],),
    )

    child_id = await repo.clone_agent(
        parent_id=parent["id"],
        child_genome=parent["genome"],
    )
    assert child_id is not None

    child = await repo.get_agent(child_id)
    assert int(parent["agent_number"]) >= 1
    assert int(child["agent_number"]) > int(parent["agent_number"])
    assert child["lifecycle_state"] == "ACTIVE"
    assert child["lifecycle_policy_version"] == "lifecycle-policy-v1"
    assert child["risk_policy_version"] == "risk-guard-recovery-v1"

    await repo._execute(
        """
        update public.agents
           set lifecycle_state = 'PROBATION'
         where id = %s
        """,
        (parent["id"],),
    )
    await repo._execute(
        """
        update public.paper_accounts
           set cash_balance_usd = 100
         where agent_id = %s
        """,
        (parent["id"],),
    )
    blocked_child = await repo.clone_agent(
        parent_id=parent["id"],
        child_genome=parent["genome"],
    )
    assert blocked_child is None
