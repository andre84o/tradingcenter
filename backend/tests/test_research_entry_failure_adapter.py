from app.services.research_entry_failure_adapter import (
    analyze_research_entry_failures,
)


def _trade(
    *,
    outcome: str = "loser",
    exit_reason: str = "signal_exit",
    mfe_pct: str = "0.10",
    total_cost_pct: str = "0.20",
    regime: str = "transition",
    volatility: str = "normal",
    context: dict | None = None,
) -> dict:
    return {
        "outcome": outcome,
        "exit_reason": exit_reason,
        "mfe_pct": mfe_pct,
        "total_cost_pct": total_cost_pct,
        "entry_regime": {
            "primary_regime": regime,
            "volatility_state": volatility,
        },
        "entry_failure_context": context,
    }


def test_legacy_research_trade_fails_closed_on_missing_entry_features() -> None:
    result = analyze_research_entry_failures(
        [_trade()]
    )

    assert result[
        "entry_failure_eligible_no_opportunity_losses"
    ] == 1
    assert result["entry_failure_context_coverage"] == "0.00000000"
    assert result["context_source_counts"] == {
        "legacy_compact_trade_audit": 1,
    }
    assert result["primary_entry_failure_counts"] == {
        "INSUFFICIENT_ENTRY_FEATURES": 1,
    }

    coverage = {
        row["family"]: row
        for row in result["failure_family_coverage"]
    }
    assert coverage["ADVERSE_REGIME"]["testable_trades"] == 1
    assert coverage["HIGH_VOLATILITY_ENTRY"][
        "testable_trades"
    ] == 1
    assert coverage["POOR_RESISTANCE_ROOM"][
        "testable_trades"
    ] == 0


def test_shared_priority_marks_adverse_regime_before_high_volatility() -> None:
    result = analyze_research_entry_failures(
        [
            _trade(
                regime="trend_down",
                volatility="expanded",
            )
        ]
    )

    assert result["primary_entry_failure_counts"] == {
        "ADVERSE_REGIME": 1,
    }
    assert result["diagnostic_tag_counts"] == {
        "ADVERSE_REGIME": 1,
        "HIGH_VOLATILITY_ENTRY": 1,
    }


def test_profit_giveback_and_stop_loss_do_not_enter_entry_failure_classifier() -> None:
    result = analyze_research_entry_failures(
        [
            _trade(
                mfe_pct="0.50",
                total_cost_pct="0.20",
            ),
            _trade(
                exit_reason="stop_loss_exit",
                mfe_pct="0.05",
            ),
        ]
    )

    assert result[
        "entry_failure_eligible_no_opportunity_losses"
    ] == 0
    assert result["source_failure_counts"] == {
        "PROFIT_GIVEBACK_LOSS": 1,
        "STOP_LOSS_FAILURE": 1,
    }


def test_enriched_context_uses_shared_failure_family_classifier() -> None:
    context = {
        "break_even_mfe_pct": "0.25",
        "family_flags": {
            "POOR_RESISTANCE_ROOM": True,
            "MOMENTUM_EXHAUSTION": False,
            "ADVERSE_REGIME": False,
            "HIGH_VOLATILITY_ENTRY": False,
            "WEAK_SUPPORT_CONTEXT": False,
            "WEAK_MULTI_TIMEFRAME_CONFIRMATION": False,
            "LATE_ENTRY": False,
        },
        "missing_features": [],
    }
    result = analyze_research_entry_failures(
        [
            _trade(
                mfe_pct="0.10",
                total_cost_pct="0.20",
                context=context,
            )
        ]
    )

    assert result["entry_failure_context_coverage"] == "1.00000000"
    assert result["context_source_counts"] == {
        "entry_failure_context": 1,
    }
    assert result["primary_entry_failure_counts"] == {
        "POOR_RESISTANCE_ROOM": 1,
    }
    poor_room = next(
        row
        for row in result["failure_family_coverage"]
        if row["family"] == "POOR_RESISTANCE_ROOM"
    )
    assert poor_room["tagged_trades"] == 1
