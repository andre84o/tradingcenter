import asyncio
import os
from pathlib import Path
from uuid import uuid4

import pytest

from app.services.agent_names import FIRST_NAME_REUSE_GAP, FIRST_NAMES, LAST_NAMES
from app.services.strategy_names import (
    FULL_NAME_REUSE_GAP,
    choose_family_name,
    plan_strategy_names,
)


DATABASE_URL = os.getenv("TEST_DATABASE_URL")
MIGRATION = Path("postgres/migrations/090_strategy_human_names.sql")
REPO_ROOT = Path(__file__).resolve().parents[2]


def _assert_reuse_gap(first_names: list[str | None]) -> None:
    last_seen: dict[str, int] = {}
    for index, name in enumerate(first_names):
        if name is None:
            continue
        if name in last_seen:
            assert index - last_seen[name] - 1 >= FIRST_NAME_REUSE_GAP, name
        last_seen[name] = index


def test_lineage_is_the_family_and_new_lineages_start_families() -> None:
    plans = {
        plan.agent_id: plan
        for plan in plan_strategy_names(
            [
                {"id": "tf-v1", "lineage": "trend-following-1d"},
                {"id": "bt-a", "lineage": "breakout-trend-v2-1h"},
                {"id": "tf-v3", "lineage": "trend-following-1d"},
                {"id": "bt-b", "lineage": "breakout-trend-v2-1h-adx"},
                {"id": "no-lineage", "lineage": None},
            ]
        )
    }
    assert plans["tf-v3"].last_name == plans["tf-v1"].last_name
    families = {
        plans[key].last_name for key in ("tf-v1", "bt-a", "bt-b", "no-lineage")
    }
    assert len(families) == 4
    assert plans["tf-v1"].first_name != plans["tf-v3"].first_name
    for plan in plans.values():
        assert plan.first_name in FIRST_NAMES and plan.last_name in LAST_NAMES


def test_existing_names_are_kept_and_their_family_is_inherited() -> None:
    plans = plan_strategy_names(
        [
            {"id": "new", "lineage": "mean-reversion-15m"},
            {
                "id": "old",
                "lineage": "mean-reversion-15m",
                "first_name": "Ingrid",
                "last_name": "Holm",
            },
        ]
    )
    assert [plan.agent_id for plan in plans] == ["new"]
    assert plans[0].last_name == "Holm"
    assert plans[0].first_name != "Ingrid"


def test_new_families_avoid_agent_last_names() -> None:
    reserved = LAST_NAMES[:-1]
    plans = plan_strategy_names(
        [{"id": "s", "lineage": "x"}], reserved_last_names=reserved
    )
    assert plans[0].last_name == LAST_NAMES[-1]


def test_first_names_do_not_repeat_within_twenty_strategies() -> None:
    candidates = [
        {"id": f"c{index}", "lineage": f"lineage-{index % 7}"}
        for index in range(300)
    ]
    plans = plan_strategy_names(candidates)
    assert len(plans) == 300
    _assert_reuse_gap([plan.first_name for plan in plans])
    assert len({plan.last_name for plan in plans}) == 7
    # Deterministic per candidate id: the dry run shows what --apply writes.
    assert plans == plan_strategy_names(candidates)


def test_full_names_are_unique_when_last_names_run_out() -> None:
    # More families than last names: families must share last names, but
    # no two strategies may carry the same full name.
    candidates = [
        {"id": f"c{index}", "lineage": f"research-video-{index}"}
        for index in range(400)
    ]
    plans = plan_strategy_names(candidates, reserved_last_names=LAST_NAMES[:5])
    full_names = [plan.full_name for plan in plans]
    assert len(set(full_names)) == len(full_names)
    _assert_reuse_gap([plan.first_name for plan in plans])
    # Least used first: 400 families over 55 last names, 7 or 8 each
    # (the five agent families count too).
    counts: dict[str, int] = {name: 1 for name in LAST_NAMES[:5]}
    for plan in plans:
        counts[plan.last_name] = counts.get(plan.last_name, 0) + 1
    assert set(counts) == set(LAST_NAMES)
    assert max(counts.values()) - min(counts.values()) <= 1


def test_family_name_is_unused_else_least_used() -> None:
    families = {name: 2 for name in LAST_NAMES}
    families[LAST_NAMES[3]] = 1
    assert choose_family_name(families=families, seed="x") == LAST_NAMES[3]
    assert choose_family_name(families={}, seed="x") in LAST_NAMES


def test_exhausted_family_repeats_a_full_name_only_outside_thirty() -> None:
    # One lineage with more candidates than first names.
    candidates = [{"id": f"c{index}", "lineage": "one"} for index in range(260)]
    plans = plan_strategy_names(candidates)
    full_names = [plan.full_name for plan in plans]
    assert len(set(full_names[: len(FIRST_NAMES)])) == len(FIRST_NAMES)
    last_seen: dict[str, int] = {}
    for index, name in enumerate(full_names):
        if name in last_seen:
            assert index - last_seen[name] > FULL_NAME_REUSE_GAP, name
        last_seen[name] = index


def test_rename_duplicates_keeps_the_oldest_and_the_family() -> None:
    rows = [
        {"id": "a", "lineage": "x", "first_name": "Selma", "last_name": "Holm"},
        {"id": "b", "lineage": "y", "first_name": "Selma", "last_name": "Holm"},
        {"id": "c", "lineage": "z", "first_name": "Selma", "last_name": "Holm"},
        {"id": "d", "lineage": "w", "first_name": "Nils", "last_name": "Berg"},
    ]
    assert plan_strategy_names(rows) == []
    plans = {p.agent_id: p for p in plan_strategy_names(rows, rename_duplicates=True)}
    assert set(plans) == {"b", "c"}
    assert {p.last_name for p in plans.values()} == {"Holm"}
    assert len({"Selma Holm", *(p.full_name for p in plans.values())}) == 3


def test_migration_only_adds_name_columns() -> None:
    sql = MIGRATION.read_text(encoding="utf-8").lower()
    body = sql.split("begin;", 1)[1]
    assert "alter table public.strategy_candidates" in body
    assert "add column first_name text" in body
    assert "add column last_name text" in body
    assert "first_name || ' ' || last_name" in body
    for forbidden in ("update ", "delete from", "drop ", "lineage", "genome", "status"):
        assert forbidden not in body, forbidden
    manifest = [
        line.strip()
        for line in Path("postgres/migrations/manifest.txt")
        .read_text(encoding="utf-8")
        .splitlines()
        if line.strip() and not line.startswith("#")
    ]
    assert manifest[manifest.index(MIGRATION.name) - 1] == (
        "089_agent_human_names.sql"
    )


def test_every_candidate_insert_path_names_the_candidate() -> None:
    for path, inserts in (
        ("app/services/strategy_candidate_repository.py", 3),
        ("app/services/research_repository.py", 1),
    ):
        source = Path(path).read_text(encoding="utf-8")
        assert source.count("insert into public.strategy_candidates") == inserts
        assert source.count("await name_strategy_best_effort(conn,") == inserts


def test_strategy_lab_shows_the_strategy_name() -> None:
    model = (REPO_ROOT / "app/dashboard/strategy-lab-model.ts").read_text(
        encoding="utf-8"
    )
    assert "s.strategy_full_name?.trim() || s.title?.trim()" in model
    tiles = (REPO_ROOT / "app/dashboard/sage-live-tiles.tsx").read_text(
        encoding="utf-8"
    )
    assert "{labStrategyName(s)}" in tiles
    assert "title={run.name}" in tiles
    listing = Path("app/services/research_results_repository.py").read_text(
        encoding="utf-8"
    )
    assert "c.full_name as strategy_full_name" in listing
    assert "c.full_name, c.last_name, c.strategy_number" in listing


@pytest.mark.skipif(not DATABASE_URL, reason="TEST_DATABASE_URL is not configured")
def test_created_candidates_are_named_and_share_the_lineage_family() -> None:
    asyncio.run(_exercise_creation())


async def _exercise_creation() -> None:
    from app.services.research_results_repository import (
        PostgresResearchResultsRepository,
    )
    from app.services.strategy_candidate_repository import (
        PostgresStrategyCandidateRepository,
    )

    assert DATABASE_URL is not None
    repo = PostgresStrategyCandidateRepository(database_url=DATABASE_URL)
    lineage = f"strategy-names-{uuid4().hex[:10]}"
    rows = []
    for index in range(3):
        fingerprint = f"{lineage}-{index}"
        row, created = await repo.create_manual_research_candidate(
            candidate_id=uuid4(),
            design_fingerprint=fingerprint,
            title=f"{lineage} {index}",
            strategy_type="research_rule_spec_v1",
            lineage=lineage,
            hypothesis={},
            evidence={"manual_design_fingerprint": fingerprint},
            genome={},
        )
        assert created
        rows.append(row)
    for row in rows:
        assert row["first_name"] in FIRST_NAMES
        assert row["full_name"] == f"{row['first_name']} {rows[0]['last_name']}"
    assert len({row["first_name"] for row in rows}) == 3

    # More families than last names: no full name is given twice.
    for index in range(60):
        await repo.create_post_trade_candidate(
            candidate_id=uuid4(),
            source_analysis_run_id=uuid4(),
            title=f"family {index}",
            strategy_type="weighted_signal_v1",
            lineage=f"{lineage}-family-{index}",
            hypothesis={},
            evidence={},
        )
    from psycopg import AsyncConnection

    async with await AsyncConnection.connect(DATABASE_URL) as conn:
        cursor = await conn.execute(
            """
            select full_name, count(*)
              from public.strategy_candidates
             where full_name is not null
             group by full_name
            having count(*) > 1
            """
        )
        assert await cursor.fetchall() == []
        # Families per last name (strategies and agents) before the next
        # lineage; other modules' rows on this worker count too.
        cursor = await conn.execute(
            """
            select last_name, count(*)
              from (
                select distinct last_name, coalesce(lineage, 'id:' || id::text)
                  from public.strategy_candidates where last_name is not null
                union all
                select distinct last_name, 'agent'
                  from public.agents where last_name is not null
              ) carried
             group by last_name
            """
        )
        families = {name: count for name, count in await cursor.fetchall()}

    other, _ = await repo.create_post_trade_candidate(
        candidate_id=uuid4(),
        source_analysis_run_id=uuid4(),
        title="other lineage",
        strategy_type="weighted_signal_v1",
        lineage=f"{lineage}-other",
        hypothesis={},
        evidence={},
    )
    # A new lineage starts a new family with a least used last name; it
    # differs from rows[0]'s family whenever that name is used more.
    fewest = min(families.get(name, 0) for name in LAST_NAMES)
    assert other["last_name"] in LAST_NAMES
    assert families.get(other["last_name"], 0) == fewest
    if families.get(rows[0]["last_name"], 0) > fewest:
        assert other["last_name"] != rows[0]["last_name"]

    # Strategy Lab listings carry the candidate's name.
    results = PostgresResearchResultsRepository(database_url=DATABASE_URL)
    from datetime import datetime, timezone

    experiment, _ = await results.create_idempotent_experiment(
        plan={
            "candidate_id": rows[0]["id"],
            "experiment_fingerprint": f"{lineage}-experiment",
            "name": f"{lineage} BTC/USD walk-forward",
            "experiment_type": "walk_forward",
            "symbol": "BTC/USD",
            "lineage": lineage,
            "strategy_type": "research_rule_spec_v1",
            "mode": "research",
            "evaluation_start": datetime(2020, 1, 1, tzinfo=timezone.utc),
            "evaluation_end": datetime(2021, 12, 31, tzinfo=timezone.utc),
            "train_days": 365,
            "test_days": 90,
            "purge_minutes": 0,
            "embargo_days": 0,
            "benchmark_interval_minutes": 240,
            "benchmark_sma_lookback": 20,
            "structure_cache_mode": "off",
            "strategy_version": lineage,
            "config_snapshot": {
                "experiment_fingerprint": f"{lineage}-experiment"
            },
        }
    )
    listed = await results.get_experiments(lineage=lineage, limit=5)
    assert [row["id"] for row in listed] == [experiment["id"]]
    assert listed[0]["strategy_full_name"] == rows[0]["full_name"]
    assert listed[0]["strategy_last_name"] == rows[0]["last_name"]
