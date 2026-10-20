"""Human names for research strategies (presentation metadata only).

The same scheme as the agent colony (``agent_names``): the same name lists,
the last name is the family and the first name keeps a reuse gap of
``FIRST_NAME_REUSE_GAP`` strategies. A strategy candidate has no parent, so
its family is its ``lineage``: every candidate of one lineage (all versions
and periods of e.g. ``trend-following-1d``) shares one last name, and a new
lineage starts a new family, preferring a last name no strategy and no agent
carries yet. Candidates are ordered by ``(created_at, id)``.

Names never affect ``id``, ``lineage``, genome, validation, Challenger,
promotion or PAPER behaviour; ``lineage`` stays the technical identity.
"""

from __future__ import annotations

import logging
from collections.abc import Iterable, Mapping, Sequence
from typing import Any
from uuid import UUID

from app.services.agent_names import (
    FIRST_NAME_REUSE_GAP,
    AgentNamePlan,
    choose_first_name,
    choose_last_name,
)

logger = logging.getLogger(__name__)

STRATEGY_NAME_LOCK_KEY = "tradingcenter:strategy_human_names"


def _seed(candidate_id: Any) -> str:
    return f"strategy:{candidate_id}"


def plan_strategy_names(
    candidates: Sequence[Mapping[str, Any]],
    *,
    reserved_last_names: Iterable[str | None] = (),
) -> list[AgentNamePlan]:
    """Plan names for every candidate that lacks one.

    ``candidates`` must be every ``strategy_candidates`` row (``id``,
    ``lineage``, ``first_name``, ``last_name``) ordered by
    ``(created_at, id)``. Existing names are kept and constrain the plan;
    ``reserved_last_names`` (the agents' families) are avoided for new
    families while unused names remain. ``AgentNamePlan.agent_id`` holds the
    candidate id.
    """

    rows = [dict(row) for row in candidates]
    first: list[str | None] = [row.get("first_name") for row in rows]
    family: dict[str, str] = {}
    for row in rows:
        if row.get("lineage") and row.get("last_name"):
            family.setdefault(str(row["lineage"]), row["last_name"])
    used_last = {row.get("last_name") for row in rows if row.get("last_name")}
    used_last |= {name for name in reserved_last_names if name}
    plans: list[AgentNamePlan] = []

    for index, row in enumerate(rows):
        candidate_id = str(row["id"])
        if first[index] and row.get("last_name"):
            continue
        lineage = str(row["lineage"]) if row.get("lineage") else None
        last = row.get("last_name") or (family.get(lineage) if lineage else None)
        if not last:
            last = choose_last_name(used=used_last, seed=_seed(candidate_id))
        used_last.add(last)
        if lineage:
            family.setdefault(lineage, last)

        given = first[index]
        if not given:
            window = (
                first[max(0, index - FIRST_NAME_REUSE_GAP):index]
                + first[index + 1:index + 1 + FIRST_NAME_REUSE_GAP]
            )
            given = choose_first_name(blocked=window, seed=_seed(candidate_id))
            first[index] = given
        plans.append(
            AgentNamePlan(agent_id=candidate_id, first_name=given, last_name=last)
        )
    return plans


async def assign_strategy_human_name(cur: Any, candidate_id: UUID | str) -> None:
    """Name a just-created strategy candidate in the caller's transaction."""

    await cur.execute(
        "select pg_advisory_xact_lock(hashtext(%s))",
        (STRATEGY_NAME_LOCK_KEY,),
    )
    await cur.execute(
        """
        select id, lineage, created_at, first_name, last_name
          from public.strategy_candidates
         where id = %s
        """,
        (candidate_id,),
    )
    candidate = await cur.fetchone()
    if candidate is None or candidate.get("first_name"):
        return

    last_name = candidate.get("last_name")
    if not last_name and candidate.get("lineage"):
        await cur.execute(
            """
            select last_name
              from public.strategy_candidates
             where lineage = %s
               and last_name is not null
               and id <> %s
             order by created_at asc, id asc
             limit 1
            """,
            (candidate["lineage"], candidate["id"]),
        )
        row = await cur.fetchone()
        last_name = row["last_name"] if row else None
    if not last_name:
        await cur.execute(
            """
            select last_name from public.strategy_candidates
             where last_name is not null
            union
            select last_name from public.agents
             where last_name is not null
            """
        )
        last_name = choose_last_name(
            used=[row["last_name"] for row in await cur.fetchall()],
            seed=_seed(candidate["id"]),
        )

    await cur.execute(
        """
        (
          select first_name
            from public.strategy_candidates
           where (created_at, id) < (%(created_at)s, %(id)s)
           order by created_at desc, id desc
           limit %(gap)s
        )
        union all
        (
          select first_name
            from public.strategy_candidates
           where (created_at, id) > (%(created_at)s, %(id)s)
           order by created_at asc, id asc
           limit %(gap)s
        )
        """,
        {
            "created_at": candidate["created_at"],
            "id": candidate["id"],
            "gap": FIRST_NAME_REUSE_GAP,
        },
    )
    first_name = choose_first_name(
        blocked=[row["first_name"] for row in await cur.fetchall()],
        seed=_seed(candidate["id"]),
    )
    await cur.execute(
        """
        update public.strategy_candidates
           set first_name = %s,
               last_name = %s
         where id = %s
        """,
        (first_name, last_name, candidate["id"]),
    )


async def name_strategy_best_effort(conn: Any, candidate_id: UUID | str) -> None:
    # A naming failure (e.g. migration 090 not applied yet) must never block
    # a candidate: it runs in a savepoint and leaves the candidate unnamed
    # for backfill_strategy_names.py.
    try:
        async with conn.transaction():
            async with conn.cursor() as cur:
                await assign_strategy_human_name(cur, candidate_id)
    except Exception:
        logger.warning(
            "Strategy naming skipped for %s", candidate_id, exc_info=True
        )
