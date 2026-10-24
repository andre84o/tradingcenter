"""The whole Strategy Advisor issue chain against PostgreSQL:

problem -> AI analysis -> generated prompt -> approval -> the right action
-> verification -> RESOLVED_VERIFIED, plus an unresolved problem that must
stay open and a returning problem that reopens the same issue. The learning
worker's sync step (``run_advisor_issue_sync_once``) is tested without a
database. AI provider and GitHub are fakes; nothing is dispatched.
"""

from __future__ import annotations

import asyncio
import json
from datetime import datetime, timedelta, timezone
from types import SimpleNamespace

import app.main as main_module
from app.services import agent_advisor_issue_sync as sync_module
from app.services.agent_advisor_issue_sync import refresh_pull_request, run_advisor_issue_sync_once

from test_agent_advisor_issue_api import _client, _issue, _settings, _store
# _client overrides authentication; its module's autouse fixture clears the
# override after each test and must run here too, or the override leaks into
# later tests on the same xdist worker (test_api_auth).
from test_agent_advisor_issue_api import _clear_overrides  # noqa: F401
from test_agent_advisor_issues import UNHEALTHY, WORKER, _finding, _report

T0 = datetime.now(timezone.utc).replace(microsecond=0)
HEALTHY = {"workers": [{"unit": "tradingcenter-colony.service", "status": "healthy"}]}
DEFECT = _finding("halt_reason_constraint_mismatch", severity="critical", scope={"type": "system", "component": "schema"})
OLD_CHECK = {"schema_checks": {"agents_execution_halt_reason_check": "CHECK (reason IN ('MANUAL'))"}}
NEW_CHECK = {"schema_checks": {"agents_execution_halt_reason_check": "CHECK (reason ~ 'CHAMPION_HEALTH_DEGRADED_V1:.*')"}}


class _Providers:
    async def call(self, *, role, system, prompt):
        return SimpleNamespace(
            text=json.dumps({"summary": "Colony worker failed.",
                             "cause": {"statement": "unit failed", "certainty": "verified",
                                       "facts": ["evidence.status"]}}),
            finish_reason="end_turn", provider="anthropic", model="claude-opus-5-5",
            input_tokens=100, output_tokens=50, cached_tokens=0, estimated_cost_usd=0.001,
        )


class _AdvisorRepo:
    async def record_ai_usage(self, **kwargs):
        return None


def _sync(store, findings, evidence, minutes):
    asyncio.run(store.sync(report=_report(findings), evidence=evidence, now=T0 + timedelta(minutes=minutes)))


def _approve(client, issue):
    response = client.post(f"/v1/advisor/issues/{issue['id']}/approve", json={
        "action_fingerprint": issue["proposed_action"]["action_fingerprint"],
        "evidence_fingerprint": issue["evidence_fingerprint"]})
    assert response.status_code == 200, response.text
    return response.json()["issue"]


def _events(store, issue_id):
    details = asyncio.run(store.issue_details(issue_id=str(issue_id)))
    return [event["event_type"] for event in details["events"]]


def test_service_issue_from_problem_to_verified_resolution_and_back(monkeypatch) -> None:
    store = _store()
    _sync(store, [WORKER], UNHEALTHY, 0)
    row = asyncio.run(store.list_issues())[0]
    monkeypatch.setattr(main_module, "_require_agent_advisor_repository", lambda: _AdvisorRepo())
    monkeypatch.setattr(main_module, "_advisor_ai_client", lambda settings: _Providers())
    client = _client(monkeypatch, _settings())

    issue = _issue(client, row["id"])
    assert issue["status"] == "AWAITING_APPROVAL"
    # AI analysis, then the prompt that quotes it.
    analysis = client.post(f"/v1/advisor/issues/{row['id']}/analyze")
    assert analysis.status_code == 200
    prompt = client.get(f"/v1/advisor/issues/{row['id']}/prompt").json()
    assert prompt["includes_current_ai_analysis"] is True
    # The approval says what it does: a recorded manual decision, no AI repair.
    issue = _issue(client, row["id"])
    assert issue["proposed_action"]["approval_effect"] == "records_manual_decision"
    assert issue["proposed_action"]["starts_ai_repair"] is False
    approved = _approve(client, issue)
    assert approved["open_action"]["route"] == "service_repair_plan"

    # The finding is gone, but the source cannot be read: no progress.
    _sync(store, [], {"workers": None}, 10)
    assert _issue(client, row["id"])["status"] != "RESOLVED_VERIFIED"
    # Positive observations, at least an hour apart.
    _sync(store, [], HEALTHY, 20)
    assert _issue(client, row["id"])["status"] == "VERIFYING"
    _sync(store, [], HEALTHY, 50)
    assert _issue(client, row["id"])["status"] == "VERIFYING"
    _sync(store, [], HEALTHY, 85)
    resolved = _issue(client, row["id"])
    assert resolved["status"] == "RESOLVED_VERIFIED" and resolved["resolved_at"]
    assert "resolved_verified" in _events(store, row["id"])

    # The problem returns: the same issue reopens.
    _sync(store, [WORKER], UNHEALTHY, 300)
    reopened = _issue(client, row["id"])
    assert reopened["status"] == "REOPENED" and reopened["reopen_count"] == 1
    assert len(asyncio.run(store.list_issues())) == 1


class _GitHub:
    def __init__(self, merged: bool, contains: bool) -> None:
        self.merged, self.contained = merged, contains

    async def get_pull(self, *, number):
        return {"state": "closed" if self.merged else "open", "html_url": f"https://github.com/x/y/pull/{number}",
                "merged_at": "2026-10-22T10:00:00Z" if self.merged else None,
                "merge_commit_sha": "m" * 40 if self.merged else None}

    async def contains(self, *, commit, release):
        return self.contained


def _code_fix_deployed(monkeypatch):
    store = _store()
    _sync(store, [DEFECT], OLD_CHECK, 0)
    row = asyncio.run(store.list_issues())[0]
    client = _client(monkeypatch, _settings(capability_repair_github_token=""))
    issue = _issue(client, row["id"])
    assert issue["route"] == "code_change"
    assert issue["proposed_action"]["approval_effect"] == "records_manual_code_fix"
    assert issue["proposed_action"]["starts_ai_repair"] is False
    prompt = client.get(f"/v1/advisor/issues/{row['id']}/prompt").json()
    assert "halt_reason_constraint_mismatch" in prompt["prompt"]
    _approve(client, issue)
    assert client.post(f"/v1/advisor/issues/{row['id']}/link-pr", json={"pr_number": 41}).status_code == 200
    action = asyncio.run(store.open_actions(issue_ids=[str(row["id"])]))[str(row["id"])]
    assert asyncio.run(refresh_pull_request(issue_repository=store, action=action, github=_GitHub(True, False),
                                            release_sha="r" * 40, actor="t")) == "merged"
    action = asyncio.run(store.open_actions(issue_ids=[str(row["id"])]))[str(row["id"])]
    assert asyncio.run(refresh_pull_request(issue_repository=store, action=action, github=_GitHub(True, True),
                                            release_sha="r" * 40, actor="t")) == "deployed"
    assert _issue(client, row["id"])["status"] == "VERIFYING"
    return store, client, row


def test_code_fix_resolves_only_when_the_defect_is_gone(monkeypatch) -> None:
    store, client, row = _code_fix_deployed(monkeypatch)
    _sync(store, [], NEW_CHECK, 30)
    _sync(store, [], NEW_CHECK, 100)
    issue = _issue(client, row["id"])
    assert issue["status"] == "RESOLVED_VERIFIED"
    assert issue["verification"]["basis"] == "schema_check_passed"


def test_deployed_fix_that_did_not_help_keeps_the_issue_open(monkeypatch) -> None:
    store, client, row = _code_fix_deployed(monkeypatch)
    # The finding is absent from the report but the constraint is unchanged:
    # never clean, never resolved.
    _sync(store, [], OLD_CHECK, 30)
    _sync(store, [], OLD_CHECK, 120)
    assert _issue(client, row["id"])["status"] != "RESOLVED_VERIFIED"
    # The defect is observed again after the deploy grace: the action fails.
    _sync(store, [DEFECT], OLD_CHECK, 200)
    issue = _issue(client, row["id"])
    assert issue["status"] == "OPEN" and issue["resolved_at"] is None
    assert "action_failed" in _events(store, row["id"])


# -- learning worker: keeps verifying while the dashboard is closed -----------


class _FakeIssues:
    def __init__(self) -> None:
        self.syncs: list[str] = []
        self.postponed = 0

    async def sync(self, *, report, evidence, actor):
        self.syncs.append(actor)
        return {"observed": 1, "created": 0, "updated": 1, "resolved": 0, "reopened": 0}

    async def due_pull_request_actions(self, *, limit):
        return [{"id": "a-1", "pr_number": 9}]

    async def postpone_check(self, *, action_id, seconds):
        self.postponed += 1

    async def update_action(self, **kwargs):
        return None


class _FakeAdvisor:
    def __init__(self) -> None:
        self.collected = 0

    async def collect_evidence(self, **kwargs):
        self.collected += 1
        return {"generated_at": T0.isoformat()}


def test_learning_worker_sync_runs_per_interval_and_follows_pull_requests(monkeypatch) -> None:
    monkeypatch.setattr(sync_module, "build_agent_advisor_report", lambda evidence: _report([WORKER]))
    sync_module.reset_issue_sync_state()
    issue_repo, advisor_repo = _FakeIssues(), _FakeAdvisor()
    off = SimpleNamespace(advisor_issue_sync_enabled=False, advisor_issue_sync_interval_minutes=60)
    on = SimpleNamespace(advisor_issue_sync_enabled=True, advisor_issue_sync_interval_minutes=60)

    def run(settings, minutes, github=True):
        return asyncio.run(run_advisor_issue_sync_once(
            settings=settings, advisor_repository=advisor_repo, issue_repository=issue_repo,
            github_factory=(lambda: _GitHub(False, False)) if github else None,
            release_sha="r" * 40, now=T0 + timedelta(minutes=minutes)))

    assert run(off, 0)["status"] == "disabled" and issue_repo.syncs == []
    first = run(on, 0)
    assert first["status"] == "ran" and first["pull_requests_checked"] == 1
    assert issue_repo.syncs == ["learning-worker"] and advisor_repo.collected == 1
    assert run(on, 30)["status"] == "skipped_interval"
    second = run(on, 61, github=False)
    assert second["status"] == "ran" and second["pull_requests_checked"] == 0
    assert issue_repo.syncs == ["learning-worker", "learning-worker"]
    sync_module.reset_issue_sync_state()


def test_learning_worker_calls_the_sync_only_behind_its_flag() -> None:
    from pathlib import Path

    source = Path("app/workers/learning.py").read_text(encoding="utf-8")
    assert 'if getattr(settings, "advisor_issue_sync_enabled", False):' in source
    assert "await run_advisor_issue_sync_once(" in source
    from app.config import Settings

    assert Settings(_env_file=None).advisor_issue_sync_enabled is False
