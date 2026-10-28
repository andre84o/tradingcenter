"""PAPER probation against the strategy contract (S4 step C).

Owner decision 2026-10-28 ("bygg steg B och C"; docs/architecture.md,
"PAPER probation against the strategy contract"). A PAPER agent trading a
validated strategy version is measured against what that version's
validation promised (``strategy_contracts``, migration 121). Once it has
traded the version for ``PROBATION_DAYS`` (90) days, every trailing 90-day
window must keep the promise; a strategy that clearly does not is judged
failed in PAPER exactly like a risk class breach: its positions are closed
normally, the version gets an append-only ``failed_in_paper`` verdict and
the agent is paused, so the autonomous replacement gives it the next
validated strategy.

The promise is broken when, over the trailing 90 days:

* ``contract_breach_loss``: the agent lost money (net equity after fees)
  and lost more than the worst 90-day window its validation ever had
  (``worst_window_return_pct``, never above 0), or
* ``contract_breach_inactive``: it closed fewer than ``TRADE_FRACTION``
  (70 %) of the trades the contract expects in 90 days, when the contract
  expects at least ``MIN_EXPECTED_TRADES`` (5), so a strategy that trades
  rarely by design is never judged on a handful of trades.

Without a contract, a net equity 90 days back (S1 equity snapshots) or 90
days of trading the version, nothing is judged (fail closed: no verdict
without evidence). The validation returns are the genome's sizing and the
PAPER agent trades its risk class, usually smaller, so the loss threshold
is lenient on purpose: it catches a strategy that fails, not a quiet
quarter.

Pure: no database, no clock of its own.
"""
from __future__ import annotations

from datetime import datetime, timedelta
from decimal import Decimal
from typing import Any, Mapping

PROBATION_POLICY_VERSION = "strategy-probation-v1"
PROBATION_DAYS = 90
TRADE_FRACTION = Decimal("0.70")
MIN_EXPECTED_TRADES = Decimal("5")
ZERO = Decimal("0")


def _d(value: Any) -> Decimal | None:
    try:
        if value is None:
            return None
        return Decimal(str(value))
    except Exception:
        return None


def _metric(value: Decimal) -> str:
    return str(value.quantize(Decimal("0.00000001")))


def probation_policy() -> dict[str, Any]:
    return {
        "version": PROBATION_POLICY_VERSION,
        "probation_days": PROBATION_DAYS,
        "trailing_window_days": PROBATION_DAYS,
        "trade_fraction_of_contract": str(TRADE_FRACTION),
        "min_expected_trades_for_inactivity": str(MIN_EXPECTED_TRADES),
        "loss_threshold": "min(contract.worst_window_return_pct, 0)",
        "authority": "owner_decision_2026_10_28",
    }


def evaluate_probation(
    *,
    contract: Mapping[str, Any] | None,
    version_started_at: datetime | None,
    now: datetime,
    net_equity_usd: Any,
    net_equity_window_start_usd: Any,
    closed_trades_in_window: int,
) -> dict[str, Any]:
    """The probation verdict for one agent this cycle.

    ``status``: ``not_applicable`` (no contract or start), ``in_probation``
    (under 90 days on the version), ``no_evidence`` (no equity 90 days
    back), ``kept`` or ``breached`` (with ``reasons``)."""
    base = {"policy_version": PROBATION_POLICY_VERSION}
    if contract is None or version_started_at is None:
        return {**base, "status": "not_applicable"}
    age_days = (now - version_started_at).total_seconds() / 86400
    if age_days < PROBATION_DAYS:
        return {
            **base,
            "status": "in_probation",
            "days_on_version": round(age_days, 2),
            "evaluates_from": (version_started_at + timedelta(days=PROBATION_DAYS)).isoformat(),
        }
    start = _d(net_equity_window_start_usd)
    net = _d(net_equity_usd)
    if start is None or start <= ZERO or net is None:
        return {**base, "status": "no_evidence", "days_on_version": round(age_days, 2)}
    window_return_pct = (net / start - 1) * 100
    worst = _d(contract.get("worst_window_return_pct"))
    loss_threshold = min(worst, ZERO) if worst is not None else ZERO
    rate = _d(contract.get("expected_trades_per_day")) or ZERO
    expected = rate * PROBATION_DAYS
    reasons: list[str] = []
    if window_return_pct < ZERO and window_return_pct < loss_threshold:
        reasons.append("contract_breach_loss")
    if expected >= MIN_EXPECTED_TRADES and Decimal(closed_trades_in_window) < TRADE_FRACTION * expected:
        reasons.append("contract_breach_inactive")
    return {
        **base,
        "status": "breached" if reasons else "kept",
        "reasons": reasons,
        "days_on_version": round(age_days, 2),
        "window_return_pct": _metric(window_return_pct),
        "loss_threshold_pct": _metric(loss_threshold),
        "closed_trades_in_window": int(closed_trades_in_window),
        "expected_trades_in_window": _metric(expected),
        "required_trades_in_window": _metric(TRADE_FRACTION * expected),
        "contract_version": contract.get("contract_version"),
    }
