"""Strategy Advisor issue endpoints: authorization, stale decisions, route
dispatch, AI failures and pull-request links. Authorization tests need no
database; the flow tests use a migrated TEST_DATABASE_URL with fakes for the
AI provider, the validation queue and GitHub."""

from __future__ import annotations

import asyncio
import json
import os
from types import SimpleNamespace
from uuid import uuid4

import pytest
from fastapi.testclient import TestClient

import app.main as main_module
from app.config import Settings
from app.dependencies.auth import require_authenticated_user
from app.main import app
from app.services.agent_advisor_issue_repository import PostgresAgentAdvisorIssueRepository

from test_agent_advisor_issues import (
    AGENT,
    UNHEALTHY,
    WORKER,
    _agent_row,
    _agent_scope,
    _finding,
    _rec,
    _report,
)


OPERATOR = {"id": str(uuid4()), "email": "operator@example.com"}
FP = "f" * 64


def _client(monkeypatch, settings, user=OPERATOR) -> TestClient:
    async def authenticated_user():
        return user

    app.dependency_overrides[require_authenticated_user] = authenticated_user
    monkeypatch.setattr(main_module, "get_settings", lambda: settings)
    return TestClient(app)


def _settings(**overrides):
    values = dict(
        _env_file=None,
        database_backend="postgres",
        database_url=os.getenv("TEST_DATABASE_URL") or "postgresql://unused",
        advisor_issue_approver_emails="operator@example.com",
        advisor_ai_enabled=True,
        advisor_validation_queue_enabled=True,
        advisor_report_cache_seconds=0,
    )
    values.update(overrides)
    return Settings(**values)


@pytest.fixture(autouse=True)
def _clear_overrides():
    yield
    app.dependency_overrides.clear()


# -- authorization without a database ------------------------------------------


def test_decisions_need_a_configured_approver(monkeypatch) -> None:
    body = {"action_fingerprint": FP, "evidence_fingerprint": FP}
    issue = str(uuid4())
    client = _client(monkeypatch, _settings(advisor_issue_approver_emails=""))
    for path in ("approve", "reject"):
        response = client.post(f"/v1/advisor/issues/{issue}/{path}", json=body)
        assert response.status_code == 403
        assert "ADVISOR_ISSUE_APPROVER_EMAILS" in response.json()["detail"]
    assert client.post(f"/v1/advisor/issues/{issue}/link-pr", json={"pr_number": 3}).status_code == 403
    assert client.post(f"/v1/advisor/issues/{issue}/reopen", json={}).status_code == 403


def test_a_user_outside_the_approver_list_cannot_decide(monkeypatch) -> None:
    client = _client(monkeypatch, _settings(), user={"id": str(uuid4()), "email": "someone@else.com"})
    response = client.post(
        f"/v1/advisor/issues/{uuid4()}/approve",
        json={"action_fingerprint": FP, "evidence_fingerprint": FP},
    )
    assert response.status_code == 403
    no_email = _client(monkeypatch, _settings(), user={"id": str(uuid4())})
    assert no_email.post(f"/v1/advisor/issues/{uuid4()}/reopen", json={}).status_code == 403


def test_analysis_needs_the_advisor_ai_switch(monkeypatch) -> None:
    client = _client(monkeypatch, _settings(advisor_ai_enabled=False))
    assert client.post(f"/v1/advisor/issues/{uuid4()}/analyze").status_code == 409


def test_malformed_requests_are_refused(monkeypatch) -> None:
    client = _client(monkeypatch, _settings())
    assert client.get("/v1/advisor/issues?bucket=everything").status_code == 400
    assert client.post("/v1/advisor/issues/not-a-uuid/approve",
                       json={"action_fingerprint": FP, "evidence_fingerprint": FP}).status_code == 400
    assert client.post(f"/v1/advisor/issues/{uuid4()}/approve", json={"action_fingerprint": "short"}).status_code == 422
    assert client.post(f"/v1/advisor/issues/{uuid4()}/link-pr", json={"pr_number": -1}).status_code == 422


def test_ledger_unavailable_is_reported_not_raised(monkeypatch) -> None:
    class Broken:
        async def list_issues(self, **kwargs):
            raise RuntimeError("relation does not exist")

    monkeypatch.setattr(main_module, "_advisor_issue_repository", lambda settings: Broken())
    body = _client(monkeypatch, _settings()).get("/v1/advisor/issues").json()
    assert body["available"] is False and body["issues"] == []


def test_report_build_survives_a_missing_ledger(monkeypatch) -> None:
    class Repository:
        async def collect_evidence(self, **kwargs):
            return {"generated_at": "2026-10-22T00:00:00+00:00"}

        async def get_ai_synthesis(self, **kwargs):
            return None

    class Broken:
        async def sync(self, **kwargs):
            raise RuntimeError("relation does not exist")

    monkeypatch.setattr(main_module, "_require_agent_advisor_repository", lambda: Repository())
    monkeypatch.setattr(main_module, "build_agent_advisor_report", lambda evidence: _report([WORKER]))
    monkeypatch.setattr(main_module, "_advisor_issue_repository", lambda settings: Broken())
    body = _client(monkeypatch, _settings()).get("/v1/advisor/report").json()
    assert body["issue_ledger"] == {"available": False, "synced": False, "error": "RuntimeError"}


# -- flows against PostgreSQL ---------------------------------------------------


def _store() -> PostgresAgentAdvisorIssueRepository:
    dsn = os.getenv("TEST_DATABASE_URL")
    if not dsn:
        pytest.skip("requires migrated isolated TEST_DATABASE_URL")
    store = PostgresAgentAdvisorIssueRepository(database_url=dsn)

    async def reset():
        conn = await store._connect(autocommit=True)
        try:
            await store._all(
                conn,
                "truncate public.agent_advisor_issue_events, public.agent_advisor_issue_analyses, "
                "public.agent_advisor_issue_actions, public.agent_advisor_issues",
            )
        finally:
            await conn.close()

    asyncio.run(reset())
    return store


def _seed(store, report, evidence) -> dict:
    asyncio.run(store.sync(report=report, evidence=evidence))
    return asyncio.run(store.list_issues())[0]


def _issue(client, issue_id):
    return client.get(f"/v1/advisor/issues/{issue_id}").json()["issue"]


def test_service_plan_approval_is_recorded_once_and_stale_decisions_are_refused(monkeypatch) -> None:
    store = _store()
    row = _seed(store, _report([WORKER]), UNHEALTHY)
    client = _client(monkeypatch, _settings())
    view = _issue(client, row["id"])
    assert view["status"] == "AWAITING_APPROVAL" and view["buttons"]["approve"]
    assert "no command is executed" in view["proposed_action"]["executes"]
    stale = client.post(f"/v1/advisor/issues/{row['id']}/approve", json={
        "action_fingerprint": view["proposed_action"]["action_fingerprint"], "evidence_fingerprint": FP})
    assert stale.status_code == 409 and stale.json()["detail"] == "stale_evidence"
    body = {"action_fingerprint": view["proposed_action"]["action_fingerprint"],
            "evidence_fingerprint": view["evidence_fingerprint"]}
    first = client.post(f"/v1/advisor/issues/{row['id']}/approve", json=body)
    second = client.post(f"/v1/advisor/issues/{row['id']}/approve", json=body)
    assert first.status_code == 200 and first.json()["created"] is True
    assert second.status_code == 200 and second.json()["created"] is False
    approved = first.json()["issue"]
    assert approved["status"] == "FIX_PENDING" and approved["open_action"]["merge_allowed"] is False
    assert not approved["buttons"]["approve"]
    history = client.get(f"/v1/advisor/issues/{row['id']}").json()
    assert [event["event_type"] for event in history["events"]].count("action_approved") == 1
    assert history["actions"][0]["decided_by_email"] == "operator@example.com"


def test_risk_guard_issue_has_nothing_to_approve(monkeypatch) -> None:
    store = _store()
    risk = _finding("entries_blocked_by_risk_guard", category="no_trades", scope=_agent_scope())
    row = _seed(store, _report([risk]), {})
    client = _client(monkeypatch, _settings())
    view = _issue(client, row["id"])
    assert view["status"] == "BLOCKED" and not view["buttons"]["approve"]
    response = client.post(f"/v1/advisor/issues/{row['id']}/approve", json={
        "action_fingerprint": view["proposed_action"]["action_fingerprint"],
        "evidence_fingerprint": view["evidence_fingerprint"]})
    assert response.status_code == 409 and response.json()["detail"] == "route_has_no_approvable_action"


def test_research_approval_goes_through_the_existing_validation_queue(monkeypatch) -> None:
    store = _store()
    sufficient = {"sufficient_for_profitability_analysis": True, "sufficient_for_no_trade_analysis": True}
    losing = _finding("profit_giveback", category="profitability", scope=_agent_scope(), tier="indicative")
    report = _report([losing], agents=[_agent_row(recommendations=[_rec()], evidence_status=sufficient)])
    report["recommendations"] = [_rec() | {"agent_id": AGENT}]
    row = _seed(store, report, {})
    queued: list[dict] = []

    async def fake_queue(*, recommendation, queue_enabled, candidate_repository, evolution_repository):
        queued.append(recommendation)
        return {"status": "queued", "validation_status": "queued", "evolution_run_id": "run-9", "candidate_id": "cand-9"}

    async def fake_report(*args, **kwargs):
        return report

    monkeypatch.setattr(main_module, "queue_recommendation_validation", fake_queue)
    monkeypatch.setattr(main_module, "_cached_advisor_report", fake_report)
    monkeypatch.setattr(main_module, "_require_agent_advisor_repository", lambda: object())
    monkeypatch.setattr(main_module, "_advisor_queue_repositories", lambda settings: (None, None))
    client = _client(monkeypatch, _settings())
    view = _issue(client, row["id"])
    assert view["route"] == "research_validation" and view["buttons"]["approve"]
    body = {"action_fingerprint": view["proposed_action"]["action_fingerprint"],
            "evidence_fingerprint": view["evidence_fingerprint"]}
    response = client.post(f"/v1/advisor/issues/{row['id']}/approve", json=body)
    assert response.status_code == 200, response.text
    assert len(queued) == 1 and queued[0]["id"] == _rec()["id"]
    action = response.json()["issue"]["open_action"]
    assert action["evolution_run_id"] == "run-9" and response.json()["issue"]["status"] == "FIX_PENDING"
    # a second approval never queues again
    client.post(f"/v1/advisor/issues/{row['id']}/approve", json=body)
    assert len(queued) == 1


def test_queue_refusal_fails_the_action_and_reopens_the_choice(monkeypatch) -> None:
    store = _store()
    sufficient = {"sufficient_for_profitability_analysis": True, "sufficient_for_no_trade_analysis": True}
    losing = _finding("profit_giveback", category="profitability", scope=_agent_scope(), tier="indicative")
    report = _report([losing], agents=[_agent_row(recommendations=[_rec()], evidence_status=sufficient)])
    report["recommendations"] = [_rec() | {"agent_id": AGENT}]
    row = _seed(store, report, {})

    async def blocked_queue(**kwargs):
        raise main_module.AdvisorQueueBlocked("research_runner_backlog")

    async def fake_report(*args, **kwargs):
        return report

    monkeypatch.setattr(main_module, "queue_recommendation_validation", blocked_queue)
    monkeypatch.setattr(main_module, "_cached_advisor_report", fake_report)
    monkeypatch.setattr(main_module, "_require_agent_advisor_repository", lambda: object())
    monkeypatch.setattr(main_module, "_advisor_queue_repositories", lambda settings: (None, None))
    client = _client(monkeypatch, _settings())
    view = _issue(client, row["id"])
    response = client.post(f"/v1/advisor/issues/{row['id']}/approve", json={
        "action_fingerprint": view["proposed_action"]["action_fingerprint"],
        "evidence_fingerprint": view["evidence_fingerprint"]})
    assert response.status_code == 409 and "research_runner_backlog" in response.json()["detail"]
    after = _issue(client, row["id"])
    assert after["status"] == "OPEN" and after["open_action"] is None


def test_code_fix_links_a_pull_request_and_never_merges(monkeypatch) -> None:
    store = _store()
    defect = _finding("halt_reason_constraint_mismatch", severity="critical", scope={"type": "system", "component": "schema"})
    row = _seed(store, _report([defect]), {})
    client = _client(monkeypatch, _settings(capability_repair_github_token=""))
    view = _issue(client, row["id"])
    assert view["route"] == "code_change"
    assert view["proposed_action"]["code_repair"]["auto_repair_allowed"] is False
    prompt = client.get(f"/v1/advisor/issues/{row['id']}/prompt").json()
    assert "halt_reason_constraint_mismatch" in prompt["prompt"] and len(prompt["prompt_sha256"]) == 64
    assert client.post(f"/v1/advisor/issues/{row['id']}/link-pr", json={"pr_number": 12}).status_code == 409
    approved = client.post(f"/v1/advisor/issues/{row['id']}/approve", json={
        "action_fingerprint": view["proposed_action"]["action_fingerprint"],
        "evidence_fingerprint": view["evidence_fingerprint"]}).json()["issue"]
    assert approved["open_action"]["prompt_sha256"] == prompt["prompt_sha256"]
    assert approved["buttons"]["link_pull_request"]
    linked = client.post(f"/v1/advisor/issues/{row['id']}/link-pr", json={"pr_number": 12})
    assert linked.status_code == 200
    issue = linked.json()["issue"]
    assert issue["status"] == "FIX_IN_PROGRESS"
    assert issue["open_action"]["pr_url"].endswith("/pull/12")
    assert issue["open_action"]["pr_state"] == "unverified" and issue["open_action"]["merge_allowed"] is False
    assert client.post(f"/v1/advisor/issues/{row['id']}/link-pr", json={"pr_number": 13}).status_code == 409


def test_pull_request_follow_up_needs_merge_and_deploy_before_verifying() -> None:
    from app.services.agent_advisor_issue_sync import refresh_pull_request

    store = _store()
    defect = _finding("halt_reason_constraint_mismatch", severity="critical", scope={"type": "system", "component": "schema"})
    row = _seed(store, _report([defect]), {})
    from app.services.agent_advisor_issues import action_for_issue

    action, _ = asyncio.run(store.approve_action(
        issue_id=str(row["id"]), evidence_fingerprint=row["evidence_fingerprint"], action=action_for_issue(row),
        prompt_sha256=None, operator_id=OPERATOR["id"], operator_email=None))
    action = asyncio.run(store.update_action(action_id=action["id"], actor="t", fields={"pr_number": 5},
                                             event_type="pr_linked"))

    class GitHub:
        def __init__(self, merged, contains):
            self.merged, self.contained = merged, contains

        async def get_pull(self, *, number):
            return {"state": "closed" if self.merged else "open", "html_url": "u",
                    "merged_at": "2026-10-22T10:00:00Z" if self.merged else None,
                    "merge_commit_sha": "m" * 40 if self.merged else None}

        async def contains(self, *, commit, release):
            return self.contained

    state = asyncio.run(refresh_pull_request(issue_repository=store, action=action, github=GitHub(False, False),
                                             release_sha="r" * 40, actor="t"))
    assert state == "open"
    state = asyncio.run(refresh_pull_request(issue_repository=store, action=action, github=GitHub(True, False),
                                             release_sha="r" * 40, actor="t"))
    assert state == "merged"
    issue = asyncio.run(store.get_issue(issue_id=str(row["id"])))
    assert issue["status"] == "FIX_IN_PROGRESS"
    action = asyncio.run(store.open_actions(issue_ids=[str(row["id"])]))[str(row["id"])]
    state = asyncio.run(refresh_pull_request(issue_repository=store, action=action, github=GitHub(True, True),
                                             release_sha="r" * 40, actor="t"))
    assert state == "deployed"
    issue = asyncio.run(store.get_issue(issue_id=str(row["id"])))
    # Deployed is not resolved: the issue waits for new observations.
    assert issue["status"] == "VERIFYING" and issue["resolved_at"] is None


def test_ai_analysis_is_cached_per_evidence_and_failures_restore_the_status(monkeypatch) -> None:
    store = _store()
    row = _seed(store, _report([WORKER]), UNHEALTHY)
    calls: list[str] = []

    class Providers:
        def __init__(self, fail=False):
            self.fail = fail

        async def call(self, *, role, system, prompt):
            calls.append(role)
            if self.fail:
                raise main_module.ProviderCallError("provider down")
            return SimpleNamespace(
                text=json.dumps({"summary": "Colony worker failed.",
                                 "cause": {"statement": "unit failed", "certainty": "verified",
                                           "facts": ["evidence.status"]}}),
                finish_reason="end_turn", provider="anthropic", model="claude-opus-5-5",
                input_tokens=100, output_tokens=50, cached_tokens=0, estimated_cost_usd=0.001,
            )

    class AdvisorRepo:
        async def record_ai_usage(self, **kwargs):
            calls.append("usage")

    monkeypatch.setattr(main_module, "_require_agent_advisor_repository", lambda: AdvisorRepo())
    monkeypatch.setattr(main_module, "_advisor_ai_client", lambda settings: Providers(fail=True))
    client = _client(monkeypatch, _settings())
    failed = client.post(f"/v1/advisor/issues/{row['id']}/analyze")
    assert failed.status_code == 502
    assert _issue(client, row["id"])["status"] == "AWAITING_APPROVAL"

    monkeypatch.setattr(main_module, "_advisor_ai_client", lambda settings: Providers())
    first = client.post(f"/v1/advisor/issues/{row['id']}/analyze").json()
    assert first["cached"] is False and first["analysis"]["analysis"]["cause"]["certainty"] == "verified"
    second = client.post(f"/v1/advisor/issues/{row['id']}/analyze").json()
    assert second["cached"] is True
    assert calls == ["advisor_issue", "advisor_issue", "usage"]
    view = _issue(client, row["id"])
    assert view["analysis"]["current"]["id"] == first["analysis"]["id"]
    prompt = client.get(f"/v1/advisor/issues/{row['id']}/prompt").json()
    assert prompt["includes_current_ai_analysis"] is True and "Stored AI analysis" in prompt["prompt"]


def test_daily_ai_cap_per_issue(monkeypatch) -> None:
    store = _store()
    row = _seed(store, _report([WORKER]), UNHEALTHY)

    class Invalid:
        async def call(self, **kwargs):
            return SimpleNamespace(text="no json", finish_reason="end_turn", provider="anthropic", model="m",
                                   input_tokens=1, output_tokens=1, cached_tokens=0, estimated_cost_usd=0)

    class AdvisorRepo:
        async def record_ai_usage(self, **kwargs):
            return None

    monkeypatch.setattr(main_module, "_require_agent_advisor_repository", lambda: AdvisorRepo())
    monkeypatch.setattr(main_module, "_advisor_ai_client", lambda settings: Invalid())
    client = _client(monkeypatch, _settings(advisor_issue_ai_max_calls_per_issue_per_day=2))
    assert client.post(f"/v1/advisor/issues/{row['id']}/analyze").status_code == 502
    assert client.post(f"/v1/advisor/issues/{row['id']}/analyze").status_code == 502
    assert client.post(f"/v1/advisor/issues/{row['id']}/analyze").status_code == 429
    assert _issue(client, row["id"])["analysis"]["current"] is None
