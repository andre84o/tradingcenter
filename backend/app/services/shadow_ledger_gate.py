"""The PAPER Shadow ledger gate (S4 step B, owner decision 2026-10-28).

docs/self-improving-system-plan.md, S4, and docs/architecture.md, "Strategy
contract and the Shadow ledger gate". The owner's rule: a Challenger is
judged on what its Shadow paper account earned, not on signal quality:

* at least ``MIN_LEDGER_DAYS`` (90) calendar days of ledger;
* at least ``TRADE_FRACTION`` (70 %) of the trades its contract expects in
  that time, and never fewer than ``MIN_TRADES`` (10) closed trades; a
  strategy still short at ``MAX_LEDGER_DAYS`` (180) is rejected;
* a positive net return after fees and slippage;
* a moving-block bootstrap (``BOOTSTRAP_RESAMPLES`` resamples of
  ``BOOTSTRAP_BLOCK_DAYS``-day blocks, fixed seed) of the daily excess
  return whose one-sided ``CONFIDENCE`` (95 %) lower bound is above zero,
  against buy-and-hold of the same symbols and, when the Champion is a
  validated strategy, against the Champion side's own account;
* a side that failed its risk class (``failed``) is rejected at once.

Pure: no database, no clock. The inputs are the run's ledger steps
(migration 120) and the strategy contract (migration 121).
"""
from __future__ import annotations

import math
import random
from datetime import datetime
from decimal import Decimal
from typing import Any, Iterable, Mapping

LEDGER_GATE_VERSION = "shadow-ledger-gate-v1"
MIN_LEDGER_DAYS = 90
MAX_LEDGER_DAYS = 180
TRADE_FRACTION = Decimal("0.70")
MIN_TRADES = 10
CONFIDENCE = Decimal("0.95")
BOOTSTRAP_RESAMPLES = 10_000
BOOTSTRAP_BLOCK_DAYS = 5
BOOTSTRAP_SEED = 20261028
MIN_DAILY_RETURNS = 30
ZERO = Decimal("0")


def ledger_gate_policy() -> dict[str, Any]:
    return {
        "version": LEDGER_GATE_VERSION,
        "min_ledger_days": MIN_LEDGER_DAYS,
        "max_ledger_days": MAX_LEDGER_DAYS,
        "trade_fraction_of_contract": str(TRADE_FRACTION),
        "min_trades": MIN_TRADES,
        "confidence": str(CONFIDENCE),
        "bootstrap": {
            "method": "moving_block",
            "resamples": BOOTSTRAP_RESAMPLES,
            "block_days": BOOTSTRAP_BLOCK_DAYS,
            "seed": BOOTSTRAP_SEED,
            "statistic": "mean_daily_excess_return",
            "one_sided_lower_bound_must_exceed": "0",
        },
        "benchmarks": ["buy_and_hold_same_symbols", "validated_champion_side"],
        "authority": "owner_decision_2026_10_28",
    }


def _d(value: Any) -> Decimal | None:
    try:
        if value is None:
            return None
        return Decimal(str(value))
    except Exception:
        return None


def _when(value: Any) -> datetime:
    if isinstance(value, datetime):
        return value
    return datetime.fromisoformat(str(value).replace("Z", "+00:00"))


def _metric(value: Decimal | float) -> str:
    return str(Decimal(str(value)).quantize(Decimal("0.00000001")))


def daily_closes(steps: Iterable[Mapping[str, Any]]) -> list[dict[str, Any]]:
    """The last step of each UTC day, oldest first."""
    by_day: dict[str, Mapping[str, Any]] = {}
    for step in sorted(steps, key=lambda row: (_when(row["stepped_at"]), row.get("id") or 0)):
        by_day[_when(step["stepped_at"]).date().isoformat()] = step
    return [
        {
            "day": day,
            "net_equity_usd": _d(step["net_equity_usd"]),
            "prices": {
                str(symbol): _d(price)
                for symbol, price in (step.get("prices") or {}).items()
                if _d(price) is not None and _d(price) > ZERO
            },
        }
        for day, step in sorted(by_day.items())
    ]


def daily_returns(closes: list[dict[str, Any]]) -> dict[str, float]:
    """Net equity return per day (keyed by the later day)."""
    out: dict[str, float] = {}
    for previous, current in zip(closes, closes[1:]):
        before, after = previous["net_equity_usd"], current["net_equity_usd"]
        if before is None or after is None or before <= ZERO:
            continue
        out[current["day"]] = float(after / before - 1)
    return out


def buy_and_hold_returns(closes: list[dict[str, Any]]) -> dict[str, float]:
    """Equal-weight buy-and-hold of the symbols priced on both days."""
    out: dict[str, float] = {}
    for previous, current in zip(closes, closes[1:]):
        common = sorted(set(previous["prices"]) & set(current["prices"]))
        if not common:
            continue
        out[current["day"]] = sum(
            float(current["prices"][s] / previous["prices"][s] - 1) for s in common
        ) / len(common)
    return out


def block_bootstrap_lower_bound(
    values: list[float],
    *,
    resamples: int = BOOTSTRAP_RESAMPLES,
    block: int = BOOTSTRAP_BLOCK_DAYS,
    confidence: Decimal = CONFIDENCE,
    seed: int = BOOTSTRAP_SEED,
) -> float | None:
    """One-sided lower confidence bound of the mean (moving-block bootstrap)."""
    n = len(values)
    if n < MIN_DAILY_RETURNS:
        return None
    block = max(1, min(block, n))
    blocks = math.ceil(n / block)
    rng = random.Random(seed)
    means = []
    for _ in range(resamples):
        sample: list[float] = []
        for _ in range(blocks):
            start = rng.randrange(0, n - block + 1)
            sample.extend(values[start:start + block])
        means.append(sum(sample[:n]) / n)
    means.sort()
    index = int(math.floor(float(1 - confidence) * resamples))
    return means[min(max(index, 0), resamples - 1)]


def _excess(a: dict[str, float], b: dict[str, float]) -> list[float]:
    return [a[day] - b[day] for day in sorted(set(a) & set(b))]


def required_trades(contract: Mapping[str, Any] | None, ledger_days: float) -> int | None:
    """max(MIN_TRADES, ceil(TRADE_FRACTION x expected trades in the period));
    None without a contract (fail closed)."""
    rate = _d((contract or {}).get("expected_trades_per_day"))
    if rate is None or rate < ZERO:
        return None
    expected = rate * Decimal(str(ledger_days)) * TRADE_FRACTION
    return max(MIN_TRADES, math.ceil(expected))


def ledger_evidence(
    *,
    champion_steps: list[Mapping[str, Any]],
    challenger_steps: list[Mapping[str, Any]],
    contract: Mapping[str, Any] | None,
) -> dict[str, Any]:
    """Everything the gate reads, frozen into the Shadow result."""
    if not challenger_steps:
        return {"version": LEDGER_GATE_VERSION, "available": False, "ready": False}
    ordered = sorted(challenger_steps, key=lambda row: _when(row["stepped_at"]))
    first, last = ordered[0], ordered[-1]
    ledger_days = (_when(last["stepped_at"]) - _when(first["stepped_at"])).total_seconds() / 86400
    trades = int(last.get("closed_trades") or 0)
    failed = bool(last.get("failed"))
    needed = required_trades(contract, ledger_days)
    birth = _d(first.get("birth_capital_usd")) or _d(last.get("birth_capital_usd"))
    net = _d(last.get("net_equity_usd"))
    net_return = (
        net / birth - 1 if birth is not None and birth > ZERO and net is not None else None
    )
    trades_met = needed is not None and trades >= needed
    ready = failed or (
        ledger_days >= MIN_LEDGER_DAYS and (trades_met or ledger_days >= MAX_LEDGER_DAYS)
    )
    challenger_daily = daily_closes(challenger_steps)
    challenger_returns = daily_returns(challenger_daily)
    benchmark_returns = buy_and_hold_returns(challenger_daily)
    champion_returns = daily_returns(daily_closes(champion_steps)) if champion_steps else {}
    vs_benchmark = _excess(challenger_returns, benchmark_returns)
    vs_champion = _excess(challenger_returns, champion_returns)
    # The bootstrap runs only for a ready ledger (the worker checks every
    # cycle; the result freezes the evidence once).
    bound_benchmark = block_bootstrap_lower_bound(vs_benchmark) if ready else None
    bound_champion = block_bootstrap_lower_bound(vs_champion) if ready else None
    return {
        "version": LEDGER_GATE_VERSION,
        "available": True,
        "ready": ready,
        "first_step_at": _when(first["stepped_at"]).isoformat(),
        "last_step_at": _when(last["stepped_at"]).isoformat(),
        "ledger_days": _metric(ledger_days),
        "closed_trades": trades,
        "required_trades": needed,
        "trades_met": trades_met,
        "failed": failed,
        "net_return_pct": None if net_return is None else _metric(net_return * 100),
        "daily_returns": len(challenger_returns),
        "buy_and_hold_lower_bound_daily_pct": (
            None if bound_benchmark is None else _metric(bound_benchmark * 100)
        ),
        "buy_and_hold_mean_excess_daily_pct": (
            _metric(sum(vs_benchmark) / len(vs_benchmark) * 100) if vs_benchmark else None
        ),
        "champion_lower_bound_daily_pct": (
            None if bound_champion is None else _metric(bound_champion * 100)
        ),
        "champion_mean_excess_daily_pct": (
            _metric(sum(vs_champion) / len(vs_champion) * 100) if vs_champion else None
        ),
        "champion_net_equity_usd": (
            None if not champion_steps else str(
                sorted(champion_steps, key=lambda row: _when(row["stepped_at"]))[-1]["net_equity_usd"]
            )
        ),
        "contract": dict(contract) if contract else None,
    }


def ledger_gate_checks(
    evidence: Mapping[str, Any] | None,
    *,
    champion_baseline_validated: bool,
) -> tuple[list[str], list[str], dict[str, Any]]:
    """(deferred, rejected, reason details) for the gate."""
    deferred: list[str] = []
    rejected: list[str] = []
    details: dict[str, Any] = {}
    evidence = evidence or {}
    if not evidence.get("available"):
        return ["missing_shadow_ledger"], [], {
            "missing_shadow_ledger": {"meaning": "No Shadow ledger for this run."}
        }
    if evidence.get("failed"):
        rejected.append("shadow_ledger_risk_class_failed")
    if evidence.get("contract") is None or evidence.get("required_trades") is None:
        deferred.append("missing_strategy_contract")
    days = float(evidence.get("ledger_days") or 0)
    if not evidence.get("failed") and days < MIN_LEDGER_DAYS:
        deferred.append("insufficient_shadow_ledger_days")
        details["insufficient_shadow_ledger_days"] = {
            "actual": evidence.get("ledger_days"), "required": MIN_LEDGER_DAYS,
        }
    if days >= MIN_LEDGER_DAYS and not evidence.get("trades_met") and evidence.get("required_trades") is not None:
        if days >= MAX_LEDGER_DAYS:
            rejected.append("shadow_ledger_insufficient_trades")
        else:
            deferred.append("insufficient_shadow_ledger_trades")
        details["shadow_ledger_trades"] = {
            "actual": evidence.get("closed_trades"),
            "required": evidence.get("required_trades"),
        }
    if not deferred or rejected:
        net = _d(evidence.get("net_return_pct"))
        if net is None:
            deferred.append("incomplete_shadow_ledger")
        elif net <= ZERO:
            rejected.append("shadow_ledger_non_positive_net_return")
        benchmark = _d(evidence.get("buy_and_hold_lower_bound_daily_pct"))
        if benchmark is None:
            deferred.append("incomplete_shadow_ledger")
        elif benchmark <= ZERO:
            rejected.append("shadow_ledger_not_superior_to_buy_and_hold")
        if champion_baseline_validated:
            champion = _d(evidence.get("champion_lower_bound_daily_pct"))
            if champion is None:
                deferred.append("incomplete_shadow_ledger")
            elif champion <= ZERO:
                rejected.append("shadow_ledger_not_superior_to_champion")
    details["shadow_ledger"] = {
        key: evidence.get(key)
        for key in (
            "ledger_days", "closed_trades", "required_trades", "net_return_pct",
            "buy_and_hold_lower_bound_daily_pct", "champion_lower_bound_daily_pct",
            "failed",
        )
    }
    return list(dict.fromkeys(deferred)), list(dict.fromkeys(rejected)), details
