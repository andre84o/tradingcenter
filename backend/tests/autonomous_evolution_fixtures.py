"""Deterministic fixtures for Autonomous Strategy Evolution tests.

No history is loaded and no walk-forward is executed: summaries are shaped
exactly like the canonical walk-forward summary so the real comparison,
eligibility, readiness and Promotion Gate code paths are exercised.
"""

from __future__ import annotations

from copy import deepcopy
from decimal import Decimal
from typing import Any
from uuid import uuid4

from app.services.knowledge_bank import canonical_fingerprint


REGIMES = (
    ("bull", "normal"),
    ("bear", "high"),
    ("range", "normal"),
)


def walk_forward_summary(
    *,
    returns: list[str],
    trades_per_window: int = 4,
    start_index: int = 0,
    regimes: tuple[tuple[str, str], ...] = REGIMES,
    worst_drawdown: str = "6",
) -> dict[str, Any]:
    windows = []
    for offset, value in enumerate(returns):
        index = start_index + offset
        trend, volatility = regimes[offset % len(regimes)]
        windows.append(
            {
                "window": {
                    "index": index,
                    "train_start": f"2020-{1 + index % 12:02d}-01",
                    "train_end": f"2021-{1 + index % 12:02d}-01",
                    "test_start": f"2021-{1 + index % 12:02d}-02",
                    "test_end": f"2021-{1 + index % 12:02d}-28",
                    "purge_minutes": 1440,
                    "embargo_minutes": 10080,
                },
                "strategy": {
                    "return_pct": value,
                    "trade_count": trades_per_window,
                    "max_drawdown_pct": "3",
                },
                "benchmarks": {
                    "buy_and_hold": {"return_pct": "-1"},
                    "sma_trend": {"return_pct": "-0.5"},
                },
                "regime": {
                    "trend_regime": trend,
                    "volatility_regime": volatility,
                },
            }
        )
    values = [Decimal(item) for item in returns]
    mean = sum(values, Decimal("0")) / Decimal(len(values))
    regime_breakdown: dict[str, Any] = {}
    for item in windows:
        key = (
            f"{item['regime']['trend_regime']}:"
            f"{item['regime']['volatility_regime']}"
        )
        regime_breakdown.setdefault(key, {"windows": 0})
        regime_breakdown[key]["windows"] += 1
    return {
        "window_count": len(windows),
        "strategy": {
            "trade_count": trades_per_window * len(windows),
            "mean_return_pct": str(mean),
            "worst_max_drawdown_pct": worst_drawdown,
            "positive_windows": sum(1 for v in values if v > 0),
            "net_pnl_usd": str(mean * Decimal(len(values))),
            "total_execution_cost_usd": "1.5",
            "worst_window_return_pct": str(min(values)),
        },
        "paired_deltas": {
            "strategy_minus_buy_and_hold_mean_pct": str(mean + 1),
            "strategy_minus_sma_trend_mean_pct": str(mean + Decimal("0.5")),
            "strategy_beats_buy_and_hold_windows": len(values),
            "strategy_beats_sma_trend_windows": len(values),
        },
        "regime_breakdown": regime_breakdown,
        "windows": windows,
    }


class FakeResearchResultsRepository:
    """In-memory stand-in for experiment fingerprint idempotency."""

    def __init__(self) -> None:
        self.experiments: dict[str, dict[str, Any]] = {}
        self.locks: list[str] = []

    def experiment_execution_lock(self, *, fingerprint: str):
        repository = self

        class _Lease:
            acquired = True

            def __init__(self) -> None:
                self.fingerprint = fingerprint

        class _Context:
            async def __aenter__(self):
                repository.locks.append(fingerprint)
                return _Lease()

            async def __aexit__(self, *args):
                return False

        return _Context()

    async def create_idempotent_experiment_locked(self, *, lease, plan):
        fingerprint = plan["experiment_fingerprint"]
        existing = self.experiments.get(fingerprint)
        if existing is not None:
            return existing, False
        row = {
            "id": str(uuid4()),
            "status": "running",
            "config_snapshot": deepcopy(plan["config_snapshot"]),
            "plan": deepcopy(plan),
        }
        self.experiments[fingerprint] = row
        return row, True

    async def assert_execution_lease_alive(self, *, lease):
        return None

    def complete(self, fingerprint: str, summary: dict[str, Any]) -> None:
        self.experiments[fingerprint]["status"] = "completed"
        self.experiments[fingerprint]["summary"] = deepcopy(summary)


def genome_returns_executor(
    *,
    research_repository: FakeResearchResultsRepository,
    returns_for: Any,
    calls: list[dict[str, Any]],
):
    """Executor returning summaries chosen by (genome, symbol, period)."""

    async def executor(**kwargs: Any) -> dict[str, Any]:
        calls.append(
            {
                "symbol": kwargs["symbol"],
                "genome_fingerprint": canonical_fingerprint(
                    kwargs["genome"]
                ),
                "evaluation_start": kwargs["evaluation_start"],
                "backtest_mode": kwargs["backtest_mode"],
                "selection_trial_count": kwargs.get(
                    "selection_trial_count"
                ),
                "purge_minutes": kwargs["purge_minutes"],
                "embargo_days": kwargs["embargo_days"],
            }
        )
        summary = returns_for(
            genome=kwargs["genome"],
            symbol=kwargs["symbol"],
            evaluation_start=kwargs["evaluation_start"],
        )
        for fingerprint, row in research_repository.experiments.items():
            if str(row["id"]) == str(kwargs["research_experiment_id"]):
                research_repository.complete(fingerprint, summary)
        return {"summary": summary}

    return executor


def robust_finding(
    feature: str,
    *,
    direction: str = "higher_in_wins",
    rank_ic: str = "0.42",
) -> dict[str, Any]:
    return {
        "feature": feature,
        "status": "unscored",
        "winner_samples": 20,
        "loser_samples": 18,
        "winner_mean": "0.4",
        "loser_mean": "0.3",
        "effect_size": "0.55" if direction == "higher_in_wins" else "-0.55",
        "direction": direction,
        "direction_consistency": "0.75",
        "partitions_observed": 3,
        "effectiveness": {
            "status": "available",
            "rank_ic": rank_ic,
            "partition_ic_count": 3,
            "partition_sign_consistency": "1",
        },
    }


def paper_analysis(
    *,
    lineage: str = "momentum-day",
    findings: list[dict[str, Any]] | None = None,
    sample_size: int = 40,
) -> dict[str, Any]:
    return {
        "analyzer_version": "learning-analyzer-v1.3",
        "analysis_policy_version": "descriptive-v1",
        "feature_registry_version": "decision-features-v1",
        "data_source": "paper",
        "lineage": lineage,
        "symbol": "BTC/USD",
        "strategy_version": lineage,
        "sample_size": sample_size,
        "winner_count": 20,
        "loser_count": 18,
        "features_tested": 20,
        "comparisons_performed": 18,
        "multiple_comparisons_method": "none_v1",
        "evidence_quality": "weak",
        "feature_findings": findings or [],
    }


def paper_observations(
    genome: dict[str, Any],
    *,
    count: int = 40,
    diluted: bool = True,
) -> list[dict[str, Any]]:
    rows = []
    for index in range(count):
        rows.append(
            {
                "id": f"obs-{index}",
                "entry_genome": {**deepcopy(genome), "agent_metadata": 1},
                "entry_strategy_snapshot": {
                    "score_normalization_policy": "legacy-retained-v1",
                    "score_contribution_available": {
                        "quant": True,
                        "news": True,
                        "macro": not diluted,
                        "chief": not diluted,
                    },
                    "score_denominator_components": {
                        "quant": 1.5,
                        "news": 0.5,
                        "macro": 0.3,
                        "chief": 0.9,
                    },
                },
            }
        )
    return rows
