from datetime import datetime, timedelta, timezone
from decimal import Decimal

from app.services.directional_swing_experiment import (
    build_directional_swing_experiment_plan,
    directional_swing_summary,
)
from app.services.directional_swing_policy import (
    get_directional_swing_profile,
)


def _plan(
    *,
    minimum_room: str = "3.00",
    initial_capital: str = "1000",
) -> dict:
    profile = get_directional_swing_profile("momentum-day")
    profile["minimum_gross_room_pct"] = minimum_room
    start = datetime(2026, 4, 1, tzinfo=timezone.utc)
    entry_end = datetime(
        2026,
        5,
        1,
        tzinfo=timezone.utc,
    )
    return build_directional_swing_experiment_plan(
        exchange="kraken",
        symbol="BTC/USD",
        lineage="momentum-day",
        profile=profile,
        initial_capital_usd=Decimal(initial_capital),
        fee_bps=Decimal("40"),
        slippage_bps=Decimal("5"),
        evaluation_start=start,
        entry_window_end=entry_end,
        exit_tail_end=entry_end + timedelta(days=8, minutes=2),
        base_interval_minutes=1,
        evaluation_interval_minutes=15,
        history_candles=240,
        warmup_required=200,
        timeframes=(1, 5, 15, 60, 240, 1440),
    )


def test_directional_swing_plan_is_deterministic_and_idempotent() -> None:
    first = _plan()
    second = _plan()

    assert first["experiment_fingerprint"] == (
        second["experiment_fingerprint"]
    )
    assert first["config_snapshot"] == second["config_snapshot"]
    assert first["experiment_type"] == "strategy_experiment"
    assert first["strategy_type"] == "directional_swing"
    assert first["mode"] == "research"
    assert first["strategy_version"] == (
        "support-resistance-directional-swing-v1.1"
    )
    identity = first["config_snapshot"]["experiment_identity"]
    assert identity["entry_window_end"] == (
        "2026-05-01T00:00:00+00:00"
    )
    assert identity["execution_protocol"]["paper_authority"] is False
    assert identity["execution_protocol"]["live_authority"] is False


def test_directional_swing_capital_identity_uses_fixed_usd_scale() -> None:
    compact = _plan(initial_capital="1000")
    scaled = _plan(initial_capital="1000.00000000")

    assert compact["experiment_fingerprint"] == (
        scaled["experiment_fingerprint"]
    )
    assert compact["config_snapshot"] == scaled["config_snapshot"]
    assert compact["config_snapshot"]["experiment_identity"][
        "initial_capital_usd"
    ] == "1000.00000000"


def test_directional_swing_plan_changes_when_research_policy_changes() -> None:
    baseline = _plan(minimum_room="3.00")
    derived = _plan(minimum_room="2.50")

    assert baseline["experiment_fingerprint"] != (
        derived["experiment_fingerprint"]
    )


def test_directional_swing_summary_keeps_decision_metrics() -> None:
    summary = directional_swing_summary(
        {
            "policy_version": (
                "support-resistance-directional-swing-v1.1"
            ),
            "symbol": "BTC/USD",
            "month": "2026-04",
            "return_pct": "0.01893800",
            "max_drawdown_pct": "0.07311560",
            "trade_count": 1,
            "wins": 1,
            "losses": 0,
            "flats": 0,
            "win_rate_pct": "100",
            "mean_holding_minutes": "647",
            "mean_allocation_pct": "7.92",
            "direction_entries": {"long": 1},
            "exit_reason_counts": {
                "profit_protection_exit": 1
            },
            "setup_rejection_counts": {
                "insufficient_economic_room": 2395
            },
            "setup_rejection_detail_counts": {
                "long:insufficient_economic_room": 2066
            },
            "total_entry_fees_usd": "0.31",
            "total_exit_fees_usd": "0.32",
            "total_slippage_cost_usd": "0.08",
            "synthetic_short": True,
        }
    )

    assert summary["trade_count"] == 1
    assert summary["direction_entries"] == {"long": 1}
    assert summary["setup_rejection_counts"][
        "insufficient_economic_room"
    ] == 2395
    assert summary["execution_authority"] is False
    assert summary["paper_mutation_allowed"] is False
    assert summary["live_authority"] is False
