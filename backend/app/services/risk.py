from dataclasses import dataclass
from datetime import datetime, timezone
from decimal import Decimal
from typing import Any

from app.domain.models import TradeAction

ZERO = Decimal("0")
ONE = Decimal("1")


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
    event_risk: Decimal = ZERO
    critic_risk_level: str = "low"
    critic_block_entry: bool = False
    critic_high_risk_size_multiplier: Decimal = Decimal("0.50")
    colony_starting_net_equity_usd: Decimal = ZERO
    colony_current_net_equity_usd: Decimal = ZERO
    colony_total_exposure_usd: Decimal = ZERO
    colony_max_daily_loss_pct: Decimal = ZERO
    colony_max_total_exposure_pct: Decimal = ZERO


@dataclass(frozen=True)
class RiskApproval:
    approved: bool
    requested_action: TradeAction
    approved_action: TradeAction | None
    reason: str
    confidence: Decimal
    drawdown_pct: Decimal
    approved_notional_usd: Decimal
    stop_loss_price_usd: Decimal | None
    take_profit_price_usd: Decimal | None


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


def evaluate_risk(
    *,
    action: TradeAction,
    confidence: Decimal,
    context: RiskContext,
    fee_bps: Decimal = Decimal("40"),
    forced_exit_reason: str | None = None,
    now: datetime | None = None,
) -> RiskApproval:
    current_time = now or datetime.now(timezone.utc)
    peak = max(context.peak_net_equity_usd, ZERO)
    drawdown = (
        ZERO
        if peak <= ZERO
        else max(ZERO, (peak - context.net_equity_usd) / peak)
    )

    def reject(reason: str) -> RiskApproval:
        return RiskApproval(
            approved=False,
            requested_action=action,
            approved_action=None,
            reason=reason,
            confidence=confidence,
            drawdown_pct=drawdown,
            approved_notional_usd=ZERO,
            stop_loss_price_usd=None,
            take_profit_price_usd=None,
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
        return RiskApproval(
            approved=True,
            requested_action=action,
            approved_action=TradeAction.CLOSE,
            reason=forced_exit_reason,
            confidence=confidence,
            drawdown_pct=drawdown,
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
            approved_notional_usd=(
                context.position_quantity * context.market_price_usd
            ),
            stop_loss_price_usd=None,
            take_profit_price_usd=None,
        )

    colony_start = max(
        ZERO,
        context.colony_starting_net_equity_usd,
    )
    colony_current = max(
        ZERO,
        context.colony_current_net_equity_usd,
    )
    colony_daily_loss = max(
        ZERO,
        colony_start - colony_current,
    )
    colony_daily_loss_pct = (
        ZERO
        if colony_start <= ZERO
        else colony_daily_loss / colony_start
    )
    max_colony_daily_loss = max(
        ZERO,
        context.colony_max_daily_loss_pct,
    )
    if (
        max_colony_daily_loss > ZERO
        and colony_daily_loss_pct >= max_colony_daily_loss
    ):
        return reject("colony_daily_loss_guard")

    if context.critic_block_entry:
        return reject("critic_entry_block")

    max_event_risk = _decimal(
        context.genome,
        "max_event_risk",
        "0.75",
    )
    event_risk = max(ZERO, min(ONE, context.event_risk))
    if event_risk >= max_event_risk:
        return reject("event_risk_guard")

    min_confidence = _decimal(
        context.genome,
        "min_confidence",
        "0.35",
    )
    if confidence < min_confidence:
        return reject("confidence_below_threshold")

    max_drawdown = _decimal(
        context.genome,
        "max_drawdown_pct",
        "0.20",
    )
    if drawdown >= max_drawdown:
        return reject("max_drawdown_guard")

    cooldown_minutes = int(
        context.genome.get("cooldown_minutes", 30)
    )
    if _cooldown_active(
        context.last_trade_at,
        cooldown_minutes,
        current_time,
    ):
        return reject("trade_cooldown")

    if action != TradeAction.BUY:
        return reject("unsupported_action")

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

    if stop_loss_pct <= ZERO:
        return reject("invalid_stop_loss")

    existing_notional = (
        context.position_quantity * context.market_price_usd
    )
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
    approved_notional = min(
        remaining_capacity,
        risk_based_notional,
        entry_cash_capacity,
    )

    critic_reduced = False
    if context.critic_risk_level.strip().lower() == "high":
        multiplier = max(
            ZERO,
            min(ONE, context.critic_high_risk_size_multiplier),
        )
        approved_notional *= multiplier
        critic_reduced = True

    if approved_notional < min_notional:
        return reject(
            "critic_high_risk_below_min_notional"
            if critic_reduced
            else "insufficient_risk_capacity"
        )

    max_colony_exposure = max(
        ZERO,
        context.colony_max_total_exposure_pct,
    )
    if max_colony_exposure > ZERO:
        current_exposure = max(
            ZERO,
            context.colony_total_exposure_usd,
        )
        allowed_exposure = (
            colony_current * max_colony_exposure
        )
        projected_exposure = (
            current_exposure + approved_notional
        )
        if (
            colony_current <= ZERO
            or projected_exposure > allowed_exposure
        ):
            return reject("colony_total_exposure_guard")

    stop_loss_price = (
        context.market_price_usd * (ONE - stop_loss_pct)
    )
    take_profit_price = (
        context.market_price_usd
        * (ONE + stop_loss_pct * take_profit_rr)
    )

    return RiskApproval(
        approved=True,
        requested_action=action,
        approved_action=TradeAction.BUY,
        reason=(
            "approved_entry_critic_reduced"
            if critic_reduced
            else "approved_entry"
        ),
        confidence=confidence,
        drawdown_pct=drawdown,
        approved_notional_usd=approved_notional,
        stop_loss_price_usd=stop_loss_price,
        take_profit_price_usd=take_profit_price,
    )
