"""Risk classes chosen by the system (S2, owner decision 2026-10-27).

docs/self-improving-system-plan.md, "S2. Stäng sidodörrarna", and
docs/architecture.md, "Risk classes". Every PAPER trading agent trades in one
of three fixed classes. The class, never the genome, sets the risk per trade
and the largest position, and its drawdown limit decides when the strategy
has failed. No agent, evolution, advisor or AI can choose or change a class:
the rules below are code, and every class change is an append-only event
(``agent_risk_class_events``, migration 117).

* A new agent, or an agent whose strategy version changed, starts in LOW
  with its current net equity as the baseline.
* Drawdown since the class started (from the highest net equity since then)
  at or above the class limit means the strategy failed in PAPER (v2, owner
  decision 2026-10-27): positions are closed normally, the agent is paused
  (``status = 'paused'``, it keeps its lifecycle state and can be given a
  new validated strategy later) and the strategy version it traded gets an
  append-only ``failed_in_paper`` verdict (migration 118) that forbids
  every later assignment of it. The agent itself is not the thing judged.
* Half that drawdown moves the agent one class down (LOW cannot go lower).
* After at least ``REVIEW_MIN_DAYS`` days and ``REVIEW_MIN_CLOSED_TRADES``
  closed trades in the class, net equity above the baseline (after fees)
  moves it one class up, below the baseline one class down.
* Every move starts a new baseline and a new peak.

Pure: no database, no clock of its own.
"""
from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime
from decimal import Decimal
from types import MappingProxyType
from typing import Any, Iterable, Mapping

RISK_CLASS_POLICY_VERSION = "risk-class-policy-v2"


@dataclass(frozen=True)
class RiskClass:
    name: str
    risk_per_trade_pct: Decimal
    max_position_pct: Decimal
    max_drawdown_pct: Decimal


# v2 limits: validation allows 20 % drawdown at 1 % risk per trade, so a
# LOW agent (half that risk) is expected to see about 10 %; the failure line
# sits above the validated swing, not on it.
LOW = RiskClass("LOW", Decimal("0.005"), Decimal("0.25"), Decimal("0.15"))
NORMAL = RiskClass("NORMAL", Decimal("0.01"), Decimal("0.50"), Decimal("0.25"))
HIGH = RiskClass("HIGH", Decimal("0.02"), Decimal("0.75"), Decimal("0.35"))
ORDER = ("LOW", "NORMAL", "HIGH")
RISK_CLASSES: Mapping[str, RiskClass] = MappingProxyType(
    {item.name: item for item in (LOW, NORMAL, HIGH)}
)

REVIEW_MIN_DAYS = 30
REVIEW_MIN_CLOSED_TRADES = 20
DEMOTION_DRAWDOWN_FRACTION = Decimal("0.5")

# Colony caps derived from the classes: equity-weighted mean of the classes'
# limits, never above these ceilings. A setting may only tighten them.
COLONY_DAILY_LOSS_FRACTION = Decimal("0.25")
COLONY_MAX_DAILY_LOSS_CEILING = Decimal("0.05")
COLONY_MAX_EXPOSURE_CEILING = Decimal("0.60")


def risk_class(name: Any) -> RiskClass | None:
    return RISK_CLASSES.get(str(name or "").upper())


@dataclass(frozen=True)
class RiskClassDecision:
    action: str  # keep | initial | strategy_changed | promoted | demoted | failed
    risk_class: str
    previous_class: str | None
    reason: str
    baseline_net_equity_usd: Decimal
    evidence: dict[str, Any] = field(default_factory=dict)

    @property
    def records_event(self) -> bool:
        return self.action not in {"keep", "failed"}


def _d(value: Any) -> Decimal:
    try:
        return Decimal(str(value))
    except Exception:
        return Decimal("0")


def _step(name: str, delta: int) -> str:
    index = ORDER.index(name) + delta
    return ORDER[max(0, min(len(ORDER) - 1, index))]


def drawdown_since_class(
    *, baseline: Decimal, peak: Decimal | None, net_equity: Decimal
) -> Decimal:
    top = max(baseline, peak or Decimal("0"), net_equity)
    if top <= 0:
        return Decimal("0")
    return max(Decimal("0"), (top - net_equity) / top)


def evaluate_risk_class(
    *,
    current: Mapping[str, Any] | None,
    peak_net_equity_usd: Any,
    net_equity_usd: Any,
    strategy_version_id: Any,
    closed_trades_since: int,
    now: datetime,
) -> RiskClassDecision:
    """The class decision for one agent this cycle.

    ``current`` is the latest ``agent_risk_class_events`` row (None = the
    agent has no class yet); ``peak_net_equity_usd`` the highest net equity
    recorded since that event.
    """
    net = _d(net_equity_usd)
    version = str(strategy_version_id) if strategy_version_id else None
    if current is None:
        return RiskClassDecision(
            "initial", "LOW", None, "no_risk_class_yet", net,
            {"strategy_version_id": version},
        )
    name = str(current["risk_class"])
    limits = RISK_CLASSES[name]
    baseline = _d(current["baseline_net_equity_usd"])
    recorded_version = (
        str(current["strategy_version_id"])
        if current.get("strategy_version_id")
        else None
    )
    if recorded_version != version:
        return RiskClassDecision(
            "strategy_changed", "LOW", name, "strategy_version_changed", net,
            {"from_strategy_version_id": recorded_version,
             "to_strategy_version_id": version},
        )
    peak = max(baseline, _d(peak_net_equity_usd), net)
    drawdown = drawdown_since_class(baseline=baseline, peak=peak, net_equity=net)
    evidence = {
        "baseline_net_equity_usd": str(baseline),
        "peak_net_equity_usd": str(peak),
        "net_equity_usd": str(net),
        "drawdown_pct": str(drawdown),
        "class_max_drawdown_pct": str(limits.max_drawdown_pct),
        "closed_trades_since": int(closed_trades_since),
    }
    if drawdown >= limits.max_drawdown_pct:
        return RiskClassDecision(
            "failed", name, name, "class_max_drawdown_breached", baseline, evidence
        )
    if name != "LOW" and drawdown >= limits.max_drawdown_pct * DEMOTION_DRAWDOWN_FRACTION:
        return RiskClassDecision(
            "demoted", _step(name, -1), name, "class_drawdown_half_limit", net, evidence
        )
    started = current.get("created_at")
    days = (now - started).days if isinstance(started, datetime) else 0
    evidence["days_in_class"] = days
    if days >= REVIEW_MIN_DAYS and closed_trades_since >= REVIEW_MIN_CLOSED_TRADES:
        if net > baseline and name != "HIGH":
            return RiskClassDecision(
                "promoted", _step(name, 1), name, "positive_net_after_review", net, evidence
            )
        if net < baseline and name != "LOW":
            return RiskClassDecision(
                "demoted", _step(name, -1), name, "negative_net_after_review", net, evidence
            )
    return RiskClassDecision("keep", name, name, "within_class", baseline, evidence)


def derived_colony_caps(
    agents: Iterable[Mapping[str, Any]],
) -> tuple[Decimal, Decimal]:
    """(max daily loss pct, max total exposure pct) for the colony.

    The equity-weighted mean of the agents' class limits (daily loss =
    ``COLONY_DAILY_LOSS_FRACTION`` of the drawdown limit), never above the
    hard ceilings. No classed agent with equity gives the ceilings' minimum
    view: (0, 0) = nothing derived.
    """
    total = Decimal("0")
    loss = Decimal("0")
    exposure = Decimal("0")
    for agent in agents:
        limits = risk_class(agent.get("risk_class"))
        equity = _d(agent.get("net_equity_usd"))
        if limits is None or equity <= 0:
            continue
        total += equity
        loss += equity * limits.max_drawdown_pct * COLONY_DAILY_LOSS_FRACTION
        exposure += equity * limits.max_position_pct
    if total <= 0:
        return Decimal("0"), Decimal("0")
    return (
        min(COLONY_MAX_DAILY_LOSS_CEILING, loss / total),
        min(COLONY_MAX_EXPOSURE_CEILING, exposure / total),
    )


def effective_colony_cap(derived: Decimal, setting: Any) -> Decimal:
    """A setting may only tighten a derived cap (0 = not set)."""
    configured = _d(setting)
    if derived <= 0:
        return configured
    if configured <= 0:
        return derived
    return min(derived, configured)
