"""Keep the Strategy Advisor issue ledger current from existing schedules.

Two existing paths observe issues; no new worker or timer is added:

* the API, whenever it builds a fresh advisor report for the default window
  (``sync_report_issues``), i.e. at most once per report cache period while
  the dashboard is open;
* ``tradingcenter-learning.service``, once per
  ``ADVISOR_ISSUE_SYNC_INTERVAL_MINUTES`` when ``ADVISOR_ISSUE_SYNC_ENABLED``
  is true (``run_advisor_issue_sync_once``), so verification continues when
  nobody looks. The same cycle follows linked fix pull requests (read-only
  GitHub REST calls with the Capability Center token, at most a few per
  cycle, each at most every ``PR_CHECK_SECONDS``).

Nothing here calls an AI provider, executes a command, or changes PAPER,
LIVE, Risk Guard, a genome or a Champion.
"""

from __future__ import annotations

from datetime import datetime, timedelta, timezone
from typing import Any, Callable

from app.services.agent_advisor import build_agent_advisor_report
from app.services.agent_advisor_issues import (
    FIX_IN_PROGRESS,
    LEDGER_DECISION_HOURS,
    LEDGER_OUTCOME_DAYS,
    OPEN,
    VERIFYING,
    ledger_window,
)


PR_CHECK_SECONDS = 600
PR_CHECKS_PER_CYCLE = 5

_LAST_SYNC: dict[str, datetime] = {}


def reset_issue_sync_state() -> None:
    _LAST_SYNC.clear()


async def sync_report_issues(
    *,
    issue_repository: Any,
    report: dict[str, Any],
    evidence: dict[str, Any],
    actor: str,
) -> dict[str, Any]:
    """Best-effort observation of one report; never fails the caller."""
    if not ledger_window(report):
        return {"available": True, "synced": False, "reason": "non_default_window"}
    try:
        counts = await issue_repository.sync(report=report, evidence=evidence, actor=actor)
    except Exception as exc:  # migration missing, database down
        return {"available": False, "synced": False, "error": type(exc).__name__}
    return {"available": True, "synced": True, **counts}


async def refresh_pull_request(
    *,
    issue_repository: Any,
    action: dict[str, Any],
    github: Any,
    release_sha: str | None,
    actor: str,
) -> str:
    """Follow one linked pull request: open, merged, deployed or closed."""
    pull = await github.get_pull(number=int(action["pr_number"]))
    if pull is None:
        await issue_repository.postpone_check(action_id=action["id"], seconds=PR_CHECK_SECONDS)
        return "not_found"
    fields: dict[str, Any] = {
        "pr_state": pull.get("state"),
        "pr_url": pull.get("html_url"),
        "next_check_at": datetime.now(timezone.utc) + timedelta(seconds=PR_CHECK_SECONDS),
    }
    if pull.get("state") == "closed" and not pull.get("merged_at"):
        await issue_repository.update_action(
            action_id=action["id"],
            actor=actor,
            fields={**fields, "status": "failed", "status_reason": "pull_request_closed_unmerged"},
            event_type="action_failed",
            issue_status=OPEN,
        )
        return "closed"
    if pull.get("merged_at") and not action.get("pr_merged_at"):
        fields.update(
            {
                "pr_merged_at": pull["merged_at"],
                "merge_commit_sha": pull.get("merge_commit_sha"),
                "status": "executing",
                "status_reason": "pull_request_merged_awaiting_deploy",
            }
        )
        action = {**action, **fields}
        await issue_repository.update_action(
            action_id=action["id"],
            actor=actor,
            fields=fields,
            event_type="action_progress",
            issue_status=FIX_IN_PROGRESS,
        )
        fields = {"next_check_at": fields["next_check_at"]}
    commit = action.get("merge_commit_sha")
    if commit and release_sha and await github.contains(commit=commit, release=release_sha):
        await issue_repository.update_action(
            action_id=action["id"],
            actor=actor,
            fields={
                **fields,
                "deployed_release_sha": release_sha,
                "deployed_at": datetime.now(timezone.utc),
                "status": "executing",
                "status_reason": "fix_deployed_awaiting_observation",
            },
            event_type="action_progress",
            issue_status=VERIFYING,
        )
        return "deployed"
    if fields.get("pr_state") is not None:
        await issue_repository.update_action(
            action_id=action["id"],
            actor=actor,
            fields=fields,
            event_type="action_progress",
            payload={"pr_state": pull.get("state"), "merged": bool(pull.get("merged_at"))},
        )
    else:
        await issue_repository.postpone_check(action_id=action["id"], seconds=PR_CHECK_SECONDS)
    return "merged" if action.get("pr_merged_at") else "open"


async def run_advisor_issue_sync_once(
    *,
    settings: Any,
    advisor_repository: Any,
    issue_repository: Any,
    github_factory: Callable[[], Any] | None = None,
    release_sha: str | None = None,
    now: datetime | None = None,
) -> dict[str, Any]:
    """Learning-worker step: observe the default report, follow linked PRs."""
    current = now or datetime.now(timezone.utc)
    result: dict[str, Any] = {"status": "disabled", "errors": 0, "pull_requests_checked": 0}
    if not getattr(settings, "advisor_issue_sync_enabled", False):
        return result
    interval = timedelta(minutes=int(getattr(settings, "advisor_issue_sync_interval_minutes", 60)))
    last = _LAST_SYNC.get("sync")
    if last is not None and current - last < interval:
        result["status"] = "skipped_interval"
        return result
    _LAST_SYNC["sync"] = current
    evidence = await advisor_repository.collect_evidence(
        decision_hours=LEDGER_DECISION_HOURS,
        outcome_days=LEDGER_OUTCOME_DAYS,
    )
    report = build_agent_advisor_report(evidence)
    counts = await issue_repository.sync(report=report, evidence=evidence, actor="learning-worker")
    result.update({"status": "ran", **counts})
    if github_factory is None:
        return result
    try:
        github = github_factory()
    except Exception:
        return result
    for action in await issue_repository.due_pull_request_actions(limit=PR_CHECKS_PER_CYCLE):
        try:
            await refresh_pull_request(
                issue_repository=issue_repository,
                action=action,
                github=github,
                release_sha=release_sha,
                actor="learning-worker",
            )
            result["pull_requests_checked"] += 1
        except Exception:
            result["errors"] += 1
            await issue_repository.postpone_check(action_id=action["id"], seconds=PR_CHECK_SECONDS)
    return result


__all__ = [
    "refresh_pull_request",
    "reset_issue_sync_state",
    "run_advisor_issue_sync_once",
    "sync_report_issues",
]
