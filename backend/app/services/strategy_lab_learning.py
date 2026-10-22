"""Research Learning for Strategy Lab tests: what a finished Research Hub
test taught, stored as reusable, traceable knowledge.

After the Test-Robot finishes a Strategy Lab test (a queue entry
``completed`` or ``rejected``), ``analyze_entry`` reads the stored result
deterministically, without an AI call:

- metrics after fees and slippage: trades, net return, win rate, drawdown,
  average R, share of positive walk-forward windows, mean window return
  against buy and hold on the same windows, and an evidence grade from the
  validation's own trade floors;
- entry and exit problems (rules that rarely all pass, stops or time exits
  dominating, costs eating the gross result, negative average R);
- market regimes where it worked and failed (the report's per-regime window
  returns, else the Knowledge Bank ``STRATEGY_REGIME_HISTORICAL_VALIDATION``
  items of the test's experiments);
- Strategy Comparisons with other strategies on identical conditions;
- overfitting signals: a positive earlier step that turned negative on the
  next, unseen period, several strategies tested on the same data, a large
  return on a thin sample, and the holdout evidence status (never
  "independent");
- the realized-volatility states where it worked and failed, when a
  Volatility Intelligence profile of its experiments was stored before the
  learning (``research_robustness``): point-in-time labels of real trades,
  with a reference to the report; never a Monte Carlo figure (a simulation
  is not evidence);
- the verdict against the proposal's falsification criterion
  (``strategy_lab_thesis.evaluate_falsification``): ``promising``,
  ``falsified`` or ``insufficient_evidence`` (too few trades is never
  "falsified"), or ``no_thesis`` for proposals stored before the thesis.

Research Validation v2: a batch is learned from once its development
blocks are finished, as one result (``<batch_id>:development``, the blocks'
totals); single blocks and the holdout block are never learned from.

Each record is keyed by queue entry, result fingerprint and learning
version (``strategy_lab_test_learnings``, append-only): an unchanged result
is never analysed again. The next discovery reads them as T items (never
from the holdout). Research only: nothing here starts a test, changes a
strategy or touches PAPER, Risk Guard or LIVE.
"""

from __future__ import annotations

import math
from hashlib import sha256
from typing import Any

from app.services.research_evidence_status import entry_is_holdout
from app.services.research_test_profiles import is_batch_entry, is_lab_profile, parse_lab_profile_key
from app.services.strategy_lab_spec import canonical_json
from app.services.strategy_lab_thesis import evaluate_falsification

LEARNING_VERSION = "strategy-lab-learning-v1"
FINISHED = ("completed", "rejected")


def _f(value: Any) -> float | None:
    if value is None or isinstance(value, bool):
        return None
    try:
        number = float(value)
    except (TypeError, ValueError):
        return None
    return number if math.isfinite(number) else None


def result_fingerprint(entry: dict[str, Any], proposal: dict[str, Any] | None) -> str:
    """What the learning depends on: the stored result, the status and the
    thesis criteria. A changed result or criterion is a new learning."""
    return sha256(canonical_json({
        "status": entry.get("status"),
        "result": entry.get("result"),
        "test_period": entry.get("test_period"),
        "falsification": ((proposal or {}).get("thesis") or {}).get("falsification"),
    }).encode("utf-8")).hexdigest()


def _exit_mix(exit_reasons: dict[str, Any]) -> dict[str, float]:
    total = sum(int(v or 0) for v in exit_reasons.values())
    if not total:
        return {}
    mix = {"stop": 0, "trailing": 0, "target": 0, "time": 0, "rule": 0}
    for reason, count in exit_reasons.items():
        name = str(reason).lower()
        if "trail" in name:
            mix["trailing"] += int(count or 0)
        elif "stop" in name:
            mix["stop"] += int(count or 0)
        elif "take_profit" in name or "target" in name:
            mix["target"] += int(count or 0)
        elif "max_hold" in name or "time" in name:
            mix["time"] += int(count or 0)
        else:
            mix["rule"] += int(count or 0)
    return {k: round(v / total, 3) for k, v in mix.items() if v}


def test_metrics(entry: dict[str, Any], *, min_trades: int, solid_trades: int) -> dict[str, Any]:
    per_symbol = {
        s: m for s, m in ((entry.get("result") or {}).get("per_symbol") or {}).items() if isinstance(m, dict)
    }
    rows = list(per_symbol.values())
    trades = sum(int(m.get("trade_count") or 0) for m in rows) if rows else None
    returns = [r for r in (_f(m.get("compound_return_pct")) for m in rows) if r is not None]
    drawdowns = [abs(d) for d in (_f(m.get("max_window_drawdown_pct")) for m in rows) if d is not None]
    windows = sum(int(m.get("window_count") or 0) for m in rows)
    positive = sum(int(m.get("positive_windows") or 0) for m in rows)
    means = [r for r in (_f(m.get("mean_return_pct")) for m in rows) if r is not None]
    holds = [r for r in (_f(m.get("buy_hold_mean_return_pct")) for m in rows) if r is not None]
    wins = sum(int(m.get("wins") or 0) for m in rows)
    losses = sum(int(m.get("losses") or 0) for m in rows)
    avg_r = [r for r in (_f(m.get("average_r")) for m in rows) if r is not None]
    exits: dict[str, int] = {}
    for m in rows:
        for reason, count in (m.get("exit_reasons") or {}).items():
            exits[reason] = exits.get(reason, 0) + int(count or 0)
    gross = sum(_f(m.get("gross_pnl_usd")) or 0.0 for m in rows)
    costs = sum(_f(m.get("fees_and_slippage_usd")) or 0.0 for m in rows)
    grade = None
    if trades is not None:
        grade = "insufficient" if trades < min_trades else ("limited" if trades < solid_trades else "adequate")
    mean = sum(means) / len(means) if means else None
    hold = sum(holds) / len(holds) if holds else None
    return {
        "trades": trades,
        "return_pct": round(sum(returns) / len(returns), 4) if returns else None,
        "max_drawdown_pct": round(max(drawdowns), 4) if drawdowns else None,
        "win_rate_pct": round(wins * 100 / (wins + losses), 2) if wins + losses else None,
        "average_r": round(sum(avg_r) / len(avg_r), 4) if avg_r else None,
        "window_count": windows or None,
        "positive_window_share": round(positive / windows, 4) if windows else None,
        "mean_window_return_pct": round(mean, 4) if mean is not None else None,
        "buy_hold_mean_window_return_pct": round(hold, 4) if hold is not None else None,
        "beats_buy_and_hold": (mean > hold) if mean is not None and hold is not None else None,
        "gross_pnl_usd": round(gross, 4),
        "fees_and_slippage_usd": round(costs, 4),
        "exit_mix": _exit_mix(exits),
        "evidence_grade": grade,
        "all_rules_pass_count": (entry.get("result") or {}).get("all_rules_pass_count"),
    }


def _problems(metrics: dict[str, Any], thesis: dict[str, Any] | None, *, min_trades: int) -> list[str]:
    out = []
    passes = [int(v) for v in (metrics.get("all_rules_pass_count") or {}).values() if v is not None]
    if metrics.get("trades") is not None and metrics["trades"] < min_trades:
        out.append("entry_rarely_triggers" + (f" (all rules passed {min(passes)} times)" if passes else ""))
    mix = metrics.get("exit_mix") or {}
    if mix.get("stop", 0) >= 0.6:
        out.append("stops_dominate_exits")
    if mix.get("time", 0) >= 0.5:
        out.append("max_hold_exits_dominate")
    if (metrics.get("average_r") or 0) < 0:
        out.append("negative_average_r")
    gross, costs = metrics.get("gross_pnl_usd") or 0, metrics.get("fees_and_slippage_usd") or 0
    if gross > 0 and costs >= gross:
        out.append("costs_exceed_gross_edge")
    limit = ((thesis or {}).get("falsification") or {}).get("max_drawdown_pct")
    if limit is not None and metrics.get("max_drawdown_pct") is not None and metrics["max_drawdown_pct"] > limit:
        out.append("drawdown_above_thesis_limit")
    if metrics.get("beats_buy_and_hold") is False:
        out.append("below_buy_and_hold")
    return out


def _regimes(entry: dict[str, Any], bank_regimes: list[dict[str, Any]]) -> tuple[list[str], list[str]]:
    worked, failed = [], []
    reported: dict[str, dict[str, Any]] = {}
    for metrics in ((entry.get("result") or {}).get("per_symbol") or {}).values():
        for regime, row in ((metrics or {}).get("regimes") or {}).items():
            reported[str(regime)] = row
    if reported:
        for regime, row in sorted(reported.items()):
            mean = _f(row.get("mean_return_pct"))
            if mean is None or regime == "unclassified":
                continue
            (worked if mean > 0 else failed).append(regime)
        return worked, failed
    for item in bank_regimes:
        claim = item.get("claim") or {}
        label = f"{claim.get('trend_regime')}/{claim.get('volatility_regime')}"
        ret = _f((item.get("metrics") or {}).get("compound_return_pct"))
        if ret is None:
            continue
        (worked if ret > 0 else failed).append(label)
    return sorted(set(worked)), sorted(set(failed))


def research_analyses(entry: dict[str, Any]) -> dict[str, Any] | None:
    """The CVaR, liquidity stress and decision-time regime analysis of the
    test in learning form. A batch's development result carries the blocks
    combined; a legacy one-symbol entry carries its own block analysis."""
    from app.services.research_risk_analysis import (
        NEGATIVE_EVIDENCE,
        POSITIVE_EVIDENCE,
        combine_blocks,
        is_block_analysis,
    )

    stored = (entry.get("result") or {}).get("research_analysis")
    if not isinstance(stored, dict):
        return None
    combined = stored if "risk" in stored and "regimes" in stored else None
    if combined is None:
        analyses = [a for a in stored.values() if is_block_analysis(a)]
        if len(analyses) != 1 or len(stored) != 1:
            return None
        combined = combine_blocks([(1, "development", analyses[0])])
    if combined.get("status") == "unavailable":
        return {"status": "unavailable", "reasons": list(combined.get("reasons") or [])}
    risk = combined.get("risk") or {}
    stress = combined.get("liquidity_stress") or {}
    worst = (stress.get("scenarios") or {}).get(stress.get("worst_scenario") or "") or {}
    by_regime = (combined.get("regimes") or {}).get("by_regime") or {}
    return {
        "status": combined.get("status"),
        "risk": {k: risk.get(k) for k in ("status", "reasons", "observations", "var_95_pct", "cvar_95_pct")},
        "liquidity_stress": {
            "status": stress.get("status"),
            "worst_scenario": stress.get("worst_scenario"),
            "worst_net_pnl_change_pct": worst.get("net_pnl_change_pct_of_baseline"),
            "edge_survives_all": stress.get("edge_survives_all"),
        },
        "regimes": {
            "positive": [n for n, r in by_regime.items() if r.get("evidence") == POSITIVE_EVIDENCE],
            "negative": [n for n, r in by_regime.items() if r.get("evidence") == NEGATIVE_EVIDENCE],
            "insufficient": [n for n, r in by_regime.items() if r.get("evidence") == "insufficient_evidence"],
        },
        "independent_validation": False,
    }


def _analysis_problems(analyses: dict[str, Any] | None) -> list[str]:
    if not analyses or analyses.get("status") == "unavailable":
        return []
    out = []
    stress = analyses.get("liquidity_stress") or {}
    if stress.get("status") == "ok" and stress.get("edge_survives_all") is False:
        out.append("edge_disappears_under_liquidity_stress")
    for regime in (analyses.get("regimes") or {}).get("negative") or []:
        out.append(f"loses_in_regime:{regime}")
    return out


def _volatility(
    entry: dict[str, Any],
    profiles: list[dict[str, Any]],
) -> tuple[list[str], list[str], list[dict[str, Any]]]:
    """States worked/failed from the entry's stored volatility profiles of
    the same evidence partition (a holdout profile only on a holdout
    learning); ``SYMBOL:state`` when the entry tested several symbols. A
    batch's development result unites its blocks' profiles."""
    from app.services.volatility_intelligence import summary_for_learning

    holdout = bool(entry_is_holdout(entry))
    ids = {str(e.get("experiment_id")) for e in (entry.get("result") or {}).get("experiments") or []}
    several = len(entry.get("symbols") or []) > 1
    worked: list[str] = []
    failed: list[str] = []
    refs: list[dict[str, Any]] = []
    for row in profiles:
        report = row.get("report") or {}
        if row.get("report_kind") != "volatility_profile" or str(row.get("experiment_id")) not in ids:
            continue
        if bool((report.get("evidence_partition") or {}).get("holdout")) != holdout:
            continue
        summary = summary_for_learning({**report, "id": str(row.get("id")), "status": row.get("status")})
        refs.append(summary)
        if row.get("status") != "READY":
            continue
        prefix = f"{row.get('symbol')}:" if several else ""
        worked += [prefix + state for state in summary["states_worked"]]
        failed += [prefix + state for state in summary["states_failed"]]
    return sorted(set(worked)), sorted(set(failed)), refs


def _earlier_step(entry: dict[str, Any], entries: list[dict[str, Any]]) -> dict[str, Any] | None:
    """The unchanged parent test on the previous step (same profile and
    symbols), for the out-of-sample degradation check."""
    parent = next((e for e in entries if e.get("id") == entry.get("parent_id")), None)
    if parent and parent.get("profile") == entry.get("profile") and parent.get("status") in FINISHED:
        return parent
    return None


def analyze_entry(
    entry: dict[str, Any],
    *,
    job: dict[str, Any] | None,
    entries: list[dict[str, Any]],
    jobs: list[dict[str, Any]],
    proposal: dict[str, Any] | None,
    bank_regimes: list[dict[str, Any]] | None = None,
    min_trades: int = 10,
    solid_trades: int = 50,
    volatility_profiles: list[dict[str, Any]] | None = None,
) -> dict[str, Any]:
    """The learning record of one finished Strategy Lab test."""
    from app.services.strategy_comparison import comparisons_for
    from app.services.strategy_lab_knowledge import families_of

    thesis = (proposal or {}).get("thesis")
    metrics = test_metrics(entry, min_trades=min_trades, solid_trades=solid_trades)
    verdict = evaluate_falsification(thesis, metrics, system_min_trades=min_trades)
    result = entry.get("result") or {}
    level = str((result.get("evidence_level") or {}).get("evidence_level") or "").upper()
    reasons = list(verdict["reasons"])
    if verdict["verdict"] == "promising" and entry.get("status") == "rejected":
        # The validation's own gates (benchmarks, selection bias, windows)
        # rejected it: never promising, even if the thesis numbers held.
        verdict["verdict"] = "falsified" if level == "REJECTED" else "insufficient_evidence"
        reasons.append(f"validation_rejected: {result.get('rejection_reason') or level or 'rejected'}")
    worked, failed = _regimes(entry, bank_regimes or [])
    vol_worked, vol_failed, vol_refs = _volatility(entry, volatility_profiles or [])
    overfitting: list[str] = []
    earlier = _earlier_step(entry, entries)
    if earlier is not None:
        before = test_metrics(earlier, min_trades=min_trades, solid_trades=solid_trades).get("return_pct")
        if before is not None and before > 0 and (metrics.get("return_pct") or 0) <= 0:
            overfitting.append("degraded_on_next_period")
    same_data = [
        j for j in jobs
        if j.get("id") != entry.get("id") and is_lab_profile(j.get("profile"))
        and j.get("status") in FINISHED and j.get("symbols") == entry.get("symbols")
        and j.get("test_period") == entry.get("test_period")
        and _timeframe(j.get("profile")) == _timeframe(entry.get("profile"))
    ]
    if same_data:
        overfitting.append(f"multiple_testing:{len(same_data) + 1}_strategies_on_same_data")
    if (metrics.get("return_pct") or 0) > 20 and metrics.get("evidence_grade") != "adequate":
        overfitting.append("large_return_on_thin_sample")
    status = (job or {}).get("evidence_status") or {}
    comparisons = []
    if job is not None:
        for c in comparisons_for(job, jobs, min_trades=min_trades, solid_trades=solid_trades, limit=3)["comparisons"]:
            comparisons.append({"vs": c["old_strategy"], "verdict": c["verdict"],
                                "needs_verification": c["needs_verification"]})
    analyses = research_analyses(entry)
    spec = (proposal or {}).get("spec") or {}
    indicators = list((proposal or {}).get("indicators") or [])
    period = entry.get("test_period") or {}
    return {
        "queue_entry_id": entry["id"],
        "proposal_id": entry.get("strategy_lab_proposal_id"),
        "learning_version": LEARNING_VERSION,
        "result_fingerprint": result_fingerprint(entry, proposal),
        "verdict": verdict["verdict"],
        "step": entry.get("step"),
        "symbols": list(entry.get("symbols") or []),
        "timeframe_minutes": _timeframe(entry.get("profile")),
        "test_period_start": period.get("start"),
        "test_period_end": period.get("end"),
        "holdout": bool(entry_is_holdout(entry)),
        "evidence_status": status.get("status"),
        "experiment_ids": [str(e.get("experiment_id")) for e in result.get("experiments") or [] if e.get("experiment_id")],
        "metrics": metrics,
        "analysis": {
            "strategy": (proposal or {}).get("name") or entry.get("profile_label"),
            "families": families_of(set(indicators), (proposal or {}).get("name")),
            "indicators": indicators,
            "entry_rule_count": len(spec.get("entry_rules") or []),
            "reasons": reasons,
            "failed_criteria": verdict.get("failed") or [],
            "passed_criteria": verdict.get("passed") or [],
            "min_trades_used": verdict.get("min_trades_used"),
            "problems": _problems(metrics, thesis, min_trades=min_trades) + _analysis_problems(analyses),
            "regimes_worked": worked,
            "regimes_failed": failed,
            **(
                {
                    "volatility_states_worked": vol_worked,
                    "volatility_states_failed": vol_failed,
                    "volatility_profiles": vol_refs,
                }
                if vol_refs
                else {}
            ),
            "overfitting": overfitting,
            # CVaR, liquidity stress and decision-time regime evidence
            # (research_risk_analysis); never independent validation.
            "research_analyses": analyses,
            "comparisons": comparisons,
            "evidence_level": level or None,
            "rejection_reason": result.get("rejection_reason"),
            "evidence_status_reasons": list(status.get("reasons") or []),
            # A historical result, at best a chain-unseen holdout: never
            # independent proof (research_evidence_status).
            "independent": False,
        },
    }


def _timeframe(profile: Any) -> int | None:
    try:
        return parse_lab_profile_key(profile)["timeframe_minutes"]
    except Exception:  # noqa: BLE001 - a fixed profile has no lab key
        return None


def learnable_entries(payload: dict[str, Any]) -> list[dict[str, Any]]:
    """What Research Learning reads: legacy step entries one by one, and for
    a Research Validation v2 batch its development blocks together (one
    ``<batch_id>:development`` result once they are finished). A single
    block and the holdout block are never learned from."""
    from app.services.research_validation_batches import batch_entries, development_entry

    out = [e for e in payload.get("entries") or [] if not is_batch_entry(e)]
    for entries in batch_entries(payload).values():
        if not is_lab_profile(entries[0].get("profile")):
            continue
        combined = development_entry(entries)
        if combined is not None:
            out.append(combined)
    return out


def pending_learnings(
    payload: dict[str, Any],
    *,
    known: set[tuple[str, str]],
    proposals: dict[str, dict[str, Any]],
) -> list[dict[str, Any]]:
    """Finished Strategy Lab entries whose current result has no learning."""
    out = []
    for entry in learnable_entries(payload):
        if not is_lab_profile(entry.get("profile")) or entry.get("status") not in FINISHED:
            continue
        if not isinstance(entry.get("result"), dict):
            continue
        proposal = proposals.get(str(entry.get("strategy_lab_proposal_id") or ""))
        if (entry["id"], result_fingerprint(entry, proposal)) in known:
            continue
        out.append(entry)
    return out


async def record_learnings(
    *,
    repository: Any,
    payload: dict[str, Any],
    jobs: list[dict[str, Any]],
    min_trades: int,
    solid_trades: int,
    robustness_repository: Any | None = None,
) -> list[dict[str, Any]]:
    """Analyse every finished Strategy Lab entry without a learning for its
    current result and store it once (idempotent: a concurrent run inserts
    nothing twice). With ``robustness_repository`` the stored volatility
    profiles of the entry's experiments are part of the learning."""
    proposals = {str(p["id"]): p for p in await repository.list(limit=500)}
    known = await repository.learning_keys()
    entries = learnable_entries(payload)
    by_id = {j["id"]: j for j in jobs}
    stored = []
    for entry in pending_learnings(payload, known=known, proposals=proposals):
        proposal = proposals.get(str(entry.get("strategy_lab_proposal_id") or ""))
        experiment_ids = [str(e.get("experiment_id")) for e in (entry.get("result") or {}).get("experiments") or []]
        bank = await repository.regime_results(experiment_ids=experiment_ids) if experiment_ids else []
        profiles = (
            await robustness_repository.latest_reports(experiment_ids=experiment_ids)
            if robustness_repository is not None and experiment_ids
            else []
        )
        learning = analyze_entry(
            entry, job=by_id.get(entry["id"]), entries=entries, jobs=jobs, proposal=proposal,
            bank_regimes=bank, min_trades=min_trades, solid_trades=solid_trades,
            volatility_profiles=profiles,
        )
        row = await repository.insert_learning(learning=learning)
        if row is not None:
            stored.append(row)
    return stored


__all__ = [
    "LEARNING_VERSION",
    "analyze_entry",
    "pending_learnings",
    "record_learnings",
    "research_analyses",
    "result_fingerprint",
    "test_metrics",
]
