from __future__ import annotations

from contextlib import asynccontextmanager
from typing import Any, AsyncIterator
from uuid import UUID

from psycopg import AsyncConnection
from psycopg.rows import dict_row
from psycopg.types.json import Jsonb

from app.services.paper_experiments import (
    PaperExperimentError,
    build_experiment_definition,
    choose_variant,
    event_status,
    normalize_runtime_variants,
    validate_event_transition,
)


class PaperExperimentRepositoryError(RuntimeError):
    pass


class PostgresPaperExperimentRepository:
    def __init__(self, *, database_url: str) -> None:
        if not database_url:
            raise ValueError(
                "DATABASE_URL is required for paper experiments"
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

    @staticmethod
    def _decorate_status(row: dict[str, Any]) -> dict[str, Any]:
        event_type = str(
            row.get("latest_event_type") or "created"
        ).lower()
        return {
            **row,
            "status": event_status(event_type),
            "authority": {
                "execution_authority": False,
                "paper_mutation_authority": False,
                "risk_guard_mutation_authority": False,
                "promotion_authority": False,
                "live_execution_authority": False,
            },
        }

    async def create_experiment(
        self,
        *,
        experiment_key: str,
        name: str,
        hypothesis: str,
        assignment_salt: str,
        variants: list[dict[str, Any]],
        metrics_contract: dict[str, Any] | None = None,
    ) -> tuple[dict[str, Any], bool]:
        definition = build_experiment_definition(
            experiment_key=experiment_key,
            name=name,
            hypothesis=hypothesis,
            assignment_salt=assignment_salt,
            variants=variants,
            metrics_contract=metrics_contract,
        )
        try:
            async with self._connection() as conn:
                async with conn.cursor() as cur:
                    await cur.execute(
                        """
                        insert into public.paper_experiments (
                          experiment_key,
                          name,
                          hypothesis,
                          policy_version,
                          assignment_salt,
                          enrollment_policy,
                          variants,
                          metrics_contract,
                          definition_fingerprint
                        )
                        values (%s, %s, %s, %s, %s, %s, %s, %s, %s)
                        on conflict (experiment_key) do nothing
                        returning *
                        """,
                        (
                            definition["experiment_key"],
                            definition["name"],
                            definition["hypothesis"],
                            definition["policy_version"],
                            definition["assignment_salt"],
                            definition["enrollment_policy"],
                            Jsonb(definition["variants"]),
                            Jsonb(definition["metrics_contract"]),
                            definition["definition_fingerprint"],
                        ),
                    )
                    row = await cur.fetchone()
                    created = row is not None
                    if row is None:
                        await cur.execute(
                            """
                            select *
                            from public.paper_experiments
                            where experiment_key = %s
                            """,
                            (definition["experiment_key"],),
                        )
                        row = await cur.fetchone()
                    if row is None:
                        raise PaperExperimentRepositoryError(
                            "paper experiment insert returned no row"
                        )
                    if (
                        row["definition_fingerprint"]
                        != definition["definition_fingerprint"]
                    ):
                        raise PaperExperimentRepositoryError(
                            "experiment_key already exists with a different definition"
                        )
                    if created:
                        await cur.execute(
                            """
                            insert into public.paper_experiment_events (
                              experiment_id,
                              event_type,
                              details
                            )
                            values (%s, 'created', %s)
                            """,
                            (
                                row["id"],
                                Jsonb(
                                    {
                                        "policy_version": (
                                            definition["policy_version"]
                                        ),
                                        "definition_fingerprint": (
                                            definition[
                                                "definition_fingerprint"
                                            ]
                                        ),
                                    }
                                ),
                            ),
                        )
                        latest_event_type = "created"
                    else:
                        await cur.execute(
                            """
                            select event_type
                            from public.paper_experiment_events
                            where experiment_id = %s
                            order by created_at desc, id desc
                            limit 1
                            """,
                            (row["id"],),
                        )
                        latest = await cur.fetchone()
                        latest_event_type = (
                            str(latest["event_type"])
                            if latest is not None
                            else "created"
                        )
                    result = dict(row)
                    result["latest_event_type"] = latest_event_type
                    return self._decorate_status(result), created
        except PaperExperimentRepositoryError:
            raise
        except Exception as exc:
            raise PaperExperimentRepositoryError(
                f"paper experiment create failed: {exc}"
            ) from exc

    async def get_experiment(
        self,
        *,
        experiment_id: UUID,
    ) -> dict[str, Any] | None:
        try:
            async with self._connection() as conn:
                async with conn.cursor() as cur:
                    await cur.execute(
                        """
                        select
                          e.*,
                          latest.event_type as latest_event_type,
                          latest.created_at as status_at
                        from public.paper_experiments e
                        left join lateral (
                          select event_type, created_at
                          from public.paper_experiment_events pe
                          where pe.experiment_id = e.id
                          order by pe.created_at desc, pe.id desc
                          limit 1
                        ) latest on true
                        where e.id = %s
                        """,
                        (experiment_id,),
                    )
                    row = await cur.fetchone()
                    if row is None:
                        return None
                    result = self._decorate_status(dict(row))
            result["variant_metrics"] = await self.variant_metrics(
                experiment_id=experiment_id
            )
            return result
        except PaperExperimentRepositoryError:
            raise
        except Exception as exc:
            raise PaperExperimentRepositoryError(
                f"paper experiment read failed: {exc}"
            ) from exc

    async def get_experiment_by_key(
        self,
        *,
        experiment_key: str,
    ) -> dict[str, Any] | None:
        try:
            async with self._connection() as conn:
                async with conn.cursor() as cur:
                    await cur.execute(
                        """
                        select id
                        from public.paper_experiments
                        where experiment_key = %s
                        """,
                        (experiment_key,),
                    )
                    row = await cur.fetchone()
            if row is None:
                return None
            return await self.get_experiment(
                experiment_id=row["id"]
            )
        except PaperExperimentRepositoryError:
            raise
        except Exception as exc:
            raise PaperExperimentRepositoryError(
                f"paper experiment key read failed: {exc}"
            ) from exc

    async def list_experiments(
        self,
        *,
        limit: int = 50,
    ) -> list[dict[str, Any]]:
        if not 1 <= limit <= 200:
            raise ValueError("limit must be between 1 and 200")
        try:
            async with self._connection() as conn:
                async with conn.cursor() as cur:
                    await cur.execute(
                        """
                        select
                          e.*,
                          latest.event_type as latest_event_type,
                          latest.created_at as status_at
                        from public.paper_experiments e
                        left join lateral (
                          select event_type, created_at
                          from public.paper_experiment_events pe
                          where pe.experiment_id = e.id
                          order by pe.created_at desc, pe.id desc
                          limit 1
                        ) latest on true
                        order by e.created_at desc, e.id desc
                        limit %s
                        """,
                        (limit,),
                    )
                    rows = [
                        self._decorate_status(dict(row))
                        for row in await cur.fetchall()
                    ]
            for row in rows:
                row["variant_metrics"] = await self.variant_metrics(
                    experiment_id=row["id"]
                )
            return rows
        except PaperExperimentRepositoryError:
            raise
        except Exception as exc:
            raise PaperExperimentRepositoryError(
                f"paper experiment list failed: {exc}"
            ) from exc

    async def append_event(
        self,
        *,
        experiment_id: UUID,
        event_type: str,
        details: dict[str, Any] | None = None,
    ) -> dict[str, Any]:
        normalized_event = event_type.strip().lower()
        try:
            async with self._connection() as conn:
                async with conn.cursor() as cur:
                    await cur.execute(
                        """
                        select id, variants
                        from public.paper_experiments
                        where id = %s
                        for update
                        """,
                        (experiment_id,),
                    )
                    experiment = await cur.fetchone()
                    if experiment is None:
                        raise PaperExperimentRepositoryError(
                            "paper experiment not found"
                        )
                    await cur.execute(
                        """
                        select event_type
                        from public.paper_experiment_events
                        where experiment_id = %s
                        order by created_at desc, id desc
                        limit 1
                        """,
                        (experiment_id,),
                    )
                    latest = await cur.fetchone()
                    current = (
                        str(latest["event_type"])
                        if latest is not None
                        else "created"
                    )
                    validate_event_transition(
                        current_event=current,
                        next_event=normalized_event,
                    )
                    if (
                        normalized_event == "started"
                        and current != "started"
                    ):
                        normalize_runtime_variants(
                            list(experiment["variants"])
                        )
                        await cur.execute(
                            """
                            select variant_key, count(*)::int as count
                            from public.paper_experiment_assignments
                            where experiment_id = %s
                            group by variant_key
                            """,
                            (experiment_id,),
                        )
                        assignment_counts = {
                            str(row["variant_key"]): int(row["count"])
                            for row in await cur.fetchall()
                        }
                        required_variants = {
                            str(item.get("key") or "")
                            for item in list(experiment["variants"])
                            if isinstance(item, dict)
                        }
                        missing_variants = sorted(
                            key
                            for key in required_variants
                            if assignment_counts.get(key, 0) <= 0
                        )
                        if missing_variants:
                            raise PaperExperimentRepositoryError(
                                "cannot start PAPER experiment before every "
                                "variant has at least one assigned agent: "
                                + ",".join(missing_variants)
                            )
                    if current == normalized_event:
                        return {
                            "experiment_id": experiment_id,
                            "event_type": current,
                            "reused": True,
                        }
                    await cur.execute(
                        """
                        insert into public.paper_experiment_events (
                          experiment_id,
                          event_type,
                          details
                        )
                        values (%s, %s, %s)
                        returning *
                        """,
                        (
                            experiment_id,
                            normalized_event,
                            Jsonb(details or {}),
                        ),
                    )
                    row = await cur.fetchone()
                    return {
                        **dict(row),
                        "reused": False,
                    }
        except (PaperExperimentError, PaperExperimentRepositoryError):
            raise
        except Exception as exc:
            raise PaperExperimentRepositoryError(
                f"paper experiment event failed: {exc}"
            ) from exc

    async def assign_agent(
        self,
        *,
        experiment_id: UUID,
        agent_id: UUID,
    ) -> dict[str, Any]:
        try:
            async with self._connection() as conn:
                async with conn.cursor() as cur:
                    await cur.execute(
                        """
                        select *
                        from public.paper_experiments
                        where id = %s
                        for update
                        """,
                        (experiment_id,),
                    )
                    experiment = await cur.fetchone()
                    if experiment is None:
                        raise PaperExperimentRepositoryError(
                            "paper experiment not found"
                        )
                    await cur.execute(
                        """
                        select event_type
                        from public.paper_experiment_events
                        where experiment_id = %s
                        order by created_at desc, id desc
                        limit 1
                        """,
                        (experiment_id,),
                    )
                    latest_row = await cur.fetchone()
                    latest = str(
                        latest_row["event_type"]
                        if latest_row is not None
                        else "created"
                    ).lower()
                    if latest != "created":
                        raise PaperExperimentRepositoryError(
                            "PAPER experiment assignments are frozen "
                            "after the experiment starts"
                        )
                    await cur.execute(
                        """
                        select
                          id,
                          execution_mode,
                          status,
                          execution_role
                        from public.agents
                        where id = %s
                        """,
                        (agent_id,),
                    )
                    agent = await cur.fetchone()
                    if agent is None:
                        raise PaperExperimentRepositoryError(
                            "agent not found"
                        )
                    if (
                        str(agent["execution_mode"]).lower() != "paper"
                        or str(agent["status"]).lower() != "active"
                        or str(
                            agent.get("execution_role") or "evolution"
                        ).lower()
                        != "evolution"
                    ):
                        raise PaperExperimentRepositoryError(
                            "paper experiment assignment requires an "
                            "active PAPER evolution agent"
                        )
                    variant_key, fingerprint = choose_variant(
                        experiment_id=experiment_id,
                        definition_fingerprint=str(
                            experiment["definition_fingerprint"]
                        ),
                        assignment_salt=str(
                            experiment["assignment_salt"]
                        ),
                        agent_id=agent_id,
                        variants=list(experiment["variants"]),
                    )
                    await cur.execute(
                        """
                        insert into public.paper_experiment_assignments (
                          experiment_id,
                          agent_id,
                          variant_key,
                          assignment_fingerprint
                        )
                        values (%s, %s, %s, %s)
                        on conflict (experiment_id, agent_id) do nothing
                        returning *
                        """,
                        (
                            experiment_id,
                            agent_id,
                            variant_key,
                            fingerprint,
                        ),
                    )
                    row = await cur.fetchone()
                    if row is None:
                        await cur.execute(
                            """
                            select *
                            from public.paper_experiment_assignments
                            where experiment_id = %s
                              and agent_id = %s
                            """,
                            (experiment_id, agent_id),
                        )
                        row = await cur.fetchone()
                    if row is None:
                        raise PaperExperimentRepositoryError(
                            "paper experiment assignment returned no row"
                        )
                    if (
                        row["variant_key"] != variant_key
                        or row["assignment_fingerprint"] != fingerprint
                    ):
                        raise PaperExperimentRepositoryError(
                            "persisted assignment conflicts with deterministic assignment"
                        )
                    return dict(row)
        except PaperExperimentRepositoryError:
            raise
        except Exception as exc:
            raise PaperExperimentRepositoryError(
                f"paper experiment assignment failed: {exc}"
            ) from exc

    async def get_active_runtime_assignments(
        self,
        *,
        agent_id: UUID,
    ) -> list[dict[str, Any]]:
        try:
            async with self._connection() as conn:
                async with conn.cursor() as cur:
                    await cur.execute(
                        """
                        select
                          a.id as assignment_id,
                          a.experiment_id,
                          a.variant_key,
                          a.assignment_fingerprint,
                          e.definition_fingerprint,
                          e.policy_version,
                          e.variants
                        from public.paper_experiment_assignments a
                        join public.paper_experiments e
                          on e.id = a.experiment_id
                        join lateral (
                          select pe.event_type
                          from public.paper_experiment_events pe
                          where pe.experiment_id = a.experiment_id
                          order by pe.created_at desc, pe.id desc
                          limit 1
                        ) latest on true
                        where a.agent_id = %s
                          and latest.event_type = 'started'
                        order by a.assigned_at asc, a.id asc
                        """,
                        (agent_id,),
                    )
                    return [
                        dict(row)
                        for row in await cur.fetchall()
                    ]
        except Exception as exc:
            raise PaperExperimentRepositoryError(
                f"active PAPER experiment runtime assignment read failed: {exc}"
            ) from exc

    async def list_active_paper_agents(
        self,
    ) -> list[dict[str, Any]]:
        try:
            async with self._connection() as conn:
                async with conn.cursor() as cur:
                    await cur.execute(
                        """
                        select id, agent_number, lineage
                        from public.agents
                        where execution_mode = 'paper'
                          and status = 'active'
                          and execution_role = 'evolution'
                        order by agent_number asc, id asc
                        """
                    )
                    return [
                        dict(row)
                        for row in await cur.fetchall()
                    ]
        except Exception as exc:
            raise PaperExperimentRepositoryError(
                f"active PAPER agent read failed: {exc}"
            ) from exc

    async def record_decision_exposures(
        self,
        *,
        agent_id: UUID,
        decision_id: UUID,
        context_snapshot: dict[str, Any] | None = None,
        assignment_ids: list[UUID] | None = None,
    ) -> int:
        if assignment_ids == []:
            return 0
        try:
            async with self._connection() as conn:
                async with conn.cursor() as cur:
                    await cur.execute(
                        """
                        select id, intelligence_run_id
                        from public.agent_decisions
                        where id = %s
                          and agent_id = %s
                        """,
                        (decision_id, agent_id),
                    )
                    decision = await cur.fetchone()
                    if decision is None:
                        raise PaperExperimentRepositoryError(
                            "decision does not belong to assigned agent"
                        )
                    await cur.execute(
                        """
                        select
                          a.id as assignment_id,
                          a.experiment_id,
                          a.variant_key
                        from public.paper_experiment_assignments a
                        join lateral (
                          select pe.event_type
                          from public.paper_experiment_events pe
                          where pe.experiment_id = a.experiment_id
                          order by pe.created_at desc, pe.id desc
                          limit 1
                        ) latest on true
                        where a.agent_id = %s
                          and latest.event_type = 'started'
                          and (
                            %s::uuid[] is null
                            or a.id = any(%s::uuid[])
                          )
                        order by a.assigned_at asc, a.id asc
                        """,
                        (
                            agent_id,
                            assignment_ids,
                            assignment_ids,
                        ),
                    )
                    assignments = await cur.fetchall()
                    inserted = 0
                    for assignment in assignments:
                        await cur.execute(
                            """
                            insert into public.paper_experiment_exposures (
                              experiment_id,
                              assignment_id,
                              agent_id,
                              decision_id,
                              intelligence_run_id,
                              variant_key,
                              context_snapshot
                            )
                            values (%s, %s, %s, %s, %s, %s, %s)
                            on conflict (experiment_id, decision_id)
                            do nothing
                            returning id
                            """,
                            (
                                assignment["experiment_id"],
                                assignment["assignment_id"],
                                agent_id,
                                decision_id,
                                decision["intelligence_run_id"],
                                assignment["variant_key"],
                                Jsonb(context_snapshot or {}),
                            ),
                        )
                        if await cur.fetchone() is not None:
                            inserted += 1
                    return inserted
        except PaperExperimentRepositoryError:
            raise
        except Exception as exc:
            raise PaperExperimentRepositoryError(
                f"paper experiment exposure failed: {exc}"
            ) from exc

    async def variant_metrics(
        self,
        *,
        experiment_id: UUID,
    ) -> list[dict[str, Any]]:
        try:
            async with self._connection() as conn:
                async with conn.cursor() as cur:
                    await cur.execute(
                        """
                        select variants
                        from public.paper_experiments
                        where id = %s
                        """,
                        (experiment_id,),
                    )
                    experiment = await cur.fetchone()
                    if experiment is None:
                        return []
                    variants = list(experiment["variants"])

                    await cur.execute(
                        """
                        select variant_key, count(*)::int as assignments
                        from public.paper_experiment_assignments
                        where experiment_id = %s
                        group by variant_key
                        """,
                        (experiment_id,),
                    )
                    assignment_counts = {
                        str(row["variant_key"]): int(
                            row["assignments"]
                        )
                        for row in await cur.fetchall()
                    }

                    await cur.execute(
                        """
                        select variant_key, count(*)::int as exposures
                        from public.paper_experiment_exposures
                        where experiment_id = %s
                        group by variant_key
                        """,
                        (experiment_id,),
                    )
                    exposure_counts = {
                        str(row["variant_key"]): int(
                            row["exposures"]
                        )
                        for row in await cur.fetchall()
                    }

                    await cur.execute(
                        """
                        with matched as (
                          select distinct
                            x.variant_key,
                            t.id as outcome_id,
                            t.outcome,
                            t.net_trade_pnl_usd,
                            t.net_return_pct,
                            t.mfe_pct,
                            t.mae_pct,
                            t.exchange_fee_usd,
                            t.slippage_cost_usd,
                            t.entry_ai_cost_usd,
                            t.economic_pnl_after_entry_ai_cost_usd
                          from public.paper_experiment_exposures x
                          join public.trade_learning_outcomes t
                            on x.decision_id = any(t.entry_decision_ids)
                          where x.experiment_id = %s
                        )
                        select
                          variant_key,
                          count(*)::int as outcomes,
                          count(*) filter (
                            where outcome = 'win'
                          )::int as wins,
                          count(*) filter (
                            where outcome = 'loss'
                          )::int as losses,
                          avg(net_return_pct) as mean_net_return_pct,
                          sum(net_trade_pnl_usd) as net_trade_pnl_usd,
                          sum(
                            economic_pnl_after_entry_ai_cost_usd
                          ) as economic_pnl_after_entry_ai_cost_usd,
                          avg(mfe_pct) as mean_mfe_pct,
                          avg(mae_pct) as mean_mae_pct,
                          sum(exchange_fee_usd) as exchange_fee_usd,
                          sum(slippage_cost_usd) as slippage_cost_usd,
                          sum(entry_ai_cost_usd) as entry_ai_cost_usd
                        from matched
                        group by variant_key
                        """,
                        (experiment_id,),
                    )
                    outcomes = {
                        str(row["variant_key"]): dict(row)
                        for row in await cur.fetchall()
                    }

            result: list[dict[str, Any]] = []
            for variant in variants:
                key = str(variant.get("key") or "")
                row = outcomes.get(key, {})
                sample_count = int(row.get("outcomes") or 0)
                wins = int(row.get("wins") or 0)
                result.append(
                    {
                        "variant_key": key,
                        "assignments": assignment_counts.get(
                            key, 0
                        ),
                        "exposures": exposure_counts.get(key, 0),
                        "outcomes": sample_count,
                        "wins": wins,
                        "losses": int(row.get("losses") or 0),
                        "win_rate_pct": (
                            (wins / sample_count) * 100
                            if sample_count
                            else None
                        ),
                        "mean_net_return_pct": row.get(
                            "mean_net_return_pct"
                        ),
                        "net_trade_pnl_usd": row.get(
                            "net_trade_pnl_usd"
                        ),
                        "economic_pnl_after_entry_ai_cost_usd": (
                            row.get(
                                "economic_pnl_after_entry_ai_cost_usd"
                            )
                        ),
                        "mean_mfe_pct": row.get("mean_mfe_pct"),
                        "mean_mae_pct": row.get("mean_mae_pct"),
                        "exchange_fee_usd": row.get(
                            "exchange_fee_usd"
                        ),
                        "slippage_cost_usd": row.get(
                            "slippage_cost_usd"
                        ),
                        "entry_ai_cost_usd": row.get(
                            "entry_ai_cost_usd"
                        ),
                    }
                )
            return result
        except Exception as exc:
            raise PaperExperimentRepositoryError(
                f"paper experiment metrics failed: {exc}"
            ) from exc
