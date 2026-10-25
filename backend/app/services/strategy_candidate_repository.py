from __future__ import annotations

from contextlib import asynccontextmanager
from datetime import datetime
from decimal import Decimal
from typing import Any, AsyncIterator
from uuid import UUID

from psycopg import AsyncConnection
from psycopg.rows import dict_row
from psycopg.types.json import Jsonb

from app.services.strategy_names import name_strategy_best_effort


def _candidate_json_safe(value: Any) -> Any:
    """Make persisted candidate evidence JSON-safe without changing inputs.

    Financial Decimals are represented as lossless strings, matching existing
    research persistence. Unknown object types still fail closed.
    """
    if isinstance(value, Decimal):
        return str(value)
    if isinstance(value, UUID):
        return str(value)
    if isinstance(value, datetime):
        return value.isoformat()
    if isinstance(value, (list, tuple)):
        return [_candidate_json_safe(item) for item in value]
    if isinstance(value, dict):
        return {
            str(key): _candidate_json_safe(item)
            for key, item in value.items()
        }
    return value


class StrategyCandidateRepositoryError(RuntimeError):
    pass


class PostgresStrategyCandidateRepository:
    def __init__(self, *, database_url: str) -> None:
        if not database_url:
            raise ValueError(
                "DATABASE_URL is required for strategy candidates"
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

    async def get_candidate(
        self,
        *,
        candidate_id: UUID,
    ) -> dict[str, Any] | None:
        try:
            async with self._connection() as conn:
                async with conn.cursor() as cur:
                    await cur.execute(
                        """
                        select *
                          from public.strategy_candidates
                         where id = %s
                         limit 1
                        """,
                        (candidate_id,),
                    )
                    row = await cur.fetchone()
                    return dict(row) if row is not None else None
        except Exception as exc:
            raise StrategyCandidateRepositoryError(
                f"Strategy candidate lookup failed: {exc}"
            ) from exc

    async def list_parked_short_side_candidates(
        self, *, limit: int = 500
    ) -> list[dict[str, Any]]:
        """Candidates parked for short-side execution (migration 099),
        newest first; read-only (B1 derivation)."""
        try:
            async with self._connection() as conn:
                async with conn.cursor() as cur:
                    await cur.execute(
                        """
                        select *
                          from public.strategy_candidates
                         where status = 'needs_feature'
                           and validation_summary #>> '{feature_gap,feature}'
                               = 'short_side_execution'
                         order by created_at desc, id desc
                         limit %s
                        """,
                        (limit,),
                    )
                    return [dict(row) for row in await cur.fetchall()]
        except Exception as exc:
            raise StrategyCandidateRepositoryError(
                f"Parked short-side candidate lookup failed: {exc}"
            ) from exc

    async def create_manual_research_candidate(
        self,
        *,
        candidate_id: UUID,
        design_fingerprint: str,
        title: str,
        strategy_type: str,
        lineage: str,
        hypothesis: dict[str, Any],
        evidence: dict[str, Any],
        genome: dict[str, Any],
    ) -> tuple[dict[str, Any], bool]:
        fingerprint = str(design_fingerprint or "").strip()
        if not fingerprint:
            raise ValueError(
                "Manual research candidate requires design_fingerprint"
            )
        if (
            str(
                evidence.get("manual_design_fingerprint")
                or ""
            )
            != fingerprint
        ):
            raise ValueError(
                "Manual research candidate evidence fingerprint mismatch"
            )

        try:
            async with self._connection() as conn:
                async with conn.cursor() as cur:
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
                          from public.strategy_candidates
                         where origin_type = 'manual'
                           and evidence->>'manual_design_fingerprint' = %s
                         order by created_at asc, id asc
                         limit 1
                        """,
                        (fingerprint,),
                    )
                    existing = await cur.fetchone()
                    if existing is not None:
                        return dict(existing), False

                    await cur.execute(
                        """
                        insert into public.strategy_candidates (
                            id,
                            origin_type,
                            research_source_id,
                            title,
                            strategy_type,
                            lineage,
                            hypothesis,
                            genome,
                            evidence,
                            status
                        )
                        values (
                            %s,
                            'manual',
                            null,
                            %s,
                            %s,
                            %s,
                            %s,
                            %s,
                            %s,
                            'draft'
                        )
                        returning *
                        """,
                        (
                            candidate_id,
                            title,
                            strategy_type,
                            lineage,
                            Jsonb(hypothesis),
                            Jsonb(genome),
                            Jsonb(evidence),
                        ),
                    )
                    row = await cur.fetchone()
                    if row is None:
                        raise StrategyCandidateRepositoryError(
                            "Manual research strategy candidate insert returned no row"
                        )
                    await name_strategy_best_effort(conn, row["id"])
                    await cur.execute(
                        "select * from public.strategy_candidates where id = %s",
                        (row["id"],),
                    )
                    return dict(await cur.fetchone() or row), True
        except StrategyCandidateRepositoryError:
            raise
        except Exception as exc:
            raise StrategyCandidateRepositoryError(
                "Manual research candidate persistence failed: "
                f"{exc}"
            ) from exc

    async def create_post_trade_candidate(
        self,
        *,
        candidate_id: UUID,
        source_analysis_run_id: UUID,
        title: str,
        strategy_type: str | None,
        lineage: str | None,
        hypothesis: dict[str, Any],
        evidence: dict[str, Any],
        genome: dict[str, Any] | None = None,
    ) -> tuple[dict[str, Any], bool]:
        try:
            async with self._connection() as conn:
                async with conn.cursor() as cur:
                    # Serialize creation per analysis run so repeated or
                    # concurrent analyzer invocations cannot fan out duplicate
                    # post-trade candidates without requiring a schema change.
                    await cur.execute(
                        """
                        select pg_advisory_xact_lock(
                            hashtextextended(%s, 0)
                        )
                        """,
                        (str(source_analysis_run_id),),
                    )
                    await cur.execute(
                        """
                        select *
                          from public.strategy_candidates
                         where origin_type = 'post_trade'
                           and evidence->>'source_analysis_run_id' = %s
                         order by created_at asc, id asc
                         limit 1
                        """,
                        (str(source_analysis_run_id),),
                    )
                    existing = await cur.fetchone()
                    if existing is not None:
                        return dict(existing), False

                    await cur.execute(
                        """
                        insert into public.strategy_candidates (
                            id,
                            origin_type,
                            research_source_id,
                            title,
                            strategy_type,
                            lineage,
                            hypothesis,
                            genome,
                            evidence,
                            status
                        )
                        values (
                            %s,
                            'post_trade',
                            null,
                            %s,
                            %s,
                            %s,
                            %s,
                            %s,
                            %s,
                            'draft'
                        )
                        returning *
                        """,
                        (
                            candidate_id,
                            title,
                            strategy_type,
                            lineage,
                            Jsonb(_candidate_json_safe(hypothesis)),
                            Jsonb(_candidate_json_safe(genome or {})),
                            Jsonb(_candidate_json_safe(evidence)),
                        ),
                    )
                    row = await cur.fetchone()
                    if row is None:
                        raise StrategyCandidateRepositoryError(
                            "Post-trade strategy candidate insert returned no row"
                        )
                    await name_strategy_best_effort(conn, row["id"])
                    await cur.execute(
                        "select * from public.strategy_candidates where id = %s",
                        (row["id"],),
                    )
                    return dict(await cur.fetchone() or row), True
        except StrategyCandidateRepositoryError:
            raise
        except Exception as exc:
            raise StrategyCandidateRepositoryError(
                f"Post-trade strategy candidate persistence failed: {exc}"
            ) from exc

    async def create_advisor_candidate(
        self,
        *,
        candidate_id: UUID,
        hypothesis_identity_fingerprint: str,
        title: str,
        strategy_type: str | None,
        lineage: str | None,
        hypothesis: dict[str, Any],
        evidence: dict[str, Any],
        genome: dict[str, Any] | None = None,
    ) -> tuple[dict[str, Any], bool]:
        """Persist one operator-queued advisor proposal as a post_trade candidate.

        Idempotent on the parameter hypothesis identity: a second queue
        request for the same lineage/parent/parameter/direction returns the
        existing row instead of fanning out duplicates.
        """

        try:
            async with self._connection() as conn:
                async with conn.cursor() as cur:
                    await cur.execute(
                        """
                        select pg_advisory_xact_lock(
                            hashtextextended(%s, 0)
                        )
                        """,
                        ("advisor-candidate:" + hypothesis_identity_fingerprint,),
                    )
                    await cur.execute(
                        """
                        select *
                          from public.strategy_candidates
                         where origin_type = 'post_trade'
                           and hypothesis->'autonomous_evolution'
                               ->>'hypothesis_identity_fingerprint' = %s
                         order by created_at asc, id asc
                         limit 1
                        """,
                        (hypothesis_identity_fingerprint,),
                    )
                    existing = await cur.fetchone()
                    if existing is not None:
                        return dict(existing), False

                    await cur.execute(
                        """
                        insert into public.strategy_candidates (
                            id, origin_type, research_source_id, title,
                            strategy_type, lineage, hypothesis, genome,
                            evidence, status
                        )
                        values (%s, 'post_trade', null, %s, %s, %s, %s, %s, %s, 'draft')
                        returning *
                        """,
                        (
                            candidate_id,
                            title,
                            strategy_type,
                            lineage,
                            Jsonb(hypothesis),
                            Jsonb(genome or {}),
                            Jsonb(evidence),
                        ),
                    )
                    row = await cur.fetchone()
                    if row is None:
                        raise StrategyCandidateRepositoryError(
                            "Advisor strategy candidate insert returned no row"
                        )
                    await name_strategy_best_effort(conn, row["id"])
                    await cur.execute(
                        "select * from public.strategy_candidates where id = %s",
                        (row["id"],),
                    )
                    return dict(await cur.fetchone() or row), True
        except StrategyCandidateRepositoryError:
            raise
        except Exception as exc:
            raise StrategyCandidateRepositoryError(
                f"Advisor strategy candidate persistence failed: {exc}"
            ) from exc

    async def update_candidate_status(
        self,
        *,
        candidate_id: UUID,
        status: str,
        validation_summary: dict[str, Any] | None = None,
    ) -> dict[str, Any] | None:
        """Advance an autonomous post-trade candidate's research status.

        Only post_trade candidates can be moved here, and a candidate that
        already became a Challenger/promoted/archived row is never moved
        backwards.
        """

        if status not in {
            "walk_forward",
            "validated",
            "rejected",
            "challenger",
            "archived",
        }:
            raise ValueError(f"Unsupported candidate status: {status}")
        try:
            async with self._connection() as conn:
                async with conn.cursor() as cur:
                    await cur.execute(
                        """
                        update public.strategy_candidates
                           set status = %s,
                               validation_summary = coalesce(
                                 %s,
                                 validation_summary
                               ),
                               updated_at = now()
                         where id = %s
                           and origin_type = 'post_trade'
                           and status not in (
                             'challenger',
                             'promoted',
                             'archived'
                           )
                        returning *
                        """,
                        (
                            status,
                            (
                                Jsonb(validation_summary)
                                if validation_summary is not None
                                else None
                            ),
                            candidate_id,
                        ),
                    )
                    row = await cur.fetchone()
                    return dict(row) if row is not None else None
        except Exception as exc:
            raise StrategyCandidateRepositoryError(
                f"Strategy candidate status update failed: {exc}"
            ) from exc
