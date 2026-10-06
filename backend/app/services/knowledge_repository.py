from __future__ import annotations

from contextlib import asynccontextmanager
from typing import Any, AsyncIterator

from psycopg import AsyncConnection
from psycopg.rows import dict_row
from psycopg.types.json import Jsonb

from app.services.knowledge_bank import to_json_compatible


class KnowledgeRepositoryError(RuntimeError):
    pass


class PostgresKnowledgeRepository:
    def __init__(self, *, database_url: str) -> None:
        if not database_url:
            raise ValueError("DATABASE_URL is required for knowledge bank")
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

    async def project_items(
        self,
        *,
        run_key: str,
        projector_name: str,
        projector_version: str,
        source_kind: str,
        source_id: str,
        source_fingerprint: str,
        items: list[dict[str, Any]],
    ) -> dict[str, Any]:
        try:
            async with self._connection() as conn:
                async with conn.cursor() as cur:
                    await cur.execute(
                        """
                        insert into public.knowledge_projection_runs (
                            run_key,
                            projector_name,
                            projector_version,
                            source_kind,
                            source_id,
                            source_fingerprint
                        )
                        values (%s, %s, %s, %s, %s, %s)
                        on conflict (run_key) do nothing
                        returning id, status, item_count
                        """,
                        (
                            run_key,
                            projector_name,
                            projector_version,
                            source_kind,
                            source_id,
                            source_fingerprint,
                        ),
                    )
                    projection = await cur.fetchone()
                    reused = projection is None

                    if projection is None:
                        await cur.execute(
                            """
                            select id, status, item_count
                              from public.knowledge_projection_runs
                             where run_key = %s
                             limit 1
                            """,
                            (run_key,),
                        )
                        projection = await cur.fetchone()

                    if projection is None:
                        raise KnowledgeRepositoryError(
                            "Knowledge projection identity was not persisted"
                        )

                    if str(projection["status"]) == "completed":
                        return {
                            "projection_run_id": str(projection["id"]),
                            "item_count": int(
                                projection["item_count"] or 0
                            ),
                            "reused": True,
                        }

                    projection_run_id = projection["id"]

                    for item in items:
                        await cur.execute(
                            """
                            insert into public.knowledge_items (
                                projection_run_id,
                                knowledge_type,
                                subject_key,
                                subject,
                                claim,
                                scope,
                                symbol_scope,
                                timeframe_scope,
                                regime_scope,
                                lineage,
                                strategy_version,
                                strategy_version_id,
                                evidence_state,
                                evidence_type,
                                effect_direction,
                                evidence_quality,
                                sample_size,
                                metrics,
                                evidence_period_start,
                                evidence_period_end,
                                source_kind,
                                source_id,
                                source_fingerprint,
                                claim_fingerprint,
                                projector_name,
                                projector_version,
                                provenance
                            )
                            values (
                                %s, %s, %s, %s, %s, %s, %s, %s, %s,
                                %s, %s, %s, %s, %s, %s, %s, %s, %s,
                                %s, %s, %s, %s, %s, %s, %s, %s, %s
                            )
                            on conflict (
                                projector_name,
                                projector_version,
                                source_kind,
                                source_id,
                                source_fingerprint,
                                claim_fingerprint
                            )
                            do nothing
                            """,
                            (
                                projection_run_id,
                                item["knowledge_type"],
                                item["subject_key"],
                                Jsonb(to_json_compatible(item["subject"])),
                                Jsonb(to_json_compatible(item["claim"])),
                                Jsonb(to_json_compatible(item["scope"])),
                                item["symbol_scope"],
                                item["timeframe_scope"],
                                item["regime_scope"],
                                item.get("lineage"),
                                item.get("strategy_version"),
                                item.get("strategy_version_id"),
                                item["evidence_state"],
                                item["evidence_type"],
                                item["effect_direction"],
                                item["evidence_quality"],
                                item["sample_size"],
                                Jsonb(to_json_compatible(item["metrics"])),
                                item.get("evidence_period_start"),
                                item.get("evidence_period_end"),
                                item["source_kind"],
                                item["source_id"],
                                item["source_fingerprint"],
                                item["claim_fingerprint"],
                                item["projector_name"],
                                item["projector_version"],
                                Jsonb(to_json_compatible(item["provenance"])),
                            ),
                        )

                    await cur.execute(
                        """
                        select count(*)::integer as item_count
                          from public.knowledge_items
                         where projection_run_id = %s
                        """,
                        (projection_run_id,),
                    )
                    count_row = await cur.fetchone()
                    item_count = int(
                        (count_row or {}).get("item_count") or 0
                    )

                    await cur.execute(
                        """
                        update public.knowledge_projection_runs
                           set status = 'completed',
                               item_count = %s,
                               error = null,
                               completed_at = now(),
                               updated_at = now()
                         where id = %s
                           and status = 'running'
                        """,
                        (item_count, projection_run_id),
                    )

                    return {
                        "projection_run_id": str(projection_run_id),
                        "item_count": item_count,
                        "reused": reused,
                    }
        except KnowledgeRepositoryError:
            raise
        except Exception as exc:
            raise KnowledgeRepositoryError(
                f"Knowledge projection failed: {exc}"
            ) from exc

    async def list_items(
        self,
        *,
        subject_key: str | None = None,
        symbol: str | None = None,
        timeframe: str | None = None,
        regime: str | None = None,
        limit: int = 100,
    ) -> list[dict[str, Any]]:
        clauses = ["1 = 1"]
        params: list[Any] = []

        if subject_key:
            clauses.append("subject_key = %s")
            params.append(subject_key)
        if symbol:
            clauses.append("%s = any(symbol_scope)")
            params.append(symbol)
        if timeframe:
            clauses.append("%s = any(timeframe_scope)")
            params.append(timeframe)
        if regime:
            clauses.append("%s = any(regime_scope)")
            params.append(regime)

        params.append(limit)

        try:
            async with self._connection() as conn:
                async with conn.cursor() as cur:
                    await cur.execute(
                        f"""
                        select *
                          from public.knowledge_items
                         where {" and ".join(clauses)}
                         order by created_at desc, id desc
                         limit %s
                        """,
                        tuple(params),
                    )
                    return [
                        dict(row)
                        for row in await cur.fetchall()
                    ]
        except Exception as exc:
            raise KnowledgeRepositoryError(
                f"Knowledge retrieval failed: {exc}"
            ) from exc
