import asyncio
import os
from datetime import datetime, timezone
from uuid import uuid4

import pytest

from app.services.capability_approval import (
    CAPABILITY_APPROVAL_GATE_VERSION,
    build_capability_approval_request,
)
from app.services.capability_operationalization import (
    CAPABILITY_OPERATIONALIZATION_POLICY_VERSION,
)
from app.services.research_repository import PostgresResearchRepository


DATABASE_URL = os.getenv("TEST_DATABASE_URL")


pytestmark = pytest.mark.skipif(
    not DATABASE_URL,
    reason="TEST_DATABASE_URL is not configured",
)


def test_capability_version_filters_have_typed_postgres_parameters() -> None:
    asyncio.run(_exercise_version_filters())


async def _exercise_version_filters() -> None:
    assert DATABASE_URL is not None
    repository = PostgresResearchRepository(
        database_url=DATABASE_URL
    )

    operationalization = (
        await repository.list_capability_operationalization_decisions(
            policy_version=(
                CAPABILITY_OPERATIONALIZATION_POLICY_VERSION
            )
        )
    )
    approvals = await repository.list_capability_approval_requests(
        gate_version=CAPABILITY_APPROVAL_GATE_VERSION
    )

    assert isinstance(operationalization, list)
    assert isinstance(approvals, list)



def test_capability_approval_request_persists_uuid_snapshot() -> None:
    asyncio.run(_exercise_uuid_snapshot_persistence())


async def _exercise_uuid_snapshot_persistence() -> None:
    assert DATABASE_URL is not None
    repository = PostgresResearchRepository(
        database_url=DATABASE_URL
    )

    candidate_id = uuid4()
    source_id = uuid4()
    created_at = datetime.now(timezone.utc)
    decision = {
        "decision_fingerprint": uuid4().hex,
        "decision_version": (
            "capability-operationalization-decision-v1"
        ),
        "policy_version": (
            CAPABILITY_OPERATIONALIZATION_POLICY_VERSION
        ),
        "candidate_id": candidate_id,
        "research_source_id": source_id,
        "normalized_feature_key": "uuid_snapshot_test_feature",
        "gap_domain": "external_gap",
        "gap_code": "CAPABILITY_MISSING",
        "build_disposition": "NEEDS_APPROVAL",
        "next_action": "REVIEW_FEATURE_SPEC",
        "dependency_class": "EXISTING_PRIMITIVES",
        "approval_class": "OPERATOR_REQUIRED",
        "auto_build_eligible": False,
        "operator_required": True,
        "observation_fingerprint": uuid4().hex,
        "registry_fingerprint": uuid4().hex,
        "capability_ir": {},
        "rationale": {},
        "authority": {
            "policy_decision_generation": True,
            "proposal_generation": False,
            "capability_building": False,
            "strategy_mutation": False,
            "risk_guard_mutation": False,
            "paper": False,
            "live": False,
        },
        "created_at": created_at,
    }

    request = build_capability_approval_request(decision)
    await repository.save_capability_approval_requests(
        requests=[request]
    )

    persisted = await repository.get_capability_approval_request(
        request_fingerprint=request["request_fingerprint"]
    )

    assert persisted is not None
    snapshot = persisted["decision_snapshot"]
    assert snapshot["candidate_id"] == str(candidate_id)
    assert snapshot["research_source_id"] == str(source_id)
    assert snapshot["created_at"] == created_at.isoformat()
    assert persisted["status"] == "PENDING_OPERATOR_APPROVAL"
