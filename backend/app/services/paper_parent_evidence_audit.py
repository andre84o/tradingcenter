"""Read-only census of historical PAPER parent provenance.

This is an operator audit, not a strategy-parent repair or an alternative
research admission gate. Unattributable episodes remain in the total ledger.
The independent, prospective parent-epoch gate owns future research admission.
"""
from __future__ import annotations

from datetime import datetime
from hashlib import sha256
import json
from typing import Any

from app.services.paper_entry_parent_provenance import (
    PROVENANCE_VERSION,
    hydrate_missing_entry_genomes,
)
from app.services.paper_parent_cohort_recovery import (
    plan_paper_parent_cohort_recovery,
)


AUDIT_VERSION = "paper-parent-evidence-census-v1"


def _when(value: Any) -> datetime | None:
    if isinstance(value, datetime):
        return value if value.tzinfo is not None else None
    if isinstance(value, str):
        try:
            date = datetime.fromisoformat(value)
            return date if date.tzinfo is not None else None
        except ValueError:
            return None
    return None


async def audit_paper_parent_evidence(
    *, repository: Any, lineage: str, symbol: str,
) -> dict[str, Any]:
    """Inventory all outcomes without filtering on PnL or research eligibility.

    The epoch is *read*, never created or advanced. A recorded genome is not
    labelled decision-verified unless the original entry decisions prove it.
    """
    observations = await repository.get_paper_observations(
        lineage=lineage, symbol=symbol,
    )
    hydrated, recovery = await hydrate_missing_entry_genomes(
        repository=repository, observations=observations,
    )
    plan = plan_paper_parent_cohort_recovery(
        lineage=lineage,
        observations=hydrated,
        allow_fully_verified_rehydration=recovery["verified"] > 0,
    )

    if not hasattr(repository, "get_latest_paper_parent_epoch"):
        epoch = None
        epoch_status = "repository_unavailable"
    else:
        epoch = await repository.get_latest_paper_parent_epoch(
            lineage=lineage, symbol=symbol,
        )
        epoch_status = "registered" if epoch is not None else "not_registered"
    if epoch is not None and _when(epoch) is None:
        raise ValueError("Prospective parent epoch must be timezone-aware")

    if epoch is not None:
        if not hasattr(repository, "get_paper_parent_epoch_coverage"):
            coverage = None
            epoch_status = "coverage_repository_unavailable"
        else:
            coverage = await repository.get_paper_parent_epoch_coverage(
                lineage=lineage, symbol=symbol, started_at=epoch,
            )
    else:
        coverage = None

    blockers = {
        item["outcome_id"]: item["reason"]
        for item in recovery["unattributable_outcomes"]
    }
    rows = []
    for row in observations:
        outcome_id = str(row["id"])
        opened = _when(row.get("opened_at"))
        if epoch is None:
            epoch_scope = "no_registered_epoch"
        elif opened is None:
            epoch_scope = "unknown_open_time"
        elif opened < epoch:
            epoch_scope = "before_epoch"
        else:
            epoch_scope = "prospective"

        if outcome_id in blockers:
            evidence_status = "unattributable"
        elif row.get("entry_genome"):
            evidence_status = "recorded_outcome_genome"
        else:
            evidence_status = "verified_original_decision_readthrough"

        rows.append({
            "outcome_id": outcome_id,
            "agent_id": str(row.get("agent_id") or ""),
            "opened_at": opened.isoformat() if opened else None,
            "entry_decision_ids": sorted(
                str(v) for v in (row.get("entry_decision_ids") or [])
            ),
            "epoch_scope": epoch_scope,
            "evidence_status": evidence_status,
            "unattributable_reason": blockers.get(outcome_id),
            "entry_fingerprint_present": bool(row.get("entry_genome_fingerprint")),
            "entry_version_present": bool(row.get("entry_strategy_version_id")),
        })
    rows.sort(key=lambda item: (item["outcome_id"], item["agent_id"]))
    if len(rows) != len({row["outcome_id"] for row in rows}):
        raise ValueError("Duplicate PAPER outcome ids in provenance audit")

    count_by_status = {
        status: sum(row["evidence_status"] == status for row in rows)
        for status in (
            "recorded_outcome_genome",
            "verified_original_decision_readthrough",
            "unattributable",
        )
    }
    if (
        len(rows) != len(observations)
        or sum(count_by_status.values()) != len(observations)
        or count_by_status["unattributable"] != sum(recovery["blocked_reasons"].values())
    ):
        raise ValueError("Provenance audit lost historical outcomes")

    digest_source = {
        "version": AUDIT_VERSION,
        "lineage": lineage,
        "symbol": symbol,
        "epoch": epoch.isoformat() if epoch else None,
        "rows": rows,
    }
    digest = sha256(json.dumps(
        digest_source, sort_keys=True, separators=(",", ":"),
    ).encode("utf-8")).hexdigest()
    return {
        "version": AUDIT_VERSION,
        "lineage": lineage,
        "symbol": symbol,
        "total_outcomes": len(rows),
        "evidence_counts": count_by_status,
        "source_recovery_version": PROVENANCE_VERSION,
        "source_blockers": dict(sorted(recovery["blocked_reasons"].items())),
        "parent_cohort_status": plan["status"],
        "parent_cohort_reason": plan["reason"],
        "parent_cohorts": plan["cohorts"],
        "prospective_epoch": {
            "status": epoch_status,
            "started_at": epoch.isoformat() if epoch else None,
            "counts": {
                scope: sum(row["epoch_scope"] == scope for row in rows)
                for scope in (
                    "before_epoch", "prospective",
                    "unknown_open_time", "no_registered_epoch",
                )
            },
            "coverage": coverage,
            "research_eligibility": "requires_existing_prospective_parent_gate",
        },
        "ledger_fingerprint": digest,
        "outcomes": rows,
        "selection_by_pnl": False,
        "historical_parent_imputation": False,
        "database_mutation": False,
        "paper_execution_authority": False,
        "live_execution_authority": False,
    }


__all__ = ["AUDIT_VERSION", "audit_paper_parent_evidence"]
