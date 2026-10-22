"""PostgreSQL persistence for the Agent #1 autonomous trader (migration 105).

Postgres only: production runs ``DATABASE_BACKEND=postgres`` and the colony
treats a missing repository as "genome unavailable" (HOLD, fail closed).
Versions, events and memory are append-only in the database; status and the
active genome are derived from events.
"""

from __future__ import annotations

from contextlib import asynccontextmanager
from datetime import datetime
from typing import Any, AsyncIterator
from uuid import UUID

from psycopg import AsyncConnection
from psycopg.rows import dict_row
from psycopg.types.json import Jsonb

from app.services.autonomous_trader import (
    AUTONOMOUS_TRADER_GENOME_VERSION,
    validate_autonomous_genome,
)
from app.services.autonomous_trader_risk_policy import (
    AUTONOMOUS_TRADER_RISK_POLICY_VERSION,
)
from app.services.knowledge_bank import canonical_fingerprint

ACTIVE_EVENT_TYPES = ("ACTIVATED", "ROLLED_BACK")
NEAR_MISS_WINDOW = 0.10
FORWARD_MINUTES = 60


class AutonomousTraderRepositoryError(RuntimeError):
    pass


class AutonomousTraderActivationRefused(AutonomousTraderRepositoryError):
    """An activation or rollback precondition does not hold."""


def _lock_key(agent_id: UUID | str) -> str:
    return f"autonomous-trader:{agent_id}"


class PostgresAutonomousTraderRepository:
    def __init__(self, *, database_url: str) -> None:
        if not database_url:
            raise ValueError("DATABASE_URL is required")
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

    # ------------------------------------------------------------ versions

    @staticmethod
    async def _active(cur: Any, agent_id: UUID | str) -> dict[str, Any] | None:
        await cur.execute(
            """
            select v.*, e.id as active_event_id,
                   e.event_type as active_event_type,
                   e.created_at as activated_at
              from public.autonomous_trader_genome_events e
              join public.autonomous_trader_genome_versions v
                on v.id = e.version_id
             where e.agent_id = %s
               and e.event_type in ('ACTIVATED', 'ROLLED_BACK')
             order by e.id desc
             limit 1
            """,
            (agent_id,),
        )
        row = await cur.fetchone()
        return dict(row) if row is not None else None

    @staticmethod
    async def _event(
        cur: Any,
        *,
        agent_id: UUID | str,
        version_id: UUID | str,
        event_type: str,
        actor: str,
        reason: str,
        evidence: dict[str, Any] | None = None,
        previous_active_version_id: UUID | str | None = None,
    ) -> None:
        await cur.execute(
            """
            insert into public.autonomous_trader_genome_events (
                agent_id, version_id, event_type,
                previous_active_version_id, actor, reason, evidence
            ) values (%s, %s, %s, %s, %s, %s, %s)
            """,
            (
                agent_id,
                version_id,
                event_type,
                previous_active_version_id,
                actor,
                reason,
                Jsonb(evidence or {}),
            ),
        )

    async def get_active_version(
        self, *, agent_id: UUID | str
    ) -> dict[str, Any] | None:
        try:
            async with self._connection() as conn:
                async with conn.cursor() as cur:
                    return await self._active(cur, agent_id)
        except Exception as exc:
            raise AutonomousTraderRepositoryError(
                f"active genome read failed: {exc}"
            ) from exc

    async def ensure_bootstrap(
        self,
        *,
        agent_id: UUID | str,
        genome: dict[str, Any],
        source: dict[str, Any],
    ) -> dict[str, Any]:
        """Active genome, creating and activating G0 exactly once."""
        errors = validate_autonomous_genome(genome)
        if errors:
            raise AutonomousTraderRepositoryError(
                f"G0 genome is invalid: {errors[:5]}"
            )
        try:
            async with self._connection() as conn:
                async with conn.transaction():
                    async with conn.cursor() as cur:
                        await cur.execute(
                            "select pg_advisory_xact_lock(hashtext(%s))",
                            (_lock_key(agent_id),),
                        )
                        active = await self._active(cur, agent_id)
                        if active is not None:
                            return active
                        await cur.execute(
                            """
                            insert into public.autonomous_trader_genome_versions (
                                agent_id, generation, parent_version_id,
                                genome, genome_fingerprint, genome_version,
                                risk_policy_version, origin, diff, hypothesis
                            ) values (%s, 0, null, %s, %s, %s, %s,
                                      'bootstrap_seed', '[]'::jsonb, %s)
                            returning id
                            """,
                            (
                                agent_id,
                                Jsonb(genome),
                                canonical_fingerprint(genome),
                                AUTONOMOUS_TRADER_GENOME_VERSION,
                                AUTONOMOUS_TRADER_RISK_POLICY_VERSION,
                                Jsonb({"source": source}),
                            ),
                        )
                        version_id = (await cur.fetchone())["id"]
                        for event_type in ("CREATED", "ACTIVATED"):
                            await self._event(
                                cur,
                                agent_id=agent_id,
                                version_id=version_id,
                                event_type=event_type,
                                actor="system:bootstrap",
                                reason="g0_from_seed_genome",
                                evidence={"source": source},
                            )
                        return await self._active(cur, agent_id)
        except AutonomousTraderRepositoryError:
            raise
        except Exception as exc:
            raise AutonomousTraderRepositoryError(
                f"G0 bootstrap failed: {exc}"
            ) from exc

    async def list_versions(
        self, *, agent_id: UUID | str
    ) -> list[dict[str, Any]]:
        """Every version with its derived status, oldest first."""
        async with self._connection() as conn:
            async with conn.cursor() as cur:
                await cur.execute(
                    """
                    select v.*,
                           (select e.event_type
                              from public.autonomous_trader_genome_events e
                             where e.version_id = v.id
                             order by e.id desc limit 1) as status
                      from public.autonomous_trader_genome_versions v
                     where v.agent_id = %s
                     order by v.created_at, v.id
                    """,
                    (agent_id,),
                )
                rows = [dict(row) for row in await cur.fetchall()]
                active = await self._active(cur, agent_id)
        for row in rows:
            row["active"] = active is not None and row["id"] == active["id"]
        return rows

    async def get_events(
        self, *, agent_id: UUID | str
    ) -> list[dict[str, Any]]:
        async with self._connection() as conn:
            async with conn.cursor() as cur:
                await cur.execute(
                    """
                    select * from public.autonomous_trader_genome_events
                     where agent_id = %s order by id
                    """,
                    (agent_id,),
                )
                return [dict(row) for row in await cur.fetchall()]

    async def create_candidates_and_queue(
        self,
        *,
        agent_id: UUID | str,
        parent_version_id: UUID | str,
        hypothesis: dict[str, Any],
        hypothesis_fingerprint: str,
        children: list[dict[str, Any]],
    ) -> dict[str, Any] | None:
        """Persist the children and one queued validation run, atomically.

        Returns None when the same hypothesis on the same parent was
        already queued (never re-tested). An existing identical genome is
        reused instead of duplicated.
        """
        if not children:
            return None
        for child in children:
            errors = validate_autonomous_genome(child["genome"])
            if errors:
                raise AutonomousTraderRepositoryError(
                    f"candidate genome is invalid: {errors[:5]}"
                )
        async with self._connection() as conn:
            async with conn.transaction():
                async with conn.cursor() as cur:
                    await cur.execute(
                        "select pg_advisory_xact_lock(hashtext(%s))",
                        (_lock_key(agent_id),),
                    )
                    await cur.execute(
                        """
                        select 1 from public.autonomous_trader_validation_runs
                         where agent_id = %s and parent_version_id = %s
                           and hypothesis_fingerprint = %s
                        """,
                        (agent_id, parent_version_id, hypothesis_fingerprint),
                    )
                    if await cur.fetchone() is not None:
                        return None
                    await cur.execute(
                        """
                        select generation from
                          public.autonomous_trader_genome_versions
                         where id = %s and agent_id = %s
                        """,
                        (parent_version_id, agent_id),
                    )
                    parent = await cur.fetchone()
                    if parent is None:
                        raise AutonomousTraderRepositoryError(
                            "parent version does not belong to the agent"
                        )
                    version_ids: list[UUID] = []
                    for child in children:
                        fingerprint = canonical_fingerprint(child["genome"])
                        await cur.execute(
                            """
                            insert into public.autonomous_trader_genome_versions (
                                agent_id, generation, parent_version_id,
                                genome, genome_fingerprint, genome_version,
                                risk_policy_version, origin, diff, hypothesis
                            ) values (%s, %s, %s, %s, %s, %s, %s,
                                      'autonomous_hypothesis', %s, %s)
                            on conflict (agent_id, genome_fingerprint)
                            do nothing
                            returning id
                            """,
                            (
                                agent_id,
                                int(parent["generation"]) + 1,
                                parent_version_id,
                                Jsonb(child["genome"]),
                                fingerprint,
                                AUTONOMOUS_TRADER_GENOME_VERSION,
                                AUTONOMOUS_TRADER_RISK_POLICY_VERSION,
                                Jsonb(child.get("diff") or []),
                                Jsonb(hypothesis),
                            ),
                        )
                        row = await cur.fetchone()
                        if row is not None:
                            version_id = row["id"]
                            await self._event(
                                cur,
                                agent_id=agent_id,
                                version_id=version_id,
                                event_type="CREATED",
                                actor="agent:autonomous_trader",
                                reason=str(hypothesis.get("kind")),
                                evidence={"diff": child.get("diff") or []},
                            )
                        else:
                            await cur.execute(
                                """
                                select id from
                                  public.autonomous_trader_genome_versions
                                 where agent_id = %s
                                   and genome_fingerprint = %s
                                """,
                                (agent_id, fingerprint),
                            )
                            version_id = (await cur.fetchone())["id"]
                        if version_id == parent_version_id:
                            continue
                        version_ids.append(version_id)
                    if not version_ids:
                        return None
                    await cur.execute(
                        """
                        insert into public.autonomous_trader_validation_runs (
                            agent_id, parent_version_id,
                            hypothesis_fingerprint, hypothesis,
                            candidate_version_ids
                        ) values (%s, %s, %s, %s, %s)
                        returning *
                        """,
                        (
                            agent_id,
                            parent_version_id,
                            hypothesis_fingerprint,
                            Jsonb(hypothesis),
                            version_ids,
                        ),
                    )
                    run = dict(await cur.fetchone())
                    for version_id in version_ids:
                        await self._event(
                            cur,
                            agent_id=agent_id,
                            version_id=version_id,
                            event_type="VALIDATION_QUEUED",
                            actor="agent:autonomous_trader",
                            reason=str(hypothesis.get("kind")),
                            evidence={"validation_run_id": str(run["id"])},
                        )
                    return run

    async def validation_budget(
        self, *, agent_id: UUID | str
    ) -> dict[str, Any]:
        async with self._connection() as conn:
            async with conn.cursor() as cur:
                await cur.execute(
                    """
                    select
                      count(*) filter (
                        where status in ('queued', 'running')
                      )::integer as open_runs,
                      max(created_at) as last_created_at
                      from public.autonomous_trader_validation_runs
                     where agent_id = %s
                    """,
                    (agent_id,),
                )
                return dict(await cur.fetchone())

    async def get_validation_runs(
        self, *, agent_id: UUID | str
    ) -> list[dict[str, Any]]:
        async with self._connection() as conn:
            async with conn.cursor() as cur:
                await cur.execute(
                    """
                    select * from public.autonomous_trader_validation_runs
                     where agent_id = %s order by created_at
                    """,
                    (agent_id,),
                )
                return [dict(row) for row in await cur.fetchall()]

    # ------------------------------------------------------------ runner

    async def claim_next_validation(
        self,
        *,
        agent_id: UUID | str,
        worker_id: str,
        lease_minutes: int,
    ) -> dict[str, Any] | None:
        async with self._connection() as conn:
            async with conn.transaction():
                async with conn.cursor() as cur:
                    await cur.execute(
                        """
                        select id from public.autonomous_trader_validation_runs
                         where agent_id = %s
                           and (
                             status = 'queued'
                             or (status = 'running'
                                 and lease_expires_at < now())
                           )
                         order by created_at
                         limit 1
                         for update skip locked
                        """,
                        (agent_id,),
                    )
                    row = await cur.fetchone()
                    if row is None:
                        return None
                    await cur.execute(
                        """
                        update public.autonomous_trader_validation_runs
                           set status = 'running',
                               lease_owner = %s,
                               lease_expires_at = now()
                                 + make_interval(mins => %s),
                               attempts = attempts + 1,
                               started_at = coalesce(started_at, now())
                         where id = %s
                        returning *
                        """,
                        (worker_id, lease_minutes, row["id"]),
                    )
                    return dict(await cur.fetchone())

    async def release_worker_leases(self, *, worker_id: str) -> int:
        async with self._connection() as conn:
            async with conn.cursor() as cur:
                await cur.execute(
                    """
                    update public.autonomous_trader_validation_runs
                       set status = 'queued', lease_owner = null,
                           lease_expires_at = null
                     where status = 'running' and lease_owner = %s
                    """,
                    (worker_id,),
                )
                await conn.commit()
                return int(cur.rowcount or 0)

    async def requeue_failed_validation(
        self, *, agent_id: UUID | str, run_id: UUID | str
    ) -> dict[str, Any] | None:
        """Put one failed run back in the queue (operator only).

        Only a ``failed`` run of this agent; its parent and children are
        unchanged, so the validation compares exactly the same genomes.
        """
        async with self._connection() as conn:
            async with conn.cursor() as cur:
                await cur.execute(
                    """
                    update public.autonomous_trader_validation_runs
                       set status = 'queued', error = null,
                           completed_at = null, lease_owner = null,
                           lease_expires_at = null
                     where id = %s and agent_id = %s and status = 'failed'
                    returning id, status, attempts
                    """,
                    (run_id, agent_id),
                )
                row = await cur.fetchone()
                await conn.commit()
                return dict(row) if row is not None else None

    async def get_versions_by_id(
        self, *, version_ids: list[UUID | str]
    ) -> dict[str, dict[str, Any]]:
        async with self._connection() as conn:
            async with conn.cursor() as cur:
                await cur.execute(
                    """
                    select * from public.autonomous_trader_genome_versions
                     where id = any(%s::uuid[])
                    """,
                    ([str(item) for item in version_ids],),
                )
                return {
                    str(row["id"]): dict(row) for row in await cur.fetchall()
                }

    async def complete_validation(
        self,
        *,
        run_id: UUID | str,
        worker_id: str,
        plan: dict[str, Any],
        result: dict[str, Any],
        validated_version_id: UUID | str | None,
    ) -> None:
        async with self._connection() as conn:
            async with conn.transaction():
                async with conn.cursor() as cur:
                    await cur.execute(
                        """
                        update public.autonomous_trader_validation_runs
                           set status = 'completed', plan = %s, result = %s,
                               completed_at = now(), lease_owner = null,
                               lease_expires_at = null, error = null
                         where id = %s and lease_owner = %s
                           and status = 'running'
                        returning agent_id, candidate_version_ids
                        """,
                        (Jsonb(plan), Jsonb(result), run_id, worker_id),
                    )
                    row = await cur.fetchone()
                    if row is None:
                        raise AutonomousTraderRepositoryError(
                            "validation run lease lost"
                        )
                    for version_id in row["candidate_version_ids"]:
                        validated = (
                            validated_version_id is not None
                            and str(version_id) == str(validated_version_id)
                        )
                        await self._event(
                            cur,
                            agent_id=row["agent_id"],
                            version_id=version_id,
                            event_type="VALIDATED" if validated else "REJECTED",
                            actor="research-runner",
                            reason=str(result.get("decision") or "unknown"),
                            evidence={
                                "validation_run_id": str(run_id),
                                "classification": result.get("classification"),
                                "comparison_fingerprint": result.get(
                                    "comparison_fingerprint"
                                ),
                                "evidence_policy_status": result.get(
                                    "evidence_policy_status"
                                ),
                            },
                        )

    async def fail_validation(
        self, *, run_id: UUID | str, worker_id: str, error: str
    ) -> None:
        async with self._connection() as conn:
            async with conn.cursor() as cur:
                await cur.execute(
                    """
                    update public.autonomous_trader_validation_runs
                       set status = 'failed', error = %s,
                           completed_at = now(), lease_owner = null,
                           lease_expires_at = null
                     where id = %s and lease_owner = %s
                    """,
                    (error[:2000], run_id, worker_id),
                )
                await conn.commit()

    # ------------------------------------------------------------ activation

    async def activate(
        self,
        *,
        agent_id: UUID | str,
        version_id: UUID | str,
        actor: str,
        reason: str,
    ) -> dict[str, Any]:
        """Make a VALIDATED child of the active genome her active genome.

        Operator only (scripts/autonomous_trader_generation.py). Requires the
        agent to be flat and not halted, the version to be validated against
        exactly the currently active genome, and records the previous
        version so a rollback can restore it.
        """
        async with self._connection() as conn:
            async with conn.transaction():
                async with conn.cursor() as cur:
                    await cur.execute(
                        "select pg_advisory_xact_lock(hashtext(%s))",
                        (_lock_key(agent_id),),
                    )
                    active = await self._active(cur, agent_id)
                    if active is None:
                        raise AutonomousTraderActivationRefused(
                            "agent has no active autonomous genome"
                        )
                    await cur.execute(
                        """
                        select v.*,
                               (select e.event_type
                                  from public.autonomous_trader_genome_events e
                                 where e.version_id = v.id
                                 order by e.id desc limit 1) as status,
                               (select e.evidence
                                  from public.autonomous_trader_genome_events e
                                 where e.version_id = v.id
                                   and e.event_type = 'VALIDATED'
                                 order by e.id desc limit 1) as validation
                          from public.autonomous_trader_genome_versions v
                         where v.id = %s and v.agent_id = %s
                        """,
                        (version_id, agent_id),
                    )
                    target = await cur.fetchone()
                    if target is None:
                        raise AutonomousTraderActivationRefused(
                            "version does not belong to the agent"
                        )
                    if target["status"] != "VALIDATED":
                        raise AutonomousTraderActivationRefused(
                            f"version status is {target['status']}, "
                            "not VALIDATED"
                        )
                    if str(target["parent_version_id"]) != str(active["id"]):
                        raise AutonomousTraderActivationRefused(
                            "version was validated against a genome that is "
                            "no longer active"
                        )
                    errors = validate_autonomous_genome(target["genome"])
                    if errors:
                        raise AutonomousTraderActivationRefused(
                            f"version genome is invalid: {errors[:5]}"
                        )
                    await self._require_flat_and_running(cur, agent_id)
                    evidence = {
                        "validation": target["validation"] or {},
                        "previous_genome_fingerprint": active[
                            "genome_fingerprint"
                        ],
                        "genome_fingerprint": target["genome_fingerprint"],
                        "generation": int(target["generation"]),
                    }
                    await self._event(
                        cur,
                        agent_id=agent_id,
                        version_id=active["id"],
                        event_type="SUPERSEDED",
                        actor=actor,
                        reason=reason,
                        evidence={"superseded_by": str(target["id"])},
                    )
                    await self._event(
                        cur,
                        agent_id=agent_id,
                        version_id=target["id"],
                        event_type="ACTIVATED",
                        actor=actor,
                        reason=reason,
                        evidence=evidence,
                        previous_active_version_id=active["id"],
                    )
                    return await self._active(cur, agent_id)

    async def rollback(
        self,
        *,
        agent_id: UUID | str,
        actor: str,
        reason: str,
    ) -> dict[str, Any]:
        """Restore the genome that was active before the current one.

        Allowed with an open position: the position keeps the stop and
        target set at its entry, and protective exits are unchanged.
        """
        async with self._connection() as conn:
            async with conn.transaction():
                async with conn.cursor() as cur:
                    await cur.execute(
                        "select pg_advisory_xact_lock(hashtext(%s))",
                        (_lock_key(agent_id),),
                    )
                    active = await self._active(cur, agent_id)
                    if active is None:
                        raise AutonomousTraderActivationRefused(
                            "agent has no active autonomous genome"
                        )
                    await cur.execute(
                        """
                        select previous_active_version_id
                          from public.autonomous_trader_genome_events
                         where id = %s
                        """,
                        (active["active_event_id"],),
                    )
                    previous = (await cur.fetchone())[
                        "previous_active_version_id"
                    ]
                    if previous is None:
                        raise AutonomousTraderActivationRefused(
                            "active genome is G0; there is nothing earlier "
                            "to restore"
                        )
                    await self._event(
                        cur,
                        agent_id=agent_id,
                        version_id=active["id"],
                        event_type="SUPERSEDED",
                        actor=actor,
                        reason=reason,
                        evidence={"rolled_back_to": str(previous)},
                    )
                    await self._event(
                        cur,
                        agent_id=agent_id,
                        version_id=previous,
                        event_type="ROLLED_BACK",
                        actor=actor,
                        reason=reason,
                        evidence={
                            "rolled_back_from": str(active["id"]),
                            "rolled_back_from_fingerprint": active[
                                "genome_fingerprint"
                            ],
                        },
                        previous_active_version_id=active["id"],
                    )
                    return await self._active(cur, agent_id)

    @staticmethod
    async def _require_flat_and_running(cur: Any, agent_id: UUID | str) -> None:
        await cur.execute(
            """
            select a.execution_halted, a.status, a.execution_mode,
                   (select count(*) from public.paper_positions p
                     where p.agent_id = a.id and p.quantity > 0)::integer
                     as open_positions
              from public.agents a
             where a.id = %s
             for update of a
            """,
            (agent_id,),
        )
        agent = await cur.fetchone()
        if agent is None:
            raise AutonomousTraderActivationRefused("agent not found")
        if str(agent["execution_mode"]) != "paper":
            raise AutonomousTraderActivationRefused("agent is not PAPER")
        if agent["execution_halted"]:
            raise AutonomousTraderActivationRefused("agent is execution halted")
        if int(agent["open_positions"] or 0) > 0:
            raise AutonomousTraderActivationRefused(
                "activation requires the agent to be flat"
            )

    # ------------------------------------------------------------ memory

    async def add_memory(
        self,
        *,
        agent_id: UUID | str,
        memory_kind: str,
        source_kind: str,
        source_ref: str,
        content: dict[str, Any],
        genome_version_id: UUID | str | None = None,
    ) -> bool:
        """Append one memory entry; False when that source is already there."""
        async with self._connection() as conn:
            async with conn.cursor() as cur:
                await cur.execute(
                    """
                    insert into public.autonomous_trader_memory (
                        agent_id, memory_kind, source_kind, source_ref,
                        genome_version_id, content
                    ) values (%s, %s, %s, %s, %s, %s)
                    on conflict (agent_id, memory_kind, source_kind, source_ref)
                    do nothing
                    returning id
                    """,
                    (
                        agent_id,
                        memory_kind,
                        source_kind,
                        source_ref,
                        genome_version_id,
                        Jsonb(content),
                    ),
                )
                created = await cur.fetchone() is not None
                await conn.commit()
                return created

    async def list_memory(
        self,
        *,
        agent_id: UUID | str,
        memory_kinds: tuple[str, ...] | None = None,
        limit: int = 100,
    ) -> list[dict[str, Any]]:
        async with self._connection() as conn:
            async with conn.cursor() as cur:
                await cur.execute(
                    """
                    select * from public.autonomous_trader_memory
                     where agent_id = %s
                       and (%s::text[] is null or memory_kind = any(%s::text[]))
                     order by id desc
                     limit %s
                    """,
                    (
                        agent_id,
                        list(memory_kinds) if memory_kinds else None,
                        list(memory_kinds) if memory_kinds else None,
                        limit,
                    ),
                )
                return [dict(row) for row in await cur.fetchall()]

    # ------------------------------------------------------------ evidence

    async def get_closed_outcomes(
        self,
        *,
        agent_id: UUID | str,
        genome_fingerprint: str,
        limit: int = 200,
    ) -> list[dict[str, Any]]:
        """Her own closed PAPER outcomes on one genome, newest first."""
        async with self._connection() as conn:
            async with conn.cursor() as cur:
                await cur.execute(
                    """
                    select id, symbol, closed_at, outcome, exit_reason,
                           net_trade_pnl_usd, net_return_pct,
                           mfe_pct, mae_pct, holding_minutes
                      from public.trade_learning_outcomes
                     where agent_id = %s
                       and entry_genome_fingerprint = %s
                     order by closed_at desc, id desc
                     limit %s
                    """,
                    (agent_id, genome_fingerprint, limit),
                )
                return [dict(row) for row in await cur.fetchall()]

    async def get_hold_review(
        self,
        *,
        agent_id: UUID | str,
        version_id: UUID | str,
        exchange: str,
        since: datetime,
        entry_threshold: float,
    ) -> dict[str, Any]:
        """HOLD near misses on the active genome and their forward move.

        A near miss is a HOLD whose own score was within 0.10 below the
        entry threshold. The forward return is the 1m close 60 minutes
        later against the 1m close at the decision (closed candles only).
        """
        async with self._connection() as conn:
            async with conn.cursor() as cur:
                await cur.execute(
                    """
                    with holds as (
                      select d.id, d.symbol, d.created_at
                        from public.agent_decisions d
                       where d.agent_id = %(agent_id)s
                         and d.created_at >= %(since)s
                         and d.action = 'hold'
                         and d.strategy_snapshot
                               -> 'autonomous_trader'
                               ->> 'genome_version_id' = %(version_id)s
                         and d.strategy_score >= %(low)s
                         and d.strategy_score < %(threshold)s
                    ),
                    priced as (
                      select h.id,
                             (select c.close from public.market_candles c
                               where c.exchange = %(exchange)s
                                 and c.symbol = h.symbol
                                 and c.interval_minutes = 1
                                 and c.open_time <= h.created_at
                                     - interval '1 minute'
                               order by c.open_time desc limit 1) as p0,
                             (select c.close from public.market_candles c
                               where c.exchange = %(exchange)s
                                 and c.symbol = h.symbol
                                 and c.interval_minutes = 1
                                 and c.open_time <= h.created_at
                                     + make_interval(mins => %(forward)s)
                                     - interval '1 minute'
                                 and c.open_time + interval '1 minute' <= now()
                               order by c.open_time desc limit 1) as p1
                        from holds h
                       where h.created_at
                             + make_interval(mins => %(forward)s) <= now()
                    )
                    select count(*)::integer as near_miss_holds,
                           count(*) filter (where p1 > p0)::integer
                             as near_miss_positive_forward,
                           avg((p1 / p0 - 1) * 100) as mean_forward_return_pct,
                           array_agg(id order by id) as decision_ids
                      from priced
                     where p0 is not null and p1 is not null
                    """,
                    {
                        "agent_id": agent_id,
                        "since": since,
                        "version_id": str(version_id),
                        "low": entry_threshold - NEAR_MISS_WINDOW,
                        "threshold": entry_threshold,
                        "exchange": exchange,
                        "forward": FORWARD_MINUTES,
                    },
                )
                row = dict(await cur.fetchone())
                await cur.execute(
                    """
                    select count(*)::integer as entries
                      from public.trades
                     where agent_id = %s and side = 'buy'
                       and created_at >= %s
                    """,
                    (agent_id, since),
                )
                row["entries"] = int((await cur.fetchone())["entries"] or 0)
                row["decision_ids"] = [
                    str(item) for item in (row.get("decision_ids") or [])
                ]
                return row

    async def get_learning_references(
        self,
        *,
        agent_id: UUID | str,
        lineage: str,
    ) -> list[dict[str, Any]]:
        """Read-only references to Learning Analyzer and Strategy Advisor."""
        references: list[dict[str, Any]] = []
        async with self._connection() as conn:
            async with conn.cursor() as cur:
                await cur.execute(
                    """
                    select distinct on (symbol)
                           id, symbol, sample_size, evidence_quality,
                           created_at
                      from public.learning_analysis_runs
                     where data_source = 'paper' and lineage = %s
                     order by symbol, created_at desc
                    """,
                    (lineage,),
                )
                for row in await cur.fetchall():
                    references.append(
                        {
                            "source_kind": "learning_analysis_run",
                            "source_ref": str(row["id"]),
                            "symbol": row["symbol"],
                            "sample_size": row["sample_size"],
                            "evidence_quality": row["evidence_quality"],
                        }
                    )
                await cur.execute(
                    """
                    select id, problem_type, status, symbol
                      from public.agent_advisor_issues
                     where agent_id = %s
                       and status not in ('RESOLVED_VERIFIED')
                     order by created_at desc
                     limit 20
                    """,
                    (agent_id,),
                )
                for row in await cur.fetchall():
                    references.append(
                        {
                            "source_kind": "agent_advisor_issue",
                            "source_ref": str(row["id"]),
                            "problem_type": row["problem_type"],
                            "status": row["status"],
                            "symbol": row["symbol"],
                        }
                    )
        return references


__all__ = [
    "AutonomousTraderActivationRefused",
    "AutonomousTraderRepositoryError",
    "PostgresAutonomousTraderRepository",
]
