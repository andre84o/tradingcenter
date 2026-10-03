from __future__ import annotations

from contextlib import asynccontextmanager
from typing import Any, AsyncIterator
from uuid import UUID

from psycopg import AsyncConnection
from psycopg.rows import dict_row
from psycopg.types.json import Jsonb


class EvidencePolicyRepositoryError(RuntimeError):
    pass


class PostgresEvidencePolicyRepository:
    def __init__(self, *, database_url: str) -> None:
        if not database_url:
            raise ValueError("DATABASE_URL is required for evidence policy")
        self.database_url = database_url

    @asynccontextmanager
    async def _connection(self) -> AsyncIterator[AsyncConnection]:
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

    async def get_latest_evaluation(
        self,
        *,
        learning_analysis_run_id: UUID,
    ) -> dict[str, Any] | None:
        try:
            async with self._connection() as conn:
                async with conn.cursor() as cur:
                    await cur.execute(
                        """
                        select
                            id,
                            created_at,
                            learning_analysis_run_id,
                            evidence_policy_version,
                            evidence_set_fingerprint,
                            status,
                            lineage,
                            strategy_version,
                            primary_symbol,
                            analysis_run_ids,
                            policy_snapshot,
                            result_json
                          from public.learning_evidence_policy_evaluations
                         where learning_analysis_run_id = %s
                         order by created_at desc, id desc
                         limit 1
                        """,
                        (learning_analysis_run_id,),
                    )
                    row = await cur.fetchone()
                    return dict(row) if row is not None else None
        except Exception as exc:
            raise EvidencePolicyRepositoryError(
                f"Evidence policy read failed: {exc}"
            ) from exc

    async def save_evaluation(
        self,
        *,
        result: dict[str, Any],
    ) -> tuple[str, bool]:
        run_id = UUID(str(result["learning_analysis_run_id"]))
        try:
            async with self._connection() as conn:
                async with conn.cursor() as cur:
                    await cur.execute(
                        """
                        insert into public.learning_evidence_policy_evaluations (
                            learning_analysis_run_id,
                            evidence_policy_version,
                            evidence_set_fingerprint,
                            status,
                            lineage,
                            strategy_version,
                            primary_symbol,
                            analysis_run_ids,
                            policy_snapshot,
                            result_json
                        )
                        values (
                            %s, %s, %s, %s, %s,
                            %s, %s, %s, %s, %s
                        )
                        on conflict (
                            learning_analysis_run_id,
                            evidence_policy_version,
                            evidence_set_fingerprint
                        )
                        do nothing
                        returning id
                        """,
                        (
                            run_id,
                            result["evidence_policy_version"],
                            result["evidence_set_fingerprint"],
                            result["status"],
                            result.get("lineage"),
                            result.get("strategy_version"),
                            result.get("primary_symbol"),
                            Jsonb(result.get("analysis_run_ids") or []),
                            Jsonb(result.get("policy_snapshot") or {}),
                            Jsonb(result),
                        ),
                    )
                    row = await cur.fetchone()
                    created = row is not None
                    if row is None:
                        await cur.execute(
                            """
                            select id
                              from public.learning_evidence_policy_evaluations
                             where learning_analysis_run_id = %s
                               and evidence_policy_version = %s
                               and evidence_set_fingerprint = %s
                             limit 1
                            """,
                            (
                                run_id,
                                result["evidence_policy_version"],
                                result["evidence_set_fingerprint"],
                            ),
                        )
                        row = await cur.fetchone()
                        if row is None:
                            raise EvidencePolicyRepositoryError(
                                "Idempotent evidence policy insert found "
                                "no existing evaluation"
                            )
                    return str(row["id"]), created
        except EvidencePolicyRepositoryError:
            raise
        except Exception as exc:
            raise EvidencePolicyRepositoryError(
                f"Evidence policy write failed: {exc}"
            ) from exc
