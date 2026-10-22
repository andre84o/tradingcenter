"""Backfill of the research risk analysis for validation blocks that finished
before the Test-Robot computed it (docs/architecture.md, "Research risk
analysis: CVaR, liquidity stress and regime performance", "Backfill").

For each finished Research Validation v2 block entry without
``result.research_analysis`` this module:

1. reads the original walk-forward results of the block's own persisted
   experiment, ``research_experiment_windows.result`` (never the
   candidate's latest validation checkpoints, which a later block of the
   same candidate may have replaced);
2. verifies the link from queue entry to experiment before using it: one
   experiment for the entry's symbol, same candidate and symbol, status
   ``completed``, every window inside the block's period, the same windows
   (index, period, return, trades) as the block's stored gate rows, and a
   trade sample that reconciles with the stored window totals
   (``research_trade_sample``);
3. takes the candles of the backtest's base interval (``strategy.interval_minutes``
   of the stored windows, which can differ from the strategy's entry
   timeframe) through the candidate-validation loader, and refuses when the
   stored entries are not on that interval's candle grid;
4. computes the block's analysis with the unchanged
   ``research_risk_analysis.analyze_block``; candle gaps are reported and,
   beyond the analysis' tolerance, make the affected figures insufficient
   evidence, never filled in;
5. writes only ``result.research_analysis[<symbol>]`` of entries whose
   stored state is unchanged since they were read, in one locked queue
   update after a backup copy of the queue file.

Every block is analysed on its own, the holdout too (it is stored and
shown like the robot stores it); combining stays with
``research_validation_batches.development_analysis``, which leaves the
holdout out, so the holdout never reaches an AI proposal, a ranking or a
learning. Nothing here runs a backtest, calls an AI, changes a test
result, a verdict, an AI analysis or a proposal, or touches PAPER, Risk
Guard or LIVE. Without ``apply`` nothing is written.
"""

from __future__ import annotations

import json
from datetime import date, datetime, timedelta, timezone
from hashlib import sha256
from pathlib import Path
from typing import Any, Sequence
from uuid import UUID

from app.services.research_risk_analysis import (
    RISK_ANALYSIS_VERSION,
    StressScenario,
    analyze_block,
    is_block_analysis,
)
from app.services.research_test_profiles import (
    HOLDOUT_KIND,
    blocks_for,
    entry_timeframe,
    is_batch_entry,
)
from app.services.research_trade_sample import extract_trade_sample, parse_time

BACKFILL_VERSION = "research-risk-backfill-v1"
FINISHED = ("completed", "rejected")

# Planned actions.
CANDIDATE = "candidate"
ALREADY_PRESENT = "already_present"
RECORDED_FAILURE = "recorded_failure_kept"
NOT_FINISHED = "not_finished"
NO_EXPERIMENT = "no_experiment"
# Computed outcomes.
READY = "ready"
REFUSED = "refused"
# Apply outcomes.
WRITTEN = "written"
CONFLICT = "conflict_entry_changed"


def _canonical(value: Any) -> str:
    return json.dumps(value, sort_keys=True, separators=(",", ":"), default=str)


def entry_fingerprint(entry: dict[str, Any]) -> str:
    """The stored state the backfill read: everything of the entry except
    the analysis it adds. A changed entry (another run, an operator) is a
    conflict, never overwritten."""
    result = dict(entry.get("result") or {})
    result.pop("research_analysis", None)
    return sha256(_canonical({**entry, "result": result}).encode()).hexdigest()


def _symbol(entry: dict[str, Any]) -> str | None:
    symbols = entry.get("symbols") or []
    return str(symbols[0]) if len(symbols) == 1 else None


def _block_kind(entry: dict[str, Any]) -> str | None:
    number = int(entry.get("block") or 0)
    return next((b["kind"] for b in blocks_for(entry_timeframe(entry)) if int(b["block"]) == number), None)


def plan(
    payload: dict[str, Any],
    *,
    batch_id: str | None = None,
    entry_id: str | None = None,
    retry_unavailable: bool = False,
) -> list[dict[str, Any]]:
    """Every block entry in scope with what the backfill would do to it."""
    rows = []
    for entry in payload.get("entries") or []:
        if not is_batch_entry(entry):
            continue
        if batch_id and entry.get("batch_id") != batch_id:
            continue
        if entry_id and entry.get("id") != entry_id:
            continue
        symbol = _symbol(entry)
        result = entry.get("result") if isinstance(entry.get("result"), dict) else {}
        existing = ((result.get("research_analysis") or {}).get(symbol or "")) if result else None
        action = CANDIDATE
        if entry.get("status") not in FINISHED:
            action = NOT_FINISHED
        elif is_block_analysis(existing):
            action = ALREADY_PRESENT
        elif isinstance(existing, dict) and not retry_unavailable:
            action = RECORDED_FAILURE
        elif symbol is None or not any(
            e.get("symbol") == symbol and e.get("experiment_id") for e in result.get("experiments") or []
        ):
            action = NO_EXPERIMENT
        rows.append({
            "entry_id": entry["id"],
            "batch_id": entry.get("batch_id"),
            "block": int(entry.get("block") or 0),
            "kind": _block_kind(entry),
            "symbol": symbol,
            "status": entry.get("status"),
            "action": action,
            "existing_version": (existing or {}).get("version") if isinstance(existing, dict) else None,
            "fingerprint": entry_fingerprint(entry),
        })
    return sorted(rows, key=lambda r: (str(r["batch_id"]), r["block"]))


def _day(value: Any) -> date | None:
    try:
        return date.fromisoformat(str(value)[:10])
    except (TypeError, ValueError):
        return None


def _same_float(a: Any, b: Any, tolerance: float = 1e-6) -> bool:
    try:
        return abs(float(a) - float(b)) <= tolerance * max(1.0, abs(float(b)))
    except (TypeError, ValueError):
        return a is None and b is None


def window_results(rows: Sequence[dict[str, Any]]) -> list[dict[str, Any]]:
    """The full window results of ``research_experiment_windows`` rows, with
    the row's period as ``window`` when the stored result has none."""
    out = []
    for row in sorted(rows, key=lambda r: int(r.get("window_index") or 0)):
        result = dict(row.get("result") or {})
        window = dict(result.get("window") or {})
        window.setdefault("index", row.get("window_index"))
        for key in ("test_start", "test_end"):
            if not window.get(key) and row.get(key) is not None:
                value = row[key]
                window[key] = value.isoformat() if isinstance(value, datetime) else str(value)
        result["window"] = window
        out.append(result)
    return out


def verify_link(
    entry: dict[str, Any],
    experiment: dict[str, Any] | None,
    results: list[dict[str, Any]],
) -> list[str]:
    """Why this experiment is not the block's own result (empty: it is)."""
    reasons: list[str] = []
    symbol = _symbol(entry)
    result = entry.get("result") or {}
    if experiment is None:
        return ["experiment_not_found"]
    if experiment.get("status") != "completed":
        reasons.append(f"experiment_status_{experiment.get('status')}")
    if str(experiment.get("symbol") or "") != str(symbol):
        reasons.append("experiment_symbol_mismatch")
    if result.get("candidate_id") and str(experiment.get("candidate_id") or "") != str(result["candidate_id"]):
        reasons.append("experiment_candidate_mismatch")
    if not results:
        return reasons + ["experiment_has_no_windows"]
    period = entry.get("test_period") or {}
    start, end = _day(period.get("start")), _day(period.get("end"))
    for item in results:
        window = item.get("window") or {}
        ws, we = parse_time(window.get("test_start")), parse_time(window.get("test_end"))
        if ws is None or we is None or start is None or end is None:
            reasons.append("window_period_unknown")
            break
        # The block's end is inclusive: windows end at most the next midnight.
        if ws.date() < start or we > datetime.combine(end + timedelta(days=1), datetime.min.time(), timezone.utc):
            reasons.append(f"window_{window.get('index')}_outside_block_period")
    stored = (result.get("windows") or {}).get(symbol or "")
    if isinstance(stored, list):
        if len(stored) != len(results):
            reasons.append(f"window_count_{len(results)}_differs_from_block_{len(stored)}")
        else:
            for mine, theirs in zip(results, sorted(stored, key=lambda w: str((w.get("window") or {}).get("test_start")))):
                a, b = mine.get("window") or {}, theirs.get("window") or {}
                if parse_time(a.get("test_start")) != parse_time(b.get("test_start")) or parse_time(
                    a.get("test_end")
                ) != parse_time(b.get("test_end")):
                    reasons.append(f"window_{a.get('index')}_period_differs_from_block")
                    continue
                sa, sb = mine.get("strategy") or {}, theirs.get("strategy") or {}
                if not _same_float(sa.get("return_pct"), sb.get("return_pct")) or int(
                    sa.get("trade_count") or 0
                ) != int(sb.get("trade_count") or 0):
                    reasons.append(f"window_{a.get('index')}_result_differs_from_block")
    else:
        # A block without stored gate rows: check the totals instead.
        per = (result.get("per_symbol") or {}).get(symbol or "") or {}
        trades = sum(int((r.get("strategy") or {}).get("trade_count") or 0) for r in results)
        if per.get("window_count") is not None and int(per["window_count"]) != len(results):
            reasons.append("window_count_differs_from_block_totals")
        if per.get("trade_count") is not None and int(per["trade_count"]) != trades:
            reasons.append("trade_count_differs_from_block_totals")
        if not per:
            reasons.append("block_has_no_stored_windows_or_totals")
    return reasons


def base_interval(results: list[dict[str, Any]]) -> tuple[int | None, list[str]]:
    """The backtest's base interval (its fills used that candle's volume)
    from the stored window results; refused when absent or inconsistent,
    or when an entry is off that interval's candle grid."""
    values = {int((r.get("strategy") or {}).get("interval_minutes") or 0) for r in results}
    values.discard(0)
    if len(values) != 1:
        return None, ["base_interval_unknown" if not values else "base_interval_inconsistent"]
    interval = values.pop()
    step = interval * 60
    off_grid = 0
    for r in results:
        for trade in (r.get("strategy") or {}).get("trade_audit") or []:
            moment = parse_time((trade or {}).get("entry_time"))
            if moment is None or int(moment.timestamp()) % step:
                off_grid += 1
    return interval, ([f"entries_not_on_{interval}m_grid:{off_grid}"] if off_grid else [])


def regime_coverage(results: list[dict[str, Any]]) -> dict[str, int]:
    total = verified = 0
    for r in results:
        for trade in (r.get("strategy") or {}).get("trade_audit") or []:
            total += 1
            regime = (trade or {}).get("entry_market_regime")
            if isinstance(regime, dict) and regime.get("point_in_time_only") is True and regime.get("primary_regime"):
                verified += 1
    return {"trades": total, "point_in_time_regime": verified}


async def compute(
    entry: dict[str, Any],
    *,
    results_repository: Any,
    candle_repository: Any,
    exchange: str,
    scenarios: Sequence[StressScenario],
    computed_at: str,
) -> dict[str, Any]:
    """The block's analysis from its own experiment, or why not."""
    from app.services.research_robustness import experiment_timeframe
    from app.services.research_timeframe_synthesis import load_research_timeframe_candles

    symbol = _symbol(entry)
    result = entry.get("result") or {}
    ids = [e["experiment_id"] for e in result.get("experiments") or [] if e.get("symbol") == symbol and e.get("experiment_id")]
    out: dict[str, Any] = {"entry_id": entry["id"], "symbol": symbol, "experiment_ids": ids}
    if len(ids) != 1:
        return {**out, "outcome": REFUSED, "reasons": [f"experiments_for_symbol_{len(ids)}"]}
    experiment_id = UUID(str(ids[0]))
    experiment = await results_repository.get_experiment(experiment_id=experiment_id)
    rows = await results_repository.get_experiment_windows(experiment_id=experiment_id) if experiment else []
    results = window_results(rows)
    reasons = verify_link(entry, experiment, results)
    sample = extract_trade_sample(rows)
    reasons += [f"trade_sample_{issue['code']}" for issue in sample.fatal]
    interval, grid = base_interval(results)
    reasons += grid
    checks = {
        "experiment_id": str(experiment_id),
        "windows": len(results),
        "trades": sum(int((r.get("strategy") or {}).get("trade_count") or 0) for r in results),
        "base_interval_minutes": interval,
        "entry_timeframe_minutes": experiment_timeframe(experiment or {}, rows) if experiment else None,
        "regimes": regime_coverage(results),
        "trade_sample_issues": [issue["code"] for issue in sample.issues],
    }
    if reasons:
        return {**out, "outcome": REFUSED, "reasons": sorted(set(reasons)), "checks": checks}
    starts = [parse_time(r["window"]["test_start"]) for r in results]
    ends = [parse_time(r["window"]["test_end"]) for r in results]
    loaded = await load_research_timeframe_candles(
        repository=candle_repository, exchange=exchange, symbol=str(symbol),
        target_interval_minutes=interval, start=min(starts), end=max(ends),
    )
    analysis = analyze_block(results, candles=loaded["rows"], interval_minutes=interval, scenarios=scenarios)
    analysis["provenance"] = {
        "computed_by": BACKFILL_VERSION,
        "computed_at": computed_at,
        "source": "research_experiment_windows.result",
        "experiment_id": str(experiment_id),
        "candidate_id": str(experiment.get("candidate_id") or ""),
        "windows": len(results),
        "trades": checks["trades"],
        "base_interval_minutes": interval,
        "entry_timeframe_minutes": checks["entry_timeframe_minutes"],
        "candles": {
            "table": "historical_candles",
            "exchange": exchange,
            "interval_minutes": interval,
            "source_interval_minutes": loaded.get("source_interval_minutes"),
            "synthetic": loaded.get("synthetic"),
            "rows": len(loaded["rows"]),
        },
    }
    quality = analysis.get("data_quality") or {}
    checks["candles"] = len(loaded["rows"])
    checks["missing_candles"] = quality.get("missing_candles")
    checks["stale_mark_days"] = quality.get("stale_mark_days")
    checks["unmarked_open_days"] = quality.get("unmarked_open_days")
    checks["fill_candles_missing"] = quality.get("fill_candles_missing")
    return {**out, "outcome": READY, "reasons": [], "checks": checks, "analysis": analysis,
            "summary": summarize(analysis)}


def summarize(analysis: dict[str, Any]) -> dict[str, Any]:
    risk = analysis.get("risk") or {}
    scenarios = (analysis.get("liquidity_stress") or {}).get("scenarios") or {}
    return {
        "version": analysis.get("version"),
        "daily_observations": len((analysis.get("daily") or {}).get("returns") or []),
        "risk_status": risk.get("status"),
        "risk_reasons": risk.get("reasons"),
        "stress_scenarios_insufficient": sorted(
            n for n, row in scenarios.items() if (row.get("trades") or {}).get("capacity_unknown")
        ),
        "regimes": sorted((analysis.get("regimes") or {}).keys()),
    }


def apply(
    queue: Any,
    computed: list[dict[str, Any]],
    planned: list[dict[str, Any]],
    *,
    backup_to: Path,
) -> tuple[list[dict[str, Any]], bool]:
    """Write the ready analyses in one locked queue update. An entry whose
    stored state changed since it was read, or that meanwhile got an
    analysis, is left untouched. Only ``result.research_analysis[symbol]``
    is written; every other key of every entry stays byte-for-byte as it
    was (checked before the write)."""
    from app.services.research_queue import QueueError

    fingerprints = {p["entry_id"]: p["fingerprint"] for p in planned}
    ready = [c for c in computed if c.get("outcome") == READY]

    def mutate(payload: dict[str, Any]) -> list[dict[str, Any]]:
        before = {e["id"]: entry_fingerprint(e) for e in payload["entries"]}
        outcomes = []
        for item in ready:
            entry = next((e for e in payload["entries"] if e.get("id") == item["entry_id"]), None)
            if entry is None or entry_fingerprint(entry) != fingerprints.get(item["entry_id"]):
                outcomes.append({"entry_id": item["entry_id"], "outcome": CONFLICT})
                continue
            stored = (entry.get("result") or {}).get("research_analysis") or {}
            if is_block_analysis(stored.get(item["symbol"])):
                outcomes.append({"entry_id": item["entry_id"], "outcome": ALREADY_PRESENT})
                continue
            entry["result"]["research_analysis"] = {**stored, item["symbol"]: item["analysis"]}
            outcomes.append({"entry_id": item["entry_id"], "outcome": WRITTEN})
        after = {e["id"]: entry_fingerprint(e) for e in payload["entries"]}
        if before != after:
            # Defensive: the write must not change anything but the analysis.
            raise QueueError("backfill would change more than result.research_analysis; nothing written")
        return outcomes

    if not ready:
        return [], False
    return queue.apply(mutate, backup_to=backup_to)


def batch_preview(payload: dict[str, Any], batch_ids: set[str]) -> list[dict[str, Any]]:
    """What the Research Hub, the AI evidence and the Strategy Advisor would
    read for each batch: the development blocks combined (never the
    holdout) and whether the batch's AI analysis already exists (it is not
    re-run by the backfill)."""
    from app.services.research_risk_analysis import ai_summary
    from app.services.research_validation_batches import (
        analysis_of,
        analysis_ready,
        batch_entries,
        development_analysis,
    )

    out = []
    groups = batch_entries(payload)
    for batch_id in sorted(batch_ids):
        entries = groups.get(batch_id) or []
        if not entries:
            continue
        combined = development_analysis(entries)
        holdout = [e for e in entries if _block_kind(e) == HOLDOUT_KIND]
        out.append({
            "batch_id": batch_id,
            "analysis_ready": analysis_ready(entries),
            "development_blocks": (combined or {}).get("blocks"),
            "missing_blocks": (combined or {}).get("missing_blocks"),
            "combined": ai_summary(combined) if combined is not None else None,
            "holdout_block": int(holdout[0]["block"]) if holdout else None,
            "holdout_in_combined": bool(holdout) and int(holdout[0]["block"]) in ((combined or {}).get("blocks") or []),
            "batch_ai_analysis_status": (analysis_of(entries) or {}).get("status"),
        })
    return out


def default_backup_path(queue_path: Path, now: datetime) -> Path:
    return queue_path.with_name(f"{queue_path.name}.risk-backfill-{now.strftime('%Y%m%dT%H%M%SZ')}.bak")


__all__ = [
    "BACKFILL_VERSION",
    "RISK_ANALYSIS_VERSION",
    "apply",
    "base_interval",
    "batch_preview",
    "compute",
    "default_backup_path",
    "entry_fingerprint",
    "plan",
    "verify_link",
    "window_results",
]
