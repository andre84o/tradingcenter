from __future__ import annotations

from collections import Counter
from hashlib import sha256
import json
from typing import Any

from app.services.entry_baseline_exclusion_audit import (
    ANALYZER_VERSION as ENTRY_BASELINE_AUDIT_ANALYZER_VERSION,
)
from app.services.entry_counterfactual_research import (
    ANALYZER_VERSION as ENTRY_COUNTERFACTUAL_ANALYZER_VERSION,
    RULE_CANNOT_BE_RELIABLY_EVALUATED,
    RULE_TESTED_BENEFICIAL,
    RULE_TESTED_NOT_BENEFICIAL,
)
from app.services.fixed_entry_replay import (
    REPLAY_VERSION as FIXED_ENTRY_REPLAY_VERSION,
)
from app.services.loss_path_analyzer import (
    ANALYZER_VERSION as LOSS_PATH_ANALYZER_VERSION,
)


ANALYZER_VERSION = "learning-decision-layer-v1"
ANALYSIS_POLICY_VERSION = "deterministic-entry-exit-join-v1"
FEATURE_REGISTRY_VERSION = "entry-exit-evidence-v1"
MULTIPLE_COMPARISONS_METHOD = "not_applicable_decision_join_v1"

SUPPORTED_PROBLEM = "SUPPORTED_PROBLEM"
SUPPORTED_NO_PROBLEM = "SUPPORTED_NO_PROBLEM"
INSUFFICIENT = "INSUFFICIENT"

ENTRY_PROBLEM = "ENTRY_PROBLEM"
EXIT_PROBLEM = "EXIT_PROBLEM"
BOTH = "BOTH"
NO_CLEAR_FAILURE = "NO_CLEAR_FAILURE"
INSUFFICIENT_DATA = "INSUFFICIENT_DATA"

BRANCH_STATES = {
    SUPPORTED_PROBLEM,
    SUPPORTED_NO_PROBLEM,
    INSUFFICIENT,
}


def _fingerprint(value: Any) -> str:
    payload = json.dumps(
        value,
        sort_keys=True,
        separators=(",", ":"),
        default=str,
    )
    return sha256(payload.encode("utf-8")).hexdigest()


def _int(value: Any) -> int:
    try:
        return int(value or 0)
    except (TypeError, ValueError):
        return 0


def combine_evidence_states(
    *,
    entry_status: str,
    exit_status: str,
) -> str:
    if entry_status not in BRANCH_STATES:
        raise ValueError(
            f"Unsupported entry evidence state={entry_status}"
        )
    if exit_status not in BRANCH_STATES:
        raise ValueError(
            f"Unsupported exit evidence state={exit_status}"
        )

    if (
        entry_status == SUPPORTED_PROBLEM
        and exit_status == SUPPORTED_PROBLEM
    ):
        return BOTH
    if entry_status == SUPPORTED_PROBLEM:
        return ENTRY_PROBLEM
    if exit_status == SUPPORTED_PROBLEM:
        return EXIT_PROBLEM
    if (
        entry_status == SUPPORTED_NO_PROBLEM
        and exit_status == SUPPORTED_NO_PROBLEM
    ):
        return NO_CLEAR_FAILURE
    return INSUFFICIENT_DATA


def _normalize_entry_evidence(
    *,
    counterfactual_result: dict[str, Any],
    baseline_audit_result: dict[str, Any],
) -> dict[str, Any]:
    if (
        counterfactual_result.get("analyzer_version")
        != ENTRY_COUNTERFACTUAL_ANALYZER_VERSION
    ):
        raise ValueError(
            "Entry evidence must be Entry Counterfactual Research v1"
        )
    if (
        baseline_audit_result.get("analyzer_version")
        != ENTRY_BASELINE_AUDIT_ANALYZER_VERSION
    ):
        raise ValueError(
            "Entry coverage evidence must be Entry Baseline Exclusion Audit v1"
        )

    variants = [
        dict(row)
        for row in counterfactual_result.get("variants") or []
        if isinstance(row, dict)
    ]
    if not variants:
        return {
            "status": INSUFFICIENT,
            "reasons": ["missing_counterfactual_variants"],
            "problem_signal_present": False,
            "winner_sample_size": _int(
                counterfactual_result.get("winner_count")
            ),
            "loser_sample_size": _int(
                counterfactual_result.get("loser_count")
            ),
            "rule_status_counts": {},
            "beneficial_variant_ids": [],
            "baseline_excluded_winners": 0,
            "full_paper_winner_count": 0,
        }

    allowed_rule_statuses = {
        RULE_TESTED_BENEFICIAL,
        RULE_TESTED_NOT_BENEFICIAL,
        RULE_CANNOT_BE_RELIABLY_EVALUATED,
    }
    statuses = [
        str(row.get("rule_evidence_status") or "")
        for row in variants
    ]
    invalid = sorted(
        {status for status in statuses if status not in allowed_rule_statuses}
    )
    if invalid:
        raise ValueError(
            "Entry counterfactual contains unknown rule evidence states: "
            + ",".join(invalid)
        )

    status_counts = Counter(statuses)
    beneficial_ids = sorted(
        str(row.get("variant_id") or "")
        for row in variants
        if row.get("rule_evidence_status")
        == RULE_TESTED_BENEFICIAL
    )

    winner_sample = _int(
        counterfactual_result.get("winner_count")
    )
    loser_sample = _int(
        counterfactual_result.get("loser_count")
    )

    composition = (
        baseline_audit_result.get("outcome_composition")
        or {}
    )
    all_known = composition.get("all_known_outcomes") or {}
    excluded = (
        composition.get("excluded_all")
        or {}
    )
    full_winners = _int(all_known.get("winners"))
    excluded_winners = _int(excluded.get("winners"))

    reasons: list[str] = []
    if winner_sample <= 0:
        reasons.append("zero_winner_sample")
    if loser_sample <= 0:
        reasons.append("zero_loser_sample")
    if full_winners <= 0:
        reasons.append("zero_winner_sample_in_full_paper_universe")
    if excluded_winners > 0:
        reasons.append("excluded_winner_episodes_present")
    if status_counts.get(
        RULE_CANNOT_BE_RELIABLY_EVALUATED, 0
    ):
        reasons.append(
            "counterfactual_rules_not_reliably_evaluable"
        )

    if reasons:
        status = INSUFFICIENT
    elif beneficial_ids:
        status = SUPPORTED_PROBLEM
    elif (
        status_counts.get(RULE_TESTED_NOT_BENEFICIAL, 0)
        == len(variants)
    ):
        status = SUPPORTED_NO_PROBLEM
    else:
        status = INSUFFICIENT
        reasons.append("entry_rule_evidence_not_decisive")

    return {
        "status": status,
        "reasons": reasons,
        "problem_signal_present": bool(beneficial_ids),
        "winner_sample_size": winner_sample,
        "loser_sample_size": loser_sample,
        "rule_status_counts": dict(
            sorted(status_counts.items())
        ),
        "beneficial_variant_ids": beneficial_ids,
        "baseline_excluded_winners": excluded_winners,
        "full_paper_winner_count": full_winners,
        "baseline_exclusion_rate": (
            (baseline_audit_result.get("universe") or {}).get(
                "exclusion_rate"
            )
        ),
    }


def _normalize_exit_evidence(
    *,
    loss_path_result: dict[str, Any],
    replay_result: dict[str, Any],
) -> dict[str, Any]:
    if (
        loss_path_result.get("analyzer_version")
        != LOSS_PATH_ANALYZER_VERSION
    ):
        raise ValueError(
            "Exit diagnostic evidence must be Loss/Path Failure Analyzer v1"
        )
    if (
        replay_result.get("analyzer_version")
        != FIXED_ENTRY_REPLAY_VERSION
    ):
        raise ValueError(
            "Exit counterfactual evidence must be Fixed-Entry Counterfactual Replay v1"
        )

    failure_counts = (
        loss_path_result.get("primary_failure_counts")
        or {}
    )
    giveback_count = _int(
        failure_counts.get("PROFIT_GIVEBACK_LOSS")
    )
    replay_rows = [
        dict(row)
        for row in replay_result.get("variant_recovery_ranking") or []
        if isinstance(row, dict)
    ]
    recovery_signal_present = any(
        _int(row.get("trades_improved")) > 0
        and _int(row.get("trades_worsened")) == 0
        for row in replay_rows
    )

    ranking_scope = str(
        replay_result.get("ranking_scope") or ""
    )
    reasons: list[str] = []

    if _int(replay_result.get("trade_count")) <= 0:
        reasons.append("zero_replay_trade_sample")
    if giveback_count <= 0:
        reasons.append("zero_profit_giveback_loss_sample")

    if (
        ranking_scope
        == "loss_only_hypothesis_recovery_not_strategy_selection"
    ):
        reasons.append("loss_only_replay_selection_biased")
    else:
        reasons.append("strategy_level_exit_evidence_not_supported_by_v1")

    if (
        replay_result.get("next_stage")
        == "full_historical_walk_forward_required"
    ):
        reasons.append("full_historical_walk_forward_not_completed")

    # Fixed-Entry Replay v1 is explicitly loss-only recovery research.
    # It can surface an exit hypothesis but cannot establish strategy-level
    # EXIT_PROBLEM or SUPPORTED_NO_PROBLEM by itself.
    status = INSUFFICIENT

    return {
        "status": status,
        "reasons": reasons,
        "problem_signal_present": (
            giveback_count > 0 and recovery_signal_present
        ),
        "profit_giveback_loss_count": giveback_count,
        "replay_trade_count": _int(
            replay_result.get("trade_count")
        ),
        "replay_variant_count": _int(
            replay_result.get("variant_count")
        ),
        "ranking_scope": ranking_scope,
        "recovery_signal_present": recovery_signal_present,
        "strategy_level_evidence_available": False,
    }


def _validate_provenance(
    *,
    entry_counterfactual_run_id: str,
    entry_counterfactual_result: dict[str, Any],
    entry_baseline_audit_run_id: str,
    entry_baseline_audit_result: dict[str, Any],
    loss_path_run_id: str,
    loss_path_result: dict[str, Any],
    fixed_entry_replay_run_id: str,
    fixed_entry_replay_result: dict[str, Any],
) -> str:
    lineage_values = {
        str(result.get("lineage") or "")
        for result in (
            entry_counterfactual_result,
            entry_baseline_audit_result,
            loss_path_result,
            fixed_entry_replay_result,
        )
    }
    if len(lineage_values) != 1 or "" in lineage_values:
        raise ValueError(
            "Learning Decision Layer sources must share one lineage"
        )
    lineage = next(iter(lineage_values))

    audit_source = str(
        entry_baseline_audit_result.get(
            "source_entry_counterfactual_run_id"
        )
        or ""
    )
    if audit_source != entry_counterfactual_run_id:
        raise ValueError(
            "Entry baseline audit does not reference the supplied "
            "entry counterfactual run"
        )
    expected_entry_fingerprint = _fingerprint(
        entry_counterfactual_result
    )
    if (
        str(
            entry_baseline_audit_result.get(
                "source_result_fingerprint"
            )
            or ""
        )
        != expected_entry_fingerprint
    ):
        raise ValueError(
            "Entry baseline audit source fingerprint does not match "
            "the supplied entry counterfactual result"
        )

    replay_source = str(
        fixed_entry_replay_result.get("source_analysis_run_id")
        or ""
    )
    if replay_source != loss_path_run_id:
        raise ValueError(
            "Fixed-entry replay does not reference the supplied "
            "loss-path run"
        )
    expected_exit_fingerprint = _fingerprint(loss_path_result)
    if (
        str(
            fixed_entry_replay_result.get(
                "source_result_fingerprint"
            )
            or ""
        )
        != expected_exit_fingerprint
    ):
        raise ValueError(
            "Fixed-entry replay source fingerprint does not match "
            "the supplied loss-path result"
        )

    if not entry_baseline_audit_run_id:
        raise ValueError("Entry baseline audit run id is required")
    if not fixed_entry_replay_run_id:
        raise ValueError("Fixed-entry replay run id is required")

    return lineage


def run_learning_decision_layer(
    *,
    entry_counterfactual_run_id: str,
    entry_counterfactual_result: dict[str, Any],
    entry_baseline_audit_run_id: str,
    entry_baseline_audit_result: dict[str, Any],
    loss_path_run_id: str,
    loss_path_result: dict[str, Any],
    fixed_entry_replay_run_id: str,
    fixed_entry_replay_result: dict[str, Any],
) -> dict[str, Any]:
    lineage = _validate_provenance(
        entry_counterfactual_run_id=entry_counterfactual_run_id,
        entry_counterfactual_result=entry_counterfactual_result,
        entry_baseline_audit_run_id=entry_baseline_audit_run_id,
        entry_baseline_audit_result=entry_baseline_audit_result,
        loss_path_run_id=loss_path_run_id,
        loss_path_result=loss_path_result,
        fixed_entry_replay_run_id=fixed_entry_replay_run_id,
        fixed_entry_replay_result=fixed_entry_replay_result,
    )

    entry = _normalize_entry_evidence(
        counterfactual_result=entry_counterfactual_result,
        baseline_audit_result=entry_baseline_audit_result,
    )
    exit_evidence = _normalize_exit_evidence(
        loss_path_result=loss_path_result,
        replay_result=fixed_entry_replay_result,
    )
    decision = combine_evidence_states(
        entry_status=entry["status"],
        exit_status=exit_evidence["status"],
    )

    unresolved_dimensions = [
        name
        for name, evidence in (
            ("entry", entry),
            ("exit", exit_evidence),
        )
        if evidence["status"] == INSUFFICIENT
    ]

    audit_composition = (
        entry_baseline_audit_result.get("outcome_composition")
        or {}
    )
    all_known = audit_composition.get("all_known_outcomes") or {}

    source_fingerprints = {
        "entry_counterfactual": _fingerprint(
            entry_counterfactual_result
        ),
        "entry_baseline_audit": _fingerprint(
            entry_baseline_audit_result
        ),
        "loss_path": _fingerprint(loss_path_result),
        "fixed_entry_replay": _fingerprint(
            fixed_entry_replay_result
        ),
    }

    return {
        "analyzer_version": ANALYZER_VERSION,
        "analysis_policy_version": ANALYSIS_POLICY_VERSION,
        "feature_registry_version": FEATURE_REGISTRY_VERSION,
        "strategy_version": lineage,
        "data_source": "paper",
        "lineage": lineage,
        "symbol": None,
        "observation_start": (
            entry_baseline_audit_result.get("observation_start")
        ),
        "observation_end": (
            entry_baseline_audit_result.get("observation_end")
        ),
        "sample_size": _int(all_known.get("total")),
        "winner_count": _int(all_known.get("winners")),
        "loser_count": _int(all_known.get("losers")),
        "flat_count": _int(all_known.get("flats")),
        "features_tested": 2,
        "comparisons_performed": 1,
        "multiple_comparisons_method": (
            MULTIPLE_COMPARISONS_METHOD
        ),
        "evidence_quality": (
            "insufficient"
            if decision == INSUFFICIENT_DATA
            else "weak"
        ),
        "source_runs": {
            "entry_counterfactual_run_id": (
                entry_counterfactual_run_id
            ),
            "entry_baseline_audit_run_id": (
                entry_baseline_audit_run_id
            ),
            "loss_path_run_id": loss_path_run_id,
            "fixed_entry_replay_run_id": (
                fixed_entry_replay_run_id
            ),
        },
        "source_fingerprints": source_fingerprints,
        "entry_evidence": entry,
        "exit_evidence": exit_evidence,
        "learning_decision_status": decision,
        "unresolved_dimensions": unresolved_dimensions,
        "decision_matrix": {
            "version": "entry-exit-3x3-v1",
            "branch_states": [
                SUPPORTED_PROBLEM,
                SUPPORTED_NO_PROBLEM,
                INSUFFICIENT,
            ],
            "final_states": [
                ENTRY_PROBLEM,
                EXIT_PROBLEM,
                BOTH,
                NO_CLEAR_FAILURE,
                INSUFFICIENT_DATA,
            ],
        },
        "authority": {
            "execution_authority": False,
            "paper_mutation_allowed": False,
            "risk_guard_mutation_allowed": False,
            "candidate_creation_allowed": False,
            "production_threshold_selection_allowed": False,
            "automatic_experiment_start_allowed": False,
            "historical_walk_forward_start_allowed": False,
            "promotion_allowed": False,
            "live_execution_allowed": False,
        },
        "next_stage": "stop_and_review_learning_loop",
        "warnings": [
            "Learning Decision Layer v1 only joins frozen evidence; it does not generate new market evidence.",
            "An insufficient branch cannot be converted into NO_CLEAR_FAILURE.",
            "Fixed-Entry Counterfactual Replay v1 is loss-only and selection-biased by design; it is an exit hypothesis signal, not strategy-level EXIT_PROBLEM evidence.",
            "ENTRY_PROBLEM or EXIT_PROBLEM identifies a supported diagnostic dimension only; it grants no production threshold or execution authority.",
            "No candidate, PAPER mutation, Risk Guard change, historical walk-forward, promotion or LIVE action is started automatically.",
        ],
        "feature_findings": [],
    }
