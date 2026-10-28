"""PAPER Shadow as a paper account (S4 step A).

docs/self-improving-system-plan.md, "S4. Framåtriktad bevisning i PAPER", and
docs/architecture.md, "PAPER Shadow ledger". Every Shadow run keeps two
virtual paper accounts, one per side (the Champion's and the Challenger's
frozen strategy version). On every Intelligence run each side trades its
Shadow decision with PAPER's own parts, so the measurement is money, not
signal quality:

* sizing, stops and take-profit from Risk Guard (``evaluate_risk``) with the
  side's own account, the ATR entry plan of a research genome and, while
  ``PAPER_RISK_CLASSES_ENABLED``, the risk class rules
  (``risk_classes.evaluate_risk_class``: a side starts in LOW and a class
  drawdown breach means the strategy failed: its positions are closed and
  the side stops trading);
* fills from ``execute_paper_order`` with PAPER's fee (``paper_spot_fee``)
  and slippage;
* exits as in PAPER's colony fallback: stop (or the ATR chandelier trail),
  take-profit, maximum holding time, then the validated scale-out.

Known differences from a PAPER agent, all recorded in the step: a side
fills at the decision's reference price (the Intelligence run's quant
price) ± slippage, not at the live bid/ask, and its exits are checked once
per Intelligence run, not on realtime ticks; colony-wide caps do not apply
to it. It has no execution authority and writes no agent table.

Pure: no database, no clock. ``step_side`` takes the side's state after its
previous step and returns the new state with its events; the repository
stores both append-only (migration 120).
"""
from __future__ import annotations

from dataclasses import dataclass, replace
from datetime import datetime, timedelta
from decimal import Decimal
from typing import Any, Mapping
from uuid import UUID, uuid5

from app.domain.models import PaperOrderRequest, TradeAction
from app.services.paper import PaperTradeError, execute_paper_order
from app.services.paper_research_exits import (
    RESEARCH_PARTIAL_EXIT,
    paper_atr_trail,
    paper_entry_risk_plan,
    partial_exit_trigger_price,
    research_trail_active,
)
from app.services.risk import RiskContext, evaluate_risk
from app.services.risk_classes import evaluate_risk_class

LEDGER_VERSION = "paper-shadow-ledger-v1"
SIDES = ("champion", "challenger")
ZERO = Decimal("0")
# The risk policy and lifecycle a lifecycle-v1 PAPER agent trades under.
RISK_POLICY_VERSION = "risk-guard-recovery-v1"
LIFECYCLE_POLICY_VERSION = "lifecycle-policy-v1"
_NAMESPACE = UUID("6f1d3c2e-5b8a-4c1e-9d7f-2a4b6c8e0f13")


@dataclass(frozen=True)
class LedgerParams:
    birth_capital_usd: Decimal
    fee_bps: Decimal
    fee_source: str
    slippage_bps: Decimal
    max_holding_minutes: int
    risk_classes_enabled: bool
    partial_exit_enabled: bool


def _d(value: Any, default: str = "0") -> Decimal:
    try:
        return Decimal(str(value))
    except Exception:
        return Decimal(default)


def _text(value: Decimal | None) -> str | None:
    return None if value is None else str(value)


def _when(value: Any) -> datetime | None:
    if value is None or isinstance(value, datetime):
        return value
    return datetime.fromisoformat(str(value).replace("Z", "+00:00"))


def side_account_id(paper_shadow_run_id: Any, side: str) -> UUID:
    """A stable id for the side's fills (never an ``agents.id``)."""
    return uuid5(_NAMESPACE, f"{paper_shadow_run_id}:{side}")


def initial_state(params: LedgerParams) -> dict[str, Any]:
    capital = params.birth_capital_usd
    return {
        "ledger_version": LEDGER_VERSION,
        "birth_capital_usd": str(capital),
        "cash_balance_usd": str(capital),
        "peak_net_equity_usd": str(capital),
        "realized_pnl_usd": "0",
        "cumulative_exchange_fee_usd": "0",
        "cumulative_slippage_cost_usd": "0",
        "closed_trades": 0,
        "last_trade_at": None,
        "prices": {},
        "positions": {},
        "risk_class": None,
        "failed": False,
    }


def net_equity(state: Mapping[str, Any]) -> tuple[Decimal, Decimal]:
    """(net equity, value of open positions) at the last seen prices."""
    value = ZERO
    for symbol, position in (state.get("positions") or {}).items():
        price = _d((state.get("prices") or {}).get(symbol))
        if price <= ZERO:
            price = _d(position.get("average_entry_price_usd"))
        value += _d(position["quantity"]) * price
    return _d(state["cash_balance_usd"]) + value, value


class _Step:
    """The side's state while one step is applied, with its events."""

    def __init__(
        self,
        *,
        state: Mapping[str, Any],
        params: LedgerParams,
        genome: dict[str, Any],
        account_id: UUID,
        now: datetime,
    ) -> None:
        self.state = {
            **state,
            "prices": dict(state.get("prices") or {}),
            "positions": {
                symbol: dict(position)
                for symbol, position in (state.get("positions") or {}).items()
            },
            "risk_class": (
                dict(state["risk_class"]) if state.get("risk_class") else None
            ),
        }
        self.params = params
        self.genome = genome
        self.account_id = account_id
        self.now = now
        self.events: list[dict[str, Any]] = []

    def context(
        self,
        *,
        symbol: str,
        price: Decimal,
        decision: Mapping[str, Any] | None = None,
    ) -> RiskContext:
        position = self.state["positions"].get(symbol) or {}
        net, _ = net_equity(self.state)
        snapshot = (decision or {}).get("snapshot") or {}
        risk_class = self.state.get("risk_class") or {}
        return RiskContext(
            agent_status="paused" if self.state.get("failed") else "active",
            net_equity_usd=net,
            peak_net_equity_usd=max(_d(self.state["peak_net_equity_usd"]), net),
            cash_balance_usd=_d(self.state["cash_balance_usd"]),
            position_quantity=_d(position.get("quantity")),
            market_price_usd=price,
            last_trade_at=_when(self.state.get("last_trade_at")),
            genome=self.genome,
            position_stop_loss_price_usd=_d(position.get("stop_loss_price_usd")),
            event_risk=_d(snapshot.get("event_risk")),
            critic_risk_level=str(snapshot.get("critic_risk_level") or "low"),
            critic_block_entry=bool(snapshot.get("critic_block_entry")),
            risk_policy_version=RISK_POLICY_VERSION,
            lifecycle_policy_version=LIFECYCLE_POLICY_VERSION,
            lifecycle_state="ACTIVE",
            risk_class=(
                risk_class.get("risk_class")
                if self.params.risk_classes_enabled
                else None
            ),
        )

    def fill(
        self,
        *,
        symbol: str,
        price: Decimal,
        approval: Any,
        reason: str,
    ) -> None:
        position = self.state["positions"].get(symbol) or {}
        action = approval.approved_action
        try:
            fill = execute_paper_order(
                PaperOrderRequest(
                    agent_id=self.account_id,
                    symbol=symbol,
                    action=action,
                    market_price_usd=price,
                    notional_usd=(
                        approval.approved_notional_usd
                        if action != TradeAction.CLOSE
                        else ZERO
                    ),
                    cash_balance_usd=_d(self.state["cash_balance_usd"]),
                    position_quantity=_d(position.get("quantity")),
                    average_entry_price_usd=_d(
                        position.get("average_entry_price_usd")
                    ),
                    fee_bps=self.params.fee_bps,
                    fee_source=self.params.fee_source,
                    slippage_bps=self.params.slippage_bps,
                )
            )
        except (PaperTradeError, ValueError) as exc:
            self.events.append({
                "event_kind": "stop_update",
                "symbol": symbol,
                "reason": "fill_refused",
                "details": {"error": str(exc)[:200], "requested": reason},
            })
            return
        if not fill.filled:
            return
        state = self.state
        state["cash_balance_usd"] = str(fill.cash_balance_after_usd)
        state["realized_pnl_usd"] = str(
            _d(state["realized_pnl_usd"]) + fill.realized_pnl_usd
        )
        state["cumulative_exchange_fee_usd"] = str(
            _d(state["cumulative_exchange_fee_usd"]) + fill.exchange_fee_usd
        )
        state["cumulative_slippage_cost_usd"] = str(
            _d(state["cumulative_slippage_cost_usd"]) + fill.slippage_cost_usd
        )
        state["last_trade_at"] = self.now.isoformat()
        if fill.position_quantity_after > ZERO:
            opened = not position
            stop = approval.stop_loss_price_usd or _d(
                position.get("stop_loss_price_usd")
            ) or None
            take = approval.take_profit_price_usd or _d(
                position.get("take_profit_price_usd")
            ) or None
            updated = {
                **position,
                "quantity": str(fill.position_quantity_after),
                "average_entry_price_usd": str(
                    fill.average_entry_price_after_usd
                ),
                "stop_loss_price_usd": _text(stop),
                "take_profit_price_usd": _text(take),
            }
            if opened:
                updated.update(
                    opened_at=self.now.isoformat(),
                    max_exit_at=(
                        self.now
                        + timedelta(minutes=self.params.max_holding_minutes)
                    ).isoformat(),
                    stop_source=None,
                    high_water_usd=None,
                    partial_exit_price_usd=None,
                    partial_exit_taken=False,
                )
                partial = (
                    (approval.audit_snapshot or {}).get(
                        "research_entry_risk_plan"
                    )
                    or {}
                ).get("partial_exit")
                if isinstance(partial, dict):
                    trigger = partial_exit_trigger_price(
                        entry_price=fill.average_entry_price_after_usd,
                        initial_stop=stop,
                        trigger_r=partial.get("trigger_r"),
                    )
                    updated["partial_exit_price_usd"] = _text(trigger)
            if approval.reason == RESEARCH_PARTIAL_EXIT:
                updated["partial_exit_taken"] = True
            state["positions"][symbol] = updated
        else:
            state["positions"].pop(symbol, None)
            state["closed_trades"] = int(state["closed_trades"]) + 1
        self.events.append({
            "event_kind": "fill",
            "symbol": symbol,
            "action": action.value.upper(),
            "reason": reason,
            "quantity": fill.quantity,
            "market_price_usd": fill.market_price_usd,
            "fill_price_usd": fill.fill_price_usd,
            "gross_notional_usd": fill.gross_notional_usd,
            "exchange_fee_usd": fill.exchange_fee_usd,
            "fee_bps": fill.fee_bps,
            "fee_source": fill.fee_source,
            "slippage_cost_usd": fill.slippage_cost_usd,
            "realized_pnl_usd": fill.realized_pnl_usd,
            "cash_balance_after_usd": fill.cash_balance_after_usd,
            "details": {
                "risk_reason": approval.reason,
                "stop_loss_price_usd": _text(approval.stop_loss_price_usd),
                "take_profit_price_usd": _text(approval.take_profit_price_usd),
                "price_basis": "intelligence_run_reference_price",
            },
        })

    def forced_exit(
        self,
        *,
        symbol: str,
        price: Decimal,
        reason: str,
        fraction: Decimal | None = None,
    ) -> None:
        approval = evaluate_risk(
            action=TradeAction.SELL,
            confidence=Decimal("1"),
            context=replace(
                self.context(symbol=symbol, price=price),
                agent_status="active",
            ),
            fee_bps=self.params.fee_bps,
            forced_exit_reason=reason,
            now=self.now,
            slippage_bps=self.params.slippage_bps,
            forced_exit_fraction=fraction,
        )
        if approval.approved:
            self.fill(symbol=symbol, price=price, approval=approval, reason=reason)

    def trail(
        self,
        *,
        symbol: str,
        snapshots: Mapping[str, Any],
        candle_high_water: Decimal | None,
    ) -> None:
        """The ATR chandelier ratchet PAPER runs (raise_research_atr_trailing_stop)."""
        position = self.state["positions"].get(symbol)
        if not position:
            return
        try:
            trail = paper_atr_trail(
                self.genome, partial_exit_enabled=self.params.partial_exit_enabled
            )
        except ValueError:
            return
        if trail is None:
            return
        atr = _d(
            ((snapshots or {}).get(str(trail["atr_timeframe"])) or {}).get(
                "atr_14"
            )
        )
        if atr <= ZERO:
            return
        high_water = max(
            (
                value
                for value in (
                    _d(position.get("high_water_usd"))
                    if position.get("high_water_usd")
                    else None,
                    candle_high_water,
                )
                if value is not None and value > ZERO
            ),
            default=None,
        )
        if high_water is None:
            return
        current = (
            _d(position["stop_loss_price_usd"])
            if position.get("stop_loss_price_usd")
            else None
        )
        candidate = high_water - trail["atr_multiple"] * atr
        active = research_trail_active(
            activation_r=trail.get("activation_r"),
            stop_source=position.get("stop_source"),
            entry_price=position.get("average_entry_price_usd"),
            initial_stop=current,
            high_water=high_water,
        )
        raised = active and candidate > ZERO and (
            current is None or candidate > current
        )
        position["high_water_usd"] = str(high_water)
        if raised:
            position["stop_loss_price_usd"] = str(candidate)
            position["stop_source"] = "atr_trail"
            self.events.append({
                "event_kind": "stop_update",
                "symbol": symbol,
                "reason": "research_atr_trail",
                "details": {
                    "stop_loss_price_usd": str(candidate),
                    "high_water_usd": str(high_water),
                    "atr_14": str(atr),
                },
            })

    def protective_exit(self, *, symbol: str, price: Decimal) -> bool:
        position = self.state["positions"].get(symbol)
        if not position:
            return False
        stop = _d(position.get("stop_loss_price_usd")) or None
        take = _d(position.get("take_profit_price_usd")) or None
        reason = None
        if stop is not None and price <= stop:
            reason = (
                "research_atr_trailing_stop_exit"
                if position.get("stop_source") == "atr_trail"
                else "stop_loss_exit"
            )
        elif take is not None and price >= take:
            reason = "take_profit_exit"
        elif self.now >= _when(position["max_exit_at"]):
            reason = "maximum_holding_time_exit"
        if reason is not None:
            self.forced_exit(symbol=symbol, price=price, reason=reason)
            return True
        trigger = position.get("partial_exit_price_usd")
        if (
            self.params.partial_exit_enabled
            and trigger is not None
            and not position.get("partial_exit_taken")
            and price >= _d(trigger)
        ):
            try:
                trail = paper_atr_trail(self.genome, partial_exit_enabled=True)
            except ValueError:
                trail = None
            partial = (trail or {}).get("partial_exit")
            if partial is not None:
                self.forced_exit(
                    symbol=symbol,
                    price=price,
                    reason=RESEARCH_PARTIAL_EXIT,
                    fraction=partial["fraction"],
                )
                return True
        return False

    def risk_class(self, *, strategy_version_id: Any, prices: Mapping[str, Decimal]) -> None:
        if not self.params.risk_classes_enabled or self.state.get("failed"):
            return
        current = self.state.get("risk_class")
        net, _ = net_equity(self.state)
        decision = evaluate_risk_class(
            current=(
                {**current, "created_at": _when(current.get("created_at"))}
                if current
                else None
            ),
            peak_net_equity_usd=(current or {}).get("peak_net_equity_usd"),
            net_equity_usd=net,
            strategy_version_id=strategy_version_id,
            closed_trades_since=int(self.state["closed_trades"])
            - int((current or {}).get("closed_trades_at_start") or 0),
            now=self.now,
        )
        if decision.action == "failed":
            for symbol in list(self.state["positions"]):
                price = _d(prices.get(symbol)) or _d(
                    self.state["prices"].get(symbol)
                )
                if price > ZERO:
                    self.forced_exit(
                        symbol=symbol, price=price, reason="risk_class_failed_exit"
                    )
            self.state["failed"] = True
            self.events.append({
                "event_kind": "failed",
                "reason": decision.reason,
                "details": {"risk_class": decision.risk_class, **decision.evidence},
            })
            return
        if decision.records_event:
            self.state["risk_class"] = {
                "risk_class": decision.risk_class,
                "baseline_net_equity_usd": str(decision.baseline_net_equity_usd),
                "peak_net_equity_usd": str(net),
                "strategy_version_id": str(strategy_version_id),
                "created_at": self.now.isoformat(),
                "closed_trades_at_start": int(self.state["closed_trades"]),
            }
            self.events.append({
                "event_kind": "risk_class",
                "reason": decision.reason,
                "details": {
                    "action": decision.action,
                    "risk_class": decision.risk_class,
                    "previous_class": decision.previous_class,
                    **decision.evidence,
                },
            })
        elif current is not None:
            current["peak_net_equity_usd"] = str(
                max(_d(current.get("peak_net_equity_usd")), net)
            )


def step_side(
    *,
    state: Mapping[str, Any] | None,
    params: LedgerParams,
    genome: dict[str, Any],
    strategy_version_id: Any,
    account_id: UUID,
    now: datetime,
    decisions: Mapping[str, Mapping[str, Any]],
    snapshots: Mapping[str, Mapping[str, Any]],
    candle_high_water: Mapping[str, Decimal | None] | None = None,
) -> tuple[dict[str, Any], list[dict[str, Any]]]:
    """One Intelligence run for one side: (state after it, its events).

    ``decisions`` are the side's Shadow decisions per symbol
    (``evaluate_shadow_signal``), ``snapshots`` the quant snapshots per
    symbol the decision was made on, ``candle_high_water`` the highest high
    of the base candles closed since each open position opened (PAPER's
    trail input). The order is the colony's: risk class, then per symbol the
    trail, protective exits and the decision.
    """
    step = _Step(
        state=state or initial_state(params),
        params=params,
        genome=genome,
        account_id=account_id,
        now=now,
    )
    prices = {
        symbol: _d(decision.get("reference_price_usd"))
        for symbol, decision in decisions.items()
        if _d(decision.get("reference_price_usd")) > ZERO
    }
    step.state["prices"].update({symbol: str(price) for symbol, price in prices.items()})
    step.risk_class(strategy_version_id=strategy_version_id, prices=prices)
    for symbol in sorted(prices):
        price = prices[symbol]
        step.trail(
            symbol=symbol,
            snapshots=snapshots.get(symbol) or {},
            candle_high_water=(candle_high_water or {}).get(symbol),
        )
        if step.protective_exit(symbol=symbol, price=price):
            continue
        decision = decisions[symbol]
        action = str(decision.get("action") or "HOLD").upper()
        if action not in {"BUY", "SELL", "CLOSE"}:
            continue
        context = step.context(symbol=symbol, price=price, decision=decision)
        trade_action = TradeAction(action.lower())
        if trade_action == TradeAction.BUY:
            plan = paper_entry_risk_plan(
                genome=genome,
                price=price,
                snapshots=snapshots.get(symbol) or {},
                partial_exit_enabled=params.partial_exit_enabled,
            )
            if plan is not None:
                context = replace(context, entry_risk_plan=plan)
        approval = evaluate_risk(
            action=trade_action,
            confidence=_d(decision.get("confidence")),
            context=context,
            fee_bps=params.fee_bps,
            now=now,
            slippage_bps=params.slippage_bps,
        )
        if approval.approved:
            step.fill(
                symbol=symbol, price=price, approval=approval, reason="strategy_signal"
            )
    net, _ = net_equity(step.state)
    step.state["peak_net_equity_usd"] = str(
        max(_d(step.state["peak_net_equity_usd"]), net)
    )
    for event in step.events:
        event.setdefault("occurred_at", now)
    return step.state, step.events
