"""Research Hub on top of the Test-Robot queue.

Research Validation v2: "Starta test" appends a validation batch (every
block of the profile for one symbol, generation 0), and an approved batch
proposal appends the next generation's batch (development blocks only).
Remove, delete and "Kör nu" act on a whole batch; "Kör igen" resets one
failed or skipped block and the robot continues the batch from there.

The Research Hub shows one card per queued test (job) and may only append to
the queue: a new profile test on step 0, or the rerun of an approved AI
proposal on the profile's next step. Running, validating and calling DeepSeek
stay in the robot (nightly), so the API never starts a heavy process. "Kör
nu" only marks a pending job and writes the queue's run-now request file;
systemd (tradingcenter-research-orchestrator-now.path) starts the robot.
"""

from __future__ import annotations

import json
import os
from datetime import date, datetime, timezone
from decimal import Decimal, InvalidOperation
from typing import Any

from app.services.research_queue import Queue, QueueError, now_iso
from app.services.research_test_profiles import (
    PROFILES,
    RESEARCH_WINDOW_CAPITAL_USD,
    ResearchProfileError,
    TEST_STEPS,
    batch_profile,
    blocks_for,
    entry_timeframe,
    get_profile,
    has_next_step,
    is_batch_entry,
    is_lab_profile,
    next_step_entry,
    profile_entry,
    validation_batch_entries,
)

# A profile test already exists unless it failed (reset it) or was skipped
# for missing data (the data may have arrived since).
_ACTIVE_STATUSES = {"pending", "running", "completed", "rejected"}
# "Ta bort": a job that never produced a result. Running, completed and
# rejected jobs stay as the record of what was tested.
REMOVABLE_STATUSES = {"pending", "failed", "skipped_insufficient_data"}
# Operator deletion (docs/deletion.md): additionally a finished test when no
# later step depends on it and its candidate is not protected.
DELETABLE_FINISHED_STATUSES = {"completed", "rejected"}
# "Kör igen": back to pending; a finished test is never rerun as is.
RESETTABLE_STATUSES = {"failed", "skipped_insufficient_data"}
# "Kör nu": only a job that waits for the nightly run.
RUN_NOW_STATUSES = {"pending"}
# "Testa nästa period" (Strategy Lab strategies): the unchanged frozen spec
# on the next step, once the current step has a result.
NEXT_STEP_FROM = {"completed", "rejected"}


class HubQueueConflict(ValueError):
    """The request would duplicate a test or has no next step."""


def _number(value: Any) -> Decimal | None:
    if value is None or value == "":
        return None
    try:
        return Decimal(str(value))
    except (InvalidOperation, ValueError):
        return None


def _sum(values: list[Decimal | None]) -> str | None:
    present = [v for v in values if v is not None]
    return format(sum(present), "f") if present else None


def job_result(entry: dict[str, Any]) -> dict[str, Any] | None:
    """The job's result for the cards: totals plus what they mean.

    ``window_capital_usd`` is the fresh capital every walk-forward window
    starts with (older results did not store it; validation has always used
    ``RESEARCH_WINDOW_CAPITAL_USD``). ``return_pct``, ``win_rate_pct`` and
    ``max_drawdown_pct`` are only set for a one-symbol job (every profile
    job); a multi-symbol job shows them per symbol.
    """
    result = entry.get("result")
    if not isinstance(result, dict):
        return None
    per_symbol = {
        symbol: metrics
        for symbol, metrics in (result.get("per_symbol") or {}).items()
        if isinstance(metrics, dict)
    }
    trades = [int(m.get("trade_count") or 0) for m in per_symbol.values()]
    windows = [int(m["window_count"]) for m in per_symbol.values() if m.get("window_count") is not None]
    single = next(iter(per_symbol.values())) if len(per_symbol) == 1 else {}

    def text(value: Any) -> str | None:
        number = _number(value)
        return format(number, "f") if number is not None else None

    return {
        "trade_count": sum(trades) if trades else None,
        "net_pnl_usd": _sum([_number(m.get("net_pnl_usd")) for m in per_symbol.values()]),
        "fees_and_slippage_usd": _sum(
            [_number(m.get("fees_and_slippage_usd")) for m in per_symbol.values()]
        ),
        "return_pct": text(single.get("compound_return_pct")),
        "win_rate_pct": text(single.get("win_rate_pct")),
        "max_drawdown_pct": text(single.get("max_window_drawdown_pct")),
        "window_count": sum(windows) if windows else None,
        "window_capital_usd": text(result.get("window_capital_usd"))
        or format(RESEARCH_WINDOW_CAPITAL_USD, "f"),
        "window_test_days": result.get("window_test_days"),
        "candidate_status": result.get("candidate_status"),
        "rejection_reason": result.get("rejection_reason"),
        "evidence_level": (result.get("evidence_level") or {}).get("evidence_level"),
        "per_symbol": per_symbol,
        "experiment_ids": [e.get("experiment_id") for e in result.get("experiments") or []],
        "candidate_id": result.get("candidate_id"),
        # Fee and slippage per side the test ran with: results are only
        # compared when these, the symbol, timeframe and period match.
        "costs": result.get("costs") if isinstance(result.get("costs"), dict) else None,
    }


def _next_step_queued(payload: dict[str, Any], entry: dict[str, Any]) -> bool:
    return any(
        e.get("parent_id") == entry["id"] and not e.get("parameter_overrides")
        for e in payload.get("entries") or []
    )


def _has_dependents(payload: dict[str, Any], entry: dict[str, Any]) -> bool:
    """A later step or rerun entry whose parent is this entry."""
    return any(e.get("parent_id") == entry["id"] for e in payload.get("entries") or [])


def hub_test_reason(
    payload: dict[str, Any],
    entry: dict[str, Any],
    protections: dict[str, str | None] | None,
) -> str | None | bool:
    """Why this Research Hub test cannot be deleted (a reason code), None
    when it can, or False when the decision needs candidate protections
    that are not available (``protections`` None).

    pending, failed and skipped_insufficient_data: always (as "Ta bort").
    running: ``running``. completed and rejected: when no later step or
    rerun entry has it as parent (``has_dependent_tests``) and no candidate
    it tested or produced is protected (``protections``: candidate id ->
    reason from ``operator_deletion.candidate_protection``).
    """
    from app.services.operator_deletion import (
        HAS_DEPENDENT_TESTS,
        RUNNING,
        hub_entry_candidate_ids,
        strongest,
    )

    if is_batch_entry(entry):
        return _batch_test_reason(payload, entry, protections)
    status = entry.get("status")
    if status in REMOVABLE_STATUSES:
        return None
    if status == "running":
        return RUNNING
    if status not in DELETABLE_FINISHED_STATUSES:
        return HAS_DEPENDENT_TESTS
    if _has_dependents(payload, entry):
        return HAS_DEPENDENT_TESTS
    ids = hub_entry_candidate_ids(entry)
    if not ids:
        return None
    if protections is None or any(i not in protections for i in ids):
        return False
    return strongest(protections.get(i) for i in ids)


def batch_of(payload: dict[str, Any], entry: dict[str, Any]) -> list[dict[str, Any]]:
    """Every block entry of the entry's validation batch, in block order."""
    return sorted(
        (e for e in payload.get("entries") or []
         if is_batch_entry(e) and e.get("batch_id") == entry.get("batch_id")),
        key=lambda e: int(e.get("block") or 0),
    )


def _child_batches(payload: dict[str, Any], batch_id: str) -> list[dict[str, Any]]:
    return [e for e in payload.get("entries") or [] if e.get("parent_batch_id") == batch_id]


def _batch_test_reason(
    payload: dict[str, Any],
    entry: dict[str, Any],
    protections: dict[str, str | None] | None,
) -> str | None | bool:
    """A batch is deleted as a whole: never while a block runs or a later
    generation depends on it, nor when a candidate it tested is protected."""
    from app.services.operator_deletion import (
        HAS_DEPENDENT_TESTS,
        RUNNING,
        hub_entry_candidate_ids,
        strongest,
    )

    entries = batch_of(payload, entry)
    if any(e.get("status") == "running" for e in entries):
        return RUNNING
    if _child_batches(payload, str(entry.get("batch_id"))):
        return HAS_DEPENDENT_TESTS
    if all(e.get("status") in REMOVABLE_STATUSES for e in entries):
        return None
    ids = sorted({i for e in entries for i in hub_entry_candidate_ids(e)})
    if not ids:
        return None
    if protections is None or any(i not in protections for i in ids):
        return False
    return strongest(protections.get(i) for i in ids)


def hub_test_deletion(
    payload: dict[str, Any],
    entry: dict[str, Any],
    protections: dict[str, str | None] | None,
) -> dict[str, Any]:
    from app.services.operator_deletion import decision, undecided

    reason = hub_test_reason(payload, entry, protections)
    return undecided() if reason is False else decision(reason)


def _proposal(entry: dict[str, Any], stored: dict[str, Any] | None) -> dict[str, Any] | None:
    """The entry's AI proposal; the database row holds the approval state."""
    queued = entry.get("ai_proposal") if isinstance(entry.get("ai_proposal"), dict) else None
    if stored is None and queued is None:
        return None
    source = {**(queued or {}), **(stored or {})}
    status = str(source.get("status") or "")
    step = entry.get("step")
    next_step = (
        isinstance(step, int) and has_next_step(step) if entry.get("profile") else True
    )

    def text(value: Any) -> str | None:
        return None if value is None else format(Decimal(str(value)).normalize(), "f")

    return {
        "id": str(source["id"]) if stored else source.get("proposal_id"),
        "status": status,
        "explanation": source.get("explanation"),
        "parameter": source.get("parameter"),
        "current_value": text(source.get("current_value")),
        "proposed_value": text(source.get("proposed_value")),
        "invalid_reason": source.get("invalid_reason"),
        "rerun_entry_id": source.get("rerun_entry_id"),
        "has_next_step": next_step,
        "can_approve": bool(
            stored
            and status == "proposed"
            and source.get("parameter")
            and source.get("proposed_value") is not None
            and next_step
        ),
    }


def _step_kind(entry: dict[str, Any]) -> str | None:
    step = entry.get("step")
    if is_batch_entry(entry):
        blocks = blocks_for(entry_timeframe(entry))
        block = entry.get("block")
        return blocks[block - 1]["kind"] if isinstance(block, int) and 1 <= block <= len(blocks) else None
    return (
        TEST_STEPS[step]["kind"]
        if isinstance(step, int) and 0 <= step < len(TEST_STEPS)
        else None
    )


def _is_holdout_job(entry: dict[str, Any], lab: bool) -> bool:
    if is_batch_entry(entry):
        return _step_kind(entry) == "holdout"
    step = entry.get("step")
    # The last legacy step of a Strategy Lab strategy is its holdout.
    return bool(lab and isinstance(step, int) and step == len(TEST_STEPS) - 1)


def queue_jobs(
    payload: dict[str, Any],
    *,
    proposals: dict[str, dict[str, Any]] | None = None,
    names: dict[str, dict[str, Any]] | None = None,
    provenance: dict[str, dict[str, Any]] | None = None,
    chains: dict[str, str] | None = None,
    protections: dict[str, str | None] | None = None,
) -> list[dict[str, Any]]:
    """One job per queue entry, newest first, for the Research Hub cards.

    ``protections`` (candidate id -> protection reason) decides the
    ``deletion`` of finished tests; without it they are undecided.

    ``proposals`` maps queue entry id to its research_ai_proposals row and
    ``names`` maps candidate id to its strategy name and number.
    ``provenance`` and ``chains`` (Strategy Lab proposals, see
    ``research_evidence_status``) decide each job's ``evidence_status``;
    without them a holdout result is ``HOLDOUT_INDEPENDENCE_UNVERIFIED``.
    """
    proposals = proposals or {}
    names = names or {}
    jobs = []
    for entry in reversed(payload.get("entries") or []):
        profile = PROFILES.get(entry.get("profile") or "")
        lab = is_lab_profile(entry.get("profile"))
        step = entry.get("step")
        result = job_result(entry)
        name = names.get(
            str((result or {}).get("candidate_id") or entry.get("candidate_id") or "")
        ) or {}
        error = entry.get("error") if isinstance(entry.get("error"), dict) else None
        check = entry.get("data_check") if isinstance(entry.get("data_check"), dict) else None
        jobs.append(
            {
                "id": entry["id"],
                "profile": entry.get("profile"),
                "profile_label": (
                    profile["label"] if profile
                    else entry.get("profile_label") or entry["strategy_family"]
                ),
                "source": "strategy_lab" if lab else ("profile" if profile else "operator"),
                "direction": (profile or {}).get("direction", "long"),
                "strategy_lab_proposal_id": entry.get("strategy_lab_proposal_id"),
                # The last step of a Strategy Lab strategy is its holdout:
                # discovery never saw data or results from that period.
                "holdout": _is_holdout_job(entry, lab),
                # Research Validation v2: the block of a validation batch.
                "validation_model": entry.get("validation_model"),
                # A full candidate validation (full_candidate_validation).
                "kind": entry.get("kind"),
                "candidate_id": entry.get("candidate_id"),
                "batch_id": entry.get("batch_id"),
                "block": entry.get("block"),
                "generation": entry.get("generation"),
                "lineage_root": entry.get("lineage_root"),
                "parent_batch_id": entry.get("parent_batch_id"),
                "strategy_family": entry["strategy_family"],
                "spec_version": entry["spec_version"],
                "step": step,
                "step_kind": _step_kind(entry),
                "test_period": entry["test_period"],
                "symbols": entry["symbols"],
                "status": entry["status"],
                "added_at": entry.get("added_at"),
                "started_at": entry.get("started_at"),
                "finished_at": entry.get("finished_at"),
                "current_step": entry.get("current_step"),
                "error": (
                    {"step": error.get("step"), "reason": error.get("reason"),
                     "returncode": error.get("returncode")}
                    if error else None
                ),
                "missing_data": (check or {}).get("missing") if not (check or {}).get("ok", True) else None,
                # Data source of the test (Strategy Comparison conditions).
                "data_check": (
                    {"exchange": check.get("exchange"), "version": check.get("version")}
                    if check else None
                ),
                "parameter_overrides": entry.get("parameter_overrides"),
                "parent_id": entry.get("parent_id"),
                # Archived test card (archive_lineage / archive_chain).
                "archived": bool(entry.get("archived_at")),
                "strategy_full_name": name.get("full_name"),
                # The candidate's status (validated, challenger, …): the
                # Research Hub moves validated strategies to their own view.
                "strategy_status": name.get("status"),
                "strategy_number": name.get("strategy_number"),
                "result": result,
                # A batch's proposals belong to the batch (queue_batches).
                "ai_proposal": (
                    None if is_batch_entry(entry)
                    else _proposal(entry, proposals.get(entry["id"]))
                ),
                "run_now_requested_at": (
                    entry.get("run_now_requested_at")
                    if entry["status"] in RUN_NOW_STATUSES
                    else None
                ),
                "can_remove": (
                    all(e["status"] in REMOVABLE_STATUSES for e in batch_of(payload, entry))
                    if is_batch_entry(entry)
                    else entry["status"] in REMOVABLE_STATUSES
                ),
                "deletion": hub_test_deletion(payload, entry, protections),
                "can_reset": entry["status"] in RESETTABLE_STATUSES,
                "can_run_now": entry["status"] in RUN_NOW_STATUSES,
                "can_run_next_step": bool(
                    lab
                    and not is_batch_entry(entry)
                    and entry["status"] in NEXT_STEP_FROM
                    and not entry.get("parameter_overrides")
                    and isinstance(step, int)
                    and has_next_step(step)
                    and not _next_step_queued(payload, entry)
                ),
            }
        )
    from app.services.research_evidence_status import classify_jobs

    statuses = classify_jobs(jobs, provenance=provenance, chains=chains)
    for job in jobs:
        job["evidence_status"] = statuses.get(job["id"])
    return jobs


def add_profile_test(
    queue: Queue,
    *,
    profile: str,
    symbol: str,
    lab_profiles: dict[str, dict[str, Any]] | None = None,
    added_by: str = "research-hub",
    chains: dict[str, str] | None = None,
    include_holdout: bool | None = None,
) -> dict[str, Any]:
    """Append step 0 of a profile for one symbol (the robot runs it). A
    Strategy Lab profile must be in ``lab_profiles`` (the built strategies
    the API read from the database). ``added_by`` records who queued it
    (the Research Hub, or the research-only Strategy Lab autopilot).
    ``include_holdout`` is decided by ``add_profile_tests`` for all symbols
    of one test at once; ``None`` decides it here."""
    get_profile(profile, lab_profiles)

    def mutate(payload: dict[str, Any]) -> dict[str, Any]:
        # A test of the original strategy exists while its step 0 (legacy)
        # or any block of its generation-0 batch is active or has a result;
        # a batch whose blocks were all skipped for missing data or failed
        # may be queued again (the data may have arrived since).
        for existing in payload["entries"]:
            if (
                existing.get("profile") == profile
                and (existing.get("step") == 0 or (
                    is_batch_entry(existing) and existing.get("generation") == 0
                ))
                and existing.get("symbols") == [symbol]
                and not existing.get("parameter_overrides")
                and existing.get("status") in _ACTIVE_STATUSES
            ):
                raise HubQueueConflict(
                    f"{profile} {symbol} is already {existing['status']} "
                    f"({existing['id']})"
                )
        resolved = get_profile(profile, lab_profiles)
        entries = validation_batch_entries(
            profile,
            symbol=symbol,
            existing_ids={e["id"] for e in payload["entries"]},
            lab_profiles=lab_profiles,
            include_holdout=(
                include_holdout if include_holdout is not None
                else holdout_allowed(payload, resolved, chains)
            ),
        )
        added = now_iso()
        for entry in entries:
            entry["added_at"] = added
            entry["added_by"] = added_by
        payload["entries"].extend(entries)
        return {**entries[0], "batch_entry_ids": [e["id"] for e in entries]}

    return queue.update(mutate)


def holdout_allowed(
    payload: dict[str, Any],
    resolved: dict[str, Any],
    chains: dict[str, str] | None,
) -> bool:
    """A new original test runs the holdout unless the profile is
    development-only or its strategy chain already looked at it."""
    return not (
        resolved.get("development_only")
        or chain_saw_holdout(
            payload,
            strategy_family=resolved["strategy_family"],
            proposal_id=resolved.get("strategy_lab_proposal_id"),
            chains=chains,
        )
    )


# "Starta test" tests a strategy on these symbols together (defined with the
# profiles: research_test_profiles.STANDARD_TEST_SYMBOLS).
from app.services.research_test_profiles import STANDARD_TEST_SYMBOLS  # noqa: E402


def standard_test_symbols(profile: dict[str, Any]) -> list[str]:
    return [s for s in STANDARD_TEST_SYMBOLS if s in tuple(profile.get("symbols") or ())]


def add_profile_tests(
    queue: Queue,
    *,
    profile: str,
    lab_profiles: dict[str, dict[str, Any]] | None = None,
    added_by: str = "research-hub",
    chains: dict[str, str] | None = None,
) -> dict[str, Any]:
    """"Starta test": one validation batch per standard symbol of the
    profile, as one test. The holdout is decided once for all of them (a
    test of BTC/USD and ETH/USD is one look at the holdout period, not a
    reason for the second symbol to skip it). A symbol already tested or
    queued is skipped and reported; nothing new to queue is a conflict."""
    resolved = get_profile(profile, lab_profiles)
    symbols = standard_test_symbols(resolved)
    if not symbols:
        raise ResearchProfileError(
            f"{profile} has none of {', '.join(STANDARD_TEST_SYMBOLS)}"
        )
    holdout = holdout_allowed(queue.load(), resolved, chains)
    entries: list[dict[str, Any]] = []
    skipped: list[dict[str, str]] = []
    for symbol in symbols:
        try:
            entries.append(add_profile_test(
                queue, profile=profile, symbol=symbol, lab_profiles=lab_profiles,
                added_by=added_by, chains=chains, include_holdout=holdout,
            ))
        except HubQueueConflict as exc:
            skipped.append({"symbol": symbol, "reason": str(exc)})
    if not entries:
        raise HubQueueConflict("; ".join(item["reason"] for item in skipped))
    return {
        "entries": entries,
        "skipped": skipped,
        "missing_symbols": [s for s in STANDARD_TEST_SYMBOLS if s not in symbols],
    }


def chain_saw_holdout(
    payload: dict[str, Any],
    *,
    strategy_family: str,
    proposal_id: str | None = None,
    chains: dict[str, str] | None = None,
) -> bool:
    """Whether the strategy chain (``research_evidence_status``: the
    Strategy Lab idea, else the strategy family) already has a holdout look
    that ran, runs or waits. Its next original test then skips the holdout."""
    from app.services.research_evidence_status import entry_is_holdout

    chains = chains or {}

    def chain(family: Any, pid: Any) -> str:
        if pid and str(pid) in chains:
            return chains[str(pid)]
        return f"family:{family}"

    mine = chain(strategy_family, proposal_id)
    return any(
        e.get("status") in _ACTIVE_STATUSES
        and chain(e.get("strategy_family"), e.get("strategy_lab_proposal_id")) == mine
        and entry_is_holdout(e)
        for e in payload.get("entries") or []
    )


def add_next_step(
    queue: Queue,
    entry_id: str,
    *,
    added_by: str = "research-hub-next-step",
    allow_holdout: bool = True,
) -> dict[str, Any]:
    """"Testa nästa period": a finished Strategy Lab test's unchanged spec
    on the next step (once per entry). Only lab strategies: a fixed profile
    moves on through an approved AI proposal instead."""
    from app.services.research_queue import find_entry

    def mutate(payload: dict[str, Any]) -> dict[str, Any]:
        parent = find_entry(payload, entry_id)
        if is_batch_entry(parent):
            raise HubQueueConflict(
                f"{entry_id} is a validation block; every block of its batch "
                "runs automatically"
            )
        if not is_lab_profile(parent.get("profile")):
            raise HubQueueConflict(f"{entry_id} is not a Strategy Lab test")
        if parent["status"] not in NEXT_STEP_FROM:
            raise HubQueueConflict(
                f"{entry_id} is {parent['status']}; the next period follows a "
                "completed or rejected test"
            )
        if parent.get("parameter_overrides"):
            raise HubQueueConflict(f"{entry_id} tested an AI change; it has no unchanged next step")
        if _next_step_queued(payload, parent):
            raise HubQueueConflict(f"the next period of {entry_id} is already queued")
        try:
            entry = next_step_entry(
                parent,
                parameter_overrides=None,
                proposal_id=None,
                existing_ids={e["id"] for e in payload["entries"]},
            )
        except ResearchProfileError as exc:
            raise HubQueueConflict(str(exc)) from exc
        if not allow_holdout and entry["step"] == len(TEST_STEPS) - 1:
            raise HubQueueConflict(f"the next period of {entry_id} is the holdout")
        entry["added_at"] = now_iso()
        entry["added_by"] = added_by
        payload["entries"].append(entry)
        return dict(entry)

    return queue.update(mutate)


def remove_job(queue: Queue, entry_id: str) -> dict[str, Any]:
    """Remove one job that never produced a result (QueueEntryNotFound for
    an unknown id, HubQueueConflict for any other status)."""
    from app.services.research_queue import find_entry

    def mutate(payload: dict[str, Any]) -> dict[str, Any]:
        entry = find_entry(payload, entry_id)
        if is_batch_entry(entry):
            # A batch is removed as a whole, and only before any block
            # produced a result.
            entries = batch_of(payload, entry)
            busy = [e for e in entries if e["status"] not in REMOVABLE_STATUSES]
            if busy:
                raise HubQueueConflict(
                    f"batch {entry['batch_id']} has {busy[0]['status']} block "
                    f"{busy[0]['block']}; only a batch without results can be removed"
                )
            for e in entries:
                payload["entries"].remove(e)
            return {**dict(entry), "removed_entry_ids": [e["id"] for e in entries]}
        if entry["status"] not in REMOVABLE_STATUSES:
            raise HubQueueConflict(
                f"{entry_id} is {entry['status']}; only pending, failed or "
                "skipped_insufficient_data jobs can be removed"
            )
        payload["entries"].remove(entry)
        return dict(entry)

    return queue.update(mutate)


def delete_test(
    queue: Queue,
    entry_id: str,
    protections: dict[str, str | None],
) -> dict[str, Any]:
    """Operator deletion of one Research Hub test under the queue lock:
    the rules of ``hub_test_reason`` are checked again on the locked
    queue (``DeletionBlocked`` when not allowed, ``QueueEntryNotFound`` for
    an unknown id). ``protections`` must cover the entry's candidates; a
    candidate that appeared since they were read (the robot finished the
    test meanwhile) refuses with ``running`` so the caller re-checks."""
    from app.services.operator_deletion import RUNNING, DeletionBlocked
    from app.services.research_queue import find_entry

    def mutate(payload: dict[str, Any]) -> dict[str, Any]:
        entry = find_entry(payload, entry_id)
        reason = hub_test_reason(payload, entry, protections)
        if reason is False:
            raise DeletionBlocked(RUNNING, "The test changed while it was checked; try again.")
        if reason:
            raise DeletionBlocked(reason)
        if is_batch_entry(entry):
            entries = batch_of(payload, entry)
            for e in entries:
                payload["entries"].remove(e)
            return {**dict(entry), "removed_entry_ids": [e["id"] for e in entries]}
        payload["entries"].remove(entry)
        return dict(entry)

    return queue.update(mutate)


def reset_job(queue: Queue, entry_id: str) -> dict[str, Any]:
    """Put a failed or skipped job back to pending for the next run."""
    from app.services.research_queue import find_entry

    def mutate(payload: dict[str, Any]) -> dict[str, Any]:
        entry = find_entry(payload, entry_id)
        if entry["status"] not in RESETTABLE_STATUSES:
            raise HubQueueConflict(
                f"{entry_id} is {entry['status']}; only failed or "
                "skipped_insufficient_data jobs can run again"
            )
        entry.update(
            {"status": "pending", "reset_at": now_iso(), "error": None,
             "current_step": None, "finished_at": None,
             "run_now_requested_at": None}
        )
        return dict(entry)

    return queue.update(mutate)


def request_run_now(queue: Queue, entry_id: str) -> dict[str, Any]:
    """"Kör nu": mark a pending job and write the run-now request file.

    Nothing runs here: the systemd path unit sees the file and starts the
    Test-Robot (`run --requested`), which holds the same run lock as the
    nightly run, so a test never runs twice at once. Idempotent while the
    job waits.
    """
    from app.services.research_queue import find_entry

    def mutate(payload: dict[str, Any]) -> dict[str, Any]:
        entry = find_entry(payload, entry_id)
        if entry["status"] not in RUN_NOW_STATUSES:
            raise HubQueueConflict(
                f"{entry_id} is {entry['status']}; only a pending job can run now"
            )
        # "Kör igen" (reset_job) leaves run_now_requested_at = None, not
        # absent: a falsy mark is set, a set one is kept (idempotent).
        if not entry.get("run_now_requested_at"):
            entry["run_now_requested_at"] = now_iso()
        if is_batch_entry(entry):
            # The whole batch runs now, still block by block.
            for other in batch_of(payload, entry):
                if other["status"] in RUN_NOW_STATUSES and not other.get("run_now_requested_at"):
                    other["run_now_requested_at"] = entry["run_now_requested_at"]
        return dict(entry)

    entry = queue.update(mutate)
    request = queue.run_now_path
    tmp = request.with_name(request.name + ".tmp")
    tmp.write_text(
        json.dumps({"entry_id": entry_id, "requested_at": entry["run_now_requested_at"]}) + "\n",
        encoding="utf-8",
    )
    os.replace(tmp, request)
    return entry


def parent_entry(queue: Queue, entry_id: str) -> dict[str, Any] | None:
    for entry in queue.load()["entries"]:
        if entry["id"] == entry_id:
            return entry
    return None


def check_rerun_possible(
    parent: dict[str, Any] | None,
    payload: dict[str, Any] | None = None,
    proposal: dict[str, Any] | None = None,
) -> None:
    if parent is not None and is_batch_entry(parent):
        check_generation_possible(payload or {"entries": []}, parent, proposal)
        return
    if parent is not None and parent.get("profile") and not has_next_step(int(parent["step"])):
        raise HubQueueConflict(
            f"{parent['id']} is on the last test step; there is no unused "
            "period for a rerun"
        )


# At most this many validation batches of one original strategy (lineage)
# wait or run at once; further approvals wait until one has finished. There
# is no limit on generations over time.
MAX_ACTIVE_BATCHES_PER_LINEAGE = 1


def check_generation_possible(
    payload: dict[str, Any],
    parent: dict[str, Any],
    proposal: dict[str, Any] | None,
) -> None:
    """A batch proposal may start the next generation once its batch is
    analysis-ready, while the lineage has no other batch waiting or
    running, and when the same version is not already queued."""
    from app.services.research_validation_batches import ACTIVE, analysis_ready

    entries = batch_of(payload, parent)
    if not analysis_ready(entries):
        raise HubQueueConflict(
            f"batch {parent.get('batch_id')} has not finished its blocks; "
            "proposals follow a finished batch"
        )
    if proposal is not None:
        if any(e.get("proposal_id") == str(proposal.get("id")) for e in payload.get("entries") or []):
            return  # already queued (idempotent)
        wanted = proposal.get("resulting_overrides")
        for e in payload.get("entries") or []:
            if (
                is_batch_entry(e) and wanted
                and e.get("lineage_root") == parent.get("lineage_root")
                and e.get("symbols") == parent.get("symbols")
                and (e.get("parameter_overrides") or {}) == dict(wanted)
            ):
                raise HubQueueConflict(
                    f"this version is already tested in batch {e['batch_id']}"
                )
    active = {
        e.get("batch_id") for e in payload.get("entries") or []
        if is_batch_entry(e) and e.get("lineage_root") == parent.get("lineage_root")
        and e.get("status") in ACTIVE
    }
    if len(active) >= MAX_ACTIVE_BATCHES_PER_LINEAGE:
        raise HubQueueConflict(
            "another generation of this strategy is still waiting or running; "
            "approve this proposal after it has finished"
        )


def generation_entries(
    payload: dict[str, Any],
    proposal: dict[str, Any],
) -> list[dict[str, Any]]:
    """The next generation's batch for an approved batch proposal."""
    from app.services.research_ai_proposals import rerun_overrides

    parents = [
        e for e in payload.get("entries") or []
        if is_batch_entry(e) and e.get("batch_id") == proposal.get("batch_id")
    ]
    if not parents:
        raise HubQueueConflict(f"batch {proposal.get('batch_id')} is no longer in the queue")
    parent = sorted(parents, key=lambda e: int(e.get("block") or 0))[0]
    check_generation_possible(payload, parent, proposal)
    return validation_batch_entries(
        parent["profile"],
        symbol=parent["symbols"][0],
        existing_ids={e["id"] for e in payload["entries"]},
        generation=int(parent.get("generation") or 0) + 1,
        parameter_overrides=rerun_overrides(proposal),
        parent_batch=parent,
        proposal_id=str(proposal["id"]),
        lab_profiles=batch_profile(parent),
    )


def append_generation(
    payload: dict[str, Any],
    proposal: dict[str, Any],
    *,
    added_by: str,
) -> str:
    """Append the next generation once per proposal; returns its first
    block's entry id (idempotent)."""
    for existing in payload["entries"]:
        if existing.get("proposal_id") == str(proposal["id"]):
            return existing["id"]
    entries = generation_entries(payload, proposal)
    added = now_iso()
    for entry in entries:
        entry["added_at"] = added
        entry["added_by"] = added_by
    payload["entries"].extend(entries)
    return entries[0]["id"]


def queue_approved_rerun(
    queue: Queue,
    proposal: dict[str, Any],
    *,
    today: date | None = None,
) -> str:
    """Append the rerun of an approved proposal once (idempotent per
    proposal) and return its entry id."""
    from app.services.research_ai_proposals import rerun_entry

    def mutate(payload: dict[str, Any]) -> str:
        if proposal.get("batch_id"):
            return append_generation(payload, proposal, added_by="research-hub-approval")
        for existing in payload["entries"]:
            if existing.get("proposal_id") == str(proposal["id"]):
                return existing["id"]
        parent = next(
            (e for e in payload["entries"] if e["id"] == proposal["queue_entry_id"]),
            None,
        )
        entry = rerun_entry(
            proposal,
            existing_ids={e["id"] for e in payload["entries"]},
            today=today or datetime.now(timezone.utc).date(),
            parent=parent,
        )
        entry["added_at"] = now_iso()
        entry["added_by"] = "research-hub-approval"
        payload["entries"].append(entry)
        return entry["id"]

    return queue.update(mutate)


# An approved variant (generation 1+) on the other standard symbols
# (operator decision 2026-10-25): the same frozen version, so the same
# derived candidate (its id comes from the base candidate and the overrides,
# never the symbol), can then pass on BTC/USD and ETH/USD and reach "Kör full
# validering". It runs on the development blocks only (generation 1+ never
# touches the holdout) as a child of that symbol's original (generation 0)
# test, with the source batch's generation so both symbols' batches are the
# candidate's newest generation together.
VARIANT_SYMBOL_ADDED_BY = "research-hub-variant-symbol"


# Refusal codes of "Testa på <symbol>" (the Research Hub translates them).
VARIANT_SYMBOL_REFUSALS = {
    "not_a_variant": "only an approved variant (generation 1+) can be tested on another symbol",
    "archived": "the variant's batch is archived",
    "not_a_standard_symbol": "{symbol} is not a standard test symbol of this strategy",
    "same_symbol": "the variant already runs on {symbol}",
    "already_tested": "this version is already tested on {symbol}",
    "original_not_tested": "test the original strategy on {symbol} first (Starta test)",
    "busy": "another test of the strategy on {symbol} is still waiting or running",
}


def variant_symbol_refusal(
    payload: dict[str, Any],
    source: dict[str, Any],
    symbol: str,
) -> tuple[str | None, dict[str, Any] | None]:
    """(refusal code, parent block entry): why ``source``'s version cannot
    be queued on ``symbol`` (None when it can; ``VARIANT_SYMBOL_REFUSALS``),
    and the original test on ``symbol`` it would be queued under."""
    from app.services.research_validation_batches import ACTIVE

    overrides = dict(source.get("parameter_overrides") or {})
    if not is_batch_entry(source) or int(source.get("generation") or 0) < 1 or not overrides:
        return "not_a_variant", None
    batch = [e for e in payload.get("entries") or [] if e.get("batch_id") == source.get("batch_id")]
    if any(e.get("archived_at") for e in batch):
        return "archived", None
    profile = get_profile(source["profile"], batch_profile(source))
    if symbol not in standard_test_symbols(profile):
        return "not_a_standard_symbol", None
    if [symbol] == list(source.get("symbols") or []):
        return "same_symbol", None
    same_profile = [
        e for e in payload.get("entries") or []
        if is_batch_entry(e) and e.get("profile") == source.get("profile")
        and e.get("symbols") == [symbol]
    ]
    if any(
        (e.get("parameter_overrides") or {}) == overrides and e.get("status") in _ACTIVE_STATUSES
        for e in same_profile
    ):
        return "already_tested", None
    originals = [
        e for e in same_profile
        if int(e.get("generation") or 0) == 0 and not e.get("parameter_overrides")
        and e.get("status") in _ACTIVE_STATUSES and not e.get("archived_at")
    ]
    if not originals:
        return "original_not_tested", None
    parent = originals[-1]
    active = {
        e.get("batch_id") for e in payload.get("entries") or []
        if is_batch_entry(e) and e.get("lineage_root") == parent.get("lineage_root")
        and e.get("status") in ACTIVE
    }
    if len(active) >= MAX_ACTIVE_BATCHES_PER_LINEAGE:
        return "busy", None
    return None, parent


def variant_symbols(payload: dict[str, Any], source: dict[str, Any]) -> list[dict[str, Any]]:
    """For the Research Hub: each other standard symbol of an approved
    variant's profile, and its refusal code (None = it can be queued)."""
    if not is_batch_entry(source) or int(source.get("generation") or 0) < 1:
        return []
    try:
        profile = get_profile(source["profile"], batch_profile(source))
    except ResearchProfileError:
        return []
    out = []
    for symbol in standard_test_symbols(profile):
        if [symbol] == list(source.get("symbols") or []):
            continue
        code, _ = variant_symbol_refusal(payload, source, symbol)
        out.append({"symbol": symbol, "refusal": code})
    return out


def original_symbols(payload: dict[str, Any], source: dict[str, Any]) -> list[dict[str, Any]]:
    """For Strategy Lab: each other standard symbol of an original
    (generation-0) batch's profile, and whether the original can still be
    queued there ("Starta test" for that symbol, ``add_profile_test``):
    None = it can, ``already_tested`` = an original test there is active or
    has a result (the same check ``add_profile_test`` makes)."""
    if (
        not is_batch_entry(source) or int(source.get("generation") or 0) != 0
        or source.get("parameter_overrides")
    ):
        return []
    try:
        profile = get_profile(source["profile"], batch_profile(source))
    except ResearchProfileError:
        return []
    out = []
    for symbol in standard_test_symbols(profile):
        if [symbol] == list(source.get("symbols") or []):
            continue
        tested = any(
            e.get("profile") == source.get("profile")
            and (e.get("step") == 0 or (is_batch_entry(e) and e.get("generation") == 0))
            and e.get("symbols") == [symbol]
            and not e.get("parameter_overrides")
            and e.get("status") in _ACTIVE_STATUSES
            for e in payload.get("entries") or []
        )
        out.append({"symbol": symbol, "refusal": "already_tested" if tested else None})
    return out


def add_variant_symbol_test(queue: Queue, *, batch_id: str, symbol: str) -> dict[str, Any]:
    """Queue an approved variant's batch on another standard symbol (the
    robot runs it). Refusals are conflicts; nothing runs here."""

    def mutate(payload: dict[str, Any]) -> dict[str, Any]:
        blocks = [
            e for e in payload.get("entries") or []
            if is_batch_entry(e) and e.get("batch_id") == batch_id
        ]
        if not blocks:
            raise HubQueueConflict(f"batch {batch_id} is not in the queue")
        source = sorted(blocks, key=lambda e: int(e.get("block") or 0))[0]
        code, parent = variant_symbol_refusal(payload, source, symbol)
        if code is not None or parent is None:
            raise HubQueueConflict(
                VARIANT_SYMBOL_REFUSALS.get(code or "", "cannot queue this variant").format(symbol=symbol)
            )
        entries = validation_batch_entries(
            source["profile"],
            symbol=symbol,
            existing_ids={e["id"] for e in payload["entries"]},
            generation=int(source.get("generation") or 0),
            parameter_overrides=dict(source.get("parameter_overrides") or {}),
            parent_batch=parent,
            lab_profiles=batch_profile(source),
        )
        added = now_iso()
        for entry in entries:
            entry["added_at"] = added
            entry["added_by"] = VARIANT_SYMBOL_ADDED_BY
            # Provenance: which tested variant (and its approved proposal)
            # this batch repeats on another symbol. Not ``proposal_id``,
            # which marks the batch an approval itself queued.
            entry["variant_of_batch_id"] = source["batch_id"]
            if source.get("proposal_id"):
                entry["variant_of_proposal_id"] = str(source["proposal_id"])
        payload["entries"].extend(entries)
        return {**entries[0], "batch_entry_ids": [e["id"] for e in entries]}

    return queue.update(mutate)


def _batch_proposal(row: dict[str, Any], *, can_queue: str | None) -> dict[str, Any]:
    def text(value: Any) -> str | None:
        return None if value is None else format(Decimal(str(value)).normalize(), "f")

    status = str(row.get("status") or "")
    return {
        "id": str(row["id"]),
        "index": int(row.get("proposal_index") or 0),
        "status": status,
        "explanation": row.get("explanation"),
        "parameter": row.get("parameter"),
        "current_value": text(row.get("current_value")),
        "proposed_value": text(row.get("proposed_value")),
        "resulting_overrides": row.get("resulting_overrides"),
        "invalid_reason": row.get("invalid_reason"),
        "rerun_entry_id": row.get("rerun_entry_id"),
        "can_approve": status == "proposed" and can_queue is None,
        "can_decline": status == "proposed",
        "blocked_reason": can_queue if status == "proposed" else None,
    }


def queue_batches(
    payload: dict[str, Any],
    *,
    jobs: list[dict[str, Any]] | None = None,
    proposals: dict[str, list[dict[str, Any]]] | None = None,
    settings: Any = None,
) -> list[dict[str, Any]]:
    """One view per validation batch (newest first): the blocks with their
    progress and results, the development total and its evidence, the
    gen-0 holdout (never used by AI), the parent comparison, the lineage's
    generation history, tested variants and holdout exposure, and the AI
    analysis with its proposals (only after the batch finished)."""
    from app.services.research_validation_batches import (
        batch_entries,
        batch_summary,
        compare_generations,
        generation_history,
        holdout_exposure,
        variants_tested,
    )

    if settings is None:
        from app.config import get_settings

        settings = get_settings()
    proposals = proposals or {}
    statuses = {j["id"]: j.get("evidence_status") for j in jobs or []}
    groups = batch_entries(payload)
    summaries = {bid: batch_summary(entries, settings=settings) for bid, entries in groups.items()}
    all_summaries = list(summaries.values())
    entries_all = list(payload.get("entries") or [])
    order = {e.get("batch_id"): i for i, e in enumerate(entries_all) if is_batch_entry(e)}
    out = []
    for batch_id, summary in sorted(summaries.items(), key=lambda kv: -order.get(kv[0], 0)):
        entries = groups[batch_id]
        root = str(summary.get("lineage_root") or batch_id)
        parent_id = summary.get("parent_batch_id")
        comparison = (
            compare_generations(
                entries, groups[parent_id],
                min_trades=int(settings.research_challenger_min_trades),
                solid_trades=int(settings.research_challenger_symbol_min_trades),
            )
            if parent_id and parent_id in groups else None
        )
        for block in summary["blocks"]:
            block["evidence_status"] = statuses.get(block.get("entry_id") or "")
        try:
            check_generation_possible(payload, entries[0], None)
            blocked = None
        except HubQueueConflict as exc:
            blocked = str(exc)
        out.append({
            **summary,
            "parent_comparison": comparison,
            # An approved variant's other standard symbols ("Testa på …").
            "variant_symbols": variant_symbols(payload, entries[0]),
            "variant_of_batch_id": entries[0].get("variant_of_batch_id"),
            "lineage": {
                "root": root,
                "generations": generation_history(all_summaries, root),
                "variants_tested": variants_tested(all_summaries, root),
                "holdout": holdout_exposure(entries_all, root),
            },
            "proposals": (
                [_batch_proposal(row, can_queue=blocked) for row in proposals.get(batch_id, [])]
                if summary["analysis_ready"] else []
            ),
            "added_at": entries[0].get("added_at"),
            "added_by": entries[0].get("added_by"),
        })
    return out


__all__ = [
    "HubQueueConflict",
    "QueueError",
    "ResearchProfileError",
    "add_next_step",
    "add_profile_test",
    "add_variant_symbol_test",
    "append_generation",
    "batch_of",
    "check_generation_possible",
    "queue_batches",
    "check_rerun_possible",
    "delete_test",
    "hub_test_deletion",
    "hub_test_reason",
    "parent_entry",
    "queue_approved_rerun",
    "queue_jobs",
    "remove_job",
    "variant_symbol_refusal",
    "variant_symbols",
    "original_symbols",
    "request_run_now",
    "reset_job",
]


def add_full_validation(queue: Queue, entry: dict[str, Any]) -> dict[str, Any]:
    """Append one full candidate validation (``full_candidate_validation``)
    under the queue lock; a second active one for the candidate is a
    conflict. The Test-Robot runs it; nothing runs here."""
    from app.services.full_candidate_validation import active_full_validation
    from app.services.research_queue import validate_entry

    validate_entry(entry)

    def mutate(payload: dict[str, Any]) -> dict[str, Any]:
        active = active_full_validation(payload["entries"], entry["candidate_id"])
        if active is not None:
            raise HubQueueConflict(
                f"a full validation of {entry['candidate_id']} is already "
                f"{active['status']} ({active['id']})"
            )
        if any(e["id"] == entry["id"] for e in payload["entries"]):
            raise HubQueueConflict(f"entry {entry['id']} already exists")
        payload["entries"].append(dict(entry))
        return dict(entry)

    return queue.update(mutate)


def archive_lineage(
    queue: Queue,
    lineage_root: str,
    *,
    archive: bool,
    actor: str,
) -> dict[str, Any]:
    """Archive or restore one Research Hub card: every validation batch of a
    lineage (the original test and its generations). Hidden from the hub by
    default; nothing is deleted, results, learnings and holdout exposure stay.
    Refused while any of its blocks waits or runs (archive) or when nothing
    is archived (restore)."""
    from app.services.research_queue import QueueEntryNotFound

    def mutate(payload: dict[str, Any]) -> dict[str, Any]:
        members = [
            e for e in payload["entries"]
            if is_batch_entry(e) and str(e.get("lineage_root")) == str(lineage_root)
        ]
        if not members:
            raise QueueEntryNotFound(lineage_root)
        if archive:
            active = [e["id"] for e in members if e.get("status") in ("pending", "running")]
            if active:
                raise HubQueueConflict(f"test_running: {', '.join(active[:3])}")
            stamp = {"archived_at": now_iso(), "archived_by": actor}
            for entry in members:
                entry.update(stamp)
        else:
            if not any(e.get("archived_at") for e in members):
                raise HubQueueConflict("not_archived")
            for entry in members:
                entry.pop("archived_at", None)
                entry.pop("archived_by", None)
        return {"lineage_root": str(lineage_root), "archived": archive, "entries": len(members)}

    return queue.update(mutate)


def archive_chain(
    queue: Queue,
    entry_id: str,
    *,
    archive: bool,
    actor: str,
) -> dict[str, Any]:
    """Archive or restore an older (pre-Research Validation v2) Research Hub
    card: the test chain of queue entries linked by ``parent_id`` that the
    entry belongs to. Same rules as ``archive_lineage``: nothing deleted,
    refused while a step waits or runs, or when nothing is archived."""
    from app.services.research_queue import QueueEntryNotFound

    def mutate(payload: dict[str, Any]) -> dict[str, Any]:
        legacy = {e["id"]: e for e in payload["entries"] if not is_batch_entry(e)}
        if entry_id not in legacy:
            raise QueueEntryNotFound(entry_id)

        def root_of(entry: dict[str, Any]) -> str:
            seen = {entry["id"]}
            while entry.get("parent_id") in legacy and entry["parent_id"] not in seen:
                entry = legacy[entry["parent_id"]]
                seen.add(entry["id"])
            return entry["id"]

        root = root_of(legacy[entry_id])
        members = [e for e in legacy.values() if root_of(e) == root]
        if archive:
            active = [e["id"] for e in members if e.get("status") in ("pending", "running")]
            if active:
                raise HubQueueConflict(f"test_running: {', '.join(active[:3])}")
            stamp = {"archived_at": now_iso(), "archived_by": actor}
            for entry in members:
                entry.update(stamp)
        else:
            if not any(e.get("archived_at") for e in members):
                raise HubQueueConflict("not_archived")
            for entry in members:
                entry.pop("archived_at", None)
                entry.pop("archived_by", None)
        return {"chain_root": root, "archived": archive, "entries": len(members)}

    return queue.update(mutate)

