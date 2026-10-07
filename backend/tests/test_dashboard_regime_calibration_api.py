from datetime import datetime, timezone

import pytest
from fastapi.testclient import TestClient

import app.main as main
from app.dependencies.auth import require_authenticated_user
from app.services.agent_replay_repository import AgentReplayRepositoryError
from app.services.confidence_calibration_repository import (
    ConfidenceCalibrationRepositoryError,
)

client = TestClient(main.app)

OBSERVED_AT = datetime(2026, 10, 7, 12, 0, tzinfo=timezone.utc)


@pytest.fixture(autouse=True)
def authenticated():
    async def user() -> dict[str, str]:
        return {"id": "test-user"}

    main.app.dependency_overrides[require_authenticated_user] = user
    yield
    main.app.dependency_overrides.clear()


class FakeReplayRepository:
    def __init__(self, row=None, error=False):
        self.row = row
        self.error = error
        self.symbols: list[str] = []

    async def get_latest_correlated_exposure(self):
        if self.error:
            raise AgentReplayRepositoryError("boom")
        return self.row

    async def get_latest_market_regime(self, *, symbol):
        self.symbols.append(symbol)
        if self.error:
            raise AgentReplayRepositoryError("boom")
        return self.row


class FakeCalibrationRepository:
    def __init__(self, run=None, error=False):
        self.run = run
        self.error = error

    async def get_latest_run(self):
        if self.error:
            raise ConfidenceCalibrationRepositoryError("boom")
        return self.run


def test_market_regime_latest_returns_full_regime(monkeypatch) -> None:
    regime = {
        "primary_regime": "trend_up",
        "directional_state": "bullish",
        "volatility_state": "normal",
        "volatility_ratio": "1.12",
        "trend_agreement": True,
        "local_bias": "0.4",
        "macro_bias": "0.2",
    }
    repo = FakeReplayRepository(
        row={
            "decision_id": "11111111-1111-1111-1111-111111111111",
            "created_at": OBSERVED_AT,
            "regime": regime,
        }
    )
    monkeypatch.setattr(main, "_require_agent_replay_repository", lambda: repo)

    response = client.get("/v1/market-regime/latest?symbol=btc/usd")

    assert response.status_code == 200
    body = response.json()
    assert body["symbol"] == "BTC/USD"
    assert body["regime"] == regime
    assert body["execution_authority"] is False
    assert repo.symbols == ["BTC/USD"]


def test_market_regime_latest_rejects_unknown_symbol(monkeypatch) -> None:
    monkeypatch.setattr(
        main, "_require_agent_replay_repository", lambda: FakeReplayRepository()
    )

    response = client.get("/v1/market-regime/latest?symbol=NOPE/USD")

    assert response.status_code == 400


def test_market_regime_latest_404_when_none(monkeypatch) -> None:
    monkeypatch.setattr(
        main, "_require_agent_replay_repository", lambda: FakeReplayRepository()
    )

    response = client.get("/v1/market-regime/latest")

    assert response.status_code == 404


def test_market_regime_latest_503_on_repository_error(monkeypatch) -> None:
    monkeypatch.setattr(
        main,
        "_require_agent_replay_repository",
        lambda: FakeReplayRepository(error=True),
    )

    response = client.get("/v1/market-regime/latest")

    assert response.status_code == 503


def test_confidence_calibration_latest_flattens_summary(monkeypatch) -> None:
    global_metrics = {
        "sample_size": 40,
        "brier_score": "0.21",
        "expected_calibration_error": "0.05",
        "reliability_bins": [
            {
                "bin_index": 6,
                "mean_confidence": "0.65",
                "observed_success_rate": "0.6",
                "sample_size": 12,
            }
        ],
    }
    scopes = [
        {"scope_type": "lineage", "scope_key": {"lineage": "alpha"}, **global_metrics}
    ]
    repo = FakeCalibrationRepository(
        run={
            "id": "22222222-2222-2222-2222-222222222222",
            "created_at": OBSERVED_AT,
            "calibration_version": "confidence_calibration_v1",
            "observation_count": 40,
            "minimum_scope_samples": 30,
            "trained_through_closed_at": OBSERVED_AT,
            "summary_fingerprint": "fp",
            "summary": {"global": global_metrics, "scopes": scopes},
        }
    )
    monkeypatch.setattr(
        main, "_require_confidence_calibration_repository", lambda: repo
    )

    response = client.get("/v1/learning/confidence-calibration/latest")

    assert response.status_code == 200
    body = response.json()
    assert body["global"] == global_metrics
    assert body["scopes"] == scopes
    assert body["observation_count"] == 40
    assert body["execution_authority"] is False


def test_confidence_calibration_latest_404_when_no_run(monkeypatch) -> None:
    monkeypatch.setattr(
        main,
        "_require_confidence_calibration_repository",
        lambda: FakeCalibrationRepository(),
    )

    response = client.get("/v1/learning/confidence-calibration/latest")

    assert response.status_code == 404


def test_confidence_calibration_latest_503_on_error(monkeypatch) -> None:
    monkeypatch.setattr(
        main,
        "_require_confidence_calibration_repository",
        lambda: FakeCalibrationRepository(error=True),
    )

    response = client.get("/v1/learning/confidence-calibration/latest")

    assert response.status_code == 503


def test_correlated_exposure_latest_returns_context(monkeypatch) -> None:
    context = {
        "status": "READY",
        "raw_total_exposure_usd": "40",
        "effective_correlated_exposure_usd": "71.2",
        "largest_correlated_cluster": ["BTC/USD", "ETH/USD"],
        "pairwise_correlations": [
            {"left_symbol": "BTC/USD", "right_symbol": "ETH/USD", "correlation": "0.78", "overlap_count": 72}
        ],
    }
    repo = FakeReplayRepository(
        row={
            "decision_id": "33333333-3333-3333-3333-333333333333",
            "symbol": "BTC/USD",
            "created_at": OBSERVED_AT,
            "context": context,
        }
    )
    monkeypatch.setattr(main, "_require_agent_replay_repository", lambda: repo)

    response = client.get("/v1/risk/correlated-exposure/latest")

    assert response.status_code == 200
    body = response.json()
    assert body["context"] == context
    assert body["symbol"] == "BTC/USD"
    assert body["execution_authority"] is False


def test_correlated_exposure_latest_404_when_none(monkeypatch) -> None:
    monkeypatch.setattr(
        main, "_require_agent_replay_repository", lambda: FakeReplayRepository()
    )

    response = client.get("/v1/risk/correlated-exposure/latest")

    assert response.status_code == 404


def test_correlated_exposure_latest_503_on_error(monkeypatch) -> None:
    monkeypatch.setattr(
        main,
        "_require_agent_replay_repository",
        lambda: FakeReplayRepository(error=True),
    )

    response = client.get("/v1/risk/correlated-exposure/latest")

    assert response.status_code == 503
