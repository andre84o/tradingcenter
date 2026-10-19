from app.services.champion_health import evaluate_champion_health


def _row(value: str, *, outcome: str | None = None) -> dict:
    numeric = float(value)
    return {
        "outcome": outcome or ("win" if numeric > 0 else "loss"),
        "net_return_pct": value,
        "excess_return_pct": value,
        "net_trade_pnl_usd": value,
        "economic_pnl_after_entry_ai_cost_usd": value,
    }


def test_champion_health_requires_forward_sample() -> None:
    result = evaluate_champion_health(
        strategy_version_id="strategy-1",
        outcomes=[_row("1")] * 5,
    )

    assert result["status"] == "INSUFFICIENT_EVIDENCE"
    assert result["authority"]["automatic_rollback"] is False


def test_champion_health_marks_stable_forward_edge_healthy() -> None:
    result = evaluate_champion_health(
        strategy_version_id="strategy-1",
        outcomes=[_row("1")] * 12,
    )

    assert result["status"] == "HEALTHY"
    assert result["metrics"]["recent_mean_net_return_pct"] == "1.00000000"


def test_champion_health_ignores_ai_cost_only_losses() -> None:
    rows = [_row("1")] * 12
    for row in rows:
        row["economic_pnl_after_entry_ai_cost_usd"] = "-99"
    result = evaluate_champion_health(
        strategy_version_id="strategy-1", outcomes=rows
    )
    assert result["status"] == "HEALTHY"
    assert result["metrics"]["recent_trade_pnl_usd"] == "12.00000000"
    assert result["metrics"]["recent_economic_pnl_after_ai_cost_usd"] == "-1188.00000000"


def test_champion_health_marks_multi_metric_decay_degraded() -> None:
    result = evaluate_champion_health(
        strategy_version_id="strategy-1",
        outcomes=[_row("-1", outcome="loss")] * 12,
    )

    assert result["status"] == "DEGRADED"
    assert "recent_mean_net_return_non_positive" in result["reasons"]
    assert result["authority"]["execution_halt"] is False
