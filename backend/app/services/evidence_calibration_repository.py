from __future__ import annotations

from contextlib import asynccontextmanager
from typing import Any, AsyncIterator
from uuid import UUID, uuid4

from psycopg import AsyncConnection
from psycopg.rows import dict_row
from psycopg.types.json import Jsonb

from app.services.evidence_calibration import (
    EvidenceCalibrationError,
    build_evidence_set_manifest,
)


class EvidenceCalibrationRepositoryError(
    RuntimeError
):
    pass


class PostgresEvidenceCalibrationRepository:
    def __init__(self, *, database_url: str) -> None:
        if not database_url:
            raise ValueError(
                "DATABASE_URL is required for "
                "evidence calibration"
            )
        self.database_url = database_url

    @asynccontextmanager
    async def _connection(
        self,
    ) -> AsyncIterator[AsyncConnection]:
        conn = await AsyncConnection.connect(
            self.database_url,
            row_factory=dict_row,
        )
        try:
            yield conn
            await conn.commit()
        except Exception:
            await conn.rollback()
            raise
        finally:
            await conn.close()

    async def register_experiment_usage(
        self,
        *,
        experiment_id: UUID,
        usage_role: str,
        data_source: str = (
            "historical_research"
        ),
        strategy_version_id: (
            UUID | None
        ) = None,
        period_start=None,
        period_end=None,
        provenance: (
            dict[str, Any] | None
        ) = None,
    ) -> tuple[dict[str, Any], bool]:
        normalized_role = usage_role.upper()
        try:
            async with self._connection() as conn:
                async with conn.cursor() as cur:
                    await cur.execute(
                        """
                        select
                          id,
                          symbol,
                          evaluation_start,
                          evaluation_end
                        from public.research_experiments
                        where id = %s
                        """,
                        (experiment_id,),
                    )
                    experiment = await cur.fetchone()
                    if experiment is None:
                        raise (
                            EvidenceCalibrationRepositoryError(
                                "Research experiment not found"
                            )
                        )

                    start = (
                        period_start
                        or experiment[
                            "evaluation_start"
                        ]
                    )
                    end = (
                        period_end
                        or experiment[
                            "evaluation_end"
                        ]
                    )
                    await cur.execute(
                        """
                        insert into public.research_data_usage (
                          experiment_id,
                          strategy_version_id,
                          symbol,
                          data_source,
                          period_start,
                          period_end,
                          usage_role,
                          provenance
                        )
                        values (
                          %s, %s, %s, %s,
                          %s, %s, %s, %s
                        )
                        on conflict (
                          experiment_id,
                          symbol,
                          data_source,
                          period_start,
                          period_end,
                          usage_role
                        )
                        do nothing
                        returning *
                        """,
                        (
                            experiment_id,
                            strategy_version_id,
                            experiment["symbol"],
                            data_source,
                            start,
                            end,
                            normalized_role,
                            Jsonb(
                                provenance or {}
                            ),
                        ),
                    )
                    row = await cur.fetchone()
                    if row is not None:
                        return dict(row), True

                    await cur.execute(
                        """
                        select *
                        from public.research_data_usage
                        where experiment_id = %s
                          and symbol = %s
                          and data_source = %s
                          and period_start = %s
                          and period_end = %s
                          and usage_role = %s
                        limit 1
                        """,
                        (
                            experiment_id,
                            experiment["symbol"],
                            data_source,
                            start,
                            end,
                            normalized_role,
                        ),
                    )
                    existing = await cur.fetchone()
                    if existing is None:
                        raise (
                            EvidenceCalibrationRepositoryError(
                                "Idempotent data usage "
                                "insert found no row"
                            )
                        )
                    if (
                        strategy_version_id
                        is not None
                        and existing[
                            "strategy_version_id"
                        ]
                        != strategy_version_id
                    ):
                        raise (
                            EvidenceCalibrationRepositoryError(
                                "Existing data usage has "
                                "different strategy_version_id"
                            )
                        )
                    return dict(existing), False
        except EvidenceCalibrationRepositoryError:
            raise
        except Exception as exc:
            raise EvidenceCalibrationRepositoryError(
                f"Data usage registration failed: {exc}"
            ) from exc

    async def get_data_usage(
        self,
        *,
        data_usage_id: int,
    ) -> dict[str, Any] | None:
        try:
            async with self._connection() as conn:
                async with conn.cursor() as cur:
                    await cur.execute(
                        """
                        select *
                        from public.research_data_usage
                        where id = %s
                        """,
                        (data_usage_id,),
                    )
                    row = await cur.fetchone()
                    return (
                        dict(row)
                        if row is not None
                        else None
                    )
        except Exception as exc:
            raise EvidenceCalibrationRepositoryError(
                f"Data usage read failed: {exc}"
            ) from exc

    async def list_data_usage(
        self,
        *,
        symbol: str | None = None,
        experiment_id: UUID | None = None,
    ) -> list[dict[str, Any]]:
        clauses = ["true"]
        params: list[Any] = []
        if symbol is not None:
            clauses.append("symbol = %s")
            params.append(symbol)
        if experiment_id is not None:
            clauses.append(
                "experiment_id = %s"
            )
            params.append(experiment_id)
        query = f"""
            select *
            from public.research_data_usage
            where {" and ".join(clauses)}
            order by created_at, id
        """
        try:
            async with self._connection() as conn:
                async with conn.cursor() as cur:
                    await cur.execute(
                        query,
                        tuple(params),
                    )
                    return [
                        dict(row)
                        for row in await cur.fetchall()
                    ]
        except Exception as exc:
            raise EvidenceCalibrationRepositoryError(
                f"Data usage listing failed: {exc}"
            ) from exc

    async def save_independence_evaluation(
        self,
        *,
        result: dict[str, Any],
    ) -> tuple[dict[str, Any], bool]:
        subject_id = int(
            result["subject_data_usage_id"]
        )
        reference_id = int(
            result["reference_data_usage_id"]
        )
        if subject_id >= reference_id:
            raise EvidenceCalibrationRepositoryError(
                "Independence evaluation must "
                "use canonical data-usage id order"
            )
        try:
            async with self._connection() as conn:
                async with conn.cursor() as cur:
                    await cur.execute(
                        """
                        insert into public.data_independence_evaluations (
                          subject_data_usage_id,
                          reference_data_usage_id,
                          canonical_pair_key,
                          evaluation_sequence_number,
                          previous_evaluation_id,
                          validator_version,
                          relation,
                          overlap_start,
                          overlap_end,
                          overlap_duration_seconds,
                          overlap_pct,
                          independence_result,
                          reason_code,
                          reason_details
                        )
                        values (
                          %s, %s, %s, 1, null,
                          %s, %s, %s, %s, %s,
                          %s, %s, %s, %s
                        )
                        on conflict (
                          canonical_pair_key,
                          validator_version
                        )
                        do nothing
                        returning *
                        """,
                        (
                            subject_id,
                            reference_id,
                            result[
                                "canonical_pair_key"
                            ],
                            result[
                                "validator_version"
                            ],
                            result["relation"],
                            result["overlap_start"],
                            result["overlap_end"],
                            result[
                                "overlap_duration_seconds"
                            ],
                            result["overlap_pct"],
                            result[
                                "independence_result"
                            ],
                            result["reason_code"],
                            Jsonb(
                                result.get(
                                    "reason_details"
                                )
                                or {}
                            ),
                        ),
                    )
                    row = await cur.fetchone()
                    if row is not None:
                        return dict(row), True

                    await cur.execute(
                        """
                        select *
                        from public.data_independence_evaluations
                        where canonical_pair_key = %s
                          and validator_version = %s
                        limit 1
                        """,
                        (
                            result[
                                "canonical_pair_key"
                            ],
                            result[
                                "validator_version"
                            ],
                        ),
                    )
                    existing = await cur.fetchone()
                    if existing is None:
                        raise (
                            EvidenceCalibrationRepositoryError(
                                "Idempotent independence "
                                "insert found no row"
                            )
                        )
                    return dict(existing), False
        except EvidenceCalibrationRepositoryError:
            raise
        except Exception as exc:
            raise EvidenceCalibrationRepositoryError(
                "Independence evaluation "
                f"persistence failed: {exc}"
            ) from exc

    async def create_evidence_set(
        self,
        *,
        purpose: str,
        policy_version: str,
        strategy_version: str,
        members: list[dict[str, Any]],
        independence_evaluation_ids: (
            list[int] | None
        ) = None,
    ) -> tuple[dict[str, Any], bool]:
        if not members:
            raise EvidenceCalibrationRepositoryError(
                "Evidence set requires at least "
                "one member"
            )
        evaluation_ids = sorted(
            {
                int(value)
                for value in (
                    independence_evaluation_ids
                    or []
                )
            }
        )
        usage_ids = [
            int(item["data_usage_id"])
            for item in members
        ]
        if len(set(usage_ids)) != len(usage_ids):
            raise EvidenceCalibrationRepositoryError(
                "Evidence set contains duplicate "
                "data_usage_id"
            )

        try:
            async with self._connection() as conn:
                async with conn.cursor() as cur:
                    await cur.execute(
                        """
                        select *
                        from public.research_data_usage
                        where id = any(%s)
                        order by id
                        """,
                        (usage_ids,),
                    )
                    usage_rows = [
                        dict(row)
                        for row in await cur.fetchall()
                    ]
                    if len(usage_rows) != len(
                        usage_ids
                    ):
                        raise (
                            EvidenceCalibrationRepositoryError(
                                "Evidence set references "
                                "unknown data usage"
                            )
                        )
                    usage_by_id = {
                        int(row["id"]): row
                        for row in usage_rows
                    }

                    evaluation_rows: (
                        list[dict[str, Any]]
                    ) = []
                    if evaluation_ids:
                        await cur.execute(
                            """
                            select *
                            from public.data_independence_evaluations
                            where id = any(%s)
                            order by id
                            """,
                            (evaluation_ids,),
                        )
                        evaluation_rows = [
                            dict(row)
                            for row in await cur.fetchall()
                        ]
                        if len(
                            evaluation_rows
                        ) != len(evaluation_ids):
                            raise (
                                EvidenceCalibrationRepositoryError(
                                    "Evidence set references "
                                    "unknown independence "
                                    "evaluation"
                                )
                            )

                    manifest_members = []
                    for item in members:
                        data_usage_id = int(
                            item["data_usage_id"]
                        )
                        manifest_members.append(
                            {
                                "data_usage": (
                                    usage_by_id[
                                        data_usage_id
                                    ]
                                ),
                                "inclusion_status": (
                                    item[
                                        "inclusion_status"
                                    ]
                                ),
                                "exclusion_reason": (
                                    item.get(
                                        "exclusion_reason"
                                    )
                                ),
                            }
                        )

                    try:
                        (
                            manifest,
                            fingerprint,
                        ) = build_evidence_set_manifest(
                            purpose=purpose,
                            policy_version=(
                                policy_version
                            ),
                            strategy_version=(
                                strategy_version
                            ),
                            members=(
                                manifest_members
                            ),
                            independence_evaluations=(
                                evaluation_rows
                            ),
                        )
                    except (
                        EvidenceCalibrationError
                    ) as exc:
                        raise (
                            EvidenceCalibrationRepositoryError(
                                str(exc)
                            )
                        ) from exc

                    await cur.execute(
                        """
                        select pg_advisory_xact_lock(
                          hashtextextended(%s, 0)
                        )
                        """,
                        (fingerprint,),
                    )
                    await cur.execute(
                        """
                        select *
                        from public.evidence_sets
                        where evidence_set_fingerprint = %s
                        limit 1
                        """,
                        (fingerprint,),
                    )
                    existing = await cur.fetchone()
                    if existing is not None:
                        return dict(existing), False

                    evidence_set_id = uuid4()
                    for item in members:
                        await cur.execute(
                            """
                            insert into public.evidence_set_members (
                              evidence_set_id,
                              data_usage_id,
                              inclusion_status,
                              exclusion_reason
                            )
                            values (%s, %s, %s, %s)
                            """,
                            (
                                evidence_set_id,
                                int(
                                    item[
                                        "data_usage_id"
                                    ]
                                ),
                                str(
                                    item[
                                        "inclusion_status"
                                    ]
                                ).upper(),
                                item.get(
                                    "exclusion_reason"
                                ),
                            ),
                        )

                    for evaluation_id in evaluation_ids:
                        await cur.execute(
                            """
                            insert into public.evidence_set_independence_evaluations (
                              evidence_set_id,
                              independence_evaluation_id
                            )
                            values (%s, %s)
                            """,
                            (
                                evidence_set_id,
                                evaluation_id,
                            ),
                        )

                    await cur.execute(
                        """
                        insert into public.evidence_sets (
                          id,
                          purpose,
                          policy_version,
                          strategy_version,
                          evidence_set_fingerprint,
                          status,
                          member_count,
                          independence_evaluation_count,
                          manifest
                        )
                        values (
                          %s, %s, %s, %s, %s,
                          'FROZEN', %s, %s, %s
                        )
                        returning *
                        """,
                        (
                            evidence_set_id,
                            purpose.upper(),
                            policy_version,
                            strategy_version,
                            fingerprint,
                            len(members),
                            len(evaluation_ids),
                            Jsonb(manifest),
                        ),
                    )
                    row = await cur.fetchone()
                    if row is None:
                        raise (
                            EvidenceCalibrationRepositoryError(
                                "Evidence set insert "
                                "returned no row"
                            )
                        )
                    return dict(row), True
        except EvidenceCalibrationRepositoryError:
            raise
        except Exception as exc:
            raise EvidenceCalibrationRepositoryError(
                f"Evidence set persistence failed: {exc}"
            ) from exc

    async def get_evidence_set(
        self,
        *,
        evidence_set_id: UUID,
    ) -> dict[str, Any] | None:
        try:
            async with self._connection() as conn:
                async with conn.cursor() as cur:
                    await cur.execute(
                        """
                        select *
                        from public.evidence_sets
                        where id = %s
                        """,
                        (evidence_set_id,),
                    )
                    row = await cur.fetchone()
                    return (
                        dict(row)
                        if row is not None
                        else None
                    )
        except Exception as exc:
            raise EvidenceCalibrationRepositoryError(
                f"Evidence set read failed: {exc}"
            ) from exc

    async def save_calibration_run(
        self,
        *,
        result: dict[str, Any],
    ) -> tuple[dict[str, Any], bool]:
        try:
            evidence_set_id = UUID(
                str(result["evidence_set_id"])
            )
        except (KeyError, ValueError) as exc:
            raise EvidenceCalibrationRepositoryError(
                "Calibration result requires "
                "evidence_set_id"
            ) from exc

        try:
            async with self._connection() as conn:
                async with conn.cursor() as cur:
                    await cur.execute(
                        """
                        insert into public.calibration_runs (
                          evidence_set_id,
                          evidence_set_fingerprint,
                          calibration_version,
                          status,
                          evidence_sufficient,
                          stability_assessed,
                          thresholds_stable,
                          candidate_thresholds,
                          stability_metrics,
                          result_snapshot,
                          policy_mutation_authority,
                          promotion_policy_mutation_authority,
                          paper_mutation_authority,
                          risk_guard_mutation_authority,
                          genome_mutation_authority,
                          live_execution_authority
                        )
                        values (
                          %s, %s, %s, %s, %s,
                          %s, %s, %s, %s, %s,
                          false, false, false, false,
                          false, false
                        )
                        on conflict (
                          evidence_set_id,
                          calibration_version,
                          evidence_set_fingerprint
                        )
                        do nothing
                        returning *
                        """,
                        (
                            evidence_set_id,
                            result[
                                "evidence_set_fingerprint"
                            ],
                            result[
                                "calibration_version"
                            ],
                            result["status"],
                            result[
                                "evidence_sufficient"
                            ],
                            result[
                                "stability_assessed"
                            ],
                            result[
                                "thresholds_stable"
                            ],
                            Jsonb(
                                result.get(
                                    "candidate_thresholds"
                                )
                                or {}
                            ),
                            Jsonb(
                                result.get(
                                    "stability_metrics"
                                )
                                or {}
                            ),
                            Jsonb(
                                result.get(
                                    "result_snapshot"
                                )
                                or {}
                            ),
                        ),
                    )
                    row = await cur.fetchone()
                    if row is not None:
                        return dict(row), True

                    await cur.execute(
                        """
                        select *
                        from public.calibration_runs
                        where evidence_set_id = %s
                          and calibration_version = %s
                          and evidence_set_fingerprint = %s
                        limit 1
                        """,
                        (
                            evidence_set_id,
                            result[
                                "calibration_version"
                            ],
                            result[
                                "evidence_set_fingerprint"
                            ],
                        ),
                    )
                    existing = await cur.fetchone()
                    if existing is None:
                        raise (
                            EvidenceCalibrationRepositoryError(
                                "Idempotent calibration "
                                "insert found no row"
                            )
                        )
                    return dict(existing), False
        except EvidenceCalibrationRepositoryError:
            raise
        except Exception as exc:
            raise EvidenceCalibrationRepositoryError(
                f"Calibration persistence failed: {exc}"
            ) from exc
