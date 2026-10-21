"""Research-worker steps of the Capability Center repair chain.

Runs inside ``tradingcenter-research.service`` (the owner of the normal
research pipeline and of capability remediation) when the cycle has nothing
else to do. Two default-off steps:

- ``process_capability_repair`` (``CAPABILITY_REPAIR_AGENT_ENABLED`` plus a
  GitHub token): lease one due repair job, dispatch it to the
  capability-repair-agent workflow (storing the signed manifest's hash
  first, so the API authorizes exactly one run for this dispatch), or follow
  the bound run through pull request, merge, deployment and verification. GitHub is polled at most every
  ``CAPABILITY_REPAIR_POLL_SECONDS`` per job; a failed dispatch is not
  retried beyond the job's ``max_attempts``.
- ``process_capability_auto_diagnosis`` (``CAPABILITY_AUTO_DIAGNOSIS_ENABLED``):
  one AI analysis per cycle for an open issue without one, at most
  ``CAPABILITY_AUTO_DIAGNOSIS_DAILY_LIMIT`` per 24 hours, never twice for
  the same evidence.

Neither step merges, deploys, changes a candidate or touches PAPER, LIVE or
Risk Guard.
"""

from __future__ import annotations

import time
from typing import Any
from uuid import UUID, uuid4

from app.services.capability_analysis import (
    AI_USAGE_PURPOSE,
    ANALYSIS_PROMPT_VERSION,
    run_capability_analysis,
)
from app.services.capability_dashboard import (
    attach_repair_state,
    build_capability_dashboard_notices,
)
from app.services.capability_repair import (
    BRANCH_PREFIX,
    advance_repair_job,
    repair_brief,
    running_release_sha,
)
from app.services.capability_repair_github import (
    CapabilityRepairGithub,
    CapabilityRepairGithubError,
)
from app.services.capability_repair_policy import (
    POLICY_VERSION,
    RepairPolicyError,
    build_manifest,
    check_base_freshness,
    manifest_sha256,
    sign_manifest,
)
from app.services.capability_repair_repository import (
    PostgresCapabilityRepairRepository,
)

_OPEN_FOR_ANALYSIS = {"needs_external_development", "blocked", "failed", "new"}


def repair_agent_enabled(settings: Any) -> bool:
    return bool(
        settings.capability_repair_agent_enabled
        and str(settings.capability_repair_github_token or "").strip()
        and str(getattr(settings, "capability_repair_signing_key", "") or "").strip()
    )


async def _issues_for(
    research_repository: Any,
    store: PostgresCapabilityRepairRepository,
    *,
    owner_user_id: str,
    settings: Any,
) -> list[dict[str, Any]]:
    rows = await research_repository.list_capability_dashboard_rows(
        owner_user_id=UUID(str(owner_user_id)), limit=200
    )
    issues = build_capability_dashboard_notices(
        rows, max_reextraction_attempts=settings.research_max_reextraction_attempts
    )
    analyses = await store.latest_analyses(
        evidence_fingerprints=sorted({issue["evidence_fingerprint"] for issue in issues}),
        prompt_version=ANALYSIS_PROMPT_VERSION,
    )
    return attach_repair_state(
        issues,
        analyses=analyses,
        jobs={},
        agent_enabled=repair_agent_enabled(settings),
        budget_usd=float(settings.capability_repair_budget_usd),
    )


async def process_capability_repair(
    *,
    research_repository: Any,
    settings: Any,
    worker_id: str,
    store: PostgresCapabilityRepairRepository | None = None,
    github: CapabilityRepairGithub | None = None,
) -> int:
    """Advance at most one due repair job; returns 1 when one was handled."""
    if not repair_agent_enabled(settings):
        return 0
    store = store or PostgresCapabilityRepairRepository(database_url=settings.database_url)
    job = await store.claim_due_job(worker_id=worker_id)
    if job is None:
        return 0
    github = github or CapabilityRepairGithub(
        token=settings.capability_repair_github_token,
        repo=settings.capability_repair_github_repo,
        workflow=settings.capability_repair_workflow,
    )
    poll = int(settings.capability_repair_poll_seconds)
    job_id = str(job["id"])
    branch = f"{BRANCH_PREFIX}{job_id}"

    if job["status"] == "approved":
        issues = await _issues_for(
            research_repository, store, owner_user_id=str(job["approved_by"]), settings=settings
        )
        issue = next((item for item in issues if item["id"] == job["issue_id"]), None)
        analysis = await store.get_analysis(analysis_id=job["analysis_id"])
        if (
            issue is None
            or analysis is None
            or issue["evidence_fingerprint"] != job["evidence_fingerprint"]
        ):
            await store.update_job(
                job_id=job["id"],
                worker_id=worker_id,
                updates={"status": "cancelled", "status_reason": "stale_evidence_before_dispatch"},
                next_check_seconds=poll,
                event_type="cancelled",
                payload={"reason": "stale_evidence_before_dispatch"},
            )
            return 1
        if int(job.get("attempt_count") or 0) >= int(job.get("max_attempts") or 1):
            await store.update_job(
                job_id=job["id"],
                worker_id=worker_id,
                updates={"status": "failed", "status_reason": "dispatch_attempts_exhausted"},
                next_check_seconds=poll,
                event_type="dispatch_blocked",
                payload={"reason": "dispatch_attempts_exhausted"},
            )
            return 1
        scope = job.get("scope") or {}

        async def cancel(reason: str, detail: str = "") -> int:
            await store.update_job(
                job_id=job["id"],
                worker_id=worker_id,
                updates={"status": "cancelled", "status_reason": reason, "error": detail[:500] or None},
                next_check_seconds=poll,
                event_type="cancelled",
                payload={"reason": reason, "detail": detail[:500]},
            )
            return 1

        # A changed policy or a moved base invalidates the approval: the
        # operator must approve again on the current code.
        if scope.get("policy_version") != POLICY_VERSION:
            return await cancel("policy_changed_reapproval_required")
        brief = repair_brief(job=job, issue=issue, analysis=analysis)
        try:
            manifest = build_manifest(
                job_id=job_id,
                approval_fingerprint=str(job["approval_fingerprint"]),
                plan_fingerprint=str(job["plan_fingerprint"]),
                base_commit=str(job.get("base_commit") or ""),
                approved_files=list(scope.get("approved_files") or []),
                affected_candidates=list(scope.get("affected_candidates") or []),
                budget_usd=float(job["budget_usd"]),
                brief=brief,
                # A fresh nonce per dispatch: the API authorizes one run for
                # exactly this manifest, so no earlier manifest can start one.
                dispatch_nonce=uuid4().hex,
                issued_at=int(time.time()),
            )
            changed_on_main = await github.changed_files(base=manifest["base_commit"], head="main")
            check_base_freshness(
                approved_files=manifest["approved_files"], changed_on_main=changed_on_main
            )
            encoded, signature = sign_manifest(manifest, settings.capability_repair_signing_key)
        except RepairPolicyError as exc:
            return await cancel(exc.code, str(exc))
        except CapabilityRepairGithubError as exc:
            # The base cannot be compared with main: never dispatch blind.
            return await cancel("base_commit_unverifiable", str(exc))
        attempts = int(job.get("attempt_count") or 0) + 1
        recorded = await store.record_dispatch(
            job_id=job["id"], worker_id=worker_id, manifest_sha256=manifest_sha256(encoded)
        )
        if recorded is None:
            # Revoked or taken over since the claim: never dispatch.
            return 1
        try:
            await github.dispatch(
                job_id=job_id,
                manifest=encoded,
                signature=signature,
                brief=brief,
            )
        except CapabilityRepairGithubError as exc:
            exhausted = attempts >= int(job.get("max_attempts") or 1)
            await store.update_job(
                job_id=job["id"],
                worker_id=worker_id,
                updates={
                    "attempt_count": attempts,
                    "error": str(exc)[:500],
                    **({"status": "failed", "status_reason": "dispatch_failed"} if exhausted else {}),
                },
                next_check_seconds=poll,
                event_type="dispatch_blocked",
                payload={"error": str(exc)[:500], "attempt": attempts},
            )
            return 1
        await store.update_job(
            job_id=job["id"],
            worker_id=worker_id,
            updates={"status": "dispatched", "branch": branch, "attempt_count": attempts},
            next_check_seconds=poll,
            event_type="dispatched",
            payload={"branch": branch, "attempt": attempts},
        )
        print(
            "[research] capability_repair_dispatched "
            f"job_id={job_id} issue={job['issue_id']} execution_authority=false",
            flush=True,
        )
        return 1

    run = pull = None
    deployed: bool | None = None
    release = running_release_sha()
    issue = None
    try:
        # Only the run the API bound to this job counts; another run with
        # the job id in its name (a replay, a manual dispatch) is ignored.
        if job["status"] in {"dispatched", "running"} and job.get("workflow_run_id"):
            run = await github.get_run(run_id=int(job["workflow_run_id"]))
        if job["status"] in {"dispatched", "running", "pr_created"}:
            pull = await github.find_pull(branch=job.get("branch") or branch)
        if job["status"] == "merged" and job.get("merge_commit_sha") and release:
            deployed = await github.contains(commit=str(job["merge_commit_sha"]), release=release)
    except CapabilityRepairGithubError as exc:
        await store.update_job(
            job_id=job["id"],
            worker_id=worker_id,
            updates={"error": str(exc)[:500]},
            next_check_seconds=poll * 2,
        )
        return 1
    if job["status"] == "deployed":
        issues = await _issues_for(
            research_repository, store, owner_user_id=str(job["approved_by"]), settings=settings
        )
        issue = next((item for item in issues if item["id"] == job["issue_id"]), None)

    updates, event, payload = advance_repair_job(
        job, run=run, pull=pull, deployed=deployed, release_sha=release, issue=issue
    )
    await store.update_job(
        job_id=job["id"],
        worker_id=worker_id,
        updates=updates,
        next_check_seconds=poll,
        event_type=event,
        payload=payload,
    )
    if event:
        print(
            "[research] capability_repair "
            f"job_id={job_id} event={event} execution_authority=false",
            flush=True,
        )
    return 1


async def process_capability_auto_diagnosis(
    *,
    research_repository: Any,
    settings: Any,
    owner_user_id: str | None,
    providers: Any,
    store: PostgresCapabilityRepairRepository | None = None,
) -> int:
    """At most one automatic AI analysis per cycle, within the daily cap."""
    if not settings.capability_auto_diagnosis_enabled or not owner_user_id:
        return 0
    if not settings.capability_diagnosis_ai_enabled:
        return 0
    store = store or PostgresCapabilityRepairRepository(database_url=settings.database_url)
    used = await store.count_recent_analyses(trigger="automatic")
    if used >= int(settings.capability_auto_diagnosis_daily_limit):
        return 0
    issues = await _issues_for(
        research_repository, store, owner_user_id=owner_user_id, settings=settings
    )
    target = next(
        (
            issue
            for issue in issues
            if issue.get("analysis") is None
            and not issue["stale"]
            and issue["workflow"]["status"] in _OPEN_FOR_ANALYSIS
            and issue["problem"]["class"] in {"registry_mapping", "unknown", "code_defect", "stale_metadata"}
        ),
        None,
    )
    if target is None:
        return 0
    if await store.count_recent_analyses(issue_id=target["id"]) >= int(
        settings.capability_diagnosis_max_calls_per_issue_per_day
    ):
        return 0
    analysis, result = await run_capability_analysis(issue=target, providers=providers)
    from app.services.research_explain import _record_usage

    await _record_usage(settings.database_url, result, AI_USAGE_PURPOSE)
    await store.save_analysis(
        issue=target,
        analysis=analysis,
        prompt_version=ANALYSIS_PROMPT_VERSION,
        trigger="automatic",
        requested_by=None,
        provider=result.provider,
        model=result.model,
        input_tokens=result.input_tokens,
        output_tokens=result.output_tokens,
        estimated_cost_usd=result.estimated_cost_usd,
    )
    print(
        "[research] capability_auto_diagnosis "
        f"issue={target['id']} status={analysis.get('status')} "
        "execution_authority=false",
        flush=True,
    )
    return 1
