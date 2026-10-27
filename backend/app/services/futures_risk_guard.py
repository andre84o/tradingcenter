"""Futures Risk Guard for the futures PAPER execution engine (phase C).

docs/okx-futures-long-short.md, "Futures Risk Guard".

Pure: no I/O except ``fetch_futures_agent_facts``, which only reads through a
cursor the caller passes in. Two stages:

* ``evaluate_futures_pre_trade``: cheap gates before a plan is computed
  (flag, LIVE, agent state, operator permissions, contract blockers,
  metadata, fees and funding model).
* ``evaluate_futures_plan``: the caps on the computed plan, evaluated inside
  the agent lock on the locked account and positions (leverage, notional,
  margin, margin utilization and the combined SPOT + FUTURES exposure), and
  since P3 every existing SPOT entry protection on the add
  (``risk.evaluate_entry_protections``: daily loss, drawdown, cooldown,
  PROBATION and the recovery sizing caps, colony exposure) plus
  ``max_position_pct`` per underlying asset across SPOT and FUTURES. Agent
  #1's fixed policy has no futures sizing, so her adds are refused. P4 adds
  the market-risk caps (``FuturesMarketLimits``): spread, slippage of the
  planned fills against the mid, the funding rate the position's side would
  pay, and the distance from mark to the liquidation price.

Risk-reducing operations (REDUCE, CLOSE, liquidation) always pass both
stages: a revoked permission, a disabled flag, a halted or paused agent
never trap an open position. They still need a non-invented price and valid
lot sizes, which the model checks.

Leverage never enlarges an exposure limit: every cap is applied to the
position NOTIONAL, never to the margin. Leverage only reduces the capital
tied up.
"""
from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime
from decimal import Decimal
from typing import Any, Mapping, Sequence

from app.domain.trading import (
    ADDING_EFFECTS,
    MarketType,
    OrderSide,
    PositionEffect,
    PositionSide,
)
from app.services.futures_paper_types import (
    ExecutionPlan,
    FuturesAccountState,
    FuturesMarketInputs,
    FuturesOrderRequest,
    FuturesPositionState,
    OrderOrigin,
    RejectCode,
    RiskDecision,
    SpotExposure,
)
from app.services.market_data.okx_futures import (
    FundingModel,
    assess_market_quality,
)
from app.services.paper_capital import underlying_asset
from app.services.risk_classes import risk_class as risk_class_limits
from app.services.risk import (
    RiskContext,
    autonomous_policy_applies,
    evaluate_entry_protections,
)
from app.services.trading_permissions import (
    FUTURES_LEVERAGE_HARD_CAP,
    AgentTradingPermissions,
    evaluate_trading_permission,
)

FUTURES_RISK_POLICY_VERSION = "futures-risk-guard-v1"
ZERO = Decimal("0")
ONE = Decimal("1")
# Same genome key and default as the SPOT Risk Guard (app.services.risk).
MAX_POSITION_PCT_KEY = "max_position_pct"
MAX_POSITION_PCT_DEFAULT = "0.20"


BPS = Decimal("10000")


@dataclass(frozen=True)
class FuturesMarketLimits:
    """P4 market-risk caps on a futures add (owner's decision 2026-10-24).

    The defaults are the decided values; settings may only tighten them
    (``Settings`` validation).
    """

    max_spread_bps: Decimal = Decimal("10")
    max_slippage_bps: Decimal = Decimal("20")
    max_paying_funding_rate: Decimal = Decimal("0.001")
    min_liquidation_distance_pct: Decimal = Decimal("0.15")

    @classmethod
    def from_settings(cls, settings: Any) -> "FuturesMarketLimits":
        defaults = cls()

        def dec(name: str, default: Decimal) -> Decimal:
            value = getattr(settings, name, None)
            return default if value is None else Decimal(str(value))

        return cls(
            max_spread_bps=dec(
                "paper_futures_max_spread_bps", defaults.max_spread_bps
            ),
            max_slippage_bps=dec(
                "paper_futures_max_slippage_bps", defaults.max_slippage_bps
            ),
            max_paying_funding_rate=dec(
                "paper_futures_max_paying_funding_rate",
                defaults.max_paying_funding_rate,
            ),
            min_liquidation_distance_pct=dec(
                "paper_futures_min_liquidation_distance_pct",
                defaults.min_liquidation_distance_pct,
            ),
        )

    def snapshot(self) -> dict[str, str]:
        return {
            "max_spread_bps": str(self.max_spread_bps),
            "max_slippage_bps": str(self.max_slippage_bps),
            "max_paying_funding_rate": str(self.max_paying_funding_rate),
            "min_liquidation_distance_pct": str(
                self.min_liquidation_distance_pct
            ),
        }


def evaluate_market_risk(
    *,
    plan: ExecutionPlan,
    inputs: FuturesMarketInputs | None,
    limits: FuturesMarketLimits,
) -> tuple[str | None, dict[str, Any]]:
    """Spread, slippage, funding and liquidation distance of an add (P4).

    Returns ``(reject_code, audit)``. Every value comes from the same market
    inputs and fills the plan was computed from; a missing value fails the
    add closed, nothing is assumed.
    """
    audit: dict[str, Any] = {"limits": limits.snapshot()}
    market = inputs.market if inputs is not None else None
    if market is None or market.bid_price is None or market.ask_price is None:
        return RejectCode.MARKET_MISSING, audit
    bid, ask = market.bid_price, market.ask_price
    mid = (bid + ask) / 2
    if bid <= ZERO or ask < bid or mid <= ZERO:
        return RejectCode.MARKET_MISSING, audit
    spread_bps = (ask - bid) / mid * BPS
    audit["spread_bps"] = str(spread_bps)
    if spread_bps > limits.max_spread_bps:
        return RejectCode.SPREAD_CAP, audit

    filled = sum((fill.contracts for fill in plan.fills), ZERO)
    if filled <= ZERO:
        return RejectCode.NO_LIQUIDITY, audit
    vwap = (
        sum((fill.price_native * fill.contracts for fill in plan.fills), ZERO)
        / filled
    )
    buys = OrderSide(plan.order_side) is OrderSide.BUY
    slippage_bps = ((vwap - mid) if buys else (mid - vwap)) / mid * BPS
    audit["average_fill_price_native"] = str(vwap)
    audit["slippage_bps"] = str(slippage_bps)
    if slippage_bps > limits.max_slippage_bps:
        return RejectCode.SLIPPAGE_CAP, audit

    side = PositionSide(plan.position_after.side)
    if inputs.funding_model is FundingModel.PERIODIC_VERIFIED:
        rate = market.funding.rate
        audit["funding_rate"] = str(rate) if rate is not None else None
        if rate is None:
            # no_rate_published is not "no funding".
            return RejectCode.FUNDING_RATE_UNKNOWN, audit
        pays = rate > ZERO if side is PositionSide.LONG else rate < ZERO
        audit["funding_paid_by_side"] = pays
        if pays and abs(rate) > limits.max_paying_funding_rate:
            return RejectCode.FUNDING_RATE_CAP, audit

    mark = market.mark_price
    liquidation = plan.position_after.liquidation_price_native
    audit["mark_price"] = str(mark)
    audit["liquidation_price_native"] = (
        str(liquidation) if liquidation is not None else None
    )
    if mark is None or mark <= ZERO:
        return RejectCode.LIQUIDATION_PENDING, audit
    if liquidation is None:
        # The model leaves no price only for a LONG whose margin covers the
        # whole notional (leverage <= 1: it cannot be liquidated). Anything
        # else is an unknown distance and fails closed.
        if not (
            side is PositionSide.LONG and plan.position_after.leverage <= ONE
        ):
            return RejectCode.LIQUIDATION_PENDING, audit
        distance = ONE
    else:
        distance = (
            (mark - liquidation) / mark
            if side is PositionSide.LONG
            else (liquidation - mark) / mark
        )
    audit["liquidation_distance_pct"] = str(distance)
    if distance < limits.min_liquidation_distance_pct:
        return RejectCode.LIQUIDATION_PENDING, audit
    return None, audit


def evaluate_protective_levels(
    *,
    plan: ExecutionPlan,
    inputs: FuturesMarketInputs | None,
) -> tuple[str | None, dict[str, Any]]:
    """Stop-loss / take-profit of the position after an add (P5).

    LONG: liquidation < stop-loss < mark < take-profit; SHORT mirrored. The
    stop-loss is required, the take-profit optional. Mark is the trigger
    price of the monitor (``run_protective_exits``).
    """
    after = plan.position_after
    stop, take = after.stop_loss_price_native, after.take_profit_price_native
    market = inputs.market if inputs is not None else None
    audit: dict[str, Any] = {
        "stop_loss_price_native": str(stop) if stop is not None else None,
        "take_profit_price_native": str(take) if take is not None else None,
    }
    if stop is None:
        return RejectCode.STOP_LOSS_REQUIRED, audit
    if market is None or market.mark_price is None:
        return RejectCode.MARKET_MISSING, audit
    mark = market.mark_price
    liquidation = after.liquidation_price_native
    if PositionSide(after.side) is PositionSide.LONG:
        valid = (
            stop < mark
            and (liquidation is None or stop > liquidation)
            and (take is None or take > mark)
        )
    else:
        valid = (
            stop > mark
            and (liquidation is None or stop < liquidation)
            and (take is None or take < mark)
        )
    if not valid:
        return RejectCode.PROTECTIVE_LEVELS_INVALID, audit
    return None, audit


def genome_max_position_pct(genome: Mapping[str, Any] | None) -> Decimal:
    """``max_position_pct`` exactly as ``risk.evaluate_risk`` reads it."""
    try:
        return Decimal(
            str((genome or {}).get(MAX_POSITION_PCT_KEY, MAX_POSITION_PCT_DEFAULT))
        )
    except Exception:
        return Decimal(MAX_POSITION_PCT_DEFAULT)


@dataclass(frozen=True)
class FuturesAgentFacts:
    """Agent state the futures Risk Guard needs; read, never written."""

    agent_id: str
    status: str
    net_equity_usd: Decimal
    execution_halted: bool
    entries_paused: bool
    max_position_pct: Decimal
    execution_mode: str = "paper"
    lifecycle_state: str = "ACTIVE"

    def snapshot(self) -> dict[str, Any]:
        return {
            "agent_id": self.agent_id,
            "status": self.status,
            "net_equity_usd": str(self.net_equity_usd),
            "execution_halted": self.execution_halted,
            "entries_paused": self.entries_paused,
            "max_position_pct": str(self.max_position_pct),
            "execution_mode": self.execution_mode,
            "lifecycle_state": self.lifecycle_state,
        }


def futures_agent_facts_from_row(
    agent: Mapping[str, Any],
    *,
    entries_paused: bool,
) -> FuturesAgentFacts:
    """Build facts from an ``agents`` row and the PAPER entry pause."""
    try:
        net_equity = Decimal(str(agent.get("net_equity_usd")))
        if not net_equity.is_finite():
            net_equity = ZERO
    except Exception:
        net_equity = ZERO
    return FuturesAgentFacts(
        agent_id=str(agent.get("id")),
        status=str(agent.get("status") or ""),
        net_equity_usd=net_equity,
        execution_halted=bool(agent.get("execution_halted")),
        entries_paused=bool(entries_paused),
        max_position_pct=(
            risk_class_limits(agent.get("risk_class")).max_position_pct
            if risk_class_limits(agent.get("risk_class")) is not None
            else genome_max_position_pct(agent.get("genome"))
        ),
        execution_mode=str(agent.get("execution_mode") or ""),
        lifecycle_state=str(agent.get("lifecycle_state") or "ACTIVE").upper(),
    )


async def fetch_futures_agent_facts(cur: Any, agent_id: Any) -> FuturesAgentFacts:
    """Read the facts through ``cur`` (a dict-row psycopg cursor).

    Usable inside the engine's agent-lock transaction. The PAPER entry pause
    is the database-level ``paper_entry_control`` singleton (migration 087,
    docs/paper-entry-pause.md); a missing row counts as paused, exactly as
    the ``enforce_paper_entry_pause`` trigger treats it. A missing agent
    raises ``LookupError``.
    """
    await cur.execute(
        """
        select id, status, execution_mode, execution_halted,
               lifecycle_state, net_equity_usd, genome
          from public.agents
         where id = %s
        """,
        (agent_id,),
    )
    agent = await cur.fetchone()
    if agent is None:
        raise LookupError(f"agent not found: {agent_id}")
    await cur.execute(
        """
        select entries_paused
          from public.paper_entry_control
         where singleton = true
        """
    )
    control = await cur.fetchone()
    entries_paused = control is None or control["entries_paused"] is not False
    return futures_agent_facts_from_row(
        dict(agent), entries_paused=entries_paused
    )


def _adds_exposure(request: FuturesOrderRequest) -> bool:
    return (
        request.effect in ADDING_EFFECTS
        and request.origin is not OrderOrigin.LIQUIDATION
    )


def _base_snapshot(stage: str, request: FuturesOrderRequest) -> dict[str, Any]:
    return {
        "policy_version": FUTURES_RISK_POLICY_VERSION,
        "stage": stage,
        "request": {
            "agent_id": str(request.agent_id),
            "symbol": request.symbol,
            "side": request.side.value,
            "effect": request.effect.value,
            "contracts": str(request.contracts),
            "leverage": (
                str(request.leverage) if request.leverage is not None else None
            ),
            "origin": request.origin.value,
        },
    }


def _agent_gate(agent: FuturesAgentFacts) -> RejectCode | None:
    if agent.status != "active" or agent.execution_mode != "paper":
        return RejectCode.AGENT_NOT_ACTIVE
    if agent.lifecycle_state in {"RETIRED", "DEAD"}:
        return RejectCode.AGENT_NOT_ACTIVE
    if agent.execution_halted:
        return RejectCode.EXECUTION_HALTED
    if agent.entries_paused:
        return RejectCode.ENTRIES_PAUSED
    return None


def _tier_max_leverage(
    inputs: FuturesMarketInputs | None, contracts: Decimal
) -> Decimal | None:
    if inputs is None:
        return None
    for tier in inputs.tiers:
        if tier.min_size <= contracts <= tier.max_size:
            return tier.max_leverage
    return None


def effective_leverage_cap(
    *,
    permissions: AgentTradingPermissions,
    inputs: FuturesMarketInputs | None = None,
    contracts: Decimal | None = None,
) -> Decimal:
    """min(hard cap 3, permission, instrument max, tier max when published)."""
    caps = [FUTURES_LEVERAGE_HARD_CAP, permissions.max_leverage]
    if inputs is not None and inputs.instrument is not None:
        if inputs.instrument.max_leverage is not None:
            caps.append(inputs.instrument.max_leverage)
    if contracts is not None:
        tier_cap = _tier_max_leverage(inputs, contracts)
        if tier_cap is not None:
            caps.append(tier_cap)
    return min(caps)


def _permission_reject(reason: str) -> RejectCode:
    if reason in {"leverage_above_permission", "leverage_below_one"}:
        return RejectCode.LEVERAGE_ABOVE_CAP
    if reason == "notional_above_permission":
        return RejectCode.POSITION_NOTIONAL_CAP
    return RejectCode.PERMISSION_DENIED


def evaluate_futures_pre_trade(
    *,
    request: FuturesOrderRequest,
    inputs: FuturesMarketInputs | None,
    permissions: AgentTradingPermissions,
    agent: FuturesAgentFacts,
    flag_enabled: bool,
    now: datetime,
    live_requested: bool = False,
    max_market_age_seconds: Decimal | None = None,
) -> RiskDecision:
    """Cheap gates before planning.

    ``max_market_age_seconds`` (optional) additionally applies
    ``okx_futures.assess_market_quality`` to adds; without it the model's
    own freshness checks decide. ``live_requested`` refuses any LIVE futures
    request outright (there is no LIVE futures venue).
    """
    snapshot = _base_snapshot("pre_trade", request)
    snapshot["agent"] = agent.snapshot()
    snapshot["flag_enabled"] = bool(flag_enabled)
    snapshot["evaluated_at"] = now.isoformat()

    def decide(approved: bool, reason: str, **extra: Any) -> RiskDecision:
        return RiskDecision(approved, str(reason), {**snapshot, **extra})

    if live_requested:
        return decide(False, RejectCode.LIVE_NOT_SUPPORTED)
    if request.market_type is not MarketType.FUTURES:
        return decide(False, RejectCode.INVALID_INTENT)
    if request.contracts <= ZERO:
        return decide(False, RejectCode.INVALID_INTENT)
    if request.origin is OrderOrigin.LIQUIDATION and request.effect not in {
        PositionEffect.REDUCE,
        PositionEffect.CLOSE,
    }:
        return decide(False, RejectCode.INVALID_INTENT)
    # P5: a protective exit only closes; a reduce never carries levels.
    if (
        request.origin is OrderOrigin.PROTECTIVE_EXIT
        and request.effect is not PositionEffect.CLOSE
    ):
        return decide(False, RejectCode.INVALID_INTENT)
    if not _adds_exposure(request) and (
        request.stop_loss_price_native is not None
        or request.take_profit_price_native is not None
    ):
        return decide(False, RejectCode.INVALID_INTENT)

    if not _adds_exposure(request):
        # Reduce/close/liquidation: permissions and the flag never trap a
        # position. Only a structurally valid futures symbol is required.
        permission = evaluate_trading_permission(
            permissions,
            market_type=MarketType.FUTURES,
            position_side=request.side,
            symbol=request.symbol,
            reduces_exposure=True,
        )
        if not permission.allowed:
            return decide(
                False,
                RejectCode.INVALID_INTENT,
                permission={"reason": permission.reason},
            )
        return decide(True, "risk_reducing_allowed")

    if not flag_enabled:
        return decide(False, RejectCode.FLAG_DISABLED)
    agent_reject = _agent_gate(agent)
    if agent_reject is not None:
        return decide(False, agent_reject)
    if agent.net_equity_usd <= ZERO:
        return decide(False, RejectCode.INSUFFICIENT_MARGIN)

    # Direction and symbol first, before any market input is looked at.
    if request.effect is PositionEffect.OPEN and request.leverage is None:
        return decide(False, RejectCode.INVALID_INTENT)
    leverage = request.leverage if request.leverage is not None else ONE
    permission = evaluate_trading_permission(
        permissions,
        market_type=MarketType.FUTURES,
        position_side=request.side,
        symbol=request.symbol,
        reduces_exposure=False,
        leverage=leverage,
        # The notional is only known after planning; zero lets the
        # direction/symbol/leverage checks run now. The plan stage repeats
        # the check with the real resulting notional.
        resulting_notional_usd=ZERO,
    )
    if not permission.allowed:
        return decide(
            False,
            _permission_reject(permission.reason),
            permission={"reason": permission.reason},
        )

    if inputs is None or inputs.instrument is None:
        return decide(False, RejectCode.METADATA_MISSING)
    if inputs.contract_blockers:
        return decide(
            False,
            RejectCode.CONTRACT_BLOCKED,
            contract_blockers=list(inputs.contract_blockers),
        )
    if not inputs.tiers:
        return decide(False, RejectCode.TIERS_MISSING)
    if inputs.fees is None:
        return decide(False, RejectCode.FEES_UNVERIFIED)
    if inputs.funding_model is FundingModel.UNKNOWN:
        return decide(False, RejectCode.FUNDING_UNKNOWN)
    if inputs.market is None:
        return decide(False, RejectCode.MARKET_MISSING)
    if request.effect is PositionEffect.OPEN:
        cap = effective_leverage_cap(
            permissions=permissions,
            inputs=inputs,
            contracts=request.contracts,
        )
        if leverage > cap:
            return decide(
                False,
                RejectCode.LEVERAGE_ABOVE_CAP,
                effective_leverage_cap=str(cap),
            )
    if max_market_age_seconds is not None:
        quality = assess_market_quality(
            inputs.market, now=now, max_age_seconds=max_market_age_seconds
        )
        if not quality["usable"]:
            return decide(False, RejectCode.MARKET_STALE, market_quality=quality)
    return decide(True, "pre_trade_allowed")


def evaluate_futures_plan(
    *,
    plan: ExecutionPlan,
    permissions: AgentTradingPermissions,
    account: FuturesAccountState,
    positions: Sequence[FuturesPositionState],
    position_marks_usd: Mapping[str, Decimal],
    spot_exposure: SpotExposure,
    agent: FuturesAgentFacts,
    params_max_combined_exposure_pct: Decimal,
    inputs: FuturesMarketInputs | None = None,
    added_notional_usd: Decimal | None = None,
    futures_unrealized_pnl_usd: Decimal | None = None,
    entry_context: RiskContext | None = None,
    now: datetime | None = None,
    market_limits: FuturesMarketLimits | None = None,
) -> RiskDecision:
    """Caps on a computed plan, from the locked account and positions.

    ``position_marks_usd`` maps every open futures symbol to its |notional|
    at mark in USD; a missing mark for an open position fails an add closed.
    ``added_notional_usd`` defaults to ``reserved_margin_delta_usd x
    leverage`` (initial margin = notional at fill / leverage).
    ``futures_unrealized_pnl_usd`` is the agent's summed futures unrealized
    PnL; only a loss reduces the available margin, a gain is never usable.
    ``entry_context`` is the agent's SPOT Risk Guard context (the colony's
    ``_risk_context``); an add without it is refused (fail closed).
    """
    request = plan.request
    snapshot = _base_snapshot("plan", request)
    snapshot["agent"] = agent.snapshot()

    def decide(approved: bool, reason: str, **extra: Any) -> RiskDecision:
        snapshot.update(extra)
        return RiskDecision(approved, str(reason), dict(snapshot))

    if not _adds_exposure(request) or plan.reduce_only:
        if request.effect in ADDING_EFFECTS:
            return decide(False, RejectCode.INVALID_INTENT)
        return decide(True, "risk_reducing_allowed")

    agent_reject = _agent_gate(agent)
    if agent_reject is not None:
        return decide(False, agent_reject)
    net_equity = agent.net_equity_usd
    if net_equity <= ZERO:
        return decide(False, RejectCode.INSUFFICIENT_MARGIN)

    after = plan.position_after
    leverage = after.leverage
    lev_cap = effective_leverage_cap(
        permissions=permissions, inputs=inputs, contracts=after.contracts
    )
    if leverage < ONE or leverage > lev_cap:
        return decide(
            False,
            RejectCode.LEVERAGE_ABOVE_CAP,
            leverage=str(leverage),
            effective_leverage_cap=str(lev_cap),
        )

    margin_delta = plan.reserved_margin_delta_usd
    if margin_delta < ZERO:
        return decide(False, RejectCode.INVALID_INTENT)
    added = (
        added_notional_usd
        if added_notional_usd is not None
        else margin_delta * leverage
    )
    if added < ZERO:
        return decide(False, RejectCode.INVALID_INTENT)

    # Every open futures position needs a mark; never value one at zero.
    other_notional = ZERO
    existing_notional = ZERO
    missing: list[str] = []
    for position in positions:
        mark = position_marks_usd.get(position.symbol)
        if mark is None:
            missing.append(position.symbol)
            continue
        if position.symbol == request.symbol:
            existing_notional = abs(mark)
        else:
            other_notional += abs(mark)
    has_position = any(
        position.symbol == request.symbol for position in positions
    )
    if (plan.position_before is not None) != has_position:
        # The plan and the locked positions disagree: stale state.
        return decide(False, RejectCode.STALE_STATE)
    if missing:
        return decide(
            False, RejectCode.MARKET_MISSING, missing_marks=sorted(missing)
        )
    resulting_notional = existing_notional + added

    # P3: the agent's existing entry protections apply to a futures add.
    if entry_context is None:
        return decide(False, RejectCode.ENTRY_PROTECTIONS_MISSING)
    if autonomous_policy_applies(entry_context):
        return decide(False, RejectCode.AUTONOMOUS_POLICY_FUTURES)
    protection = evaluate_entry_protections(
        context=entry_context, added_notional_usd=added, now=now
    )
    snapshot["entry_protections"] = protection.audit
    if not protection.allowed:
        return decide(False, str(protection.reason))

    # P4: market-risk caps on the planned fills.
    if market_limits is None:
        return decide(False, RejectCode.MARKET_LIMITS_MISSING)
    market_reject, market_audit = evaluate_market_risk(
        plan=plan, inputs=inputs, limits=market_limits
    )
    snapshot["market_risk"] = market_audit
    if market_reject is not None:
        return decide(False, str(market_reject))

    # P5: the position must leave with a stop-loss between its liquidation
    # price and mark, and any take-profit on the other side of mark.
    levels_reject, levels_audit = evaluate_protective_levels(
        plan=plan, inputs=inputs
    )
    snapshot["protective_levels"] = levels_audit
    if levels_reject is not None:
        return decide(False, str(levels_reject))

    permission = evaluate_trading_permission(
        permissions,
        market_type=MarketType.FUTURES,
        position_side=request.side,
        symbol=request.symbol,
        reduces_exposure=False,
        leverage=leverage,
        resulting_notional_usd=resulting_notional,
    )
    # max_position_pct per underlying asset (SPOT + FUTURES), reduced by the
    # recovery policy's sizing cap (PROBATION, drawdown, reactivation).
    max_position_notional = (
        net_equity * max(ZERO, agent.max_position_pct) * protection.sizing_cap
    )
    same_underlying_spot = max(
        ZERO,
        Decimal(
            str(
                (spot_exposure.by_underlying or {}).get(
                    underlying_asset(request.symbol), ZERO
                )
            )
        ),
    )
    underlying_notional = resulting_notional + same_underlying_spot
    reserved_after = account.reserved_margin_usd + margin_delta
    utilization_after = reserved_after / net_equity
    combined_cap = net_equity * params_max_combined_exposure_pct
    combined_after = (
        max(ZERO, spot_exposure.gross_notional_usd)
        + other_notional
        + resulting_notional
    )
    upnl = futures_unrealized_pnl_usd or ZERO
    available = account.free_cash_usd + min(ZERO, upnl)
    # cash_delta_usd is negative for fees on an add (a maker rebate > 0 is
    # never counted in advance).
    required = margin_delta + max(ZERO, -plan.cash_delta_usd)
    snapshot["caps"] = {
        "leverage": str(leverage),
        "effective_leverage_cap": str(lev_cap),
        "added_notional_usd": str(added),
        "existing_notional_usd": str(existing_notional),
        "resulting_notional_usd": str(resulting_notional),
        "permission_max_position_notional_usd": (
            str(permissions.max_position_notional_usd)
            if permissions.max_position_notional_usd is not None
            else None
        ),
        "genome_max_position_pct": str(agent.max_position_pct),
        "entry_sizing_cap": str(protection.sizing_cap),
        "genome_max_position_notional_usd": str(max_position_notional),
        "same_underlying_spot_notional_usd": str(same_underlying_spot),
        "underlying_notional_after_usd": str(underlying_notional),
        "reserved_margin_after_usd": str(reserved_after),
        "margin_utilization_after": str(utilization_after),
        "permission_max_margin_utilization_pct": (
            str(permissions.max_margin_utilization_pct)
            if permissions.max_margin_utilization_pct is not None
            else None
        ),
        "spot_gross_notional_usd": str(spot_exposure.gross_notional_usd),
        "other_futures_notional_usd": str(other_notional),
        "combined_exposure_after_usd": str(combined_after),
        "combined_exposure_cap_usd": str(combined_cap),
        "max_combined_exposure_pct": str(params_max_combined_exposure_pct),
        "free_cash_usd": str(account.free_cash_usd),
        "futures_unrealized_pnl_usd": str(upnl),
        "available_for_margin_usd": str(available),
        "required_cash_usd": str(required),
    }
    if not permission.allowed:
        return decide(
            False,
            _permission_reject(permission.reason),
            permission={"reason": permission.reason},
        )
    if underlying_notional > max_position_notional:
        return decide(False, RejectCode.POSITION_NOTIONAL_CAP)
    if required > available:
        return decide(False, RejectCode.INSUFFICIENT_MARGIN)
    if reserved_after > account.cash_balance_usd:
        return decide(False, RejectCode.INSUFFICIENT_MARGIN)
    assert permissions.max_margin_utilization_pct is not None
    if utilization_after > permissions.max_margin_utilization_pct:
        return decide(False, RejectCode.MARGIN_UTILIZATION_CAP)
    if combined_after > combined_cap:
        return decide(False, RejectCode.COMBINED_EXPOSURE_CAP)
    return decide(True, "futures_plan_allowed")


# Valuation of open futures positions for the common capital base ------------

LEDGER_CURRENCY = "USD"


@dataclass(frozen=True)
class FuturesPositionValuation:
    """One open futures position valued at mark in the USD ledger.

    ``unrealized_pnl_usd`` and ``notional_usd`` are ``None`` when the mark or
    a needed FX quote is missing or older than the allowed age; the caller
    must then fail closed (equity: skip the refresh, never show the entry
    value; exposure: use ``conservative_notional_usd``).
    ``conservative_notional_usd`` is never zero: the fresh mark notional, or
    else the largest of the entry notional, the margin x leverage notional
    and the last known (stale) mark notional.
    """

    agent_id: str
    symbol: str
    side: str
    base_quantity: Decimal
    unrealized_pnl_usd: Decimal | None
    notional_usd: Decimal | None
    conservative_notional_usd: Decimal
    mark_price_native: Decimal | None
    mark_observed_at: datetime | None
    reason: str | None = None

    def snapshot(self) -> dict[str, Any]:
        return {
            "agent_id": self.agent_id,
            "symbol": self.symbol,
            "side": self.side,
            "base_quantity": str(self.base_quantity),
            "unrealized_pnl_usd": (
                str(self.unrealized_pnl_usd)
                if self.unrealized_pnl_usd is not None
                else None
            ),
            "notional_usd": (
                str(self.notional_usd) if self.notional_usd is not None else None
            ),
            "conservative_notional_usd": str(self.conservative_notional_usd),
            "mark_price_native": (
                str(self.mark_price_native)
                if self.mark_price_native is not None
                else None
            ),
            "mark_observed_at": (
                self.mark_observed_at.isoformat()
                if self.mark_observed_at is not None
                else None
            ),
            "reason": self.reason,
        }


def _dec(value: Any) -> Decimal | None:
    if value is None:
        return None
    try:
        parsed = Decimal(str(value))
    except Exception:
        return None
    return parsed if parsed.is_finite() else None


def _convert(
    amount: Decimal,
    *,
    base: str,
    quote: str,
    fx: Mapping[tuple[str, str], Any],
    now: datetime,
    max_age_seconds: Decimal | None,
    conservative_high: bool = False,
) -> Decimal | None:
    """Sign-aware conversion; identity only for the same currency code."""
    if base == quote:
        return amount
    quote_row = fx.get((base, quote))
    if quote_row is None:
        return None
    if max_age_seconds is not None:
        age = Decimal(str((now - quote_row.observed_at).total_seconds()))
        if age > max_age_seconds:
            return None
    if conservative_high:
        return amount * quote_row.ask
    return amount * (quote_row.bid if amount >= ZERO else quote_row.ask)


def value_futures_position(
    *,
    position: Mapping[str, Any],
    mark: Mapping[str, Any] | None,
    fx: Mapping[tuple[str, str], Any],
    now: datetime,
    max_age_seconds: Decimal,
) -> FuturesPositionValuation:
    """Value one ``paper_positions`` FUTURES row at the latest mark.

    ``mark`` is the latest ``futures_market_snapshots`` row for the symbol
    (``price_currency``, ``mark_price``, ``mark_observed_at``). LONG uPnL =
    base_qty x (mark - entry), SHORT = base_qty x (entry - mark), in the
    price currency, converted price -> settle -> USD.
    """
    agent_id = str(position.get("agent_id"))
    symbol = str(position.get("symbol"))
    side = str(position.get("position_side") or "").upper()
    quantity = abs(_dec(position.get("quantity")) or ZERO)
    entry_native = _dec(position.get("average_entry_price_native"))
    price_ccy = str(position.get("price_currency") or "").upper()
    settle_ccy = str(position.get("settle_currency") or "").upper()

    fallbacks: list[Decimal] = []
    entry_usd = _dec(position.get("average_entry_price_usd"))
    if entry_usd is not None and entry_usd > ZERO:
        fallbacks.append(quantity * entry_usd)
    margin = _dec(position.get("initial_margin_usd"))
    leverage = _dec(position.get("leverage"))
    if margin is not None and leverage is not None and margin > ZERO:
        fallbacks.append(margin * max(leverage, ONE))

    mark_price = _dec((mark or {}).get("mark_price"))
    mark_at = (mark or {}).get("mark_observed_at")
    mark_ccy = str((mark or {}).get("price_currency") or "").upper()

    def result(
        upnl: Decimal | None,
        notional: Decimal | None,
        reason: str | None,
    ) -> FuturesPositionValuation:
        candidates = list(fallbacks)
        if notional is not None:
            conservative = notional
        else:
            if (
                mark_price is not None
                and price_ccy
                and settle_ccy
                and mark_ccy == price_ccy
            ):
                last = _convert(
                    quantity * mark_price,
                    base=price_ccy, quote=settle_ccy, fx=fx, now=now,
                    max_age_seconds=None, conservative_high=True,
                )
                if last is not None:
                    last = _convert(
                        last, base=settle_ccy, quote=LEDGER_CURRENCY, fx=fx,
                        now=now, max_age_seconds=None, conservative_high=True,
                    )
                if last is not None:
                    candidates.append(abs(last))
            conservative = max(candidates) if candidates else ZERO
        return FuturesPositionValuation(
            agent_id=agent_id,
            symbol=symbol,
            side=side,
            base_quantity=quantity,
            unrealized_pnl_usd=upnl,
            notional_usd=notional,
            conservative_notional_usd=conservative,
            mark_price_native=mark_price,
            mark_observed_at=mark_at,
            reason=reason,
        )

    if side not in {"LONG", "SHORT"} or quantity <= ZERO:
        return result(None, None, "futures_position_invalid")
    if not price_ccy or not settle_ccy or entry_native is None:
        return result(None, None, "futures_position_currency_unknown")
    if mark is None or mark_price is None or mark_at is None:
        return result(None, None, "mark_unavailable")
    if mark_ccy != price_ccy:
        return result(None, None, "mark_currency_mismatch")
    age = Decimal(str((now - mark_at).total_seconds()))
    if age > max_age_seconds:
        return result(None, None, "mark_stale")

    if side == "LONG":
        upnl_price = quantity * (mark_price - entry_native)
    else:
        upnl_price = quantity * (entry_native - mark_price)
    upnl_settle = _convert(
        upnl_price, base=price_ccy, quote=settle_ccy, fx=fx, now=now,
        max_age_seconds=max_age_seconds,
    )
    notional_settle = _convert(
        quantity * mark_price, base=price_ccy, quote=settle_ccy, fx=fx,
        now=now, max_age_seconds=max_age_seconds, conservative_high=True,
    )
    if upnl_settle is None or notional_settle is None:
        return result(None, None, "fx_unavailable")
    upnl_usd = _convert(
        upnl_settle, base=settle_ccy, quote=LEDGER_CURRENCY, fx=fx, now=now,
        max_age_seconds=max_age_seconds,
    )
    notional_usd = _convert(
        notional_settle, base=settle_ccy, quote=LEDGER_CURRENCY, fx=fx,
        now=now, max_age_seconds=max_age_seconds, conservative_high=True,
    )
    if upnl_usd is None or notional_usd is None:
        return result(None, None, "fx_unavailable")
    return result(upnl_usd, abs(notional_usd), None)


__all__ = [
    "FUTURES_RISK_POLICY_VERSION",
    "FuturesAgentFacts",
    "FuturesPositionValuation",
    "effective_leverage_cap",
    "evaluate_futures_plan",
    "evaluate_futures_pre_trade",
    "fetch_futures_agent_facts",
    "futures_agent_facts_from_row",
    "genome_max_position_pct",
    "value_futures_position",
]
