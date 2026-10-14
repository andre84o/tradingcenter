from __future__ import annotations

from contextlib import asynccontextmanager
from typing import Any, AsyncIterator
from uuid import UUID

from psycopg import AsyncConnection
from psycopg.rows import dict_row
from psycopg.types.json import Jsonb

from app.services.hypothesis_history import prior_hypothesis_record
from app.services.knowledge_bank import to_json_compatible


class ClosedLearningEvolutionRepositoryError(RuntimeError):
    pass


EVOLUTION_TRACK_RULE = "rule_knowledge"
EVOLUTION_TRACK_PARAMETER = "parameter_genome"
EVOLUTION_TRACKS = (
    EVOLUTION_TRACK_RULE,
    EVOLUTION_TRACK_PARAMETER,
)
LOSS_ONLY_RESEARCH_TRIGGERS = (
    "loss_only_cost_aware_entry_quality_v1",
    "loss_only_cost_aware_profit_giveback_v1",
    "loss_dominant_cost_aware_entry_quality_v1",
    "loss_dominant_cost_aware_profit_giveback_v1",
)
# Admission limits are persisted in the runs table, not a worker-local cache.
LOSS_ONLY_MAX_RUNS_PER_24H = 1
LOSS_ONLY_MAX_PENDING_PARAMETER_RUNS = 1


class PostgresClosedLearningEvolutionRepository:
    def __init__(self, *, database_url: str) -> None:
        if not database_url:
            raise ValueError(
                "DATABASE_URL is required for closed learning evolution"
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

    async def enqueue(
        self,
        *,
        trigger_id: int,
        trigger_fingerprint: str,
        synthesis_fingerprint: str,
        hypothesis_identity_fingerprint: str,
    ) -> dict[str, Any]:
        try:
            async with self._connection() as conn:
                async with conn.cursor() as cur:
                    await cur.execute(
                        """
                        insert into public.closed_learning_evolution_runs (
                            trigger_id,
                            trigger_fingerprint,
                            synthesis_fingerprint,
                            hypothesis_identity_fingerprint
                        )
                        values (%s, %s, %s, %s)
                        on conflict (trigger_fingerprint)
                        do nothing
                        returning *
                        """,
                        (
                            int(trigger_id),
                            trigger_fingerprint,
                            synthesis_fingerprint,
                            hypothesis_identity_fingerprint,
                        ),
                    )
                    row = await cur.fetchone()
                    reused = row is None
                    if row is None:
                        await cur.execute(
                            """
                            select *
                              from public.closed_learning_evolution_runs
                             where trigger_fingerprint = %s
                             limit 1
                            """,
                            (trigger_fingerprint,),
                        )
                        row = await cur.fetchone()
                    if row is None:
                        raise ClosedLearningEvolutionRepositoryError(
                            "Evolution run was not persisted"
                        )
                    if (
                        int(row["trigger_id"]) != int(trigger_id)
                        or str(row["synthesis_fingerprint"])
                        != synthesis_fingerprint
                        or str(row["hypothesis_identity_fingerprint"])
                        != hypothesis_identity_fingerprint
                    ):
                        raise ClosedLearningEvolutionRepositoryError(
                            "Evolution run fingerprint collision detected"
                        )
                    result = dict(row)
                    result["reused"] = reused
                    return result
        except ClosedLearningEvolutionRepositoryError:
            raise
        except Exception as exc:
            raise ClosedLearningEvolutionRepositoryError(
                f"Evolution enqueue failed: {exc}"
            ) from exc

    async def enqueue_parameter_run(
        self,
        *,
        source_candidate_id: UUID,
        trigger_fingerprint: str,
        synthesis_fingerprint: str,
        hypothesis_identity_fingerprint: str,
        loss_only_admission: bool = False,
    ) -> dict[str, Any]:
        """Queue one autonomous parameter-genome evolution run.

        Three database barriers make this idempotent across restarts and
        overlapping learning workers: the trigger fingerprint, the source
        candidate and the parameter hypothesis identity are each unique.
        A repeated hypothesis returns the existing run with reused=True.
        """

        try:
            async with self._connection() as conn:
                async with conn.cursor() as cur:
                    if loss_only_admission:
                        # Serialize admission across all loss-only hypotheses.
                        # The existing per-identity advisory lock prevents
                        # duplicates; this lock additionally bounds throughput.
                        await cur.execute(
                            "select pg_advisory_xact_lock(hashtextextended(%s, 0))",
                            ("closed-learning-loss-research-admission-v1",),
                        )
                    await cur.execute(
                        """
                        select pg_advisory_xact_lock(
                            hashtextextended(%s, 0)
                        )
                        """,
                        (
                            "closed-learning-parameter:"
                            + hypothesis_identity_fingerprint,
                        ),
                    )
                    await cur.execute(
                        """
                        select *
                          from public.closed_learning_evolution_runs
                         where evolution_track = 'parameter_genome'
                           and (
                             hypothesis_identity_fingerprint = %s
                             or trigger_fingerprint = %s
                             or source_candidate_id = %s
                           )
                         order by created_at asc, id asc
                         limit 1
                        """,
                        (
                            hypothesis_identity_fingerprint,
                            trigger_fingerprint,
                            source_candidate_id,
                        ),
                    )
                    existing = await cur.fetchone()
                    if existing is not None:
                        result = dict(existing)
                        result["reused"] = True
                        return result

                    if loss_only_admission:
                        await cur.execute(
                            """
                            select
                              hypothesis->'autonomous_evolution'->'evidence'
                                ->>'research_trigger' as trigger
                            from public.strategy_candidates
                            where id = %s
                            """,
                            (source_candidate_id,),
                        )
                        candidate = await cur.fetchone()
                        if (
                            candidate is None
                            or candidate["trigger"] not in LOSS_ONLY_RESEARCH_TRIGGERS
                        ):
                            raise ClosedLearningEvolutionRepositoryError(
                                "Loss-only admission requires a verified loss research trigger"
                            )
                        await cur.execute(
                            """
                            select
                              count(*) filter (
                                where r.status in ('queued', 'running', 'claimed')
                              )::integer as pending_parameter_runs,
                              count(*) filter (
                                where r.created_at >= now() - interval '24 hours'
                                  and c.hypothesis->'autonomous_evolution'
                                    ->'evidence'->>'research_trigger' = any(%s)
                              )::integer as recent_loss_only_runs
                            from public.closed_learning_evolution_runs r
                            left join public.strategy_candidates c
                              on c.id = r.source_candidate_id
                            where r.evolution_track = 'parameter_genome'
                            """,
                            (list(LOSS_ONLY_RESEARCH_TRIGGERS),),
                        )
                        quota = await cur.fetchone()
                        if quota is None:
                            raise ClosedLearningEvolutionRepositoryError(
                                "Missing loss-only admission counter"
                            )
                        pending = int(quota["pending_parameter_runs"])
                        recent = int(quota["recent_loss_only_runs"])
                        if (
                            pending >= LOSS_ONLY_MAX_PENDING_PARAMETER_RUNS
                            or recent >= LOSS_ONLY_MAX_RUNS_PER_24H
                        ):
                            return {
                                "reused": False,
                                "quota_blocked": True,
                                "reason": (
                                    "parameter_research_already_pending"
                                    if pending >= LOSS_ONLY_MAX_PENDING_PARAMETER_RUNS
                                    else "loss_research_24h_budget_exhausted"
                                ),
                                "pending_parameter_runs": pending,
                                "recent_loss_only_runs": recent,
                            }

                    await cur.execute(
                        """
                        insert into public.closed_learning_evolution_runs (
                            evolution_track,
                            trigger_id,
                            source_candidate_id,
                            trigger_fingerprint,
                            synthesis_fingerprint,
                            hypothesis_identity_fingerprint
                        )
                        values ('parameter_genome', null, %s, %s, %s, %s)
                        returning *
                        """,
                        (
                            source_candidate_id,
                            trigger_fingerprint,
                            synthesis_fingerprint,
                            hypothesis_identity_fingerprint,
                        ),
                    )
                    row = await cur.fetchone()
                    if row is None:
                        raise ClosedLearningEvolutionRepositoryError(
                            "Parameter evolution run was not persisted"
                        )
                    result = dict(row)
                    result["reused"] = False
                    return result
        except ClosedLearningEvolutionRepositoryError:
            raise
        except Exception as exc:
            raise ClosedLearningEvolutionRepositoryError(
                f"Parameter evolution enqueue failed: {exc}"
            ) from exc

    async def get_parameter_hypothesis_run(
        self,
        *,
        hypothesis_identity_fingerprint: str,
    ) -> dict[str, Any] | None:
        try:
            async with self._connection() as conn:
                async with conn.cursor() as cur:
                    await cur.execute(
                        """
                        select *
                          from public.closed_learning_evolution_runs
                         where evolution_track = 'parameter_genome'
                           and hypothesis_identity_fingerprint = %s
                         limit 1
                        """,
                        (hypothesis_identity_fingerprint,),
                    )
                    row = await cur.fetchone()
                    return dict(row) if row is not None else None
        except Exception as exc:
            raise ClosedLearningEvolutionRepositoryError(
                f"Parameter hypothesis lookup failed: {exc}"
            ) from exc

    async def list_bridge_candidates(
        self,
        *,
        limit: int = 50,
        bridge_version: str,
    ) -> list[dict[str, Any]]:
        """Completed SUCCESS runs without a terminal bridge decision.

        Terminal decisions (CREATED / EXISTING / BLOCKED) recorded by the
        current bridge version are not re-scanned; WAITING runs are, so new
        Evidence Policy support is picked up without re-running history.
        """

        if not 1 <= limit <= 500:
            raise ValueError("limit must be between 1 and 500")
        try:
            async with self._connection() as conn:
                async with conn.cursor() as cur:
                    await cur.execute(
                        """
                        select *
                          from public.closed_learning_evolution_runs
                         where status = 'completed'
                           and coalesce(
                                 artifacts->'e4_comparison'->>'classification',
                                 artifacts->'p5_comparison'->>'classification'
                               ) = 'SUCCESS'
                           and not (
                             coalesce(
                               artifacts->'autonomous_bridge'
                                 ->>'bridge_version',
                               ''
                             ) = %s
                             and coalesce(
                               artifacts->'autonomous_bridge'->>'status',
                               ''
                             ) in (
                               'CREATED',
                               'EXISTING',
                               'DUPLICATE_CHILD_GENOME',
                               'BLOCKED'
                             )
                           )
                           and not (
                             coalesce(
                               artifacts->'autonomous_bridge'->>'status',
                               ''
                             ) = 'WAITING'
                             and nullif(
                               artifacts->'autonomous_bridge'
                                 ->>'decided_at',
                               ''
                             )::timestamptz
                               > now() - interval '60 minutes'
                           )
                         order by created_at asc, id asc
                         limit %s
                        """,
                        (bridge_version, limit),
                    )
                    return [dict(row) for row in await cur.fetchall()]
        except Exception as exc:
            raise ClosedLearningEvolutionRepositoryError(
                f"Evolution bridge candidate read failed: {exc}"
            ) from exc

    async def record_bridge_decision(
        self,
        *,
        run_id: Any,
        decision: dict[str, Any],
    ) -> None:
        """Attach the latest bridge decision to a completed run (additive)."""

        try:
            async with self._connection() as conn:
                async with conn.cursor() as cur:
                    await cur.execute(
                        """
                        update public.closed_learning_evolution_runs
                           set artifacts = artifacts || jsonb_build_object(
                                 'autonomous_bridge',
                                 %s::jsonb || jsonb_build_object(
                                   'decided_at',
                                   now()
                                 )
                               ),
                               updated_at = now()
                         where id = %s
                           and status = 'completed'
                        """,
                        (
                            Jsonb(to_json_compatible(decision)),
                            run_id,
                        ),
                    )
        except Exception as exc:
            raise ClosedLearningEvolutionRepositoryError(
                f"Evolution bridge decision persistence failed: {exc}"
            ) from exc

    async def get_prior_hypotheses(
        self,
        *,
        limit: int = 1000,
    ) -> list[dict[str, Any]]:
        if not 1 <= limit <= 5000:
            raise ValueError("limit must be between 1 and 5000")
        try:
            async with self._connection() as conn:
                async with conn.cursor() as cur:
                    await cur.execute(
                        """
                        select
                          t.id as trigger_id,
                          t.trigger_fingerprint,
                          t.basis,
                          t.created_at,
                          r.id as run_id,
                          r.synthesis_fingerprint,
                          r.hypothesis_identity_fingerprint,
                          r.status
                        from public.knowledge_reevaluation_triggers t
                        left join public.closed_learning_evolution_runs r
                          on r.trigger_id = t.id
                        where jsonb_typeof(
                          t.basis->'hypothesis_synthesis'
                        ) = 'object'
                        order by t.created_at desc, t.id desc
                        limit %s
                        """,
                        (limit,),
                    )
                    result: list[dict[str, Any]] = []
                    for row in await cur.fetchall():
                        basis = row.get("basis") or {}
                        synthesis = (
                            basis.get("hypothesis_synthesis")
                            if isinstance(basis, dict)
                            else {}
                        )
                        synthesis = (
                            synthesis
                            if isinstance(synthesis, dict)
                            else {}
                        )
                        selected = synthesis.get("selected_hypothesis")
                        if not isinstance(selected, dict):
                            continue
                        record = prior_hypothesis_record(
                            selected_hypothesis=selected,
                            run_id=(
                                str(row["run_id"])
                                if row.get("run_id") is not None
                                else None
                            ),
                            trigger_id=int(row["trigger_id"]),
                            trigger_fingerprint=str(
                                row["trigger_fingerprint"]
                            ),
                            synthesis_fingerprint=(
                                str(row["synthesis_fingerprint"])
                                if row.get("synthesis_fingerprint")
                                is not None
                                else str(
                                    synthesis.get(
                                        "synthesis_fingerprint"
                                    )
                                    or ""
                                )
                                or None
                            ),
                        )
                        persisted_identity = row.get(
                            "hypothesis_identity_fingerprint"
                        )
                        if (
                            persisted_identity is not None
                            and record[
                                "hypothesis_identity_fingerprint"
                            ]
                            != str(persisted_identity)
                        ):
                            raise ClosedLearningEvolutionRepositoryError(
                                "Persisted hypothesis identity does not "
                                "match trigger synthesis"
                            )
                        record["status"] = (
                            str(row["status"])
                            if row.get("status") is not None
                            else "trigger_only"
                        )
                        record["created_at"] = row["created_at"]
                        result.append(record)
                    return result
        except ClosedLearningEvolutionRepositoryError:
            raise
        except Exception as exc:
            raise ClosedLearningEvolutionRepositoryError(
                f"Prior hypothesis history read failed: {exc}"
            ) from exc

    async def claim_next(
        self,
        *,
        worker_id: str,
        lease_minutes: int,
        tracks: tuple[str, ...] = (EVOLUTION_TRACK_RULE,),
    ) -> dict[str, Any] | None:
        if lease_minutes < 1:
            raise ValueError("lease_minutes must be at least 1")
        selected_tracks = [
            str(track)
            for track in tracks
            if str(track) in EVOLUTION_TRACKS
        ]
        if not selected_tracks:
            raise ValueError("at least one known evolution track is required")
        try:
            async with self._connection() as conn:
                async with conn.cursor() as cur:
                    await cur.execute(
                        """
                        select id
                          from public.closed_learning_evolution_runs
                         where status = 'queued'
                           and evolution_track = any(%s)
                         order by created_at asc, id asc
                         for update skip locked
                         limit 1
                        """,
                        (selected_tracks,),
                    )
                    selected = await cur.fetchone()
                    if selected is None:
                        return None
                    await cur.execute(
                        """
                        update public.closed_learning_evolution_runs
                           set status = 'running',
                               stage = case
                                   when stage = 'queued' then 'planning'
                                   else stage
                               end,
                               attempt_count = attempt_count + 1,
                               worker_id = %s,
                               claimed_at = now(),
                               lease_until = now()
                                   + (%s * interval '1 minute'),
                               error_metadata = '{}'::jsonb,
                               updated_at = now()
                         where id = %s
                        returning *
                        """,
                        (
                            worker_id,
                            lease_minutes,
                            selected["id"],
                        ),
                    )
                    run = await cur.fetchone()
                    if run is None:
                        raise ClosedLearningEvolutionRepositoryError(
                            "Claimed evolution run disappeared"
                        )
                    if (
                        str(run.get("evolution_track") or "")
                        == EVOLUTION_TRACK_PARAMETER
                    ):
                        result = dict(run)
                        result["trigger_basis"] = {}
                        return result
                    await cur.execute(
                        """
                        select basis
                          from public.knowledge_reevaluation_triggers
                         where id = %s
                         limit 1
                        """,
                        (run["trigger_id"],),
                    )
                    trigger = await cur.fetchone()
                    if trigger is None:
                        raise ClosedLearningEvolutionRepositoryError(
                            "Evolution source trigger disappeared"
                        )
                    result = dict(run)
                    result["trigger_basis"] = trigger["basis"]
                    return result
        except ClosedLearningEvolutionRepositoryError:
            raise
        except Exception as exc:
            raise ClosedLearningEvolutionRepositoryError(
                f"Evolution claim failed: {exc}"
            ) from exc

    async def save_artifact(
        self,
        *,
        run_id: UUID,
        worker_id: str,
        stage: str,
        artifact_key: str,
        artifact: dict[str, Any],
        lease_minutes: int,
    ) -> dict[str, Any]:
        if lease_minutes < 1:
            raise ValueError("lease_minutes must be at least 1")
        try:
            async with self._connection() as conn:
                async with conn.cursor() as cur:
                    await cur.execute(
                        """
                        update public.closed_learning_evolution_runs
                           set stage = %s,
                               artifacts = artifacts || %s,
                               lease_until = now()
                                   + (%s * interval '1 minute'),
                               updated_at = now()
                         where id = %s
                           and status = 'running'
                           and worker_id = %s
                        returning *
                        """,
                        (
                            stage,
                            Jsonb(
                                {
                                    artifact_key: to_json_compatible(
                                        artifact
                                    )
                                }
                            ),
                            lease_minutes,
                            run_id,
                            worker_id,
                        ),
                    )
                    row = await cur.fetchone()
                    if row is None:
                        raise ClosedLearningEvolutionRepositoryError(
                            "Evolution artifact write lost worker ownership"
                        )
                    return dict(row)
        except ClosedLearningEvolutionRepositoryError:
            raise
        except Exception as exc:
            raise ClosedLearningEvolutionRepositoryError(
                f"Evolution artifact persistence failed: {exc}"
            ) from exc

    async def complete(
        self,
        *,
        run_id: UUID,
        worker_id: str,
        projection_run_id: str | None,
    ) -> dict[str, Any]:
        try:
            async with self._connection() as conn:
                async with conn.cursor() as cur:
                    await cur.execute(
                        """
                        update public.closed_learning_evolution_runs
                           set status = 'completed',
                               stage = 'completed',
                               result_knowledge_projection_run_id = %s,
                               worker_id = null,
                               claimed_at = null,
                               lease_until = null,
                               error_metadata = '{}'::jsonb,
                               updated_at = now()
                         where id = %s
                           and status = 'running'
                           and worker_id = %s
                        returning *
                        """,
                        (projection_run_id, run_id, worker_id),
                    )
                    row = await cur.fetchone()
                    if row is None:
                        raise ClosedLearningEvolutionRepositoryError(
                            "Evolution completion lost worker ownership"
                        )
                    return dict(row)
        except ClosedLearningEvolutionRepositoryError:
            raise
        except Exception as exc:
            raise ClosedLearningEvolutionRepositoryError(
                f"Evolution completion failed: {exc}"
            ) from exc

    async def mark_terminal(
        self,
        *,
        run_id: UUID,
        worker_id: str,
        status: str,
        stage: str,
        error_metadata: dict[str, Any],
    ) -> dict[str, Any]:
        if status not in {"blocked", "failed"}:
            raise ValueError("terminal status must be blocked or failed")
        try:
            async with self._connection() as conn:
                async with conn.cursor() as cur:
                    await cur.execute(
                        """
                        update public.closed_learning_evolution_runs
                           set status = %s,
                               stage = %s,
                               worker_id = null,
                               claimed_at = null,
                               lease_until = null,
                               error_metadata = %s,
                               updated_at = now()
                         where id = %s
                           and status = 'running'
                           and worker_id = %s
                        returning *
                        """,
                        (
                            status,
                            stage,
                            Jsonb(to_json_compatible(error_metadata)),
                            run_id,
                            worker_id,
                        ),
                    )
                    row = await cur.fetchone()
                    if row is None:
                        raise ClosedLearningEvolutionRepositoryError(
                            "Evolution terminal write lost worker ownership"
                        )
                    return dict(row)
        except ClosedLearningEvolutionRepositoryError:
            raise
        except Exception as exc:
            raise ClosedLearningEvolutionRepositoryError(
                f"Evolution terminal persistence failed: {exc}"
            ) from exc

    async def release_worker_leases(
        self,
        *,
        worker_id: str,
    ) -> int:
        try:
            async with self._connection() as conn:
                async with conn.cursor() as cur:
                    await cur.execute(
                        """
                        update public.closed_learning_evolution_runs
                           set status = 'queued',
                               worker_id = null,
                               claimed_at = null,
                               lease_until = null,
                               updated_at = now()
                         where status = 'running'
                           and worker_id = %s
                        returning id
                        """,
                        (worker_id,),
                    )
                    return len(await cur.fetchall())
        except Exception as exc:
            raise ClosedLearningEvolutionRepositoryError(
                f"Evolution lease recovery failed: {exc}"
            ) from exc
