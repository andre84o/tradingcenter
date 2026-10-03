import asyncio
from uuid import UUID

from app.services.evidence_policy import (
    EVIDENCE_POLICY_VERSION,
    evaluate_learning_evidence_policy,
)


PRIMARY_ID = UUID("11111111-1111-4111-8111-111111111111")
BTC_REPLICATION_ID = UUID(
    "22222222-2222-4222-8222-222222222222"
)
ETH_ID = UUID("33333333-3333-4333-8333-333333333333")


def _run(
    *,
    run_id: UUID,
    symbol: str,
    experiment_id: str,
    evaluation_start: str = "2019-01-01T00:00:00+00:00",
    evaluation_end: str = "2022-01-01T00:00:00+00:00",
) -> dict:
    return {
        "id": run_id,
        "analyzer_version": "learning-analyzer-v1",
        "analysis_policy_version": "descriptive-v1",
        "feature_registry_version": "decision-features-v1",
        "strategy_version": "trend-pullback-v1",
        "data_source": "historical_validation",
        "lineage": "trend-pullback-v1",
        "symbol": symbol,
        "sample_size": 32,
        "windows_observed": 17,
        "comparisons_performed": 16,
        "multiple_comparisons_method": "none_v1",
        "evidence_quality": "weak",
        "research_experiment_id": experiment_id,
        "research_evaluation_start": evaluation_start,
        "research_evaluation_end": evaluation_end,
        "result_json": {
            "regimes_observed": ["transition", "trend_up"],
            "volatility_regimes_observed": [
                "compressed",
                "expanded",
                "normal",
            ],
        },
    }


def _finding(
    *,
    run_id: UUID,
    direction: str = "higher_in_wins",
) -> dict:
    return {
        "id": 1,
        "run_id": run_id,
        "feature_name": "timeframe_score_5m",
        "status": "unscored",
        "winner_samples": 13,
        "loser_samples": 19,
        "effect_size": "0.75235344",
        "direction": direction,
        "direction_consistency": "0.66666667",
        "partitions_observed": 6,
    }


class _LearningRepository:
    def __init__(
        self,
        *,
        peers: list[dict] | None = None,
        primary_findings: list[dict] | None = None,
        peer_directions: dict[UUID, str] | None = None,
    ) -> None:
        self.primary = _run(
            run_id=PRIMARY_ID,
            symbol="BTC/USD",
            experiment_id="aaaaaaaa-aaaa-4aaa-8aaa-aaaaaaaaaaaa",
        )
        self.peers = peers or []
        self.primary_findings = (
            primary_findings
            if primary_findings is not None
            else [_finding(run_id=PRIMARY_ID)]
        )
        self.peer_directions = peer_directions or {}

    async def get_analysis_run(self, *, run_id: UUID):
        return self.primary if run_id == PRIMARY_ID else None

    async def get_analysis_runs(self, **kwargs):
        assert kwargs["lineage"] == "trend-pullback-v1"
        assert kwargs["data_source"] == "historical_validation"
        return [self.primary, *self.peers]

    async def get_analysis_findings(self, *, run_id: UUID):
        if run_id == PRIMARY_ID:
            return self.primary_findings
        direction = self.peer_directions.get(
            run_id,
            "higher_in_wins",
        )
        return [_finding(run_id=run_id, direction=direction)]


def test_policy_defaults_to_not_enough_without_replication() -> None:
    result = asyncio.run(
        evaluate_learning_evidence_policy(
            learning_analysis_run_id=PRIMARY_ID,
            learning_repository=_LearningRepository(),
        )
    )

    assert result["evidence_policy_version"] == EVIDENCE_POLICY_VERSION
    assert result["status"] == "NOT_ENOUGH_EVIDENCE"
    codes = {
        item["code"]
        for item in result["result_json"]["reasons"]
    }
    assert "same_symbol_replication_missing" in codes
    assert "cross_symbol_confirmation_missing" in codes
    assert (
        result["policy_snapshot"]["numeric_thresholds"]["effect_size"]
        is None
    )
    assert (
        result["policy_snapshot"]["challenger_creation_authority"]
        is False
    )


def test_same_symbol_replication_alone_is_not_enough() -> None:
    btc_peer = _run(
        run_id=BTC_REPLICATION_ID,
        symbol="BTC/USD",
        experiment_id="bbbbbbbb-bbbb-4bbb-8bbb-bbbbbbbbbbbb",
        evaluation_start="2022-01-01T00:00:00+00:00",
        evaluation_end="2025-01-01T00:00:00+00:00",
    )
    result = asyncio.run(
        evaluate_learning_evidence_policy(
            learning_analysis_run_id=PRIMARY_ID,
            learning_repository=_LearningRepository(
                peers=[btc_peer]
            ),
        )
    )

    assert result["status"] == "NOT_ENOUGH_EVIDENCE"
    assert (
        result["result_json"]["metrics"][
            "same_symbol_replications"
        ]
        == 1
    )
    assert (
        result["result_json"]["metrics"][
            "cross_symbol_confirmations"
        ]
        == 0
    )


def test_replication_and_cross_symbol_direction_can_support() -> None:
    btc_peer = _run(
        run_id=BTC_REPLICATION_ID,
        symbol="BTC/USD",
        experiment_id="bbbbbbbb-bbbb-4bbb-8bbb-bbbbbbbbbbbb",
        evaluation_start="2022-01-01T00:00:00+00:00",
        evaluation_end="2025-01-01T00:00:00+00:00",
    )
    eth_peer = _run(
        run_id=ETH_ID,
        symbol="ETH/USD",
        experiment_id="cccccccc-cccc-4ccc-8ccc-cccccccccccc",
    )
    result = asyncio.run(
        evaluate_learning_evidence_policy(
            learning_analysis_run_id=PRIMARY_ID,
            learning_repository=_LearningRepository(
                peers=[btc_peer, eth_peer]
            ),
        )
    )

    assert result["status"] == "EVIDENCE_SUPPORTED"
    assert result["result_json"]["supported_features"] == [
        "timeframe_score_5m"
    ]
    assert (
        result["policy_snapshot"]["strategy_mutation_authority"]
        is False
    )
    assert result["policy_snapshot"]["paper_authority"] is False


def test_overlapping_same_symbol_period_is_not_replication() -> None:
    btc_peer = _run(
        run_id=BTC_REPLICATION_ID,
        symbol="BTC/USD",
        experiment_id="bbbbbbbb-bbbb-4bbb-8bbb-bbbbbbbbbbbb",
        evaluation_start="2020-01-01T00:00:00+00:00",
        evaluation_end="2023-01-01T00:00:00+00:00",
    )
    eth_peer = _run(
        run_id=ETH_ID,
        symbol="ETH/USD",
        experiment_id="cccccccc-cccc-4ccc-8ccc-cccccccccccc",
    )
    result = asyncio.run(
        evaluate_learning_evidence_policy(
            learning_analysis_run_id=PRIMARY_ID,
            learning_repository=_LearningRepository(
                peers=[btc_peer, eth_peer]
            ),
        )
    )

    assert result["status"] == "NOT_ENOUGH_EVIDENCE"
    metrics = result["result_json"]["metrics"]
    assert metrics["same_symbol_replication_candidates"] == 1
    assert metrics["same_symbol_replications"] == 0
    assert metrics["same_symbol_overlap_rejections"] == 1
    codes = {
        item["code"]
        for item in result["result_json"]["reasons"]
    }
    assert "same_symbol_replication_period_overlap" in codes


def test_cross_symbol_opposite_direction_does_not_support() -> None:
    btc_peer = _run(
        run_id=BTC_REPLICATION_ID,
        symbol="BTC/USD",
        experiment_id="bbbbbbbb-bbbb-4bbb-8bbb-bbbbbbbbbbbb",
        evaluation_start="2022-01-01T00:00:00+00:00",
        evaluation_end="2025-01-01T00:00:00+00:00",
    )
    eth_peer = _run(
        run_id=ETH_ID,
        symbol="ETH/USD",
        experiment_id="cccccccc-cccc-4ccc-8ccc-cccccccccccc",
    )
    result = asyncio.run(
        evaluate_learning_evidence_policy(
            learning_analysis_run_id=PRIMARY_ID,
            learning_repository=_LearningRepository(
                peers=[btc_peer, eth_peer],
                peer_directions={
                    ETH_ID: "lower_in_wins",
                },
            ),
        )
    )

    assert result["status"] == "NOT_ENOUGH_EVIDENCE"
    codes = {
        item["code"]
        for item in result["result_json"]["reasons"]
    }
    assert "replicated_feature_direction_missing" in codes


def test_no_comparable_findings_is_data_quality_blocked() -> None:
    result = asyncio.run(
        evaluate_learning_evidence_policy(
            learning_analysis_run_id=PRIMARY_ID,
            learning_repository=_LearningRepository(
                primary_findings=[]
            ),
        )
    )

    assert result["status"] == "DATA_QUALITY_BLOCKED"
    codes = {
        item["code"]
        for item in result["result_json"]["reasons"]
    }
    assert "comparable_findings_missing" in codes
