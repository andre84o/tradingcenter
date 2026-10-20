import asyncio
import json
import os
from decimal import Decimal
from uuid import uuid4

import pytest

from app.services.knowledge_historical_validation import (
    build_historical_validation_items,
)
from app.services.knowledge_repository import PostgresKnowledgeRepository
from app.services.knowledge_strategy_recommendations import (
    KNOWLEDGE_RECOMMENDATIONS_VERSION,
    PostgresKnowledgeRecommendationReader,
    build_strategy_recommendations,
    exit_policy_kind,
    recommendations_snapshot,
)

V3_GENOME = {
    "lineage": "trend-following-1d",
    "strategy_type": "research_rule_spec_v1",
    "research_exit_policy": {
        "atr_trail": {"multiplier": 3, "period": 14},
    },
}
SEED_GENOME = {
    "lineage": "balanced-day",
    "strategy_type": "weighted_signal_v1",
    "weights": {"quant": 1.0, "news": 0.9, "macro": 0.7, "chief": 1.1},
}


def _row(**overrides):
    row = {
        "knowledge_item_id": "ki-btc",
        "lineage": "trend-following-1d",
        "symbol_scope": ["BTC/USD"],
        "sample_size": 87,
        "metrics": {
            "win_rate_pct": "46.0",
            "compound_strategy_return_pct": "112.4",
        },
        "genome": V3_GENOME,
    }
    row.update(overrides)
    return row


def test_exit_policy_kind() -> None:
    assert exit_policy_kind(V3_GENOME) == "ATR-trailing"
    assert exit_policy_kind({"research_exit_policy": {"trail_pct": 2}}) == (
        "percent-trailing"
    )
    assert exit_policy_kind(SEED_GENOME) is None
    assert exit_policy_kind(None) is None


def test_recommends_v3_atr_trailing_to_seed_agent() -> None:
    recommendations = build_strategy_recommendations(
        agent_genome=SEED_GENOME,
        evidence=[_row()],
    )
    assert recommendations == [
        {
            "recommendation": (
                "consider ATR-trailing from trend-following-1d "
                "(win_rate 46%, BTC/USD)"
            ),
            "exit_policy": "ATR-trailing",
            "source_lineage": "trend-following-1d",
            "symbol": "BTC/USD",
            "win_rate_pct": "46.0",
            "compound_return_pct": "112.4",
            "trade_count": 87,
            "knowledge_item_id": "ki-btc",
        }
    ]


@pytest.mark.parametrize(
    "agent_genome, row",
    [
        # Own lineage.
        (V3_GENOME, _row()),
        # Too few trades.
        (SEED_GENOME, _row(sample_size=29)),
        # Not profitable.
        (
            SEED_GENOME,
            _row(
                metrics={
                    "win_rate_pct": "70",
                    "compound_strategy_return_pct": "-1.0",
                }
            ),
        ),
        # Missing compound return.
        (SEED_GENOME, _row(metrics={"win_rate_pct": "70"})),
        # The agent already uses that exit.
        (
            {"lineage": "other", "research_exit_policy": {"atr_trail": {}}},
            _row(),
        ),
        # Validated strategy without a research exit policy.
        (SEED_GENOME, _row(genome={"lineage": "trend-following-1d"})),
    ],
)
def test_excluded_evidence(agent_genome, row) -> None:
    assert (
        build_strategy_recommendations(
            agent_genome=agent_genome, evidence=[row]
        )
        == []
    )


def test_newest_row_per_lineage_and_symbol_wins() -> None:
    newest_loss = _row(
        knowledge_item_id="ki-new",
        metrics={"win_rate_pct": "40", "compound_strategy_return_pct": "-3"},
    )
    older_gain = _row(knowledge_item_id="ki-old")
    eth = _row(knowledge_item_id="ki-eth", symbol_scope=["ETH/USD"])

    recommendations = build_strategy_recommendations(
        agent_genome=SEED_GENOME,
        evidence=[newest_loss, older_gain, eth],
    )
    assert [item["knowledge_item_id"] for item in recommendations] == [
        "ki-eth"
    ]


def test_snapshot_is_observational_and_fail_safe() -> None:
    available = recommendations_snapshot(
        agent_genome=SEED_GENOME, evidence=[_row()]
    )
    assert available["version"] == KNOWLEDGE_RECOMMENDATIONS_VERSION
    assert available["status"] == "available"
    assert available["evidence_rows"] == 1
    assert len(available["recommendations"]) == 1
    assert available["authority"] == {
        "decision_effect": "none_observational_v1",
        "genome_mutation_allowed": False,
        "risk_guard_mutation_allowed": False,
        "paper_mutation_allowed": False,
        "live_authority": False,
    }

    unavailable = recommendations_snapshot(
        agent_genome=SEED_GENOME,
        evidence=None,
        unavailable_reason="read_failed:OperationalError",
    )
    assert unavailable["status"] == "unavailable"
    assert unavailable["reason"] == "read_failed:OperationalError"
    assert unavailable["recommendations"] == []


DATABASE_URL = os.getenv("TEST_DATABASE_URL")


def _window(experiment_id: str, index: int, *, ret: str, trades: int, wins: int):
    return {
        "id": index,
        "experiment_id": experiment_id,
        "window_index": index,
        "train_start": f"2026-0{index}-01T00:00:00+00:00",
        "train_end": f"2026-0{index}-20T00:00:00+00:00",
        "test_start": f"2026-0{index}-21T00:00:00+00:00",
        "test_end": f"2026-0{index}-28T00:00:00+00:00",
        "embargo_end": f"2026-0{index}-29T00:00:00+00:00",
        "strategy_return_pct": Decimal(ret),
        "max_drawdown_pct": Decimal("3"),
        "trade_count": trades,
        "wins": wins,
        "losses": trades - wins,
        "win_rate_pct": None,
        "profit_factor": None,
        "buy_hold_return_pct": Decimal("1"),
        "buy_hold_max_drawdown_pct": Decimal("5"),
        "sma_return_pct": Decimal("0.5"),
        "sma_max_drawdown_pct": Decimal("2"),
        "strategy_minus_buy_hold_pct": Decimal(ret) - Decimal("1"),
        "strategy_minus_sma_pct": Decimal(ret) - Decimal("0.5"),
        "trend_regime": "bull",
        "volatility_regime": "normal",
        "realized_bar_volatility_pct": Decimal("1.5"),
        "historical_structure_cache": {},
        "regime_metadata": {},
        "result": {"window": {"index": index}},
    }


@pytest.mark.skipif(
    not DATABASE_URL,
    reason="TEST_DATABASE_URL is not configured",
)
def test_reader_returns_projected_validation_with_genome() -> None:
    asyncio.run(_exercise_reader())


async def _exercise_reader() -> None:
    import psycopg

    assert DATABASE_URL is not None
    lineage = f"trend-following-1d-ci-{uuid4().hex[:8]}"
    genome = {**V3_GENOME, "lineage": lineage}
    async with await psycopg.AsyncConnection.connect(DATABASE_URL) as conn:
        cur = await conn.execute(
            """
            insert into public.research_experiments (
                name, experiment_type, status, symbol, lineage,
                strategy_type, mode, evaluation_start, evaluation_end,
                config_snapshot
            ) values (
                'ci v3 walk-forward', 'walk_forward', 'completed',
                'BTC/USD', %s, 'research_rule_spec_v1', 'research',
                '2026-01-01T00:00:00+00:00', '2026-06-01T00:00:00+00:00',
                %s::jsonb
            )
            returning id
            """,
            (lineage, json.dumps({"genome": genome})),
        )
        experiment_id = str((await cur.fetchone())[0])
        await conn.commit()

    # Knowledge history is append-only; a unique lineage isolates the run.
    experiment = {
        "id": experiment_id,
        "name": "ci v3 walk-forward",
        "experiment_type": "walk_forward",
        "status": "completed",
        "symbol": "BTC/USD",
        "lineage": lineage,
        "strategy_type": "research_rule_spec_v1",
        "mode": "research",
        "evaluation_start": "2026-01-01T00:00:00+00:00",
        "evaluation_end": "2026-06-01T00:00:00+00:00",
        "strategy_version": lineage,
        "config_snapshot": {
            "genome": genome,
            "execution_protocol": {"evaluation_interval_minutes": 1440},
            "experiment_fingerprint": "f" * 64,
        },
        "summary": {},
        "error_metadata": {},
    }
    windows = [
        _window(experiment_id, 1, ret="6.0", trades=12, wins=6),
        _window(experiment_id, 2, ret="-2.0", trades=10, wins=4),
        _window(experiment_id, 3, ret="4.0", trades=12, wins=6),
    ]
    source_fingerprint, run_key, items = (
        build_historical_validation_items(
            experiment=experiment, windows=windows
        )
    )
    repository = PostgresKnowledgeRepository(database_url=DATABASE_URL)
    await repository.project_items(
        run_key=run_key,
        projector_name=items[0]["projector_name"],
        projector_version=items[0]["projector_version"],
        source_kind=items[0]["source_kind"],
        source_id=experiment_id,
        source_fingerprint=source_fingerprint,
        items=items,
    )

    reader = PostgresKnowledgeRecommendationReader(
        database_url=DATABASE_URL
    )
    evidence = [
        row
        for row in await reader.latest_strategy_evidence()
        if row["lineage"] == lineage
    ]
    assert len(evidence) == 1
    assert evidence[0]["genome"] == genome
    assert evidence[0]["sample_size"] == 34

    recommendations = build_strategy_recommendations(
        agent_genome=SEED_GENOME, evidence=evidence
    )
    assert len(recommendations) == 1
    assert recommendations[0]["recommendation"].startswith(
        f"consider ATR-trailing from {lineage} (win_rate "
    )
    assert recommendations[0]["trade_count"] == 34
