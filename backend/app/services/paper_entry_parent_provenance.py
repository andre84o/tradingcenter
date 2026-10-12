"""Read-only recovery of missing PAPER entry-genome provenance.

Use only the original persisted entry decisions, not the current agent state
or mutable strategy seed. Never infer a genome from price, outcomes, later
decisions, or a majority vote. Missing and conflicting evidence fails closed.
"""
from __future__ import annotations

from copy import deepcopy
from datetime import datetime
from typing import Any

from app.services.knowledge_bank import canonical_fingerprint


PROVENANCE_VERSION = "paper-entry-decision-genome-recovery-v1"


def _as_datetime(value: Any) -> datetime | None:
    if isinstance(value, datetime):
        return value
    if not value:
        return None
    try:
        return datetime.fromisoformat(str(value))
    except (TypeError, ValueError):
        return None


def recover_entry_genome_from_decisions(
    *,
    observation: dict[str, Any],
    decision_rows: list[dict[str, Any]],
) -> dict[str, Any]:
    """Verify exact original entry-decision provenance for one PAPER episode."""
    def blocked(reason: str) -> dict[str, Any]:
        return {"status": "blocked", "reason": reason, "version": PROVENANCE_VERSION}

    if observation.get("entry_genome"):
        return blocked("original_entry_genome_already_present")
    ids = [str(value) for value in (observation.get("entry_decision_ids") or [])]
    if not ids or len(ids) != len(set(ids)):
        return blocked("missing_or_duplicate_entry_decision_links")
    by_id: dict[str, dict[str, Any]] = {}
    for row in decision_rows:
        key = str(row.get("expected_decision_id") or "")
        if not key or key in by_id:
            return blocked("duplicate_decision_provenance")
        by_id[key] = row
    if set(by_id) != set(ids):
        return blocked("incomplete_entry_decision_provenance")

    closed = _as_datetime(observation.get("closed_at"))
    if closed is None:
        return blocked("missing_outcome_close_time")

    fingerprint: str | None = None
    genome: dict[str, Any] | None = None
    version_id: str | None = None
    for decision_id in ids:
        row = by_id[decision_id]
        if str(row.get("decision_id") or "") != decision_id:
            return blocked("entry_decision_missing")
        if str(row.get("decision_agent_id") or "") != str(observation.get("agent_id") or ""):
            return blocked("entry_decision_agent_mismatch")
        if str(row.get("decision_symbol") or "") != str(observation.get("symbol") or ""):
            return blocked("entry_decision_symbol_mismatch")
        if str(row.get("decision_action") or "").lower() != "buy":
            return blocked("entry_decision_action_mismatch")
        created = _as_datetime(row.get("decision_at"))
        if created is None or created.tzinfo is None or closed.tzinfo is None:
            return blocked("entry_decision_timestamp_missing")
        if created > closed:
            return blocked("entry_decision_after_trade_closed")
        snapshot = row.get("decision_strategy_snapshot")
        original = snapshot.get("agent_genome") if isinstance(snapshot, dict) else None
        if not isinstance(original, dict) or not original:
            return blocked("original_entry_decision_genome_missing")
        if original.get("lineage") and str(original["lineage"]) != str(observation.get("lineage")):
            return blocked("entry_decision_lineage_mismatch")
        candidate_fp = canonical_fingerprint(original)
        recorded_fp = row.get("decision_genome_fingerprint")
        if recorded_fp and str(recorded_fp) != candidate_fp:
            return blocked("decision_genome_fingerprint_conflict")
        recorded_version = row.get("decision_strategy_version_id")
        if version_id is not None and recorded_version is not None and str(recorded_version) != version_id:
            return blocked("entry_decision_strategy_version_conflict")
        if recorded_version is not None:
            version_id = str(recorded_version)
        if fingerprint is not None and fingerprint != candidate_fp:
            return blocked("mixed_genomes_in_entry_decisions")
        fingerprint = candidate_fp
        genome = original

    if fingerprint is None or genome is None:
        return blocked("no_verifiable_original_entry_genome")
    outcome_fp = observation.get("entry_genome_fingerprint")
    if outcome_fp and str(outcome_fp) != fingerprint:
        return blocked("outcome_genome_fingerprint_conflict")
    snapshot = observation.get("entry_strategy_snapshot")
    snapshot_genome = snapshot.get("agent_genome") if isinstance(snapshot, dict) else None
    if snapshot_genome and canonical_fingerprint(snapshot_genome) != fingerprint:
        return blocked("outcome_strategy_snapshot_conflict")
    return {
        "status": "verified",
        "version": PROVENANCE_VERSION,
        "genome": deepcopy(genome),
        "fingerprint": fingerprint,
        "evidence_decision_ids": ids,
        "source": "persisted_original_entry_decision_strategy_snapshot",
        "database_mutation": False,
    }


async def hydrate_missing_entry_genomes(
    *,
    repository: Any,
    observations: list[dict[str, Any]],
) -> tuple[list[dict[str, Any]], dict[str, Any]]:
    """Research-only copy of observations with verified original genomes."""
    missing = [row for row in observations if not row.get("entry_genome")]
    report: dict[str, Any] = {
        "version": PROVENANCE_VERSION,
        "requested": len(missing),
        "verified": 0,
        "blocked_reasons": {},
        "unattributable_outcomes": [],
        "database_mutation": False,
    }
    if not missing:
        return list(observations), report

    if not hasattr(repository, "get_paper_entry_decision_provenance"):
        report["blocked_reasons"]["provenance_repository_unavailable"] = len(missing)
        report["unattributable_outcomes"] = [
            {
                "outcome_id": str(row["id"]),
                "entry_decision_ids": sorted(str(v) for v in (row.get("entry_decision_ids") or [])),
                "reason": "provenance_repository_unavailable",
            }
            for row in missing
        ]
        report["unattributable_outcomes"].sort(key=lambda item: item["outcome_id"])
        return list(observations), report

    by_episode = await repository.get_paper_entry_decision_provenance(
        outcome_ids=[row["id"] for row in missing]
    )
    rebuilt = []
    for row in observations:
        if row.get("entry_genome"):
            rebuilt.append(row)
            continue
        verdict = recover_entry_genome_from_decisions(
            observation=row,
            decision_rows=by_episode.get(str(row["id"]), []),
        )
        if verdict["status"] == "verified":
            copy = dict(row)
            copy["entry_genome"] = verdict["genome"]
            # Carry a read-through provenance report, never update source data.
            copy["entry_genome_recovery"] = {
                k: v for k, v in verdict.items() if k != "genome"
            }
            rebuilt.append(copy)
            report["verified"] += 1
        else:
            rebuilt.append(row)
            reasons = report["blocked_reasons"]
            reasons[verdict["reason"]] = reasons.get(verdict["reason"], 0) + 1
            report["unattributable_outcomes"].append({
                "outcome_id": str(row["id"]),
                "entry_decision_ids": sorted(str(v) for v in (row.get("entry_decision_ids") or [])),
                "reason": verdict["reason"],
            })
    report["unattributable_outcomes"].sort(key=lambda item: item["outcome_id"])
    return rebuilt, report


__all__ = [
    "PROVENANCE_VERSION",
    "recover_entry_genome_from_decisions",
    "hydrate_missing_entry_genomes",
]
