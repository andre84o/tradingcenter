"""Migration 094 and PostgresCapabilityRepairRepository against PostgreSQL."""

import asyncio
import json
import os
from uuid import uuid4

import pytest
from capability_fixtures import OWNER, issue_from, registry_mapping_row

from app.services.capability_analysis import ANALYSIS_PROMPT_VERSION, validate_analysis
from app.services.capability_repair import build_repair_job
from app.services.capability_repair_repository import PostgresCapabilityRepairRepository

DATABASE_URL = os.getenv("TEST_DATABASE_URL")

pytestmark = pytest.mark.skipif(
    not DATABASE_URL,
    reason="TEST_DATABASE_URL is not configured",
)

ANSWER = json.dumps(
    {
        "sammanfattning": "Rätta verifieringen.",
        "sakerhet": "probable",
        "stod": ["builder_reason"],
        "plan": {"steg": ["a"], "filer": ["backend/app/services/research_feature_builder.py"]},
        "lamplig_for_automatisk_reparation": True,
        "risk": "low",
        "omfattning": "small",
    }
)


def _issue():
    # A unique feature key per test keeps the issue ids apart.
    return issue_from(registry_mapping_row(normalized_feature_key=f"feature_{uuid4().hex[:8]}"))


async def _analysis(store, issue, *, status="valid"):
    analysis = validate_analysis(ANSWER if status == "valid" else "nope", issue=issue)
    return await store.save_analysis(
        issue=issue,
        analysis=analysis,
        prompt_version=ANALYSIS_PROMPT_VERSION,
        trigger="operator",
        requested_by=OWNER,
        provider="deepseek",
        model="deepseek-flash",
        input_tokens=100,
        output_tokens=50,
        estimated_cost_usd="0.0001",
    )


def _job(issue, analysis, base="a" * 40):
    return build_repair_job(
        issue=issue, analysis=analysis, operator_id=OWNER, base_commit=base, budget_usd=5
    )


def test_analysis_is_reused_per_evidence_and_invalid_is_not_served() -> None:
    async def run():
        store = PostgresCapabilityRepairRepository(database_url=DATABASE_URL)
        issue = _issue()
        invalid = await _analysis(store, issue, status="invalid")
        assert invalid["status"] == "invalid"
        assert await store.latest_analyses(
            evidence_fingerprints=[issue["evidence_fingerprint"]], prompt_version=ANALYSIS_PROMPT_VERSION
        ) == {}
        valid = await _analysis(store, issue)
        latest = await store.latest_analyses(
            evidence_fingerprints=[issue["evidence_fingerprint"]], prompt_version=ANALYSIS_PROMPT_VERSION
        )
        assert latest[issue["evidence_fingerprint"]]["id"] == valid["id"]
        assert await store.count_recent_analyses(issue_id=issue["id"]) == 2

    asyncio.run(run())


def test_double_click_and_second_approval_return_the_same_open_job() -> None:
    async def run():
        store = PostgresCapabilityRepairRepository(database_url=DATABASE_URL)
        issue = _issue()
        analysis = await _analysis(store, issue)
        first, created = await store.create_job(job=_job(issue, analysis))
        again, created_again = await store.create_job(job=_job(issue, analysis))
        other, created_other = await store.create_job(job=_job(issue, analysis, base="b" * 40))
        assert created is True
        assert created_again is False and again["id"] == first["id"]
        assert created_other is False and other["id"] == first["id"]
        events = await store.events_for_issue(issue_id=issue["id"])
        assert [e["event_type"] for e in events] == ["approved"]

    asyncio.run(run())


def test_concurrent_approvals_create_one_job() -> None:
    async def run():
        store = PostgresCapabilityRepairRepository(database_url=DATABASE_URL)
        issue = _issue()
        analysis = await _analysis(store, issue)
        results = await asyncio.gather(
            *(store.create_job(job=_job(issue, analysis, base=str(i) * 40)) for i in range(5))
        )
        assert sum(created for _, created in results) == 1
        assert len({row["id"] for row, _ in results}) == 1

    asyncio.run(run())


def test_only_one_worker_leases_a_job() -> None:
    async def run():
        store = PostgresCapabilityRepairRepository(database_url=DATABASE_URL)
        issue = _issue()
        analysis = await _analysis(store, issue)
        job, _ = await store.create_job(job=_job(issue, analysis))
        import psycopg

        async with await psycopg.AsyncConnection.connect(DATABASE_URL) as conn:
            # Only this test's job is due.
            await conn.execute(
                "update public.research_capability_repair_jobs set next_check_at = now() + interval '1 day' where id <> %s",
                (job["id"],),
            )
            await conn.commit()
        claims = await asyncio.gather(
            *(store.claim_due_job(worker_id=f"w{i}") for i in range(4))
        )
        winners = [claim for claim in claims if claim is not None]
        assert len(winners) == 1 and winners[0]["id"] == job["id"]
        # A different worker cannot write the leased job.
        assert await store.update_job(
            job_id=job["id"], worker_id="intruder", updates={"status": "failed"}, next_check_seconds=60
        ) is None
        updated = await store.update_job(
            job_id=job["id"],
            worker_id=winners[0]["worker_id"],
            updates={"status": "dispatched", "branch": "capability-repair/x", "attempt_count": 1},
            next_check_seconds=60,
            event_type="dispatched",
            payload={"attempt": 1},
        )
        assert updated["status"] == "dispatched" and updated["lease_until"] is None
        assert await store.release_worker_leases(worker_id="nobody") == 0

    asyncio.run(run())


def test_plan_rejection_is_once_and_audited() -> None:
    async def run():
        store = PostgresCapabilityRepairRepository(database_url=DATABASE_URL)
        issue = _issue()
        analysis = await _analysis(store, issue)
        args = dict(
            analysis_id=analysis["id"],
            issue_id=issue["id"],
            evidence_fingerprint=issue["evidence_fingerprint"],
            operator_id=OWNER,
            reason="för riskabelt",
        )
        assert (await store.reject_plan(**args))["plan_decision"] == "rejected"
        assert await store.reject_plan(**args) is None
        events = await store.events_for_issue(issue_id=issue["id"])
        assert events[-1]["event_type"] == "plan_rejected"

    asyncio.run(run())
