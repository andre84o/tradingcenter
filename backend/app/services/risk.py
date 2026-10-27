from dataclasses import dataclass, field
from datetime import datetime, timezone
from decimal import Decimal
from typing import Any

from app.services.risk_classes import risk_class as risk_class_limits
from app.services.autonomous_trader_risk_policy import (
    autonomous_position_sizing,
    drawdown_pause_limit,
)
from app.services.clock import utc_now
from app.services.portfolio_heat import project_portfolio_heat
from app.domain.models import TradeAction
from app.services.paper import paper_fill_price

ZERO = Decimal("0")
ONE = Decimal("1")

LEGACY_RISK_POLICY_VERSION = "legacy-risk-v0"
RECOVERY_RISK_POLICY_VERSION = "risk-guard-recovery-v1"

DRAWDOWN_CAP_10 = Decimal("0.75")
DRAWDOWN_CAP_15 = Decimal("0.50")
DRAWDOWN_CAP_25 = Decimal("0.25")
PROBATION_CAP = Decimal("0.25")
REACTIVATION_STAGE_ONE_CAP = Decimal("0.50")
REACTIVATION_STAGE_TWO_CAP = Decimal("0.75")
DEFAULT_MAX_EVENT_RISK = Decimal("0.40")


@dataclass(frozen=True)
class RiskContext:
    agent_status: str
    net_equity_usd: Decimal
    peak_net_equity_usd: Decimal
    cash_balance_usd: Decimal
    position_quantity: Decimal
    market_price_usd: Decimal
    last_trade_at: datetime | None
    genome: dict[str, Any]
    position_stop_loss_price_usd: Decimal = ZERO
    event_risk: Decimal = ZERO
    critic_risk_level: str = "low"
    critic_block_entry: bool = False
    critic_high_risk_size_multiplier: Decimal = Decimal("0.50")
    colony_starting_net_equity_usd: Decimal = ZERO
    colony_current_net_equity_usd: Decimal = ZERO
    colony_total_exposure_usd: Decimal = ZERO
    # P2 age gate: open SPOT symbols whose price was too old to value the
    # colony exposure. Non-empty blocks entries when the exposure guard is on.
    colony_exposure_stale_symbols: tuple[str, ...] = ()
    colony_stop_risk_usd: Decimal = ZERO
    colony_portfolio_heat_pct: Decimal = ZERO
    correlated_exposure_context: dict[str, Any] = field(
        default_factory=dict
    )
    colony_max_daily_loss_pct: Decimal = ZERO
    colony_max_total_exposure_pct: Decimal = ZERO
    risk_policy_version: str = LEGACY_RISK_POLICY_VERSION
    lifecycle_policy_version: str = "legacy-lifecycle-v0"
    lifecycle_state: str = "ACTIVE"
    reactivation_completed_episodes: int | None = None
    execution_halted: bool = False
    market_reference_age_seconds: Decimal | None = None
    entry_market_reference_max_age_seconds: Decimal = ZERO
    market_reference_source: str = ""
    # ATR entry plan for a research_rule_spec_v1 Champion with
    # ``research_entry_risk`` (paper_research_exits.paper_entry_risk_plan).
    entry_risk_plan: dict[str, Any] | None = None
    # Agent #1 autonomous trader (docs/agent1-autonomous-trader.md): set by
    # the colony for the verified identity. The fixed policy also applies to
    # any autonomous_trader_v1 genome (replay), so it cannot be opted out of.
    autonomous_trader: bool = False
    autonomous_risk_multiplier: Decimal = ONE
    autonomous_risk_adaptation: dict[str, Any] = field(
        default_factory=dict
    )
    # P3 common capital (docs/multi-venue-inventory.md, "Gemensamt kapital
    # och skydd (P3)"). All neutral for an agent without futures positions.
    # An open futures position whose loss cannot be valued blocks entries.
    futures_valuation_unavailable: bool = False
    # |notional| of the agent's futures positions on this symbol's underlying
    # asset: max_position_pct applies per underlying asset.
    same_underlying_futures_notional_usd: Decimal = ZERO
    # SPOT gross + futures notional of the agent, and the combined cap
    # (PAPER_FUTURES_MAX_COMBINED_EXPOSURE_PCT); 0 = not evaluated, which the
    # colony uses only when the agent has no futures position.
    agent_combined_exposure_usd: Decimal = ZERO
    agent_max_combined_exposure_pct: Decimal = ZERO
    # S2 risk class (app.services.risk_classes): set by the colony only while
    # PAPER_RISK_CLASSES_ENABLED. Its risk per trade and largest position
    # replace the genome's; None = the genome decides, as before.
    risk_class: str | None = None


@dataclass(frozen=True)
class EntryProtection:
    """Outcome of the entry protections shared by SPOT and FUTURES adds."""

    reason: str | None
    drawdown_pct: Decimal
    sizing_cap: Decimal
    audit: dict[str, Any] = field(default_factory=dict)

    @property
    def allowed(self) -> bool:
        return self.reason is None


@dataclass(frozen=True)
class RiskApproval:
    approved: bool
    requested_action: TradeAction
    approved_action: TradeAction | None
    reason: str
    confidence: Decimal
    drawdown_pct: Decimal
    requested_notional_usd: Decimal
    approved_notional_usd: Decimal
    stop_loss_price_usd: Decimal | None
    take_profit_price_usd: Decimal | None
    audit_snapshot: dict[str, Any] = field(default_factory=dict)


def _decimal(
    genome: dict[str, Any],
    key: str,
    default: str,
) -> Decimal:
    try:
        value = Decimal(str(genome.get(key, default)))
    except Exception:
        value = Decimal(default)
    return value


def _cooldown_active(
    last_trade_at: datetime | None,
    cooldown_minutes: int,
    now: datetime,
) -> bool:
    if last_trade_at is None:
        return False
    if last_trade_at.tzinfo is None:
        last_trade_at = last_trade_at.replace(tzinfo=timezone.utc)
    elapsed_seconds = (now - last_trade_at).total_seconds()
    return elapsed_seconds < cooldown_minutes * 60


def _clamp_cap(value: Decimal) -> Decimal:
    return max(ZERO, min(ONE, value))


def _drawdown_cap(drawdown: Decimal) -> Decimal:
    if drawdown < Decimal("0.10"):
        return ONE
    if drawdown < Decimal("0.15"):
        return DRAWDOWN_CAP_10
    if drawdown < Decimal("0.25"):
        return DRAWDOWN_CAP_15
    return DRAWDOWN_CAP_25


def _lifecycle_cap(state: str) -> Decimal:
    normalized = state.strip().upper()
    if normalized == "ACTIVE":
        return ONE
    if normalized == "PROBATION":
        return PROBATION_CAP
    if normalized in {"RETIRED", "DEAD"}:
        return ZERO
    return ZERO


def _reactivation_cap(
    completed_episodes: int | None,
) -> tuple[Decimal, str | None]:
    if completed_episodes is None:
        return ONE, None
    count = max(0, int(completed_episodes))
    if count < 10:
        return REACTIVATION_STAGE_ONE_CAP, "STAGE_1"
    if count < 20:
        return REACTIVATION_STAGE_TWO_CAP, "STAGE_2"
    return ONE, "COMPLETE"


def _base_notional_bottleneck(
    *,
    remaining_position_capacity_usd: Decimal,
    risk_based_notional_usd: Decimal,
    entry_cash_capacity_usd: Decimal,
) -> str:
    values = {
        "POSITION_CAPACITY": remaining_position_capacity_usd,
        "RISK_BASED_NOTIONAL": risk_based_notional_usd,
        "ENTRY_CASH_CAPACITY": entry_cash_capacity_usd,
    }
    minimum = min(values.values())
    winners = [
        name
        for name, value in values.items()
        if value == minimum
    ]
    if len(winners) != 1:
        return "MULTIPLE_EQUAL_LIMITS"
    return winners[0]


def _recovery_audit(
    *,
    context: RiskContext,
    drawdown: Decimal,
    remaining_position_capacity_usd: Decimal,
    risk_based_notional_usd: Decimal,
    entry_cash_capacity_usd: Decimal,
    base_notional_usd: Decimal,
    base_notional_bottleneck: str,
    lifecycle_cap: Decimal,
    drawdown_cap: Decimal,
    reactivation_cap: Decimal,
    reactivation_stage: str | None,
    critic_cap: Decimal,
    effective_sizing_multiplier: Decimal,
    post_cap_notional_usd: Decimal,
    min_notional_usd: Decimal,
) -> dict[str, Any]:
    return {
        "risk_policy_version": context.risk_policy_version,
        "lifecycle_policy_version": context.lifecycle_policy_version,
        "lifecycle_state": context.lifecycle_state.strip().upper(),
        "reactivation_stage": reactivation_stage,
        "peak_drawdown_pct": str(drawdown),
        "remaining_position_capacity_usd": str(
            remaining_position_capacity_usd
        ),
        "risk_based_notional_usd": str(risk_based_notional_usd),
        "entry_cash_capacity_usd": str(entry_cash_capacity_usd),
        "base_notional_usd": str(base_notional_usd),
        "base_notional_bottleneck": base_notional_bottleneck,
        "lifecycle_cap": str(lifecycle_cap),
        "drawdown_cap": str(drawdown_cap),
        "reactivation_cap": str(reactivation_cap),
        "critic_cap": str(critic_cap),
        "effective_sizing_multiplier": str(
            effective_sizing_multiplier
        ),
        "post_cap_notional_usd": str(post_cap_notional_usd),
        "min_notional_usd": str(min_notional_usd),
        "correlated_exposure_context": dict(
            context.correlated_exposure_context
        ),
    }


def peak_drawdown(context: RiskContext) -> Decimal:
    peak = max(context.peak_net_equity_usd, ZERO)
    return (
        ZERO
        if peak <= ZERO
        else max(ZERO, (peak - context.net_equity_usd) / peak)
    )


def _lifecycle_reject(context: RiskContext) -> str | None:
    """Recovery policy: halted agent, terminal or unknown lifecycle state."""
    if context.risk_policy_version != RECOVERY_RISK_POLICY_VERSION:
        return None
    if context.execution_halted:
        return "execution_halted"
    lifecycle_state = context.lifecycle_state.strip().upper()
    if lifecycle_state in {"RETIRED", "DEAD"}:
        return "lifecycle_no_new_entry"
    if lifecycle_state not in {"ACTIVE", "PROBATION"}:
        return "unsupported_lifecycle_state"
    return None


def _colony_daily_loss_breached(context: RiskContext) -> bool:
    colony_start = max(ZERO, context.colony_starting_net_equity_usd)
    colony_current = max(ZERO, context.colony_current_net_equity_usd)
    colony_daily_loss = max(ZERO, colony_start - colony_current)
    colony_daily_loss_pct = (
        ZERO if colony_start <= ZERO else colony_daily_loss / colony_start
    )
    max_colony_daily_loss = max(ZERO, context.colony_max_daily_loss_pct)
    return (
        max_colony_daily_loss > ZERO
        and colony_daily_loss_pct >= max_colony_daily_loss
    )


def _drawdown_reject(
    context: RiskContext, drawdown: Decimal, autonomous: bool
) -> str | None:
    if autonomous:
        if drawdown >= drawdown_pause_limit(context.genome):
            return "autonomous_policy_drawdown_pause"
    elif context.risk_policy_version != RECOVERY_RISK_POLICY_VERSION:
        max_drawdown = _decimal(context.genome, "max_drawdown_pct", "0.20")
        if drawdown >= max_drawdown:
            return "max_drawdown_guard"
    return None


def _cooldown_reject(context: RiskContext, now: datetime) -> str | None:
    cooldown_minutes = int(context.genome.get("cooldown_minutes", 30))
    if _cooldown_active(context.last_trade_at, cooldown_minutes, now):
        return "trade_cooldown"
    return None


def _colony_exposure_reject(
    context: RiskContext, added_notional_usd: Decimal
) -> tuple[str | None, dict[str, Any]]:
    """Colony total exposure cap (and its P2 price-age gate) for an add."""
    max_colony_exposure = max(ZERO, context.colony_max_total_exposure_pct)
    if max_colony_exposure <= ZERO:
        return None, {}
    if context.colony_exposure_stale_symbols:
        return "colony_exposure_price_stale", {
            "colony_exposure_stale_symbols": list(
                context.colony_exposure_stale_symbols
            ),
        }
    colony_current = max(ZERO, context.colony_current_net_equity_usd)
    current_exposure = max(ZERO, context.colony_total_exposure_usd)
    allowed_exposure = colony_current * max_colony_exposure
    projected_exposure = current_exposure + added_notional_usd
    if colony_current <= ZERO or projected_exposure > allowed_exposure:
        return "colony_total_exposure_guard", {}
    return None, {}


def _agent_combined_exposure_reject(
    context: RiskContext, added_notional_usd: Decimal
) -> tuple[str | None, dict[str, Any]]:
    """The agent's own SPOT + FUTURES cap (P3); off without futures."""
    cap_pct = max(ZERO, context.agent_max_combined_exposure_pct)
    if cap_pct <= ZERO:
        return None, {}
    allowed = max(ZERO, context.net_equity_usd) * cap_pct
    projected = max(ZERO, context.agent_combined_exposure_usd) + added_notional_usd
    audit = {
        "agent_combined_exposure": {
            "current_usd": str(context.agent_combined_exposure_usd),
            "projected_usd": str(projected),
            "cap_usd": str(allowed),
            "max_combined_exposure_pct": str(cap_pct),
        }
    }
    if projected > allowed:
        return "agent_combined_exposure_cap", audit
    return None, audit


def recovery_sizing_caps(
    context: RiskContext, drawdown: Decimal
) -> dict[str, Any]:
    """Recovery policy sizing caps (PROBATION, drawdown, reactivation)."""
    lifecycle_cap = _lifecycle_cap(context.lifecycle_state)
    drawdown_cap = _drawdown_cap(drawdown)
    reactivation_cap, reactivation_stage = _reactivation_cap(
        context.reactivation_completed_episodes
    )
    return {
        "lifecycle_cap": lifecycle_cap,
        "drawdown_cap": drawdown_cap,
        "reactivation_cap": reactivation_cap,
        "reactivation_stage": reactivation_stage,
    }


def evaluate_entry_protections(
    *,
    context: RiskContext,
    added_notional_usd: Decimal,
    now: datetime | None = None,
) -> EntryProtection:
    """The existing entry protections, for a FUTURES add (P3).

    The same helpers ``evaluate_risk`` applies to a SPOT BUY, in the same
    order: agent state, recovery lifecycle, colony daily loss, drawdown,
    cooldown, colony exposure (with the P2 price-age gate) and the agent's
    combined SPOT + FUTURES cap. Critic, News event risk and the signal
    confidence gate belong to a decision's inputs and are not repeated here.
    ``sizing_cap`` is the recovery policy's multiplier (PROBATION 0.25,
    drawdown and reactivation caps), applied by the caller to its position
    cap; 1 under the legacy policy. Nothing here is ever raised for futures.
    """
    current_time = now or utc_now()
    drawdown = peak_drawdown(context)
    audit: dict[str, Any] = {
        "risk_policy_version": context.risk_policy_version,
        "lifecycle_state": context.lifecycle_state.strip().upper(),
        "peak_drawdown_pct": str(drawdown),
    }

    def blocked(reason: str, **extra: Any) -> EntryProtection:
        return EntryProtection(reason, drawdown, ZERO, {**audit, **extra})

    if context.agent_status != "active":
        return blocked("agent_not_active")
    if context.net_equity_usd <= ZERO:
        return blocked("no_net_equity")
    if context.futures_valuation_unavailable:
        return blocked("futures_valuation_unavailable")
    lifecycle_reject = _lifecycle_reject(context)
    if lifecycle_reject is not None:
        return blocked(lifecycle_reject)
    if _colony_daily_loss_breached(context):
        return blocked("colony_daily_loss_guard")
    drawdown_reject = _drawdown_reject(
        context, drawdown, autonomous_policy_applies(context)
    )
    if drawdown_reject is not None:
        return blocked(drawdown_reject)
    cooldown_reject = _cooldown_reject(context, current_time)
    if cooldown_reject is not None:
        return blocked(cooldown_reject)
    exposure_reject, exposure_audit = _colony_exposure_reject(
        context, added_notional_usd
    )
    if exposure_reject is not None:
        return blocked(exposure_reject, **exposure_audit)
    combined_reject, combined_audit = _agent_combined_exposure_reject(
        context, added_notional_usd
    )
    audit.update(combined_audit)
    if combined_reject is not None:
        return blocked(combined_reject)

    sizing_cap = ONE
    if context.risk_policy_version == RECOVERY_RISK_POLICY_VERSION:
        caps = recovery_sizing_caps(context, drawdown)
        sizing_cap = min(
            caps["lifecycle_cap"], caps["drawdown_cap"], caps["reactivation_cap"]
        )
        audit.update({
            key: (str(value) if isinstance(value, Decimal) else value)
            for key, value in caps.items()
        })
    audit["sizing_cap"] = str(sizing_cap)
    return EntryProtection(None, drawdown, sizing_cap, audit)


def autonomous_policy_applies(context: RiskContext) -> bool:
    return bool(context.autonomous_trader) or (
        isinstance(context.genome, dict)
        and str(context.genome.get("strategy_type") or "")
        == "autonomous_trader_v1"
    )


def evaluate_risk(
    *,
    action: TradeAction,
    confidence: Decimal,
    context: RiskContext,
    fee_bps: Decimal = Decimal("40"),
    forced_exit_reason: str | None = None,
    now: datetime | None = None,
    slippage_bps: Decimal = ZERO,
    forced_exit_fraction: Decimal | None = None,
) -> RiskApproval:
    current_time = now or utc_now()
    autonomous = autonomous_policy_applies(context)
    drawdown = peak_drawdown(context)

    def reject(
        reason: str,
        *,
        requested_notional_usd: Decimal = ZERO,
        audit_snapshot: dict[str, Any] | None = None,
    ) -> RiskApproval:
        return RiskApproval(
            approved=False,
            requested_action=action,
            approved_action=None,
            reason=reason,
            confidence=confidence,
            drawdown_pct=drawdown,
            requested_notional_usd=requested_notional_usd,
            approved_notional_usd=ZERO,
            stop_loss_price_usd=None,
            take_profit_price_usd=None,
            audit_snapshot=audit_snapshot or {},
        )

    if action == TradeAction.HOLD:
        return reject("strategy_hold")

    if context.agent_status != "active":
        return reject("agent_not_active")

    if context.net_equity_usd <= ZERO:
        return reject("no_net_equity")

    if forced_exit_reason:
        if context.position_quantity <= ZERO:
            return reject("no_open_position")
        if forced_exit_fraction is not None:
            # A validated research scale-out (paper_research_exits): sell
            # exactly this fraction of the position. The notional is priced
            # at the SELL fill so the PAPER order sells quantity × fraction.
            if not ZERO < forced_exit_fraction < ONE:
                return reject("invalid_forced_exit_fraction")
            notional = (
                context.position_quantity
                * forced_exit_fraction
                * paper_fill_price(
                    context.market_price_usd,
                    TradeAction.SELL,
                    slippage_bps,
                )
            )
            return RiskApproval(
                approved=True,
                requested_action=action,
                approved_action=TradeAction.SELL,
                reason=forced_exit_reason,
                confidence=confidence,
                drawdown_pct=drawdown,
                requested_notional_usd=notional,
                approved_notional_usd=notional,
                stop_loss_price_usd=None,
                take_profit_price_usd=None,
                audit_snapshot={
                    "forced_exit_fraction": str(forced_exit_fraction),
                },
            )
        return RiskApproval(
            approved=True,
            requested_action=action,
            approved_action=TradeAction.CLOSE,
            reason=forced_exit_reason,
            confidence=confidence,
            drawdown_pct=drawdown,
            requested_notional_usd=(
                context.position_quantity * context.market_price_usd
            ),
            approved_notional_usd=(
                context.position_quantity * context.market_price_usd
            ),
            stop_loss_price_usd=None,
            take_profit_price_usd=None,
        )

    if action in {TradeAction.SELL, TradeAction.CLOSE}:
        if context.position_quantity <= ZERO:
            return reject("no_open_position")
        return RiskApproval(
            approved=True,
            requested_action=action,
            approved_action=TradeAction.CLOSE,
            reason="approved_exit",
            confidence=confidence,
            drawdown_pct=drawdown,
            requested_notional_usd=(
                context.position_quantity * context.market_price_usd
            ),
            approved_notional_usd=(
                context.position_quantity * context.market_price_usd
            ),
            stop_loss_price_usd=None,
            take_profit_price_usd=None,
        )

    entry_freshness_limit = max(
        ZERO,
        context.entry_market_reference_max_age_seconds,
    )
    if action == TradeAction.BUY and entry_freshness_limit > ZERO:
        freshness_audit = {
            "entry_market_freshness_gate": {
                "version": "entry-market-freshness-gate-v1",
                "source": context.market_reference_source or None,
                "age_seconds": (
                    str(context.market_reference_age_seconds)
                    if context.market_reference_age_seconds is not None
                    else None
                ),
                "max_age_seconds": str(entry_freshness_limit),
                "exit_authority_affected": False,
            }
        }
        if context.market_reference_age_seconds is None:
            return reject(
                "market_data_freshness_unknown",
                audit_snapshot=freshness_audit,
            )
        if (
            context.market_reference_age_seconds
            > entry_freshness_limit
        ):
            return reject(
                "market_data_stale",
                audit_snapshot=freshness_audit,
            )

    recovery_policy = (
        context.risk_policy_version == RECOVERY_RISK_POLICY_VERSION
    )

    lifecycle_reject = _lifecycle_reject(context)
    if lifecycle_reject is not None:
        return reject(lifecycle_reject)

    if _colony_daily_loss_breached(context):
        return reject("colony_daily_loss_guard")

    # Critic and News event risk are shared AI/News inputs; the autonomous
    # trader neither needs nor may be blocked by them.
    if context.critic_block_entry and not autonomous:
        return reject("critic_entry_block")

    max_event_risk = _decimal(
        context.genome,
        "max_event_risk",
        str(DEFAULT_MAX_EVENT_RISK),
    )
    event_risk = max(ZERO, min(ONE, context.event_risk))
    if event_risk >= max_event_risk and not autonomous:
        return reject("event_risk_guard")

    min_confidence = _decimal(
        context.genome,
        "min_confidence",
        "0.35",
    )
    # Agent #1's own entry_threshold is her only signal-confidence gate.
    if confidence < min_confidence and not autonomous:
        return reject("confidence_below_threshold")

    drawdown_reject = _drawdown_reject(context, drawdown, autonomous)
    if drawdown_reject is not None:
        return reject(drawdown_reject)

    cooldown_reject = _cooldown_reject(context, current_time)
    if cooldown_reject is not None:
        return reject(cooldown_reject)

    if action != TradeAction.BUY:
        return reject("unsupported_action")

    # P3: an open futures position whose loss cannot be valued would make
    # the free cash below unknown; a SPOT entry waits (exits never do).
    if context.futures_valuation_unavailable:
        return reject("futures_valuation_unavailable")

    # A rule-spec genome PAPER runs with its validated exits never adds to an
    # open position: replay enters only when flat, and an add-on would reset
    # the ratcheted trailing stop (paper_research_exits).
    if (
        context.position_quantity > ZERO
        and isinstance(context.genome, dict)
        and str(context.genome.get("strategy_type") or "")
        == "research_rule_spec_v1"
        and any(
            context.genome.get(field) is not None
            for field in (
                "research_entry_risk",
                "research_exit_policy",
                "research_max_hold_minutes",
            )
        )
    ):
        return reject("research_rule_spec_position_open")

    stop_loss_pct = _decimal(
        context.genome,
        "stop_loss_pct",
        "0.02",
    )
    risk_per_trade_pct = _decimal(
        context.genome,
        "risk_per_trade_pct",
        "0.01",
    )
    max_position_pct = _decimal(
        context.genome,
        "max_position_pct",
        "0.20",
    )
    class_limits = risk_class_limits(context.risk_class)
    if class_limits is not None:
        risk_per_trade_pct = class_limits.risk_per_trade_pct
        max_position_pct = class_limits.max_position_pct
    entry_cash_pct = max(
        ZERO,
        min(
            ONE,
            _decimal(
                context.genome,
                "entry_cash_pct",
                "1.0",
            ),
        ),
    )
    take_profit_rr = _decimal(
        context.genome,
        "take_profit_rr",
        "2.0",
    )
    min_notional = _decimal(
        context.genome,
        "min_notional_usd",
        "5",
    )

    # PAPER passes the ATR entry plan of a genome with research_entry_risk
    # (the colony builds one for every such BUY, approved or not). The entry
    # then sizes and stops on the plan and has no fixed target when the plan
    # has none; an unapproved plan rejects it. Replay applies its plan to the
    # genome before calling, so it passes none.
    entry_risk_plan = context.entry_risk_plan
    uses_entry_risk_plan = entry_risk_plan is not None
    if uses_entry_risk_plan:
        if not isinstance(entry_risk_plan, dict) or not entry_risk_plan.get(
            "approved"
        ):
            return reject(
                str(
                    (entry_risk_plan or {}).get("reason")
                    or "invalid_research_entry_risk_plan"
                )
            )
        stop_loss_pct = Decimal(str(entry_risk_plan["stop_loss_pct"]))
        plan_take_profit_rr = entry_risk_plan.get("take_profit_rr")
        take_profit_rr = (
            None
            if plan_take_profit_rr is None
            else Decimal(str(plan_take_profit_rr))
        )

    if stop_loss_pct <= ZERO:
        return reject("invalid_stop_loss")

    # max_position_pct applies per underlying asset (P3): the agent's
    # futures notional on the same asset counts as existing exposure.
    existing_notional = (
        context.position_quantity * context.market_price_usd
        + max(ZERO, context.same_underlying_futures_notional_usd)
    )
    autonomous_audit: dict[str, Any] | None = None
    if autonomous:
        if uses_entry_risk_plan:
            return reject("autonomous_policy_entry_risk_plan_unsupported")
        # Fixed external policy: planned loss at the stop incl. fees and
        # conservative slippage <= risk budget, entry <= 15 % of cash,
        # position <= 15 % of equity, stop 0.5-4 %. A genome above any
        # limit is rejected, never clamped.
        sizing = autonomous_position_sizing(
            genome=context.genome,
            net_equity_usd=context.net_equity_usd,
            cash_balance_usd=context.cash_balance_usd,
            existing_position_notional_usd=existing_notional,
            fee_bps=fee_bps,
            slippage_bps=slippage_bps,
            risk_multiplier=context.autonomous_risk_multiplier,
        )
        autonomous_audit = {
            **sizing.audit,
            "risk_adaptation": dict(context.autonomous_risk_adaptation),
        }
        if not sizing.approved:
            return reject(
                sizing.reason,
                audit_snapshot={"autonomous_risk_policy": autonomous_audit},
            )
        remaining_capacity = Decimal(
            sizing.audit["remaining_position_capacity_usd"]
        )
        risk_based_notional = Decimal(
            sizing.audit["risk_budget_notional_usd"]
        )
        entry_cash_capacity = Decimal(
            sizing.audit["entry_cash_capacity_usd"]
        )
        base_notional = sizing.base_notional_usd
        bottleneck = sizing.bottleneck
    else:
        max_position_notional = (
            context.net_equity_usd * max_position_pct
        )
        remaining_capacity = max(
            ZERO,
            max_position_notional - existing_notional,
        )
        risk_budget = (
            context.net_equity_usd * risk_per_trade_pct
        )
        risk_based_notional = risk_budget / stop_loss_pct

        fee_ratio = max(ZERO, fee_bps) / Decimal("10000")
        cash_capacity = (
            context.cash_balance_usd / (ONE + fee_ratio)
            if context.cash_balance_usd > ZERO
            else ZERO
        )
        entry_cash_capacity = cash_capacity * entry_cash_pct
        base_notional = min(
            remaining_capacity,
            risk_based_notional,
            entry_cash_capacity,
        )

        bottleneck = _base_notional_bottleneck(
            remaining_position_capacity_usd=remaining_capacity,
            risk_based_notional_usd=risk_based_notional,
            entry_cash_capacity_usd=entry_cash_capacity,
        )

    critic_cap = ONE
    critic_reduced = False
    if (
        context.critic_risk_level.strip().lower() == "high"
        and not autonomous
    ):
        critic_cap = _clamp_cap(
            context.critic_high_risk_size_multiplier
        )
        critic_reduced = critic_cap < ONE

    if recovery_policy:
        caps = recovery_sizing_caps(context, drawdown)
        lifecycle_cap = caps["lifecycle_cap"]
        drawdown_cap = caps["drawdown_cap"]
        reactivation_cap = caps["reactivation_cap"]
        reactivation_stage = caps["reactivation_stage"]
        effective_multiplier = min(
            lifecycle_cap,
            drawdown_cap,
            reactivation_cap,
            critic_cap,
        )
        approved_notional = base_notional * effective_multiplier
        audit_snapshot = _recovery_audit(
            context=context,
            drawdown=drawdown,
            remaining_position_capacity_usd=remaining_capacity,
            risk_based_notional_usd=risk_based_notional,
            entry_cash_capacity_usd=entry_cash_capacity,
            base_notional_usd=base_notional,
            base_notional_bottleneck=bottleneck,
            lifecycle_cap=lifecycle_cap,
            drawdown_cap=drawdown_cap,
            reactivation_cap=reactivation_cap,
            reactivation_stage=reactivation_stage,
            critic_cap=critic_cap,
            effective_sizing_multiplier=effective_multiplier,
            post_cap_notional_usd=approved_notional,
            min_notional_usd=min_notional,
        )
    else:
        approved_notional = base_notional * critic_cap
        audit_snapshot = {
            "risk_policy_version": context.risk_policy_version,
            "base_notional_usd": str(base_notional),
            "base_notional_bottleneck": bottleneck,
            "critic_cap": str(critic_cap),
            "effective_sizing_multiplier": str(critic_cap),
            "correlated_exposure_context": dict(
                context.correlated_exposure_context
            ),
        }

    if autonomous_audit is not None:
        autonomous_audit["post_cap_notional_usd"] = str(approved_notional)
        autonomous_audit["post_cap_planned_stop_loss_cost_usd"] = str(
            approved_notional
            * Decimal(autonomous_audit["planned_loss_fraction"])
        )
        audit_snapshot["autonomous_risk_policy"] = autonomous_audit

    heat_projection = project_portfolio_heat(
        current_stop_risk_usd=context.colony_stop_risk_usd,
        approved_notional_usd=approved_notional,
        stop_loss_pct=stop_loss_pct,
        net_equity_usd=context.colony_current_net_equity_usd,
        current_position_quantity=context.position_quantity,
        current_position_mark_usd=context.market_price_usd,
        current_position_stop_loss_usd=(
            context.position_stop_loss_price_usd
        ),
    )
    audit_snapshot["portfolio_heat"] = {
        "version": "portfolio-heat-evidence-v1",
        "current_stop_risk_usd": str(context.colony_stop_risk_usd),
        "current_portfolio_heat_pct": str(
            context.colony_portfolio_heat_pct
        ),
        "current_position_stop_risk_usd": str(
            heat_projection["current_position_stop_risk_usd"]
        ),
        "projected_position_stop_risk_usd": str(
            heat_projection["projected_position_stop_risk_usd"]
        ),
        "incremental_stop_risk_usd": str(
            heat_projection["incremental_stop_risk_usd"]
        ),
        "projected_stop_risk_usd": str(
            heat_projection["projected_stop_risk_usd"]
        ),
        "projected_portfolio_heat_pct": str(
            heat_projection["projected_portfolio_heat_pct"]
        ),
        "authority": {
            "observational_only": True,
            "risk_guard_effect": False,
        },
    }

    if approved_notional < min_notional:
        if recovery_policy:
            return reject(
                "risk_policy_below_min_notional",
                requested_notional_usd=base_notional,
                audit_snapshot=audit_snapshot,
            )
        return reject(
            "critic_high_risk_below_min_notional"
            if critic_reduced
            else "insufficient_risk_capacity",
            requested_notional_usd=base_notional,
            audit_snapshot=audit_snapshot,
        )

    exposure_reject, exposure_audit = _colony_exposure_reject(
        context, approved_notional
    )
    if exposure_reject is not None:
        return reject(
            exposure_reject,
            requested_notional_usd=base_notional,
            audit_snapshot={**audit_snapshot, **exposure_audit},
        )
    combined_reject, combined_audit = _agent_combined_exposure_reject(
        context, approved_notional
    )
    audit_snapshot.update(combined_audit)
    if combined_reject is not None:
        return reject(
            combined_reject,
            requested_notional_usd=base_notional,
            audit_snapshot=audit_snapshot,
        )

    stop_loss_price = (
        context.market_price_usd * (ONE - stop_loss_pct)
    )
    take_profit_price = (
        context.market_price_usd
        * (ONE + stop_loss_pct * take_profit_rr)
        if take_profit_rr is not None
        else None
    )
    if uses_entry_risk_plan:
        audit_snapshot["research_entry_risk_plan"] = {
            key: (str(value) if isinstance(value, Decimal) else value)
            for key, value in entry_risk_plan.items()
        }

    if recovery_policy:
        reason = (
            "approved_entry_policy_reduced"
            if approved_notional < base_notional
            else "approved_entry"
        )
    else:
        reason = (
            "approved_entry_critic_reduced"
            if critic_reduced
            else "approved_entry"
        )

    return RiskApproval(
        approved=True,
        requested_action=action,
        approved_action=TradeAction.BUY,
        reason=reason,
        confidence=confidence,
        drawdown_pct=drawdown,
        requested_notional_usd=base_notional,
        approved_notional_usd=approved_notional,
        stop_loss_price_usd=stop_loss_price,
        take_profit_price_usd=take_profit_price,
        audit_snapshot=audit_snapshot,
    )
