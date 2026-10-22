"""Operator deletions from the dashboard (docs/deletion.md, migration 102).

One shared way to delete research-side items: every list item carries a
``deletion`` decision (``{"allowed": bool, "reason": code | None}``), the
delete endpoint re-checks inside the deleting transaction and answers 409
with the reason when the item became protected in between, and every
deletion writes one ``operator_deletions`` row in the same transaction.

Only research rows are ever deleted here: research sources (with their jobs,
segments, frames and analyses), strategy candidates in a non-protected state
with their research experiments, and Research Hub queue entries. Nothing in
PAPER/LIVE, Risk Guard, orders, fills, positions, agents, activation,
Challengers, strategy versions, Champion history, PAPER Shadow or Promotion
Gate is touched: a candidate referenced by any of them is protected, and
their ``on delete restrict`` foreign keys would refuse the delete anyway.
``ai_usage`` rows stay (``research_job_id`` becomes NULL by its FK).
"""

from __future__ import annotations

from contextlib import asynccontextmanager
from typing import Any, AsyncIterator, Callable, Iterable
from uuid import UUID

from psycopg import AsyncConnection
from psycopg import errors as pg_errors
from psycopg.rows import dict_row
from psycopg.types.json import Jsonb

# Reason codes (docs/deletion.md, translated in the UI under
# common.delete.reasons).
RUNNING = "running"
IN_VALIDATION = "in_validation"
VALIDATED = "validated"
IS_CHALLENGER = "is_challenger"
IS_CHAMPION = "is_champion"
HAS_DEPENDENT_TESTS = "has_dependent_tests"
NOT_OWNER = "not_owner"

# Strongest first: when several apply, the item reports the first.
REASONS = (
    NOT_OWNER,
    IS_CHAMPION,
    IS_CHALLENGER,
    VALIDATED,
    IN_VALIDATION,
    RUNNING,
    HAS_DEPENDENT_TESTS,
)

MESSAGES = {
    RUNNING: "The job or test is running or queued.",
    IN_VALIDATION: "A strategy from it is being validated.",
    VALIDATED: "A strategy from it is validated.",
    IS_CHALLENGER: "It is, or produced, a Challenger.",
    IS_CHAMPION: "It is, or produced, a promoted or Champion strategy.",
    HAS_DEPENDENT_TESTS: "Later test steps or results depend on it.",
    NOT_OWNER: "It belongs to another user.",
}

RESOURCE_RESEARCH_SOURCE = "research_source"
RESOURCE_RESEARCH_HUB_TEST = "research_hub_test"
RESOURCE_STRATEGY_CANDIDATE = "strategy_candidate"
RESOURCE_STRATEGY_LAB_PROPOSAL = "strategy_lab_proposal"
RESOURCE_TYPES = (
    RESOURCE_RESEARCH_SOURCE,
    RESOURCE_RESEARCH_HUB_TEST,
    RESOURCE_STRATEGY_CANDIDATE,
    RESOURCE_STRATEGY_LAB_PROPOSAL,
)

# strategy_candidates.status -> the protection it means.
CANDIDATE_STATUS_REASONS = {
    "queued_backtest": IN_VALIDATION,
    "backtesting": IN_VALIDATION,
    "walk_forward": IN_VALIDATION,
    "validated": VALIDATED,
    "challenger": IS_CHALLENGER,
    "promoted": IS_CHAMPION,
}
DELETABLE_CANDIDATE_STATUSES = frozenset(
    {"draft", "rejected", "needs_feature", "archived"}
)
# Research Hub entries that wait for or hold the Test-Robot.
ACTIVE_HUB_STATUSES = frozenset({"pending", "running"})
# research_jobs statuses after which no worker touches the job again.
FINISHED_JOB_STATUSES = ("completed", "failed")


class DeletionBlocked(Exception):
    """The item may not be deleted (mapped to 409 in main.py)."""

    def __init__(self, reason: str, message: str | None = None) -> None:
        if reason not in REASONS:
            raise ValueError(f"unknown deletion reason {reason}")
        self.reason = reason
        self.message = message or MESSAGES[reason]
        super().__init__(f"{reason}: {self.message}")

    def detail(self) -> dict[str, str]:
        return {"reason": self.reason, "message": self.message}


class DeletionNotFound(LookupError):
    """Unknown item (mapped to 404)."""


def decision(reason: str | None) -> dict[str, Any]:
    """The ``deletion`` field of a list item."""
    return {"allowed": reason is None, "reason": reason}


def undecided() -> dict[str, Any]:
    """The decision could not be read (database unavailable): no button."""
    return {"allowed": False, "reason": None}


def strongest(reasons: Iterable[str | None]) -> str | None:
    present = {r for r in reasons if r}
    for reason in REASONS:
        if reason in present:
            return reason
    return None


def deleted_response(resource_type: str, resource_id: str) -> dict[str, Any]:
    return {"deleted": True, "resource_type": resource_type, "resource_id": resource_id}


# ---- candidates ---------------------------------------------------------

def candidate_protection(row: dict[str, Any]) -> str | None:
    """Protection that comes from the candidate itself: its status, a
    Challenger / strategy version built from it, or a Champion / PAPER
    Shadow / PAPER activation of that version."""
    if row.get("has_champion"):
        return IS_CHAMPION
    if row.get("has_challenger") or row.get("has_strategy_version"):
        return IS_CHALLENGER
    return CANDIDATE_STATUS_REASONS.get(str(row.get("status") or ""))


def candidate_reason(
    row: dict[str, Any],
    *,
    active_hub_candidates: set[str] | None = None,
) -> str | None:
    """Why this candidate cannot be deleted with its experiments, or None.

    Besides the protection: a Research Hub test that waits for or runs it
    (``running``), and rows that would break or lose evidence when it is
    deleted (``has_dependent_tests``): a Closed Learning evolution run of
    it, an experiment of it that a learning run, Challenger, data-usage
    ledger or historical hypothesis refers to, or a Strategy Lab proposal
    whose build lists it (the Research Hub profile of that proposal).
    ``active_hub_candidates`` None means the queue could not be read:
    fail closed with ``running``.
    """
    protection = candidate_protection(row)
    if protection:
        return protection
    candidate_id = str(row["id"])
    if active_hub_candidates is None or candidate_id in active_hub_candidates:
        return RUNNING
    if (
        row.get("has_evolution_run")
        or row.get("experiment_referenced")
        or row.get("lab_built")
    ):
        return HAS_DEPENDENT_TESTS
    if str(row.get("status") or "") not in DELETABLE_CANDIDATE_STATUSES:
        return HAS_DEPENDENT_TESTS  # unknown status: fail closed
    return None


def hub_entry_candidate_ids(entry: dict[str, Any]) -> list[str]:
    """Candidates a queue entry tests or produced (entry and result)."""
    result = entry.get("result") if isinstance(entry.get("result"), dict) else {}
    ids = []
    for value in (entry.get("candidate_id"), result.get("candidate_id")):
        text = str(value).strip() if value else ""
        if text and text not in ids:
            ids.append(text)
    return ids


def active_hub_candidate_ids(entries: Iterable[dict[str, Any]]) -> set[str]:
    return {
        candidate_id
        for entry in entries
        if entry.get("status") in ACTIVE_HUB_STATUSES
        for candidate_id in hub_entry_candidate_ids(entry)
    }


def uuid_strings(values: Iterable[Any]) -> list[str]:
    out = []
    for value in values:
        try:
            out.append(str(UUID(str(value))))
        except (TypeError, ValueError):
            continue
    return out


# ---- research sources ----------------------------------------------------

def source_reason(
    state: dict[str, Any],
    *,
    owner_user_id: UUID | str,
    candidate_reasons: Iterable[str | None],
) -> str | None:
    """Why this research source cannot be deleted, or None.

    ``running``: a job not completed/failed or with a live lease, a running
    rule review with a live lease, a queued re-extraction, or a document
    section analysis holding a cost reservation. Then the strongest reason
    of its candidates (each must be deletable with its experiments).
    """
    if str(state.get("owner_user_id")) != str(owner_user_id):
        return NOT_OWNER
    running = (
        state.get("job_running")
        or state.get("review_running")
        or state.get("reextraction_queued")
        or state.get("analysis_reserved")
    )
    return strongest([*candidate_reasons, RUNNING if running else None])


_CANDIDATE_STATE_SQL = """
select
  c.id, c.status, c.title, c.lineage, c.origin_type,
  c.research_source_id, c.full_name, c.strategy_number,
  exists (
    select 1 from public.challengers h where h.source_candidate_id = c.id
  ) as has_challenger,
  exists (
    select 1 from public.strategy_versions sv
     where sv.source_candidate_id = c.id
  ) as has_strategy_version,
  (
    exists (
      select 1
        from public.strategy_versions sv
        join public.champion_history ch
          on ch.strategy_version_id = sv.id
          or ch.previous_champion_version_id = sv.id
       where sv.source_candidate_id = c.id
    )
    or exists (
      select 1
        from public.challengers h
        join public.champion_history ch on ch.challenger_id = h.id
       where h.source_candidate_id = c.id
    )
    or exists (
      select 1
        from public.challengers h
        join public.paper_shadow_runs p on p.challenger_id = h.id
       where h.source_candidate_id = c.id
    )
    or exists (
      select 1
        from public.strategy_versions sv
        join public.paper_strategy_activations a
          on a.strategy_version_id = sv.id
       where sv.source_candidate_id = c.id
    )
  ) as has_champion,
  exists (
    select 1 from public.closed_learning_evolution_runs r
     where r.source_candidate_id = c.id
  ) as has_evolution_run,
  exists (
    select 1
      from public.research_experiments e
     where e.candidate_id = c.id
       and (
         exists (select 1 from public.challenger_research_experiments x
                  where x.research_experiment_id = e.id)
         or exists (select 1 from public.learning_analysis_runs l
                     where l.research_experiment_id = e.id)
         or exists (select 1 from public.research_data_usage u
                     where u.experiment_id = e.id)
         or exists (select 1 from public.historical_research_hypotheses hh
                     where hh.source_experiment_id = e.id)
         or exists (select 1 from public.historical_research_candidate_precommits pc
                     where pc.source_experiment_id = e.id)
       )
  ) as experiment_referenced,
  exists (
    select 1
      from public.strategy_lab_proposals p
      cross join lateral jsonb_array_elements(
        case when jsonb_typeof(p.build -> 'candidates') = 'array'
             then p.build -> 'candidates' else '[]'::jsonb end
      ) b
     where b ->> 'candidate_id' = c.id::text
  ) as lab_built,
  (select count(*)::integer from public.research_experiments e
    where e.candidate_id = c.id) as experiment_count
from public.strategy_candidates c
where c.id = any(%s::uuid[])
"""

_SOURCE_STATE_SQL = """
select
  s.id, s.owner_user_id, s.source_type, s.original_filename, s.title,
  s.status, s.storage_key,
  (
    coalesce(s.metadata -> 'rule_review_state' ->> 'status', '') = 'running'
    and coalesce(
          (s.metadata -> 'rule_review_state' ->> 'lease_until')::timestamptz,
          'epoch'::timestamptz
        ) > now()
  ) as review_running,
  exists (
    select 1 from public.research_jobs j
     where j.source_id = s.id
       and (j.status <> all(%s::text[])
            or coalesce(j.lease_until, 'epoch'::timestamptz) > now())
  ) as job_running,
  exists (
    select 1 from public.research_source_reextractions r
     where r.research_source_id = s.id and r.status = 'queued'
  ) as reextraction_queued,
  exists (
    select 1 from public.research_document_section_analyses a
     where a.source_id = s.id
       and (a.status = 'reserved' or a.reserved_cost_usd > 0)
  ) as analysis_reserved
from public.research_sources s
where s.id = any(%s::uuid[])
"""


async def write_audit(
    cur: Any,
    *,
    resource_type: str,
    resource_id: str,
    deleted_by: UUID | str | None,
    summary: dict[str, Any],
) -> dict[str, Any]:
    """One ``operator_deletions`` row, in the caller's transaction."""
    if resource_type not in RESOURCE_TYPES:
        raise ValueError(f"unknown resource type {resource_type}")
    await cur.execute(
        """
        insert into public.operator_deletions
          (resource_type, resource_id, deleted_by, summary)
        values (%s, %s, %s, %s)
        returning id, deleted_at
        """,
        (
            resource_type,
            str(resource_id),
            str(deleted_by) if deleted_by else None,
            Jsonb(summary),
        ),
    )
    return dict(await cur.fetchone())


async def _lock_nowait(cur: Any, sql: str, params: tuple) -> list[dict[str, Any]]:
    """``select ... for update nowait``: a row another transaction holds
    (a worker claiming or updating it) means the item is in use."""
    try:
        await cur.execute(sql + " for update nowait", params)
    except pg_errors.LockNotAvailable as exc:
        raise DeletionBlocked(RUNNING) from exc
    return [dict(r) for r in await cur.fetchall()]


class PostgresOperatorDeletionRepository:
    """Deletability and deletion of research-side items (Postgres only)."""

    def __init__(self, *, database_url: str) -> None:
        if not database_url:
            raise ValueError("DATABASE_URL is required for operator deletions")
        self.database_url = database_url

    @asynccontextmanager
    async def _connection(self) -> AsyncIterator[AsyncConnection]:
        conn = await AsyncConnection.connect(self.database_url, row_factory=dict_row)
        try:
            yield conn
            await conn.commit()
        except BaseException:
            await conn.rollback()
            raise
        finally:
            await conn.close()

    # ---- reads ------------------------------------------------------------

    @staticmethod
    async def _candidate_states(cur: Any, candidate_ids: list[str], *, lock: bool) -> list[dict[str, Any]]:
        if not candidate_ids:
            return []
        if lock:
            # Lock the candidate rows first (plain select), then read the
            # state: FOR UPDATE cannot be combined with the aggregates.
            await _lock_nowait(
                cur,
                "select id from public.strategy_candidates where id = any(%s::uuid[])",
                (candidate_ids,),
            )
        await cur.execute(_CANDIDATE_STATE_SQL, (candidate_ids,))
        return [dict(r) for r in await cur.fetchall()]

    async def candidate_states(self, *, candidate_ids: Iterable[Any]) -> dict[str, dict[str, Any]]:
        ids = uuid_strings(candidate_ids)
        if not ids:
            return {}
        async with self._connection() as conn:
            async with conn.cursor() as cur:
                rows = await self._candidate_states(cur, ids, lock=False)
        return {str(r["id"]): r for r in rows}

    async def candidate_protections(self, *, candidate_ids: Iterable[Any]) -> dict[str, str | None]:
        """candidate id -> protection (Research Hub tests use only this)."""
        states = await self.candidate_states(candidate_ids=candidate_ids)
        return {cid: candidate_protection(row) for cid, row in states.items()}

    async def candidate_deletions(
        self,
        *,
        candidate_ids: Iterable[Any],
        active_hub_candidates: set[str] | None,
    ) -> dict[str, dict[str, Any]]:
        states = await self.candidate_states(candidate_ids=candidate_ids)
        return {
            cid: decision(candidate_reason(row, active_hub_candidates=active_hub_candidates))
            for cid, row in states.items()
        }

    async def source_deletions(
        self,
        *,
        owner_user_id: UUID,
        source_ids: Iterable[Any],
    ) -> dict[str, dict[str, Any]]:
        ids = uuid_strings(source_ids)
        if not ids:
            return {}
        async with self._connection() as conn:
            async with conn.cursor() as cur:
                await cur.execute(_SOURCE_STATE_SQL, (list(FINISHED_JOB_STATUSES), ids))
                states = [dict(r) for r in await cur.fetchall()]
                await cur.execute(
                    "select id, research_source_id from public.strategy_candidates "
                    "where research_source_id = any(%s::uuid[])",
                    (ids,),
                )
                links = [dict(r) for r in await cur.fetchall()]
                candidates = await self._candidate_states(
                    cur, [str(r["id"]) for r in links], lock=False
                )
        reasons = {
            str(c["id"]): candidate_reason(c, active_hub_candidates=set()) for c in candidates
        }
        by_source: dict[str, list[str | None]] = {}
        for link in links:
            by_source.setdefault(str(link["research_source_id"]), []).append(
                reasons.get(str(link["id"]))
            )
        return {
            str(s["id"]): decision(
                source_reason(
                    s,
                    owner_user_id=owner_user_id,
                    candidate_reasons=by_source.get(str(s["id"]), []),
                )
            )
            for s in states
        }

    # ---- deletes ----------------------------------------------------------

    @staticmethod
    async def _delete_candidates(cur: Any, candidate_ids: list[str]) -> dict[str, int]:
        """Delete candidates and their experiments. Experiments cascade to
        windows, Research Hub cards and explanations; candidates cascade to
        checkpoints, feature gaps, diagnoses, counterfactuals, entry
        backfills/rankings and capability gap events (their FKs)."""
        if not candidate_ids:
            return {"experiments": 0, "candidates": 0}
        await cur.execute(
            "delete from public.research_experiments where candidate_id = any(%s::uuid[])",
            (candidate_ids,),
        )
        experiments = cur.rowcount
        await cur.execute(
            "delete from public.strategy_candidates where id = any(%s::uuid[])",
            (candidate_ids,),
        )
        return {"experiments": experiments, "candidates": cur.rowcount}

    async def delete_research_source(
        self,
        *,
        owner_user_id: UUID,
        source_id: UUID,
        deleted_by: UUID | None,
    ) -> dict[str, Any]:
        """Re-check and delete one source in one transaction; returns the
        audit summary (with ``storage_key`` for the file cleanup the caller
        runs after this returned, i.e. after commit)."""
        sid = str(source_id)
        suid = UUID(sid)
        async with self._connection() as conn:
            async with conn.cursor() as cur:
                # Jobs first (workers lock jobs, then touch the source).
                await _lock_nowait(
                    cur, "select id from public.research_jobs where source_id = %s", (suid,)
                )
                rows = await _lock_nowait(
                    cur, "select id from public.research_sources where id = %s", (suid,)
                )
                if not rows:
                    raise DeletionNotFound(sid)
                await cur.execute(_SOURCE_STATE_SQL, (list(FINISHED_JOB_STATUSES), [sid]))
                state = dict(await cur.fetchone())
                await cur.execute(
                    "select id from public.strategy_candidates where research_source_id = %s",
                    (suid,),
                )
                candidate_ids = [str(r["id"]) for r in await cur.fetchall()]
                candidates = await self._candidate_states(cur, candidate_ids, lock=True)
                reason = source_reason(
                    state,
                    owner_user_id=owner_user_id,
                    candidate_reasons=[
                        candidate_reason(c, active_hub_candidates=set()) for c in candidates
                    ],
                )
                if reason:
                    raise DeletionBlocked(reason)
                counts = {}
                for key, sql in (
                    ("jobs", "select count(*)::integer as n from public.research_jobs where source_id = %s"),
                    ("segments", "select count(*)::integer as n from public.research_segments where source_id = %s"),
                    ("frames", "select count(*)::integer as n from public.research_frames where source_id = %s"),
                    ("section_analyses", "select count(*)::integer as n from public.research_document_section_analyses where source_id = %s"),
                ):
                    await cur.execute(sql, (suid,))
                    counts[key] = int((await cur.fetchone())["n"])
                deleted = await self._delete_candidates(cur, candidate_ids)
                await cur.execute("delete from public.research_sources where id = %s", (suid,))
                summary = {
                    "filename": state.get("original_filename"),
                    "title": state.get("title"),
                    "source_type": state.get("source_type"),
                    "status": state.get("status"),
                    "storage_key": state.get("storage_key"),
                    "counts": {**counts, **deleted},
                    "candidate_ids": candidate_ids,
                }
                await write_audit(
                    cur,
                    resource_type=RESOURCE_RESEARCH_SOURCE,
                    resource_id=sid,
                    deleted_by=deleted_by,
                    summary=summary,
                )
        return summary

    async def delete_strategy_candidate(
        self,
        *,
        candidate_id: UUID,
        deleted_by: UUID | None,
        active_hub_candidates: set[str] | None,
    ) -> dict[str, Any]:
        cid = str(candidate_id)
        async with self._connection() as conn:
            async with conn.cursor() as cur:
                states = await self._candidate_states(cur, [cid], lock=True)
                if not states:
                    raise DeletionNotFound(cid)
                state = states[0]
                reason = candidate_reason(state, active_hub_candidates=active_hub_candidates)
                if reason:
                    raise DeletionBlocked(reason)
                deleted = await self._delete_candidates(cur, [cid])
                summary = {
                    "title": state.get("title"),
                    "full_name": state.get("full_name"),
                    "strategy_number": state.get("strategy_number"),
                    "status": state.get("status"),
                    "lineage": state.get("lineage"),
                    "origin_type": state.get("origin_type"),
                    "research_source_id": (
                        str(state["research_source_id"]) if state.get("research_source_id") else None
                    ),
                    "counts": deleted,
                }
                await write_audit(
                    cur,
                    resource_type=RESOURCE_STRATEGY_CANDIDATE,
                    resource_id=cid,
                    deleted_by=deleted_by,
                    summary=summary,
                )
        return summary

    async def delete_hub_test(
        self,
        *,
        entry_id: str,
        candidate_ids: list[str],
        deleted_by: UUID | None,
        remove: Callable[[dict[str, str | None]], dict[str, Any]],
    ) -> dict[str, Any]:
        """Lock the entry's candidates, then ``remove`` (the queue's own
        locked update, which re-checks the entry with these protections)
        and the audit row, then commit. The queue file is written before
        the commit; a failed commit after that is the only window in which
        an entry is gone without its audit row."""
        ids = uuid_strings(candidate_ids)
        async with self._connection() as conn:
            async with conn.cursor() as cur:
                states = await self._candidate_states(cur, ids, lock=True)
                protections = {str(r["id"]): candidate_protection(r) for r in states}
                for cid in ids:
                    protections.setdefault(cid, None)  # deleted candidate: no protection
                removed = remove(protections)
                result = removed.get("result") if isinstance(removed.get("result"), dict) else {}
                summary = {
                    "profile": removed.get("profile"),
                    "strategy_family": removed.get("strategy_family"),
                    "symbols": removed.get("symbols"),
                    "step": removed.get("step"),
                    "status": removed.get("status"),
                    "test_period": removed.get("test_period"),
                    "candidate_id": result.get("candidate_id") or removed.get("candidate_id"),
                }
                await write_audit(
                    cur,
                    resource_type=RESOURCE_RESEARCH_HUB_TEST,
                    resource_id=entry_id,
                    deleted_by=deleted_by,
                    summary=summary,
                )
        return summary


__all__ = [
    "DeletionBlocked",
    "DeletionNotFound",
    "PostgresOperatorDeletionRepository",
    "REASONS",
    "active_hub_candidate_ids",
    "candidate_protection",
    "candidate_reason",
    "decision",
    "deleted_response",
    "hub_entry_candidate_ids",
    "source_reason",
    "strongest",
    "undecided",
    "write_audit",
]
