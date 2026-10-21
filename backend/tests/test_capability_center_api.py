"""Capability Center endpoints and research-worker repair steps with fakes
(no database, no AI provider, no GitHub)."""

import asyncio
import json
from decimal import Decimal
from types import SimpleNamespace
from uuid import uuid4

from capability_fixtures import OWNER, registry_mapping_row
from fastapi.testclient import TestClient

import app.main as main_module
from app.dependencies.auth import require_authenticated_user
from app.main import app
from app.services import capability_repair_worker as worker
from app.services.capability_analysis import validate_analysis
from app.services.capability_repair_github import CapabilityRepairGithubError


ANSWER = json.dumps(
    {
        "sammanfattning": "Rätta verifieringen i Feature Builder.",
        "sakerhet": "probable",
        "stod": ["builder_reason"],
        "plan": {"steg": ["a"], "filer": ["backend/app/services/research_feature_builder.py"]},
        "lamplig_for_automatisk_reparation": True,
        "risk": "low",
        "omfattning": "small",
    }
)


def _settings(**overrides):
    values = dict(
        research_learning_enabled=True,
        database_url="postgresql://test",
        database_backend="postgres",
        research_max_reextraction_attempts=3,
        capability_diagnosis_ai_enabled=True,
        capability_diagnosis_max_calls_per_issue_per_day=3,
        capability_auto_diagnosis_enabled=False,
        capability_auto_diagnosis_daily_limit=5,
        capability_auto_diagnosis_owner_user_id="",
        capability_repair_agent_enabled=True,
        capability_repair_github_token="test-token",
        capability_repair_github_repo="andre84o/tradingcenter",
        capability_repair_workflow="capability-repair-agent.yml",
        capability_repair_budget_usd=5.0,
        capability_repair_poll_seconds=300,
    )
    values.update(overrides)
    return SimpleNamespace(**values)


class FakeResearch:
    def __init__(self, rows):
        self.rows = rows

    async def list_capability_dashboard_rows(self, *, owner_user_id, limit=100):
        return [dict(row) for row in self.rows]


class FakeStore:
    def __init__(self):
        self.analyses = []
        self.jobs = []
        self.events = []
        self.rejected = set()

    async def latest_analyses(self, *, evidence_fingerprints, prompt_version):
        out = {}
        for row in self.analyses:
            if row["evidence_fingerprint"] in evidence_fingerprints and row["status"] == "valid":
                out[row["evidence_fingerprint"]] = row
        return out

    async def latest_jobs(self, *, issue_ids):
        return {job["issue_id"]: job for job in self.jobs if job["issue_id"] in issue_ids}

    async def count_recent_analyses(self, *, issue_id=None, trigger=None, hours=24):
        return sum(
            1
            for row in self.analyses
            if (issue_id is None or row["issue_id"] == issue_id)
            and (trigger is None or row["trigger"] == trigger)
        )

    async def save_analysis(self, *, issue, analysis, trigger, **kwargs):
        valid = analysis.get("status") == "valid"
        row = {
            "id": uuid4(),
            "issue_id": issue["id"],
            "evidence_fingerprint": issue["evidence_fingerprint"],
            "status": "valid" if valid else "invalid",
            "trigger": trigger,
            "summary": analysis.get("summary"),
            "root_cause": analysis.get("root_cause"),
            "root_cause_certainty": analysis.get("root_cause_certainty"),
            "plan": analysis.get("plan") or {},
            "plan_fingerprint": analysis.get("plan_fingerprint"),
            "plan_decision": None,
            "assessment": {
                key: analysis.get(key)
                for key in ("supported_facts", "ai_suitable_for_auto_repair", "risk", "scope", "needs_more_info")
            },
            "provider": "deepseek",
            "model": "deepseek-flash",
            "estimated_cost_usd": Decimal("0.0003"),
        }
        self.analyses.append(row)
        return row

    async def get_analysis(self, *, analysis_id):
        return next((row for row in self.analyses if str(row["id"]) == str(analysis_id)), None)

    async def open_job(self, *, issue_id):
        return next(
            (job for job in self.jobs if job["issue_id"] == issue_id and job["status"] not in {"failed", "cancelled", "verified"}),
            None,
        )

    async def create_job(self, *, job):
        existing = await self.open_job(issue_id=job["issue_id"])
        if existing:
            return existing, False
        row = {**job, "id": uuid4(), "status": "approved", "attempt_count": 0, "max_attempts": 1}
        self.jobs.append(row)
        return row, True

    async def jobs_for_issue(self, *, issue_id):
        return [job for job in self.jobs if job["issue_id"] == issue_id]

    async def events_for_issue(self, *, issue_id):
        return []

    async def reject_plan(self, *, analysis_id, issue_id, evidence_fingerprint, operator_id, reason):
        row = await self.get_analysis(analysis_id=analysis_id)
        if row is None or row.get("plan_decision"):
            return None
        row["plan_decision"] = "rejected"
        return row

    async def claim_due_job(self, *, worker_id, lease_seconds=120):
        due = next((job for job in self.jobs if job["status"] in {"approved", "dispatched", "running", "pr_created", "merged", "deployed"}), None)
        if due:
            due["worker_id"] = worker_id
        return due

    async def update_job(self, *, job_id, worker_id, updates, next_check_seconds, event_type=None, payload=None):
        job = next(job for job in self.jobs if job["id"] == job_id)
        job.update(updates)
        if event_type:
            self.events.append(event_type)
        return job


class FakeProvider:
    def __init__(self, text=ANSWER):
        self.text = text
        self.calls = 0

    async def call(self, **kwargs):
        self.calls += 1
        return SimpleNamespace(
            text=self.text, provider="deepseek", model="deepseek-flash",
            input_tokens=100, output_tokens=50, cached_tokens=0,
            estimated_cost_usd=Decimal("0.0003"),
        )


def _client(monkeypatch, *, rows=None, settings=None, provider=None):
    store = FakeStore()
    provider = provider or FakeProvider()
    research = FakeResearch(rows if rows is not None else [registry_mapping_row()])

    async def user():
        return {"id": OWNER}

    async def no_usage(*args, **kwargs):
        return None

    app.dependency_overrides[require_authenticated_user] = user
    monkeypatch.setattr(main_module, "get_settings", lambda: settings or _settings())
    monkeypatch.setattr(main_module, "PostgresResearchRepository", lambda **kwargs: research)
    monkeypatch.setattr(main_module, "_capability_repair_repository", lambda settings: store)
    monkeypatch.setattr(main_module, "_research_explain_ai_client", lambda settings: provider)
    monkeypatch.setattr(main_module, "_record_research_ai_usage", no_usage)
    return TestClient(app), store, provider


def _issue_id(client):
    return client.get("/v1/research/capability-notices").json()["notices"][0]["id"]


def test_notices_list_issues_with_cases_and_repair_flags(monkeypatch) -> None:
    client, _, _ = _client(monkeypatch)
    try:
        body = client.get("/v1/research/capability-notices").json()
        issue = body["notices"][0]
        assert issue["problem"]["class"] == "registry_mapping"
        assert issue["cases"][0]["candidate_id"]
        assert body["repair"]["agent_enabled"] is True
        assert body["summary"]["overview"]["needs_you"] == 1
        detail = client.get(f"/v1/research/capability-notices/{issue['id']}").json()
        assert detail["issue"]["id"] == issue["id"]
        assert client.get("/v1/research/capability-notices/issue:zz").status_code == 400
        assert client.get("/v1/research/capability-notices/issue:0123456789abcdef").status_code == 404
    finally:
        app.dependency_overrides.clear()


def test_prompt_endpoint_is_deterministic_without_ai(monkeypatch) -> None:
    client, _, provider = _client(monkeypatch)
    try:
        issue_id = _issue_id(client)
        first = client.get(f"/v1/research/capability-notices/{issue_id}/prompt").json()
        second = client.get(f"/v1/research/capability-notices/{issue_id}/prompt").json()
        assert first["prompt"] == second["prompt"]
        assert "support_target_reached" in first["prompt"]
        assert provider.calls == 0
    finally:
        app.dependency_overrides.clear()


def test_analysis_is_called_once_and_then_reused(monkeypatch) -> None:
    client, store, provider = _client(monkeypatch)
    try:
        issue_id = _issue_id(client)
        first = client.post(f"/v1/research/capability-notices/{issue_id}/analyze").json()
        second = client.post(f"/v1/research/capability-notices/{issue_id}/analyze").json()
        assert first["cached"] is False and second["cached"] is True
        assert provider.calls == 1
        assert first["analysis"]["summary"].startswith("Rätta")
    finally:
        app.dependency_overrides.clear()


def test_invalid_ai_answer_is_not_used_and_counts_toward_the_cap(monkeypatch) -> None:
    client, store, provider = _client(monkeypatch, provider=FakeProvider("garbage"))
    try:
        issue_id = _issue_id(client)
        for _ in range(3):
            assert client.post(f"/v1/research/capability-notices/{issue_id}/analyze").status_code == 502
        assert client.post(f"/v1/research/capability-notices/{issue_id}/analyze").status_code == 429
        assert provider.calls == 3
    finally:
        app.dependency_overrides.clear()


def test_analysis_disabled_returns_409(monkeypatch) -> None:
    client, _, provider = _client(monkeypatch, settings=_settings(capability_diagnosis_ai_enabled=False))
    try:
        issue_id = _issue_id(client)
        assert client.post(f"/v1/research/capability-notices/{issue_id}/analyze").status_code == 409
        assert provider.calls == 0
    finally:
        app.dependency_overrides.clear()


def _analyzed(client):
    issue_id = _issue_id(client)
    analysis = client.post(f"/v1/research/capability-notices/{issue_id}/analyze").json()["analysis"]
    issue = client.get(f"/v1/research/capability-notices/{issue_id}").json()["issue"]
    return issue, analysis


def test_approval_creates_one_job_and_double_click_returns_it(monkeypatch) -> None:
    client, store, _ = _client(monkeypatch)
    try:
        issue, analysis = _analyzed(client)
        assert issue["workflow"]["status"] == "repair_offered"
        body = {
            "analysis_id": analysis["id"],
            "plan_fingerprint": analysis["plan_fingerprint"],
            "evidence_fingerprint": issue["evidence_fingerprint"],
        }
        first = client.post(f"/v1/research/capability-notices/{issue['id']}/repair", json=body).json()
        second = client.post(f"/v1/research/capability-notices/{issue['id']}/repair", json=body).json()
        assert first["created"] is True and second["created"] is False
        assert first["repair"]["id"] == second["repair"]["id"]
        assert len(store.jobs) == 1
        assert store.jobs[0]["approved_by"] == OWNER
        now = client.get(f"/v1/research/capability-notices/{issue['id']}").json()["issue"]
        assert now["workflow"]["status"] == "repair_approved"
    finally:
        app.dependency_overrides.clear()


def test_stale_plan_or_evidence_is_refused(monkeypatch) -> None:
    client, store, _ = _client(monkeypatch)
    try:
        issue, analysis = _analyzed(client)
        for body, code in (
            ({"plan_fingerprint": "0" * 64}, "stale_plan"),
            ({"evidence_fingerprint": "old"}, "stale_evidence"),
        ):
            payload = {
                "analysis_id": analysis["id"],
                "plan_fingerprint": analysis["plan_fingerprint"],
                "evidence_fingerprint": issue["evidence_fingerprint"],
                **body,
            }
            response = client.post(f"/v1/research/capability-notices/{issue['id']}/repair", json=payload)
            assert response.status_code == 409 and response.json()["detail"] == code
        assert store.jobs == []
    finally:
        app.dependency_overrides.clear()


def test_approval_without_configured_agent_is_refused(monkeypatch) -> None:
    client, store, _ = _client(monkeypatch, settings=_settings(capability_repair_github_token=""))
    try:
        issue, analysis = _analyzed(client)
        response = client.post(
            f"/v1/research/capability-notices/{issue['id']}/repair",
            json={
                "analysis_id": analysis["id"],
                "plan_fingerprint": analysis["plan_fingerprint"],
                "evidence_fingerprint": issue["evidence_fingerprint"],
            },
        )
        assert response.status_code == 409
        assert store.jobs == []
    finally:
        app.dependency_overrides.clear()


def test_plan_rejection_falls_back_to_prompt(monkeypatch) -> None:
    client, store, _ = _client(monkeypatch)
    try:
        issue, analysis = _analyzed(client)
        url = f"/v1/research/capability-notices/{issue['id']}/reject-plan"
        assert client.post(url, json={"analysis_id": analysis["id"], "reason": "nej"}).status_code == 200
        assert client.post(url, json={"analysis_id": analysis["id"]}).status_code == 409
        after = client.get(f"/v1/research/capability-notices/{issue['id']}").json()["issue"]
        assert after["assessment"]["recommendation"] == "prompt"
        assert after["workflow"]["status"] != "repair_offered"
    finally:
        app.dependency_overrides.clear()


# --- research worker -------------------------------------------------------


class FakeGithub:
    def __init__(self, fail=False):
        self.fail = fail
        self.dispatched = []

    async def dispatch(self, **kwargs):
        if self.fail:
            raise CapabilityRepairGithubError("GitHub POST failed: HTTP 403")
        self.dispatched.append(kwargs)

    async def find_run(self, *, job_id):
        return {"id": 1, "status": "in_progress", "html_url": "run"}

    async def find_pull(self, *, branch):
        return None

    async def contains(self, *, commit, release):
        return False


def _worker_setup(*, rows=None):
    from app.services.capability_dashboard import build_capability_dashboard_notices

    rows = rows or [registry_mapping_row()]
    issue = build_capability_dashboard_notices(rows)[0]
    store = FakeStore()
    analysis = validate_analysis(ANSWER, issue=issue)
    asyncio.run(
        store.save_analysis(issue=issue, analysis=analysis, trigger="operator")
    )
    stored = store.analyses[0]
    store.jobs.append(
        {
            "id": uuid4(),
            "issue_id": issue["id"],
            "evidence_fingerprint": issue["evidence_fingerprint"],
            "analysis_id": stored["id"],
            "plan_fingerprint": stored["plan_fingerprint"],
            "approved_by": OWNER,
            "status": "approved",
            "attempt_count": 0,
            "max_attempts": 1,
            "budget_usd": Decimal("5"),
            "scope": {"allowed_paths": [], "forbidden_paths": [], "max_changed_files": 6},
        }
    )
    return FakeResearch(rows), store


def test_worker_does_nothing_when_disabled() -> None:
    research, store = _worker_setup()
    handled = asyncio.run(
        worker.process_capability_repair(
            research_repository=research,
            settings=_settings(capability_repair_agent_enabled=False),
            worker_id="w",
            store=store,
            github=FakeGithub(),
        )
    )
    assert handled == 0 and store.jobs[0]["status"] == "approved"


def test_worker_dispatches_once_with_the_bound_brief() -> None:
    research, store = _worker_setup()
    github = FakeGithub()
    asyncio.run(
        worker.process_capability_repair(
            research_repository=research, settings=_settings(), worker_id="w", store=store, github=github
        )
    )
    assert store.jobs[0]["status"] == "dispatched"
    assert store.jobs[0]["branch"].startswith("capability-repair/")
    assert github.dispatched[0]["plan_fingerprint"] == store.jobs[0]["plan_fingerprint"]
    assert "Gränser" in github.dispatched[0]["brief"]
    assert "test-token" not in github.dispatched[0]["brief"]
    # The next round follows the run instead of dispatching again.
    asyncio.run(
        worker.process_capability_repair(
            research_repository=research, settings=_settings(), worker_id="w", store=store, github=github
        )
    )
    assert len(github.dispatched) == 1
    assert store.jobs[0]["status"] == "running"


def test_failed_dispatch_stops_after_max_attempts() -> None:
    research, store = _worker_setup()
    asyncio.run(
        worker.process_capability_repair(
            research_repository=research, settings=_settings(), worker_id="w", store=store, github=FakeGithub(fail=True)
        )
    )
    assert store.jobs[0]["status"] == "failed"
    assert store.jobs[0]["status_reason"] == "dispatch_failed"
    assert store.events == ["dispatch_blocked"]


def test_changed_evidence_cancels_before_dispatch() -> None:
    research, store = _worker_setup()
    research.rows = [registry_mapping_row(missing_requirements=[])]
    github = FakeGithub()
    asyncio.run(
        worker.process_capability_repair(
            research_repository=research, settings=_settings(), worker_id="w", store=store, github=github
        )
    )
    assert store.jobs[0]["status"] == "cancelled"
    assert github.dispatched == []


def test_auto_diagnosis_is_off_by_default_and_capped() -> None:
    research, store = _worker_setup()
    store.analyses.clear()
    provider = FakeProvider()
    assert asyncio.run(
        worker.process_capability_auto_diagnosis(
            research_repository=research, settings=_settings(), owner_user_id=OWNER,
            providers=provider, store=store,
        )
    ) == 0
    enabled = _settings(capability_auto_diagnosis_enabled=True, capability_auto_diagnosis_daily_limit=1)

    async def no_usage(*args, **kwargs):
        return None

    import app.services.research_explain as explain

    original = explain._record_usage
    explain._record_usage = no_usage
    try:
        first = asyncio.run(
            worker.process_capability_auto_diagnosis(
                research_repository=research, settings=enabled, owner_user_id=OWNER,
                providers=provider, store=store,
            )
        )
        second = asyncio.run(
            worker.process_capability_auto_diagnosis(
                research_repository=research, settings=enabled, owner_user_id=OWNER,
                providers=provider, store=store,
            )
        )
    finally:
        explain._record_usage = original
    assert (first, second) == (1, 0)
    assert provider.calls == 1
