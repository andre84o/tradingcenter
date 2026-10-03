from datetime import datetime, timezone
from uuid import UUID

from fastapi.testclient import TestClient

import app.main as main_module
from app.dependencies.auth import require_authenticated_user
from app.main import app


RUN_ID = UUID("aaaaaaaa-aaaa-4aaa-8aaa-aaaaaaaaaaaa")
EXPERIMENT_ID = UUID("bbbbbbbb-bbbb-4bbb-8bbb-bbbbbbbbbbbb")
NOW = datetime(2026, 10, 3, tzinfo=timezone.utc)


class FakeLearningAnalysisRepository:
    def __init__(self) -> None:
        self.filters = None

    async def get_analysis_runs(self, **kwargs):
        self.filters = kwargs
        return [_analysis_row()]

    async def get_analysis_run(self, *, run_id):
        if run_id != RUN_ID:
            return None
        return _analysis_row(detail=True)

    async def get_analysis_findings(self, *, run_id):
        assert run_id == RUN_ID
        return [_finding_row()]


def _analysis_row(*, detail: bool = False) -> dict:
    row = {
        "id": RUN_ID,
        "created_at": NOW,
        "analyzer_version": "learning-analyzer-v1",
        "analysis_policy_version": "descriptive-v1",
        "feature_registry_version": "decision-features-v1",
        "strategy_version": "trend-pullback-v1",
        "data_source": "historical_validation",
        "lineage": "trend-pullback-v1",
        "symbol": "BTC/USD",
        "observation_start": datetime(2019, 1, 1, tzinfo=timezone.utc),
        "observation_end": datetime(2026, 7, 1, tzinfo=timezone.utc),
        "sample_size": 142,
        "features_tested": 20,
        "comparisons_performed": 16,
        "multiple_comparisons_method": "none_v1",
        "evidence_quality": "weak",
        "research_experiment_id": EXPERIMENT_ID,
        "research_experiment_name": "trend-pullback-v1 walk-forward",
        "research_experiment_status": "completed",
        "winner_count": 61,
        "loser_count": 81,
        "flat_count": 0,
        "windows_observed": 24,
    }
    if detail:
        row["config_snapshot"] = {"source": "ci"}
        row["result_json"] = {
            "regime_summaries": [
                {
                    "primary_regime": "trend_up",
                    "volatility_state": "normal",
                    "samples": 44,
                    "wins": 27,
                    "losses": 17,
                    "mean_return_pct": "0.41000000",
                }
            ],
            "failure_modes": [],
            "warnings": ["descriptive only"],
        }
    return row


def _finding_row() -> dict:
    return {
        "id": 1,
        "run_id": RUN_ID,
        "feature_name": "support_15m_strength",
        "status": "unscored",
        "winner_samples": 61,
        "loser_samples": 81,
        "winner_mean": "82.4",
        "loser_mean": "67.2",
        "effect_size": "0.71",
        "direction": "higher_in_wins",
        "direction_consistency": "0.75",
        "partitions_observed": 12,
        "result_json": {
            "mean_difference": "15.2",
        },
    }


def _client(monkeypatch):
    repository = FakeLearningAnalysisRepository()

    async def authenticated_user():
        return {"id": "22222222-2222-4222-8222-222222222222"}

    app.dependency_overrides[
        require_authenticated_user
    ] = authenticated_user
    monkeypatch.setattr(
        main_module,
        "_require_learning_analysis_repository",
        lambda: repository,
    )
    return TestClient(app), repository


def test_learning_analysis_list_filters_and_summary(monkeypatch) -> None:
    client, repository = _client(monkeypatch)
    try:
        response = client.get(
            "/v1/learning/analyses",
            params={
                "lineage": "trend-pullback-v1",
                "symbol": "btc/usd",
                "data_source": "historical_validation",
                "evidence_quality": "weak",
                "limit": 100,
            },
        )
    finally:
        app.dependency_overrides.clear()

    assert response.status_code == 200
    payload = response.json()
    analysis = payload["analyses"][0]
    assert analysis["id"] == str(RUN_ID)
    assert analysis["evidence_quality"] == "weak"
    assert analysis["winner_count"] == 61
    assert analysis["windows_observed"] == 24
    assert analysis["research_experiment_id"] == str(EXPERIMENT_ID)
    assert repository.filters == {
        "lineage": "trend-pullback-v1",
        "symbol": "BTC/USD",
        "data_source": "historical_validation",
        "evidence_quality": "weak",
        "limit": 100,
    }


def test_learning_analysis_detail_and_findings(monkeypatch) -> None:
    client, _ = _client(monkeypatch)
    try:
        detail = client.get(f"/v1/learning/analyses/{RUN_ID}")
        findings = client.get(
            f"/v1/learning/analyses/{RUN_ID}/findings"
        )
    finally:
        app.dependency_overrides.clear()

    assert detail.status_code == 200
    assert detail.json()["analysis_policy_version"] == "descriptive-v1"
    assert detail.json()["result_json"]["regime_summaries"][0]["samples"] == 44

    assert findings.status_code == 200
    payload = findings.json()
    assert payload["run_id"] == str(RUN_ID)
    assert payload["findings"][0]["feature_name"] == "support_15m_strength"
    assert payload["findings"][0]["direction"] == "higher_in_wins"


def test_learning_analysis_missing_returns_404(monkeypatch) -> None:
    client, _ = _client(monkeypatch)
    missing = UUID("cccccccc-cccc-4ccc-8ccc-cccccccccccc")
    try:
        detail = client.get(f"/v1/learning/analyses/{missing}")
        findings = client.get(
            f"/v1/learning/analyses/{missing}/findings"
        )
    finally:
        app.dependency_overrides.clear()

    assert detail.status_code == 404
    assert detail.json()["detail"] == "Learning analysis not found"
    assert findings.status_code == 404
    assert findings.json()["detail"] == "Learning analysis not found"
