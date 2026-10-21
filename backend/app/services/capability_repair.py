"""Operator-approved AI code repair of one Capability issue.

"Godkänn AI-fix" approves exactly one validated analysis plan. The approval
is bound to the issue, its evidence fingerprint, the plan fingerprint, the
base commit, the repair scope (allowed and forbidden paths, tools, file
limit), the budget and the operator; any change in evidence or plan makes
the approval stale and it is refused. A repair job then runs in GitHub
Actions (``.github/workflows/capability-repair-agent.yml``): a separate
branch, Claude Code with a fixed tool allow-list, the backend tests, a scope
check of the diff and a draft pull request. Approving a fix never approves
a merge or a deployment.

The research worker follows a job: dispatch, workflow run, pull request,
merge, deployment (the merge commit is contained in the release the worker
runs) and verification (a fresh observation shows the gap resolved). Only
that last step marks the issue solved. This module is pure; the GitHub
calls live in ``capability_repair_github.py`` and persistence in
``capability_repair_repository.py``.
"""

from __future__ import annotations

from datetime import datetime, timezone
from hashlib import sha256
import json
from pathlib import Path
import re
from typing import Any

from app.services.capability_repair_policy import (
    POLICY_VERSION,
    REPAIR_ALLOWED_PATHS,
    REPAIR_ALLOWED_TOOLS,
    REPAIR_FORBIDDEN_PATHS,
    REPAIR_MAX_CHANGED_FILES,
    RepairPolicyError,
    approved_files_for_plan,
)
from app.services.capability_prompt import build_capability_prompt, redact


CAPABILITY_REPAIR_VERSION = "capability-repair-v2"
OPEN_JOB_STATUSES = ("approved", "dispatched", "running", "pr_created", "merged", "deployed")
MAX_BRIEF_CHARS = 20000
BRANCH_PREFIX = "capability-repair/"

# Repair job status -> Capability Center workflow status.
WORKFLOW_STATUS_OF_JOB = {
    "approved": "repair_approved",
    "dispatched": "repair_running",
    "running": "repair_running",
    "pr_created": "awaiting_merge",
    "merged": "awaiting_deploy",
    "deployed": "awaiting_verification",
    "failed": "failed",
}


class CapabilityRepairError(RuntimeError):
    def __init__(self, code: str, message: str | None = None) -> None:
        self.code = code
        super().__init__(message or code)


def _fingerprint(value: Any) -> str:
    encoded = json.dumps(
        value, sort_keys=True, separators=(",", ":"), ensure_ascii=True, default=str
    ).encode("utf-8")
    return sha256(encoded).hexdigest()


_RELEASE_PATH = re.compile(r"/releases/([0-9a-f]{40})/")


def running_release_sha(module_path: str | None = None) -> str | None:
    """The release SHA this process runs from (staged release layout)."""
    path = str(Path(module_path or __file__).resolve())
    match = _RELEASE_PATH.search(path)
    return match.group(1) if match else None


# Hard limits the workflow enforces besides the budget.
WORKFLOW_TIMEOUT_MINUTES = 30


def repair_scope(
    *,
    budget_usd: float,
    approved_files: list[str],
    affected_candidates: list[str],
) -> dict[str, Any]:
    """The per-job grant plus the hard limits; part of the fingerprint."""
    return {
        "version": CAPABILITY_REPAIR_VERSION,
        "policy_version": POLICY_VERSION,
        "approved_files": list(approved_files),
        "affected_candidates": list(affected_candidates),
        "allowed_paths": list(REPAIR_ALLOWED_PATHS),
        "forbidden_paths": list(REPAIR_FORBIDDEN_PATHS),
        "allowed_tools": list(REPAIR_ALLOWED_TOOLS),
        "max_changed_files": REPAIR_MAX_CHANGED_FILES,
        "max_budget_usd": float(budget_usd),
        "timeout_minutes": WORKFLOW_TIMEOUT_MINUTES,
        "merge_allowed": False,
        "deploy_allowed": False,
        "production_secrets": False,
    }


def check_repair_approval(
    *,
    issue: dict[str, Any] | None,
    analysis: dict[str, Any] | None,
    assessment: dict[str, Any] | None,
    evidence_fingerprint: str,
    plan_fingerprint: str,
    agent_enabled: bool,
) -> None:
    """Refuse an approval that is not for the current issue and plan."""
    if issue is None:
        raise CapabilityRepairError("issue_not_found")
    if analysis is None or analysis.get("status") != "valid":
        raise CapabilityRepairError("no_valid_analysis")
    if str(evidence_fingerprint or "") != str(issue.get("evidence_fingerprint") or ""):
        raise CapabilityRepairError("stale_evidence")
    if str(analysis.get("evidence_fingerprint") or "") != str(issue.get("evidence_fingerprint") or ""):
        raise CapabilityRepairError("stale_analysis")
    if str(plan_fingerprint or "") != str(analysis.get("plan_fingerprint") or ""):
        raise CapabilityRepairError("stale_plan")
    if analysis.get("plan_decision") == "rejected":
        raise CapabilityRepairError("plan_rejected")
    if not (assessment or {}).get("auto_repair_eligible"):
        raise CapabilityRepairError("not_auto_repairable")
    if not agent_enabled:
        raise CapabilityRepairError("agent_not_configured")
    try:
        approved_files_for_plan((analysis.get("plan") or {}).get("files") or [])
    except RepairPolicyError as exc:
        raise CapabilityRepairError(exc.code) from exc


def build_repair_job(
    *,
    issue: dict[str, Any],
    analysis: dict[str, Any],
    operator_id: str,
    base_commit: str | None,
    budget_usd: float,
) -> dict[str, Any]:
    if not str(operator_id or "").strip():
        raise CapabilityRepairError("operator_missing")
    # The approval is for one exact commit: without a known release SHA the
    # agent could only work against whatever main is when it starts.
    if not re.fullmatch(r"[0-9a-f]{40}", str(base_commit or "")):
        raise CapabilityRepairError("base_commit_unknown")
    try:
        approved_files = approved_files_for_plan(
            (analysis.get("plan") or {}).get("files") or []
        )
    except RepairPolicyError as exc:
        raise CapabilityRepairError(exc.code) from exc
    affected = sorted(
        {str(case.get("candidate_id")) for case in issue.get("cases") or [] if case.get("candidate_id")}
    )
    scope = repair_scope(
        budget_usd=budget_usd,
        approved_files=approved_files,
        affected_candidates=affected,
    )
    core = {
        "version": CAPABILITY_REPAIR_VERSION,
        "issue_id": issue["id"],
        "feature_key": issue["feature_key"],
        "evidence_fingerprint": issue["evidence_fingerprint"],
        "analysis_id": str(analysis["id"]),
        "plan_fingerprint": analysis["plan_fingerprint"],
        "base_commit": base_commit,
        "scope": scope,
        "budget_usd": float(budget_usd),
        "approved_by": str(operator_id),
    }
    return {**core, "approval_fingerprint": _fingerprint(core)}


def repair_brief(
    *,
    job: dict[str, Any],
    issue: dict[str, Any],
    analysis: dict[str, Any],
) -> str:
    """The versioned task text handed to the code agent."""
    plan = analysis.get("plan") or {}
    scope = job.get("scope") or {}
    lines = [
        build_capability_prompt(issue, analysis=analysis).rstrip(),
        "",
        "## Godkänd, avgränsad åtgärdsplan (AI-kodreparation)",
        f"Jobb: {job.get('id')}  Planfingeravtryck: {job.get('plan_fingerprint')}",
        f"Godkänd sammanfattning: {redact(analysis.get('summary'), limit=1200)}",
    ]
    for step in plan.get("steps") or []:
        lines.append(f"- {redact(step, limit=300)}")
    lines += [
        "Filer som planen pekar ut: " + ", ".join(plan.get("files") or []),
        "Tester att lägga till eller köra: "
        + "; ".join(redact(t, limit=200) for t in plan.get("tests") or []),
        "",
        "## Gränser (kontrolleras av workflowet; brott ger ingen PR)",
        "- Ändra bara exakt dessa filer: " + ", ".join(scope.get("approved_files") or []),
        "- Ändra aldrig: " + ", ".join(scope.get("forbidden_paths") or []),
        f"- Högst {scope.get('max_changed_files')} ändrade filer.",
        "- Ändringen gäller Research-funktioner för de berörda kandidaterna "
        "och får inte ändra beteendet för andra strategier, PAPER, LIVE eller "
        "Risk Guard. Strategispecifika regler, stopp, exits och risk hör "
        "hemma i kandidatens spec eller agentens genom, inte i delad kod.",
        "- Gör minsta möjliga ändring som planen beskriver. Utöka inte uppdraget.",
        "- Skriv ett fokuserat test som visar felet och att det är rättat.",
        "- Du har bara fil-verktyg (läsa, söka, redigera). Workflowet kör "
        "testerna mot en egen PostgreSQL efter en oberoende kontroll av dina "
        "ändringar och gör commit och utkast-PR; du committar, pushar, "
        "mergar och driftsätter inte.",
        "- Om planen inte går att genomföra säkert: ändra ingenting och "
        "förklara varför i ditt slutsvar.",
    ]
    text = "\n".join(lines) + "\n"
    if len(text) > MAX_BRIEF_CHARS:
        text = text[:MAX_BRIEF_CHARS] + "\n…(avkortat)\n"
    return text


def _now() -> datetime:
    return datetime.now(timezone.utc)


def advance_repair_job(
    job: dict[str, Any],
    *,
    run: dict[str, Any] | None,
    pull: dict[str, Any] | None,
    deployed: bool | None,
    release_sha: str | None,
    issue: dict[str, Any] | None,
    now: datetime | None = None,
) -> tuple[dict[str, Any], str | None, dict[str, Any]]:
    """Next state of a dispatched job from what GitHub and the case show.

    Returns (field updates, event type or None, event payload). Pure: the
    caller fetched ``run`` (the workflow run), ``pull`` (the PR for the job
    branch), ``deployed`` (merge commit contained in ``release_sha``) and
    the current ``issue``.
    """
    moment = now or _now()
    status = str(job.get("status") or "")
    updates: dict[str, Any] = {}

    if pull is not None:
        updates.update(
            {
                "pr_number": pull.get("number"),
                "pr_url": pull.get("html_url"),
                "pr_state": pull.get("state"),
            }
        )
        if pull.get("files"):
            updates["changed_files"] = list(pull["files"])
        if pull.get("tests"):
            updates["tests"] = dict(pull["tests"])
        if pull.get("agent_cost_usd") is not None:
            updates["agent_cost_usd"] = pull["agent_cost_usd"]
    if run is not None:
        updates.update(
            {
                "workflow_run_id": run.get("id"),
                "workflow_run_url": run.get("html_url"),
            }
        )

    if status in {"dispatched", "running"}:
        if pull is not None:
            return (
                {**updates, "status": "pr_created"},
                "pr_created",
                {"pr_url": pull.get("html_url")},
            )
        if run is None:
            return updates, None, {}
        if run.get("status") != "completed":
            if status == "dispatched":
                return {**updates, "status": "running"}, "run_started", {"run_url": run.get("html_url")}
            return updates, None, {}
        return (
            {
                **updates,
                "status": "failed",
                "status_reason": f"workflow_{run.get('conclusion') or 'unknown'}_without_pr",
                "error": redact(run.get("summary") or run.get("conclusion"), limit=500),
            },
            "run_failed",
            {"conclusion": run.get("conclusion"), "run_url": run.get("html_url")},
        )

    if status == "pr_created" and pull is not None:
        if pull.get("merged_at"):
            return (
                {
                    **updates,
                    "status": "merged",
                    "merged_at": pull.get("merged_at"),
                    "merge_commit_sha": pull.get("merge_commit_sha"),
                },
                "merged",
                {"merge_commit_sha": pull.get("merge_commit_sha")},
            )
        if pull.get("state") == "closed":
            return (
                {**updates, "status": "cancelled", "status_reason": "pr_closed_without_merge"},
                "pr_closed",
                {},
            )
        return updates, None, {}

    if status == "merged" and deployed:
        return (
            {**updates, "status": "deployed", "deployed_release_sha": release_sha, "deployed_at": moment},
            "deployed",
            {"release_sha": release_sha},
        )

    if status == "deployed" and issue is not None:
        deployed_at = job.get("deployed_at")
        cases = issue.get("cases") or []
        observed_after = [
            case
            for case in cases
            if _later(case.get("last_seen_at"), deployed_at)
        ]
        if cases and len(observed_after) == len(cases):
            if all(case["workflow"]["status"] == "resolved_verified" for case in cases):
                return (
                    {**updates, "status": "verified", "verified_at": moment},
                    "verified",
                    {"cases": len(cases)},
                )
            return (
                {**updates, "status": "failed", "status_reason": "problem_persists_after_deploy"},
                "verification_failed",
                {"cases": len(cases)},
            )
    if status == "deployed" and issue is None:
        # The issue no longer appears: every gap row for it is gone or
        # resolved into another issue; verified only by a resolved case.
        return updates, None, {}
    return updates, None, {}


def _later(left: Any, right: Any) -> bool:
    def parse(value: Any) -> datetime | None:
        if isinstance(value, datetime):
            return value if value.tzinfo else value.replace(tzinfo=timezone.utc)
        try:
            parsed = datetime.fromisoformat(str(value).replace("Z", "+00:00"))
        except (TypeError, ValueError):
            return None
        return parsed if parsed.tzinfo else parsed.replace(tzinfo=timezone.utc)

    a, b = parse(left), parse(right)
    return a is not None and b is not None and a > b


def repair_view(job: dict[str, Any] | None) -> dict[str, Any] | None:
    """The API shape of a repair job (no secrets are stored on it)."""
    if not job:
        return None

    def iso(value: Any) -> Any:
        return value.isoformat() if hasattr(value, "isoformat") else value

    return {
        "id": str(job.get("id")),
        "status": job.get("status"),
        "workflow_status": WORKFLOW_STATUS_OF_JOB.get(str(job.get("status"))),
        "status_reason": job.get("status_reason"),
        "agent": "claude-code (GitHub Actions)",
        "branch": job.get("branch"),
        "workflow_run_url": job.get("workflow_run_url"),
        "pr_number": job.get("pr_number"),
        "pr_url": job.get("pr_url"),
        "pr_state": job.get("pr_state"),
        "changed_files": job.get("changed_files") or [],
        "tests": job.get("tests") or {},
        "attempt_count": job.get("attempt_count"),
        "max_attempts": job.get("max_attempts"),
        "budget_usd": str(job.get("budget_usd")) if job.get("budget_usd") is not None else None,
        "agent_cost_usd": str(job.get("agent_cost_usd")) if job.get("agent_cost_usd") is not None else None,
        "base_commit": job.get("base_commit"),
        "merge_commit_sha": job.get("merge_commit_sha"),
        "deployed_release_sha": job.get("deployed_release_sha"),
        "approved_at": iso(job.get("approved_at")),
        "merged_at": iso(job.get("merged_at")),
        "deployed_at": iso(job.get("deployed_at")),
        "verified_at": iso(job.get("verified_at")),
        "updated_at": iso(job.get("updated_at")),
        "error": job.get("error"),
    }
