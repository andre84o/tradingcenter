import asyncio
import json
import os
from decimal import Decimal
from uuid import uuid4

import pytest

from app.services.challenger_repository import (
    PostgresChallengerRepository,
)
from app.services.postgres_repositories import (
    PostgresColonyRepository,
)


DATABASE_URL = os.getenv("TEST_DATABASE_URL")

pytestmark = pytest.mark.skipif(
    not DATABASE_URL,
    reason="TEST_DATABASE_URL is not configured",
)


def test_seed_sync_preserves_bound_agent_strategy_identity() -> None:
    asyncio.run(_exercise_seed_sync_protection())


async def _exercise_seed_sync_protection() -> None:
    assert DATABASE_URL is not None
    colony = PostgresColonyRepository(database_url=DATABASE_URL)
    registry = PostgresChallengerRepository(
        database_url=DATABASE_URL
    )
    suffix = uuid4().hex[:10]

    lineage = f"seed-sync-bound-{suffix}"
    initial_genome = {
        "lineage": lineage,
        "trading_style": "day",
        "entry_threshold": 0.20,
        "marker": "initial",
    }
    agents = await colony.ensure_seed_agents(
        seed_genomes=[initial_genome],
        birth_capital_usd=Decimal("1000"),
        day_max_hold_minutes=1080,
        swing_max_hold_minutes=4320,
    )
    agent = next(row for row in agents if row["lineage"] == lineage)

    # Unbound generation-0 evolution agents retain normal seed-sync
    # semantics.
    await colony.ensure_seed_agents(
        seed_genomes=[
            {
                **initial_genome,
                "trading_style": "swing",
                "entry_threshold": 0.30,
                "marker": "synced",
            }
        ],
        birth_capital_usd=Decimal("1000"),
        day_max_hold_minutes=1080,
        swing_max_hold_minutes=4320,
    )
    synced = await colony.get_agent(agent["id"])
    assert synced["genome"]["marker"] == "synced"
    assert synced["trading_style"] == "swing"
    assert int(synced["max_holding_minutes"]) == 4320

    version = await registry.create_strategy_version(
        lineage=lineage,
        version=f"bound-v1-{suffix}",
        strategy_type="weighted_signal_v1",
        config_snapshot={
            **initial_genome,
            "entry_threshold": 0.77,
            "marker": "strategy-version-bound",
        },
        provenance={"test": True},
    )
    bound_genome = {
        **initial_genome,
        "entry_threshold": 0.77,
        "marker": "strategy-version-bound",
    }
    await colony._execute(
        """
        update public.agents
           set genome = %s::jsonb,
               trading_style = 'day',
               max_holding_minutes = 1080,
               execution_role = 'evolution',
               strategy_version_id = %s
         where id = %s
        """,
        (
            json.dumps(bound_genome),
            version["id"],
            agent["id"],
        ),
    )

    await colony.ensure_seed_agents(
        seed_genomes=[
            {
                **initial_genome,
                "trading_style": "swing",
                "entry_threshold": 0.11,
                "marker": "must-not-overwrite",
            }
        ],
        birth_capital_usd=Decimal("1000"),
        day_max_hold_minutes=1080,
        swing_max_hold_minutes=4320,
    )
    protected = await colony.get_agent(agent["id"])
    assert protected["genome"]["marker"] == "strategy-version-bound"
    assert protected["genome"]["entry_threshold"] == 0.77
    assert protected["trading_style"] == "day"
    assert int(protected["max_holding_minutes"]) == 1080
    assert str(protected["strategy_version_id"]) == str(version["id"])
    assert protected["execution_role"] == "evolution"

    # Champion role is independently sufficient to protect the assigned
    # runtime configuration, even before/without a Strategy Version id.
    champion_lineage = f"seed-sync-champion-{suffix}"
    champion_seed = {
        "lineage": champion_lineage,
        "trading_style": "day",
        "entry_threshold": 0.40,
        "marker": "champion-seed",
    }
    champion_agents = await colony.ensure_seed_agents(
        seed_genomes=[champion_seed],
        birth_capital_usd=Decimal("1000"),
        day_max_hold_minutes=1080,
        swing_max_hold_minutes=4320,
    )
    champion = next(
        row
        for row in champion_agents
        if row["lineage"] == champion_lineage
    )
    champion_genome = {
        **champion_seed,
        "entry_threshold": 0.88,
        "marker": "champion-bound",
    }
    await colony._execute(
        """
        update public.agents
           set genome = %s::jsonb,
               trading_style = 'day',
               max_holding_minutes = 1080,
               execution_role = 'champion',
               strategy_version_id = null
         where id = %s
        """,
        (json.dumps(champion_genome), champion["id"]),
    )

    await colony.ensure_seed_agents(
        seed_genomes=[
            {
                **champion_seed,
                "trading_style": "swing",
                "entry_threshold": 0.12,
                "marker": "must-not-overwrite-champion",
            }
        ],
        birth_capital_usd=Decimal("1000"),
        day_max_hold_minutes=1080,
        swing_max_hold_minutes=4320,
    )
    champion_after = await colony.get_agent(champion["id"])
    assert champion_after["genome"]["marker"] == "champion-bound"
    assert champion_after["genome"]["entry_threshold"] == 0.88
    assert champion_after["trading_style"] == "day"
    assert int(champion_after["max_holding_minutes"]) == 1080
    assert champion_after["strategy_version_id"] is None
    assert champion_after["execution_role"] == "champion"
