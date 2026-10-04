from __future__ import annotations

from collections import Counter, defaultdict
from typing import Any, Iterable

from app.services.entry_counterfactual_research import (
    _baseline_semantics,
    _d,
    _fingerprint,
    _metric,
    _rate,
    _time,
)
from app.services.strategy_baseline import get_strategy_baseline


ANALYZER_VERSION = "entry-baseline-exclusion-audit-v1"
ANALYSIS_POLICY_VERSION = "baseline-selection-audit-v1"
FEATURE_REGISTRY_VERSION = "baseline-comparability-audit-v1"
MULTIPLE_COMPARISONS_METHOD = "not_applicable_diagnostic_v1"


def _verification_reason(
    observation: dict[str, Any],
    semantics: dict[str, Any],
) -> str:
    status = str(semantics["status"])
    if status == "BASELINE_MATCH":
        return "baseline_match"
    if status == "BASELINE_MISMATCH":
        return "baseline_field_mismatch"

    genome = observation.get("entry_genome")
    if not isinstance(genome, dict) or not genome:
        return "missing_entry_genome"
    if semantics.get("missing_fields"):
        return "missing_baseline_fields"
    return "baseline_unverifiable"


def _primary_regime(observation: dict[str, Any]) -> tuple[str, str]:
    recorded = observation.get("entry_market_regime")
    if isinstance(recorded, dict):
        value = str(recorded.get("primary_regime") or "").strip()
        if value:
            return value, "entry_market_regime"
    return "unknown", "missing"


def _outcome_counts(
    rows: Iterable[dict[str, Any]],
) -> dict[str, int]:
    counter = Counter(
        str(row.get("actual_outcome") or "")
        for row in rows
    )
    return {
        "winners": int(counter.get("win", 0)),
        "losers": int(counter.get("loss", 0)),
        "flats": int(counter.get("flat", 0)),
        "total": sum(
            int(counter.get(value, 0))
            for value in ("win", "loss", "flat")
        ),
    }


def _exclusion_breakdown(
    rows: list[dict[str, Any]],
    key: str,
) -> dict[str, dict[str, Any]]:
    grouped: dict[str, list[dict[str, Any]]] = defaultdict(list)
    for row in rows:
        grouped[str(row.get(key) or "unknown")].append(row)

    output: dict[str, dict[str, Any]] = {}
    for label in sorted(grouped):
        group = grouped[label]
        included = [
            row
            for row in group
            if row["baseline_verification_status"]
            == "BASELINE_MATCH"
        ]
        unverifiable = [
            row
            for row in group
            if row["baseline_verification_status"]
            == "BASELINE_UNVERIFIABLE"
        ]
        mismatch = [
            row
            for row in group
            if row["baseline_verification_status"]
            == "BASELINE_MISMATCH"
        ]
        excluded = unverifiable + mismatch
        output[label] = {
            "known_outcome_episodes": len(group),
            "included_baseline_match": len(included),
            "excluded_total": len(excluded),
            "excluded_baseline_unverifiable": len(unverifiable),
            "excluded_baseline_mismatch": len(mismatch),
            "exclusion_rate": _rate(
                len(excluded),
                len(group),
            ),
            "baseline_unverifiable_rate": _rate(
                len(unverifiable),
                len(group),
            ),
            "included_outcomes": _outcome_counts(included),
            "excluded_outcomes": _outcome_counts(excluded),
        }
    return output


def run_entry_baseline_exclusion_audit(
    *,
    observations: Iterable[dict[str, Any]],
    lineage: str,
    source_entry_counterfactual_run_id: str,
    source_result_fingerprint: str,
) -> dict[str, Any]:
    baseline = get_strategy_baseline(lineage)
    if baseline is None:
        raise ValueError(
            f"No registered strategy baseline for lineage={lineage}"
        )
    if baseline.source != "seed":
        raise ValueError(
            "Entry Baseline Exclusion Audit v1 requires a PAPER seed lineage"
        )
    if baseline.lineage != "momentum-day":
        raise ValueError(
            "Entry Baseline Exclusion Audit v1 is frozen to momentum-day"
        )

    rows = [
        dict(row)
        for row in observations
        if str(row.get("lineage") or "") == lineage
    ]

    known_outcomes: list[dict[str, Any]] = []
    excluded_missing_outcome = 0
    for row in rows:
        outcome = str(row.get("outcome") or "").lower()
        net_return = _d(row.get("net_return_pct"))
        if outcome not in {"win", "loss", "flat"} or net_return is None:
            excluded_missing_outcome += 1
            continue
        known_outcomes.append(row)

    expected_fingerprint = _fingerprint(baseline.genome)
    audit_rows: list[dict[str, Any]] = []

    for row in known_outcomes:
        semantics = _baseline_semantics(
            observation=row,
            baseline_genome=baseline.genome,
        )
        entry_at_raw = (
            row.get("entry_decision_at")
            or row.get("opened_at")
        )
        if entry_at_raw is None:
            raise ValueError(
                "Known-outcome PAPER episode is missing entry time"
            )
        entry_at = _time(entry_at_raw)
        opened_at = (
            _time(row["opened_at"])
            if row.get("opened_at") is not None
            else entry_at
        )
        closed_at = (
            _time(row["closed_at"])
            if row.get("closed_at") is not None
            else None
        )
        regime, regime_provenance = _primary_regime(row)

        genome = row.get("entry_genome")
        observed_genome = (
            genome
            if isinstance(genome, dict) and genome
            else None
        )
        audit_rows.append(
            {
                "trade_learning_outcome_id": str(
                    row.get("id") or ""
                ),
                "closing_trade_id": str(
                    row.get("closing_trade_id") or ""
                ),
                "symbol": str(row.get("symbol") or ""),
                "entry_timestamp": entry_at.isoformat(),
                "opened_at": opened_at.isoformat(),
                "exit_timestamp": (
                    closed_at.isoformat()
                    if closed_at is not None
                    else None
                ),
                "calendar_period": entry_at.strftime("%Y-%m"),
                "primary_regime": regime,
                "regime_provenance": regime_provenance,
                "actual_outcome": str(
                    row.get("outcome") or ""
                ).lower(),
                "actual_net_return_pct": _metric(
                    _d(row.get("net_return_pct"))
                ),
                "baseline_verification_status": semantics[
                    "status"
                ],
                "baseline_verification_reason": (
                    _verification_reason(row, semantics)
                ),
                "missing_fields": semantics["missing_fields"],
                "mismatched_fields": semantics[
                    "mismatched_fields"
                ],
                "observed_entry_genome_present": (
                    observed_genome is not None
                ),
                "observed_entry_genome_fingerprint": (
                    _fingerprint(observed_genome)
                    if observed_genome is not None
                    else None
                ),
            }
        )

    included = [
        row
        for row in audit_rows
        if row["baseline_verification_status"]
        == "BASELINE_MATCH"
    ]
    excluded_unverifiable = [
        row
        for row in audit_rows
        if row["baseline_verification_status"]
        == "BASELINE_UNVERIFIABLE"
    ]
    excluded_mismatch = [
        row
        for row in audit_rows
        if row["baseline_verification_status"]
        == "BASELINE_MISMATCH"
    ]
    excluded = excluded_unverifiable + excluded_mismatch

    reason_counts = Counter(
        str(row["baseline_verification_reason"])
        for row in audit_rows
    )
    outcome_counts = _outcome_counts(audit_rows)
    observation_times = [
        row["entry_timestamp"]
        for row in audit_rows
    ]

    return {
        "analyzer_version": ANALYZER_VERSION,
        "analysis_policy_version": ANALYSIS_POLICY_VERSION,
        "feature_registry_version": FEATURE_REGISTRY_VERSION,
        "strategy_version": baseline.lineage,
        "data_source": "paper",
        "lineage": lineage,
        "symbol": None,
        "observation_start": (
            min(observation_times) if observation_times else None
        ),
        "observation_end": (
            max(observation_times) if observation_times else None
        ),
        "sample_size": len(audit_rows),
        "winner_count": outcome_counts["winners"],
        "loser_count": outcome_counts["losers"],
        "flat_count": outcome_counts["flats"],
        "features_tested": 0,
        "comparisons_performed": 0,
        "multiple_comparisons_method": (
            MULTIPLE_COMPARISONS_METHOD
        ),
        "evidence_quality": "insufficient",
        "source_entry_counterfactual_run_id": (
            source_entry_counterfactual_run_id
        ),
        "source_result_fingerprint": source_result_fingerprint,
        "baseline": {
            "lineage": baseline.lineage,
            "source": baseline.source,
            "strategy_type": baseline.strategy_type,
            "expected_genome_fingerprint": expected_fingerprint,
            "comparison": "all_registered_baseline_genome_fields",
            "identifier_expected": None,
            "identifier_found": None,
            "identifier_note": (
                "No persisted baseline-version identifier is "
                "invented by this audit."
            ),
        },
        "universe": {
            "completed_lineage_episodes": len(rows),
            "known_outcome_episodes": len(audit_rows),
            "excluded_missing_outcome": excluded_missing_outcome,
            "included_baseline_match": len(included),
            "excluded_total": len(excluded),
            "excluded_baseline_unverifiable": len(
                excluded_unverifiable
            ),
            "excluded_baseline_mismatch": len(excluded_mismatch),
            "exclusion_rate": _rate(
                len(excluded),
                len(audit_rows),
            ),
            "baseline_unverifiable_rate": _rate(
                len(excluded_unverifiable),
                len(audit_rows),
            ),
        },
        "outcome_composition": {
            "all_known_outcomes": _outcome_counts(audit_rows),
            "included_baseline_match": _outcome_counts(included),
            "excluded_all": _outcome_counts(excluded),
            "excluded_baseline_unverifiable": _outcome_counts(
                excluded_unverifiable
            ),
            "excluded_baseline_mismatch": _outcome_counts(
                excluded_mismatch
            ),
        },
        "exclusion_reason_counts": dict(
            sorted(reason_counts.items())
        ),
        "exclusion_rate_by_symbol": _exclusion_breakdown(
            audit_rows,
            "symbol",
        ),
        "exclusion_rate_by_calendar_period": _exclusion_breakdown(
            audit_rows,
            "calendar_period",
        ),
        "exclusion_rate_by_regime": _exclusion_breakdown(
            audit_rows,
            "primary_regime",
        ),
        "episodes": audit_rows,
        "authority": {
            "execution_authority": False,
            "paper_mutation_allowed": False,
            "candidate_creation_allowed": False,
            "production_threshold_selection_allowed": False,
            "automatic_experiment_start_allowed": False,
            "promotion_allowed": False,
            "live_execution_allowed": False,
        },
        "next_stage": "review_entry_baseline_exclusion_audit",
        "warnings": [
            "This audit diagnoses baseline-selection coverage only; it does not change Entry Counterfactual Research v1 eligibility.",
            "BASELINE_UNVERIFIABLE and BASELINE_MISMATCH episodes remain excluded from counterfactual rule evaluation.",
            "Outcome composition and exclusion rates are descriptive diagnostics, not proof of statistical independence or selection bias.",
            "Recorded entry_market_regime is used when available; missing regime remains unknown rather than reconstructed.",
            "No baseline-version identifier is synthesized when the persisted PAPER episode does not contain one.",
            "No candidate, PAPER mutation, Risk Guard change, historical walk-forward, promotion or LIVE action is started automatically.",
        ],
    }
