"""Deterministic, provenance-only recovery plan for mixed PAPER parents.

Never select observations by PnL, winner/loser outcome, entry score or future
performance. Multiple eligible cohorts, missing identities, or unsupported
mutations fail closed. This is research-only and does not touch agent genomes.
"""
from __future__ import annotations

from collections import defaultdict
from typing import Any

from app.services.autonomous_strategy_evolution import (
    LOSS_ONLY_MIN_TRADES,
    resolve_paper_evidence_parent,
)
from app.services.knowledge_bank import canonical_fingerprint
from app.services.legacy_genome import classify_parent_relation
from app.services.strategy_baseline import get_strategy_baseline


RECOVERY_VERSION = "paper-parent-cohort-recovery-v1"
MIN_COHORT_SAMPLES = LOSS_ONLY_MIN_TRADES


def plan_paper_parent_cohort_recovery(
    *,
    lineage: str,
    observations: list[dict[str, Any]],
    min_cohort_samples: int = MIN_COHORT_SAMPLES,
    allow_fully_verified_rehydration: bool = False,
) -> dict[str, Any]:
    """Find a unique, sufficiently sized faithful parent cohort, if any.

    Every input row is inventoried. Cohorts are partitioned solely by their
    immutable entry genome. Filtering on PnL or evidence availability is
    expressly forbidden. The full cohort receives a NEW Learning analysis.
    """
    baseline = get_strategy_baseline(lineage)
    if baseline is None or min_cohort_samples < 1:
        return {
            "version": RECOVERY_VERSION,
            "status": "blocked",
            "reason": "seed_parent_unavailable",
            "cohorts": [],
            "missing_genomes": 0,
            "selected_observations": [],
        }

    grouped: dict[str, list[dict[str, Any]]] = defaultdict(list)
    missing = 0
    for row in observations:
        genome = row.get("entry_genome")
        if not isinstance(genome, dict) or not genome:
            missing += 1
            continue
        grouped[canonical_fingerprint(genome)].append(row)

    details: list[dict[str, Any]] = []
    eligible: list[tuple[str, list[dict[str, Any]]]] = []
    for fingerprint, cohort in sorted(grouped.items()):
        relation = classify_parent_relation(
            agent_genome=cohort[0]["entry_genome"],
            parent_genome=baseline.genome,
        )
        resolved, consistency, legacy = resolve_paper_evidence_parent(
            lineage=lineage, seed=baseline, observations=cohort,
        )
        faithful = resolved is not None and consistency.get("consistent") is True
        status = (
            "faithful_enough_samples"
            if faithful and len(cohort) >= min_cohort_samples
            else "insufficient_samples"
            if faithful
            else "nonreconstructable_parent"
        )
        details.append({
            "genome_fingerprint": fingerprint,
            "count": len(cohort),
            "relation": relation["relation"],
            "parent_kind": resolved.source if resolved is not None else None,
            "status": status,
            "differing_keys": relation.get("differing_keys") or [],
        })
        if faithful and len(cohort) >= min_cohort_samples:
            eligible.append((fingerprint, cohort))

    # A gap in the provenance ledger cannot be silently discarded.
    if missing:
        reason = "missing_trade_parent_provenance"
    elif not eligible:
        reason = "no_faithful_cohort_with_required_samples"
    elif len(eligible) != 1:
        reason = "multiple_faithful_cohorts_require_separate_validation"
    elif len(eligible[0][1]) == len(observations) and not allow_fully_verified_rehydration:
        # The entire sample is one cohort. Only explicit successful repair of
        # original entry-decision provenance justifies reanalyzing it.
        reason = "no_parent_separation_needed"
    else:
        reason = None

    return {
        "version": RECOVERY_VERSION,
        "status": "recoverable" if reason is None else "blocked",
        "reason": reason,
        "minimum_samples": min_cohort_samples,
        "input_observations": len(observations),
        "missing_genomes": missing,
        "cohorts": details,
        "selected_fingerprint": eligible[0][0] if reason is None else None,
        "selected_observations": eligible[0][1] if reason is None else [],
        "authority": "historical_research_only",
        "genome_mutation": False,
    }


__all__ = [
    "RECOVERY_VERSION",
    "MIN_COHORT_SAMPLES",
    "plan_paper_parent_cohort_recovery",
]
