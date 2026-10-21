"""Strategy Comparison: fair, automatic comparison of Research Hub results.

Two finished queue results are compared only when they ran under the same
conditions: one and the same symbol, timeframe, test period, fee and
slippage per side, window capital, walk-forward test-window length, market
data exchange, data-check version and position model. Anything else makes
the comparison invalid and says why; nothing is compared "roughly".

For a valid pair the comparison computes the differences in return, net
P&L, win rate, max drawdown, trades, average R, window Sharpe, positive
windows and costs, shows the buy-and-hold benchmark of the same data, and
grades the evidence by trade count with the validation's own floors
(``research_challenger_min_trades`` and
``research_challenger_symbol_min_trades``). The verdict is a code the
dashboard explains in plain language; a higher return alone is never
called better, and every comparison on historical data says it still
needs confirmation on unseen data unless the new result is a chain-unseen
holdout (research_evidence_status).

Read-only: it never starts a test. When no comparable result exists it
lists the tests that would make one; the operator queues them.
"""

from __future__ import annotations

from decimal import Decimal, InvalidOperation
from typing import Any

from app.services.research_test_profiles import (
    PROFILES,
    is_lab_profile,
    parse_lab_profile_key,
)

COMPARISON_VERSION = "strategy-comparison-v1"
_FINISHED = {"completed", "rejected"}

# (metric, result source, higher is better)
METRICS = (
    ("return_pct", "compound_return_pct", True),
    ("net_pnl_usd", "net_pnl_usd", True),
    ("win_rate_pct", "win_rate_pct", True),
    ("max_drawdown_pct", "max_window_drawdown_pct", False),
    ("trade_count", "trade_count", None),
    ("average_r", "average_r", True),
    ("window_sharpe", "window_sharpe_annualized", True),
    ("positive_windows", "positive_windows", True),
    ("fees_and_slippage_usd", "fees_and_slippage_usd", False),
)


def _num(value: Any) -> Decimal | None:
    if value is None or isinstance(value, bool):
        return None
    try:
        return Decimal(str(value))
    except (InvalidOperation, ValueError):
        return None


def timeframe_of(job: dict[str, Any]) -> int | None:
    profile = str(job.get("profile") or "")
    if is_lab_profile(profile):
        try:
            return int(parse_lab_profile_key(profile)["timeframe_minutes"])
        except Exception:  # noqa: BLE001
            return None
    fixed = PROFILES.get(profile)
    return int(fixed["timeframe_minutes"]) if fixed else None


def conditions(job: dict[str, Any]) -> dict[str, Any]:
    """Everything that must be equal for two results to be comparable."""
    result = job.get("result") or {}
    costs = result.get("costs") or {}
    check = job.get("data_check") or {}
    symbols = list(job.get("symbols") or [])
    profile = str(job.get("profile") or "")
    return {
        "symbol": symbols[0] if len(symbols) == 1 else None,
        "timeframe_minutes": timeframe_of(job),
        "period": [
            (job.get("test_period") or {}).get("start"),
            (job.get("test_period") or {}).get("end"),
        ],
        "fee_bps_per_side": costs.get("fee_bps_per_side"),
        "slippage_bps_per_side": costs.get("slippage_bps_per_side"),
        "window_capital_usd": result.get("window_capital_usd"),
        "window_test_days": result.get("window_test_days"),
        "exchange": check.get("exchange"),
        "data_check_version": check.get("version"),
        # Strategy Lab strategies share one fixed research sizing; a fixed
        # profile sizes from its own genome.
        "position_model": "strategy_lab_research_sizing" if is_lab_profile(profile) else f"profile:{profile}",
    }


_REQUIRED = (
    "symbol", "timeframe_minutes", "fee_bps_per_side", "slippage_bps_per_side",
    "window_capital_usd", "window_test_days", "exchange", "data_check_version",
)


def blockers(a: dict[str, Any], b: dict[str, Any]) -> list[str]:
    """Why two results are not comparable (empty when they are)."""
    ca, cb = conditions(a), conditions(b)
    out: list[str] = []
    for side, cond in (("a", ca), ("b", cb)):
        for key in _REQUIRED:
            if cond.get(key) in (None, ""):
                out.append(f"missing_{key}:{side}")
        if None in cond["period"]:
            out.append(f"missing_period:{side}")
    for key in ("symbol", "timeframe_minutes", "period", "fee_bps_per_side", "slippage_bps_per_side",
                "window_capital_usd", "window_test_days", "exchange", "data_check_version", "position_model"):
        if ca.get(key) != cb.get(key) and not any(k.startswith(f"missing_{key}") for k in out):
            out.append(f"different_{key}")
    if a.get("status") not in _FINISHED or b.get("status") not in _FINISHED:
        out.append("not_finished")
    if a.get("strategy_family") == b.get("strategy_family") and a.get("spec_version") == b.get("spec_version") \
            and (a.get("parameter_overrides") or {}) == (b.get("parameter_overrides") or {}):
        out.append("same_strategy")
    return sorted(set(out))


def evidence_grade(trades: Any, *, min_trades: int, solid_trades: int) -> str:
    n = _num(trades)
    if n is None or n < min_trades:
        return "insufficient"
    if n < solid_trades:
        return "limited"
    return "adequate"


def _metrics(job: dict[str, Any]) -> dict[str, Any]:
    result = job.get("result") or {}
    symbol = (job.get("symbols") or [None])[0]
    per = (result.get("per_symbol") or {}).get(symbol) or {}
    return {name: per.get(source) for name, source, _ in METRICS} | {
        "buy_hold_mean_return_pct": per.get("buy_hold_mean_return_pct"),
        "window_count": per.get("window_count"),
        "evidence_level": result.get("evidence_level"),
    }


def compare(
    new: dict[str, Any],
    old: dict[str, Any],
    *,
    min_trades: int = 10,
    solid_trades: int = 50,
) -> dict[str, Any]:
    """The comparison of a new result with an earlier one."""
    reasons = blockers(new, old)
    base = {
        "version": COMPARISON_VERSION,
        "new_job_id": new.get("id"),
        "old_job_id": old.get("id"),
        "new_strategy": new.get("profile_label") or new.get("strategy_family"),
        "old_strategy": old.get("profile_label") or old.get("strategy_family"),
        "conditions": conditions(new),
        "valid": not reasons,
        "blockers": reasons,
    }
    if reasons:
        return base
    mn, mo = _metrics(new), _metrics(old)
    rows = []
    for name, _, higher in METRICS:
        a, b = _num(mn.get(name)), _num(mo.get(name))
        delta = (a - b) if a is not None and b is not None else None
        better = None
        if delta is not None and higher is not None and delta != 0:
            better = "new" if (delta > 0) == higher else "old"
        rows.append({
            "metric": name,
            "new": str(a) if a is not None else None,
            "old": str(b) if b is not None else None,
            "delta": str(delta) if delta is not None else None,
            "better": better,
        })
    grades = {
        "new": evidence_grade(mn.get("trade_count"), min_trades=min_trades, solid_trades=solid_trades),
        "old": evidence_grade(mo.get("trade_count"), min_trades=min_trades, solid_trades=solid_trades),
    }
    by = {r["metric"]: r for r in rows}
    ret, dd = by["return_pct"]["better"], by["max_drawdown_pct"]["better"]
    if "insufficient" in grades.values():
        verdict = "insufficient_evidence"
    elif ret == "new" and dd in ("new", None):
        verdict = "new_higher_return_not_higher_risk"
    elif ret == "new" and dd == "old":
        verdict = "new_higher_return_higher_risk"
    elif ret == "old" and dd == "new":
        verdict = "new_lower_return_lower_risk"
    elif ret == "old":
        verdict = "new_lower_return"
    else:
        verdict = "no_clear_difference"
    unseen = ((new.get("evidence_status") or {}).get("status") == "HOLDOUT_CHAIN_UNSEEN")
    return {
        **base,
        "metrics": rows,
        "benchmark_buy_hold_mean_return_pct": mn.get("buy_hold_mean_return_pct"),
        "evidence": {
            "new_trades": mn.get("trade_count"),
            "old_trades": mo.get("trade_count"),
            "new_grade": grades["new"],
            "old_grade": grades["old"],
            "new_evidence_level": mn.get("evidence_level"),
            "old_evidence_level": mo.get("evidence_level"),
            "new_evidence_status": (new.get("evidence_status") or {}).get("status"),
            "old_evidence_status": (old.get("evidence_status") or {}).get("status"),
        },
        "verdict": verdict,
        # Historical data is hypothesis evidence; only a chain-unseen holdout
        # gets close, and even that is confirmed prospectively.
        "needs_verification": not unseen or verdict == "insufficient_evidence",
    }


def comparisons_for(
    job: dict[str, Any],
    jobs: list[dict[str, Any]],
    *,
    min_trades: int = 10,
    solid_trades: int = 50,
    limit: int = 5,
) -> dict[str, Any]:
    """Every valid comparison of ``job`` with earlier strategies on the same
    data, the near misses (why not comparable) and the tests that would make
    a comparison possible. Never queues anything."""
    if job.get("status") not in _FINISHED:
        return {"version": COMPARISON_VERSION, "comparisons": [], "not_comparable": [], "suggestions": []}
    mine = conditions(job)
    valid, near, suggestions = [], [], []
    for other in jobs:
        if other.get("id") == job.get("id") or other.get("status") not in _FINISHED:
            continue
        oc = conditions(other)
        if oc["symbol"] != mine["symbol"] or oc["timeframe_minutes"] != mine["timeframe_minutes"]:
            continue
        result = compare(job, other, min_trades=min_trades, solid_trades=solid_trades)
        if result["valid"]:
            valid.append(result)
        elif "same_strategy" not in result["blockers"]:
            near.append({"old_job_id": other.get("id"), "old_strategy": result["old_strategy"],
                         "blockers": result["blockers"]})
            if any(b.startswith("different_period") for b in result["blockers"]):
                suggestions.append({
                    "profile": other.get("profile"),
                    "strategy": result["old_strategy"],
                    "symbol": mine["symbol"],
                    "period": mine["period"],
                    "step": job.get("step"),
                    "reason": "run_the_other_strategy_on_this_period",
                })
    valid.sort(key=lambda c: (c["evidence"]["old_grade"] != "adequate", str(c["old_job_id"])))
    seen = set()
    unique = []
    for s in suggestions:
        key = (s["profile"], s["step"])
        if key not in seen:
            seen.add(key)
            unique.append(s)
    return {
        "version": COMPARISON_VERSION,
        "comparisons": valid[:limit],
        "not_comparable": near[:limit],
        "suggestions": unique[:limit],
    }
