from __future__ import annotations

import asyncio
import os
from decimal import Decimal
from uuid import uuid4

import pytest

from app.services.lifecycle import mutate_genome
from app.services.lifecycle_v2 import reproduction_eligible_v1
from app.services.postgres_repositories import PostgresColonyRepository
from app.workers.colony import _lifecycle_processing_allowed


DATABASE_URL = os.getenv("TEST_DATABASE_URL")


def test_active_champion_at_3x_remains_reproduction_eligible() -> None:
    agent = {
        "lifecycle_policy_version": "lifecycle-policy-v1",
        "lifecycle_state": "ACTIVE",
        "execution_halted": False,
        "execution_role": "champion",
        "birth_capital_usd": Decimal("100"),
        "net_equity_usd": Decimal("300"),
    }

    assert reproduction_eligible_v1(agent=agent) is True


def test_only_active_champion_enters_lifecycle_processing() -> None:
    assert _lifecycle_processing_allowed(
        {
            "execution_role": "champion",
            "paper_activation_status": "ACTIVE",
        }
    ) is True
    for status in ("PENDING", "DRAINING", "SUSPENDED", "REVOKED", None):
        assert _lifecycle_processing_allowed(
            {
                "execution_role": "champion",
                "paper_activation_status": status,
            }
        ) is False

    assert _lifecycle_processing_allowed(
        {
            "execution_role": "evolution",
            "paper_activation_status": None,
        }
    ) is True


@pytest.mark.skipif(
    not DATABASE_URL,
    reason="TEST_DATABASE_URL is not configured",
)
def test_active_champion_can_reproduce_without_resetting_parent_lifetime() -> None:
    asyncio.run(_exercise_champion_reproduction())


async def _exercise_champion_reproduction() -> None:
    assert DATABASE_URL is not None
    repo = PostgresColonyRepository(database_url=DATABASE_URL)
    lineage = f"champion-lifecycle-{uuid4().hex[:10]}"
    genome = {
        "lineage": lineage,
        "trading_style": "day",
        "entry_threshold": 0.5,
        "exit_threshold": 0.5,
        "entry_cash_pct": 0.08,
    }
    agents = await repo.ensure_seed_agents(
        seed_genomes=[genome],
        birth_capital_usd=Decimal("100"),
        day_max_hold_minutes=1080,
        swing_max_hold_minutes=4320,
    )
    parent = next(row for row in agents if row["lineage"] == lineage)
    await repo.migrate_agent_to_lifecycle_v1(
        agent_id=parent["id"],
        migrated_by="pytest",
        reason="Champion lifecycle reproduction test",
    )

    await repo._execute(
        """
        update public.agents
        set gross_equity_usd = 300,
            net_equity_usd = 300,
            peak_net_equity_usd = 300,
            execution_role = 'champion'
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

    before = await repo.get_agent(parent["id"])
    assert reproduction_eligible_v1(agent=before) is True

    child_genome = mutate_genome(
        before["genome"],
        parent_id=str(before["id"]),
        child_generation=int(before["generation"]) + 1,
    )
    child_id = await repo.clone_agent(
        parent_id=before["id"],
        child_genome=child_genome,
    )
    assert child_id is not None

    after = await repo.get_agent(parent["id"])
    child = await repo.get_agent(child_id)
    parent_account = await repo.get_account(parent["id"])

    assert after["id"] == before["id"]
    assert after["agent_number"] == before["agent_number"]
    assert after["born_at"] == before["born_at"]
    assert after["birth_capital_usd"] == before["birth_capital_usd"]
    assert after["lifecycle_state"] == before["lifecycle_state"]
    assert (
        after["lifecycle_policy_version"]
        == before["lifecycle_policy_version"]
    )
    assert after["risk_policy_version"] == before["risk_policy_version"]
    assert int(after["reproduction_count"]) == (
        int(before["reproduction_count"]) + 1
    )
    assert Decimal(str(parent_account["cash_balance_usd"])) == Decimal("0")

    assert str(child["parent_id"]) == str(parent["id"])
    assert child["lifecycle_state"] == "ACTIVE"
    assert child["lifecycle_policy_version"] == "lifecycle-policy-v1"
    assert child["risk_policy_version"] == "risk-guard-recovery-v1"
    assert Decimal(str(child["birth_capital_usd"])) == Decimal("100")
    # Reproduction never inherits Champion activation authority.
    assert child["execution_role"] == "evolution"
    assert child["strategy_version_id"] is None
