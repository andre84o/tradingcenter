from __future__ import annotations

import asyncio
import os
from copy import deepcopy
from datetime import datetime, timezone
from uuid import uuid4

import pytest

from app.services.knowledge_bank import (
    OBSERVED,
    canonical_fingerprint,
)
from app.services.knowledge_paper_shadow import (
    build_shadow_result_items,
)
from app.services.knowledge_paper_trades import (
    build_paper_trade_items,
)
from app.services.knowledge_repository import (
    PostgresKnowledgeRepository,
)
from app.services.market_regime import classify_point_in_time_regime


DATABASE_URL = os.getenv("TEST_DATABASE_URL")


def _paper_row(
    *,
    row_id: str,
    outcome: str,
    economic_pnl: str,
    regime: dict | None = None,
    strategy_version_id: str | None = None,
    strategy_version: str | None = None,
    genome_fingerprint: str | None = None,
) -> dict:
    return {
        "id": row_id,
        "closing_trade_id": f"closing-{row_id}",
        "agent_id": f"agent-{row_id}",
        "lineage": "momentum-day",
        "symbol": "BTC/USD",
        "opened_at": "2026-10-01T10:00:00+00:00",
        "closed_at": "2026-10-01T11:00:00+00:00",
        "holding_minutes": 60,
        "net_trade_pnl_usd": economic_pnl,
        "net_return_pct": "1.25" if outcome == "win" else "-0.50",
        "raw_return_pct": "1.50" if outcome == "win" else "-0.25",
        "benchmark_return_pct": (
            "0.75" if outcome == "win" else "-0.10"
        ),
        "excess_return_pct": (
            "0.50" if outcome == "win" else "-0.40"
        ),
        "return_attribution_available": True,
        "return_attribution_version": "trade-outcome-attribution-v1",
        "cost_drag_attribution_available": True,
        "cost_drag_attribution_version": "cost-drag-attribution-v1",
        "market_reference_return_pct": (
            "1.60" if outcome == "win" else "-0.15"
        ),
        "slippage_drag_pct": "0.10",
        "fee_drag_pct": "0.25",
        "ai_drag_pct": "0.05",
        "economic_return_pct": (
            "1.20" if outcome == "win" else "-0.55"
        ),
        "total_friction_pct": "0.40",
        "exchange_fee_usd": "0.10",
        "slippage_cost_usd": "0.05",
        "mfe_pct": "2.0",
        "mae_pct": "0.75",
        "outcome": outcome,
        "entry_market_regime": regime or {},
        "entry_genome": {
            "lineage": "momentum-day",
            "strategy_type": "weighted_signal_v1",
        },
        "entry_strategy_version_id": strategy_version_id,
        "entry_strategy_version": strategy_version,
        "entry_genome_fingerprint": genome_fingerprint,
        "exit_reason": "test",
        "entry_ai_cost_usd": "0.02",
        "ai_cost_scope": "entry_cycles_only",
        "economic_pnl_after_entry_ai_cost_usd": economic_pnl,
        "lifecycle_r": "1.5",
        "lifecycle_metric_version": "lifecycle-r-v1",
        "lifecycle_evidence_reliable": True,
        "lifecycle_evidence_block_reason": None,
    }


def test_paper_trade_snapshot_builds_aggregate_and_regime_items():
    runtime_regime = classify_point_in_time_regime(
        {
            15: {
                "bias": "bullish",
                "close_price": "100",
                "atr_14": "1",
                "volatility_20_pct": "1.20",
                "momentum_10_pct": "1.0",
            },
            60: {
                "bias": "bullish",
                "close_price": "100",
                "atr_14": "1",
                "volatility_20_pct": "0.80",
                "momentum_10_pct": "1.0",
            },
            240: {
                "bias": "bullish",
                "close_price": "100",
                "atr_14": "1",
                "volatility_20_pct": "0.20",
                "momentum_10_pct": "1.0",
            },
            1440: {
                "bias": "bullish",
                "close_price": "100",
                "atr_14": "1",
                "volatility_20_pct": "0.10",
                "momentum_10_pct": "1.0",
            },
        }
    )
    rows = [
        _paper_row(
            row_id="1",
            outcome="win",
            economic_pnl="10",
            regime=runtime_regime,
            genome_fingerprint="a" * 64,
        ),
        _paper_row(
            row_id="2",
            outcome="loss",
            economic_pnl="-2",
            regime=runtime_regime,
            genome_fingerprint="a" * 64,
        ),
    ]

    source_id, source_fingerprint, run_key, items = (
        build_paper_trade_items(
            lineage="momentum-day",
            symbol="BTC/USD",
            rows=rows,
        )
    )

    assert source_id == "paper-trades:momentum-day:BTC/USD"
    assert len(source_fingerprint) == 64
    assert len(run_key) == 64
    assert len(items) == 2

    overall = items[0]
    assert overall["knowledge_type"] == (
        "PAPER_TRADE_FORWARD_SUMMARY"
    )
    assert overall["evidence_state"] == OBSERVED
    assert overall["evidence_type"] == "paper_forward"
    assert overall["effect_direction"] == "positive"
    assert overall["sample_size"] == 2
    assert overall["metrics"]["wins"] == 1
    assert overall["metrics"]["losses"] == 1
    assert overall["metrics"]["return_attribution_count"] == 2
    assert overall["metrics"][
        "return_attribution_coverage_pct"
    ] == "100.00000000"
    assert overall["metrics"]["mean_raw_return_pct"] == "0.62500000"
    assert overall["metrics"][
        "mean_benchmark_return_pct"
    ] == "0.32500000"
    assert overall["metrics"]["mean_excess_return_pct"] == "0.05000000"
    assert overall["metrics"]["positive_excess_rate_pct"] == "50.00000000"
    assert overall["metrics"][
        "cost_drag_attribution_version"
    ] == "cost-drag-attribution-v1"
    assert overall["metrics"]["cost_drag_attribution_count"] == 2
    assert overall["metrics"][
        "cost_drag_attribution_coverage_pct"
    ] == "100.00000000"
    assert overall["metrics"][
        "mean_market_reference_return_pct"
    ] == "0.72500000"
    assert overall["metrics"][
        "mean_slippage_drag_pct"
    ] == "0.10000000"
    assert overall["metrics"]["mean_fee_drag_pct"] == "0.25000000"
    assert overall["metrics"]["mean_ai_drag_pct"] == "0.05000000"
    assert overall["metrics"][
        "mean_economic_return_pct"
    ] == "0.32500000"
    assert overall["metrics"][
        "mean_total_friction_pct"
    ] == "0.40000000"
    assert overall["metrics"][
        "total_economic_pnl_after_entry_ai_cost_usd"
    ] == "8.00000000"

    regime = items[1]
    assert regime["regime_scope"] == [
        "trend:trend_up",
        "volatility:expanded",
    ]
    assert regime["sample_size"] == 2


def test_paper_trade_snapshot_separates_strategy_identities():
    version_id = "11111111-1111-4111-8111-111111111111"
    rows = [
        _paper_row(
            row_id="1",
            outcome="win",
            economic_pnl="2",
            strategy_version_id=version_id,
            strategy_version="v1",
            genome_fingerprint="a" * 64,
        ),
        _paper_row(
            row_id="2",
            outcome="loss",
            economic_pnl="-1",
            genome_fingerprint="b" * 64,
        ),
    ]

    _, _, _, items = build_paper_trade_items(
        lineage="momentum-day",
        symbol="BTC/USD",
        rows=rows,
    )

    aggregates = [
        item
        for item in items
        if item["knowledge_type"] == "PAPER_TRADE_FORWARD_SUMMARY"
    ]
    assert len(aggregates) == 2
    assert {
        item["strategy_version_id"]
        for item in aggregates
    } == {version_id, None}
    assert len(
        {
            item["subject"]["strategy_identity_key"]
            for item in aggregates
        }
    ) == 2


def test_paper_snapshot_fingerprint_changes_when_trade_set_changes():
    first = [
        _paper_row(
            row_id="1",
            outcome="win",
            economic_pnl="10",
        )
    ]
    second = [
        *deepcopy(first),
        _paper_row(
            row_id="2",
            outcome="loss",
            economic_pnl="-1",
        ),
    ]

    _, first_fingerprint, _, _ = build_paper_trade_items(
        lineage="momentum-day",
        symbol="BTC/USD",
        rows=first,
    )
    _, second_fingerprint, _, _ = build_paper_trade_items(
        lineage="momentum-day",
        symbol="BTC/USD",
        rows=second,
    )

    assert first_fingerprint != second_fingerprint


def _shadow_result() -> dict:
    return {
        "id": 9,
        "paper_shadow_run_id": (
            "11111111-1111-4111-8111-111111111111"
        ),
        "evaluator_version": "paper-shadow-signal-quality-v1",
        "observation_start": "2026-10-01T10:00:00+00:00",
        "observation_end": "2026-10-01T12:00:00+00:00",
        "champion_metrics": {
            "mean_action_quality_pct": "0.10",
        },
        "challenger_metrics": {
            "mean_action_quality_pct": "0.30",
        },
        "comparison_metrics": {
            "observation_count": 192,
            "mean_action_quality_delta_pct": "0.20",
            "positive_action_rate_delta_pct": "3.00",
            "descriptive_only": True,
            "promotion_authority": False,
            "automatic_winner_selection": False,
        },
        "provenance": {"descriptive_only": True},
        "challenger_id": (
            "22222222-2222-4222-8222-222222222222"
        ),
        "execution_authority": False,
        "shadow_config_snapshot": {},
        "shadow_run_provenance": {},
        "champion_strategy_version_id": (
            "33333333-3333-4333-8333-333333333333"
        ),
        "challenger_strategy_version_id": (
            "44444444-4444-4444-8444-444444444444"
        ),
        "challenger_lineage": "momentum-day-v2",
        "challenger_strategy_version": "v2",
        "challenger_strategy_type": "weighted_signal_v1",
        "champion_lineage": "momentum-day",
        "champion_strategy_version": "v1",
        "champion_strategy_type": "weighted_signal_v1",
        "observation_count": 192,
        "symbols": ["BTC/USD", "ETH/USD"],
    }


def test_shadow_result_projects_descriptive_forward_evidence():
    fingerprint, run_key, items = build_shadow_result_items(
        result=_shadow_result()
    )

    assert len(fingerprint) == 64
    assert len(run_key) == 64
    assert len(items) == 1
    item = items[0]
    assert item["evidence_state"] == OBSERVED
    assert item["evidence_type"] == "shadow_forward"
    assert item["effect_direction"] == "positive"
    assert item["sample_size"] == 192
    assert item["symbol_scope"] == ["BTC/USD", "ETH/USD"]
    assert item["strategy_version"] == "v2"
    assert item["claim"]["descriptive_only"] is True


def test_shadow_result_fails_closed_on_authority():
    row = _shadow_result()
    row["comparison_metrics"]["promotion_authority"] = True

    with pytest.raises(
        ValueError,
        match="promotion authority",
    ):
        build_shadow_result_items(result=row)


@pytest.mark.skipif(
    not DATABASE_URL,
    reason="TEST_DATABASE_URL is not configured",
)
def test_snapshot_projection_supersedes_previous_snapshot():
    asyncio.run(_exercise_snapshot_supersession())


async def _exercise_snapshot_supersession() -> None:
    assert DATABASE_URL is not None
    repository = PostgresKnowledgeRepository(
        database_url=DATABASE_URL
    )
    source_id = f"ci-paper-snapshot:{uuid4()}"
    subject_key = f"ci-paper-subject:{uuid4()}"

    def item(
        *,
        fingerprint: str,
        trade_count: int,
    ) -> dict:
        subject = {"kind": "ci-paper-snapshot"}
        claim = {
            "predicate": "ci-paper-forward",
            "trade_count": trade_count,
        }
        scope = {
            "symbols": ["BTC/USD"],
            "timeframes": [],
            "regimes": [],
            "lineage": "ci",
            "strategy_version": None,
        }
        return {
            "knowledge_type": "CI_PAPER_FORWARD",
            "subject_key": subject_key,
            "subject": subject,
            "claim": claim,
            "scope": scope,
            "symbol_scope": ["BTC/USD"],
            "timeframe_scope": [],
            "regime_scope": [],
            "lineage": "ci",
            "strategy_version": None,
            "strategy_version_id": None,
            "evidence_state": "OBSERVED",
            "evidence_type": "paper_forward",
            "effect_direction": "positive",
            "evidence_quality": "unknown",
            "sample_size": trade_count,
            "metrics": {"trade_count": trade_count},
            "evidence_period_start": datetime.now(timezone.utc),
            "evidence_period_end": datetime.now(timezone.utc),
            "source_kind": "ci_paper_snapshot",
            "source_id": source_id,
            "source_fingerprint": fingerprint,
            "claim_fingerprint": canonical_fingerprint(
                {
                    "subject_key": subject_key,
                    "trade_count": trade_count,
                }
            ),
            "projector_name": "ci-paper-forward",
            "projector_version": "v1",
            "provenance": {"test": True},
        }

    first_fingerprint = canonical_fingerprint(
        {"snapshot": "first", "source_id": source_id}
    )
    second_fingerprint = canonical_fingerprint(
        {"snapshot": "second", "source_id": source_id}
    )
    first_run_key = canonical_fingerprint(
        {"run": "first", "source_id": source_id}
    )
    second_run_key = canonical_fingerprint(
        {"run": "second", "source_id": source_id}
    )

    await repository.project_snapshot_items(
        run_key=first_run_key,
        projector_name="ci-paper-forward",
        projector_version="v1",
        source_kind="ci_paper_snapshot",
        source_id=source_id,
        source_fingerprint=first_fingerprint,
        items=[
            item(
                fingerprint=first_fingerprint,
                trade_count=1,
            )
        ],
    )
    second = await repository.project_snapshot_items(
        run_key=second_run_key,
        projector_name="ci-paper-forward",
        projector_version="v1",
        source_kind="ci_paper_snapshot",
        source_id=source_id,
        source_fingerprint=second_fingerprint,
        items=[
            item(
                fingerprint=second_fingerprint,
                trade_count=2,
            )
        ],
    )

    assert second["superseded_item_count"] == 1

    current = await repository.list_items(
        subject_key=subject_key,
        include_superseded=False,
    )
    history = await repository.list_items(
        subject_key=subject_key,
        include_superseded=True,
    )

    assert len(current) == 1
    assert current[0]["sample_size"] == 2
    assert len(history) == 2


@pytest.mark.skipif(
    not DATABASE_URL,
    reason="TEST_DATABASE_URL is not configured",
)
def test_snapshot_projection_supersedes_changed_subject_key():
    asyncio.run(_exercise_snapshot_subject_key_supersession())


async def _exercise_snapshot_subject_key_supersession() -> None:
    assert DATABASE_URL is not None
    repository = PostgresKnowledgeRepository(
        database_url=DATABASE_URL
    )
    source_id = f"ci-paper-snapshot-subject-change:{uuid4()}"
    old_subject_key = f"ci-paper-subject-v1:{uuid4()}"
    new_subject_key = f"ci-paper-subject-v2:{uuid4()}"

    def item(
        *,
        fingerprint: str,
        subject_key: str,
        trade_count: int,
        projector_version: str,
    ) -> dict:
        subject = {"kind": "ci-paper-snapshot"}
        claim = {
            "predicate": "ci-paper-forward",
            "trade_count": trade_count,
        }
        scope = {
            "symbols": ["BTC/USD"],
            "timeframes": [],
            "regimes": [],
            "lineage": "ci",
            "strategy_version": None,
        }
        return {
            "knowledge_type": "CI_PAPER_FORWARD",
            "subject_key": subject_key,
            "subject": subject,
            "claim": claim,
            "scope": scope,
            "symbol_scope": ["BTC/USD"],
            "timeframe_scope": [],
            "regime_scope": [],
            "lineage": "ci",
            "strategy_version": None,
            "strategy_version_id": None,
            "evidence_state": "OBSERVED",
            "evidence_type": "paper_forward",
            "effect_direction": "positive",
            "evidence_quality": "unknown",
            "sample_size": trade_count,
            "metrics": {"trade_count": trade_count},
            "evidence_period_start": datetime.now(timezone.utc),
            "evidence_period_end": datetime.now(timezone.utc),
            "source_kind": "ci_paper_snapshot",
            "source_id": source_id,
            "source_fingerprint": fingerprint,
            "claim_fingerprint": canonical_fingerprint(
                {
                    "subject_key": subject_key,
                    "trade_count": trade_count,
                }
            ),
            "projector_name": "ci-paper-forward",
            "projector_version": projector_version,
            "provenance": {"test": True},
        }

    first_fingerprint = canonical_fingerprint(
        {"snapshot": "subject-v1", "source_id": source_id}
    )
    second_fingerprint = canonical_fingerprint(
        {"snapshot": "subject-v2", "source_id": source_id}
    )

    await repository.project_snapshot_items(
        run_key=canonical_fingerprint(
            {"run": "subject-v1", "source_id": source_id}
        ),
        projector_name="ci-paper-forward",
        projector_version="v1",
        source_kind="ci_paper_snapshot",
        source_id=source_id,
        source_fingerprint=first_fingerprint,
        items=[
            item(
                fingerprint=first_fingerprint,
                subject_key=old_subject_key,
                trade_count=1,
                projector_version="v1",
            )
        ],
    )
    second = await repository.project_snapshot_items(
        run_key=canonical_fingerprint(
            {"run": "subject-v2", "source_id": source_id}
        ),
        projector_name="ci-paper-forward",
        projector_version="v2",
        source_kind="ci_paper_snapshot",
        source_id=source_id,
        source_fingerprint=second_fingerprint,
        items=[
            item(
                fingerprint=second_fingerprint,
                subject_key=new_subject_key,
                trade_count=2,
                projector_version="v2",
            )
        ],
    )

    assert second["superseded_item_count"] == 1

    old_current = await repository.list_items(
        subject_key=old_subject_key,
        include_superseded=False,
    )
    old_history = await repository.list_items(
        subject_key=old_subject_key,
        include_superseded=True,
    )
    new_current = await repository.list_items(
        subject_key=new_subject_key,
        include_superseded=False,
    )

    assert old_current == []
    assert len(old_history) == 1
    assert len(new_current) == 1
    assert new_current[0]["sample_size"] == 2


def test_paper_knowledge_effect_direction_excludes_ai_spend():
    from app.services.knowledge_paper_trades import _effect_direction

    assert _effect_direction([
        {"net_trade_pnl_usd": "5",
         "economic_pnl_after_entry_ai_cost_usd": "-50"}
    ]) == "positive"
