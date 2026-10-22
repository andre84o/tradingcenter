"""Research Hub on top of the Test-Robot queue.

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
    get_profile,
    has_next_step,
    is_lab_profile,
    next_step_entry,
    profile_entry,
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
                "strategy_lab_proposal_id": entry.get("strategy_lab_proposal_id"),
                # The last step of a Strategy Lab strategy is its holdout:
                # discovery never saw data or results from that period.
                "holdout": bool(lab and isinstance(step, int) and step == len(TEST_STEPS) - 1),
                "strategy_family": entry["strategy_family"],
                "spec_version": entry["spec_version"],
                "step": step,
                "step_kind": (
                    TEST_STEPS[step]["kind"]
                    if isinstance(step, int) and 0 <= step < len(TEST_STEPS)
                    else None
                ),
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
                "strategy_full_name": name.get("full_name"),
                "strategy_number": name.get("strategy_number"),
                "result": result,
                "ai_proposal": _proposal(entry, proposals.get(entry["id"])),
                "run_now_requested_at": (
                    entry.get("run_now_requested_at")
                    if entry["status"] in RUN_NOW_STATUSES
                    else None
                ),
                "can_remove": entry["status"] in REMOVABLE_STATUSES,
                "deletion": hub_test_deletion(payload, entry, protections),
                "can_reset": entry["status"] in RESETTABLE_STATUSES,
                "can_run_now": entry["status"] in RUN_NOW_STATUSES,
                "can_run_next_step": bool(
                    lab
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
) -> dict[str, Any]:
    """Append step 0 of a profile for one symbol (the robot runs it). A
    Strategy Lab profile must be in ``lab_profiles`` (the built strategies
    the API read from the database). ``added_by`` records who queued it
    (the Research Hub, or the research-only Strategy Lab autopilot)."""
    get_profile(profile, lab_profiles)

    def mutate(payload: dict[str, Any]) -> dict[str, Any]:
        for existing in payload["entries"]:
            if (
                existing.get("profile") == profile
                and existing.get("step") == 0
                and existing.get("symbols") == [symbol]
                and not existing.get("parameter_overrides")
                and existing.get("status") in _ACTIVE_STATUSES
            ):
                raise HubQueueConflict(
                    f"{profile} {symbol} step 0 is already {existing['status']} "
                    f"({existing['id']})"
                )
        entry = profile_entry(
            profile,
            symbol=symbol,
            existing_ids={e["id"] for e in payload["entries"]},
            lab_profiles=lab_profiles,
        )
        entry["added_at"] = now_iso()
        entry["added_by"] = added_by
        payload["entries"].append(entry)
        return dict(entry)

    return queue.update(mutate)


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
        entry.setdefault("run_now_requested_at", now_iso())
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


def check_rerun_possible(parent: dict[str, Any] | None) -> None:
    if parent is not None and parent.get("profile") and not has_next_step(int(parent["step"])):
        raise HubQueueConflict(
            f"{parent['id']} is on the last test step; there is no unused "
            "period for a rerun"
        )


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


__all__ = [
    "HubQueueConflict",
    "QueueError",
    "ResearchProfileError",
    "add_next_step",
    "add_profile_test",
    "check_rerun_possible",
    "delete_test",
    "hub_test_deletion",
    "hub_test_reason",
    "parent_entry",
    "queue_approved_rerun",
    "queue_jobs",
    "remove_job",
    "request_run_now",
    "reset_job",
]
