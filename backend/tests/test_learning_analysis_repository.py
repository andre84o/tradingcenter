import asyncio
import os
from datetime import datetime, timezone
from uuid import UUID, uuid4

import pytest
from psycopg import AsyncConnection
from psycopg.rows import dict_row

from app.services.learning_analysis_repository import (
    PostgresLearningAnalysisRepository,
)
from app.services.knowledge_bank import canonical_fingerprint


DATABASE_URL = os.getenv("TEST_DATABASE_URL")

pytestmark = pytest.mark.skipif(
    not DATABASE_URL,
    reason="TEST_DATABASE_URL is not configured",
)


def test_learning_analysis_repository_persists_run_and_findings() -> None:
    asyncio.run(_exercise())


async def _exercise() -> None:
    assert DATABASE_URL is not None
    repository = PostgresLearningAnalysisRepository(
        database_url=DATABASE_URL
    )
    result = {
        "analyzer_version": "learning-analyzer-v1",
        "analysis_policy_version": "descriptive-v1",
        "feature_registry_version": "decision-features-v1",
        "strategy_version": "ci-v1",
        "data_source": "historical_discovery",
        "lineage": "ci",
        "symbol": "BTC/USD",
        "observation_start": "2026-01-01T00:00:00+00:00",
        "observation_end": "2026-02-01T00:00:00+00:00",
        "sample_size": 4,
        "winner_count": 2,
        "loser_count": 2,
        "flat_count": 0,
        "windows_observed": 2,
        "features_tested": 1,
        "comparisons_performed": 1,
        "multiple_comparisons_method": "none_v1",
        "evidence_quality": "weak",
        "feature_findings": [
            {
                "feature": "entry_strategy_score",
                "status": "unscored",
                "winner_samples": 2,
                "loser_samples": 2,
                "winner_mean": "0.8",
                "loser_mean": "0.4",
                "effect_size": "1.2",
                "direction": "higher_in_wins",
                "direction_consistency": "1",
                "partitions_observed": 2,
            }
        ],
    }

    run_id = await repository.save_analysis_run(
        result=result,
        config_snapshot={"test": True},
    )

    listed = await repository.get_analysis_runs(
        lineage="ci",
        symbol="BTC/USD",
        data_source="historical_discovery",
        evidence_quality="weak",
        limit=10,
    )
    listed_row = next(row for row in listed if str(row["id"]) == run_id)
    assert listed_row["winner_count"] == 2
    assert listed_row["loser_count"] == 2
    assert listed_row["windows_observed"] == 2

    detail = await repository.get_analysis_run(
        run_id=UUID(run_id)
    )
    assert detail is not None
    assert detail["sample_size"] == 4
    assert detail["evidence_quality"] == "weak"

    findings = await repository.get_analysis_findings(
        run_id=UUID(run_id)
    )
    assert len(findings) == 1
    assert findings[0]["feature_name"] == "entry_strategy_score"

    conn = await AsyncConnection.connect(
        DATABASE_URL,
        row_factory=dict_row,
    )
    try:
        async with conn.cursor() as cur:
            await cur.execute(
                """
                select data_source, sample_size, result_json
                  from public.learning_analysis_runs
                 where id = %s
                """,
                (run_id,),
            )
            run_row = await cur.fetchone()
            assert run_row is not None
            assert run_row["data_source"] == "historical_discovery"
            assert run_row["sample_size"] == 4
            assert run_row["result_json"]["features_tested"] == 1

            await cur.execute(
                """
                select feature_name, status, direction_consistency
                  from public.learning_analysis_findings
                 where run_id = %s
                """,
                (run_id,),
            )
            finding = await cur.fetchone()
            assert finding is not None
            assert finding["feature_name"] == "entry_strategy_score"
            assert finding["status"] == "unscored"
        await conn.rollback()
    finally:
        await conn.close()

    cleanup = await AsyncConnection.connect(DATABASE_URL)
    try:
        async with cleanup.cursor() as cur:
            await cur.execute(
                "delete from public.learning_analysis_runs where id = %s",
                (run_id,),
            )
        await cleanup.commit()
    finally:
        await cleanup.close()



def test_entry_analysis_read_queries_execute_on_postgres() -> None:
    asyncio.run(_exercise_entry_read_queries())


async def _exercise_entry_read_queries() -> None:
    assert DATABASE_URL is not None
    repository = PostgresLearningAnalysisRepository(
        database_url=DATABASE_URL
    )

    observations = await repository.get_paper_observations(
        lineage=f"ci-missing-{uuid4()}",
    )
    assert observations == []

    history = await repository.get_signal_history(
        agent_id=uuid4(),
        symbol="BTC/USD",
        end=datetime.now(timezone.utc),
    )
    assert history == []



def test_paper_analysis_dataset_identity_is_idempotent() -> None:
    asyncio.run(_exercise_paper_analysis_dataset_identity())


async def _exercise_paper_analysis_dataset_identity() -> None:
    assert DATABASE_URL is not None
    repository = PostgresLearningAnalysisRepository(
        database_url=DATABASE_URL
    )
    token = uuid4().hex
    fingerprint = token + token
    lineage = f"ci-auto-{token}"
    result = {
        "analyzer_version": "learning-analyzer-v1.3",
        "analysis_policy_version": "descriptive-v1",
        "feature_registry_version": "decision-features-v1",
        "strategy_version": "ci-v1",
        "data_source": "paper",
        "lineage": lineage,
        "symbol": "BTC/USD",
        "observation_start": "2026-10-01T00:00:00+00:00",
        "observation_end": "2026-10-02T00:00:00+00:00",
        "sample_size": 2,
        "winner_count": 1,
        "loser_count": 1,
        "flat_count": 0,
        "windows_observed": 1,
        "features_tested": 0,
        "comparisons_performed": 0,
        "multiple_comparisons_method": "none_v1",
        "evidence_quality": "weak",
        "feature_findings": [],
    }

    first_id, first_created = (
        await repository.save_analysis_run_with_status(
            result=result,
            config_snapshot={"trigger": "ci"},
            dataset_fingerprint=fingerprint,
        )
    )
    second_id, second_created = (
        await repository.save_analysis_run_with_status(
            result=result,
            config_snapshot={"trigger": "ci"},
            dataset_fingerprint=fingerprint,
        )
    )

    assert first_created is True
    assert second_created is False
    assert second_id == first_id
    assert (
        await repository.get_paper_analysis_run_by_dataset(
            lineage=lineage,
            symbol="BTC/USD",
            analyzer_version=result["analyzer_version"],
            analysis_policy_version=result[
                "analysis_policy_version"
            ],
            feature_registry_version=result[
                "feature_registry_version"
            ],
            dataset_fingerprint=fingerprint,
        )
        == first_id
    )

    cleanup = await AsyncConnection.connect(DATABASE_URL)
    try:
        async with cleanup.cursor() as cur:
            await cur.execute(
                "delete from public.learning_analysis_runs where id = %s",
                (first_id,),
            )
        await cleanup.commit()
    finally:
        await cleanup.close()


def test_prospective_parent_epoch_database_is_immutable() -> None:
    """Runs only with TEST_DATABASE_URL, never against PAPER production."""
    asyncio.run(_exercise_prospective_parent_epoch())


async def _exercise_prospective_parent_epoch() -> None:
    assert DATABASE_URL is not None
    repo = PostgresLearningAnalysisRepository(database_url=DATABASE_URL)
    lineage = f"ci-prospective-{uuid4().hex}"
    symbol = "BTC/USD"

    first = await repo.get_or_create_paper_parent_epoch(
        lineage=lineage, symbol=symbol,
    )
    second = await repo.get_or_create_paper_parent_epoch(
        lineage=lineage, symbol=symbol,
    )
    assert first == second
    assert first.tzinfo is not None

    coverage = await repo.get_paper_parent_epoch_coverage(
        lineage=lineage, symbol=symbol, started_at=first,
    )
    assert coverage == {
        "closed_episodes": 0,
        "missing_outcomes": 0,
        "mismatched_outcomes": 0,
        "buy_missing_provenance": 0,
        "unlinked_fills": 0,
    }

    # A persisted start cannot be revised in either direction to
    # include/exclude trades after seeing their outcomes.
    conn = await AsyncConnection.connect(DATABASE_URL)
    try:
        with pytest.raises(Exception):
            async with conn.cursor() as cur:
                await cur.execute(
                    """
                    update public.paper_learning_parent_epochs
                       set started_at = started_at - interval '1 day'
                     where lineage = %s and symbol = %s
                    """,
                    (lineage, symbol),
                )
            await conn.commit()
    finally:
        await conn.rollback()
        await conn.close()

    assert await repo.get_or_create_paper_parent_epoch(
        lineage=lineage, symbol=symbol,
    ) == first

    # Structural incidents may freeze a *new* future epoch, but historical
    # epochs stay immutable and cannot be shifted backwards.
    newer, created = await repo.advance_paper_parent_epoch_after_missing_buy(
        lineage=lineage, symbol=symbol, expected_started_at=first,
    )
    assert created is True
    assert newer > first
    assert await repo.get_or_create_paper_parent_epoch(
        lineage=lineage, symbol=symbol,
    ) == newer
    same, created_again = await repo.advance_paper_parent_epoch_after_missing_buy(
        lineage=lineage, symbol=symbol, expected_started_at=first,
    )
    assert created_again is False
    assert same == newer


def test_prospective_epoch_audits_real_buy_decisions() -> None:
    """One incomplete BUY must block an otherwise clean prospective epoch."""
    asyncio.run(_exercise_prospective_buy_decision_audit())


async def _exercise_prospective_buy_decision_audit() -> None:
    assert DATABASE_URL is not None
    repo = PostgresLearningAnalysisRepository(database_url=DATABASE_URL)
    lineage = f"ci-audit-{uuid4().hex}"
    symbol = "AUDIT/USD"
    epoch = await repo.get_or_create_paper_parent_epoch(
        lineage=lineage, symbol=symbol,
    )
    agent_id = None
    conn = await AsyncConnection.connect(DATABASE_URL, row_factory=dict_row)
    try:
        async with conn.cursor() as cur:
            await cur.execute(
                """
                insert into public.agents (
                    lineage, model_provider, model_name,
                    birth_capital_usd, gross_equity_usd,
                    net_equity_usd, peak_net_equity_usd, genome
                )
                values (%s, 'test', 'test',
                        100, 100, 100, 100, '{}'::jsonb)
                returning id
                """,
                (lineage,),
            )
            agent_id = (await cur.fetchone())["id"]
            await cur.execute(
                """
                insert into public.agent_decisions (
                    agent_id, symbol, action,
                    strategy_snapshot, genome_fingerprint
                )
                values
                    (%s, %s, 'buy', '{}'::jsonb, null),
                    (%s, %s, 'buy',
                     '{"agent_genome":{"lineage":"ci"}}'::jsonb,
                     %s)
                """,
                (
                    agent_id, symbol, agent_id, symbol,
                    canonical_fingerprint({"lineage": "ci"}),
                ),
            )
        await conn.commit()

        targets = await repo.get_paper_parent_epoch_targets()
        assert {"lineage": lineage, "symbol": symbol} in targets

        audit = await repo.get_paper_parent_epoch_coverage(
            lineage=lineage, symbol=symbol, started_at=epoch,
        )
        assert audit == {
            "closed_episodes": 0,
            "missing_outcomes": 0,
            "mismatched_outcomes": 0,
            "buy_missing_provenance": 1,
            "unlinked_fills": 0,
        }
    finally:
        await conn.rollback()
        if agent_id is not None:
            async with conn.cursor() as cur:
                await cur.execute(
                    "delete from public.agents where id = %s",
                    (agent_id,),
                )
            await conn.commit()
        await conn.close()
