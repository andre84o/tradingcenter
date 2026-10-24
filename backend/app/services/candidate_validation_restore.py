"""Restore promoted candidates whose validation a later run overwrote.

Until 2026-10-24 a Test-Robot run wrote its own status and summary onto the
candidate row (docs/architecture.md, "Candidate validation is frozen once
promoted"), so a Challenger could show ``rejected`` with a short step's
summary. The validation it was promoted on is frozen in its Strategy
Version (``provenance.candidate_validation_summary``); this module puts it
back. Only a candidate with a Challenger is restored, to ``challenger``,
and only from that frozen summary; everything else is reported and left
alone. The replaced status and summary are kept under ``restored`` in the
row. Research-only: no Challenger, Strategy Version, PAPER Shadow, Risk
Guard or LIVE state changes.
"""
from __future__ import annotations

from contextlib import asynccontextmanager
from datetime import datetime, timezone
from typing import Any, AsyncIterator
from uuid import UUID

from psycopg import AsyncConnection
from psycopg.rows import dict_row
from psycopg.types.json import Jsonb

RESTORE_VERSION = "candidate-validation-restore-v1"


def _without_restored(summary: Any) -> dict[str, Any]:
    if not isinstance(summary, dict):
        return {}
    return {k: v for k, v in summary.items() if k != "restored"}


def plan_restore(rows: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """One decision per promoted candidate: ``restore`` or ``skip`` (with a
    reason). Pure: decides from the fetched rows only."""
    plans = []
    for row in rows:
        frozen = row.get("frozen_summary")
        item = {
            "candidate_id": str(row["id"]),
            "full_name": row.get("full_name"),
            "lineage": row.get("lineage"),
            "strategy_version_id": str(row["strategy_version_id"]),
            "current_status": row.get("status"),
            "current_final_status": _without_restored(
                row.get("validation_summary")
            ).get("final_status"),
            "frozen_final_status": (frozen or {}).get("final_status")
            if isinstance(frozen, dict) else None,
        }
        if not row.get("has_challenger"):
            plans.append({**item, "action": "skip",
                          "reason": "no_challenger"})
        elif not isinstance(frozen, dict) or not frozen:
            plans.append({**item, "action": "skip",
                          "reason": "no_frozen_validation_summary"})
        elif (
            row.get("status") == "challenger"
            and _without_restored(row.get("validation_summary")) == frozen
        ):
            plans.append({**item, "action": "skip", "reason": "already_intact"})
        else:
            plans.append({**item, "action": "restore",
                          "target_status": "challenger"})
    return plans


def restored_summary(
    *,
    frozen: dict[str, Any],
    row: dict[str, Any],
    operator: str,
    reason: str,
    now: datetime | None = None,
) -> dict[str, Any]:
    """The frozen summary plus an audit record of what it replaced."""
    return {
        **frozen,
        "restored": {
            "version": RESTORE_VERSION,
            "from": "strategy_versions.provenance.candidate_validation_summary",
            "strategy_version_id": str(row["strategy_version_id"]),
            "restored_at": (now or datetime.now(timezone.utc)).isoformat(),
            "operator": operator,
            "reason": reason,
            "replaced_status": row.get("status"),
            "replaced_validation_summary": _without_restored(
                row.get("validation_summary")
            ),
        },
    }


_ROWS_SQL = """
select c.id, c.status, c.validation_summary, c.full_name, c.lineage,
       sv.id as strategy_version_id,
       sv.provenance -> 'candidate_validation_summary' as frozen_summary,
       exists (
         select 1 from public.challengers h where h.source_candidate_id = c.id
       ) as has_challenger
  from public.strategy_candidates c
  join lateral (
    select v.id, v.provenance
      from public.strategy_versions v
     where v.source_candidate_id = c.id
     order by v.created_at, v.id
     limit 1
  ) sv on true
 where (%(candidate_ids)s::uuid[] is null or c.id = any(%(candidate_ids)s::uuid[]))
 order by c.id
"""


class PostgresCandidateValidationRestore:
    def __init__(self, *, database_url: str) -> None:
        if not database_url:
            raise ValueError("DATABASE_URL is required")
        self.database_url = database_url

    @asynccontextmanager
    async def _connection(self) -> AsyncIterator[AsyncConnection]:
        conn = await AsyncConnection.connect(
            self.database_url, row_factory=dict_row
        )
        try:
            yield conn
            await conn.commit()
        except BaseException:
            await conn.rollback()
            raise
        finally:
            await conn.close()

    async def _rows(self, cur, candidate_ids: list[UUID] | None):
        await cur.execute(_ROWS_SQL, {"candidate_ids": candidate_ids})
        return [dict(r) for r in await cur.fetchall()]

    async def plan(self, *, candidate_ids: list[UUID] | None = None):
        """Read-only: one decision per candidate with a Strategy Version."""
        async with self._connection() as conn:
            async with conn.cursor() as cur:
                return plan_restore(await self._rows(cur, candidate_ids))

    async def apply(
        self,
        *,
        candidate_ids: list[UUID] | None,
        operator: str,
        reason: str,
    ) -> list[dict[str, Any]]:
        """Restore every ``restore`` decision in one transaction (all or
        none); a row is updated only if it is unchanged since it was read."""
        async with self._connection() as conn:
            async with conn.cursor() as cur:
                rows = await self._rows(cur, candidate_ids)
                by_id = {str(r["id"]): r for r in rows}
                plans = plan_restore(rows)
                now = datetime.now(timezone.utc)
                for plan in plans:
                    if plan["action"] != "restore":
                        continue
                    row = by_id[plan["candidate_id"]]
                    await cur.execute(
                        """
                        update public.strategy_candidates
                           set status = 'challenger',
                               validation_summary = %s,
                               updated_at = now()
                         where id = %s
                           and status = %s
                           and validation_summary is not distinct from %s
                        """,
                        (
                            Jsonb(restored_summary(
                                frozen=row["frozen_summary"], row=row,
                                operator=operator, reason=reason, now=now,
                            )),
                            row["id"],
                            row["status"],
                            Jsonb(row["validation_summary"])
                            if row["validation_summary"] is not None
                            else None,
                        ),
                    )
                    if cur.rowcount != 1:
                        raise RuntimeError(
                            f"candidate {row['id']} changed while restoring; "
                            "nothing was written"
                        )
                    plan["restored"] = True
                return plans
