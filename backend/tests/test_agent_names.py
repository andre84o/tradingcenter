import asyncio
import os
import re
from decimal import Decimal
from pathlib import Path
from uuid import uuid4

import pytest

from app.services.agent_names import (
    FIRST_NAME_REUSE_GAP,
    FIRST_NAMES,
    LAST_NAMES,
    AgentNameError,
    choose_first_name,
    choose_last_name,
    plan_agent_names,
)
from app.services.postgres_repositories import PostgresColonyRepository


DATABASE_URL = os.getenv("TEST_DATABASE_URL")
MIGRATION = Path("postgres/migrations/089_agent_human_names.sql")
REPO_ROOT = Path(__file__).resolve().parents[2]


def _assert_reuse_gap(first_names: list[str | None]) -> None:
    last_seen: dict[str, int] = {}
    for index, name in enumerate(first_names):
        if name is None:
            continue
        if name in last_seen:
            between = index - last_seen[name] - 1
            assert between >= FIRST_NAME_REUSE_GAP, (name, between)
        last_seen[name] = index


def test_name_lists_are_large_unique_and_clean() -> None:
    assert FIRST_NAME_REUSE_GAP == 20
    assert len(FIRST_NAMES) >= 100
    assert len(LAST_NAMES) >= 50
    assert len(set(FIRST_NAMES)) == len(FIRST_NAMES)
    assert len(set(LAST_NAMES)) == len(LAST_NAMES)
    for name in (*FIRST_NAMES, *LAST_NAMES):
        assert name == name.strip() and " " not in name


def test_first_name_never_comes_from_the_blocked_window() -> None:
    allowed = FIRST_NAMES[17]
    blocked = [name for name in FIRST_NAMES if name != allowed]
    assert choose_first_name(blocked=blocked, seed="x") == allowed
    with pytest.raises(AgentNameError):
        choose_first_name(blocked=FIRST_NAMES, seed="x")
    # Deterministic per agent id, so a dry run shows what --apply writes.
    assert choose_first_name(blocked=[], seed="a") == choose_first_name(
        blocked=[None], seed="a"
    )


def test_seed_last_name_prefers_a_new_family() -> None:
    used = LAST_NAMES[:-1]
    assert choose_last_name(used=used, seed="seed") == LAST_NAMES[-1]
    assert choose_last_name(used=LAST_NAMES, seed="seed") in LAST_NAMES


def test_child_inherits_parent_last_name_and_seeds_start_families() -> None:
    agents = [
        {"id": "s1", "parent_id": None},
        {"id": "s2", "parent_id": None},
        {"id": "c1", "parent_id": "s1"},
        {"id": "c2", "parent_id": "c1"},
        {"id": "c3", "parent_id": "s2"},
    ]
    plans = {plan.agent_id: plan for plan in plan_agent_names(agents)}

    assert set(plans) == {"s1", "s2", "c1", "c2", "c3"}
    assert plans["s1"].last_name != plans["s2"].last_name
    assert plans["c1"].last_name == plans["s1"].last_name
    assert plans["c2"].last_name == plans["s1"].last_name
    assert plans["c3"].last_name == plans["s2"].last_name
    assert plans["c2"].full_name == (
        f"{plans['c2'].first_name} {plans['s1'].last_name}"
    )


def test_existing_names_are_kept_and_inherited() -> None:
    agents = [
        {
            "id": "s1",
            "parent_id": None,
            "first_name": "Lars",
            "last_name": "Svensson",
        },
        {"id": "c1", "parent_id": "s1"},
    ]
    plans = plan_agent_names(agents)

    assert [plan.agent_id for plan in plans] == ["c1"]
    assert plans[0].last_name == "Svensson"
    assert plans[0].first_name != "Lars"


def test_first_names_do_not_repeat_within_twenty_agents() -> None:
    agents = [{"id": "root", "parent_id": None}]
    for index in range(1, 400):
        parent = agents[(index - 1) // 2]["id"]
        agents.append({"id": f"a{index}", "parent_id": parent})
    plans = plan_agent_names(agents)

    assert len(plans) == len(agents)
    first_names = [plan.first_name for plan in plans]
    _assert_reuse_gap(first_names)
    # Names do get reused once the gap allows it: the list stays finite.
    assert len(set(first_names)) < len(first_names)
    assert {plan.last_name for plan in plans} == {plans[0].last_name}


def test_backfill_respects_names_born_after_the_unnamed_agents() -> None:
    # Agents born after the migration are named at birth; the older unnamed
    # agents must not reuse those names within the gap either.
    agents = [{"id": f"old{index}", "parent_id": None} for index in range(5)]
    agents += [
        {
            "id": f"new{index}",
            "parent_id": None,
            "first_name": name,
            "last_name": "Berg",
        }
        for index, name in enumerate(FIRST_NAMES[:FIRST_NAME_REUSE_GAP])
    ]
    plans = {plan.agent_id: plan for plan in plan_agent_names(agents)}

    for index in range(5):
        assert plans[f"old{index}"].first_name not in FIRST_NAMES[:20]


def test_migration_only_adds_name_columns() -> None:
    sql = MIGRATION.read_text(encoding="utf-8").lower()

    assert "add column first_name text" in sql
    assert "add column last_name text" in sql
    assert "add column full_name text" in sql
    assert "generated always as" in sql
    assert "first_name || ' ' || last_name" in sql
    for forbidden in (
        "update public.agents",
        "delete from",
        "drop ",
        "lineage",
        "generation ",
        "genome",
    ):
        assert forbidden not in sql.split("begin;", 1)[1], forbidden

    manifest = [
        line.strip()
        for line in Path("postgres/migrations/manifest.txt")
        .read_text(encoding="utf-8")
        .splitlines()
        if line.strip() and not line.startswith("#")
    ]
    index = manifest.index(MIGRATION.name)
    assert manifest[index - 1] == "088_paper_research_atr_trail.sql"


def test_dashboard_reads_full_name() -> None:
    identity = (REPO_ROOT / "app/dashboard/agent-identity.ts").read_text(
        encoding="utf-8"
    )
    assert "agent.full_name?.trim() || agent.lineage" in identity
    assert "${agent.lineage} · ${generation}" in identity

    overview = (REPO_ROOT / "app/dashboard/overview-content.tsx").read_text(
        encoding="utf-8"
    )
    tiles = (REPO_ROOT / "app/dashboard/sage-live-tiles.tsx").read_text(
        encoding="utf-8"
    )
    for source in (overview, tiles):
        assert "full_name?: string | null;" in source
        assert "agentDisplayName(" in source
        assert "agentLineageLabel(" in source
    # Card headlines no longer render the bare lineage or G-number.
    assert "{agent.lineage}</p>" not in overview
    assert ">{selectedAgent.lineage}</h3>" not in overview
    assert "G{selectedAgent.generation}</Chip>" not in overview
    assert ">{a.lineage}</span>" not in tiles
    assert re.search(r"#\{a\.agent_number\} · G\{", tiles) is None

    repository = Path("app/services/postgres_repositories.py").read_text(
        encoding="utf-8"
    )
    dashboard = repository.split("class PostgresDashboardRepository", 1)[1]
    assert "first_name, last_name, full_name" in dashboard.split(
        "from public.agents", 1
    )[0]


@pytest.mark.skipif(
    not DATABASE_URL, reason="TEST_DATABASE_URL is not configured"
)
def test_births_are_named_and_children_inherit_the_family() -> None:
    asyncio.run(_exercise_births())


async def _exercise_births() -> None:
    assert DATABASE_URL is not None
    repo = PostgresColonyRepository(database_url=DATABASE_URL)
    lineage = f"agent-names-{uuid4().hex[:10]}"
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
    parent = next(row for row in agents if row["lineage"] == lineage)
    assert parent["first_name"] in FIRST_NAMES
    assert parent["last_name"] in LAST_NAMES
    assert parent["full_name"] == (
        f"{parent['first_name']} {parent['last_name']}"
    )

    children = []
    for _ in range(3):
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
        await repo._execute(
            """
            update public.paper_accounts
               set cash_balance_usd = 300
             where agent_id = %s
            """,
            (parent["id"],),
        )
        child_id = await repo.clone_agent(
            parent_id=parent["id"],
            child_genome=parent["genome"],
        )
        assert child_id is not None
        children.append(await repo.get_agent(child_id))

    for child in children:
        assert child["lineage"] == lineage
        assert child["generation"] == 1
        assert child["last_name"] == parent["last_name"]
        assert child["full_name"] == (
            f"{child['first_name']} {parent['last_name']}"
        )

    grandchild_parent = children[0]
    await repo._execute(
        """
        update public.agents
           set gross_equity_usd = 300, net_equity_usd = 300,
               peak_net_equity_usd = 300
         where id = %s
        """,
        (grandchild_parent["id"],),
    )
    grandchild_id = await repo.clone_agent(
        parent_id=grandchild_parent["id"],
        child_genome=grandchild_parent["genome"],
    )
    assert grandchild_id is not None
    grandchild = await repo.get_agent(grandchild_id)
    assert grandchild["generation"] == 2
    assert grandchild["last_name"] == parent["last_name"]

    rows = await repo._fetchall(
        """
        select first_name
          from public.agents
         order by agent_number asc
        """
    )
    newest = [row["first_name"] for row in rows][-60:]
    _assert_reuse_gap(newest)
