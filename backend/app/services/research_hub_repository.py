"""Research Hub persistence (migration 092): chosen cards, stored explanations.

PostgreSQL only, like the research results the hub reads. Presentation and
explanation only; nothing here changes a candidate, an experiment or any
trading state.
"""

from __future__ import annotations

from contextlib import asynccontextmanager
from decimal import Decimal
from typing import Any, AsyncIterator
from uuid import UUID

from psycopg import AsyncConnection
from psycopg.errors import ForeignKeyViolation
from psycopg.rows import dict_row


class ResearchHubRepositoryError(RuntimeError):
    pass


class ResearchHubExperimentNotFound(ResearchHubRepositoryError):
    pass


class PostgresResearchHubRepository:
    def __init__(self, *, database_url: str) -> None:
        if not database_url:
            raise ValueError("DATABASE_URL is required for the Research Hub")
        self.database_url = database_url

    @asynccontextmanager
    async def _connection(self) -> AsyncIterator[AsyncConnection]:
        conn = await AsyncConnection.connect(
            self.database_url, row_factory=dict_row
        )
        try:
            yield conn
        finally:
            await conn.close()

    async def list_cards(self) -> list[dict[str, Any]]:
        """The added experiments, newest card first, with the latest answer."""
        try:
            async with self._connection() as conn:
                async with conn.cursor() as cur:
                    await cur.execute(
                        """
                        select
                          e.*,
                          coalesce(w.window_count, 0)::integer as window_count,
                          c.full_name as strategy_full_name,
                          c.last_name as strategy_last_name,
                          c.strategy_number as strategy_number,
                          h.added_at,
                          x.explanation as explanation_text,
                          x.provider as explanation_provider,
                          x.model as explanation_model,
                          x.estimated_cost_usd as explanation_cost_usd,
                          x.created_at as explanation_created_at,
                          x.experiment_version as explanation_experiment_version,
                          x.prompt_version as explanation_prompt_version,
                          p.id as proposal_id,
                          p.status as proposal_status,
                          p.explanation as proposal_explanation,
                          p.parameter as proposal_parameter,
                          p.current_value as proposal_current_value,
                          p.proposed_value as proposal_proposed_value,
                          p.created_at as proposal_created_at,
                          p.rerun_entry_id as proposal_rerun_entry_id
                        from public.research_hub_cards h
                        join public.research_experiments e
                          on e.id = h.experiment_id
                        left join public.strategy_candidates c
                          on c.id = e.candidate_id
                        left join lateral (
                          select count(*) as window_count
                          from public.research_experiment_windows rw
                          where rw.experiment_id = e.id
                        ) w on true
                        left join lateral (
                          select *
                          from public.research_experiment_explanations rx
                          where rx.experiment_id = e.id
                          order by rx.created_at desc, rx.id desc
                          limit 1
                        ) x on true
                        left join lateral (
                          select *
                          from public.research_ai_proposals rp
                          where e.id = any(rp.experiment_ids)
                          order by rp.created_at desc, rp.id desc
                          limit 1
                        ) p on true
                        order by h.added_at desc
                        """
                    )
                    return [dict(row) for row in await cur.fetchall()]
        except Exception as exc:
            raise ResearchHubRepositoryError(
                f"Research Hub cards unavailable: {type(exc).__name__}"
            ) from exc

    async def strategy_names(
        self, *, candidate_ids: list[str]
    ) -> dict[str, dict[str, Any]]:
        """Candidate id -> human name, number and status, for the queue job
        cards (the status lets the Research Hub tell validated strategies
        and Challengers apart)."""
        ids = [i for i in candidate_ids if i]
        if not ids:
            return {}
        try:
            async with self._connection() as conn:
                async with conn.cursor() as cur:
                    await cur.execute(
                        """
                        select id::text as id, full_name, strategy_number, status
                          from public.strategy_candidates
                         where id::text = any(%s)
                        """,
                        (ids,),
                    )
                    return {row["id"]: dict(row) for row in await cur.fetchall()}
        except Exception as exc:
            raise ResearchHubRepositoryError(
                f"Strategy names unavailable: {type(exc).__name__}"
            ) from exc

    async def add_card(
        self, *, experiment_id: UUID, added_by: str | None
    ) -> bool:
        """True when the card was added, False when it already existed."""
        try:
            async with self._connection() as conn:
                async with conn.cursor() as cur:
                    await cur.execute(
                        """
                        insert into public.research_hub_cards
                          (experiment_id, added_by)
                        values (%s, %s)
                        on conflict (experiment_id) do nothing
                        returning experiment_id
                        """,
                        (experiment_id, added_by),
                    )
                    added = await cur.fetchone() is not None
                await conn.commit()
                return added
        except ForeignKeyViolation as exc:
            raise ResearchHubExperimentNotFound(
                "Research experiment not found"
            ) from exc
        except Exception as exc:
            raise ResearchHubRepositoryError(
                f"Research Hub card not saved: {type(exc).__name__}"
            ) from exc

    async def remove_card(self, *, experiment_id: UUID) -> bool:
        try:
            async with self._connection() as conn:
                async with conn.cursor() as cur:
                    await cur.execute(
                        """
                        delete from public.research_hub_cards
                        where experiment_id = %s
                        returning experiment_id
                        """,
                        (experiment_id,),
                    )
                    removed = await cur.fetchone() is not None
                await conn.commit()
                return removed
        except Exception as exc:
            raise ResearchHubRepositoryError(
                f"Research Hub card not removed: {type(exc).__name__}"
            ) from exc

    async def get_explanation(
        self,
        *,
        experiment_id: UUID,
        experiment_version: str,
        prompt_version: str,
    ) -> dict[str, Any] | None:
        try:
            async with self._connection() as conn:
                async with conn.cursor() as cur:
                    await cur.execute(
                        """
                        select *
                        from public.research_experiment_explanations
                        where experiment_id = %s
                          and experiment_version = %s
                          and prompt_version = %s
                        """,
                        (experiment_id, experiment_version, prompt_version),
                    )
                    row = await cur.fetchone()
                    return dict(row) if row else None
        except Exception as exc:
            raise ResearchHubRepositoryError(
                f"Research explanation unavailable: {type(exc).__name__}"
            ) from exc

    async def save_explanation(
        self,
        *,
        experiment_id: UUID,
        experiment_version: str,
        prompt_version: str,
        explanation: str,
        provider: str,
        model: str,
        input_tokens: int,
        output_tokens: int,
        estimated_cost_usd: Decimal,
    ) -> dict[str, Any]:
        """Store one answer; a concurrent duplicate keeps the first one."""
        try:
            async with self._connection() as conn:
                async with conn.cursor() as cur:
                    await cur.execute(
                        """
                        insert into public.research_experiment_explanations (
                          experiment_id, experiment_version, prompt_version,
                          explanation, provider, model, input_tokens,
                          output_tokens, estimated_cost_usd
                        )
                        values (%s, %s, %s, %s, %s, %s, %s, %s, %s)
                        on conflict
                          (experiment_id, experiment_version, prompt_version)
                          do nothing
                        """,
                        (
                            experiment_id,
                            experiment_version,
                            prompt_version,
                            explanation,
                            provider,
                            model,
                            int(input_tokens),
                            int(output_tokens),
                            estimated_cost_usd,
                        ),
                    )
                    await cur.execute(
                        """
                        select *
                        from public.research_experiment_explanations
                        where experiment_id = %s
                          and experiment_version = %s
                          and prompt_version = %s
                        """,
                        (experiment_id, experiment_version, prompt_version),
                    )
                    row = await cur.fetchone()
                await conn.commit()
                return dict(row)
        except Exception as exc:
            raise ResearchHubRepositoryError(
                f"Research explanation not saved: {type(exc).__name__}"
            ) from exc
