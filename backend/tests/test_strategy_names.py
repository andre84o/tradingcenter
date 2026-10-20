import asyncio
import os
from pathlib import Path
from uuid import uuid4

import pytest

from app.services.agent_names import FIRST_NAME_REUSE_GAP, FIRST_NAMES, LAST_NAMES
from app.services.strategy_names import plan_strategy_names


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
    identity = (REPO_ROOT / "app/dashboard/strategy-identity.ts").read_text(
        encoding="utf-8"
    )
    assert "strategy.strategy_full_name?.trim() || strategy.name" in identity
    tiles = (REPO_ROOT / "app/dashboard/sage-live-tiles.tsx").read_text(
        encoding="utf-8"
    )
    assert "strategy_full_name?: string | null;" in tiles
    assert "{strategyDisplayName(s)}" in tiles
    assert "title={s.name}" in tiles
    listing = Path("app/services/research_results_repository.py").read_text(
        encoding="utf-8"
    )
    assert "c.full_name as strategy_full_name" in listing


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

    other, _ = await repo.create_post_trade_candidate(
        candidate_id=uuid4(),
        source_analysis_run_id=uuid4(),
        title="other lineage",
        strategy_type="weighted_signal_v1",
        lineage=f"{lineage}-other",
        hypothesis={},
        evidence={},
    )
    assert other["last_name"] and other["last_name"] != rows[0]["last_name"]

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
