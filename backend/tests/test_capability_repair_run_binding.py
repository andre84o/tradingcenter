"""One authorized workflow run per dispatch (repair policy v3, migration 096).

A valid HMAC signature proves what was approved, not that the approval is
still active. These tests show that an old, revoked, finished or replayed
approval can never start or publish a repair, that a second or concurrent
run loses, and that a re-run only works with the operator's single-use
grant. GitHub's OIDC identity is checked with locally minted tokens; the
PostgreSQL part needs TEST_DATABASE_URL.
"""

import asyncio
import os
from datetime import datetime, timedelta, timezone
from uuid import uuid4

import jwt
import pytest
from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric import rsa
from fastapi.testclient import TestClient

import app.main as main_module
from app.main import app
from app.services import capability_repair_oidc as oidc
from app.services.capability_repair import (
    RUN_AUTHORIZE_WINDOW_SECONDS,
    advance_repair_job,
    decide_run_authorization,
)

NOW = datetime(2026, 10, 21, 20, 0, tzinfo=timezone.utc)
HASH = "a" * 64
REPO = "andre84o/tradingcenter"
WORKFLOW = "capability-repair-agent.yml"
AUDIENCE = "tradingcenter-capability-repair"


def _job(**extra):
    job = {
        "id": "j",
        "status": "dispatched",
        "dispatch_manifest_sha256": HASH,
        "dispatched_at": NOW - timedelta(minutes=2),
        "workflow_run_id": None,
        "authorized_run_attempt": None,
        "restart_allowed": False,
        "attempt_count": 1,
        "max_attempts": 1,
    }
    job.update(extra)
    return job


def _decide(job, *, run_id=100, attempt=1, manifest=HASH, phase="start", now=NOW):
    return decide_run_authorization(
        job, run_id=run_id, run_attempt=attempt, manifest_sha256=manifest, phase=phase, now=now
    )


# --- the decision ---------------------------------------------------------------


def test_the_first_run_of_the_current_dispatch_is_bound() -> None:
    allowed, reason, updates = _decide(_job())
    assert (allowed, reason) == (True, "run_authorized")
    assert updates == {"status": "running", "workflow_run_id": 100, "authorized_run_attempt": 1}
    # Also when the dispatch call was still being recorded (status approved).
    assert _decide(_job(status="approved"))[0] is True


def test_a_second_or_concurrent_run_is_refused() -> None:
    bound = _job(status="running", workflow_run_id=100, authorized_run_attempt=1)
    assert _decide(bound, run_id=101) == (False, "job_bound_to_another_run", {})
    # The bound attempt asking again (a retried authorize job) is fine.
    assert _decide(bound)[0:2] == (True, "run_authorized")


@pytest.mark.parametrize(
    "job, kwargs, reason",
    [
        (_job(), {"manifest": "b" * 64}, "manifest_not_current_dispatch"),  # earlier dispatch / replay
        (_job(dispatch_manifest_sha256=None), {}, "manifest_not_current_dispatch"),  # never dispatched
        (_job(status="cancelled"), {}, "job_cancelled"),  # revoked or stale
        (_job(status="failed"), {}, "job_failed"),
        (_job(status="pr_created"), {}, "job_pr_created"),  # finished its run
        (_job(status="verified"), {}, "job_verified"),
        (_job(dispatched_at=NOW - timedelta(seconds=RUN_AUTHORIZE_WINDOW_SECONDS + 1)), {}, "dispatch_expired"),
        (_job(dispatched_at=None), {}, "not_dispatched"),
        (None, {}, "job_not_found"),
        (_job(), {"run_id": 0}, "run_id_invalid"),
        (_job(), {"attempt": 0}, "run_attempt_invalid"),
        (_job(), {"phase": "merge"}, "phase_invalid"),
    ],
)
def test_old_revoked_finished_or_forged_runs_are_refused(job, kwargs, reason) -> None:
    allowed, got, updates = _decide(job, **kwargs)
    assert (allowed, got, updates) == (False, reason, {})


def test_a_rerun_needs_the_operators_single_use_grant() -> None:
    bound = _job(status="running", workflow_run_id=100, authorized_run_attempt=1)
    assert _decide(bound, attempt=2)[0:2] == (False, "restart_not_allowed")
    granted = {**bound, "restart_allowed": True, "restart_allowed_at": NOW - timedelta(minutes=1), "max_attempts": 2}
    allowed, reason, updates = _decide(granted, attempt=2)
    assert (allowed, reason) == (True, "restart_authorized")
    assert updates == {"authorized_run_attempt": 2, "restart_allowed": False, "attempt_count": 2}
    used = {**granted, **updates}
    assert _decide(used, attempt=3)[0:2] == (False, "restart_not_allowed")
    assert _decide(used, attempt=1)[0:2] == (False, "run_attempt_superseded")
    exhausted = {**granted, "attempt_count": 3, "max_attempts": 3}
    assert _decide(exhausted, attempt=2)[0:2] == (False, "attempts_exhausted")
    # The grant is time-limited: an old grant does not admit a late re-run.
    stale = {**granted, "restart_allowed_at": NOW - timedelta(seconds=RUN_AUTHORIZE_WINDOW_SECONDS + 1)}
    assert _decide(stale, attempt=2)[0:2] == (False, "restart_grant_expired")
    assert _decide({**granted, "restart_allowed_at": None}, attempt=2)[0:2] == (False, "restart_grant_expired")


def test_a_failed_run_waits_for_the_granted_rerun_then_fails() -> None:
    failed_run = {"id": 100, "status": "completed", "conclusion": "failure", "html_url": "u"}
    bound = _job(status="running", workflow_run_id=100, authorized_run_attempt=1)
    updates, event, _ = advance_repair_job(bound, run=failed_run, pull=None, deployed=None, release_sha=None, issue=None, now=NOW)
    assert updates["status"] == "failed" and event == "run_failed"
    granted = {**bound, "restart_allowed": True, "restart_allowed_at": NOW - timedelta(minutes=5)}
    updates, event, _ = advance_repair_job(granted, run=failed_run, pull=None, deployed=None, release_sha=None, issue=None, now=NOW)
    assert "status" not in updates and event is None
    late = NOW + timedelta(seconds=RUN_AUTHORIZE_WINDOW_SECONDS)
    updates, event, _ = advance_repair_job(granted, run=failed_run, pull=None, deployed=None, release_sha=None, issue=None, now=late)
    assert updates["status"] == "failed" and updates["restart_allowed"] is False and event == "run_failed"


def test_publish_only_for_the_bound_running_run() -> None:
    bound = _job(status="running", workflow_run_id=100, authorized_run_attempt=1)
    assert _decide(bound, phase="publish")[0:2] == (True, "publish_authorized")
    assert _decide(bound, phase="publish", run_id=101)[0:2] == (False, "run_not_bound_to_job")
    assert _decide(bound, phase="publish", attempt=2)[0:2] == (False, "run_not_bound_to_job")
    revoked = {**bound, "status": "cancelled"}
    assert _decide(revoked, phase="publish")[0:2] == (False, "job_cancelled")
    # A run that was never bound cannot publish.
    assert _decide(_job(), phase="publish")[0:2] == (False, "job_dispatched")


def test_a_dispatch_never_claimed_fails_and_a_stray_run_is_ignored() -> None:
    stray = {"id": 999, "status": "in_progress", "html_url": "u"}
    fresh = _job()
    assert advance_repair_job(fresh, run=stray, pull=None, deployed=None, release_sha=None, issue=None, now=NOW) == ({}, None, {})
    late = NOW + timedelta(seconds=RUN_AUTHORIZE_WINDOW_SECONDS + 601)
    updates, event, _ = advance_repair_job(fresh, run=None, pull=None, deployed=None, release_sha=None, issue=None, now=late)
    assert updates["status"] == "failed" and updates["status_reason"] == "run_never_authorized"
    assert event == "run_failed"


# --- GitHub OIDC identity ---------------------------------------------------------


@pytest.fixture(scope="module")
def keys():
    private = rsa.generate_private_key(public_exponent=65537, key_size=2048)
    return private, private.public_key()


def _claims(**overrides):
    now = int(datetime.now(timezone.utc).timestamp())
    claims = {
        "iss": oidc.GITHUB_OIDC_ISSUER,
        "aud": AUDIENCE,
        "sub": f"repo:{REPO}:environment:capability-repair",
        "repository": REPO,
        "ref": "refs/heads/main",
        "event_name": "workflow_dispatch",
        "environment": "capability-repair",
        "workflow_ref": f"{REPO}/.github/workflows/{WORKFLOW}@refs/heads/main",
        "run_id": "4242",
        "run_attempt": "1",
        "actor": "andre84o",
        "iat": now,
        "exp": now + 300,
    }
    claims.update(overrides)
    return {k: v for k, v in claims.items() if v is not None}


def _token(keys, **overrides):
    return jwt.encode(_claims(**overrides), keys[0], algorithm="RS256")


def _verify(keys, token):
    return oidc.verify_repair_run_token(
        token, repository=REPO, workflow=WORKFLOW, audience=AUDIENCE, signing_key=keys[1]
    )


def test_a_genuine_run_token_gives_the_run_identity(keys) -> None:
    identity = _verify(keys, _token(keys))
    assert (identity.run_id, identity.run_attempt) == (4242, 1)


@pytest.mark.parametrize(
    "overrides, code",
    [
        ({"aud": "someone-else"}, "token_invalid"),
        ({"iss": "https://evil.example"}, "token_invalid"),
        ({"exp": 1, "iat": 0}, "token_invalid"),
        ({"repository": "fork/tradingcenter"}, "claim_repository_mismatch"),
        ({"ref": "refs/heads/feature"}, "claim_ref_mismatch"),
        ({"event_name": "push"}, "claim_event_name_mismatch"),
        ({"environment": None}, "claim_environment_mismatch"),
        ({"workflow_ref": f"{REPO}/.github/workflows/other.yml@refs/heads/main"}, "claim_workflow_ref_mismatch"),
        ({"workflow_ref": f"{REPO}/.github/workflows/{WORKFLOW}@refs/heads/evil"}, "claim_workflow_ref_mismatch"),
        ({"run_id": "abc"}, "claim_run_invalid"),
        ({"run_attempt": "0"}, "claim_run_invalid"),
    ],
)
def test_other_workflows_branches_events_or_audiences_are_refused(keys, overrides, code) -> None:
    with pytest.raises(oidc.RepairIdentityError) as exc:
        _verify(keys, _token(keys, **overrides))
    assert exc.value.code == code


def test_forged_tokens_are_refused(keys) -> None:
    other = rsa.generate_private_key(public_exponent=65537, key_size=2048)
    forged = jwt.encode(_claims(), other, algorithm="RS256")
    public_pem = keys[1].public_bytes(
        serialization.Encoding.PEM, serialization.PublicFormat.SubjectPublicKeyInfo
    )
    for token in (forged, "", "not.a.jwt"):
        with pytest.raises(oidc.RepairIdentityError):
            _verify(keys, token)
    # Algorithm confusion: an HS256 token "signed" with the public key.
    with pytest.raises(Exception):
        confused = jwt.encode(_claims(), public_pem, algorithm="HS256")
        _verify(keys, confused)
    with pytest.raises(oidc.RepairIdentityError):
        oidc.verify_repair_run_token(_token(keys), repository=REPO, workflow=WORKFLOW, audience="", signing_key=keys[1])


# --- API endpoints -----------------------------------------------------------------


class _Store:
    """Just the run-binding part of the repository, over the pure decision."""

    def __init__(self, job):
        self.job = job
        self.events = []

    async def authorize_run(self, *, job_id, run_id, run_attempt, manifest_sha256, phase, actor):
        job = self.job if str(self.job["id"]) == str(job_id) else None
        allowed, reason, updates = decide_run_authorization(
            job, run_id=run_id, run_attempt=run_attempt, manifest_sha256=manifest_sha256, phase=phase
        )
        if job is not None:
            job.update(updates)
            self.events.append((phase, allowed, reason, actor))
        return allowed, reason


def _api(monkeypatch, keys, job, **settings_overrides):
    from app.config import Settings

    values = {
        "database_backend": "postgres",
        "database_url": "postgresql://test/test",
        "capability_repair_agent_enabled": True,
        "capability_repair_github_token": "t",
        "capability_repair_signing_key": "k",
        **settings_overrides,
    }
    settings = Settings(_env_file=None, **values)
    store = _Store(job)
    monkeypatch.setattr(main_module, "get_settings", lambda: settings)
    monkeypatch.setattr(main_module, "_capability_repair_repository", lambda s: store)
    real = oidc.verify_repair_run_token

    def verify(token, **kwargs):
        return real(token, signing_key=keys[1], **kwargs)

    monkeypatch.setattr(main_module, "verify_repair_run_token", verify)
    return TestClient(app), store


def _call(client, token, job_id, phase="start", manifest=HASH):
    return client.post(
        "/v1/capability-repair/authorize-run",
        headers={"Authorization": f"Bearer {token}"} if token else {},
        json={"job_id": str(job_id), "manifest_sha256": manifest, "phase": phase},
    )


def test_api_binds_one_run_and_refuses_replays(monkeypatch, keys) -> None:
    job_id = uuid4()
    job = _job(id=job_id, dispatched_at=datetime.now(timezone.utc))
    client, store = _api(monkeypatch, keys, job)
    assert _call(client, None, job_id).status_code == 401
    first = _call(client, _token(keys), job_id)
    assert first.status_code == 200 and first.json()["run_id"] == 4242
    assert job["status"] == "running" and job["workflow_run_id"] == 4242
    # A manual re-dispatch of the same signed manifest is another run.
    replay = _call(client, _token(keys, run_id="5000"), job_id)
    assert replay.status_code == 403 and replay.json()["detail"] == "job_bound_to_another_run"
    # An older manifest of this job never matches the current dispatch.
    old = _call(client, _token(keys, run_id="5001"), job_id, manifest="c" * 64)
    assert old.status_code == 403 and old.json()["detail"] == "manifest_not_current_dispatch"
    # GitHub "Re-run" of the bound run without a grant.
    rerun = _call(client, _token(keys, run_attempt="2"), job_id)
    assert rerun.status_code == 403 and rerun.json()["detail"] == "restart_not_allowed"
    assert _call(client, _token(keys), job_id, phase="publish").status_code == 200
    # Revoked between the agent and the pull request: no pull request.
    job["status"] = "cancelled"
    late = _call(client, _token(keys), job_id, phase="publish")
    assert late.status_code == 403 and late.json()["detail"] == "job_cancelled"
    assert [e[1] for e in store.events] == [True, False, False, False, True, False]
    assert all(e[3].startswith("github-run:") for e in store.events)


def test_api_refuses_when_the_agent_is_disabled(monkeypatch, keys) -> None:
    job_id = uuid4()
    client, _ = _api(monkeypatch, keys, _job(id=job_id), capability_repair_signing_key="")
    response = _call(client, _token(keys), job_id)
    assert response.status_code == 403 and response.json()["detail"] == "repair_agent_disabled"


def test_api_refuses_a_token_from_another_workflow(monkeypatch, keys) -> None:
    job_id = uuid4()
    job = _job(id=job_id, dispatched_at=datetime.now(timezone.utc))
    client, store = _api(monkeypatch, keys, job)
    token = _token(keys, workflow_ref=f"{REPO}/.github/workflows/backend-tests.yml@refs/heads/main")
    response = _call(client, token, job_id)
    assert response.status_code == 401 and response.json()["detail"] == "claim_workflow_ref_mismatch"
    assert job["workflow_run_id"] is None and store.events == []


# --- PostgreSQL ------------------------------------------------------------------

DATABASE_URL = os.getenv("TEST_DATABASE_URL")
needs_db = pytest.mark.skipif(not DATABASE_URL, reason="TEST_DATABASE_URL is not configured")


async def _db_job(store):
    from capability_fixtures import OWNER, issue_from, registry_mapping_row
    from tests.test_capability_repair_repository import _analysis, _job as build_job

    issue = issue_from(registry_mapping_row(normalized_feature_key=f"feature_{uuid4().hex[:8]}"))
    analysis = await _analysis(store, issue)
    job, _ = await store.create_job(job=build_job(issue, analysis))
    claimed = None
    import psycopg

    async with await psycopg.AsyncConnection.connect(DATABASE_URL) as conn:
        await conn.execute(
            "update public.research_capability_repair_jobs set worker_id = 'w', lease_until = now() + interval '2 minutes' where id = %s",
            (job["id"],),
        )
        await conn.commit()
    claimed = await store.record_dispatch(job_id=job["id"], worker_id="w", manifest_sha256=HASH)
    assert claimed is not None and claimed["dispatch_manifest_sha256"] == HASH
    await store.update_job(
        job_id=job["id"], worker_id="w", updates={"status": "dispatched", "attempt_count": 1},
        next_check_seconds=60, event_type="dispatched",
    )
    return issue, job, OWNER


@needs_db
def test_concurrent_runs_bind_exactly_one_and_every_decision_is_recorded() -> None:
    from app.services.capability_repair_repository import PostgresCapabilityRepairRepository

    async def run():
        store = PostgresCapabilityRepairRepository(database_url=DATABASE_URL)
        issue, job, _ = await _db_job(store)
        results = await asyncio.gather(*(
            store.authorize_run(job_id=job["id"], run_id=1000 + i, run_attempt=1,
                                manifest_sha256=HASH, phase="start", actor=f"github-run:{1000 + i}/1")
            for i in range(5)
        ))
        assert sum(allowed for allowed, _ in results) == 1
        events = [e["event_type"] for e in await store.events_for_issue(issue_id=issue["id"])]
        assert events.count("run_authorized") == 1 and events.count("run_refused") == 4

    asyncio.run(run())


@needs_db
def test_revocation_and_restart_grant_against_postgres() -> None:
    from app.services.capability_repair_repository import PostgresCapabilityRepairRepository

    async def run():
        store = PostgresCapabilityRepairRepository(database_url=DATABASE_URL)
        issue, job, owner = await _db_job(store)
        assert (await store.authorize_run(job_id=job["id"], run_id=7, run_attempt=1, manifest_sha256=HASH,
                                          phase="start", actor="github-run:7/1"))[0] is True
        # No grant, no re-run; the grant works once.
        assert (await store.authorize_run(job_id=job["id"], run_id=7, run_attempt=2, manifest_sha256=HASH,
                                          phase="start", actor="r"))[1] == "restart_not_allowed"
        granted = await store.allow_restart(issue_id=issue["id"], operator_id=owner)
        assert granted["restart_allowed"] is True and granted["max_attempts"] == 2
        assert (await store.authorize_run(job_id=job["id"], run_id=7, run_attempt=2, manifest_sha256=HASH,
                                          phase="start", actor="r"))[0] is True
        assert (await store.authorize_run(job_id=job["id"], run_id=7, run_attempt=3, manifest_sha256=HASH,
                                          phase="start", actor="r"))[1] == "restart_not_allowed"
        revoked = await store.revoke_job(issue_id=issue["id"], operator_id=owner, reason="test")
        assert revoked["status"] == "cancelled" and revoked["status_reason"] == "revoked_by_operator"
        for phase in ("start", "publish"):
            assert (await store.authorize_run(job_id=job["id"], run_id=7, run_attempt=2, manifest_sha256=HASH,
                                              phase=phase, actor="r"))[1] == "job_cancelled"
        assert await store.revoke_job(issue_id=issue["id"], operator_id=owner, reason="again") is None
        # The worker cannot write the revoked job with its old lease.
        assert await store.update_job(job_id=job["id"], worker_id="w", updates={"status": "running"},
                                      next_check_seconds=60) is None
        events = [e["event_type"] for e in await store.events_for_issue(issue_id=issue["id"])]
        assert events[:2] == ["approved", "dispatched"]
        assert {"run_authorized", "run_refused", "restart_allowed", "revoked"} <= set(events)

    asyncio.run(run())


@needs_db
def test_a_run_that_ended_without_a_pr_can_be_restarted_once_by_the_operator() -> None:
    from app.services.capability_repair_repository import PostgresCapabilityRepairRepository

    async def run():
        store = PostgresCapabilityRepairRepository(database_url=DATABASE_URL)
        issue, job, owner = await _db_job(store)
        assert (await store.authorize_run(job_id=job["id"], run_id=8, run_attempt=1, manifest_sha256=HASH,
                                          phase="start", actor="github-run:8/1"))[0] is True
        # The worker saw the run end without a pull request.
        import psycopg

        async with await psycopg.AsyncConnection.connect(DATABASE_URL) as conn:
            await conn.execute(
                "update public.research_capability_repair_jobs set worker_id = 'w', lease_until = now() + interval '2 minutes' where id = %s",
                (job["id"],),
            )
            await conn.commit()
        assert await store.update_job(
            job_id=job["id"], worker_id="w",
            updates={"status": "failed", "status_reason": "workflow_failure_without_pr"},
            next_check_seconds=60, event_type="run_failed",
        ) is not None
        granted = await store.allow_restart(issue_id=issue["id"], operator_id=owner)
        assert granted["status"] == "running" and granted["restart_allowed"] is True
        assert granted["restart_allowed_at"] is not None and granted["max_attempts"] == 2
        # Another run cannot use the grant; the re-run of the bound run can, once.
        assert (await store.authorize_run(job_id=job["id"], run_id=9, run_attempt=1, manifest_sha256=HASH,
                                          phase="start", actor="r"))[1] == "job_bound_to_another_run"
        assert (await store.authorize_run(job_id=job["id"], run_id=8, run_attempt=2, manifest_sha256=HASH,
                                          phase="start", actor="r")) == (True, "restart_authorized")
        assert (await store.authorize_run(job_id=job["id"], run_id=8, run_attempt=2, manifest_sha256=HASH,
                                          phase="publish", actor="r")) == (True, "publish_authorized")
        # A cancelled (revoked) job is never reopened by a grant.
        await store.revoke_job(issue_id=issue["id"], operator_id=owner, reason="test")
        assert await store.allow_restart(issue_id=issue["id"], operator_id=owner) is None

    asyncio.run(run())
