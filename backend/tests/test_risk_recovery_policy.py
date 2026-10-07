from decimal import Decimal

import pytest

from app.domain.models import TradeAction
from app.services.risk import (
    RECOVERY_RISK_POLICY_VERSION,
    RiskContext,
    evaluate_risk,
)


def _genome(**overrides):
    values = {
        "min_confidence": 0.30,
        "risk_per_trade_pct": 0.02,
        "entry_cash_pct": 1.0,
        "max_position_pct": 1.0,
        "stop_loss_pct": 0.02,
        "take_profit_rr": 2.0,
        "max_drawdown_pct": 0.01,
        "cooldown_minutes": 30,
        "min_notional_usd": 5,
    }
    values.update(overrides)
    return values


def _context(**overrides):
    values = {
        "agent_status": "active",
        "net_equity_usd": Decimal("100"),
        "peak_net_equity_usd": Decimal("100"),
        "cash_balance_usd": Decimal("1000"),
        "position_quantity": Decimal("0"),
        "market_price_usd": Decimal("100"),
        "last_trade_at": None,
        "genome": _genome(),
        "risk_policy_version": RECOVERY_RISK_POLICY_VERSION,
        "lifecycle_policy_version": "lifecycle-policy-v1",
        "lifecycle_state": "ACTIVE",
    }
    values.update(overrides)
    return RiskContext(**values)


def _buy(context: RiskContext):
    return evaluate_risk(
        action=TradeAction.BUY,
        confidence=Decimal("0.90"),
        context=context,
        fee_bps=Decimal("0"),
    )


@pytest.mark.parametrize(
    ("net_equity", "expected_cap"),
    [
        ("90.01", "1"),
        ("90", "0.75"),
        ("85", "0.50"),
        ("75", "0.25"),
        ("25", "0.25"),
    ],
)
def test_drawdown_caps_use_exact_policy_boundaries(
    net_equity: str,
    expected_cap: str,
) -> None:
    result = _buy(
        _context(
            net_equity_usd=Decimal(net_equity),
            peak_net_equity_usd=Decimal("100"),
        )
    )

    assert result.approved is True
    assert result.audit_snapshot["drawdown_cap"] == expected_cap
    assert (
        result.audit_snapshot["effective_sizing_multiplier"]
        == expected_cap
    )


def test_extreme_peak_drawdown_is_not_a_hard_block() -> None:
    result = _buy(
        _context(
            net_equity_usd=Decimal("25"),
            peak_net_equity_usd=Decimal("100"),
        )
    )

    assert result.approved is True
    assert result.audit_snapshot["peak_drawdown_pct"] == "0.75"
    assert result.audit_snapshot["drawdown_cap"] == "0.25"


def test_probation_caps_entry_at_quarter_size() -> None:
    result = _buy(
        _context(
            lifecycle_state="PROBATION",
        )
    )

    assert result.approved is True
    assert result.audit_snapshot["lifecycle_cap"] == "0.25"
    assert (
        result.audit_snapshot["effective_sizing_multiplier"]
        == "0.25"
    )
    assert result.requested_notional_usd == Decimal("100")
    assert result.approved_notional_usd == Decimal("25.00")


def test_probation_and_critic_use_minimum_cap_not_product() -> None:
    result = _buy(
        _context(
            lifecycle_state="PROBATION",
            net_equity_usd=Decimal("82"),
            peak_net_equity_usd=Decimal("100"),
            critic_risk_level="high",
            critic_high_risk_size_multiplier=Decimal("0.50"),
        )
    )

    assert result.approved is True
    assert result.audit_snapshot["lifecycle_cap"] == "0.25"
    assert result.audit_snapshot["drawdown_cap"] == "0.50"
    assert result.audit_snapshot["critic_cap"] == "0.50"
    assert (
        result.audit_snapshot["effective_sizing_multiplier"]
        == "0.25"
    )
    assert result.approved_notional_usd == Decimal("20.5000")


def test_active_critic_high_and_18pct_drawdown_caps_at_half() -> None:
    result = _buy(
        _context(
            net_equity_usd=Decimal("82"),
            peak_net_equity_usd=Decimal("100"),
            critic_risk_level="high",
            critic_high_risk_size_multiplier=Decimal("0.50"),
        )
    )

    assert result.approved is True
    assert (
        result.audit_snapshot["effective_sizing_multiplier"]
        == "0.50"
    )
    assert result.approved_notional_usd == Decimal("41.000")


@pytest.mark.parametrize(
    ("completed", "expected_stage", "expected_cap"),
    [
        (0, "STAGE_1", "0.50"),
        (9, "STAGE_1", "0.50"),
        (10, "STAGE_2", "0.75"),
        (19, "STAGE_2", "0.75"),
        (20, "COMPLETE", "1"),
    ],
)
def test_reactivation_ramp_caps_active_entries(
    completed: int,
    expected_stage: str,
    expected_cap: str,
) -> None:
    result = _buy(
        _context(
            reactivation_completed_episodes=completed,
        )
    )

    assert result.approved is True
    assert result.audit_snapshot["reactivation_stage"] == expected_stage
    assert result.audit_snapshot["reactivation_cap"] == expected_cap
    assert (
        result.audit_snapshot["effective_sizing_multiplier"]
        == expected_cap
    )


@pytest.mark.parametrize("state", ["RETIRED", "DEAD"])
def test_terminal_lifecycle_states_reject_new_buy(state: str) -> None:
    result = _buy(_context(lifecycle_state=state))

    assert result.approved is False
    assert result.reason == "lifecycle_no_new_entry"


def test_execution_halt_rejects_new_buy() -> None:
    result = _buy(_context(execution_halted=True))

    assert result.approved is False
    assert result.reason == "execution_halted"


def test_recovery_policy_ignores_mutable_genome_max_drawdown() -> None:
    genome = _genome(max_drawdown_pct=0.001)
    result = _buy(
        _context(
            net_equity_usd=Decimal("95"),
            peak_net_equity_usd=Decimal("100"),
            genome=genome,
        )
    )

    assert result.approved is True
    assert result.audit_snapshot["drawdown_cap"] == "1"


def test_legacy_policy_still_honors_genome_max_drawdown() -> None:
    context = _context(
        risk_policy_version="legacy-risk-v0",
        net_equity_usd=Decimal("95"),
        peak_net_equity_usd=Decimal("100"),
        genome=_genome(max_drawdown_pct=0.01),
    )
    result = _buy(context)

    assert result.approved is False
    assert result.reason == "max_drawdown_guard"


def test_position_capacity_bottleneck_is_audited() -> None:
    result = _buy(
        _context(
            genome=_genome(
                max_position_pct=0.20,
                risk_per_trade_pct=0.02,
            ),
        )
    )

    assert result.approved is True
    assert (
        result.audit_snapshot["base_notional_bottleneck"]
        == "POSITION_CAPACITY"
    )
    assert Decimal(result.audit_snapshot["base_notional_usd"]) == Decimal("20")


def test_risk_based_notional_bottleneck_is_audited() -> None:
    result = _buy(
        _context(
            genome=_genome(
                max_position_pct=1.0,
                risk_per_trade_pct=0.005,
                stop_loss_pct=0.10,
            ),
        )
    )

    assert result.approved is True
    assert (
        result.audit_snapshot["base_notional_bottleneck"]
        == "RISK_BASED_NOTIONAL"
    )
    assert result.audit_snapshot["base_notional_usd"] == "5.00"


def test_entry_cash_capacity_bottleneck_is_audited() -> None:
    result = _buy(
        _context(
            cash_balance_usd=Decimal("40"),
            genome=_genome(
                max_position_pct=1.0,
                risk_per_trade_pct=0.02,
                entry_cash_pct=0.10,
            ),
        )
    )

    assert result.approved is False
    assert result.reason == "risk_policy_below_min_notional"
    assert (
        result.audit_snapshot["base_notional_bottleneck"]
        == "ENTRY_CASH_CAPACITY"
    )
    assert Decimal(result.audit_snapshot["base_notional_usd"]) == Decimal("4")


def test_equal_base_limits_are_audited() -> None:
    result = _buy(
        _context(
            net_equity_usd=Decimal("100"),
            cash_balance_usd=Decimal("100"),
            genome=_genome(
                max_position_pct=0.20,
                risk_per_trade_pct=0.004,
                stop_loss_pct=0.02,
                entry_cash_pct=1.0,
            ),
        )
    )

    assert result.approved is True
    assert Decimal(result.audit_snapshot["base_notional_usd"]) == Decimal("20")
    assert (
        result.audit_snapshot["base_notional_bottleneck"]
        == "MULTIPLE_EQUAL_LIMITS"
    )


def test_below_min_notional_keeps_full_recovery_audit() -> None:
    result = _buy(
        _context(
            lifecycle_state="PROBATION",
            net_equity_usd=Decimal("20"),
            peak_net_equity_usd=Decimal("20"),
            cash_balance_usd=Decimal("20"),
            genome=_genome(
                max_position_pct=1.0,
                min_notional_usd=Decimal("6"),
            ),
        )
    )

    assert result.approved is False
    assert result.reason == "risk_policy_below_min_notional"
    assert result.audit_snapshot["lifecycle_state"] == "PROBATION"
    assert result.audit_snapshot["lifecycle_cap"] == "0.25"
    assert Decimal(result.audit_snapshot["post_cap_notional_usd"]) == Decimal("5")


def test_critic_block_remains_hard_veto_under_recovery_policy() -> None:
    result = _buy(
        _context(
            lifecycle_state="PROBATION",
            critic_block_entry=True,
        )
    )

    assert result.approved is False
    assert result.reason == "critic_entry_block"


def test_exit_is_not_reduced_by_recovery_policy_caps() -> None:
    result = evaluate_risk(
        action=TradeAction.SELL,
        confidence=Decimal("0.10"),
        context=_context(
            lifecycle_state="PROBATION",
            net_equity_usd=Decimal("60"),
            peak_net_equity_usd=Decimal("100"),
            position_quantity=Decimal("0.25"),
        ),
        fee_bps=Decimal("0"),
    )

    assert result.approved is True
    assert result.approved_action == TradeAction.CLOSE
    assert result.approved_notional_usd == Decimal("25.00")
