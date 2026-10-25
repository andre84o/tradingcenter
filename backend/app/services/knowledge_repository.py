from __future__ import annotations

from contextlib import asynccontextmanager
from datetime import datetime
from typing import Any, AsyncIterator

from psycopg import AsyncConnection
from psycopg.rows import dict_row
from psycopg.types.json import Jsonb

from app.services.knowledge_bank import (
    canonical_fingerprint,
    to_json_compatible,
)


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
                            returning id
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
                        inserted = await cur.fetchone()
                        if inserted is None:
                            continue

                        new_knowledge_id = inserted["id"]
                        await cur.execute(
                            """
                            select
                                ki.id,
                                ki.projector_version
                              from public.knowledge_items ki
                             where ki.projector_name = %s
                               and ki.projector_version <> %s
                               and ki.source_kind = %s
                               and ki.source_id = %s
                               and ki.source_fingerprint = %s
                               and ki.knowledge_type = %s
                               and ki.subject_key = %s
                               and not exists (
                                   select 1
                                     from public.knowledge_relations relation
                                    where relation.target_knowledge_id = ki.id
                                      and relation.relation_type = 'SUPERSEDES'
                               )
                             order by ki.created_at desc, ki.id desc
                            """,
                            (
                                projector_name,
                                projector_version,
                                source_kind,
                                source_id,
                                source_fingerprint,
                                item["knowledge_type"],
                                item["subject_key"],
                            ),
                        )
                        previous_items = await cur.fetchall()
                        for previous in previous_items:
                            relation_fingerprint = canonical_fingerprint(
                                {
                                    "relation_type": "SUPERSEDES",
                                    "source_knowledge_id": str(
                                        new_knowledge_id
                                    ),
                                    "target_knowledge_id": str(
                                        previous["id"]
                                    ),
                                }
                            )
                            await cur.execute(
                                """
                                insert into public.knowledge_relations (
                                    source_knowledge_id,
                                    target_knowledge_id,
                                    relation_type,
                                    relation_fingerprint,
                                    basis
                                )
                                values (%s, %s, 'SUPERSEDES', %s, %s)
                                on conflict (relation_fingerprint)
                                do nothing
                                """,
                                (
                                    new_knowledge_id,
                                    previous["id"],
                                    relation_fingerprint,
                                    Jsonb(
                                        {
                                            "reason": (
                                                "projector_revision"
                                            ),
                                            "projector_name": (
                                                projector_name
                                            ),
                                            "from_version": previous[
                                                "projector_version"
                                            ],
                                            "to_version": (
                                                projector_version
                                            ),
                                            "source_fingerprint": (
                                                source_fingerprint
                                            ),
                                        }
                                    ),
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

    async def project_snapshot_items(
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
        result = await self.project_items(
            run_key=run_key,
            projector_name=projector_name,
            projector_version=projector_version,
            source_kind=source_kind,
            source_id=source_id,
            source_fingerprint=source_fingerprint,
            items=items,
        )

        superseded_item_count = 0
        try:
            async with self._connection() as conn:
                async with conn.cursor() as cur:
                    await cur.execute(
                        """
                        select id, knowledge_type, subject_key, created_at
                          from public.knowledge_items
                         where projection_run_id = %s
                         order by created_at asc, id asc
                        """,
                        (result["projection_run_id"],),
                    )
                    current_items = await cur.fetchall()

                    if current_items:
                        current_created_at = min(
                            item["created_at"]
                            for item in current_items
                        )
                        await cur.execute(
                            """
                            select ki.id,
                                   ki.projector_version,
                                   ki.source_fingerprint,
                                   ki.knowledge_type,
                                   ki.subject_key
                              from public.knowledge_items ki
                             where ki.projector_name = %s
                               and ki.source_kind = %s
                               and ki.source_id = %s
                               and ki.projection_run_id <> %s
                               and ki.created_at < %s
                               and not exists (
                                   select 1
                                     from public.knowledge_relations relation
                                    where relation.target_knowledge_id = ki.id
                                      and relation.relation_type = 'SUPERSEDES'
                               )
                             order by ki.created_at desc, ki.id desc
                            """,
                            (
                                projector_name,
                                source_kind,
                                source_id,
                                result["projection_run_id"],
                                current_created_at,
                            ),
                        )
                        previous_items = await cur.fetchall()

                        for previous in previous_items:
                            exact_replacements = [
                                current
                                for current in current_items
                                if (
                                    current["knowledge_type"]
                                    == previous["knowledge_type"]
                                    and current["subject_key"]
                                    == previous["subject_key"]
                                )
                            ]
                            type_replacements = [
                                current
                                for current in current_items
                                if current["knowledge_type"]
                                == previous["knowledge_type"]
                            ]
                            replacements = (
                                exact_replacements
                                or type_replacements
                                or [current_items[0]]
                            )

                            superseded = False
                            for current in replacements:
                                relation_fingerprint = canonical_fingerprint(
                                    {
                                        "relation_type": "SUPERSEDES",
                                        "source_knowledge_id": str(
                                            current["id"]
                                        ),
                                        "target_knowledge_id": str(
                                            previous["id"]
                                        ),
                                    }
                                )
                                await cur.execute(
                                    """
                                    insert into public.knowledge_relations (
                                        source_knowledge_id,
                                        target_knowledge_id,
                                        relation_type,
                                        relation_fingerprint,
                                        basis
                                    )
                                    values (%s, %s, 'SUPERSEDES', %s, %s)
                                    on conflict (relation_fingerprint)
                                    do nothing
                                    returning id
                                    """,
                                    (
                                        current["id"],
                                        previous["id"],
                                        relation_fingerprint,
                                        Jsonb(
                                            {
                                                "reason": "source_snapshot",
                                                "projector_name": (
                                                    projector_name
                                                ),
                                                "projector_version": (
                                                    projector_version
                                                ),
                                                "previous_projector_version": (
                                                    previous[
                                                        "projector_version"
                                                    ]
                                                ),
                                                "previous_source_fingerprint": (
                                                    previous[
                                                        "source_fingerprint"
                                                    ]
                                                ),
                                                "current_source_fingerprint": (
                                                    source_fingerprint
                                                ),
                                                "previous_subject_key": (
                                                    previous["subject_key"]
                                                ),
                                                "current_subject_key": (
                                                    current["subject_key"]
                                                ),
                                            }
                                        ),
                                    ),
                                )
                                if await cur.fetchone() is not None:
                                    superseded = True

                            if superseded:
                                superseded_item_count += 1
        except Exception as exc:
            raise KnowledgeRepositoryError(
                f"Knowledge snapshot supersession failed: {exc}"
            ) from exc

        return {
            **result,
            "superseded_item_count": superseded_item_count,
        }

    async def get_projection_items(
        self,
        *,
        projection_run_id: str,
    ) -> list[dict[str, Any]]:
        run_id = str(projection_run_id or "").strip()
        if not run_id:
            raise ValueError("projection_run_id is required")
        try:
            async with self._connection() as conn:
                async with conn.cursor() as cur:
                    await cur.execute(
                        """
                        select ki.*
                          from public.knowledge_items ki
                         where ki.projection_run_id = %s::uuid
                         order by ki.created_at asc, ki.id asc
                        """,
                        (run_id,),
                    )
                    return [
                        dict(row)
                        for row in await cur.fetchall()
                    ]
        except Exception as exc:
            raise KnowledgeRepositoryError(
                f"Knowledge projection item lookup failed: {exc}"
            ) from exc

    async def get_item(
        self,
        *,
        item_id: str,
        include_superseded: bool = False,
    ) -> dict[str, Any] | None:
        clauses = ["ki.id = %s"]
        params: list[Any] = [item_id]

        if not include_superseded:
            clauses.append(
                """
                not exists (
                    select 1
                      from public.knowledge_relations relation
                     where relation.target_knowledge_id = ki.id
                       and relation.relation_type = 'SUPERSEDES'
                )
                """
            )

        try:
            async with self._connection() as conn:
                async with conn.cursor() as cur:
                    await cur.execute(
                        f"""
                        select ki.*
                          from public.knowledge_items ki
                         where {" and ".join(clauses)}
                         limit 1
                        """,
                        tuple(params),
                    )
                    row = await cur.fetchone()
                    return dict(row) if row is not None else None
        except Exception as exc:
            raise KnowledgeRepositoryError(
                f"Knowledge item lookup failed: {exc}"
            ) from exc

    async def find_retrieval_candidates(
        self,
        *,
        subject_key: str | None = None,
        symbols: list[str] | None = None,
        timeframes: list[str] | None = None,
        regimes: list[str] | None = None,
        lineage: str | None = None,
        limit: int = 500,
        include_superseded: bool = False,
        exclude_item_id: str | None = None,
        before_created_at: Any | None = None,
        before_id: str | None = None,
    ) -> list[dict[str, Any]]:
        """Newest first. ``before_created_at``/``before_id`` continue after
        the last row of the previous page (keyset paging)."""
        if limit < 1:
            raise ValueError("limit must be at least 1")
        if (before_created_at is None) != (before_id is None):
            raise ValueError("before_created_at and before_id go together")

        relevance_clauses: list[str] = []
        relevance_params: list[Any] = []

        if subject_key:
            relevance_clauses.append("ki.subject_key = %s")
            relevance_params.append(subject_key)
        if symbols:
            relevance_clauses.append(
                "ki.symbol_scope && %s::text[]"
            )
            relevance_params.append(symbols)
        if timeframes:
            relevance_clauses.append(
                "ki.timeframe_scope && %s::text[]"
            )
            relevance_params.append(timeframes)
        if regimes:
            relevance_clauses.append(
                "ki.regime_scope && %s::text[]"
            )
            relevance_params.append(regimes)
        if lineage:
            relevance_clauses.append("ki.lineage = %s")
            relevance_params.append(lineage)

        if not relevance_clauses:
            return []

        clauses = [
            "(" + " or ".join(relevance_clauses) + ")"
        ]
        params = list(relevance_params)

        if not include_superseded:
            clauses.append(
                """
                not exists (
                    select 1
                      from public.knowledge_relations relation
                     where relation.target_knowledge_id = ki.id
                       and relation.relation_type = 'SUPERSEDES'
                )
                """
            )
        if exclude_item_id:
            clauses.append("ki.id <> %s")
            params.append(exclude_item_id)
        if before_created_at is not None:
            clauses.append("(ki.created_at, ki.id) < (%s, %s)")
            params.extend([before_created_at, before_id])

        params.append(limit)

        try:
            async with self._connection() as conn:
                async with conn.cursor() as cur:
                    await cur.execute(
                        f"""
                        select ki.*
                          from public.knowledge_items ki
                         where {" and ".join(clauses)}
                         order by ki.created_at desc, ki.id desc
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
                f"Knowledge retrieval candidate lookup failed: {exc}"
            ) from exc


    async def persist_relation(
        self,
        *,
        source_knowledge_id: str,
        target_knowledge_id: str,
        relation_type: str,
        relation_fingerprint: str,
        basis: dict[str, Any],
    ) -> dict[str, Any]:
        source_id = str(source_knowledge_id or "").strip()
        target_id = str(target_knowledge_id or "").strip()
        normalized_type = str(relation_type or "").strip().upper()
        fingerprint = str(relation_fingerprint or "").strip()

        if not source_id or not target_id:
            raise ValueError("knowledge relation ids are required")
        if source_id == target_id:
            raise ValueError(
                "knowledge relation requires distinct items"
            )
        if normalized_type not in {
            "SUPPORTS",
            "REPLICATES",
            "REFINES",
        }:
            raise ValueError(
                f"unsupported inferred relation type: {normalized_type}"
            )
        if len(fingerprint) != 64:
            raise ValueError(
                "relation_fingerprint must be a sha256 hex digest"
            )

        try:
            async with self._connection() as conn:
                async with conn.cursor() as cur:
                    await cur.execute(
                        """
                        insert into public.knowledge_relations (
                            source_knowledge_id,
                            target_knowledge_id,
                            relation_type,
                            relation_fingerprint,
                            basis
                        )
                        values (%s, %s, %s, %s, %s)
                        on conflict (relation_fingerprint)
                        do nothing
                        returning
                            id,
                            source_knowledge_id,
                            target_knowledge_id,
                            relation_type,
                            relation_fingerprint
                        """,
                        (
                            source_id,
                            target_id,
                            normalized_type,
                            fingerprint,
                            Jsonb(to_json_compatible(basis)),
                        ),
                    )
                    row = await cur.fetchone()
                    reused = row is None

                    if row is None:
                        await cur.execute(
                            """
                            select
                                id,
                                source_knowledge_id,
                                target_knowledge_id,
                                relation_type,
                                relation_fingerprint
                              from public.knowledge_relations
                             where relation_fingerprint = %s
                             limit 1
                            """,
                            (fingerprint,),
                        )
                        row = await cur.fetchone()

                    if row is None:
                        raise KnowledgeRepositoryError(
                            "Knowledge relation was not persisted"
                        )

                    if (
                        str(row["source_knowledge_id"]) != source_id
                        or str(row["target_knowledge_id"]) != target_id
                        or str(row["relation_type"]) != normalized_type
                    ):
                        raise KnowledgeRepositoryError(
                            "Knowledge relation fingerprint collision detected"
                        )

                    return {
                        "relation_id": int(row["id"]),
                        "relation_type": str(row["relation_type"]),
                        "relation_fingerprint": str(
                            row["relation_fingerprint"]
                        ),
                        "reused": reused,
                    }
        except KnowledgeRepositoryError:
            raise
        except Exception as exc:
            raise KnowledgeRepositoryError(
                f"Knowledge relation persistence failed: {exc}"
            ) from exc

    async def persist_contradiction(
        self,
        *,
        source_knowledge_id: str,
        target_knowledge_id: str,
        relation_fingerprint: str,
        basis: dict[str, Any],
    ) -> dict[str, Any]:
        source_id = str(source_knowledge_id or "").strip()
        target_id = str(target_knowledge_id or "").strip()
        fingerprint = str(relation_fingerprint or "").strip()

        if not source_id or not target_id:
            raise ValueError("knowledge relation ids are required")
        if source_id == target_id:
            raise ValueError(
                "knowledge contradiction requires distinct items"
            )
        if len(fingerprint) != 64:
            raise ValueError(
                "relation_fingerprint must be a sha256 hex digest"
            )

        try:
            async with self._connection() as conn:
                async with conn.cursor() as cur:
                    await cur.execute(
                        """
                        insert into public.knowledge_relations (
                            source_knowledge_id,
                            target_knowledge_id,
                            relation_type,
                            relation_fingerprint,
                            basis
                        )
                        values (%s, %s, 'CONTRADICTS', %s, %s)
                        on conflict (relation_fingerprint)
                        do nothing
                        returning
                            id,
                            source_knowledge_id,
                            target_knowledge_id,
                            relation_type,
                            relation_fingerprint
                        """,
                        (
                            source_id,
                            target_id,
                            fingerprint,
                            Jsonb(to_json_compatible(basis)),
                        ),
                    )
                    row = await cur.fetchone()
                    reused = row is None

                    if row is None:
                        await cur.execute(
                            """
                            select
                                id,
                                source_knowledge_id,
                                target_knowledge_id,
                                relation_type,
                                relation_fingerprint
                              from public.knowledge_relations
                             where relation_fingerprint = %s
                             limit 1
                            """,
                            (fingerprint,),
                        )
                        row = await cur.fetchone()

                    if row is None:
                        raise KnowledgeRepositoryError(
                            "Contradiction relation was not persisted"
                        )

                    persisted_ids = {
                        str(row["source_knowledge_id"]),
                        str(row["target_knowledge_id"]),
                    }
                    requested_ids = {source_id, target_id}
                    if (
                        str(row["relation_type"]) != "CONTRADICTS"
                        or persisted_ids != requested_ids
                    ):
                        raise KnowledgeRepositoryError(
                            "Contradiction fingerprint collision detected"
                        )

                    return {
                        "relation_id": int(row["id"]),
                        "relation_type": str(row["relation_type"]),
                        "relation_fingerprint": str(
                            row["relation_fingerprint"]
                        ),
                        "reused": reused,
                    }
        except KnowledgeRepositoryError:
            raise
        except Exception as exc:
            raise KnowledgeRepositoryError(
                f"Knowledge contradiction persistence failed: {exc}"
            ) from exc

    async def persist_reevaluation_trigger(
        self,
        *,
        trigger_fingerprint: str,
        trigger_version: str,
        trigger_type: str,
        anchor_knowledge_id: str,
        prior_knowledge_id: str,
        concept_key: str,
        concept_fingerprint: str,
        priority: str,
        basis: dict[str, Any],
    ) -> dict[str, Any]:
        fingerprint = str(trigger_fingerprint or "").strip()
        anchor_id = str(anchor_knowledge_id or "").strip()
        prior_id = str(prior_knowledge_id or "").strip()

        if len(fingerprint) != 64:
            raise ValueError(
                "trigger_fingerprint must be a sha256 hex digest"
            )
        if not anchor_id or not prior_id:
            raise ValueError(
                "reevaluation knowledge ids are required"
            )
        if anchor_id == prior_id:
            raise ValueError(
                "reevaluation requires distinct knowledge items"
            )

        try:
            async with self._connection() as conn:
                async with conn.cursor() as cur:
                    await cur.execute(
                        """
                        insert into public.knowledge_reevaluation_triggers (
                            trigger_fingerprint,
                            trigger_version,
                            trigger_type,
                            anchor_knowledge_id,
                            prior_knowledge_id,
                            concept_key,
                            concept_fingerprint,
                            priority,
                            basis
                        )
                        values (%s, %s, %s, %s, %s, %s, %s, %s, %s)
                        on conflict (trigger_fingerprint)
                        do nothing
                        returning
                            id,
                            trigger_fingerprint,
                            trigger_version,
                            trigger_type,
                            anchor_knowledge_id,
                            prior_knowledge_id,
                            concept_key,
                            concept_fingerprint,
                            priority
                        """,
                        (
                            fingerprint,
                            trigger_version,
                            trigger_type,
                            anchor_id,
                            prior_id,
                            concept_key,
                            concept_fingerprint,
                            priority,
                            Jsonb(to_json_compatible(basis)),
                        ),
                    )
                    row = await cur.fetchone()
                    reused = row is None

                    if row is None:
                        await cur.execute(
                            """
                            select
                                id,
                                trigger_fingerprint,
                                trigger_version,
                                trigger_type,
                                anchor_knowledge_id,
                                prior_knowledge_id,
                                concept_key,
                                concept_fingerprint,
                                priority
                              from public.knowledge_reevaluation_triggers
                             where trigger_fingerprint = %s
                             limit 1
                            """,
                            (fingerprint,),
                        )
                        row = await cur.fetchone()

                    if row is None:
                        raise KnowledgeRepositoryError(
                            "Re-evaluation trigger was not persisted"
                        )

                    if (
                        str(row["anchor_knowledge_id"]) != anchor_id
                        or str(row["prior_knowledge_id"]) != prior_id
                        or str(row["trigger_type"]) != trigger_type
                        or str(row["trigger_version"]) != trigger_version
                    ):
                        raise KnowledgeRepositoryError(
                            "Re-evaluation trigger fingerprint collision"
                        )

                    return {
                        "trigger_id": int(row["id"]),
                        "trigger_fingerprint": str(
                            row["trigger_fingerprint"]
                        ),
                        "trigger_type": str(row["trigger_type"]),
                        "priority": str(row["priority"]),
                        "reused": reused,
                    }
        except KnowledgeRepositoryError:
            raise
        except Exception as exc:
            raise KnowledgeRepositoryError(
                f"Knowledge re-evaluation persistence failed: {exc}"
            ) from exc

    async def list_reevaluation_triggers(
        self,
        *,
        anchor_knowledge_id: str | None = None,
        prior_knowledge_id: str | None = None,
        limit: int = 100,
    ) -> list[dict[str, Any]]:
        if limit < 1:
            raise ValueError("limit must be at least 1")

        clauses = ["1 = 1"]
        params: list[Any] = []
        if anchor_knowledge_id:
            clauses.append("anchor_knowledge_id = %s")
            params.append(anchor_knowledge_id)
        if prior_knowledge_id:
            clauses.append("prior_knowledge_id = %s")
            params.append(prior_knowledge_id)
        params.append(limit)

        try:
            async with self._connection() as conn:
                async with conn.cursor() as cur:
                    await cur.execute(
                        f"""
                        select *
                          from public.knowledge_reevaluation_triggers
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
                f"Knowledge re-evaluation retrieval failed: {exc}"
            ) from exc

    async def get_last_completed_maintenance_run(
        self,
        *,
        run_kind: str,
    ) -> dict[str, Any] | None:
        normalized_kind = str(run_kind or "").strip()
        if not normalized_kind:
            raise ValueError("run_kind is required")

        try:
            async with self._connection() as conn:
                async with conn.cursor() as cur:
                    await cur.execute(
                        """
                        select *
                          from public.knowledge_maintenance_runs
                         where run_kind = %s
                           and status = 'completed'
                         order by window_end desc, id desc
                         limit 1
                        """,
                        (normalized_kind,),
                    )
                    row = await cur.fetchone()
                    return dict(row) if row is not None else None
        except Exception as exc:
            raise KnowledgeRepositoryError(
                f"Knowledge maintenance checkpoint lookup failed: {exc}"
            ) from exc

    async def record_maintenance_run(
        self,
        *,
        run_key: str,
        run_kind: str,
        window_start: datetime | None,
        window_end: datetime,
        status: str,
        item_count: int,
        relation_count: int,
        trigger_count: int,
        summary: dict[str, Any],
        error: str | None = None,
    ) -> dict[str, Any]:
        normalized_key = str(run_key or "").strip()
        normalized_kind = str(run_kind or "").strip()
        normalized_status = str(status or "").strip().lower()

        if len(normalized_key) != 64:
            raise ValueError(
                "run_key must be a sha256 hex digest"
            )
        if not normalized_kind:
            raise ValueError("run_kind is required")
        if normalized_status not in {"completed", "failed"}:
            raise ValueError(
                "maintenance status must be completed or failed"
            )
        if min(item_count, relation_count, trigger_count) < 0:
            raise ValueError(
                "maintenance counts cannot be negative"
            )
        if normalized_status == "failed" and not error:
            raise ValueError(
                "failed maintenance run requires error"
            )
        if normalized_status == "completed" and error is not None:
            raise ValueError(
                "completed maintenance run cannot contain error"
            )

        try:
            async with self._connection() as conn:
                async with conn.cursor() as cur:
                    await cur.execute(
                        """
                        insert into public.knowledge_maintenance_runs (
                            run_key,
                            run_kind,
                            window_start,
                            window_end,
                            status,
                            item_count,
                            relation_count,
                            trigger_count,
                            summary,
                            error
                        )
                        values (
                            %s, %s, %s, %s, %s, %s, %s, %s, %s, %s
                        )
                        on conflict (run_key)
                        do nothing
                        returning *
                        """,
                        (
                            normalized_key,
                            normalized_kind,
                            window_start,
                            window_end,
                            normalized_status,
                            item_count,
                            relation_count,
                            trigger_count,
                            Jsonb(to_json_compatible(summary)),
                            error,
                        ),
                    )
                    row = await cur.fetchone()
                    reused = row is None

                    if row is None:
                        await cur.execute(
                            """
                            select *
                              from public.knowledge_maintenance_runs
                             where run_key = %s
                             limit 1
                            """,
                            (normalized_key,),
                        )
                        row = await cur.fetchone()

                    if row is None:
                        raise KnowledgeRepositoryError(
                            "Knowledge maintenance run was not persisted"
                        )
                    if (
                        str(row["run_kind"]) != normalized_kind
                        or str(row["status"]) != normalized_status
                    ):
                        raise KnowledgeRepositoryError(
                            "Knowledge maintenance run-key collision detected"
                        )

                    result = dict(row)
                    result["reused"] = reused
                    return result
        except KnowledgeRepositoryError:
            raise
        except Exception as exc:
            raise KnowledgeRepositoryError(
                f"Knowledge maintenance persistence failed: {exc}"
            ) from exc

    async def get_items_by_ids(
        self,
        *,
        item_ids: list[str],
    ) -> list[dict[str, Any]]:
        normalized = sorted(
            {
                str(value or "").strip()
                for value in item_ids
                if str(value or "").strip()
            }
        )
        if not normalized:
            return []

        try:
            async with self._connection() as conn:
                async with conn.cursor() as cur:
                    await cur.execute(
                        """
                        select ki.*
                          from public.knowledge_items ki
                         where ki.id = any(%s::uuid[])
                         order by ki.created_at asc, ki.id asc
                        """,
                        (normalized,),
                    )
                    return [
                        dict(row)
                        for row in await cur.fetchall()
                    ]
        except Exception as exc:
            raise KnowledgeRepositoryError(
                f"Knowledge exact-id retrieval failed: {exc}"
            ) from exc

    async def list_items(
        self,
        *,
        subject_key: str | None = None,
        symbol: str | None = None,
        timeframe: str | None = None,
        regime: str | None = None,
        created_after: datetime | None = None,
        created_before: datetime | None = None,
        limit: int = 100,
        include_superseded: bool = False,
    ) -> list[dict[str, Any]]:
        clauses = ["1 = 1"]
        params: list[Any] = []

        if not include_superseded:
            clauses.append(
                """
                not exists (
                    select 1
                      from public.knowledge_relations relation
                     where relation.target_knowledge_id = ki.id
                       and relation.relation_type = 'SUPERSEDES'
                )
                """
            )
        if subject_key:
            clauses.append("ki.subject_key = %s")
            params.append(subject_key)
        if symbol:
            clauses.append("%s = any(ki.symbol_scope)")
            params.append(symbol)
        if timeframe:
            clauses.append("%s = any(ki.timeframe_scope)")
            params.append(timeframe)
        if regime:
            clauses.append("%s = any(ki.regime_scope)")
            params.append(regime)
        if created_after is not None:
            clauses.append("ki.created_at > %s")
            params.append(created_after)
        if created_before is not None:
            clauses.append("ki.created_at <= %s")
            params.append(created_before)

        params.append(limit)

        try:
            async with self._connection() as conn:
                async with conn.cursor() as cur:
                    await cur.execute(
                        f"""
                        select ki.*
                          from public.knowledge_items ki
                         where {" and ".join(clauses)}
                         order by ki.created_at desc, ki.id desc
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
