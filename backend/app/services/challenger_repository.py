from __future__ import annotations

from contextlib import asynccontextmanager
from datetime import datetime
from typing import Any, AsyncIterator
from uuid import UUID

from psycopg import AsyncConnection
from psycopg.rows import dict_row
from psycopg.types.json import Jsonb


class ChallengerRepositoryError(RuntimeError):
    pass


_CHALLENGER_STATUS_SQL = """
case coalesce(le.event_type, 'created')
  when 'created' then 'draft'
  when 'validation_started' then 'validating'
  when 'validation_passed' then 'validated'
  when 'marked_eligible' then 'eligible'
  when 'shadow_started' then 'shadow'
  when 'shadow_completed' then 'shadow_completed'
  when 'promotion_deferred' then 'deferred'
  when 'promotion_invalidated' then 'invalidated'
  when 'rejected' then 'rejected'
  when 'promoted' then 'promoted'
  when 'archived' then 'archived'
  else 'draft'
end
"""

_SHADOW_STATUS_SQL = """
case
  when pse.event_type is null then 'planned'
  else pse.event_type
end
"""


class PostgresChallengerRepository:
    def __init__(self, *, database_url: str) -> None:
        if not database_url:
            raise ValueError(
                "DATABASE_URL is required for challenger registry"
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

    async def create_strategy_version(
        self,
        *,
        lineage: str,
        version: str,
        strategy_type: str,
        config_snapshot: dict[str, Any],
        parent_version_id: UUID | None = None,
        source_candidate_id: UUID | None = None,
        source_learning_analysis_run_id: UUID | None = None,
        provenance: dict[str, Any] | None = None,
    ) -> dict[str, Any]:
        try:
            async with self._connection() as conn:
                async with conn.cursor() as cur:
                    await cur.execute(
                        """
                        insert into public.strategy_versions (
                          lineage,
                          version,
                          strategy_type,
                          parent_version_id,
                          source_candidate_id,
                          source_learning_analysis_run_id,
                          config_snapshot,
                          provenance
                        )
                        values (%s, %s, %s, %s, %s, %s, %s, %s)
                        returning *
                        """,
                        (
                            lineage,
                            version,
                            strategy_type,
                            parent_version_id,
                            source_candidate_id,
                            source_learning_analysis_run_id,
                            Jsonb(config_snapshot),
                            Jsonb(provenance or {}),
                        ),
                    )
                    return dict(await cur.fetchone())
        except Exception as exc:
            raise ChallengerRepositoryError(
                f"Strategy version persistence failed: {exc}"
            ) from exc

    async def create_challenger(
        self,
        *,
        strategy_version_id: UUID,
        parent_champion_version_id: UUID | None,
        source_kind: str,
        source_candidate_id: UUID | None = None,
        source_learning_analysis_run_id: UUID | None = None,
        hypothesis: dict[str, Any] | None = None,
        provenance: dict[str, Any] | None = None,
    ) -> dict[str, Any]:
        try:
            async with self._connection() as conn:
                async with conn.cursor() as cur:
                    await cur.execute(
                        """
                        insert into public.challengers (
                          strategy_version_id,
                          parent_champion_version_id,
                          source_kind,
                          source_candidate_id,
                          source_learning_analysis_run_id,
                          hypothesis,
                          provenance
                        )
                        values (%s, %s, %s, %s, %s, %s, %s)
                        returning *
                        """,
                        (
                            strategy_version_id,
                            parent_champion_version_id,
                            source_kind,
                            source_candidate_id,
                            source_learning_analysis_run_id,
                            Jsonb(hypothesis or {}),
                            Jsonb(provenance or {}),
                        ),
                    )
                    challenger = dict(await cur.fetchone())
                    await cur.execute(
                        """
                        insert into public.challenger_events (
                          challenger_id,
                          event_type,
                          source,
                          source_ref
                        )
                        values (%s, 'created', 'system', %s)
                        """,
                        (
                            challenger["id"],
                            Jsonb({"created_by": "registry"}),
                        ),
                    )
                    return challenger
        except Exception as exc:
            raise ChallengerRepositoryError(
                f"Challenger persistence failed: {exc}"
            ) from exc

    async def append_challenger_event(
        self,
        *,
        challenger_id: UUID,
        event_type: str,
        reason_code: str | None = None,
        reason_details: dict[str, Any] | None = None,
        source: str = "system",
        source_ref: dict[str, Any] | None = None,
    ) -> dict[str, Any]:
        try:
            async with self._connection() as conn:
                async with conn.cursor() as cur:
                    await cur.execute(
                        """
                        insert into public.challenger_events (
                          challenger_id,
                          event_type,
                          reason_code,
                          reason_details,
                          source,
                          source_ref
                        )
                        values (%s, %s, %s, %s, %s, %s)
                        returning *
                        """,
                        (
                            challenger_id,
                            event_type,
                            reason_code,
                            Jsonb(reason_details or {}),
                            source,
                            Jsonb(source_ref or {}),
                        ),
                    )
                    return dict(await cur.fetchone())
        except Exception as exc:
            raise ChallengerRepositoryError(
                f"Challenger event persistence failed: {exc}"
            ) from exc

    async def link_research_experiment(
        self,
        *,
        challenger_id: UUID,
        research_experiment_id: UUID,
        purpose: str = "historical_validation",
        provenance: dict[str, Any] | None = None,
    ) -> None:
        try:
            async with self._connection() as conn:
                async with conn.cursor() as cur:
                    await cur.execute(
                        """
                        insert into public.challenger_research_experiments (
                          challenger_id,
                          research_experiment_id,
                          purpose,
                          provenance
                        )
                        values (%s, %s, %s, %s)
                        on conflict (
                          challenger_id,
                          research_experiment_id,
                          purpose
                        ) do nothing
                        """,
                        (
                            challenger_id,
                            research_experiment_id,
                            purpose,
                            Jsonb(provenance or {}),
                        ),
                    )
        except Exception as exc:
            raise ChallengerRepositoryError(
                f"Challenger experiment link failed: {exc}"
            ) from exc

    async def create_paper_shadow_run(
        self,
        *,
        challenger_id: UUID,
        champion_strategy_version_id: UUID,
        challenger_strategy_version_id: UUID,
        config_snapshot: dict[str, Any] | None = None,
        provenance: dict[str, Any] | None = None,
    ) -> dict[str, Any]:
        try:
            async with self._connection() as conn:
                async with conn.cursor() as cur:
                    await cur.execute(
                        """
                        insert into public.paper_shadow_runs (
                          challenger_id,
                          champion_strategy_version_id,
                          challenger_strategy_version_id,
                          execution_authority,
                          config_snapshot,
                          provenance
                        )
                        values (%s, %s, %s, false, %s, %s)
                        returning *
                        """,
                        (
                            challenger_id,
                            champion_strategy_version_id,
                            challenger_strategy_version_id,
                            Jsonb(config_snapshot or {}),
                            Jsonb(provenance or {}),
                        ),
                    )
                    return dict(await cur.fetchone())
        except Exception as exc:
            raise ChallengerRepositoryError(
                f"PAPER shadow run persistence failed: {exc}"
            ) from exc

    async def append_paper_shadow_event(
        self,
        *,
        paper_shadow_run_id: UUID,
        event_type: str,
        reason_code: str | None = None,
        details: dict[str, Any] | None = None,
    ) -> dict[str, Any]:
        try:
            async with self._connection() as conn:
                async with conn.cursor() as cur:
                    await cur.execute(
                        """
                        insert into public.paper_shadow_events (
                          paper_shadow_run_id,
                          event_type,
                          reason_code,
                          details
                        )
                        values (%s, %s, %s, %s)
                        returning *
                        """,
                        (
                            paper_shadow_run_id,
                            event_type,
                            reason_code,
                            Jsonb(details or {}),
                        ),
                    )
                    return dict(await cur.fetchone())
        except Exception as exc:
            raise ChallengerRepositoryError(
                f"PAPER shadow event persistence failed: {exc}"
            ) from exc

    async def append_paper_shadow_observation(
        self,
        *,
        paper_shadow_run_id: UUID,
        observed_at: datetime,
        symbol: str,
        market_regime: dict[str, Any] | None = None,
        champion_decision: dict[str, Any] | None = None,
        challenger_decision: dict[str, Any] | None = None,
        realized_outcome: dict[str, Any] | None = None,
        cost_snapshot: dict[str, Any] | None = None,
        provenance: dict[str, Any] | None = None,
    ) -> None:
        try:
            async with self._connection() as conn:
                async with conn.cursor() as cur:
                    await cur.execute(
                        """
                        insert into public.paper_shadow_observations (
                          paper_shadow_run_id,
                          observed_at,
                          symbol,
                          market_regime,
                          champion_decision,
                          challenger_decision,
                          realized_outcome,
                          cost_snapshot,
                          provenance
                        )
                        values (%s, %s, %s, %s, %s, %s, %s, %s, %s)
                        """,
                        (
                            paper_shadow_run_id,
                            observed_at,
                            symbol,
                            Jsonb(market_regime or {}),
                            Jsonb(champion_decision or {}),
                            Jsonb(challenger_decision or {}),
                            Jsonb(realized_outcome or {}),
                            Jsonb(cost_snapshot or {}),
                            Jsonb(provenance or {}),
                        ),
                    )
        except Exception as exc:
            raise ChallengerRepositoryError(
                f"PAPER shadow observation persistence failed: {exc}"
            ) from exc

    async def save_paper_shadow_result(
        self,
        *,
        paper_shadow_run_id: UUID,
        evaluator_version: str,
        champion_metrics: dict[str, Any],
        challenger_metrics: dict[str, Any],
        comparison_metrics: dict[str, Any],
        observation_start: datetime | None = None,
        observation_end: datetime | None = None,
        provenance: dict[str, Any] | None = None,
    ) -> dict[str, Any]:
        try:
            async with self._connection() as conn:
                async with conn.cursor() as cur:
                    await cur.execute(
                        """
                        insert into public.paper_shadow_results (
                          paper_shadow_run_id,
                          evaluator_version,
                          observation_start,
                          observation_end,
                          champion_metrics,
                          challenger_metrics,
                          comparison_metrics,
                          provenance
                        )
                        values (%s, %s, %s, %s, %s, %s, %s, %s)
                        returning *
                        """,
                        (
                            paper_shadow_run_id,
                            evaluator_version,
                            observation_start,
                            observation_end,
                            Jsonb(champion_metrics),
                            Jsonb(challenger_metrics),
                            Jsonb(comparison_metrics),
                            Jsonb(provenance or {}),
                        ),
                    )
                    return dict(await cur.fetchone())
        except Exception as exc:
            raise ChallengerRepositoryError(
                f"PAPER shadow result persistence failed: {exc}"
            ) from exc

    async def record_champion_transition(
        self,
        *,
        strategy_version_id: UUID,
        action: str,
        previous_champion_version_id: UUID | None = None,
        challenger_id: UUID | None = None,
        reason_code: str | None = None,
        reason_details: dict[str, Any] | None = None,
        provenance: dict[str, Any] | None = None,
    ) -> dict[str, Any]:
        try:
            async with self._connection() as conn:
                async with conn.cursor() as cur:
                    await cur.execute(
                        """
                        insert into public.champion_history (
                          strategy_version_id,
                          previous_champion_version_id,
                          challenger_id,
                          action,
                          reason_code,
                          reason_details,
                          provenance
                        )
                        values (%s, %s, %s, %s, %s, %s, %s)
                        returning *
                        """,
                        (
                            strategy_version_id,
                            previous_champion_version_id,
                            challenger_id,
                            action,
                            reason_code,
                            Jsonb(reason_details or {}),
                            Jsonb(provenance or {}),
                        ),
                    )
                    return dict(await cur.fetchone())
        except Exception as exc:
            raise ChallengerRepositoryError(
                f"Champion history persistence failed: {exc}"
            ) from exc

    async def list_challengers(
        self,
        *,
        lineage: str | None = None,
        limit: int = 100,
    ) -> list[dict[str, Any]]:
        clauses = ["true"]
        params: list[Any] = []
        if lineage:
            clauses.append("sv.lineage = %s")
            params.append(lineage)
        params.append(limit)

        query = f"""
            select
              c.id,
              c.created_at,
              c.source_kind,
              sv.lineage,
              sv.version as strategy_version,
              sv.strategy_type,
              psv.version as parent_champion_version,
              {_CHALLENGER_STATUS_SQL} as current_status,
              le.created_at as latest_event_at,
              coalesce(experiment_counts.count, 0)::integer
                as linked_experiment_count,
              coalesce(shadow_counts.count, 0)::integer
                as shadow_run_count
            from public.challengers c
            join public.strategy_versions sv
              on sv.id = c.strategy_version_id
            left join public.strategy_versions psv
              on psv.id = c.parent_champion_version_id
            left join lateral (
              select ce.event_type, ce.created_at
              from public.challenger_events ce
              where ce.challenger_id = c.id
              order by ce.created_at desc, ce.id desc
              limit 1
            ) le on true
            left join lateral (
              select count(*) as count
              from public.challenger_research_experiments cre
              where cre.challenger_id = c.id
            ) experiment_counts on true
            left join lateral (
              select count(*) as count
              from public.paper_shadow_runs psr
              where psr.challenger_id = c.id
            ) shadow_counts on true
            where {" and ".join(clauses)}
            order by c.created_at desc, c.id desc
            limit %s
        """
        try:
            async with self._connection() as conn:
                async with conn.cursor() as cur:
                    await cur.execute(query, tuple(params))
                    return [
                        dict(row)
                        for row in await cur.fetchall()
                    ]
        except Exception as exc:
            raise ChallengerRepositoryError(
                f"Challenger listing failed: {exc}"
            ) from exc

    async def get_challenger(
        self,
        *,
        challenger_id: UUID,
    ) -> dict[str, Any] | None:
        base_query = f"""
            select
              c.id,
              c.created_at,
              c.source_kind,
              c.strategy_version_id,
              c.parent_champion_version_id,
              c.source_candidate_id,
              c.source_learning_analysis_run_id,
              c.hypothesis,
              c.provenance,
              sv.lineage,
              sv.version as strategy_version,
              sv.strategy_type,
              sv.config_snapshot,
              psv.version as parent_champion_version,
              {_CHALLENGER_STATUS_SQL} as current_status,
              le.created_at as latest_event_at,
              coalesce(experiment_counts.count, 0)::integer
                as linked_experiment_count,
              coalesce(shadow_counts.count, 0)::integer
                as shadow_run_count
            from public.challengers c
            join public.strategy_versions sv
              on sv.id = c.strategy_version_id
            left join public.strategy_versions psv
              on psv.id = c.parent_champion_version_id
            left join lateral (
              select ce.event_type, ce.created_at
              from public.challenger_events ce
              where ce.challenger_id = c.id
              order by ce.created_at desc, ce.id desc
              limit 1
            ) le on true
            left join lateral (
              select count(*) as count
              from public.challenger_research_experiments cre
              where cre.challenger_id = c.id
            ) experiment_counts on true
            left join lateral (
              select count(*) as count
              from public.paper_shadow_runs psr
              where psr.challenger_id = c.id
            ) shadow_counts on true
            where c.id = %s
        """
        try:
            async with self._connection() as conn:
                async with conn.cursor() as cur:
                    await cur.execute(base_query, (challenger_id,))
                    row = await cur.fetchone()
                    if row is None:
                        return None
                    result = dict(row)

                    await cur.execute(
                        """
                        select *
                        from public.challenger_events
                        where challenger_id = %s
                        order by created_at asc, id asc
                        """,
                        (challenger_id,),
                    )
                    result["events"] = [
                        dict(item)
                        for item in await cur.fetchall()
                    ]

                    await cur.execute(
                        """
                        select
                          re.id as research_experiment_id,
                          re.name,
                          re.experiment_type,
                          re.status,
                          re.symbol,
                          re.lineage,
                          re.strategy_version,
                          cre.purpose,
                          cre.provenance,
                          cre.created_at
                        from public.challenger_research_experiments cre
                        join public.research_experiments re
                          on re.id = cre.research_experiment_id
                        where cre.challenger_id = %s
                        order by cre.created_at asc
                        """,
                        (challenger_id,),
                    )
                    result["research_experiments"] = [
                        dict(item)
                        for item in await cur.fetchall()
                    ]

                    shadow_query = f"""
                        select
                          psr.id,
                          psr.challenger_id,
                          psr.created_at,
                          psr.execution_authority,
                          psr.config_snapshot,
                          psr.provenance,
                          csv.version as challenger_strategy_version,
                          psv.version as champion_strategy_version,
                          {_SHADOW_STATUS_SQL} as current_status,
                          pse.created_at as latest_event_at,
                          coalesce(obs.observation_count, 0)
                            as observation_count,
                          case
                            when latest_result.id is null then null
                            else jsonb_build_object(
                              'id', latest_result.id,
                              'evaluator_version',
                                latest_result.evaluator_version,
                              'observation_start',
                                latest_result.observation_start,
                              'observation_end',
                                latest_result.observation_end,
                              'champion_metrics',
                                latest_result.champion_metrics,
                              'challenger_metrics',
                                latest_result.challenger_metrics,
                              'comparison_metrics',
                                latest_result.comparison_metrics,
                              'provenance',
                                latest_result.provenance,
                              'created_at',
                                latest_result.created_at
                            )
                          end as latest_result
                        from public.paper_shadow_runs psr
                        join public.strategy_versions csv
                          on csv.id = psr.challenger_strategy_version_id
                        join public.strategy_versions psv
                          on psv.id = psr.champion_strategy_version_id
                        left join lateral (
                          select pe.event_type, pe.created_at
                          from public.paper_shadow_events pe
                          where pe.paper_shadow_run_id = psr.id
                          order by pe.created_at desc, pe.id desc
                          limit 1
                        ) pse on true
                        left join lateral (
                          select count(*)::int as observation_count
                          from public.paper_shadow_observations pso
                          where pso.paper_shadow_run_id = psr.id
                        ) obs on true
                        left join lateral (
                          select pr.*
                          from public.paper_shadow_results pr
                          where pr.paper_shadow_run_id = psr.id
                          order by pr.created_at desc, pr.id desc
                          limit 1
                        ) latest_result on true
                        where psr.challenger_id = %s
                        order by psr.created_at desc, psr.id desc
                    """
                    await cur.execute(shadow_query, (challenger_id,))
                    result["paper_shadow_runs"] = [
                        dict(item)
                        for item in await cur.fetchall()
                    ]

                    await cur.execute(
                        """
                        select *
                        from public.promotion_gate_decisions
                        where challenger_id = %s
                        order by created_at asc, id asc
                        """,
                        (challenger_id,),
                    )
                    result["promotion_gate_decisions"] = [
                        dict(item)
                        for item in await cur.fetchall()
                    ]
                    return result
        except Exception as exc:
            raise ChallengerRepositoryError(
                f"Challenger detail read failed: {exc}"
            ) from exc

    async def list_strategy_versions(
        self,
        *,
        lineage: str | None = None,
        version: str | None = None,
        limit: int = 500,
    ) -> list[dict[str, Any]]:
        if limit < 1:
            raise ValueError("limit must be at least 1")

        clauses = ["true"]
        params: list[Any] = []
        if lineage:
            clauses.append("lineage = %s")
            params.append(lineage)
        if version:
            clauses.append("version = %s")
            params.append(version)
        params.append(limit)

        try:
            async with self._connection() as conn:
                async with conn.cursor() as cur:
                    await cur.execute(
                        f"""
                        select
                          id,
                          lineage,
                          version,
                          strategy_type,
                          parent_version_id,
                          source_candidate_id,
                          source_learning_analysis_run_id,
                          config_snapshot,
                          provenance,
                          created_at
                        from public.strategy_versions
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
            raise ChallengerRepositoryError(
                f"Strategy version listing failed: {exc}"
            ) from exc

    async def list_champion_history(
        self,
        *,
        limit: int = 100,
    ) -> list[dict[str, Any]]:
        try:
            async with self._connection() as conn:
                async with conn.cursor() as cur:
                    await cur.execute(
                        """
                        select
                          ch.id,
                          ch.action,
                          ch.strategy_version_id,
                          sv.version as strategy_version,
                          sv.lineage,
                          ch.previous_champion_version_id,
                          psv.version as previous_champion_version,
                          ch.challenger_id,
                          ch.reason_code,
                          ch.reason_details,
                          ch.provenance,
                          ch.created_at
                        from public.champion_history ch
                        join public.strategy_versions sv
                          on sv.id = ch.strategy_version_id
                        left join public.strategy_versions psv
                          on psv.id = ch.previous_champion_version_id
                        order by ch.created_at desc, ch.id desc
                        limit %s
                        """,
                        (limit,),
                    )
                    return [
                        dict(row)
                        for row in await cur.fetchall()
                    ]
        except Exception as exc:
            raise ChallengerRepositoryError(
                f"Champion history read failed: {exc}"
            ) from exc
