"""Strategy Lab autopilot: the research-only path without operator clicks.

With ``STRATEGY_LAB_AUTOPILOT_ENABLED`` (default off; turning it off pauses
everything below at once) the nightly Research Test-Robot runs the ordinary
research steps itself:

1. **Approve and build.** A ``proposed`` proposal that passed every
   deterministic check at discovery, mandatory trading thesis included
   (``autopilot_eligible``), is approved by the autopilot (``approval_mode =
   'autopilot'``, event ``auto_approved``) and built with the same builder
   as an operator approval (``strategy_lab_proposals.build_proposal``):
   frozen ``research_rule_spec_v1`` candidates, or the Capability Center
   when a capability is missing. Code work then still needs the operator
   ("Godkänn kodarbete" only records a decision; nothing writes code). At
   most ``STRATEGY_LAB_AUTOPILOT_MAX_BUILDS_PER_RUN`` per run.
2. **Queue the first test.** Every built timeframe and testable symbol of a
   thesis-bearing ``ready_for_test`` proposal gets a validation batch
   (Research Validation v2: every block in order, the holdout last, or no
   holdout when the idea's chain already looked at it) in the Test-Robot
   queue (``research_hub_queue.add_profile_test``, ``added_by =
   strategy-lab-autopilot``), once: the queue lock refuses duplicates, and
   an ``auto_test_queued`` event per profile and symbol means a test the
   operator removed is not queued again. At most
   ``STRATEGY_LAB_AUTOPILOT_MAX_PENDING_TESTS`` autopilot tests (a batch
   counts as one) wait at once.
3. **Continue a promising strategy** (legacy step entries only; a batch
   runs all its blocks by itself). When Research Learning
   (``strategy_lab_learning``) judged a finished step ``promising`` against
   the thesis's falsification criterion, the unchanged frozen spec is
   queued on the next step (``add_next_step``). A falsified or
   insufficient result stops there. The holdout step is queued only when
   no test of the same idea (chain, ``research_evidence_status.lab_chains``)
   has touched the holdout yet, so it runs at most once per idea and its
   result can stay ``HOLDOUT_CHAIN_UNSEEN``.
4. **Recover a failed test.** An autopilot test that failed (not one that
   was rejected or skipped for missing data) goes back to pending at most
   ``STRATEGY_LAB_AUTOPILOT_MAX_RETRIES`` times; then it stays failed.

What the autopilot never does: change a frozen spec or a parameter,
write, merge or deploy code, start anything outside the existing queue and
run lock, or touch PAPER, Risk Guard, Champion, promotion, agent genomes or
LIVE. A problem with one proposal or entry is recorded and the others go on.
"""

from __future__ import annotations

from datetime import datetime, timezone
from typing import Any

from app.services.research_evidence_status import entry_is_holdout, lab_chains
from app.services.research_hub_queue import HubQueueConflict, add_next_step, add_profile_test, holdout_allowed
from app.services.research_queue import Queue, QueueError, now_iso
from app.services.research_test_profiles import ResearchProfileError, get_profile, is_batch_entry, is_lab_profile
from app.services.strategy_lab_spec import SPEC_VERSION

AUTOPILOT_VERSION = "strategy-lab-autopilot-v2"
ACTOR = "strategy-lab-autopilot"
NEXT_STEP_ACTOR = ACTOR + "-next-step"
QUEUED_EVENT = "auto_test_queued"
FULL_VALIDATION_EVENT = "auto_full_validation_queued"
# A proposal without a thesis is never auto-approved; left 'proposed' it
# fills one of discovery's open slots for ever. The autopilot rejects it
# after this many days (owner decision 2026-10-27: a self-running chain).
STALE_PROPOSAL_DAYS = 7
_ACTIVE = {"pending", "running"}
_SEEN = {"pending", "running", "completed", "rejected"}


def is_autopilot_entry(entry: dict[str, Any]) -> bool:
    return str(entry.get("added_by") or "").startswith(ACTOR)


def active_tests(payload: dict[str, Any]) -> int:
    """Autopilot tests waiting or running: one per validation batch (its
    blocks are one test) or per legacy step entry."""
    return len({
        e.get("batch_id") if is_batch_entry(e) else e["id"]
        for e in payload["entries"]
        if is_autopilot_entry(e) and e["status"] in _ACTIVE
    })


def eligible(row: dict[str, Any]) -> tuple[bool, str]:
    """Defence in depth before the autopilot approves: the stored proposal
    must still carry a thesis with falsification criteria and a known spec."""
    thesis = row.get("thesis")
    if not isinstance(thesis, dict) or not isinstance(thesis.get("falsification"), dict):
        return False, "no_thesis"
    if not row.get("autopilot_eligible"):
        return False, "not_eligible"
    if (row.get("spec") or {}).get("version") != SPEC_VERSION:
        return False, "unsupported_spec_version"
    if row.get("status") != "proposed":
        return False, f"status_{row.get('status')}"
    return True, "ok"


async def approve_and_build(
    *,
    repository: Any,
    candidate_repository: Any,
    capability_center: Any,
    data_check: Any,
    max_builds: int,
) -> list[dict[str, Any]]:
    """Step 1: approve and build eligible proposals (bounded)."""
    from app.services.strategy_lab_proposals import build_proposal

    outcomes = []
    for row in await repository.autopilot_candidates(limit=max_builds):
        ok, reason = eligible(row)
        if not ok:
            outcomes.append({"proposal_id": str(row["id"]), "status": "skipped", "reason": reason})
            continue
        try:
            approved = await repository.transition(
                proposal_id=row["id"],
                from_statuses=("proposed",),
                to_status="approved",
                event_type="auto_approved",
                actor=ACTOR,
                detail={
                    "autopilot_version": AUTOPILOT_VERSION,
                    "basis": "deterministic checks and trading thesis passed at discovery",
                    "research_only": True,
                    "paper_authority": False,
                    "live_authority": False,
                },
                fields={
                    "decided_at": datetime.now(timezone.utc),
                    "approval_mode": "autopilot",
                    "decision_reason": "research-only autopilot (STRATEGY_LAB_AUTOPILOT_ENABLED)",
                },
            )
            if approved is None:
                # The operator or another process decided first.
                outcomes.append({"proposal_id": str(row["id"]), "status": "skipped", "reason": "already_decided"})
                continue
            built = await build_proposal(
                repository=repository,
                candidate_repository=candidate_repository,
                proposal_id=row["id"],
                actor=ACTOR,
                capability_center=capability_center,
                data_check=data_check,
            )
            outcomes.append({"proposal_id": str(row["id"]), "status": built["status"]})
        except Exception as exc:  # noqa: BLE001 - one proposal never blocks the others
            outcomes.append({"proposal_id": str(row["id"]), "status": "error",
                             "reason": f"{type(exc).__name__}: {exc}"[:300]})
    return outcomes


def _thesis_rows(rows: list[dict[str, Any]]) -> list[dict[str, Any]]:
    return [r for r in rows if r.get("status") == "ready_for_test" and isinstance(r.get("thesis"), dict)]


async def queue_first_tests(
    *,
    queue: Queue,
    repository: Any,
    rows: list[dict[str, Any]],
    max_pending: int,
) -> list[dict[str, Any]]:
    """Step 2: step 0 for every built timeframe and testable symbol, once."""
    from app.services.strategy_lab_proposals import lab_profiles_from

    candidates = _thesis_rows(rows)
    profiles = lab_profiles_from(candidates)
    chains = lab_chains(rows)
    done = {
        (str(e["proposal_id"]), (e.get("detail") or {}).get("profile"), (e.get("detail") or {}).get("symbol"))
        for e in await repository.events_of_type(event_type=QUEUED_EVENT)
        if (e.get("detail") or {}).get("step") == 0
    }
    payload = queue.load()
    pending = active_tests(payload)
    # Any step-0 entry, whatever its status, means this test exists (a
    # failed one is recovered by retry_failed, never duplicated).
    done |= {
        (str(e.get("strategy_lab_proposal_id")), e.get("profile"), (e.get("symbols") or [None])[0])
        for e in payload["entries"] if e.get("step") == 0 and is_lab_profile(e.get("profile"))
    }
    out = []
    for key in sorted(profiles):
        profile = profiles[key]
        pid = str(profile.get("strategy_lab_proposal_id"))
        # One look at the holdout for all symbols of the first test, as
        # "Starta test" decides it (add_profile_tests): this profile's own
        # first test still waiting in the queue is that same test, so
        # queueing BTC/USD is no reason for ETH/USD to skip it. A first test
        # that already ran (or runs) counts as a look.
        current = queue.load()
        holdout = holdout_allowed(
            {**current, "entries": [
                e for e in current["entries"]
                if not (
                    e.get("profile") == key and e.get("status") == "pending"
                    and not e.get("parameter_overrides")
                    and (e.get("step") == 0 or (is_batch_entry(e) and e.get("generation") == 0))
                )
            ]},
            get_profile(key, profiles),
            chains,
        )
        for symbol in profile["symbols"]:
            if (pid, key, symbol) in done:
                continue
            if pending >= max_pending:
                out.append({"profile": key, "symbol": symbol, "status": "deferred", "reason": "pending_test_cap"})
                continue
            try:
                entry = add_profile_test(queue, profile=key, symbol=symbol, lab_profiles=profiles,
                                         added_by=ACTOR, chains=chains, include_holdout=holdout)
            except HubQueueConflict:
                continue  # already queued or tested
            except (ResearchProfileError, QueueError, OSError) as exc:
                out.append({"profile": key, "symbol": symbol, "status": "error", "reason": str(exc)[:300]})
                continue
            pending += 1
            await repository.record_event(
                proposal_id=profile["strategy_lab_proposal_id"], event_type=QUEUED_EVENT, actor=ACTOR,
                detail={"profile": key, "symbol": symbol, "step": 0, "entry_id": entry["id"],
                        "autopilot_version": AUTOPILOT_VERSION},
            )
            out.append({"profile": key, "symbol": symbol, "status": "queued", "entry_id": entry["id"]})
    return out


def _chain_saw_holdout(payload: dict[str, Any], chain: str | None, chains: dict[str, str]) -> bool:
    for entry in payload.get("entries") or []:
        pid = str(entry.get("strategy_lab_proposal_id") or "")
        if chain and chains.get(pid) == chain and entry.get("status") in _SEEN and entry_is_holdout(entry):
            return True
    return False


async def queue_next_steps(
    *,
    queue: Queue,
    repository: Any,
    rows: list[dict[str, Any]],
    max_pending: int,
) -> list[dict[str, Any]]:
    """Step 3: the next period for a finished step judged ``promising``."""
    thesis_ids = {str(r["id"]) for r in _thesis_rows(rows)}
    chains = lab_chains(rows)
    latest: dict[str, dict[str, Any]] = {}
    for learning in await repository.learnings(limit=2000):
        current = latest.get(learning["queue_entry_id"])
        if current is None or learning["created_at"] > current["created_at"]:
            latest[learning["queue_entry_id"]] = learning
    payload = queue.load()
    pending = active_tests(payload)
    out = []
    for entry in list(payload["entries"]):
        pid = str(entry.get("strategy_lab_proposal_id") or "")
        if not is_lab_profile(entry.get("profile")) or pid not in thesis_ids:
            continue
        if is_batch_entry(entry):
            continue  # every block of a validation batch runs automatically
        if entry.get("status") not in ("completed", "rejected") or entry.get("parameter_overrides"):
            continue
        learning = latest.get(entry["id"])
        if learning is None or learning["verdict"] != "promising":
            continue
        if pending >= max_pending:
            out.append({"entry_id": entry["id"], "status": "deferred", "reason": "pending_test_cap"})
            continue
        allow_holdout = not _chain_saw_holdout(payload, chains.get(pid), chains)
        try:
            child = add_next_step(queue, entry["id"], added_by=NEXT_STEP_ACTOR, allow_holdout=allow_holdout)
        except HubQueueConflict:
            continue  # last step, already queued, or the chain saw the holdout
        except (ResearchProfileError, QueueError, OSError) as exc:
            out.append({"entry_id": entry["id"], "status": "error", "reason": str(exc)[:300]})
            continue
        pending += 1
        payload = queue.load()
        await repository.record_event(
            proposal_id=pid, event_type=QUEUED_EVENT, actor=ACTOR,
            detail={"profile": child["profile"], "symbol": child["symbols"][0], "step": child["step"],
                    "entry_id": child["id"], "parent_id": entry["id"], "learning_id": str(learning["id"]),
                    "autopilot_version": AUTOPILOT_VERSION},
        )
        out.append({"entry_id": child["id"], "parent_id": entry["id"], "status": "queued", "step": child["step"]})
    return out


def retry_failed(queue: Queue, *, max_retries: int) -> list[str]:
    """Step 4: an autopilot test that failed goes back to pending, at most
    ``max_retries`` times (checkpoints make the rerun cheap)."""

    def mutate(payload: dict[str, Any]) -> list[str]:
        reset = []
        for entry in payload["entries"]:
            if not is_autopilot_entry(entry) or entry["status"] != "failed":
                continue
            tries = int(entry.get("auto_retries") or 0)
            if tries >= max_retries:
                continue
            entry.update({
                "status": "pending", "reset_at": now_iso(), "error": None, "current_step": None,
                "finished_at": None, "run_now_requested_at": None, "auto_retries": tries + 1,
            })
            reset.append(entry["id"])
        return reset

    return queue.update(mutate)


async def reject_stale_proposals(
    *, repository: Any, rows: list[dict[str, Any]], now: datetime, max_age_days: int = STALE_PROPOSAL_DAYS,
) -> list[dict[str, Any]]:
    """Step 0: free discovery's slots of thesis-less proposals nobody decided."""
    out = []
    for row in rows:
        if row.get("status") != "proposed":
            continue
        thesis = row.get("thesis")
        if isinstance(thesis, dict) and isinstance(thesis.get("falsification"), dict):
            continue
        created = row.get("created_at")
        if not isinstance(created, datetime):
            continue
        if created.tzinfo is None:
            created = created.replace(tzinfo=timezone.utc)
        if (now - created).days < max_age_days:
            continue
        done = await repository.transition(
            proposal_id=row["id"], from_statuses=("proposed",), to_status="rejected",
            event_type="rejected", actor=ACTOR,
            detail={"autopilot_version": AUTOPILOT_VERSION, "reason": "no_thesis_after_%d_days" % max_age_days},
            fields={"decided_at": now, "approval_mode": "autopilot",
                    "decision_reason": "autopilot: no trading thesis, never auto-approvable"},
        )
        out.append({"proposal_id": str(row["id"]), "status": "rejected" if done else "already_decided"})
    return out


def _built_candidate_ids(rows: list[dict[str, Any]]) -> list[str]:
    ids: list[str] = []
    for row in rows:
        if row.get("status") != "ready_for_test" or not isinstance(row.get("thesis"), dict):
            continue
        for built in (row.get("build") or {}).get("candidates") or []:
            if built.get("candidate_id"):
                ids.append(str(built["candidate_id"]))
    return ids


async def queue_full_validations(
    *,
    queue: Queue,
    repository: Any,
    candidate_repository: Any,
    rows: list[dict[str, Any]],
    settings: Any,
    max_pending: int,
) -> list[dict[str, Any]]:
    """Step 5: the full candidate validation of every autopilot strategy
    whose newest Research Hub generation passed on BTC/USD and ETH/USD,
    exactly as "Kör full validering" would queue it (same refusals, same
    entry, requested by the autopilot)."""
    from uuid import UUID

    from app.services.full_candidate_validation import (
        candidate_batches,
        full_validation_entry,
        full_validation_refusals,
        paper_compatibility_of,
    )
    from app.services.research_hub_queue import add_full_validation
    from app.services.research_validation_batches import batch_entries, batch_summary

    payload = queue.load()
    entries = payload.get("entries") or []
    summaries = [batch_summary(group, settings=settings) for group in batch_entries(payload).values()]
    pending = active_tests(payload)
    out = []
    for candidate_id in _built_candidate_ids(rows):
        row = await candidate_repository.get_candidate(candidate_id=UUID(candidate_id))
        if row is None:
            continue
        batches = candidate_batches(summaries, candidate_id)
        refusals = full_validation_refusals(
            candidate=row, batches=batches, entries=entries,
            paper_compatibility=paper_compatibility_of(row),
        )
        if refusals:
            continue
        if pending >= max_pending:
            out.append({"candidate_id": candidate_id, "status": "deferred", "reason": "pending_test_cap"})
            continue
        entry = full_validation_entry(
            candidate_id=candidate_id, batches=batches,
            existing_ids={e["id"] for e in entries},
            start=settings.research_validation_start_date, end=settings.research_validation_end_date,
            requested_by=ACTOR, now=now_iso(),
        )
        try:
            added = add_full_validation(queue, entry)
        except HubQueueConflict:
            continue
        except (QueueError, OSError) as exc:
            out.append({"candidate_id": candidate_id, "status": "error", "reason": str(exc)[:300]})
            continue
        pending += 1
        entries = [*entries, added]
        proposal_id = next(
            (r["id"] for r in rows if candidate_id in _built_candidate_ids([r])), None
        )
        if proposal_id is not None:
            await repository.record_event(
                proposal_id=proposal_id, event_type=FULL_VALIDATION_EVENT, actor=ACTOR,
                detail={"candidate_id": candidate_id, "entry_id": added["id"],
                        "autopilot_version": AUTOPILOT_VERSION},
            )
        out.append({"candidate_id": candidate_id, "status": "queued", "entry_id": added["id"]})
    return out


async def run_autopilot(
    *,
    settings: Any,
    queue: Queue,
    repository: Any,
    candidate_repository: Any,
    capability_center: Any,
    data_check: Any,
    build: bool = True,
) -> dict[str, Any]:
    """One autopilot pass (steps 0-5). ``build=False`` after a single test
    (only the queue steps)."""
    if not settings.strategy_lab_autopilot_enabled:
        return {"status": "disabled", "reason": "STRATEGY_LAB_AUTOPILOT_ENABLED is false"}
    outcome: dict[str, Any] = {"status": "completed", "version": AUTOPILOT_VERSION}
    errors = []
    max_pending = int(settings.strategy_lab_autopilot_max_pending_tests)
    if build:
        try:
            outcome["stale_rejected"] = await reject_stale_proposals(
                repository=repository, rows=await repository.list(limit=500),
                now=datetime.now(timezone.utc),
            )
        except Exception as exc:  # noqa: BLE001
            errors.append(f"stale: {type(exc).__name__}: {exc}"[:300])
        try:
            outcome["builds"] = await approve_and_build(
                repository=repository, candidate_repository=candidate_repository,
                capability_center=capability_center, data_check=data_check,
                max_builds=int(settings.strategy_lab_autopilot_max_builds_per_run),
            )
        except Exception as exc:  # noqa: BLE001
            errors.append(f"build: {type(exc).__name__}: {exc}"[:300])
    try:
        outcome["retried"] = retry_failed(queue, max_retries=int(settings.strategy_lab_autopilot_max_retries))
    except Exception as exc:  # noqa: BLE001
        errors.append(f"retry: {type(exc).__name__}: {exc}"[:300])
    try:
        rows = await repository.list(limit=500)
        outcome["next_steps"] = await queue_next_steps(
            queue=queue, repository=repository, rows=rows, max_pending=max_pending,
        )
        outcome["first_tests"] = await queue_first_tests(
            queue=queue, repository=repository, rows=rows, max_pending=max_pending,
        )
        outcome["full_validations"] = await queue_full_validations(
            queue=queue, repository=repository, candidate_repository=candidate_repository,
            rows=rows, settings=settings, max_pending=max_pending,
        )
    except Exception as exc:  # noqa: BLE001
        errors.append(f"queue: {type(exc).__name__}: {exc}"[:300])
    if errors:
        # Never reported as a clean pass when a step failed.
        outcome["status"] = "partial"
        outcome["errors"] = errors
    return outcome


__all__ = [
    "ACTOR",
    "AUTOPILOT_VERSION",
    "approve_and_build",
    "eligible",
    "is_autopilot_entry",
    "queue_first_tests",
    "queue_full_validations",
    "queue_next_steps",
    "reject_stale_proposals",
    "retry_failed",
    "run_autopilot",
]
