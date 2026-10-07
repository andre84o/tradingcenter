import asyncio
from uuid import UUID

from fastapi.testclient import TestClient

import app.main as main_module
from app.dependencies.auth import require_authenticated_user
from app.main import app
from app.services.historical_validation_preflight import (
    evaluate_historical_validation_preflight,
    run_historical_validation_preflight,
)


EXPERIMENT_ID = UUID("11111111-1111-4111-8111-111111111111")


def _experiment(*, status: str = "completed") -> dict:
    return {
        "id": EXPERIMENT_ID,
        "name": "trend-pullback validation",
        "status": status,
        "symbol": "BTC/USD",
        "lineage": "trend-pullback-v1",
        "strategy_version": "trend-pullback-v1",
        "config_snapshot": {
            "genome": {
                "lineage": "trend-pullback-v1",
                "strategy_type": "trend_pullback_v1",
            }
        },
    }


def _trade(
    *,
    pnl: str,
    score: str,
    entry_time: str,
    exit_time: str,
) -> dict:
    return {
        "entry_time": entry_time,
        "exit_time": exit_time,
        "entry_fill_price_usd": "100",
        "quantity": "2",
        "net_pnl_usd": pnl,
        "entry_score": score,
        "entry_quant_score": "0.33",
        "entry_timeframe_scores": {
            "1": "0.11",
            "5": "0.22",
            "15": "0.44",
            "60": "0.55",
        },
        "entry_market_regime": {
            "primary_regime": "trend_up",
            "volatility_state": "normal",
        },
        "entry_strategy_snapshot": {
            "quality_score": score,
            "higher_timeframe_scores": {
                "240": "0.2",
                "1440": "0.1",
            },
            "supports": {
                "15": {"strength": "80", "distance_pct": "0.4"},
                "60": {"strength": "75", "distance_pct": "0.7"},
            },
            "room_to_resistance_pct": {
                "5": "2.0",
                "15": "2.0",
            },
            "confirmation_count": 4,
        },
        "path_metrics": {
            "mfe_pct": "3.1",
            "mae_pct": "0.8",
        },
    }


def _windows() -> list[dict]:
    return [
        {
            "id": 10,
            "window_index": 1,
            "result": {
                "strategy": {
                    "trade_audit": [
                        _trade(
                            pnl="4",
                            score="0.8",
                            entry_time="2021-01-10T00:00:00+00:00",
                            exit_time="2021-01-10T01:00:00+00:00",
                        )
                    ]
                }
            },
        },
        {
            "id": 11,
            "window_index": 2,
            "result": {
                "strategy": {
                    "trade_audit": [
                        _trade(
                            pnl="-2",
                            score="0.4",
                            entry_time="2021-04-10T00:00:00+00:00",
                            exit_time="2021-04-10T01:00:00+00:00",
                        )
                    ]
                }
            },
        },
    ]


class _ResearchRepository:
    def __init__(self, *, status: str = "completed") -> None:
        self.experiment = _experiment(status=status)
        self.windows_requested = False

    async def get_experiment(self, *, experiment_id: UUID):
        assert experiment_id == EXPERIMENT_ID
        return self.experiment

    async def get_experiment_windows(self, *, experiment_id: UUID):
        assert experiment_id == EXPERIMENT_ID
        self.windows_requested = True
        return _windows()


class _LearningRepository:
    def __init__(self, *, existing_run_id: str | None = None) -> None:
        self.existing_run_id = existing_run_id

    async def get_research_analysis_run_id(self, **kwargs):
        assert kwargs["research_experiment_id"] == EXPERIMENT_ID
        return self.existing_run_id


def test_preflight_completed_experiment_is_ready_with_feature_warnings() -> None:
    result = evaluate_historical_validation_preflight(
        experiment=_experiment(),
        windows=_windows(),
        existing_run_id=None,
    )

    assert result["preflight_version"] == "adapter-preflight-v1"
    assert result["status"] == "READY_WITH_WARNINGS"
    assert result["can_run"] is True
    assert result["metrics"]["windows_read"] == 2
    assert result["metrics"]["winner_count"] == 1
    assert result["metrics"]["loser_count"] == 1
    assert not any(
        issue["severity"] == "blocking"
        for issue in result["issues"]
    )
    assert any(
        row["name"] == "entry_market_regime"
        and row["coverage_pct"] == 100.0
        for row in result["feature_coverage"]
    )
    assert any(
        row["severity"] == "warning"
        for row in result["feature_coverage"]
    )


def test_preflight_directional_swing_trades_are_recognized() -> None:
    experiment = _experiment()
    experiment["lineage"] = "momentum-day"
    experiment["strategy_version"] = (
        "support-resistance-directional-swing-v1.1"
    )
    windows = [
        {
            "id": 20,
            "window_index": 1,
            "result": {
                "trades": [
                    {
                        "opened_at": "2026-04-10T00:00:00+00:00",
                        "closed_at": "2026-04-10T02:00:00+00:00",
                        "entry_fill_price_usd": "100",
                        "quantity": "2",
                        "net_pnl_usd": "4",
                        "net_return_pct": "2",
                        "setup": {"setup_score": 5},
                    },
                    {
                        "opened_at": "2026-04-12T00:00:00+00:00",
                        "closed_at": "2026-04-12T01:00:00+00:00",
                        "entry_fill_price_usd": "100",
                        "quantity": "2",
                        "net_pnl_usd": "-2",
                        "net_return_pct": "-1",
                        "setup": {"setup_score": 3},
                    },
                ]
            },
        }
    ]

    result = evaluate_historical_validation_preflight(
        experiment=experiment,
        windows=windows,
        existing_run_id=None,
    )

    assert result["status"] == "READY_WITH_WARNINGS"
    assert result["can_run"] is True
    assert result["metrics"]["trade_records_seen"] == 2
    assert result["metrics"]["trade_records_normalized"] == 2
    assert result["metrics"]["winner_count"] == 1
    assert result["metrics"]["loser_count"] == 1
    assert not any(
        issue["code"] == "trade_audit_available"
        and issue["severity"] == "blocking"
        for issue in result["issues"]
    )


def test_preflight_running_experiment_is_not_ready() -> None:
    result = evaluate_historical_validation_preflight(
        experiment=_experiment(status="running"),
        windows=[],
        existing_run_id=None,
    )

    assert result["status"] == "NOT_READY"
    assert result["can_run"] is False
    assert any(
        issue["code"] == "experiment_completed"
        and issue["severity"] == "blocking"
        for issue in result["issues"]
    )


def test_preflight_existing_analysis_blocks_duplicate_identity() -> None:
    result = evaluate_historical_validation_preflight(
        experiment=_experiment(),
        windows=_windows(),
        existing_run_id="33333333-3333-4333-8333-333333333333",
    )

    assert result["status"] == "NOT_READY"
    assert result["can_run"] is False
    assert result["metrics"]["windows_read"] == 2
    assert any(
        issue["code"] == "analysis_identity_available"
        for issue in result["issues"]
    )
    assert not any(
        issue["code"] == "windows_available"
        for issue in result["issues"]
    )


def test_preflight_without_windows_is_not_ready() -> None:
    result = evaluate_historical_validation_preflight(
        experiment=_experiment(),
        windows=[],
        existing_run_id=None,
    )

    assert result["status"] == "NOT_READY"
    assert result["can_run"] is False
    assert any(
        issue["code"] == "windows_available"
        for issue in result["issues"]
    )


def test_preflight_missing_experiment_id_is_reported_not_raised() -> None:
    experiment = _experiment()
    experiment["id"] = None

    result = evaluate_historical_validation_preflight(
        experiment=experiment,
        windows=_windows(),
        existing_run_id=None,
    )

    assert result["status"] == "NOT_READY"
    assert any(
        issue["code"] == "experiment_id_present"
        for issue in result["issues"]
    )


def test_preflight_runner_does_not_read_windows_for_running_experiment() -> None:
    research = _ResearchRepository(status="running")
    learning = _LearningRepository()

    result = asyncio.run(
        run_historical_validation_preflight(
            experiment_id=EXPERIMENT_ID,
            research_repository=research,
            learning_repository=learning,
        )
    )

    assert result["status"] == "NOT_READY"
    assert research.windows_requested is False


def test_preflight_runner_reports_existing_analysis_with_real_windows() -> None:
    research = _ResearchRepository()
    learning = _LearningRepository(
        existing_run_id="33333333-3333-4333-8333-333333333333"
    )

    result = asyncio.run(
        run_historical_validation_preflight(
            experiment_id=EXPERIMENT_ID,
            research_repository=research,
            learning_repository=learning,
        )
    )

    assert result["status"] == "NOT_READY"
    assert result["metrics"]["windows_read"] == 2
    assert research.windows_requested is True


def test_adapter_preflight_endpoint(monkeypatch) -> None:
    async def authenticated_user():
        return {"id": "22222222-2222-4222-8222-222222222222"}

    async def fake_preflight(**kwargs):
        assert kwargs["experiment_id"] == EXPERIMENT_ID
        return {
            "preflight_version": "adapter-preflight-v1",
            "status": "READY_WITH_WARNINGS",
            "can_run": True,
            "research_experiment_id": str(EXPERIMENT_ID),
            "research_experiment_status": "completed",
            "existing_run_id": None,
            "analyzer_version": "learning-analyzer-v1.3",
            "analysis_policy_version": "descriptive-v1",
            "feature_registry_version": "decision-features-v1",
            "metrics": {
                "windows_read": 2,
                "trade_records_seen": 2,
                "trade_records_normalized": 2,
                "trade_records_skipped": 0,
                "winner_count": 1,
                "loser_count": 1,
                "flat_count": 0,
            },
            "core_checks": [
                {
                    "code": "experiment_completed",
                    "ok": True,
                    "severity": "info",
                    "message": "Research experiment is completed.",
                }
            ],
            "issues": [
                {
                    "code": "coverage:entry_confidence",
                    "severity": "warning",
                    "message": "entry_confidence coverage is 0/2 (0.0%).",
                    "affects": "feature_comparison",
                }
            ],
            "feature_coverage": [
                {
                    "name": "entry_confidence",
                    "available": 0,
                    "missing": 2,
                    "total": 2,
                    "coverage_pct": 0.0,
                    "severity": "warning",
                    "affects": "feature_comparison",
                }
            ],
        }

    app.dependency_overrides[
        require_authenticated_user
    ] = authenticated_user
    monkeypatch.setattr(
        main_module,
        "_require_research_results_repository",
        lambda: object(),
    )
    monkeypatch.setattr(
        main_module,
        "_require_learning_analysis_repository",
        lambda: object(),
    )
    monkeypatch.setattr(
        main_module,
        "run_historical_validation_preflight",
        fake_preflight,
    )

    try:
        response = TestClient(app).get(
            f"/v1/learning/preflight/{EXPERIMENT_ID}"
        )
    finally:
        app.dependency_overrides.clear()

    assert response.status_code == 200
    payload = response.json()
    assert payload["preflight_version"] == "adapter-preflight-v1"
    assert payload["status"] == "READY_WITH_WARNINGS"
    assert payload["can_run"] is True
    assert payload["feature_coverage"][0]["missing"] == 2
