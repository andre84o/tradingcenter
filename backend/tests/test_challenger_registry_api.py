from datetime import datetime, timezone
from types import SimpleNamespace
from uuid import UUID

from fastapi.testclient import TestClient

import app.main as main_module
from app.dependencies.auth import require_authenticated_user
from app.main import app


CHALLENGER_ID = UUID("11111111-1111-4111-8111-111111111111")
STRATEGY_VERSION_ID = UUID("22222222-2222-4222-8222-222222222222")
CHALLENGER_VERSION_ID = UUID("55555555-5555-4555-8555-555555555555")
SHADOW_RUN_ID = UUID("66666666-6666-4666-8666-666666666666")
NOW = datetime(2026, 10, 3, tzinfo=timezone.utc)


class FakeChallengerRepository:
    async def list_challengers(self, **kwargs):
        assert kwargs == {
            "lineage": "trend-pullback-v1",
            "limit": 25,
        }
        return [_list_row()]

    async def get_challenger(self, *, challenger_id):
        if challenger_id != CHALLENGER_ID:
            return None
        return _detail_row()

    async def list_champion_history(self, *, limit):
        assert limit == 25
        return [
            {
                "id": 1,
                "action": "seeded",
                "strategy_version_id": STRATEGY_VERSION_ID,
                "strategy_version": "trend-pullback-v1",
                "lineage": "trend-pullback-v1",
                "previous_champion_version_id": None,
                "previous_champion_version": None,
                "challenger_id": None,
                "reason_code": None,
                "reason_details": {},
                "provenance": {"test": True},
                "created_at": NOW,
            }
        ]


def _list_row():
    return {
        "id": CHALLENGER_ID,
        "created_at": NOW,
        "source_kind": "learning_analysis",
        "lineage": "trend-pullback-v1",
        "strategy_version": "trend-pullback-v2-candidate-001",
        "strategy_type": "trend_pullback_v1",
        "parent_champion_version": "trend-pullback-v1",
        "current_status": "shadow",
        "latest_event_at": NOW,
        "linked_experiment_count": 2,
        "shadow_run_count": 1,
    }


def _detail_row():
    return {
        **_list_row(),
        "strategy_version_id": STRATEGY_VERSION_ID,
        "parent_champion_version_id": None,
        "source_candidate_id": None,
        "source_learning_analysis_run_id": None,
        "config_snapshot": {"entry_threshold": "0.61"},
        "hypothesis": {"summary": "test"},
        "provenance": {"test": True},
        "events": [
            {
                "id": 1,
                "challenger_id": CHALLENGER_ID,
                "event_type": "created",
                "reason_code": None,
                "reason_details": {},
                "source": "system",
                "source_ref": {},
                "created_at": NOW,
            },
            {
                "id": 2,
                "challenger_id": CHALLENGER_ID,
                "event_type": "shadow_started",
                "reason_code": None,
                "reason_details": {},
                "source": "paper_shadow",
                "source_ref": {},
                "created_at": NOW,
            },
        ],
        "research_experiments": [],
        "paper_shadow_runs": [
            {
                "id": SHADOW_RUN_ID,
                "challenger_id": CHALLENGER_ID,
                "created_at": NOW,
                "execution_authority": False,
                "champion_strategy_version": "trend-pullback-v1",
                "challenger_strategy_version": (
                    "trend-pullback-v2-candidate-001"
                ),
                "current_status": "completed",
                "latest_event_at": NOW,
                "observation_count": 192,
                "config_snapshot": {"min_observations": 192},
                "provenance": {"test": True},
                "latest_result": {
                    "id": 9,
                    "evaluator_version": "paper-shadow-signal-quality-v1",
                    "observation_start": NOW,
                    "observation_end": NOW,
                    "champion_metrics": {
                        "mean_action_quality_pct": "0.10",
                        "positive_action_rate_pct": "52",
                        "actionable_signals": 30,
                    },
                    "challenger_metrics": {
                        "mean_action_quality_pct": "0.20",
                        "positive_action_rate_pct": "58",
                        "actionable_signals": 34,
                    },
                    "comparison_metrics": {
                        "mean_action_quality_delta_pct": "0.10",
                        "positive_action_rate_delta_pct": "6",
                    },
                    "provenance": {"test": True},
                    "created_at": NOW,
                },
            }
        ],
        "promotion_gate_decisions": [
            {
                "id": 3,
                "paper_shadow_run_id": SHADOW_RUN_ID,
                "shadow_result_id": 9,
                "challenger_id": CHALLENGER_ID,
                "champion_strategy_version_id": STRATEGY_VERSION_ID,
                "challenger_strategy_version_id": CHALLENGER_VERSION_ID,
                "policy_version": "paper-promotion-gate-v1",
                "policy_fingerprint": "policy123",
                "evidence_fingerprint": "evidence123",
                "decision": "PROMOTED",
                "reason_code": "promotion_gate_passed",
                "execution_authority": False,
                "policy_snapshot": {"min_observations": 192},
                "metrics_snapshot": {"test": True},
                "provenance": {
                    "policy_result": {
                        "checks": {"observation_count": 192}
                    }
                },
                "created_at": NOW,
            }
        ],
    }


def _client(monkeypatch):
    repository = FakeChallengerRepository()

    async def authenticated_user():
        return {"id": "33333333-3333-4333-8333-333333333333"}

    app.dependency_overrides[
        require_authenticated_user
    ] = authenticated_user
    monkeypatch.setattr(
        main_module,
        "get_settings",
        lambda: SimpleNamespace(
            database_backend="postgres",
            database_url="postgresql://test",
        ),
    )
    monkeypatch.setattr(
        main_module,
        "PostgresChallengerRepository",
        lambda **kwargs: repository,
    )
    return TestClient(app)


def test_challenger_list_and_detail_are_read_only_observability(
    monkeypatch,
) -> None:
    client = _client(monkeypatch)
    try:
        listing = client.get(
            "/v1/research/challengers",
            params={"lineage": "trend-pullback-v1", "limit": 25},
        )
        detail = client.get(
            f"/v1/research/challengers/{CHALLENGER_ID}"
        )
    finally:
        app.dependency_overrides.clear()

    assert listing.status_code == 200
    assert listing.json()["challengers"][0]["current_status"] == "shadow"
    assert detail.status_code == 200
    assert detail.json()["strategy_version"] == (
        "trend-pullback-v2-candidate-001"
    )
    assert detail.json()["events"][-1]["event_type"] == "shadow_started"
    assert detail.json()["paper_shadow_runs"][0]["observation_count"] == 192
    assert (
        detail.json()["promotion_gate_decisions"][0]["decision"]
        == "PROMOTED"
    )


def test_champion_history_endpoint(monkeypatch) -> None:
    client = _client(monkeypatch)
    try:
        response = client.get(
            "/v1/research/champion-history",
            params={"limit": 25},
        )
    finally:
        app.dependency_overrides.clear()

    assert response.status_code == 200
    assert response.json()["history"][0]["action"] == "seeded"


def test_missing_challenger_returns_404(monkeypatch) -> None:
    client = _client(monkeypatch)
    missing = UUID("44444444-4444-4444-8444-444444444444")
    try:
        response = client.get(
            f"/v1/research/challengers/{missing}"
        )
    finally:
        app.dependency_overrides.clear()

    assert response.status_code == 404
    assert response.json()["detail"] == "Challenger not found"
