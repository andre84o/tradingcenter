from __future__ import annotations

import asyncio
from datetime import datetime, timezone
from decimal import Decimal
from uuid import UUID

import app.services.paper_learning_analysis as paper_analysis


class _Repository:
    def __init__(
        self,
        *,
        existing: bool = False,
        created: bool = True,
    ) -> None:
        self.existing = existing
        self.created = created
        self.saved: list[dict] = []
        self.lookup_fingerprints: list[str] = []
        self.observations = [
            {
                "id": UUID("aaaaaaaa-aaaa-4aaa-8aaa-aaaaaaaaaaaa"),
                "closed_at": datetime(
                    2026,
                    10,
                    7,
                    20,
                    0,
                    tzinfo=timezone.utc,
                ),
                "outcome": "win",
                "net_return_pct": Decimal("1.2"),
                "entry_strategy_score": Decimal("0.8"),
            },
            {
                "id": UUID("bbbbbbbb-bbbb-4bbb-8bbb-bbbbbbbbbbbb"),
                "closed_at": datetime(
                    2026,
                    10,
                    7,
                    21,
                    0,
                    tzinfo=timezone.utc,
                ),
                "outcome": "loss",
                "net_return_pct": Decimal("-0.6"),
                "entry_strategy_score": Decimal("0.4"),
            },
        ]

    async def get_paper_analysis_targets(self):
        return [{"lineage": "momentum-day", "symbol": "BTC/USD"}]

    async def get_paper_observations(self, **kwargs):
        assert kwargs == {
            "lineage": "momentum-day",
            "symbol": "BTC/USD",
        }
        return list(self.observations)

    async def get_paper_analysis_run_by_dataset(self, **kwargs):
        self.lookup_fingerprints.append(kwargs["dataset_fingerprint"])
        return (
            "cccccccc-cccc-4ccc-8ccc-cccccccccccc"
            if self.existing
            else None
        )

    async def save_analysis_run_with_status(self, **kwargs):
        self.saved.append(kwargs)
        return (
            "dddddddd-dddd-4ddd-8ddd-dddddddddddd",
            self.created,
        )


def test_dataset_fingerprint_is_order_and_key_order_stable() -> None:
    repository = _Repository()
    rows = repository.observations

    first = paper_analysis.paper_analysis_dataset_fingerprint(rows)
    reordered = [
        dict(reversed(list(rows[1].items()))),
        dict(reversed(list(rows[0].items()))),
    ]
    second = paper_analysis.paper_analysis_dataset_fingerprint(
        reordered
    )

    assert first == second
    assert len(first) == 64


def test_auto_paper_analysis_persists_new_dataset_without_candidate(
    monkeypatch,
) -> None:
    repository = _Repository()
    analyzed: list[dict] = []

    def fake_analyzer(observations, **kwargs):
        analyzed.append(
            {
                "observations": observations,
                **kwargs,
            }
        )
        return {
            "analyzer_version": paper_analysis.ANALYZER_VERSION,
            "analysis_policy_version": (
                paper_analysis.ANALYSIS_POLICY_VERSION
            ),
            "feature_registry_version": (
                paper_analysis.FEATURE_REGISTRY_VERSION
            ),
            "strategy_version": "weighted_signal_v1",
            "data_source": "paper",
            "lineage": "momentum-day",
            "symbol": "BTC/USD",
            "observation_start": None,
            "observation_end": None,
            "sample_size": 2,
            "features_tested": 0,
            "comparisons_performed": 0,
            "multiple_comparisons_method": "none_v1",
            "evidence_quality": "weak",
            "feature_findings": [],
        }

    monkeypatch.setattr(
        paper_analysis,
        "analyze_learning_observations",
        fake_analyzer,
    )

    result = asyncio.run(
        paper_analysis.run_auto_paper_learning_analyses(
            repository=repository
        )
    )

    assert result == {
        "created": 1,
        "reused": 0,
        "skipped": 0,
        "errors": 0,
        "evolution_queued": 0,
        "evolution_skipped": 0,
        "evolution_errors": 0,
    }
    assert len(analyzed) == 1
    assert len(repository.saved) == 1
    saved = repository.saved[0]
    assert saved["dataset_fingerprint"] == (
        repository.lookup_fingerprints[0]
    )
    assert saved["config_snapshot"]["candidate_creation"] == (
        "disabled"
    )
    assert saved["result"]["runtime_automation"][
        "candidate_creation_allowed"
    ] is False


def test_auto_paper_analysis_reuses_existing_dataset(
    monkeypatch,
) -> None:
    repository = _Repository(existing=True)

    def should_not_analyze(*args, **kwargs):
        raise AssertionError("unchanged dataset must not be reanalyzed")

    monkeypatch.setattr(
        paper_analysis,
        "analyze_learning_observations",
        should_not_analyze,
    )

    result = asyncio.run(
        paper_analysis.run_auto_paper_learning_analyses(
            repository=repository
        )
    )

    assert result["created"] == 0
    assert result["reused"] == 1
    assert repository.saved == []


def test_auto_paper_analysis_handles_duplicate_insert_race(
    monkeypatch,
) -> None:
    repository = _Repository(created=False)

    monkeypatch.setattr(
        paper_analysis,
        "analyze_learning_observations",
        lambda observations, **kwargs: {
            "analyzer_version": paper_analysis.ANALYZER_VERSION,
            "analysis_policy_version": (
                paper_analysis.ANALYSIS_POLICY_VERSION
            ),
            "feature_registry_version": (
                paper_analysis.FEATURE_REGISTRY_VERSION
            ),
            "strategy_version": "weighted_signal_v1",
            "data_source": "paper",
            "lineage": kwargs["lineage"],
            "symbol": kwargs["symbol"],
            "observation_start": None,
            "observation_end": None,
            "sample_size": len(observations),
            "features_tested": 0,
            "comparisons_performed": 0,
            "multiple_comparisons_method": "none_v1",
            "evidence_quality": "weak",
            "feature_findings": [],
        },
    )

    result = asyncio.run(
        paper_analysis.run_auto_paper_learning_analyses(
            repository=repository
        )
    )

    assert result["created"] == 0
    assert result["reused"] == 1
    assert result["errors"] == 0
