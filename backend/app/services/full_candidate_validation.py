"""Research Hub → full candidate validation → Challenger (2026-10-24).

Operator decisions of 2026-10-24: a strategy whose newest Research Hub
generation passed on BTC/USD **and** ETH/USD may get one full candidate
validation, the unchanged challenger gate over the whole validation period
(``RESEARCH_VALIDATION_START_DATE``..``END_DATE``, 2019–2026) on both
symbols. That period includes the holdout years, which the Research Hub
chain has already looked at (decision A), so the validation is labelled
"holdout already seen, not independent" and never counts as independent
evidence; PAPER Shadow is. A later generation (an approved AI change) may
take the same path. Only ``CHALLENGER_APPROVER_EMAILS`` may request it or
promote the result (``operator_manual_challenger``).

The API only appends a queue entry (``KIND``); the Test-Robot runs it like
a plain runner ``validate`` (no run summary file), so it is the one run
that writes the candidate's status. No gate is lowered: the full run is the
same challenger gate, and promotion stays ``manual_promotion_refusals``.
"""
from __future__ import annotations

import re
from typing import Any

KIND = "candidate_validation"
VERSION = "full-candidate-validation-v1"
REQUIRED_SYMBOLS = ("BTC/USD", "ETH/USD")
# The Test-Robot passes the entry's context to the runner, which stores it
# in the candidate's validation_summary (frozen into the Strategy Version at
# promotion).
VALIDATION_CONTEXT_ENV = "RESEARCH_VALIDATION_CONTEXT"
ACTIVE_STATUSES = ("pending", "running")
# A full validation that gave a verdict. Running the same tested version
# again gives the same verdict (2026-10-29: the autopilot re-queued a
# rejected DOGE 1d validation every few hours).
VERDICT_STATUSES = ("completed", "rejected")
HOLDOUT_NOTE = (
    "The validation period includes the holdout years the Research Hub chain "
    "already looked at; they are historical evidence, not an independent test."
)


def candidate_batches(
    summaries: list[dict[str, Any]], candidate_id: str
) -> list[dict[str, Any]]:
    """The candidate's validation batches of its newest generation."""
    mine = [s for s in summaries if str(s.get("candidate_id") or "") == str(candidate_id)]
    if not mine:
        return []
    newest = max(int(s.get("generation") or 0) for s in mine)
    return [s for s in mine if int(s.get("generation") or 0) == newest]


def active_full_validation(
    entries: list[dict[str, Any]], candidate_id: str
) -> dict[str, Any] | None:
    return next(
        (
            e for e in entries
            if e.get("kind") == KIND
            and str(e.get("candidate_id")) == str(candidate_id)
            and e.get("status") in ACTIVE_STATUSES
        ),
        None,
    )


def finished_full_validation(
    entries: list[dict[str, Any]], candidate_id: str, batches: list[dict[str, Any]]
) -> dict[str, Any] | None:
    """A full validation of exactly these batches (the tested version) that
    already gave a verdict; a later generation has other batches."""
    batch_ids = sorted(str(b.get("batch_id")) for b in batches)
    return next(
        (
            e for e in entries
            if e.get("kind") == KIND
            and str(e.get("candidate_id")) == str(candidate_id)
            and e.get("status") in VERDICT_STATUSES
            and sorted(str(i) for i in e.get("source_batch_ids") or []) == batch_ids
        ),
        None,
    )


def paper_compatibility_of(candidate: dict[str, Any]) -> tuple[bool, list[str]]:
    """``paper_runtime_compatibility`` of the candidate's genome, as the
    API computes it for the refusals (a strategy PAPER cannot run could
    never be promoted)."""
    from app.services.paper_activation import paper_runtime_compatibility

    genome = candidate.get("genome") if isinstance(candidate.get("genome"), dict) else {}
    if not genome:
        return False, ["no_genome_snapshot"]
    return paper_runtime_compatibility(
        genome=genome, strategy_type=str(candidate.get("strategy_type") or "")
    )


def full_validation_refusals(
    *,
    candidate: dict[str, Any] | None,
    batches: list[dict[str, Any]],
    entries: list[dict[str, Any]],
    paper_compatibility: tuple[bool, list[str]] | None,
) -> list[str]:
    """Why "Kör full validering" is not offered ([] when it is).

    ``batches`` are ``batch_summary`` rows of the candidate's newest
    generation; ``paper_compatibility`` is ``paper_runtime_compatibility``
    of its genome (refused up front: a strategy PAPER cannot run could
    never be promoted).
    """
    if candidate is None:
        return ["candidate_not_found"]
    reasons: list[str] = []
    status = str(candidate.get("status") or "")
    if status in ("challenger", "promoted") or candidate.get("challenger"):
        return ["already_challenger"]
    if status == "validated":
        reasons.append("already_validated")
    if status == "archived":
        reasons.append("archived")
    if str(candidate.get("origin_type") or "") != "manual":
        reasons.append("not_a_manual_candidate")
    if str(candidate.get("strategy_type") or "") != "research_rule_spec_v1":
        reasons.append("only_research_rule_spec_v1_candidates")
    if paper_compatibility is not None and not paper_compatibility[0]:
        reasons.extend(f"paper_incompatible:{r}" for r in paper_compatibility[1])
    if not batches:
        reasons.append("no_research_hub_test")
    by_symbol = {b.get("symbol"): b for b in batches}
    for symbol in REQUIRED_SYMBOLS:
        batch = by_symbol.get(symbol)
        token = symbol.replace("/", "_").lower()
        if batch is None:
            reasons.append(f"{token}_not_tested")
            continue
        # A batch_summary row, or a Strategy Lab hub_batch_verdict row.
        evidence = ((batch.get("development") or {}).get("evidence") or {})
        classification = evidence.get("classification", batch.get("classification"))
        if batch.get("state") != "completed" or classification == "incomplete":
            reasons.append(f"{token}_test_not_finished")
        elif classification != "passed":
            reasons.append(f"{token}_{classification or 'unknown'}")
    if active_full_validation(entries, str(candidate.get("id"))):
        reasons.append("full_validation_already_queued")
    elif batches and finished_full_validation(entries, str(candidate.get("id")), batches):
        reasons.append("full_validation_already_ran")
    return reasons


_ID_SAFE = re.compile(r"[^a-z0-9._-]+")


def full_validation_entry(
    *,
    candidate_id: str,
    batches: list[dict[str, Any]],
    existing_ids: set[str],
    start: str,
    end: str,
    requested_by: str,
    now: str,
) -> dict[str, Any]:
    """The queue entry: the tested version (family, spec, approved
    overrides) on both symbols over the whole validation period."""
    anchor = sorted(batches, key=lambda b: str(b.get("symbol") or ""))[0]
    stem = _ID_SAFE.sub("-", f"fullval-{str(anchor.get('strategy_family'))[:40]}-{str(candidate_id)[:8]}")
    entry_id, n = stem, 1
    while entry_id in existing_ids:
        n += 1
        entry_id = f"{stem}-{n}"
    overrides = anchor.get("parameter_overrides") or None
    return {
        "id": entry_id,
        "kind": KIND,
        "version": VERSION,
        "candidate_id": str(candidate_id),
        "strategy_family": anchor["strategy_family"],
        "spec_version": anchor["spec_version"],
        "parameter_overrides": overrides,
        "test_period": {"start": start, "end": end},
        "symbols": list(REQUIRED_SYMBOLS),
        "status": "pending",
        "added_at": now,
        "added_by": "research-hub-full-validation",
        "requested_by": requested_by,
        "source_batch_ids": sorted(str(b.get("batch_id")) for b in batches),
        "validation_context": {
            "version": VERSION,
            "entry_id": entry_id,
            "source_batch_ids": sorted(str(b.get("batch_id")) for b in batches),
            "generation": int(anchor.get("generation") or 0),
            "period": {"start": start, "end": end},
            # Decision A: the holdout years are in the period but already seen.
            "holdout_independent": False,
            "holdout_note": HOLDOUT_NOTE,
        },
    }
