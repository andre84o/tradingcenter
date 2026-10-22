"""Immutable external risk policy for the Agent #1 autonomous trader.

Decision 2026-10-22 (docs/agent1-autonomous-trader.md): Agent #1 may change
her own strategy genome inside approved bounds, but the capital limits below
are code constants outside that genome. The genome can only choose *lower*
values; Risk Guard rejects a genome that asks for more, and nothing she
learns, tests or proposes can rewrite, disable or raise this policy. Any
change here is a separate, reviewed code decision.

Every limit is applied in addition to the existing global Risk Guard rules
(freshness, cash, positions, lifecycle/recovery caps, colony limits): the
stricter limit always wins.
"""

from __future__ import annotations

from dataclasses import dataclass
from decimal import Decimal
from types import MappingProxyType
from typing import Any, Mapping

ZERO = Decimal("0")
ONE = Decimal("1")
BPS = Decimal("10000")

AUTONOMOUS_TRADER_RISK_POLICY_VERSION = "agent1-autonomous-risk-policy-v1"


@dataclass(frozen=True)
class AutonomousTraderRiskPolicy:
    version: str
    # Planned loss at the stop, including fees and conservative slippage,
    # as a share of current net equity.
    max_risk_per_trade_pct: Decimal
    # Notional of one new BUY as a share of available cash.
    max_entry_cash_pct: Decimal
    # Total position notional as a share of the agent's net equity.
    max_position_pct: Decimal
    min_stop_loss_pct: Decimal
    max_stop_loss_pct: Decimal
    # Peak-to-current net equity drawdown at which new entries pause.
    max_drawdown_pct: Decimal
    # Per-side slippage floor used for the planned-loss bound; the
    # configured PAPER slippage is used when it is higher.
    conservative_slippage_bps_floor: Decimal
    # Upper bound of the evidence-driven runtime risk multiplier. The
    # resulting risk is still capped at max_risk_per_trade_pct.
    max_risk_multiplier: Decimal
    live_trading_allowed: bool


AUTONOMOUS_TRADER_RISK_POLICY = AutonomousTraderRiskPolicy(
    version=AUTONOMOUS_TRADER_RISK_POLICY_VERSION,
    max_risk_per_trade_pct=Decimal("0.01"),
    max_entry_cash_pct=Decimal("0.15"),
    max_position_pct=Decimal("0.15"),
    min_stop_loss_pct=Decimal("0.005"),
    max_stop_loss_pct=Decimal("0.04"),
    max_drawdown_pct=Decimal("0.10"),
    conservative_slippage_bps_floor=Decimal("10"),
    max_risk_multiplier=Decimal("2"),
    live_trading_allowed=False,
)

# Genome key -> policy ceiling. The genome may pick any value up to it.
GENOME_RISK_CEILINGS: Mapping[str, Decimal] = MappingProxyType(
    {
        "risk_per_trade_pct": AUTONOMOUS_TRADER_RISK_POLICY.max_risk_per_trade_pct,
        "entry_cash_pct": AUTONOMOUS_TRADER_RISK_POLICY.max_entry_cash_pct,
        "max_position_pct": AUTONOMOUS_TRADER_RISK_POLICY.max_position_pct,
        "max_drawdown_pct": AUTONOMOUS_TRADER_RISK_POLICY.max_drawdown_pct,
        "stop_loss_pct": AUTONOMOUS_TRADER_RISK_POLICY.max_stop_loss_pct,
    }
)


def _d(value: Any) -> Decimal | None:
    if value is None or isinstance(value, bool):
        return None
    try:
        parsed = Decimal(str(value))
    except Exception:
        return None
    return parsed if parsed.is_finite() else None


def genome_risk_violations(
    genome: dict[str, Any],
    policy: AutonomousTraderRiskPolicy = AUTONOMOUS_TRADER_RISK_POLICY,
) -> list[str]:
    """Every genome risk value that is missing or outside the fixed policy."""
    violations: list[str] = []
    for key, ceiling in GENOME_RISK_CEILINGS.items():
        value = _d(genome.get(key))
        if value is None:
            violations.append(f"{key}:missing")
        elif value <= ZERO:
            violations.append(f"{key}:not_positive")
        elif value > ceiling:
            violations.append(f"{key}:above_policy_{ceiling}")
    stop = _d(genome.get("stop_loss_pct"))
    if stop is not None and stop < policy.min_stop_loss_pct:
        violations.append(
            f"stop_loss_pct:below_policy_{policy.min_stop_loss_pct}"
        )
    return violations


def planned_loss_fraction(
    *,
    stop_loss_pct: Decimal,
    fee_bps: Decimal,
    slippage_bps: Decimal,
    policy: AutonomousTraderRiskPolicy = AUTONOMOUS_TRADER_RISK_POLICY,
) -> Decimal:
    """Upper bound of the loss per unit notional when the stop is hit.

    Entry and exit each pay the fee and a conservative slippage. The exact
    loss per unit notional is ``1 + fee - (1-stop)(1-slip)(1-fee)/(1+slip)``,
    which the linear sum ``stop + 2*fee + 2*slippage`` bounds from above
    (``(1-slip)/(1+slip) >= 1 - 2*slip``), so sizing on it never exceeds the
    risk budget unless the stop itself gaps.
    """
    fee = max(ZERO, fee_bps) / BPS
    slippage = max(
        max(ZERO, slippage_bps),
        policy.conservative_slippage_bps_floor,
    ) / BPS
    return stop_loss_pct + 2 * fee + 2 * slippage


@dataclass(frozen=True)
class AutonomousSizing:
    approved: bool
    reason: str
    base_notional_usd: Decimal
    bottleneck: str
    audit: dict[str, Any]


def autonomous_position_sizing(
    *,
    genome: dict[str, Any],
    net_equity_usd: Decimal,
    cash_balance_usd: Decimal,
    existing_position_notional_usd: Decimal,
    fee_bps: Decimal,
    slippage_bps: Decimal,
    risk_multiplier: Decimal = ONE,
    policy: AutonomousTraderRiskPolicy = AUTONOMOUS_TRADER_RISK_POLICY,
) -> AutonomousSizing:
    """Largest BUY notional allowed by the genome *and* the fixed policy.

    The result is the minimum of the risk budget (planned loss at the stop
    incl. fees and slippage), the remaining position capacity and the entry
    cash capacity. A genome outside the policy is rejected, never clamped,
    so an out-of-bounds change cannot trade at all.
    """
    violations = genome_risk_violations(genome, policy)
    audit: dict[str, Any] = {
        "policy_version": policy.version,
        "genome_violations": violations,
    }
    if violations:
        return AutonomousSizing(
            approved=False,
            reason="autonomous_policy_genome_violation",
            base_notional_usd=ZERO,
            bottleneck="POLICY_VIOLATION",
            audit=audit,
        )
    multiplier = _d(risk_multiplier)
    if (
        multiplier is None
        or multiplier <= ZERO
        or multiplier > policy.max_risk_multiplier
    ):
        audit["risk_multiplier"] = str(risk_multiplier)
        return AutonomousSizing(
            approved=False,
            reason="autonomous_policy_invalid_risk_multiplier",
            base_notional_usd=ZERO,
            bottleneck="POLICY_VIOLATION",
            audit=audit,
        )

    stop = Decimal(str(genome["stop_loss_pct"]))
    genome_risk = Decimal(str(genome["risk_per_trade_pct"]))
    effective_risk = min(
        genome_risk * multiplier,
        policy.max_risk_per_trade_pct,
    )
    loss_fraction = planned_loss_fraction(
        stop_loss_pct=stop,
        fee_bps=fee_bps,
        slippage_bps=slippage_bps,
        policy=policy,
    )
    equity = max(ZERO, net_equity_usd)
    risk_budget = equity * effective_risk
    risk_notional = risk_budget / loss_fraction

    position_pct = min(
        Decimal(str(genome["max_position_pct"])),
        policy.max_position_pct,
    )
    remaining_capacity = max(
        ZERO,
        equity * position_pct - max(ZERO, existing_position_notional_usd),
    )

    fee_ratio = max(ZERO, fee_bps) / BPS
    cash_capacity = (
        cash_balance_usd / (ONE + fee_ratio)
        if cash_balance_usd > ZERO
        else ZERO
    )
    entry_cash_pct = min(
        Decimal(str(genome["entry_cash_pct"])),
        policy.max_entry_cash_pct,
    )
    entry_cash_capacity = cash_capacity * entry_cash_pct

    limits = {
        "RISK_BUDGET": risk_notional,
        "POSITION_CAPACITY": remaining_capacity,
        "ENTRY_CASH_CAPACITY": entry_cash_capacity,
    }
    base = min(limits.values())
    winners = [name for name, value in limits.items() if value == base]
    bottleneck = winners[0] if len(winners) == 1 else "MULTIPLE_EQUAL_LIMITS"
    audit.update(
        {
            "genome_risk_per_trade_pct": str(genome_risk),
            "risk_multiplier": str(multiplier),
            "effective_risk_per_trade_pct": str(effective_risk),
            "planned_loss_fraction": str(loss_fraction),
            "risk_budget_usd": str(risk_budget),
            "risk_budget_notional_usd": str(risk_notional),
            "remaining_position_capacity_usd": str(remaining_capacity),
            "entry_cash_capacity_usd": str(entry_cash_capacity),
            "base_notional_usd": str(base),
            "bottleneck": bottleneck,
            "planned_stop_loss_cost_usd": str(base * loss_fraction),
            "limits": {
                "max_risk_per_trade_pct": str(policy.max_risk_per_trade_pct),
                "max_entry_cash_pct": str(policy.max_entry_cash_pct),
                "max_position_pct": str(policy.max_position_pct),
                "stop_loss_pct_range": [
                    str(policy.min_stop_loss_pct),
                    str(policy.max_stop_loss_pct),
                ],
                "max_drawdown_pct": str(policy.max_drawdown_pct),
                "live_trading_allowed": policy.live_trading_allowed,
            },
        }
    )
    return AutonomousSizing(
        approved=True,
        reason="sized",
        base_notional_usd=base,
        bottleneck=bottleneck,
        audit=audit,
    )


def drawdown_pause_limit(
    genome: dict[str, Any],
    policy: AutonomousTraderRiskPolicy = AUTONOMOUS_TRADER_RISK_POLICY,
) -> Decimal:
    """The genome's own drawdown limit, never above the policy's."""
    value = _d(genome.get("max_drawdown_pct"))
    if value is None or value <= ZERO:
        return policy.max_drawdown_pct
    return min(value, policy.max_drawdown_pct)


__all__ = [
    "AUTONOMOUS_TRADER_RISK_POLICY",
    "AUTONOMOUS_TRADER_RISK_POLICY_VERSION",
    "AutonomousSizing",
    "AutonomousTraderRiskPolicy",
    "GENOME_RISK_CEILINGS",
    "autonomous_position_sizing",
    "drawdown_pause_limit",
    "genome_risk_violations",
    "planned_loss_fraction",
]
