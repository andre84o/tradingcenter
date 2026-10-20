import asyncio
import os
from datetime import datetime, timezone
from pathlib import Path
from uuid import uuid4

import pytest

DATABASE_URL = os.getenv("TEST_DATABASE_URL")
MIGRATION = Path("postgres/migrations/091_strategy_and_experiment_numbers.sql")
REPO_ROOT = Path(__file__).resolve().parents[2]


def test_migration_numbers_both_tables_like_agent_number() -> None:
    sql = MIGRATION.read_text(encoding="utf-8").lower()
    body = sql.split("begin;", 1)[1]
    for table, column in (
        ("strategy_candidates", "strategy_number"),
        ("research_experiments", "experiment_number"),
    ):
        assert f"alter table public.{table}\n  add column {column} bigint;" in body
        assert f"create unique index {table}_{column}_unique" in body
        assert f"before insert on public.{table}" in body
        assert "order by created_at asc, id asc" in body
    for forbidden in ("delete from", "drop ", "genome", "status", "summary"):
        assert forbidden not in body, forbidden
    manifest = [
        line.strip()
        for line in Path("postgres/migrations/manifest.txt")
        .read_text(encoding="utf-8")
        .splitlines()
        if line.strip() and not line.startswith("#")
    ]
    assert manifest[manifest.index(MIGRATION.name) - 1] == (
        "090_strategy_human_names.sql"
    )


def test_strategy_lab_shows_both_numbers() -> None:
    identity = (REPO_ROOT / "app/dashboard/strategy-identity.ts").read_text(
        encoding="utf-8"
    )
    assert "`#${strategy.strategy_number}`" in identity
    tiles = (REPO_ROOT / "app/dashboard/sage-live-tiles.tsx").read_text(
        encoding="utf-8"
    )
    assert "strategyNumberLabel(s)" in tiles
    assert "t.lab.strategy.run" in tiles
    lab = (REPO_ROOT / "app/i18n/dashboard/lab.ts").read_text(encoding="utf-8")
    assert 'run: "körning {n}"' in lab and 'run: "run {n}"' in lab
    listing = Path("app/services/research_results_repository.py").read_text(
        encoding="utf-8"
    )
    assert "c.strategy_number as strategy_number" in listing


@pytest.mark.skipif(not DATABASE_URL, reason="TEST_DATABASE_URL is not configured")
def test_new_rows_get_the_next_number_and_listings_return_them() -> None:
    asyncio.run(_exercise())


async def _exercise() -> None:
    from app.services.research_results_repository import (
        PostgresResearchResultsRepository,
    )
    from app.services.strategy_candidate_repository import (
        PostgresStrategyCandidateRepository,
    )

    assert DATABASE_URL is not None
    candidates = PostgresStrategyCandidateRepository(database_url=DATABASE_URL)
    results = PostgresResearchResultsRepository(database_url=DATABASE_URL)
    lineage = f"strategy-numbers-{uuid4().hex[:10]}"
    rows = []
    for index in range(2):
        fingerprint = f"{lineage}-{index}"
        row, _ = await candidates.create_manual_research_candidate(
            candidate_id=uuid4(),
            design_fingerprint=fingerprint,
            title=fingerprint,
            strategy_type="research_rule_spec_v1",
            lineage=lineage,
            hypothesis={},
            evidence={"manual_design_fingerprint": fingerprint},
            genome={},
        )
        rows.append(row)
    assert rows[0]["strategy_number"] > 0
    assert rows[1]["strategy_number"] > rows[0]["strategy_number"]

    experiments = []
    for symbol in ("BTC/USD", "ETH/USD"):
        fingerprint = f"{lineage}-{symbol}"
        experiment, _ = await results.create_idempotent_experiment(
            plan={
                "candidate_id": rows[0]["id"],
                "experiment_fingerprint": fingerprint,
                "name": f"{lineage} {symbol}",
                "experiment_type": "walk_forward",
                "symbol": symbol,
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
                "config_snapshot": {"experiment_fingerprint": fingerprint},
            }
        )
        experiments.append(experiment)
    assert experiments[1]["experiment_number"] > experiments[0]["experiment_number"]

    listed = await results.get_experiments(lineage=lineage, limit=5)
    assert {row["experiment_number"] for row in listed} == {
        row["experiment_number"] for row in experiments
    }
    assert {row["strategy_number"] for row in listed} == {rows[0]["strategy_number"]}
