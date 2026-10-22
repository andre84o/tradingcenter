"""Strategy Advisor issue ledger against PostgreSQL (migration 101).

Requires a migrated, isolated TEST_DATABASE_URL (CI applies all migrations
to a fresh database). Covers: repeated and concurrent syncs create no
duplicates, concurrent approvals end with one action, a rejected plan is not
approvable, one analysis at a time, reopen keeps history.
"""

from __future__ import annotations

import asyncio
import os
from datetime import timedelta
from uuid import uuid4

import pytest

from app.services.agent_advisor_issue_repository import PostgresAgentAdvisorIssueRepository
from app.services.agent_advisor_issues import (
    AdvisorIssueError,
    action_for_issue,
)
from app.services.clock import utc_now

from test_agent_advisor_issues import HEALTHY, UNHEALTHY, WORKER, _report


def _dsn() -> str:
    dsn = os.getenv("TEST_DATABASE_URL")
    if not dsn:
        pytest.skip("requires migrated isolated TEST_DATABASE_URL")
    return dsn


async def _reset(repo: PostgresAgentAdvisorIssueRepository) -> None:
    conn = await repo._connect(autocommit=True)
    try:
        await repo._all(
            conn,
            "truncate public.agent_advisor_issue_events, public.agent_advisor_issue_analyses, "
            "public.agent_advisor_issue_actions, public.agent_advisor_issues",
        )
    finally:
        await conn.close()


def _run(coro):
    return asyncio.run(coro)


def test_repeated_and_concurrent_syncs_keep_one_issue() -> None:
    repo = PostgresAgentAdvisorIssueRepository(database_url=_dsn())

    async def scenario():
        await _reset(repo)
        now = utc_now()
        report = _report([WORKER])
        await asyncio.gather(*(repo.sync(report=report, evidence=UNHEALTHY, now=now) for _ in range(4)))
        await repo.sync(report=report, evidence=UNHEALTHY, now=now + timedelta(minutes=5))
        rows = await repo.list_issues()
        assert len(rows) == 1
        assert rows[0]["observation_count"] == 5
        details = await repo.issue_details(issue_id=str(rows[0]["id"]))
        assert [event["event_type"] for event in details["events"]].count("opened") == 1
        # resolution needs repeated positive evidence over an hour
        await repo.sync(report=_report([]), evidence=HEALTHY, now=now + timedelta(minutes=10))
        await repo.sync(report=_report([]), evidence=HEALTHY, now=now + timedelta(hours=2))
        resolved = (await repo.list_issues())[0]
        assert resolved["status"] == "RESOLVED_VERIFIED" and resolved["resolved_at"] is not None
        # the same problem again reopens the same row
        await repo.sync(report=report, evidence=UNHEALTHY, now=now + timedelta(hours=3))
        rows = await repo.list_issues()
        assert len(rows) == 1 and rows[0]["status"] == "REOPENED" and rows[0]["reopen_count"] == 1

    _run(scenario())


def test_concurrent_approvals_create_one_action_and_rejection_blocks_reapproval() -> None:
    repo = PostgresAgentAdvisorIssueRepository(database_url=_dsn())
    operator = str(uuid4())

    async def scenario():
        await _reset(repo)
        await repo.sync(report=_report([WORKER]), evidence=UNHEALTHY)
        issue = (await repo.list_issues())[0]
        action = action_for_issue(issue)

        async def approve():
            try:
                return await repo.approve_action(
                    issue_id=str(issue["id"]),
                    evidence_fingerprint=issue["evidence_fingerprint"],
                    action=action,
                    prompt_sha256=None,
                    operator_id=operator,
                    operator_email="op@example.com",
                )
            except Exception as exc:  # unique-index race is acceptable as a refusal
                return exc

        results = await asyncio.gather(*(approve() for _ in range(5)))
        created = [r for r in results if isinstance(r, tuple) and r[1]]
        assert len(created) == 1
        actions = await repo.open_actions(issue_ids=[str(issue["id"])])
        assert len(actions) == 1
        assert (await repo.get_issue(issue_id=str(issue["id"])))["status"] == "FIX_PENDING"
        # stale evidence is refused
        with pytest.raises(AdvisorIssueError):
            await repo.approve_action(
                issue_id=str(issue["id"]), evidence_fingerprint="x" * 64, action=action | {"action_fingerprint": "y" * 64},
                prompt_sha256=None, operator_id=operator, operator_email=None,
            )

        await _reset(repo)
        await repo.sync(report=_report([WORKER]), evidence=UNHEALTHY)
        issue = (await repo.list_issues())[0]
        action = action_for_issue(issue)
        await repo.reject_action(
            issue_id=str(issue["id"]), evidence_fingerprint=issue["evidence_fingerprint"], action=action,
            operator_id=operator, operator_email=None, reason="not now",
        )
        rejected = await repo.rejected_fingerprints(issue_ids=[str(issue["id"])])
        assert action["action_fingerprint"] in rejected[str(issue["id"])]
        with pytest.raises(AdvisorIssueError) as refused:
            await repo.approve_action(
                issue_id=str(issue["id"]), evidence_fingerprint=issue["evidence_fingerprint"], action=action,
                prompt_sha256=None, operator_id=operator, operator_email=None,
            )
        assert refused.value.code == "action_rejected_by_operator"
        history = await repo.issue_details(issue_id=str(issue["id"]))
        assert "action_rejected" in [event["event_type"] for event in history["events"]]

    _run(scenario())


def test_one_analysis_at_a_time_and_failure_restores_status() -> None:
    repo = PostgresAgentAdvisorIssueRepository(database_url=_dsn())

    async def scenario():
        await _reset(repo)
        await repo.sync(report=_report([WORKER]), evidence=UNHEALTHY)
        issue = (await repo.list_issues())[0]
        before = issue["status"]
        await repo.begin_analysis(issue_id=str(issue["id"]), actor="operator:x")
        with pytest.raises(AdvisorIssueError) as second:
            await repo.begin_analysis(issue_id=str(issue["id"]), actor="operator:x")
        assert second.value.code == "analysis_already_running"
        # a sync during the analysis keeps the marker
        await repo.sync(report=_report([WORKER]), evidence=UNHEALTHY)
        assert (await repo.get_issue(issue_id=str(issue["id"])))["status"] == "ANALYZING"
        await repo.finish_analysis(issue_id=str(issue["id"]), actor="operator:x", analysis=None, error="ProviderCallError")
        restored = await repo.get_issue(issue_id=str(issue["id"]))
        assert restored["status"] == before and restored["analyzing_since"] is None
        saved = await repo.finish_analysis(
            issue_id=str(issue["id"]), actor="operator:x",
            analysis={"status": "invalid", "analysis": {}, "validation": {"error": "not_json"},
                      "evidence_fingerprint": issue["evidence_fingerprint"], "prompt_version": "v",
                      "provider": "anthropic", "model": "m"},
        )
        assert saved["status"] == "invalid"
        assert await repo.count_recent_analyses(issue_id=str(issue["id"])) == 1
        assert await repo.latest_analyses(issue_ids=[str(issue["id"])]) == {}

    _run(scenario())


def test_manual_reopen_only_for_closed_issues() -> None:
    repo = PostgresAgentAdvisorIssueRepository(database_url=_dsn())
    operator = str(uuid4())

    async def scenario():
        await _reset(repo)
        now = utc_now()
        await repo.sync(report=_report([WORKER]), evidence=UNHEALTHY, now=now)
        issue = (await repo.list_issues())[0]
        with pytest.raises(AdvisorIssueError):
            await repo.reopen(issue_id=str(issue["id"]), operator_id=operator, reason="r")
        await repo.sync(report=_report([]), evidence=HEALTHY, now=now + timedelta(minutes=5))
        await repo.sync(report=_report([]), evidence=HEALTHY, now=now + timedelta(hours=2))
        reopened = await repo.reopen(issue_id=str(issue["id"]), operator_id=operator, reason="still broken")
        assert reopened["status"] == "REOPENED" and reopened["reopen_count"] == 1
        events = (await repo.issue_details(issue_id=str(issue["id"])))["events"]
        assert {"opened", "resolved_verified", "reopened"} <= {event["event_type"] for event in events}

    _run(scenario())
