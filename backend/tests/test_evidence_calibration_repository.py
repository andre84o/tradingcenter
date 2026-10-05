import asyncio
import os
from uuid import UUID

import pytest
from psycopg import AsyncConnection, Error

from app.services.evidence_calibration import (
    build_calibration_result,
    evaluate_data_independence,
)
from app.services.evidence_calibration_repository import (
    PostgresEvidenceCalibrationRepository,
)


DATABASE_URL = os.getenv("TEST_DATABASE_URL")

EXPERIMENT_A = UUID(
    "41000000-0000-4000-8000-000000000001"
)
EXPERIMENT_B = UUID(
    "41000000-0000-4000-8000-000000000002"
)

pytestmark = pytest.mark.skipif(
    not DATABASE_URL,
    reason="TEST_DATABASE_URL is not configured",
)


def test_evidence_calibration_repository_lifecycle() -> None:
    asyncio.run(_exercise())


async def _insert_experiment(
    conn: AsyncConnection,
    *,
    experiment_id: UUID,
    name: str,
    start: str,
    end: str,
) -> None:
    async with conn.cursor() as cur:
        await cur.execute(
            """
            insert into public.research_experiments (
              id,
              name,
              experiment_type,
              status,
              symbol,
              lineage,
              strategy_type,
              mode,
              evaluation_start,
              evaluation_end,
              strategy_version,
              config_snapshot,
              summary
            )
            values (
              %s, %s, 'walk_forward', 'completed',
              'BTC/USD', 'ci-calibration',
              'deterministic', 'RESEARCH',
              %s::timestamptz, %s::timestamptz,
              'ci-strategy-v1',
              '{}'::jsonb,
              '{}'::jsonb
            )
            on conflict (id) do nothing
            """,
            (
                experiment_id,
                name,
                start,
                end,
            ),
        )


async def _exercise() -> None:
    assert DATABASE_URL is not None

    conn = await AsyncConnection.connect(
        DATABASE_URL
    )
    try:
        await _insert_experiment(
            conn,
            experiment_id=EXPERIMENT_A,
            name="CI calibration A",
            start="2020-01-01T00:00:00+00:00",
            end="2021-01-01T00:00:00+00:00",
        )
        await _insert_experiment(
            conn,
            experiment_id=EXPERIMENT_B,
            name="CI calibration B",
            start="2021-01-01T00:00:00+00:00",
            end="2022-01-01T00:00:00+00:00",
        )
        await conn.commit()
    finally:
        await conn.close()

    repository = (
        PostgresEvidenceCalibrationRepository(
            database_url=DATABASE_URL
        )
    )

    first, first_created = (
        await repository.register_experiment_usage(
            experiment_id=EXPERIMENT_A,
            usage_role="DISCOVERY",
        )
    )
    first_again, first_again_created = (
        await repository.register_experiment_usage(
            experiment_id=EXPERIMENT_A,
            usage_role="DISCOVERY",
        )
    )
    second, second_created = (
        await repository.register_experiment_usage(
            experiment_id=EXPERIMENT_B,
            usage_role="REPLICATION",
        )
    )

    assert first_created is True
    assert first_again_created is False
    assert first["id"] == first_again["id"]
    assert second_created is True

    evaluation_v1 = evaluate_data_independence(
        first,
        second,
    )
    saved_v1, saved_v1_created = (
        await repository.save_independence_evaluation(
            result=evaluation_v1
        )
    )
    saved_v1_again, saved_v1_again_created = (
        await repository.save_independence_evaluation(
            result=evaluation_v1
        )
    )

    assert saved_v1_created is True
    assert saved_v1_again_created is False
    assert saved_v1["id"] == saved_v1_again["id"]
    assert saved_v1["evaluation_sequence_number"] == 1
    assert saved_v1["previous_evaluation_id"] is None
    assert saved_v1["canonical_pair_key"] == (
        f"{first['id']}:{second['id']}"
    )

    evaluation_v2 = evaluate_data_independence(
        second,
        first,
        validator_version=(
            "data-independence-v2-test"
        ),
    )
    saved_v2, saved_v2_created = (
        await repository.save_independence_evaluation(
            result=evaluation_v2
        )
    )

    assert saved_v2_created is True
    assert saved_v2["evaluation_sequence_number"] == 2
    assert saved_v2["previous_evaluation_id"] == (
        saved_v1["id"]
    )
    assert saved_v2["canonical_pair_key"] == (
        saved_v1["canonical_pair_key"]
    )

    evidence_set, set_created = (
        await repository.create_evidence_set(
            purpose="CALIBRATION",
            policy_version="calibration-policy-v1",
            strategy_version="ci-strategy-v1",
            members=[
                {
                    "data_usage_id": first["id"],
                    "inclusion_status": "INCLUDED",
                },
                {
                    "data_usage_id": second["id"],
                    "inclusion_status": "INCLUDED",
                },
            ],
            independence_evaluation_ids=[
                saved_v2["id"]
            ],
        )
    )
    evidence_set_again, set_again_created = (
        await repository.create_evidence_set(
            purpose="CALIBRATION",
            policy_version="calibration-policy-v1",
            strategy_version="ci-strategy-v1",
            members=[
                {
                    "data_usage_id": second["id"],
                    "inclusion_status": "INCLUDED",
                },
                {
                    "data_usage_id": first["id"],
                    "inclusion_status": "INCLUDED",
                },
            ],
            independence_evaluation_ids=[
                saved_v2["id"]
            ],
        )
    )

    assert set_created is True
    assert set_again_created is False
    assert evidence_set["id"] == evidence_set_again["id"]
    assert len(
        evidence_set["evidence_set_fingerprint"]
    ) == 64
    assert evidence_set["status"] == "FROZEN"

    calibration = build_calibration_result(
        evidence_set_id=evidence_set["id"],
        evidence_set_fingerprint=(
            evidence_set[
                "evidence_set_fingerprint"
            ]
        ),
        evidence_sufficient=False,
    )
    saved_run, run_created = (
        await repository.save_calibration_run(
            result=calibration
        )
    )
    saved_run_again, run_again_created = (
        await repository.save_calibration_run(
            result=calibration
        )
    )

    assert run_created is True
    assert run_again_created is False
    assert saved_run["id"] == saved_run_again["id"]
    assert (
        saved_run["status"]
        == "INSUFFICIENT_EVIDENCE"
    )
    assert saved_run["policy_mutation_authority"] is False
    assert (
        saved_run[
            "promotion_policy_mutation_authority"
        ]
        is False
    )
    assert saved_run["paper_mutation_authority"] is False
    assert (
        saved_run["risk_guard_mutation_authority"]
        is False
    )
    assert saved_run["genome_mutation_authority"] is False
    assert saved_run["live_execution_authority"] is False

    frozen_conn = await AsyncConnection.connect(
        DATABASE_URL
    )
    try:
        with pytest.raises(Error):
            async with frozen_conn.cursor() as cur:
                await cur.execute(
                    """
                    insert into public.evidence_set_members (
                      evidence_set_id,
                      data_usage_id,
                      inclusion_status
                    )
                    values (%s, %s, 'INCLUDED')
                    """,
                    (
                        evidence_set["id"],
                        first["id"],
                    ),
                )
        await frozen_conn.rollback()
    finally:
        await frozen_conn.close()

    immutable_conn = await AsyncConnection.connect(
        DATABASE_URL
    )
    try:
        with pytest.raises(Error):
            async with immutable_conn.cursor() as cur:
                await cur.execute(
                    """
                    update public.data_independence_evaluations
                    set reason_code = 'tampered'
                    where id = %s
                    """,
                    (saved_v2["id"],),
                )
        await immutable_conn.rollback()
    finally:
        await immutable_conn.close()
