"""Strategy Lab: one strategy, its origin, its test history and its status.

Read-only presentation over the existing tables. A strategy is a
``strategy_candidates`` row; every ``research_experiments`` row of that
candidate is one test run of it (one per symbol and test period), so BTC and
ETH runs of the same strategy are one strategy with several runs, never
several strategies. Experiments without a candidate (baselines, or a
candidate that was deleted) are grouped by lineage.

Nothing here validates, queues, promotes or activates anything:

- the origin is read from ``origin_type``, ``research_source_id``,
  ``evidence`` and ``evidence.provenance`` and is ``unknown`` whenever those
  do not say it. ``origin_type = 'manual'`` alone never means a person wrote
  the strategy (the research runners create ``manual`` candidates);
- the reusability status reuses the backend's own gates
  (``operator_manual_challenger.manual_promotion_refusals``, the research
  source Challenger query in ``strategy_proposal``, the Challenger Registry,
  Promotion Gate decisions and ``paper_activation.paper_runtime_compatibility``).
  A historically profitable result is never enough for ``paper_eligible``:
  only a Promotion Gate ``PROMOTED`` decision for the strategy's Challenger
  is, and even then the Activation Authority Gate decides PAPER activation;
- the Research Hub link is the Test-Robot queue the API already reads.
"""

from __future__ import annotations

from decimal import Decimal, InvalidOperation
from typing import Any

from app.services.operator_manual_challenger import manual_promotion_refusals
from app.services.research_test_profiles import PROFILES, RUNNER_SCRIPTS

STRATEGY_LAB_VERSION = "strategy-lab-v1"

UNKNOWN = "unknown"

# Who created the strategy.
CREATOR_SYSTEM = "system"
CREATOR_AI = "ai"
CREATOR_RESEARCH_LEARNING = "research_learning"
CREATOR_OPERATOR = "operator"

# Reusability status, most advanced first.
PAPER_ELIGIBLE = "paper_eligible"
ELIGIBLE_FOR_CHALLENGER = "eligible_for_challenger"
REQUIRES_VALIDATION = "requires_validation"
REUSABLE_FOR_TESTING = "reusable_for_testing"
RESEARCH_ONLY = "research_only"
NOT_ELIGIBLE = "not_eligible"

# provenance.created_by values written by the automatic candidate paths.
POST_TRADE_CREATED_BY = "post-trade-candidate-v2"
AUTONOMOUS_CREATED_BY = "autonomous-strategy-evolution-v1"
ADVISOR_CREATED_BY_PREFIX = "agent-strategy-advisor"
MANUAL_DESIGN_VERSION = "manual-research-candidate-design-v1"
STRATEGY_LAB_ORIGIN = "strategy_lab_ai"

# Refusals that more validation evidence can clear (not a verdict).
_NEEDS_VALIDATION_REFUSALS = {
    "validation_summary_not_validated",
    "challenger_eligibility_not_v2",
    "evidence_policy_not_supported",
    "rule_review_pending",
}
_TERMINAL_STATUSES = {"rejected", "archived"}
_PENDING_STATUSES = {"draft", "queued_backtest", "backtesting", "walk_forward"}


def _dict(value: Any) -> dict[str, Any]:
    return value if isinstance(value, dict) else {}


def _text(value: Any) -> str | None:
    if value is None:
        return None
    text = str(value).strip()
    return text or None


def _decimal(value: Any) -> Decimal | None:
    if value is None or isinstance(value, bool):
        return None
    try:
        parsed = Decimal(str(value))
    except (InvalidOperation, TypeError, ValueError):
        return None
    return parsed if parsed.is_finite() else None


def runner_for_design_version(design_version: str | None) -> dict[str, str] | None:
    """The research runner script that builds a spec such as
    ``trend-following-candidates-v3`` (``None`` when no runner matches)."""
    version = _text(design_version)
    if version is None:
        return None
    for script, prefix in RUNNER_SCRIPTS:
        if version.startswith(prefix + "-"):
            return {
                "script": f"backend/scripts/{script}",
                "spec_version": version,
                "spec": version[len(prefix) + 1:],
            }
    return None


def classify_origin(
    candidate: dict[str, Any] | None,
    *,
    research_source: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """Who created the strategy, from what, and on which hypothesis.

    Every field is read from stored provenance; a value the rows do not
    state is ``unknown``/``None``. ``basis`` lists the stored fields the
    classification used, so the dashboard can show why.
    """
    if candidate is None:
        return {
            "creator": UNKNOWN,
            "creator_detail": None,
            "source_kind": UNKNOWN,
            "source": None,
            "hypothesis": None,
            "hypothesis_source": None,
            "parent_candidate_id": None,
            "approved_by": None,
            "runner": None,
            "rule_definition": None,
            "created_at": None,
            "basis": ["no_strategy_candidate"],
        }

    origin_type = _text(candidate.get("origin_type"))
    evidence = _dict(candidate.get("evidence"))
    provenance = _dict(evidence.get("provenance"))
    hypothesis = _dict(candidate.get("hypothesis"))
    overrides = _dict(provenance.get("parameter_overrides"))
    created_by = _text(provenance.get("created_by"))
    design_version = _text(evidence.get("design_version")) or _text(
        provenance.get("spec_version")
    )

    creator = UNKNOWN
    creator_detail: str | None = None
    source_kind = UNKNOWN
    source: dict[str, Any] | None = None
    parent: str | None = None
    approved_by: str | None = None
    basis: list[str] = [f"origin_type={origin_type or 'missing'}"]

    if origin_type == "research_source":
        creator = CREATOR_RESEARCH_LEARNING
        creator_detail = "rule_extraction"
        rs = research_source or {}
        source_type = _text(rs.get("source_type"))
        if candidate.get("research_source_id") is None:
            basis.append("research_source_id=missing")
        elif source_type == "youtube":
            source_kind = "youtube"
        elif source_type == "upload":
            source_kind = "document"
        else:
            basis.append("research_source=unreadable")
        if candidate.get("research_source_id") is not None:
            basis.append("research_source_id")
            source = {
                "research_source_id": str(candidate["research_source_id"]),
                "title": _text(rs.get("title")),
                "url": _text(rs.get("source_url")),
                "filename": _text(rs.get("original_filename")),
            }
    elif origin_type == "post_trade":
        if created_by and created_by.startswith(ADVISOR_CREATED_BY_PREFIX):
            creator = CREATOR_SYSTEM
            creator_detail = "strategy_advisor"
            basis.append(f"provenance.created_by={created_by}")
        elif created_by == AUTONOMOUS_CREATED_BY:
            creator = CREATOR_SYSTEM
            creator_detail = "autonomous_strategy_evolution"
            basis.append(f"provenance.created_by={created_by}")
        elif created_by == POST_TRADE_CREATED_BY:
            creator = CREATOR_SYSTEM
            creator_detail = "paper_learning_analysis"
            basis.append(f"provenance.created_by={created_by}")
        analysis_run = _text(evidence.get("source_analysis_run_id"))
        if evidence.get("data_source") == "paper" or analysis_run:
            source_kind = "paper_trading_results"
            basis.append(
                "evidence.data_source=paper"
                if evidence.get("data_source") == "paper"
                else "evidence.source_analysis_run_id"
            )
            source = {
                "analysis_run_id": analysis_run,
                "symbol": _text(evidence.get("symbol")),
                "observation_start": _text(evidence.get("observation_start")),
                "observation_end": _text(evidence.get("observation_end")),
                "sample_size": evidence.get("sample_size"),
            }
    elif origin_type == "manual":
        # 'manual' is the origin_type of every research-runner candidate and
        # of operator designs; only the evidence tells them apart.
        if overrides.get("approved_in") == "research_hub":
            creator = CREATOR_AI
            creator_detail = "research_ai_proposal"
            approved_by = CREATOR_OPERATOR
            source_kind = "derived_from_candidate"
            parent = _text(overrides.get("base_candidate_id"))
            source = {"parameter_overrides": _dict(overrides.get("overrides"))}
            basis.append("provenance.parameter_overrides.approved_in=research_hub")
        elif evidence.get("origin") == STRATEGY_LAB_ORIGIN:
            # Built from an AI proposal the operator approved in Strategy Lab.
            creator = CREATOR_AI
            creator_detail = "strategy_lab_discovery"
            approved_by = CREATOR_OPERATOR
            source_kind = "strategy_lab_proposal"
            source = {
                "strategy_lab_proposal_id": _text(provenance.get("strategy_lab_proposal_id")),
                "discovery_run_id": _text(provenance.get("discovery_run_id")),
                "ai_model": _text(provenance.get("ai_model")),
            }
            basis.append(f"evidence.origin={STRATEGY_LAB_ORIGIN}")
        elif evidence.get("origin") == "system_hypothesis":
            creator = CREATOR_SYSTEM
            creator_detail = "research_runner"
            source_kind = "system_hypothesis"
            basis.append("evidence.origin=system_hypothesis")
        elif (
            evidence.get("schema_version") == MANUAL_DESIGN_VERSION
            and _text(evidence.get("manual_design_fingerprint"))
        ):
            creator = CREATOR_OPERATOR
            creator_detail = "approved_manual_design"
            approved_by = CREATOR_OPERATOR
            source_kind = "derived_from_candidate"
            parent = _text(evidence.get("source_candidate_id"))
            basis.append(f"evidence.schema_version={MANUAL_DESIGN_VERSION}")
        else:
            basis.append("evidence=no_recognized_origin")

    statement = _text(hypothesis.get("statement"))
    runner = runner_for_design_version(design_version)
    strategy_type = _text(candidate.get("strategy_type"))
    return {
        "creator": creator,
        "creator_detail": creator_detail,
        "source_kind": source_kind,
        "source": source,
        "hypothesis": statement or _text(candidate.get("title")),
        "hypothesis_source": _text(provenance.get("hypothesis_source")),
        "parent_candidate_id": parent,
        "approved_by": approved_by,
        "runner": runner,
        "rule_definition": (
            {"strategy_type": strategy_type, "spec_version": design_version}
            if strategy_type or design_version
            else None
        ),
        "created_at": candidate.get("created_at"),
        "basis": basis,
    }


def research_hub_profile_for(candidate: dict[str, Any] | None) -> dict[str, Any] | None:
    """The Research Hub profile that tests this strategy's family.

    ``exact`` when the profile's frozen spec is this candidate (same lineage
    and spec version, no approved parameter override); otherwise the Hub
    only tests another version of the same family.
    """
    if candidate is None:
        return None
    lineage = _text(candidate.get("lineage"))
    if lineage is None:
        return None
    evidence = _dict(candidate.get("evidence"))
    provenance = _dict(evidence.get("provenance"))
    runner = runner_for_design_version(
        _text(evidence.get("design_version")) or _text(provenance.get("spec_version"))
    )
    derived = bool(_dict(provenance.get("parameter_overrides")))
    if evidence.get("origin") == STRATEGY_LAB_ORIGIN and runner:
        # A built Strategy Lab strategy is its own Research Hub profile.
        return {
            "key": f"{lineage}-{runner['spec']}",
            "label": _text(candidate.get("title")) or lineage,
            "spec_version": runner["spec"],
            "exact": not derived,
        }
    for key, profile in PROFILES.items():
        if profile["strategy_family"] != lineage:
            continue
        exact = bool(
            runner
            and runner["spec"] == profile["spec_version"]
            and not derived
        )
        return {
            "key": key,
            "label": profile["label"],
            "spec_version": profile["spec_version"],
            "exact": exact,
        }
    return None


def _paper_runtime(candidate: dict[str, Any]) -> tuple[bool | None, list[str]]:
    from app.services.paper_activation import paper_runtime_compatibility

    genome = _dict(candidate.get("genome"))
    strategy_type = _text(candidate.get("strategy_type"))
    if not genome or not strategy_type:
        return None, []
    try:
        return paper_runtime_compatibility(genome=genome, strategy_type=strategy_type)
    except Exception:  # unknown strategy type: the registry refuses it
        return False, ["unknown_strategy_type"]


def research_source_challenger_refusals(
    candidate: dict[str, Any],
    *,
    evidence_policy_status: str | None,
    rule_review_status: str | None,
) -> list[str]:
    """Why a research-source candidate is not picked by
    ``strategy_proposal.create_next_validated_candidate`` ([] when it is)."""
    reasons: list[str] = []
    summary = _dict(candidate.get("validation_summary"))
    eligibility = _dict(summary.get("challenger_eligibility"))
    if str(candidate.get("status") or "") != "validated":
        reasons.append(f"status_{candidate.get('status')}_not_validated")
    if summary.get("final_status") != "validated":
        reasons.append("validation_summary_not_validated")
    if eligibility.get("eligible") is not True:
        reasons.append("challenger_eligibility_not_eligible")
    if (rule_review_status or "skipped") not in {"completed", "skipped", "failed"}:
        reasons.append("rule_review_pending")
    if evidence_policy_status != "EVIDENCE_SUPPORTED":
        reasons.append("evidence_policy_not_supported")
    return reasons


def evaluate_reusability(
    candidate: dict[str, Any] | None,
    *,
    challenger: dict[str, Any] | None = None,
    evidence_policy_status: str | None = None,
    rule_review_status: str | None = None,
    test_profile: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """The strategy's reusability status and every reason behind it.

    Derived from the candidate row, its Challenger, the Promotion Gate
    decision and the same gate functions the backend uses. Historical
    returns are deliberately not an input.
    """
    if candidate is None:
        return {
            "status": RESEARCH_ONLY,
            "reasons": ["no_strategy_candidate"],
            "paper_runtime_compatible": None,
            "operator_approval_required": False,
        }

    status = str(candidate.get("status") or "")
    origin_type = str(candidate.get("origin_type") or "")
    summary = _dict(candidate.get("validation_summary"))
    compatible, incompatible = _paper_runtime(candidate)
    paper_reasons = [f"paper_incompatible:{r}" for r in incompatible]
    reasons: list[str] = []

    def result(value: str, operator: bool = False) -> dict[str, Any]:
        return {
            "status": value,
            "reasons": list(dict.fromkeys(reasons)),
            "paper_runtime_compatible": compatible,
            "operator_approval_required": operator,
        }

    if challenger:
        decision = str(challenger.get("promotion_decision") or "")
        latest = str(challenger.get("latest_event") or "")
        if decision == "PROMOTED":
            if compatible:
                reasons.append("promotion_gate_promoted")
                reasons.append("activation_authority_gate_decides_paper")
                return result(PAPER_ELIGIBLE)
            reasons.append("promotion_gate_promoted")
            reasons.extend(paper_reasons or ["paper_runtime_unverified"])
            return result(ELIGIBLE_FOR_CHALLENGER)
        if decision == "REJECTED":
            reasons.append("promotion_gate_rejected")
            return result(NOT_ELIGIBLE)
        if latest in {"rejected", "archived"}:
            reasons.append(f"challenger_{latest}")
            return result(NOT_ELIGIBLE)
        reasons.append("already_challenger")
        reasons.append("paper_shadow_and_promotion_gate_pending")
        return result(ELIGIBLE_FOR_CHALLENGER)

    if status in {"challenger", "promoted"}:
        reasons.append(f"status_{status}_without_challenger_row")
        return result(ELIGIBLE_FOR_CHALLENGER)

    if origin_type == "manual":
        refusals = manual_promotion_refusals(candidate)
        operator = True
    elif origin_type == "research_source":
        refusals = research_source_challenger_refusals(
            candidate,
            evidence_policy_status=evidence_policy_status,
            rule_review_status=rule_review_status,
        )
        operator = False
    elif origin_type == "post_trade":
        refusals = ["challenger_only_via_autonomous_evolution"]
        operator = False
    else:
        refusals = ["unknown_origin_type"]
        operator = False

    if not refusals:
        if operator:
            reasons.append("operator_approval_required")
        return result(ELIGIBLE_FOR_CHALLENGER, operator)

    rejection = _text(summary.get("rejection_reason"))
    failed_checks = [
        str(c) for c in summary.get("failed_challenger_checks") or [] if c
    ]
    terminal = status in _TERMINAL_STATUSES or summary.get("final_status") == "rejected"
    exact_profile = bool(test_profile and test_profile.get("exact"))

    if terminal:
        reasons.append(f"status_{status}" if status in _TERMINAL_STATUSES else "validation_rejected")
        if rejection:
            reasons.append(f"rejection_reason:{rejection}")
        reasons.extend(f"failed_check:{c}" for c in failed_checks)
        if exact_profile and status != "archived":
            reasons.append("research_hub_profile_available")
            return result(REUSABLE_FOR_TESTING)
        return result(NOT_ELIGIBLE)

    if summary.get("final_status") == "needs_feature":
        reasons.append("needs_feature")
        return result(RESEARCH_ONLY)
    if origin_type == "post_trade" and not _dict(candidate.get("genome")):
        reasons.extend(refusals)
        reasons.append("no_genome_snapshot")
        return result(RESEARCH_ONLY)
    if not _dict(candidate.get("genome")):
        reasons.append("no_genome_snapshot")
        return result(RESEARCH_ONLY)
    if compatible is False:
        reasons.extend(paper_reasons)
        if status in _PENDING_STATUSES:
            reasons.append(f"status_{status}")
        return result(RESEARCH_ONLY)
    if status in _PENDING_STATUSES:
        reasons.append(f"status_{status}")
        return result(REQUIRES_VALIDATION)

    # Validated, but the Challenger path refuses it.
    reasons.extend(refusals)
    if any(r in _NEEDS_VALIDATION_REFUSALS for r in refusals) and not any(
        r == "no_symbol_with_window_sharpe_gte_0_5"
        or r == "challenger_eligibility_not_eligible"
        for r in refusals
    ):
        return result(REQUIRES_VALIDATION)
    if exact_profile:
        reasons.append("research_hub_profile_available")
        return result(REUSABLE_FOR_TESTING)
    return result(NOT_ELIGIBLE)


def experiment_timeframe_minutes(
    experiment: dict[str, Any], candidate: dict[str, Any] | None
) -> int | None:
    """Signal timeframe: the first entry rule of the genome the run used
    (``config_snapshot``), else of the candidate; ``None`` when unknown."""
    stored = experiment.get("timeframe_minutes")
    if stored is not None:
        try:
            return int(stored)
        except (TypeError, ValueError):
            pass
    genome = _dict((candidate or {}).get("genome"))
    rules = _dict(genome.get("rule_spec")).get("entry_rules") or []
    if rules and isinstance(rules[0], dict) and rules[0].get("timeframe_minutes") is not None:
        try:
            return int(rules[0]["timeframe_minutes"])
        except (TypeError, ValueError):
            return None
    return None


def experiment_metrics(summary: dict[str, Any]) -> dict[str, Any]:
    """Trades, net PnL after costs, win rate, PF and drawdown of one run.

    Walk-forward runs keep them in ``summary.strategy`` (net of the
    configured fee and slippage); single-window runs at the top level.
    """
    strategy = _dict(summary.get("strategy"))

    def pick(*keys: str) -> Any:
        for key in keys:
            if strategy.get(key) is not None:
                return strategy[key]
            if summary.get(key) is not None:
                return summary[key]
        return None

    return {
        "trade_count": pick("trade_count"),
        "net_pnl_usd": pick("net_pnl_usd"),
        "execution_cost_usd": pick("total_execution_cost_usd"),
        "return_pct": pick("compound_return_pct", "return_pct"),
        "win_rate_pct": pick("win_rate_pct"),
        "profit_factor": pick("profit_factor"),
        "max_drawdown_pct": pick("worst_max_drawdown_pct", "max_drawdown_pct"),
    }


def _experiment_row(
    experiment: dict[str, Any],
    candidate: dict[str, Any] | None,
    windows: list[dict[str, Any]],
) -> dict[str, Any]:
    summary = _dict(experiment.get("summary"))
    detail = _dict(summary.get("evidence_level_detail"))
    error = _dict(experiment.get("error_metadata"))
    candidate_evidence = _dict((candidate or {}).get("evidence"))
    return {
        "id": str(experiment["id"]),
        "candidate_id": (
            str(experiment["candidate_id"]) if experiment.get("candidate_id") else None
        ),
        "name": experiment.get("name"),
        "experiment_number": experiment.get("experiment_number"),
        "experiment_type": experiment.get("experiment_type"),
        "status": experiment.get("status"),
        "symbol": experiment.get("symbol"),
        "lineage": experiment.get("lineage"),
        "strategy_type": experiment.get("strategy_type"),
        "mode": experiment.get("mode"),
        "spec_version": (
            _text(experiment.get("spec_version"))
            or _text(candidate_evidence.get("design_version"))
        ),
        "strategy_version": experiment.get("strategy_version"),
        "parameter_overrides": _dict(experiment.get("parameter_overrides")) or None,
        "timeframe_minutes": experiment_timeframe_minutes(experiment, candidate),
        "evaluation_start": experiment.get("evaluation_start"),
        "evaluation_end": experiment.get("evaluation_end"),
        "created_at": experiment.get("created_at"),
        "completed_at": experiment.get("completed_at"),
        "window_count": len(windows),
        "metrics": experiment_metrics(summary),
        "evidence_level": _text(summary.get("evidence_level")),
        "rejection_reason": (
            _text(detail.get("reason"))
            if _text(summary.get("evidence_level")) == "REJECTED"
            else None
        ),
        "error_reason": _text(error.get("reason")) or _text(error.get("error")),
        "summary": summary,
        "windows": windows,
    }


def _archive_view(
    candidate: dict[str, Any] | None,
    linked_jobs: list[dict[str, Any]],
    queue_entries: list[dict[str, Any]] | None,
) -> dict[str, Any] | None:
    from app.services.full_candidate_validation import active_full_validation
    from app.services.strategy_archive import archive_refusal

    if candidate is None:
        return None
    status = _text(candidate.get("status"))
    test_active = any(j.get("status") in ("pending", "running") for j in linked_jobs) or (
        active_full_validation(queue_entries or [], str(candidate["id"])) is not None
    )
    reason = archive_refusal(
        status=status,
        has_challenger=bool(candidate.get("challenger")),
        has_strategy_version=False,
        test_active=test_active,
    )
    return {
        "archived": status == "archived",
        "allowed": reason is None,
        "reason": reason,
    }


def _promotion_view(
    candidate: dict[str, Any] | None,
    *,
    hub_batches: list[dict[str, Any]] | None,
    queue_entries: list[dict[str, Any]] | None,
    compatible: bool | None,
    paper_reasons: list[str],
) -> dict[str, Any] | None:
    from app.services.full_candidate_validation import (
        active_full_validation,
        candidate_batches,
        full_validation_refusals,
    )

    if candidate is None:
        return None
    candidate_id = str(candidate["id"])
    active = active_full_validation(queue_entries or [], candidate_id)
    refusals = full_validation_refusals(
        candidate=candidate,
        batches=candidate_batches(hub_batches or [], candidate_id),
        entries=queue_entries or [],
        paper_compatibility=None if compatible is None else (bool(compatible), [
            r.removeprefix("paper_incompatible:") for r in paper_reasons
        ]),
    )
    return {
        "full_validation_offered": not refusals,
        "full_validation_refusals": refusals,
        # "Kör nu" in "Vägen till Challenger" needs whether it was already
        # requested (the queue entry's run_now_requested_at).
        "full_validation_entry": (
            {
                "id": active["id"],
                "status": active["status"],
                "run_now_requested_at": active.get("run_now_requested_at"),
            }
            if active else None
        ),
    }


def hub_batch_verdict(
    summary: dict[str, Any],
    *,
    variant_symbols: list[dict[str, Any]] | None = None,
    original_symbols: list[dict[str, Any]] | None = None,
) -> dict[str, Any]:
    """The Research Hub outcome of one validation batch as Strategy Lab
    shows it: the development blocks' evidence class from the batch's own
    summary (``research_validation_batches.batch_summary``), never the
    holdout and never the candidate row's status. ``variant_symbols`` is
    the Research Hub's "Testa på <symbol>" offer for the batch
    (``research_hub_queue.variant_symbols``) and ``original_symbols`` the
    symbols an original batch is not yet tested on
    (``research_hub_queue.original_symbols``), so Strategy Lab can offer
    the missing test; the API re-checks both."""
    development = _dict(summary.get("development"))
    evidence = _dict(development.get("evidence"))
    return {
        "batch_id": summary.get("batch_id"),
        "candidate_id": _text(summary.get("candidate_id")),
        "generation": int(summary.get("generation") or 0),
        "symbol": summary.get("symbol"),
        "state": summary.get("state"),
        "progress": summary.get("progress"),
        "development_blocks": development.get("blocks") or [],
        "classification": _text(evidence.get("classification")),
        "reasons": [str(r) for r in evidence.get("reasons") or []],
        # The development blocks together (never the holdout): what the
        # "Klarar kraven" view sorts by.
        "window_sharpe": _dict(development.get("aggregate")).get("window_sharpe"),
        "trade_count": _dict(development.get("aggregate")).get("trade_count"),
        "profile": summary.get("profile"),
        "variant_symbols": list(variant_symbols or []),
        "original_symbols": list(original_symbols or []),
    }


def passed_ranking(hub_batches: list[dict[str, Any]]) -> dict[str, dict[str, Any]]:
    """Strategy Lab "Klarar kraven (BTC + ETH)": every candidate whose newest
    generation finished and passed on BTC/USD and ETH/USD (the same rule as
    "Kör full validering", ``full_validation_refusals``), with the weaker
    symbol's development window Sharpe and the trades of both. Sorting by
    the weaker symbol keeps one strong market from hiding a weak one. A
    ranking, never a PAPER or promotion decision."""
    from app.services.full_candidate_validation import REQUIRED_SYMBOLS, candidate_batches

    ranking: dict[str, dict[str, Any]] = {}
    for candidate_id in {str(b["candidate_id"]) for b in hub_batches if b.get("candidate_id")}:
        newest = {b.get("symbol"): b for b in candidate_batches(hub_batches, candidate_id)}
        rows = [newest.get(symbol) for symbol in REQUIRED_SYMBOLS]
        if not all(r and r.get("state") == "completed" and r.get("classification") == "passed" for r in rows):
            continue
        # The batch summary stores figures as strings ("1.1304"): compare them
        # as numbers, never lexicographically, and keep None when any is
        # missing or unreadable.
        sharpes = [_decimal(r.get("window_sharpe")) for r in rows]
        trades = [_decimal(r.get("trade_count")) for r in rows]
        ranking[candidate_id] = {
            "min_window_sharpe": (
                float(min(sharpes)) if all(v is not None for v in sharpes) else None
            ),
            "trade_count": sum(int(v) for v in trades if v is not None),
            "generation": int(rows[0].get("generation") or 0),
        }
    return ranking


def passed_order(strategies: list[dict[str, Any]], ranking: dict[str, dict[str, Any]]) -> list[dict[str, Any]]:
    """Attach ``passed`` and order: weaker-symbol Sharpe high to low (unknown
    last), then more trades, then the newest test."""
    for s in strategies:
        s["passed"] = ranking.get(str(s.get("candidate_id")))
    newest_first = sorted(strategies, key=lambda s: str(s.get("last_tested_at") or ""), reverse=True)
    return sorted(
        newest_first,
        key=lambda s: (
            (s["passed"] or {}).get("min_window_sharpe") is None,
            -((s["passed"] or {}).get("min_window_sharpe") or 0),
            -int((s["passed"] or {}).get("trade_count") or 0),
        ),
    )


def build_strategy(
    *,
    identity: dict[str, Any],
    candidate: dict[str, Any] | None,
    experiments: list[dict[str, Any]],
    windows: dict[str, list[dict[str, Any]]],
    queue_jobs: list[dict[str, Any]] | None,
    hub_batches: list[dict[str, Any]] | None = None,
    queue_entries: list[dict[str, Any]] | None = None,
) -> dict[str, Any]:
    """One Strategy Lab entry: identity, origin, runs, status, Hub links.

    ``queue_jobs`` is ``None`` when the Test-Robot queue is unreadable; the
    Research Hub link then says so instead of claiming there is no test.
    """
    rs = _dict((candidate or {}).get("research_source")) if candidate else {}
    challenger = _dict((candidate or {}).get("challenger")) or None
    profile = research_hub_profile_for(candidate)
    runs = [
        _experiment_row(e, candidate, windows.get(str(e["id"]), []))
        for e in sorted(
            experiments,
            key=lambda e: (str(e.get("created_at") or ""), str(e["id"])),
            reverse=True,
        )
    ]
    lineage = (
        _text((candidate or {}).get("lineage"))
        or _text(identity.get("orphan_lineage"))
        or (runs[0]["lineage"] if runs else None)
    )
    summary = _dict((candidate or {}).get("validation_summary"))
    reusability = evaluate_reusability(
        candidate,
        challenger=challenger,
        evidence_policy_status=_text((candidate or {}).get("evidence_policy_status")),
        rule_review_status=_text(rs.get("rule_review_status")),
        test_profile=profile,
    )
    experiment_ids = {r["id"] for r in runs}
    candidate_id = str(candidate["id"]) if candidate else None
    linked: list[dict[str, Any]] = []
    for job in queue_jobs or []:
        result = _dict(job.get("result"))
        job_candidate = _text(result.get("candidate_id"))
        job_experiments = {str(e) for e in result.get("experiment_ids") or [] if e}
        matches = (
            (candidate_id is not None and job_candidate == candidate_id)
            or bool(job_experiments & experiment_ids)
            or (
                job_candidate is None
                and profile is not None
                and profile["exact"]
                and job.get("profile") == profile["key"]
                and not job.get("parameter_overrides")
            )
        )
        if matches:
            linked.append(
                {
                    "id": job.get("id"),
                    "status": job.get("status"),
                    "step": job.get("step"),
                    "symbols": job.get("symbols") or [],
                    "test_period": job.get("test_period"),
                }
            )
    symbols = sorted({r["symbol"] for r in runs if r.get("symbol")})
    return {
        "id": candidate_id or f"lineage:{lineage}",
        "candidate_id": candidate_id,
        "title": _text((candidate or {}).get("title")),
        "lineage": lineage,
        "strategy_type": (
            _text((candidate or {}).get("strategy_type"))
            or (runs[0]["strategy_type"] if runs else None)
        ),
        "candidate_status": _text((candidate or {}).get("status")),
        "strategy_full_name": _text((candidate or {}).get("full_name")),
        "strategy_last_name": _text((candidate or {}).get("last_name")),
        "strategy_number": (candidate or {}).get("strategy_number"),
        "created_at": (candidate or {}).get("created_at"),
        "last_tested_at": identity.get("last_tested_at"),
        "origin": classify_origin(candidate, research_source=rs or None),
        "validation": {
            "final_status": _text(summary.get("final_status")),
            # Set by a full candidate validation (full_candidate_validation):
            # e.g. that the holdout years were already seen.
            "validation_context": _dict(summary.get("validation_context")) or None,
            "rejection_reason": _text(summary.get("rejection_reason")),
            "failed_challenger_checks": [
                str(c) for c in summary.get("failed_challenger_checks") or [] if c
            ],
        },
        "reusability": reusability,
        "challenger": (
            {
                "id": str(challenger["id"]),
                "source_kind": challenger.get("source_kind"),
                "strategy_version": challenger.get("strategy_version"),
                "latest_event": challenger.get("latest_event"),
                "promotion_decision": challenger.get("promotion_decision"),
                "paper_activated": bool(challenger.get("paper_activated")),
            }
            if challenger
            else None
        ),
        "history": {
            "run_count": len(runs),
            "single_run": len(runs) == 1,
            "symbols": symbols,
            "runs": runs,
        },
        # Research Hub → full candidate validation → Challenger: whether
        # "Kör full validering" is offered and why not (the API re-checks).
        "promotion": _promotion_view(
            candidate, hub_batches=hub_batches, queue_entries=queue_entries,
            compatible=reusability.get("paper_runtime_compatible"),
            paper_reasons=[r for r in reusability.get("reasons") or [] if r.startswith("paper_incompatible:")],
        ),
        # "Arkivera" / "Återställ" (strategy_archive; the API re-checks).
        "archive": _archive_view(candidate, linked, queue_entries),
        "research_hub": {
            "available": queue_jobs is not None,
            "profile": profile,
            "jobs": linked,
            # This candidate's validation batches (Research Validation v2),
            # newest generation first: what the strategy's Research Hub
            # tests concluded (hub_batch_verdict).
            "batches": sorted(
                (
                    b for b in hub_batches or []
                    if candidate_id is not None and b.get("candidate_id") == candidate_id
                ),
                key=lambda b: (-int(b.get("generation") or 0), str(b.get("symbol") or "")),
            ),
        },
    }


def strategy_lab_page(
    raw: dict[str, Any],
    *,
    queue_jobs: list[dict[str, Any]] | None,
    limit: int,
    offset: int,
    hub_batches: list[dict[str, Any]] | None = None,
    queue_entries: list[dict[str, Any]] | None = None,
) -> dict[str, Any]:
    """Assemble ``get_strategy_lab_page`` rows into Strategy Lab entries,
    in the repository's page order. ``hub_batches`` are
    ``hub_batch_verdict`` rows of every validation batch in the queue."""
    candidates = {str(c["id"]): c for c in raw.get("candidates") or []}
    by_candidate: dict[str, list[dict[str, Any]]] = {}
    by_lineage: dict[str, list[dict[str, Any]]] = {}
    for experiment in raw.get("experiments") or []:
        if experiment.get("candidate_id") is not None:
            by_candidate.setdefault(str(experiment["candidate_id"]), []).append(experiment)
        else:
            by_lineage.setdefault(str(experiment.get("lineage")), []).append(experiment)
    windows: dict[str, list[dict[str, Any]]] = {}
    for window in raw.get("windows") or []:
        windows.setdefault(str(window["experiment_id"]), []).append(
            {k: v for k, v in window.items() if k != "experiment_id"}
        )
    strategies = []
    for identity in raw.get("identities") or []:
        if identity.get("candidate_id") is not None:
            key = str(identity["candidate_id"])
            candidate = candidates.get(key)
            if candidate is None:  # deleted between the two queries
                continue
            experiments = by_candidate.get(key, [])
        else:
            candidate = None
            experiments = by_lineage.get(str(identity.get("orphan_lineage")), [])
        strategies.append(
            build_strategy(
                identity=identity,
                candidate=candidate,
                experiments=experiments,
                windows=windows,
                queue_jobs=queue_jobs,
                hub_batches=hub_batches,
                queue_entries=queue_entries,
            )
        )
    total = int(raw.get("total") or 0)
    return {
        "version": STRATEGY_LAB_VERSION,
        "total": total,
        "limit": limit,
        "offset": offset,
        "has_more": offset + len(raw.get("identities") or []) < total,
        "research_hub_available": queue_jobs is not None,
        "strategies": strategies,
    }
