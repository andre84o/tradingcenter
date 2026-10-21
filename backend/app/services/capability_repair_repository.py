"""PostgreSQL persistence for Capability Center analyses and repair jobs.

Tables from migration 094: ``research_capability_analyses``,
``research_capability_repair_jobs`` (one open job per issue, enforced by a
partial unique index) and the append-only ``research_capability_repair_events``.
Migration 096 adds the per-dispatch run binding (``authorize_run``): the
current dispatch's manifest hash, the bound run and attempt, and the
operator's single-use restart grant.
"""

from __future__ import annotations

from contextlib import asynccontextmanager
from typing import Any, AsyncIterator
from uuid import UUID

from psycopg import AsyncConnection
from psycopg.errors import UniqueViolation
from psycopg.rows import dict_row
from psycopg.types.json import Jsonb

from app.services.capability_repair import decide_run_authorization


_JOB_UPDATABLE = {
    "status",
    "status_reason",
    "branch",
    "workflow_run_id",
    "workflow_run_url",
    "pr_number",
    "pr_url",
    "pr_state",
    "merged_at",
    "merge_commit_sha",
    "deployed_release_sha",
    "deployed_at",
    "verified_at",
    "changed_files",
    "tests",
    "agent_cost_usd",
    "error",
    "attempt_count",
    "next_check_at",
    "authorized_run_attempt",
    "restart_allowed",
    "restart_allowed_at",
}
_JSON_COLUMNS = {"changed_files", "tests"}
OPEN_STATUSES = ("approved", "dispatched", "running", "pr_created", "merged", "deployed")


class CapabilityRepairRepositoryError(RuntimeError):
    pass


class PostgresCapabilityRepairRepository:
    def __init__(self, *, database_url: str) -> None:
        if not database_url:
            raise ValueError("DATABASE_URL is required for capability repair")
        self.database_url = database_url

    @asynccontextmanager
    async def _connection(self) -> AsyncIterator[AsyncConnection]:
        conn = await AsyncConnection.connect(self.database_url, row_factory=dict_row)
        try:
            yield conn
        finally:
            await conn.close()

    # --- analyses -------------------------------------------------------

    async def latest_analyses(
        self, *, evidence_fingerprints: list[str], prompt_version: str
    ) -> dict[str, dict[str, Any]]:
        """Evidence fingerprint -> its latest valid analysis."""
        if not evidence_fingerprints:
            return {}
        async with self._connection() as conn:
            async with conn.cursor() as cur:
                await cur.execute(
                    """
                    select distinct on (evidence_fingerprint) *
                      from public.research_capability_analyses
                     where evidence_fingerprint = any(%s)
                       and prompt_version = %s
                       and status = 'valid'
                     order by evidence_fingerprint, created_at desc, id
                    """,
                    (list(evidence_fingerprints), prompt_version),
                )
                return {row["evidence_fingerprint"]: dict(row) for row in await cur.fetchall()}

    async def get_analysis(self, *, analysis_id: UUID) -> dict[str, Any] | None:
        async with self._connection() as conn:
            async with conn.cursor() as cur:
                await cur.execute(
                    "select * from public.research_capability_analyses where id = %s",
                    (analysis_id,),
                )
                row = await cur.fetchone()
                return dict(row) if row else None

    async def count_recent_analyses(
        self, *, issue_id: str | None = None, trigger: str | None = None, hours: int = 24
    ) -> int:
        async with self._connection() as conn:
            async with conn.cursor() as cur:
                await cur.execute(
                    """
                    select count(*) as n
                      from public.research_capability_analyses
                     where created_at > now() - make_interval(hours => %s)
                       and (%s::text is null or issue_id = %s)
                       and (%s::text is null or trigger = %s)
                    """,
                    (hours, issue_id, issue_id, trigger, trigger),
                )
                row = await cur.fetchone()
                return int(row["n"] if row else 0)

    async def save_analysis(
        self,
        *,
        issue: dict[str, Any],
        analysis: dict[str, Any],
        prompt_version: str,
        trigger: str,
        requested_by: str | None,
        provider: str,
        model: str,
        input_tokens: int,
        output_tokens: int,
        estimated_cost_usd: Any,
    ) -> dict[str, Any]:
        valid = analysis.get("status") == "valid"
        assessment = {
            key: analysis.get(key)
            for key in (
                "supported_facts",
                "side_effects",
                "needs_more_info",
                "missing_info",
                "ai_suitable_for_auto_repair",
                "risk",
                "scope",
            )
            if key in analysis
        }
        async with self._connection() as conn:
            async with conn.cursor() as cur:
                await cur.execute(
                    """
                    insert into public.research_capability_analyses (
                      issue_id, feature_key, evidence_fingerprint,
                      prompt_version, status, trigger, requested_by,
                      summary, root_cause, root_cause_certainty, plan,
                      assessment, plan_fingerprint, validation, provider,
                      model, input_tokens, output_tokens, estimated_cost_usd
                    )
                    values (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s,
                            %s, %s, %s, %s, %s, %s, %s, %s)
                    returning *
                    """,
                    (
                        issue["id"],
                        issue["feature_key"],
                        issue["evidence_fingerprint"],
                        prompt_version,
                        "valid" if valid else "invalid",
                        trigger,
                        requested_by,
                        analysis.get("summary") if valid else None,
                        analysis.get("root_cause") if valid else None,
                        analysis.get("root_cause_certainty") if valid else None,
                        Jsonb(analysis.get("plan") or {} if valid else {}),
                        Jsonb(assessment if valid else {}),
                        analysis.get("plan_fingerprint") if valid else None,
                        Jsonb(analysis.get("validation") or {}),
                        provider,
                        model,
                        int(input_tokens),
                        int(output_tokens),
                        estimated_cost_usd,
                    ),
                )
                row = await cur.fetchone()
            await conn.commit()
            return dict(row)

    async def reject_plan(
        self,
        *,
        analysis_id: UUID,
        issue_id: str,
        evidence_fingerprint: str,
        operator_id: str,
        reason: str,
    ) -> dict[str, Any] | None:
        """valid, undecided plan -> rejected (idempotent; None otherwise)."""
        async with self._connection() as conn:
            async with conn.cursor() as cur:
                await cur.execute(
                    """
                    update public.research_capability_analyses
                       set plan_decision = 'rejected',
                           plan_decided_by = %s,
                           plan_decided_at = now(),
                           plan_decision_reason = %s
                     where id = %s and evidence_fingerprint = %s
                       and status = 'valid' and plan_decision is null
                    returning *
                    """,
                    (operator_id, reason, analysis_id, evidence_fingerprint),
                )
                row = await cur.fetchone()
                if row is not None:
                    await self._event(
                        cur,
                        job_id=None,
                        analysis_id=analysis_id,
                        issue_id=issue_id,
                        event_type="plan_rejected",
                        actor=f"operator:{operator_id}",
                        payload={"reason": reason},
                    )
            await conn.commit()
            return dict(row) if row else None

    # --- repair jobs ----------------------------------------------------

    async def create_job(self, *, job: dict[str, Any]) -> tuple[dict[str, Any], bool]:
        """Insert an approved job; an identical or open job is returned
        instead (double click, concurrent approval)."""
        async with self._connection() as conn:
            try:
                async with conn.cursor() as cur:
                    await cur.execute(
                        """
                        insert into public.research_capability_repair_jobs (
                          issue_id, feature_key, evidence_fingerprint,
                          analysis_id, plan_fingerprint, approval_fingerprint,
                          base_commit, scope, budget_usd, approved_by
                        )
                        values (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s)
                        on conflict (approval_fingerprint) do nothing
                        returning *
                        """,
                        (
                            job["issue_id"],
                            job["feature_key"],
                            job["evidence_fingerprint"],
                            job["analysis_id"],
                            job["plan_fingerprint"],
                            job["approval_fingerprint"],
                            job.get("base_commit"),
                            Jsonb(job["scope"]),
                            job["budget_usd"],
                            job["approved_by"],
                        ),
                    )
                    row = await cur.fetchone()
                    if row is not None:
                        await self._event(
                            cur,
                            job_id=row["id"],
                            analysis_id=row["analysis_id"],
                            issue_id=row["issue_id"],
                            event_type="approved",
                            actor=f"operator:{job['approved_by']}",
                            payload={
                                "approval_fingerprint": job["approval_fingerprint"],
                                "plan_fingerprint": job["plan_fingerprint"],
                                "base_commit": job.get("base_commit"),
                                "budget_usd": job["budget_usd"],
                            },
                        )
                await conn.commit()
            except UniqueViolation:
                await conn.rollback()
                row = None
            if row is not None:
                return dict(row), True
        existing = await self.open_job(issue_id=job["issue_id"])
        if existing is None:
            existing = await self._job_by_approval(job["approval_fingerprint"])
        if existing is None:
            raise CapabilityRepairRepositoryError("repair job conflict without a job")
        return existing, False

    async def _job_by_approval(self, approval_fingerprint: str) -> dict[str, Any] | None:
        async with self._connection() as conn:
            async with conn.cursor() as cur:
                await cur.execute(
                    "select * from public.research_capability_repair_jobs where approval_fingerprint = %s",
                    (approval_fingerprint,),
                )
                row = await cur.fetchone()
                return dict(row) if row else None

    async def open_job(self, *, issue_id: str) -> dict[str, Any] | None:
        async with self._connection() as conn:
            async with conn.cursor() as cur:
                await cur.execute(
                    """
                    select * from public.research_capability_repair_jobs
                     where issue_id = %s and status = any(%s)
                    """,
                    (issue_id, list(OPEN_STATUSES)),
                )
                row = await cur.fetchone()
                return dict(row) if row else None

    async def latest_jobs(self, *, issue_ids: list[str]) -> dict[str, dict[str, Any]]:
        """Issue id -> its latest repair job (any status)."""
        if not issue_ids:
            return {}
        async with self._connection() as conn:
            async with conn.cursor() as cur:
                await cur.execute(
                    """
                    select distinct on (issue_id) *
                      from public.research_capability_repair_jobs
                     where issue_id = any(%s)
                     order by issue_id, created_at desc, id
                    """,
                    (list(issue_ids),),
                )
                return {row["issue_id"]: dict(row) for row in await cur.fetchall()}

    async def jobs_for_issue(self, *, issue_id: str) -> list[dict[str, Any]]:
        async with self._connection() as conn:
            async with conn.cursor() as cur:
                await cur.execute(
                    """
                    select * from public.research_capability_repair_jobs
                     where issue_id = %s order by created_at desc limit 20
                    """,
                    (issue_id,),
                )
                return [dict(row) for row in await cur.fetchall()]

    async def events_for_issue(self, *, issue_id: str) -> list[dict[str, Any]]:
        async with self._connection() as conn:
            async with conn.cursor() as cur:
                await cur.execute(
                    """
                    select id, job_id, analysis_id, event_type, actor,
                           payload, created_at
                      from public.research_capability_repair_events
                     where issue_id = %s
                     order by created_at, id
                     limit 200
                    """,
                    (issue_id,),
                )
                return [dict(row) for row in await cur.fetchall()]

    async def claim_due_job(self, *, worker_id: str, lease_seconds: int = 120) -> dict[str, Any] | None:
        """Lease one due open job (skip locked: one worker per job)."""
        async with self._connection() as conn:
            async with conn.cursor() as cur:
                await cur.execute(
                    """
                    update public.research_capability_repair_jobs j
                       set worker_id = %s,
                           lease_until = now() + make_interval(secs => %s),
                           updated_at = now()
                     where j.id = (
                       select id from public.research_capability_repair_jobs
                        where status = any(%s)
                          and next_check_at <= now()
                          and (lease_until is null or lease_until < now())
                        order by next_check_at, created_at
                        limit 1
                        for update skip locked
                     )
                    returning *
                    """,
                    (worker_id, lease_seconds, list(OPEN_STATUSES)),
                )
                row = await cur.fetchone()
            await conn.commit()
            return dict(row) if row else None

    async def update_job(
        self,
        *,
        job_id: UUID,
        worker_id: str,
        updates: dict[str, Any],
        next_check_seconds: int,
        event_type: str | None = None,
        payload: dict[str, Any] | None = None,
    ) -> dict[str, Any] | None:
        """Apply updates, release the lease and append one event."""
        fields = {key: value for key, value in updates.items() if key in _JOB_UPDATABLE}
        assignments = [f"{key} = %s" for key in fields]
        values = [Jsonb(value) if key in _JSON_COLUMNS else value for key, value in fields.items()]
        assignments += [
            "next_check_at = now() + make_interval(secs => %s)",
            "lease_until = null",
            "worker_id = null",
            "updated_at = now()",
        ]
        values.append(next_check_seconds)
        async with self._connection() as conn:
            async with conn.cursor() as cur:
                await cur.execute(
                    f"""
                    update public.research_capability_repair_jobs
                       set {", ".join(assignments)}
                     where id = %s and worker_id = %s
                    returning *
                    """,
                    (*values, job_id, worker_id),
                )
                row = await cur.fetchone()
                if row is not None and event_type:
                    await self._event(
                        cur,
                        job_id=row["id"],
                        analysis_id=row["analysis_id"],
                        issue_id=row["issue_id"],
                        event_type=event_type,
                        actor="system:capability-repair-v1",
                        payload=payload or {},
                    )
            await conn.commit()
            return dict(row) if row else None

    async def record_dispatch(
        self, *, job_id: UUID, worker_id: str, manifest_sha256: str
    ) -> dict[str, Any] | None:
        """Store the manifest of the dispatch about to be sent, while the
        worker holds the lease. A run is only ever authorized for this
        manifest; a new dispatch replaces it, so an earlier manifest (a
        failed attempt, a copy from old run inputs) can never start one."""
        async with self._connection() as conn:
            async with conn.cursor() as cur:
                await cur.execute(
                    """
                    update public.research_capability_repair_jobs
                       set dispatch_manifest_sha256 = %s,
                           dispatched_at = now(),
                           updated_at = now()
                     where id = %s and worker_id = %s and status = 'approved'
                       and workflow_run_id is null
                    returning *
                    """,
                    (manifest_sha256, job_id, worker_id),
                )
                row = await cur.fetchone()
            await conn.commit()
            return dict(row) if row else None

    async def authorize_run(
        self,
        *,
        job_id: UUID,
        run_id: int,
        run_attempt: int,
        manifest_sha256: str,
        phase: str,
        actor: str,
    ) -> tuple[bool, str]:
        """Decide and record, with the job row locked, whether this workflow
        run may act for the job (``decide_run_authorization``). Every
        authorization and every refusal is an event."""
        async with self._connection() as conn:
            async with conn.cursor() as cur:
                await cur.execute(
                    "select * from public.research_capability_repair_jobs where id = %s for update",
                    (job_id,),
                )
                job = await cur.fetchone()
                allowed, reason, updates = decide_run_authorization(
                    dict(job) if job else None,
                    run_id=run_id,
                    run_attempt=run_attempt,
                    manifest_sha256=manifest_sha256,
                    phase=phase,
                )
                if job is not None:
                    fields = {k: v for k, v in updates.items() if k in _JOB_UPDATABLE | {"workflow_run_id"}}
                    if fields:
                        assignments = ", ".join(f"{key} = %s" for key in fields)
                        await cur.execute(
                            f"""
                            update public.research_capability_repair_jobs
                               set {assignments}, updated_at = now()
                             where id = %s
                            """,
                            (*fields.values(), job_id),
                        )
                    await self._event(
                        cur,
                        job_id=job["id"],
                        analysis_id=job["analysis_id"],
                        issue_id=job["issue_id"],
                        event_type=(
                            ("publish_authorized" if phase == "publish" else "run_authorized")
                            if allowed
                            else "run_refused"
                        ),
                        actor=actor,
                        payload={
                            "phase": phase,
                            "reason": reason,
                            "run_id": run_id,
                            "run_attempt": run_attempt,
                        },
                    )
            await conn.commit()
            return allowed, reason

    async def revoke_job(
        self, *, issue_id: str, operator_id: str, reason: str
    ) -> dict[str, Any] | None:
        """Revoke the issue's approval before it produced a pull request:
        the job is cancelled, any lease and restart grant dropped, and no
        run (bound or not) is authorized again. None when nothing is open
        for revocation."""
        async with self._connection() as conn:
            async with conn.cursor() as cur:
                await cur.execute(
                    """
                    update public.research_capability_repair_jobs
                       set status = 'cancelled',
                           status_reason = 'revoked_by_operator',
                           restart_allowed = false,
                           worker_id = null,
                           lease_until = null,
                           updated_at = now()
                     where issue_id = %s
                       and status in ('approved', 'dispatched', 'running')
                    returning *
                    """,
                    (issue_id,),
                )
                row = await cur.fetchone()
                if row is not None:
                    await self._event(
                        cur,
                        job_id=row["id"],
                        analysis_id=row["analysis_id"],
                        issue_id=issue_id,
                        event_type="revoked",
                        actor=f"operator:{operator_id}",
                        payload={"reason": reason, "workflow_run_id": row.get("workflow_run_id")},
                    )
            await conn.commit()
            return dict(row) if row else None

    async def allow_restart(self, *, issue_id: str, operator_id: str) -> dict[str, Any] | None:
        """Grant one re-run of the bound workflow run (single use, valid for
        ``RUN_AUTHORIZE_WINDOW_SECONDS``, adds one attempt, at most three in
        all). Only while the job has no pull request: a running job, or one
        whose bound run ended without a pull request (the issue's latest
        job), reopened as running when no other repair of the issue is open.
        None otherwise."""
        async with self._connection() as conn:
            async with conn.cursor() as cur:
                await cur.execute(
                    """
                    update public.research_capability_repair_jobs job
                       set restart_allowed = true,
                           restart_allowed_at = now(),
                           status = 'running',
                           status_reason = null,
                           error = null,
                           max_attempts = least(3, greatest(max_attempts, attempt_count + 1)),
                           next_check_at = now(),
                           updated_at = now()
                     where job.id = (
                       select latest.id from public.research_capability_repair_jobs latest
                        where latest.issue_id = %s
                        order by latest.created_at desc
                        limit 1
                        for update
                     )
                       and job.workflow_run_id is not null
                       and job.pr_number is null
                       and job.attempt_count < 3
                       and (
                         job.status = 'running'
                         or (
                           job.status = 'failed'
                           and job.status_reason like 'workflow\\_%%\\_without\\_pr'
                           and not exists (
                             select 1 from public.research_capability_repair_jobs other
                              where other.issue_id = job.issue_id
                                and other.id <> job.id
                                and other.status in ('approved', 'dispatched', 'running',
                                                     'pr_created', 'merged', 'deployed')
                           )
                         )
                       )
                    returning *
                    """,
                    (issue_id,),
                )
                row = await cur.fetchone()
                if row is not None:
                    await self._event(
                        cur,
                        job_id=row["id"],
                        analysis_id=row["analysis_id"],
                        issue_id=issue_id,
                        event_type="restart_allowed",
                        actor=f"operator:{operator_id}",
                        payload={
                            "workflow_run_id": row["workflow_run_id"],
                            "authorized_run_attempt": row["authorized_run_attempt"],
                            "max_attempts": row["max_attempts"],
                        },
                    )
            await conn.commit()
            return dict(row) if row else None

    async def release_worker_leases(self, *, worker_id: str) -> int:
        async with self._connection() as conn:
            async with conn.cursor() as cur:
                await cur.execute(
                    """
                    update public.research_capability_repair_jobs
                       set worker_id = null, lease_until = null
                     where worker_id = %s
                    """,
                    (worker_id,),
                )
                count = cur.rowcount
            await conn.commit()
            return int(count or 0)

    @staticmethod
    async def _event(
        cur: Any,
        *,
        job_id: Any,
        analysis_id: Any,
        issue_id: str,
        event_type: str,
        actor: str,
        payload: dict[str, Any],
    ) -> None:
        await cur.execute(
            """
            insert into public.research_capability_repair_events (
              job_id, analysis_id, issue_id, event_type, actor, payload
            )
            values (%s, %s, %s, %s, %s, %s)
            """,
            (job_id, analysis_id, issue_id, event_type, actor, Jsonb(payload)),
        )
