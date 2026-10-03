import asyncio
import os
from uuid import UUID

import pytest
from psycopg import AsyncConnection

from app.services.evidence_policy_repository import (
    PostgresEvidencePolicyRepository,
)


DATABASE_URL = os.getenv("TEST_DATABASE_URL")
RUN_ID = UUID("77777777-7777-4777-8777-777777777777")

pytestmark = pytest.mark.skipif(
    not DATABASE_URL,
    reason="TEST_DATABASE_URL is not configured",
)


def test_evidence_policy_repository_is_idempotent() -> None:
    asyncio.run(_exercise())


async def _exercise() -> None:
    assert DATABASE_URL is not None

    conn = await AsyncConnection.connect(DATABASE_URL)
    try:
        async with conn.cursor() as cur:
            await cur.execute(
                """
                insert into public.learning_analysis_runs (
                    id,
                    analyzer_version,
                    analysis_policy_version,
                    feature_registry_version,
                    strategy_version,
                    data_source,
                    lineage,
                    symbol,
                    sample_size,
                    features_tested,
                    comparisons_performed,
                    multiple_comparisons_method,
                    evidence_quality,
                    config_snapshot,
                    result_json
                )
                values (
                    %s,
                    'learning-analyzer-v1',
                    'descriptive-v1',
                    'decision-features-v1',
                    'ci-v1',
                    'historical_discovery',
                    'ci',
                    'BTC/USD',
                    4,
                    1,
                    1,
                    'none_v1',
                    'weak',
                    '{}'::jsonb,
                    '{}'::jsonb
                )
                on conflict (id) do nothing
                """,
                (RUN_ID,),
            )
        await conn.commit()
    finally:
        await conn.close()

    repository = PostgresEvidencePolicyRepository(
        database_url=DATABASE_URL
    )
    result = {
        "learning_analysis_run_id": str(RUN_ID),
        "evidence_policy_version": "evidence-policy-v1",
        "evidence_set_fingerprint": "b" * 64,
        "status": "NOT_ENOUGH_EVIDENCE",
        "lineage": "ci",
        "strategy_version": "ci-v1",
        "primary_symbol": "BTC/USD",
        "analysis_run_ids": [str(RUN_ID)],
        "policy_snapshot": {
            "strategy_mutation_authority": False,
        },
        "result_json": {
            "reasons": [
                {
                    "code": "same_symbol_replication_missing",
                    "message": "No replication yet.",
                }
            ]
        },
    }

    first_id, first_created = await repository.save_evaluation(
        result=result
    )
    second_id, second_created = await repository.save_evaluation(
        result=result
    )

    assert first_created is True
    assert second_created is False
    assert first_id == second_id

    latest = await repository.get_latest_evaluation(
        learning_analysis_run_id=RUN_ID
    )
    assert latest is not None
    assert str(latest["id"]) == first_id
    assert latest["status"] == "NOT_ENOUGH_EVIDENCE"
    assert latest["evidence_set_fingerprint"] == "b" * 64
