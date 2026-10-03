from datetime import datetime, timezone
from uuid import UUID

from fastapi.testclient import TestClient

import app.main as main_module
from app.dependencies.auth import require_authenticated_user
from app.main import app


RUN_ID = UUID("aaaaaaaa-aaaa-4aaa-8aaa-aaaaaaaaaaaa")
EVALUATION_ID = UUID("bbbbbbbb-bbbb-4bbb-8bbb-bbbbbbbbbbbb")
NOW = datetime(2026, 10, 3, tzinfo=timezone.utc)


class _EvidenceRepository:
    def __init__(self, *, found: bool = True) -> None:
        self.found = found

    async def get_latest_evaluation(
        self,
        *,
        learning_analysis_run_id: UUID,
    ):
        assert learning_analysis_run_id == RUN_ID
        if not self.found:
            return None
        return {
            "id": EVALUATION_ID,
            "created_at": NOW,
            "learning_analysis_run_id": RUN_ID,
            "evidence_policy_version": "evidence-policy-v1",
            "evidence_set_fingerprint": "a" * 64,
            "status": "NOT_ENOUGH_EVIDENCE",
            "lineage": "trend-pullback-v1",
            "strategy_version": "trend-pullback-v1",
            "primary_symbol": "BTC/USD",
            "analysis_run_ids": [str(RUN_ID)],
            "policy_snapshot": {
                "strategy_mutation_authority": False,
            },
            "result_json": {
                "reasons": [
                    {
                        "code": "same_symbol_replication_missing",
                        "message": "No replication yet.",
                    }
                ]
            },
        }


def _client(monkeypatch, *, found: bool = True):
    repository = _EvidenceRepository(found=found)

    async def authenticated_user():
        return {"id": "22222222-2222-4222-8222-222222222222"}

    app.dependency_overrides[
        require_authenticated_user
    ] = authenticated_user
    monkeypatch.setattr(
        main_module,
        "_require_evidence_policy_repository",
        lambda: repository,
    )
    return TestClient(app)


def test_evidence_policy_latest_endpoint(monkeypatch) -> None:
    client = _client(monkeypatch)
    try:
        response = client.get(
            f"/v1/learning/analyses/{RUN_ID}/evidence-policy"
        )
    finally:
        app.dependency_overrides.clear()

    assert response.status_code == 200
    payload = response.json()
    assert payload["id"] == str(EVALUATION_ID)
    assert payload["status"] == "NOT_ENOUGH_EVIDENCE"
    assert (
        payload["policy_snapshot"]["strategy_mutation_authority"]
        is False
    )


def test_evidence_policy_latest_endpoint_404(monkeypatch) -> None:
    client = _client(monkeypatch, found=False)
    try:
        response = client.get(
            f"/v1/learning/analyses/{RUN_ID}/evidence-policy"
        )
    finally:
        app.dependency_overrides.clear()

    assert response.status_code == 404
    assert response.json()["detail"] == (
        "Evidence policy evaluation not found"
    )
