"""Archive a Strategy Lab strategy (2026-10-24, operator request).

Archiving hides a strategy that does not work from the strategy library
without deleting anything: its runs, batches, learnings and Knowledge Bank
items stay (a failed idea is evidence too), and "Återställ" brings it back
with the status it had. It sets ``strategy_candidates.status = 'archived'``
(an allowed status since migration 033) and records the previous status,
who and when under ``validation_summary.archive``; restoring puts the status
back and keeps the decision in ``validation_summary.archive_history``.

Refused, re-checked in the archiving transaction: a Challenger, a promoted
candidate or one with a Strategy Version (they belong to PAPER Shadow and
Promotion Gate), a strategy with an active Research Hub test or full
validation, and one already archived. No PAPER, Risk Guard or LIVE state
changes.
"""
from __future__ import annotations

from contextlib import asynccontextmanager
from datetime import datetime, timezone
from typing import Any, AsyncIterator
from uuid import UUID

from psycopg import AsyncConnection
from psycopg.rows import dict_row
from psycopg.types.json import Jsonb

ARCHIVE_VERSION = "strategy-archive-v1"


class ArchiveRefused(ValueError):
    def __init__(self, reason: str) -> None:
        super().__init__(reason)
        self.reason = reason


def archive_refusal(
    *,
    status: str | None,
    has_challenger: bool,
    has_strategy_version: bool,
    test_active: bool,
) -> str | None:
    """Why a strategy may not be archived now (None when it may)."""
    if status == "archived":
        return "already_archived"
    if status in ("challenger", "promoted") or has_challenger or has_strategy_version:
        return "is_challenger"
    if test_active:
        return "test_running"
    return None


def archived_summary(
    summary: dict[str, Any] | None, *, previous_status: str, actor: str, now: datetime
) -> dict[str, Any]:
    return {
        **(summary or {}),
        "archive": {
            "version": ARCHIVE_VERSION,
            "previous_status": previous_status,
            "archived_by": actor,
            "archived_at": now.isoformat(),
        },
    }


def restored(summary: dict[str, Any] | None, *, actor: str, now: datetime) -> tuple[str, dict[str, Any]]:
    """The status to restore and the summary without the archive record
    (kept in ``archive_history``)."""
    summary = dict(summary or {})
    record = summary.pop("archive", None) or {}
    previous = str(record.get("previous_status") or "draft")
    if previous == "archived":
        previous = "draft"
    history = list(summary.get("archive_history") or [])
    history.append({**record, "restored_by": actor, "restored_at": now.isoformat()})
    summary["archive_history"] = history
    return previous, summary


_STATE_SQL = """
select c.status, c.validation_summary,
       exists (select 1 from public.challengers h where h.source_candidate_id = c.id) as has_challenger,
       exists (select 1 from public.strategy_versions sv where sv.source_candidate_id = c.id) as has_strategy_version
  from public.strategy_candidates c
 where c.id = %s
   for update of c
"""


class PostgresStrategyArchive:
    def __init__(self, *, database_url: str) -> None:
        if not database_url:
            raise ValueError("DATABASE_URL is required")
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

    async def hidden_ids(self, candidate_ids: list[str]) -> set[str]:
        """The ones among ``candidate_ids`` that are archived or deleted (no
        row any more): the Research Hub leaves such a Strategy Lab strategy
        out of its picker."""
        if not candidate_ids:
            return set()
        async with self._connection() as conn:
            async with conn.cursor() as cur:
                await cur.execute(
                    "select id::text as id from public.strategy_candidates"
                    " where id = any(%s::uuid[]) and status <> 'archived'",
                    (candidate_ids,),
                )
                kept = {row["id"] for row in await cur.fetchall()}
        return set(candidate_ids) - kept

    async def archive(
        self, *, candidate_id: UUID, actor: str, active_test_candidates: set[str]
    ) -> dict[str, Any]:
        now = datetime.now(timezone.utc)
        async with self._connection() as conn:
            async with conn.cursor() as cur:
                await cur.execute(_STATE_SQL, (candidate_id,))
                row = await cur.fetchone()
                if row is None:
                    raise LookupError("Strategy not found")
                reason = archive_refusal(
                    status=row["status"],
                    has_challenger=bool(row["has_challenger"]),
                    has_strategy_version=bool(row["has_strategy_version"]),
                    test_active=str(candidate_id) in active_test_candidates,
                )
                if reason:
                    raise ArchiveRefused(reason)
                await cur.execute(
                    """
                    update public.strategy_candidates
                       set status = 'archived', validation_summary = %s, updated_at = now()
                     where id = %s
                    """,
                    (
                        Jsonb(archived_summary(
                            row["validation_summary"], previous_status=str(row["status"]),
                            actor=actor, now=now,
                        )),
                        candidate_id,
                    ),
                )
        return {"candidate_id": str(candidate_id), "status": "archived", "previous_status": row["status"]}

    async def unarchive(self, *, candidate_id: UUID, actor: str) -> dict[str, Any]:
        now = datetime.now(timezone.utc)
        async with self._connection() as conn:
            async with conn.cursor() as cur:
                await cur.execute(_STATE_SQL, (candidate_id,))
                row = await cur.fetchone()
                if row is None:
                    raise LookupError("Strategy not found")
                if row["status"] != "archived":
                    raise ArchiveRefused("not_archived")
                status, summary = restored(row["validation_summary"], actor=actor, now=now)
                await cur.execute(
                    """
                    update public.strategy_candidates
                       set status = %s, validation_summary = %s, updated_at = now()
                     where id = %s and status = 'archived'
                    """,
                    (status, Jsonb(summary), candidate_id),
                )
        return {"candidate_id": str(candidate_id), "status": status}
