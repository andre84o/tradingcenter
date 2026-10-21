"""PostgreSQL persistence for Capability Center analyses and repair jobs.

Tables from migration 094: ``research_capability_analyses``,
``research_capability_repair_jobs`` (one open job per issue, enforced by a
partial unique index) and the append-only ``research_capability_repair_events``.
"""

from __future__ import annotations

from contextlib import asynccontextmanager
from typing import Any, AsyncIterator
from uuid import UUID

from psycopg import AsyncConnection
from psycopg.errors import UniqueViolation
from psycopg.rows import dict_row
from psycopg.types.json import Jsonb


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
