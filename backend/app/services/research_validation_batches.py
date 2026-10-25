"""Research Validation v2: validation batches, generations and their results.

A validation batch is one logical test of one frozen strategy version on
one symbol: the block entries of the Test-Robot queue that share a
``batch_id`` (app.services.research_test_profiles, ``validation_batch_entries``).
Generation 0 (the original strategy) runs every block, the holdout last;
generation 1+ (a derived version from an approved AI proposal) runs the
development blocks only. This module only reads stored queue entries:

- order: a block runs only after every earlier block of its batch reached a
  terminal state (``block_is_runnable``), so the blocks run in order and the
  holdout of generation 0 runs last;
- results per block and for the development blocks together. The verdict
  is the unchanged challenger gate (``research_validation.challenger_eligibility``)
  over the union of the development blocks' walk-forward windows: each
  window is an independent fresh-capital test with its own warmup, so the
  union is exactly one continuous validation grouped by block. A block on
  its own is never failed for having few windows;
- evidence: missing data or too few trades are ``insufficient_evidence``,
  never "unprofitable";
- generations: lineage history, number of tested variants (for later
  selection-bias control) and holdout exposure of the lineage;
- the comparison of a generation with its parent on identical blocks and
  execution conditions (``strategy_comparison``);
- the AI analysis payload, built from the development blocks only: the
  holdout never reaches an AI, a learning or a comparison;
- validation of the AI's proposals: allow-listed, inside bounds, not a
  no-op and not a version the lineage already tested or was offered.

Research only: nothing here runs a test, changes a frozen spec or touches
PAPER, Risk Guard, Champion or LIVE state.
"""

from __future__ import annotations

import math
from datetime import date, datetime, timedelta, timezone
from decimal import Decimal, InvalidOperation
from typing import Any

from app.services.research_test_profiles import (
    HOLDOUT_KIND,
    RESEARCH_WINDOW_CAPITAL_USD,
    blocks_for,
    development_blocks,
    entry_timeframe,
    is_batch_entry,
    profile_direction,
)

BATCH_VERSION = "research-validation-batch-v1"
FINISHED = frozenset({"completed", "rejected"})
TERMINAL = FINISHED | {"skipped_insufficient_data"}
ACTIVE = frozenset({"pending", "running"})

# Development evidence classifications.
INCOMPLETE = "incomplete"
INSUFFICIENT_DATA = "insufficient_data"
INSUFFICIENT_TRADES = "insufficient_trades"
GATE_PASSED = "passed"
GATE_FAILED = "failed"
GATE_UNAVAILABLE = "gate_unavailable"
# A block the validation refused before any window (an invalid spec, a
# missing feature): neither evidence nor a lack of it.
BLOCKED = "blocked"
INSUFFICIENT_EVIDENCE = frozenset({INSUFFICIENT_DATA, INSUFFICIENT_TRADES, GATE_UNAVAILABLE})

# Gate outcomes that mean "not enough sample", not "no edge".
_SAMPLE_REASONS = {
    "insufficient_data_for_every_symbol",
    "no_walk_forward_results",
    "missing_history_for_symbol",
}
_SAMPLE_CHECKS = {"minimum_windows", "minimum_trades"}


def _num(value: Any) -> Decimal | None:
    if value is None or isinstance(value, bool) or value == "":
        return None
    try:
        number = Decimal(str(value))
    except (InvalidOperation, ValueError):
        return None
    return number if number.is_finite() else None


def _f(value: Decimal | None, places: int = 6) -> str | None:
    if value is None:
        return None
    return format(round(value, places).normalize(), "f")


def _day(value: Any) -> date | None:
    try:
        return date.fromisoformat(str(value)[:10])
    except (TypeError, ValueError):
        return None


# --- grouping and order ----------------------------------------------------


def batch_entries(payload: dict[str, Any]) -> dict[str, list[dict[str, Any]]]:
    """batch id -> its block entries in block order (queue order kept)."""
    batches: dict[str, list[dict[str, Any]]] = {}
    for entry in payload.get("entries") or []:
        if is_batch_entry(entry):
            batches.setdefault(str(entry["batch_id"]), []).append(entry)
    for entries in batches.values():
        entries.sort(key=lambda e: int(e.get("block") or 0))
    return batches


def expected_blocks(entry: dict[str, Any]) -> list[int]:
    timeframe = entry_timeframe(entry)
    full = int(entry.get("generation") or 0) == 0 and not entry.get("holdout_skipped")
    blocks = blocks_for(timeframe) if full else development_blocks(timeframe)
    return [int(b["block"]) for b in blocks]


def block_is_runnable(payload: dict[str, Any], entry: dict[str, Any]) -> bool:
    """A pending block runs only after every earlier block of its batch is
    terminal (completed, rejected or skipped for missing data). A failed or
    still pending earlier block holds the rest of the batch, so blocks never
    run out of order and the holdout always runs last."""
    if not is_batch_entry(entry):
        return True
    block = int(entry.get("block") or 0)
    earlier = [
        e for e in payload.get("entries") or []
        if is_batch_entry(e) and e.get("batch_id") == entry.get("batch_id")
        and int(e.get("block") or 0) < block
    ]
    present = {int(e.get("block") or 0) for e in earlier}
    if any(b < block and b not in present for b in expected_blocks(entry)):
        return False  # an earlier block was removed: the batch is broken
    return all(e.get("status") in TERMINAL for e in earlier)


def _by_kind(entries: list[dict[str, Any]]) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
    timeframe = entry_timeframe(entries[0]) if entries else None
    holdout_numbers = {int(b["block"]) for b in blocks_for(timeframe) if b["kind"] == HOLDOUT_KIND}
    dev = [e for e in entries if int(e.get("block") or 0) not in holdout_numbers]
    hold = [e for e in entries if int(e.get("block") or 0) in holdout_numbers]
    return dev, hold


def development_complete(entries: list[dict[str, Any]]) -> bool:
    """Every development block of the batch exists and is terminal."""
    if not entries:
        return False
    dev, _ = _by_kind(entries)
    wanted = {int(b["block"]) for b in development_blocks(entry_timeframe(entries[0]))}
    have = {int(e.get("block") or 0): e for e in dev}
    return set(have) == wanted and all(e.get("status") in TERMINAL for e in have.values())


def batch_complete(entries: list[dict[str, Any]]) -> bool:
    if not entries:
        return False
    have = {int(e.get("block") or 0) for e in entries}
    return set(expected_blocks(entries[0])) <= have and all(e.get("status") in TERMINAL for e in entries)


def analysis_ready(entries: list[dict[str, Any]]) -> bool:
    """When the AI may analyse the batch: generation 0 after the whole run
    (holdout included, though its result is never shown to the AI),
    generation 1+ after the development blocks."""
    if not entries:
        return False
    if int(entries[0].get("generation") or 0) == 0:
        return batch_complete(entries)
    return development_complete(entries)


def batch_state(entries: list[dict[str, Any]]) -> str:
    statuses = [e.get("status") for e in entries]
    if not entries:
        return "empty"
    if "running" in statuses:
        return "running"
    if "failed" in statuses:
        return "failed"
    if batch_complete(entries):
        return "completed"
    if development_complete(entries):
        return "development_completed"
    if any(s in TERMINAL for s in statuses):
        return "in_progress"
    return "pending"


# --- per block and aggregate metrics ---------------------------------------


def _symbol(entry: dict[str, Any]) -> str | None:
    symbols = entry.get("symbols") or []
    return symbols[0] if len(symbols) == 1 else None


def _per_symbol(entry: dict[str, Any]) -> dict[str, Any]:
    result = entry.get("result") if isinstance(entry.get("result"), dict) else {}
    return ((result.get("per_symbol") or {}).get(_symbol(entry) or "") or {})


def block_windows(entry: dict[str, Any]) -> list[dict[str, Any]] | None:
    """The block's walk-forward windows (minimal rows), None when the result
    did not store them."""
    result = entry.get("result") if isinstance(entry.get("result"), dict) else {}
    windows = (result.get("windows") or {}).get(_symbol(entry) or "")
    return list(windows) if isinstance(windows, list) else None


def _coverage(entry: dict[str, Any]) -> dict[str, Any]:
    period = entry.get("test_period") or {}
    start, end = _day(period.get("start")), _day(period.get("end"))
    block_days = (end - start).days + 1 if start and end else None
    windows = block_windows(entry)
    tested = None
    if windows is not None:
        tested = 0
        for w in windows:
            ws = (w.get("window") or {})
            a, b = ws.get("test_start"), ws.get("test_end")
            try:
                tested += (datetime.fromisoformat(str(b)) - datetime.fromisoformat(str(a))).days
            except (TypeError, ValueError):
                continue
    return {
        "block_days": block_days,
        "tested_days": tested,
        "tested_share": (
            round(tested / block_days, 4) if tested is not None and block_days else None
        ),
    }


def block_metrics(entry: dict[str, Any]) -> dict[str, Any]:
    m = _per_symbol(entry)
    windows = block_windows(entry)
    returns = [r for r in (_num((w.get("strategy") or {}).get("return_pct")) for w in windows or []) if r is not None]
    return {
        "trade_count": m.get("trade_count"),
        "wins": m.get("wins"),
        "losses": m.get("losses"),
        "net_pnl_usd": m.get("net_pnl_usd"),
        "gross_pnl_usd": m.get("gross_pnl_usd"),
        "fees_and_slippage_usd": m.get("fees_and_slippage_usd"),
        "return_pct": m.get("compound_return_pct"),
        "mean_window_return_pct": m.get("mean_return_pct"),
        "buy_hold_mean_return_pct": m.get("buy_hold_mean_return_pct"),
        "win_rate_pct": m.get("win_rate_pct"),
        "max_drawdown_pct": m.get("max_window_drawdown_pct"),
        "window_sharpe": m.get("window_sharpe_annualized"),
        "average_r": m.get("average_r"),
        "window_count": m.get("window_count") if m.get("window_count") is not None else (len(windows) if windows is not None else None),
        "positive_windows": m.get("positive_windows") if m.get("positive_windows") is not None else (sum(1 for r in returns if r > 0) if windows is not None else None),
        "regimes": m.get("regimes"),
        "exit_reasons": m.get("exit_reasons"),
        # Two-sided strategies: trades, wins and net PnL per side (None for
        # a one-sided strategy), so the hub shows which side made the result.
        "sides": block_sides(windows),
        **_coverage(entry),
    }


def block_sides(windows: list[dict[str, Any]] | None) -> dict[str, Any] | None:
    """Per-side totals of a two-sided strategy's windows (``side_check``),
    None when no window carries per-side figures."""
    from app.services.futures_backtest import side_check

    return side_check(windows or [])


def block_analysis(entry: dict[str, Any]) -> dict[str, Any] | None:
    """The block's stored research risk analysis (CVaR, liquidity stress,
    decision-time regimes), None when the result has none."""
    result = entry.get("result") if isinstance(entry.get("result"), dict) else {}
    value = (result.get("research_analysis") or {}).get(_symbol(entry) or "")
    return value if isinstance(value, dict) else None


def development_analysis(entries: list[dict[str, Any]]) -> dict[str, Any] | None:
    """The research risk analyses of the development blocks together
    (``research_risk_analysis.combine_blocks``). The holdout block is left
    out here and refused by ``combine_blocks``; a block skipped for missing
    data or without a stored analysis is reported as missing, never guessed.
    None until the development blocks are finished."""
    from app.services.research_risk_analysis import combine_blocks

    if not development_complete(entries):
        return None
    dev, _ = _by_kind(entries)
    kinds = {int(b["block"]): b["kind"] for b in blocks_for(entry_timeframe(entries[0]))}
    try:
        return combine_blocks([
            (int(e["block"]), kinds.get(int(e["block"]), "development"),
             block_analysis(e) if e.get("status") in FINISHED else None)
            for e in dev
        ])
    except (TypeError, ValueError, KeyError, ZeroDivisionError, AttributeError) as exc:
        # A malformed stored analysis never hides the batch or its verdict.
        return {"status": "unavailable", "reasons": [f"{type(exc).__name__}: {exc}"[:200]],
                "blocks": [int(e["block"]) for e in dev], "missing_blocks": []}


def _sharpe(returns: list[Decimal], test_days: int | None) -> Decimal | None:
    if len(returns) < 2 or not test_days:
        return None
    mean = sum(returns, Decimal(0)) / len(returns)
    var = sum(((r - mean) ** 2 for r in returns), Decimal(0)) / (len(returns) - 1)
    if var <= 0:
        return None
    return Decimal(str(float(mean) / math.sqrt(float(var)) * math.sqrt(365 / test_days)))


def aggregate_metrics(entries: list[dict[str, Any]]) -> dict[str, Any]:
    """The development blocks together (sums, compounded block returns,
    worst drawdown, window-weighted means and the window Sharpe over every
    window). Only finished blocks count."""
    done = [e for e in entries if e.get("status") in FINISHED]
    rows = [_per_symbol(e) for e in done]
    trades = sum(int(r.get("trade_count") or 0) for r in rows)
    wins = sum(int(r.get("wins") or 0) for r in rows)
    losses = sum(int(r.get("losses") or 0) for r in rows)
    net = sum((_num(r.get("net_pnl_usd")) or Decimal(0) for r in rows), Decimal(0))
    gross = sum((_num(r.get("gross_pnl_usd")) or Decimal(0) for r in rows), Decimal(0))
    fees = sum((_num(r.get("fees_and_slippage_usd")) or Decimal(0) for r in rows), Decimal(0))
    growth = Decimal(1)
    have_return = False
    for r in rows:
        value = _num(r.get("compound_return_pct"))
        if value is not None:
            growth *= 1 + value / 100
            have_return = True
    drawdowns = [d for d in (_num(r.get("max_window_drawdown_pct")) for r in rows) if d is not None]
    windows = sum(int(r.get("window_count") or 0) for r in rows)
    positive = sum(int(r.get("positive_windows") or 0) for r in rows)

    def weighted(key: str) -> Decimal | None:
        pairs = [(_num(r.get(key)), int(r.get("window_count") or 0)) for r in rows]
        pairs = [(v, n) for v, n in pairs if v is not None and n > 0]
        total = sum(n for _, n in pairs)
        return sum((v * n for v, n in pairs), Decimal(0)) / total if total else None

    returns = [
        r for e in done for r in (
            _num((w.get("strategy") or {}).get("return_pct")) for w in (block_windows(e) or [])
        ) if r is not None
    ]
    test_days = next(
        (int((e.get("result") or {}).get("window_test_days")) for e in done
         if (e.get("result") or {}).get("window_test_days")),
        None,
    )
    regimes: dict[str, dict[str, Any]] = {}
    exits: dict[str, int] = {}
    for r in rows:
        for name, item in (r.get("regimes") or {}).items():
            row = regimes.setdefault(
                name, {"windows": 0, "_sum": Decimal(0), "_weight": 0, "positive_windows": 0}
            )
            n = int((item or {}).get("windows") or 0)
            mean = _num((item or {}).get("mean_return_pct"))
            row["windows"] += n
            if mean is not None:
                # Window-weighted; a row without a window count weighs one.
                row["_sum"] += mean * max(n, 1)
                row["_weight"] += max(n, 1)
            row["positive_windows"] += int((item or {}).get("positive_windows") or 0)
        for reason, count in (r.get("exit_reasons") or {}).items():
            exits[reason] = exits.get(reason, 0) + int(count or 0)
    return {
        "blocks_finished": len(done),
        "trade_count": trades,
        "wins": wins,
        "losses": losses,
        "win_rate_pct": _f(Decimal(wins * 100) / (wins + losses), 4) if wins + losses else None,
        "net_pnl_usd": _f(net),
        "gross_pnl_usd": _f(gross),
        "fees_and_slippage_usd": _f(fees),
        "return_pct": _f((growth - 1) * 100) if have_return else None,
        "max_drawdown_pct": _f(max(drawdowns)) if drawdowns else None,
        "window_count": windows,
        "positive_windows": positive,
        "mean_window_return_pct": _f(weighted("mean_return_pct")),
        "buy_hold_mean_return_pct": _f(weighted("buy_hold_mean_return_pct")),
        "window_sharpe": _f(_sharpe(returns, test_days), 4),
        "regimes": {
            name: {
                "windows": row["windows"],
                "mean_return_pct": _f(row["_sum"] / row["_weight"]) if row["_weight"] else None,
                "positive_windows": row["positive_windows"],
            }
            for name, row in sorted(regimes.items())
        },
        "exit_reasons": dict(sorted(exits.items())),
        "window_capital_usd": format(RESEARCH_WINDOW_CAPITAL_USD, "f"),
    }


def combined_gate(entries: list[dict[str, Any]], *, settings: Any = None) -> dict[str, Any]:
    """The unchanged challenger gate over the union of the blocks' windows.

    Fails closed (``available: False``) when a finished block did not store
    its windows: the verdict is never guessed from block totals.
    """
    from app.services.research_validation import (
        challenger_eligibility,
        compact_walk_forward_summary,
    )
    from app.services.walk_forward import summarize_walk_forward

    if settings is None:
        from app.config import get_settings

        settings = get_settings()
    done = [e for e in entries if e.get("status") in FINISHED]
    if not done:
        return {"available": False, "reason": "no_finished_block"}
    windows: list[dict[str, Any]] = []
    for entry in done:
        rows = block_windows(entry)
        if rows is None:
            return {"available": False, "reason": f"windows_missing:block_{entry.get('block')}"}
        windows.extend(rows)
    windows.sort(key=lambda w: str((w.get("window") or {}).get("test_start") or ""))
    renumbered = [
        {**w, "window": {**(w.get("window") or {}), "index": i}} for i, w in enumerate(windows, start=1)
    ]
    symbol = _symbol(done[0]) or "?"
    per_symbol = {
        symbol: {
            "status": "completed" if renumbered else "insufficient_walk_forward_history",
            "walk_forward": compact_walk_forward_summary(summarize_walk_forward(renumbered)),
        }
    }
    gate = challenger_eligibility(
        per_symbol=per_symbol,
        settings=settings,
        version=settings.research_challenger_eligibility_version,
        symbol_mode=settings.research_challenger_symbol_mode,
    )
    failed = sorted(
        name for name, item in (gate.get("checks") or {}).items()
        if isinstance(item, dict) and item.get("passed") is False
    )
    eligible, reason = bool(gate.get("eligible")), gate.get("reason")
    # A two-sided strategy also needs every side net positive (owner's rule
    # 2026-10-25); one-sided windows carry no per-side figures.
    from app.services.futures_backtest import side_check

    sides = side_check(renumbered)
    if sides is not None and not sides["passed"]:
        eligible, reason = False, "side_net_negative"
        failed = sorted({*failed, "side_net_positive"})
    return {
        "available": True,
        "version": gate.get("version") or settings.research_challenger_eligibility_version,
        "eligible": eligible,
        "reason": reason,
        "side_check": sides,
        "failed_checks": failed,
        "paths": gate.get("paths"),
        "window_count": len(renumbered),
        "symbol_mode": settings.research_challenger_symbol_mode,
        "paper_promotion_allowed": False,
    }


def classify_development(
    entries: list[dict[str, Any]],
    gate: dict[str, Any] | None,
    aggregate: dict[str, Any],
    *,
    min_trades: int,
) -> dict[str, Any]:
    """Evidence of the development blocks. Missing data and too few trades
    are insufficient evidence, never an unprofitable strategy."""
    reasons: list[str] = []
    if not development_complete(entries):
        return {"classification": INCOMPLETE, "reasons": ["development_blocks_not_finished"]}
    skipped = [int(e["block"]) for e in entries if e.get("status") == "skipped_insufficient_data"]
    if skipped:
        reasons += [f"block_{b}_missing_data" for b in skipped]
    # Less than half of a block tested (data starting late, a gap): the
    # block's result does not describe the block. Unknown coverage (no
    # stored windows) is left to the gate, which then fails closed.
    shares = [(int(e["block"]), block_metrics(e).get("tested_share")) for e in entries
              if e.get("status") in FINISHED]
    partial = [block for block, share in shares if share is not None and share < 0.5]
    if partial:
        reasons += [f"block_{b}_partial_coverage" for b in partial]
    if reasons:
        return {"classification": INSUFFICIENT_DATA, "reasons": reasons}
    blocked = [
        f"block_{e['block']}:{(e['result'].get('block_gate') or {}).get('rejection_reason') or 'refused'}"
        for e in entries
        if e.get("status") in FINISHED and isinstance(e.get("result"), dict)
        and block_windows(e) in (None, [])
        and not int(_per_symbol(e).get("window_count") or 0)
        and (e["result"].get("block_gate") or {}).get("candidate_status") in ("rejected", "needs_feature")
    ]
    if blocked:
        return {"classification": BLOCKED, "reasons": blocked}
    if gate is None or not gate.get("available"):
        return {"classification": GATE_UNAVAILABLE, "reasons": [str((gate or {}).get("reason") or "gate_unavailable")]}
    if int(aggregate.get("trade_count") or 0) < min_trades:
        return {"classification": INSUFFICIENT_TRADES,
                "reasons": [f"trades_{aggregate.get('trade_count')}_below_{min_trades}"]}
    if gate.get("eligible"):
        return {"classification": GATE_PASSED, "reasons": [str(gate.get("reason"))]}
    if gate.get("reason") in _SAMPLE_REASONS or (
        gate.get("failed_checks") and set(gate["failed_checks"]) <= _SAMPLE_CHECKS
    ):
        return {"classification": INSUFFICIENT_TRADES, "reasons": [str(gate.get("reason"))]}
    return {"classification": GATE_FAILED, "reasons": list(gate.get("failed_checks") or [str(gate.get("reason"))])}


def batch_summary(entries: list[dict[str, Any]], *, settings: Any = None) -> dict[str, Any]:
    """Everything the Research Hub shows for one batch. The holdout block's
    metrics are shown to the operator but marked ``used_for_ai: False``;
    the development part is what AI, learning and comparison read."""
    if settings is None:
        from app.config import get_settings

        settings = get_settings()
    first = entries[0]
    timeframe = entry_timeframe(first)
    dev, hold = _by_kind(entries)
    aggregate = aggregate_metrics(dev)
    gate = combined_gate(dev, settings=settings) if development_complete(entries) else None
    evidence = classify_development(
        entries, gate, aggregate, min_trades=int(settings.research_challenger_min_trades),
    )
    by_number = {int(e.get("block") or 0): e for e in entries}
    blocks = []
    for block in blocks_for(timeframe):
        number = int(block["block"])
        entry = by_number.get(number)
        if entry is None and block["kind"] == HOLDOUT_KIND and (
            int(first.get("generation") or 0) > 0 or first.get("holdout_skipped")
        ):
            continue
        blocks.append({
            "block": number,
            "kind": block["kind"],
            "period": {"start": block["start"], "end": block["end"]},
            "entry_id": (entry or {}).get("id"),
            "status": (entry or {}).get("status") or "missing",
            "current_step": (entry or {}).get("current_step"),
            "holdout": block["kind"] == HOLDOUT_KIND,
            "metrics": block_metrics(entry) if entry and entry.get("status") in FINISHED else None,
        })
    done = sum(1 for b in blocks if b["status"] in TERMINAL)
    holdout = None
    if hold:
        h = hold[0]
        holdout = {
            "entry_id": h.get("id"),
            "status": h.get("status"),
            "metrics": block_metrics(h) if h.get("status") in FINISHED else None,
            # The holdout result never reaches an AI, a learning, a
            # comparison or discovery.
            "used_for_ai": False,
        }
    return {
        "version": BATCH_VERSION,
        "batch_id": first["batch_id"],
        "generation": int(first.get("generation") or 0),
        "lineage_root": first.get("lineage_root"),
        "parent_batch_id": first.get("parent_batch_id"),
        # Archived Research Hub card (research_hub_queue.archive_lineage):
        # hidden by default, nothing deleted.
        "archived": bool(first.get("archived_at")),
        "proposal_id": first.get("proposal_id"),
        "profile": first.get("profile"),
        "profile_label": first.get("profile_label"),
        # "short": the owner's SHORT strategies on Kraken prices with OKX
        # futures costs (funding not modelled; benchmarks on the same side).
        "direction": profile_direction(first.get("profile")),
        "strategy_family": first.get("strategy_family"),
        "spec_version": first.get("spec_version"),
        "strategy_lab_proposal_id": first.get("strategy_lab_proposal_id"),
        "symbol": _symbol(first),
        "timeframe_minutes": timeframe,
        "parameter_overrides": first.get("parameter_overrides") or {},
        "candidate_id": next(
            (str((e.get("result") or {}).get("candidate_id")) for e in entries
             if (e.get("result") or {}).get("candidate_id")),
            None,
        ),
        "state": batch_state(entries),
        "progress": {"done": done, "total": len(blocks)},
        "blocks": blocks,
        "development": {
            "blocks": [int(e["block"]) for e in dev],
            "aggregate": aggregate,
            "gate": gate,
            "evidence": evidence,
            # Per side over the finished development blocks so far (the
            # gate's side_check covers them once all are finished).
            "sides": block_sides([w for e in dev if e.get("status") in FINISHED
                                  for w in block_windows(e) or []]),
            # CVaR, liquidity stress and regime performance of the
            # development blocks together; shown and used only once the
            # whole planned run finished (``analysis_ready``).
            "analysis": development_analysis(entries) if analysis_ready(entries) else None,
        },
        "holdout": holdout,
        "holdout_skipped": first.get("holdout_skipped"),
        "analysis_ready": analysis_ready(entries),
        "analysis": analysis_of(entries),
    }


def analysis_anchor(entries: list[dict[str, Any]]) -> dict[str, Any]:
    """The entry that stores the batch's AI analysis (its first block)."""
    return entries[0]


def analysis_of(entries: list[dict[str, Any]]) -> dict[str, Any] | None:
    stored = analysis_anchor(entries).get("batch_analysis") if entries else None
    return stored if isinstance(stored, dict) else None


def development_entry(entries: list[dict[str, Any]], *, settings: Any = None) -> dict[str, Any] | None:
    """The development blocks of a finished batch as one test result (for
    Research Learning): id ``<batch_id>:development``, the development
    period and the totals in the report's per-symbol shape. None until the
    development blocks are finished. The holdout is never part of it."""
    if not development_complete(entries):
        return None
    summary = batch_summary(entries, settings=settings)
    dev, _ = _by_kind(entries)
    agg = summary["development"]["aggregate"]
    classification = summary["development"]["evidence"]["classification"]
    first = dev[0]
    periods = [b["period"] for b in summary["blocks"] if b["block"] in summary["development"]["blocks"]]
    passes: dict[str, int] = {}
    for e in dev:
        for symbol, count in ((e.get("result") or {}).get("all_rules_pass_count") or {}).items():
            if count is not None:
                passes[symbol] = passes.get(symbol, 0) + int(count)
    avg_r = [
        (_num(_per_symbol(e).get("average_r")), int(_per_symbol(e).get("trade_count") or 0))
        for e in dev if e.get("status") in FINISHED
    ]
    avg_r = [(v, n) for v, n in avg_r if v is not None and n > 0]

    def flt(value: Any) -> float | None:
        number = _num(value)
        return float(number) if number is not None else None

    return {
        "id": f"{summary['batch_id']}:development",
        "batch_id": summary["batch_id"],
        "profile": first.get("profile"),
        "profile_label": first.get("profile_label"),
        "strategy_lab_proposal_id": first.get("strategy_lab_proposal_id"),
        "strategy_family": first.get("strategy_family"),
        "spec_version": first.get("spec_version"),
        "symbols": list(first.get("symbols") or []),
        "generation": summary["generation"],
        "parameter_overrides": first.get("parameter_overrides"),
        "status": "rejected" if classification == GATE_FAILED else "completed",
        "test_period": {"start": periods[0]["start"], "end": periods[-1]["end"]},
        "step": None,
        "result": {
            "candidate_id": summary["candidate_id"],
            "candidate_status": "validated" if classification == GATE_PASSED else "rejected",
            "rejection_reason": None if classification == GATE_PASSED else classification,
            "evidence_level": {"evidence_level": "REJECTED" if classification == GATE_FAILED else classification.upper()},
            "development_evidence": summary["development"]["evidence"],
            "all_rules_pass_count": passes,
            "costs": (first.get("result") or {}).get("costs"),
            "per_symbol": {
                summary["symbol"] or "?": {
                    "trade_count": agg["trade_count"],
                    "wins": agg["wins"],
                    "losses": agg["losses"],
                    "compound_return_pct": flt(agg["return_pct"]),
                    "max_window_drawdown_pct": flt(agg["max_drawdown_pct"]),
                    "window_count": agg["window_count"],
                    "positive_windows": agg["positive_windows"],
                    "mean_return_pct": flt(agg["mean_window_return_pct"]),
                    "buy_hold_mean_return_pct": flt(agg["buy_hold_mean_return_pct"]),
                    "window_sharpe_annualized": flt(agg["window_sharpe"]),
                    "average_r": (
                        float(sum((v * n for v, n in avg_r), Decimal(0)) / sum(n for _, n in avg_r))
                        if avg_r else None
                    ),
                    "exit_reasons": agg["exit_reasons"],
                    "gross_pnl_usd": flt(agg["gross_pnl_usd"]),
                    "net_pnl_usd": flt(agg["net_pnl_usd"]),
                    "fees_and_slippage_usd": flt(agg["fees_and_slippage_usd"]),
                    "regimes": {
                        name: {"windows": row["windows"], "mean_return_pct": flt(row["mean_return_pct"]),
                               "positive_windows": row["positive_windows"]}
                        for name, row in agg["regimes"].items()
                    },
                }
            },
            "experiments": [x for e in dev for x in (e.get("result") or {}).get("experiments") or []],
            "research_analysis": development_analysis(entries),
        },
    }


# --- generations and lineage -----------------------------------------------


def lineage(summaries: list[dict[str, Any]], root: str) -> list[dict[str, Any]]:
    """Every batch of one original strategy, oldest generation first."""
    return sorted(
        (s for s in summaries if s.get("lineage_root") == root),
        key=lambda s: (s["generation"], s["batch_id"]),
    )


def variants_tested(summaries: list[dict[str, Any]], root: str) -> int:
    """Frozen versions of the lineage that finished the development blocks:
    the number of variants selected from on the same data (recorded for a
    later selection-bias control)."""
    return sum(
        1 for s in lineage(summaries, root)
        if s["development"]["evidence"]["classification"] != INCOMPLETE
    )


def holdout_exposure(entries: list[dict[str, Any]], root: str) -> dict[str, Any]:
    """How often the lineage's holdout block was run (it should be once:
    generation 0)."""
    looks = [
        e for e in entries
        if is_batch_entry(e) and e.get("lineage_root") == root
        and int(e.get("block") or 0) in {
            int(b["block"]) for b in blocks_for(entry_timeframe(e)) if b["kind"] == HOLDOUT_KIND
        }
        and e.get("status") in (FINISHED | ACTIVE)
    ]
    return {
        "holdout_runs": len(looks),
        "entry_ids": [e["id"] for e in looks],
        "final_verification": (
            "unseen_data_or_forward_paper_shadow_required"
        ),
    }


def _change(child: dict[str, Any], parent: dict[str, Any] | None) -> dict[str, Any]:
    mine = child.get("parameter_overrides") or {}
    theirs = (parent or {}).get("parameter_overrides") or {}
    return {k: {"from": theirs.get(k), "to": v} for k, v in sorted(mine.items()) if theirs.get(k) != v}


def generation_history(summaries: list[dict[str, Any]], root: str) -> list[dict[str, Any]]:
    by_id = {s["batch_id"]: s for s in summaries}
    out = []
    for s in lineage(summaries, root):
        parent = by_id.get(s.get("parent_batch_id") or "")
        dev = s["development"]
        out.append({
            "batch_id": s["batch_id"],
            "generation": s["generation"],
            "parent_batch_id": s.get("parent_batch_id"),
            "proposal_id": s.get("proposal_id"),
            "parameter_overrides": s.get("parameter_overrides") or {},
            "change": _change(s, parent),
            "state": s["state"],
            "classification": dev["evidence"]["classification"],
            "net_pnl_usd": dev["aggregate"]["net_pnl_usd"],
            "return_pct": dev["aggregate"]["return_pct"],
            "trade_count": dev["aggregate"]["trade_count"],
        })
    return out


def compare_generations(
    child_entries: list[dict[str, Any]],
    parent_entries: list[dict[str, Any]],
    *,
    min_trades: int = 10,
    solid_trades: int = 50,
) -> dict[str, Any]:
    """The child generation against its parent on the same development
    blocks: each block through ``strategy_comparison.compare`` (identical
    symbol, timeframe, period, costs, window settings and data source, or
    not comparable), then the development totals. Never "better" on a
    higher return alone, and always to be confirmed on unseen data."""
    from app.services.strategy_comparison import compare

    child_dev, _ = _by_kind(child_entries)
    parent_dev, _ = _by_kind(parent_entries)
    parent_by_block = {int(e.get("block") or 0): e for e in parent_dev}
    per_block = []
    blockers: list[str] = []
    for entry in child_dev:
        other = parent_by_block.get(int(entry.get("block") or 0))
        if other is None:
            blockers.append(f"parent_block_{entry.get('block')}_missing")
            continue
        result = compare(entry, other, min_trades=min_trades, solid_trades=solid_trades)
        if not result["valid"]:
            blockers += [f"block_{entry.get('block')}:{b}" for b in result["blockers"]]
        per_block.append({
            "block": int(entry.get("block") or 0),
            "valid": result["valid"],
            "blockers": result["blockers"],
            "verdict": result.get("verdict"),
            "metrics": result.get("metrics"),
        })
    for side, rows in (("child", child_dev), ("parent", parent_dev)):
        if not development_complete(rows):
            blockers.append(f"{side}_development_not_finished")
    a, b = aggregate_metrics(child_dev), aggregate_metrics(parent_dev)
    deltas = {}
    for key in ("net_pnl_usd", "return_pct", "mean_window_return_pct", "max_drawdown_pct",
                "window_sharpe", "trade_count", "fees_and_slippage_usd", "win_rate_pct"):
        x, y = _num(a.get(key)), _num(b.get(key))
        deltas[key] = {"child": a.get(key), "parent": b.get(key),
                       "delta": _f(x - y) if x is not None and y is not None else None}
    if blockers:
        verdict = "not_comparable"
    elif int(a["trade_count"]) < min_trades or int(b["trade_count"]) < min_trades:
        verdict = "insufficient_evidence"
    else:
        net = _num(deltas["net_pnl_usd"]["delta"]) or Decimal(0)
        mean = _num(deltas["mean_window_return_pct"]["delta"]) or Decimal(0)
        dd = _num(deltas["max_drawdown_pct"]["delta"])
        if net > 0 and mean > 0 and (dd is None or dd <= 0):
            verdict = "improved"
        elif net < 0 and mean < 0:
            verdict = "worse"
        else:
            verdict = "mixed"
    from app.services.research_risk_analysis import compare_analyses

    return {
        "child_batch_id": child_entries[0]["batch_id"] if child_entries else None,
        "parent_batch_id": parent_entries[0]["batch_id"] if parent_entries else None,
        "valid": not blockers,
        "blockers": sorted(set(blockers)),
        "per_block": per_block,
        "development": deltas,
        "verdict": verdict,
        # CVaR, stress and regime evidence of child and parent on the same
        # development blocks.
        "analyses": compare_analyses(
            development_analysis(child_entries), development_analysis(parent_entries)
        ),
        # The development blocks were used to choose this change: a
        # historical improvement is hypothesis evidence only.
        "needs_verification": True,
    }


# --- AI analysis input and proposal validation ------------------------------


def analysis_payload(
    entries: list[dict[str, Any]],
    *,
    settings: Any = None,
    current_parameters: dict[str, Any],
    tested_versions: list[dict[str, Any]],
    parent_comparison: dict[str, Any] | None,
    variants: int,
) -> dict[str, Any]:
    """The AI's evidence: the development blocks only. The holdout block is
    dropped here, before anything is serialised."""
    summary = batch_summary(entries, settings=settings)
    dev_numbers = set(summary["development"]["blocks"])
    blocks = [
        {
            "block": b["block"],
            "kind": b["kind"],
            "period": b["period"],
            "status": b["status"],
            "metrics": {
                k: v for k, v in (b["metrics"] or {}).items()
                if k not in ("block_days",)
            } if b["metrics"] else None,
        }
        for b in summary["blocks"]
        if b["block"] in dev_numbers and not b["holdout"]
    ]
    from app.services.research_risk_analysis import ai_summary

    first = entries[0]
    result = next((e.get("result") for e in entries if isinstance(e.get("result"), dict)), {}) or {}
    return {
        # CVaR, liquidity stress and decision-time regimes of the
        # development blocks (holdout excluded), compact: statuses, figures
        # and evidence classes only.
        "analyses": ai_summary(development_analysis(entries)),
        "strategy": first.get("profile_label") or first.get("strategy_family"),
        "strategy_family": first.get("strategy_family"),
        "spec": first.get("spec_version"),
        "generation": summary["generation"],
        "symbol": summary["symbol"],
        "timeframe_minutes": summary["timeframe_minutes"],
        "parameter_overrides": summary["parameter_overrides"],
        "costs": result.get("costs") or "10 bps fee + 5 bps slippage per side",
        "window_capital_usd": format(RESEARCH_WINDOW_CAPITAL_USD, "f"),
        "blocks": blocks,
        "development_total": summary["development"]["aggregate"],
        "gate": summary["development"]["gate"],
        "evidence": summary["development"]["evidence"],
        "parent_comparison": (
            {k: parent_comparison.get(k) for k in ("verdict", "development", "blockers", "analyses")}
            if parent_comparison else None
        ),
        "variants_tested_on_these_blocks": variants,
        "already_tested_or_proposed": tested_versions[:20],
        "allowed_parameters": current_parameters,
        "holdout": "excluded (locked final verification)",
    }


def version_key(values: dict[str, Any]) -> tuple[tuple[str, str], ...]:
    """The effective allow-listed parameter values of a version."""
    return tuple(sorted((k, format(Decimal(str(v)).normalize(), "f")) for k, v in values.items()))


def validate_proposals(
    proposals: list[dict[str, Any]],
    *,
    base_genome: dict[str, Any],
    current_overrides: dict[str, Any],
    known_versions: set[tuple[tuple[str, str], ...]],
    max_count: int,
) -> list[dict[str, Any]]:
    """Each AI change on its own: allow-listed and inside bounds, applied on
    top of the tested version's overrides; refused when it changes nothing,
    repeats a version the lineage already tested or was offered, or repeats
    another change of the same answer. At most ``max_count`` are kept."""
    from app.services.research_parameter_overrides import (
        ParameterOverrideError,
        apply_overrides,
        current_values,
        normalize_overrides,
    )

    current_genome = apply_overrides(base_genome, current_overrides) if current_overrides else base_genome
    current = current_values(current_genome)
    seen = set(known_versions) | {version_key(current)}
    out: list[dict[str, Any]] = []
    for raw in proposals[: max(0, max_count)]:
        parameter = raw.get("parameter")
        value = raw.get("value")
        row = {
            "parameter": parameter if isinstance(parameter, str) else None,
            "explanation": str(raw.get("rationale") or "").strip(),
            # Which research analyses the AI cited (grounded against their
            # evidence status before validation).
            "analyses_used": list(raw.get("analyses_used") or []),
            "unsupported_analyses": list(raw.get("unsupported_analyses") or []),
            "current_value": None,
            "proposed_value": None,
            "resulting_overrides": None,
        }
        try:
            change = normalize_overrides({parameter: value})
            resulting = normalize_overrides({**(current_overrides or {}), **change})
            values = current_values(apply_overrides(base_genome, resulting))
        except (ParameterOverrideError, TypeError) as exc:
            out.append({**row, "status": "invalid", "invalid_reason": str(exc)[:300]})
            continue
        if parameter in current:
            row["current_value"] = format(current[parameter].normalize(), "f")
        row["proposed_value"] = change[parameter]
        row["resulting_overrides"] = resulting
        key = version_key(values)
        if key == version_key(current):
            out.append({**row, "status": "invalid", "invalid_reason": "no_change"})
            continue
        if key in seen:
            out.append({**row, "status": "invalid", "invalid_reason": "duplicate_version"})
            continue
        if not row["explanation"]:
            out.append({**row, "status": "invalid", "invalid_reason": "missing_rationale"})
            continue
        seen.add(key)
        out.append({**row, "status": "proposed", "invalid_reason": None, "version_key": [list(p) for p in key]})
    return out


# --- research risk analyses for Strategy Lab and the Strategy Advisor --------


def batch_analysis_views(
    payload: dict[str, Any],
    *,
    settings: Any = None,
    lab_only: bool = False,
) -> list[dict[str, Any]]:
    """Every batch with its research risk analysis once the whole planned
    run finished (``analysis_ready``), the parent comparison of the
    analyses, and what the batch AI cited and named as risks. Development
    blocks only; the holdout never appears."""
    from app.services.research_test_profiles import is_lab_profile

    groups = batch_entries(payload)
    out = []
    for batch_id, entries in groups.items():
        first = entries[0]
        if lab_only and not is_lab_profile(first.get("profile")):
            continue
        ready = analysis_ready(entries)
        combined = development_analysis(entries) if ready else None
        parent_id = first.get("parent_batch_id")
        comparison = None
        if ready and parent_id in groups and analysis_ready(groups[parent_id]):
            from app.services.research_risk_analysis import compare_analyses

            comparison = compare_analyses(combined, development_analysis(groups[parent_id]))
        stored = analysis_of(entries) or {}
        result = next((e.get("result") for e in entries if isinstance(e.get("result"), dict)), {}) or {}
        periods = [b for b in development_blocks(entry_timeframe(first))]
        out.append({
            "batch_id": batch_id,
            "generation": int(first.get("generation") or 0),
            "lineage_root": first.get("lineage_root"),
            "parent_batch_id": parent_id,
            "strategy_lab_proposal_id": first.get("strategy_lab_proposal_id"),
            "profile": first.get("profile"),
            "profile_label": first.get("profile_label"),
            "strategy_family": first.get("strategy_family"),
            "symbol": _symbol(first),
            "timeframe_minutes": entry_timeframe(first),
            "parameter_overrides": first.get("parameter_overrides") or {},
            "costs": result.get("costs"),
            "development_period": (
                {"start": periods[0]["start"], "end": periods[-1]["end"]} if periods else None
            ),
            "state": batch_state(entries),
            "progress": {
                "done": sum(1 for e in entries if e.get("status") in TERMINAL),
                "total": len(expected_blocks(first)),
            },
            "analysis_ready": ready,
            "analysis": combined,
            "parent_comparison": comparison,
            "ai": {
                "status": stored.get("status"),
                "analysis_basis": stored.get("analysis_basis"),
                "risks": stored.get("risks") or [],
                "proposals": [
                    {k: p.get(k) for k in ("index", "parameter", "proposed_value", "status",
                                           "analyses_used", "unsupported_analyses")}
                    for p in stored.get("proposals") or []
                ],
            } if stored else None,
            "added_order": next(
                (i for i, e in enumerate(payload.get("entries") or []) if e.get("batch_id") == batch_id), 0
            ),
        })
    return out


def regime_rankings(views: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Strategies compared per market regime, only within groups of
    identical conditions (symbol, timeframe, development period and costs)
    and only on development blocks. A strategy is listed as fitting a regime
    only with positive evidence; insufficient evidence is never ranked."""
    from app.services.research_risk_analysis import NEGATIVE_EVIDENCE, POSITIVE_EVIDENCE

    groups: dict[str, list[dict[str, Any]]] = {}
    for v in views:
        analysis = v.get("analysis") or {}
        if not v.get("analysis_ready") or analysis.get("status") == "unavailable":
            continue
        costs = v.get("costs") or {}
        key = "|".join([
            str(v.get("symbol")), str(v.get("timeframe_minutes")),
            str((v.get("development_period") or {}).get("start")),
            str((v.get("development_period") or {}).get("end")),
            f"fee={costs.get('fee_bps_per_side')}", f"slip={costs.get('slippage_bps_per_side')}",
        ])
        groups.setdefault(key, []).append(v)
    out = []
    for key, members in sorted(groups.items()):
        regimes: dict[str, dict[str, list[dict[str, Any]]]] = {}
        for v in members:
            for name, row in (((v.get("analysis") or {}).get("regimes") or {}).get("by_regime") or {}).items():
                bucket = regimes.setdefault(name, {"fits": [], "does_not_fit": [], "insufficient": []})
                item = {
                    "batch_id": v["batch_id"], "strategy": v.get("profile_label") or v.get("strategy_family"),
                    "generation": v["generation"], "t_stat": row.get("t_stat"), "trades": row.get("trades"),
                    "net_pnl_usd": row.get("net_pnl_usd"),
                }
                evidence = row.get("evidence")
                if evidence == POSITIVE_EVIDENCE:
                    bucket["fits"].append(item)
                elif evidence == NEGATIVE_EVIDENCE:
                    bucket["does_not_fit"].append(item)
                elif evidence == "insufficient_evidence":
                    bucket["insufficient"].append(item)
        for bucket in regimes.values():
            bucket["fits"].sort(key=lambda i: -(i["t_stat"] or 0))
            bucket["does_not_fit"].sort(key=lambda i: (i["t_stat"] or 0))
        first = members[0]
        out.append({
            "comparison_key": key,
            "symbol": first.get("symbol"),
            "timeframe_minutes": first.get("timeframe_minutes"),
            "development_period": first.get("development_period"),
            "costs": first.get("costs"),
            "strategies": len(members),
            "regimes": dict(sorted(regimes.items())),
            "data": "development_blocks_only",
        })
    return out


def research_strategy_profiles(
    payload: dict[str, Any],
    *,
    settings: Any = None,
    limit: int = 8,
) -> dict[str, Any]:
    """For the Strategy Advisor: per lineage its latest batch with a
    finished analysis (best and worst regimes with the reasons, CVaR,
    liquidity stress, the AI's risks and what its proposals were based on)
    and the per-regime rankings across comparable strategies."""
    views = [v for v in batch_analysis_views(payload, settings=settings) if v["analysis_ready"]]
    latest: dict[str, dict[str, Any]] = {}
    for v in sorted(views, key=lambda x: (x["generation"], x["added_order"])):
        latest[str(v.get("lineage_root") or v["batch_id"])] = v
    profiles = sorted(latest.values(), key=lambda v: -v["added_order"])[: max(0, limit)]
    return {
        "version": "research-strategy-profiles-v1",
        "profiles": profiles,
        "rankings": regime_rankings(views),
        "data": "development_blocks_only",
        "holdout_included": False,
    }


def analyses_in_last_day(payload: dict[str, Any], *, now: datetime | None = None) -> int:
    """Batch analyses that called the AI in the last 24 hours (budget)."""
    now = now or datetime.now(timezone.utc)
    since = now - timedelta(hours=24)
    count = 0
    for entries in batch_entries(payload).values():
        analysis = analysis_of(entries)
        if not analysis or not analysis.get("called_at"):
            continue
        try:
            when = datetime.fromisoformat(str(analysis["called_at"]).replace("Z", "+00:00"))
        except ValueError:
            continue
        if when.tzinfo is None:
            when = when.replace(tzinfo=timezone.utc)
        if when >= since:
            count += 1
    return count


__all__ = [
    "BATCH_VERSION",
    "aggregate_metrics",
    "analyses_in_last_day",
    "analysis_payload",
    "analysis_ready",
    "batch_analysis_views",
    "batch_complete",
    "batch_entries",
    "batch_summary",
    "block_analysis",
    "block_is_runnable",
    "block_metrics",
    "classify_development",
    "combined_gate",
    "compare_generations",
    "development_analysis",
    "development_complete",
    "development_entry",
    "generation_history",
    "holdout_exposure",
    "lineage",
    "regime_rankings",
    "research_strategy_profiles",
    "validate_proposals",
    "variants_tested",
    "version_key",
]
