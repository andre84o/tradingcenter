from app.services.champion_health import evaluate_champion_health
from app.services.champion_health_halt import (
    CHAMPION_HEALTH_HALT_MIN_SAMPLE_SIZE,
    CHAMPION_HEALTH_HALT_POLICY_VERSION,
    evaluate_champion_health_halt,
)


def _row(value: str, *, outcome: str | None = None) -> dict:
    return {
        "outcome": outcome or ("win" if float(value) > 0 else "loss"),
        "net_return_pct": value,
        "excess_return_pct": value,
        "net_trade_pnl_usd": value,
        "economic_pnl_after_entry_ai_cost_usd": value,
    }


def test_health_halt_requires_twenty_forward_outcomes() -> None:
    health = evaluate_champion_health(
        strategy_version_id="strategy-1",
        outcomes=[_row("-1", outcome="loss")] * 19,
    )
    assert health["status"] == "DEGRADED"

    result = evaluate_champion_health_halt(health=health)

    assert result["policy_version"] == CHAMPION_HEALTH_HALT_POLICY_VERSION
    assert result["halt_required"] is False
    assert result["reason_code"] == "forward_sample_too_small"
    assert CHAMPION_HEALTH_HALT_MIN_SAMPLE_SIZE == 20


def test_sustained_multi_metric_degradation_requires_halt() -> None:
    health = evaluate_champion_health(
        strategy_version_id="strategy-1",
        outcomes=[_row("-1", outcome="loss")] * 20,
    )

    result = evaluate_champion_health_halt(health=health)

    assert result["decision"] == "HALT_REQUIRED"
    assert result["halt_required"] is True
    assert result["severe_votes"] == 5
    assert len(result["evidence_fingerprint"]) == 64
    assert result["execution_halt_reason"].startswith(
        "CHAMPION_HEALTH_DEGRADED_V1:"
    )
    assert result["execution_halt_reason"].endswith(
        result["evidence_fingerprint"]
    )
    assert result["authority"]["execution_halt"] is True
    assert result["authority"]["automatic_rollback"] is False
    assert result["authority"]["live_execution"] is False


def test_degraded_but_not_severe_enough_does_not_halt() -> None:
    health = {
        "version": "champion-health-trading-only-v2",
        "strategy_version_id": "strategy-1",
        "status": "DEGRADED",
        "sample_size": 20,
        "recent_sample_size": 20,
        "metrics": {
            "recent_mean_net_return_pct": "-0.10",
            "recent_mean_excess_return_pct": "0.05",
            "recent_trade_pnl_usd": "-1.00",
            "recent_positive_return_rate": "0.50",
            "max_consecutive_losses": 2,
        },
        "reasons": [
            "recent_mean_net_return_non_positive",
            "recent_trade_pnl_negative",
        ],
    }

    result = evaluate_champion_health_halt(health=health)

    assert result["halt_required"] is False
    assert result["severe_votes"] == 2
    assert result["reason_code"] == "degradation_not_severe_enough"


def test_required_metric_missing_fails_closed() -> None:
    health = {
        "version": "champion-health-trading-only-v2",
        "strategy_version_id": "strategy-1",
        "status": "DEGRADED",
        "sample_size": 20,
        "recent_sample_size": 20,
        "metrics": {
            "recent_mean_net_return_pct": "-1",
            "recent_mean_excess_return_pct": None,
            "recent_trade_pnl_usd": "-10",
            "recent_positive_return_rate": "0.20",
            "max_consecutive_losses": 6,
        },
        "reasons": [],
    }

    result = evaluate_champion_health_halt(health=health)

    assert result["decision"] == "BLOCKED"
    assert result["halt_required"] is False
    assert result["reason_code"] == "required_health_metric_missing"


def test_non_degraded_health_never_halts() -> None:
    for status in ("HEALTHY", "WATCH", "INSUFFICIENT_EVIDENCE"):
        result = evaluate_champion_health_halt(
            health={
                "version": "champion-health-trading-only-v2",
                "strategy_version_id": "strategy-1",
                "status": status,
                "sample_size": 80,
                "recent_sample_size": 20,
                "metrics": {},
                "reasons": [],
            }
        )
        assert result["halt_required"] is False
        assert result["reason_code"] == "health_not_degraded"
