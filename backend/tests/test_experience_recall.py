from datetime import datetime, timedelta, timezone

from app.services.experience_recall import (
    EXPERIENCE_RECALL_VERSION,
    build_runtime_experience_recall,
)


NOW = datetime(2026, 10, 7, 16, 0, tzinfo=timezone.utc)


def _outcome(
    outcome_id: str,
    *,
    outcome: str,
    hours_ago: int,
    strategy_id: str | None = None,
    genome: str | None = None,
    regime: str = "range",
    net_return_pct: str = "0",
) -> dict:
    return {
        "id": outcome_id,
        "agent_id": "11111111-1111-4111-8111-111111111111",
        "closed_at": NOW - timedelta(hours=hours_ago),
        "outcome": outcome,
        "net_return_pct": net_return_pct,
        "net_trade_pnl_usd": "1.25",
        "economic_pnl_after_entry_ai_cost_usd": "-99",
        "mfe_pct": "2.0",
        "mae_pct": "0.5",
        "entry_strategy_version_id": strategy_id,
        "entry_genome_fingerprint": genome,
        "entry_market_regime": {
            "primary_regime": regime,
        },
    }


def test_recall_prefers_exact_context_then_adverse_outcome() -> None:
    result = build_runtime_experience_recall(
        [
            _outcome(
                "recent-other-regime",
                outcome="win",
                hours_ago=1,
                strategy_id="strategy-1",
                genome="genome-1",
                regime="range",
                net_return_pct="1.0",
            ),
            _outcome(
                "exact-win",
                outcome="win",
                hours_ago=5,
                strategy_id="strategy-1",
                genome="genome-1",
                regime="trend_up",
                net_return_pct="2.0",
            ),
            _outcome(
                "exact-loss",
                outcome="loss",
                hours_ago=10,
                strategy_id="strategy-1",
                genome="genome-1",
                regime="trend_up",
                net_return_pct="-1.0",
            ),
        ],
        lineage="momentum-day",
        symbol="BTC/USD",
        as_of=NOW,
        current_strategy_version_id="strategy-1",
        current_genome_fingerprint="genome-1",
        current_regime={"primary_regime": "trend_up"},
        limit=3,
    )

    assert result["version"] == EXPERIENCE_RECALL_VERSION
    assert result["status"] == "ready"
    assert [
        row["outcome_id"]
        for row in result["recalled_outcomes"]
    ] == [
        "exact-loss",
        "exact-win",
        "recent-other-regime",
    ]
    assert result["summary"]["wins"] == 2
    assert result["summary"]["losses"] == 1
    assert result["authority"]["decision_effect"] == (
        "none_observational_v1"
    )
    assert result["authority"]["paper_mutation_allowed"] is False
    assert result["authority"]["live_authority"] is False


def test_recall_rejects_future_or_equal_time_outcomes() -> None:
    result = build_runtime_experience_recall(
        [
            {
                **_outcome(
                    "future",
                    outcome="loss",
                    hours_ago=1,
                ),
                "closed_at": NOW + timedelta(minutes=1),
            },
            {
                **_outcome(
                    "equal",
                    outcome="loss",
                    hours_ago=1,
                ),
                "closed_at": NOW,
            },
        ],
        lineage="momentum-day",
        symbol="BTC/USD",
        as_of=NOW,
        current_strategy_version_id=None,
        current_genome_fingerprint=None,
        current_regime={"primary_regime": "trend_up"},
    )

    assert result["status"] == "no_history"
    assert result["candidate_count"] == 0
    assert result["recalled_outcomes"] == []
