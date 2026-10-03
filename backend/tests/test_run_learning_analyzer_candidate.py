from __future__ import annotations

import argparse
import asyncio
from uuid import UUID

import scripts.run_learning_analyzer as script


RUN_ID = UUID("aaaaaaaa-aaaa-4aaa-8aaa-aaaaaaaaaaaa")


class _Settings:
    database_url = "postgresql://unused"


class _LearningRepository:
    def __init__(self, *, database_url: str) -> None:
        assert database_url == _Settings.database_url

    async def get_paper_observations(self, **kwargs):
        return [{"outcome": "win"}, {"outcome": "loss"}]

    async def save_analysis_run(self, **kwargs):
        return str(RUN_ID)


class _CandidateRepository:
    def __init__(self, *, database_url: str) -> None:
        assert database_url == _Settings.database_url


def _args(source: str) -> argparse.Namespace:
    return argparse.Namespace(
        source=source,
        lineage="trend-pullback-v1",
        symbol="BTC/USD",
        start=None,
        end=None,
        input_json=None,
        research_experiment_id=None,
        output=None,
    )


def _analysis(source: str) -> dict:
    return {
        "analyzer_version": "learning-analyzer-v1",
        "analysis_policy_version": "descriptive-v1",
        "feature_registry_version": "decision-features-v1",
        "strategy_version": "trend-pullback-v1",
        "data_source": source,
        "lineage": "trend-pullback-v1",
        "symbol": "BTC/USD",
        "sample_size": 2,
        "winner_count": 1,
        "loser_count": 1,
        "features_tested": 1,
        "comparisons_performed": 1,
        "multiple_comparisons_method": "none_v1",
        "evidence_quality": "weak",
        "feature_findings": [],
    }


def test_paper_analyzer_creates_post_trade_candidate(monkeypatch) -> None:
    called: dict[str, object] = {}

    monkeypatch.setattr(script, "get_settings", lambda: _Settings())
    monkeypatch.setattr(
        script,
        "PostgresLearningAnalysisRepository",
        _LearningRepository,
    )
    monkeypatch.setattr(
        script,
        "PostgresStrategyCandidateRepository",
        _CandidateRepository,
    )
    monkeypatch.setattr(
        script,
        "analyze_learning_observations",
        lambda observations, **kwargs: _analysis("paper"),
    )

    async def create_candidate(**kwargs):
        called.update(kwargs)
        return {
            "status": "created",
            "candidate_id": "bbbbbbbb-bbbb-4bbb-8bbb-bbbbbbbbbbbb",
            "candidate_status": "draft",
            "origin_type": "post_trade",
        }

    monkeypatch.setattr(
        script,
        "create_post_trade_candidate_from_analysis",
        create_candidate,
    )

    result = asyncio.run(script.run(_args("paper")))

    assert result["run_id"] == str(RUN_ID)
    assert result["post_trade_candidate"]["status"] == "created"
    assert called["analysis_run_id"] == RUN_ID
    assert isinstance(called["repository"], _CandidateRepository)


def test_historical_discovery_does_not_create_post_trade_candidate(
    monkeypatch,
    tmp_path,
) -> None:
    payload = tmp_path / "observations.json"
    payload.write_text(
        '[{"outcome":"win"},{"outcome":"loss"}]',
        encoding="utf-8",
    )
    args = _args("historical_discovery")
    args.input_json = str(payload)

    monkeypatch.setattr(script, "get_settings", lambda: _Settings())
    monkeypatch.setattr(
        script,
        "PostgresLearningAnalysisRepository",
        _LearningRepository,
    )
    monkeypatch.setattr(
        script,
        "analyze_learning_observations",
        lambda observations, **kwargs: _analysis(
            "historical_discovery"
        ),
    )

    async def should_not_run(**kwargs):
        raise AssertionError(
            "historical analysis must not create post_trade candidate"
        )

    monkeypatch.setattr(
        script,
        "create_post_trade_candidate_from_analysis",
        should_not_run,
    )

    result = asyncio.run(script.run(args))

    assert result["run_id"] == str(RUN_ID)
    assert "post_trade_candidate" not in result
