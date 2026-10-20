"""Human names for research strategies (presentation metadata only).

The same scheme as the agent colony (``agent_names``): the same name lists,
the last name is the family and the first name keeps a reuse gap of
``FIRST_NAME_REUSE_GAP`` strategies. A strategy candidate has no parent, so
its family is its ``lineage``: every candidate of one lineage (all versions
and periods of e.g. ``trend-following-1d``) shares one last name. A new
lineage starts a new family with the least used last name, counting both
strategy and agent families, so a last name is shared by as few families as
possible once all of them are taken.

A full name (first + last) is never given twice while the family still has
an unused first name (110 first names x 55 last names). Only a family that
has used every first name may repeat one, and never within
``FULL_NAME_REUSE_GAP`` candidates. Candidates are ordered by
``(created_at, id)``.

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
    LAST_NAMES,
    AgentNameError,
    AgentNamePlan,
    choose_first_name,
    choose_last_name,
)

logger = logging.getLogger(__name__)

STRATEGY_NAME_LOCK_KEY = "tradingcenter:strategy_human_names"
FULL_NAME_REUSE_GAP = 30


def _seed(candidate_id: Any) -> str:
    return f"strategy:{candidate_id}"


def choose_family_name(*, families: Mapping[str, int], seed: str) -> str:
    """A last name for a new family: unused first, else the least used.

    ``families`` maps a last name to the number of strategy and agent
    families that already carry it.
    """

    fewest = min(int(families.get(name, 0)) for name in LAST_NAMES)
    taken = [name for name in LAST_NAMES if int(families.get(name, 0)) > fewest]
    return choose_last_name(used=taken, seed=seed)


def choose_strategy_first_name(
    *,
    window: Iterable[str | None],
    family_first_names: Iterable[str | None],
    family_window: Iterable[str | None],
    seed: str,
) -> str:
    """A first name outside the 20-candidate window that makes a new full
    name; only a family that used every first name falls back to repeating
    one, outside the ``FULL_NAME_REUSE_GAP`` window of that family."""

    window = list(window)
    try:
        return choose_first_name(
            blocked=[*window, *family_first_names], seed=seed
        )
    except AgentNameError:
        return choose_first_name(blocked=[*window, *family_window], seed=seed)


def plan_strategy_names(
    candidates: Sequence[Mapping[str, Any]],
    *,
    reserved_last_names: Iterable[str | None] = (),
    rename_duplicates: bool = False,
) -> list[AgentNamePlan]:
    """Plan names for every candidate that lacks one.

    ``candidates`` must be every ``strategy_candidates`` row (``id``,
    ``lineage``, ``first_name``, ``last_name``) ordered by
    ``(created_at, id)``. Existing names are kept and constrain the plan;
    ``reserved_last_names`` are the agents' families. With
    ``rename_duplicates`` a candidate whose full name an earlier candidate
    already carries gets a new first name (its family is kept).
    ``AgentNamePlan.agent_id`` holds the candidate id.
    """

    rows = [dict(row) for row in candidates]
    first: list[str | None] = [row.get("first_name") for row in rows]
    last: list[str | None] = [row.get("last_name") for row in rows]
    if rename_duplicates:
        seen: set[tuple[str, str]] = set()
        for index in range(len(rows)):
            if first[index] and last[index]:
                key = (first[index], last[index])
                if key in seen:
                    first[index] = None
                seen.add(key)

    def family_key(index: int) -> str:
        lineage = rows[index].get("lineage")
        return str(lineage) if lineage else f"id:{rows[index]['id']}"

    family: dict[str, str] = {}
    members: dict[str, set[str]] = {}
    for index in range(len(rows)):
        if last[index]:
            family.setdefault(family_key(index), last[index])
            members.setdefault(last[index], set()).add(family_key(index))
    for name in reserved_last_names:
        if name:
            members.setdefault(name, set()).add(f"agent:{name}")

    plans: list[AgentNamePlan] = []
    for index, row in enumerate(rows):
        if first[index] and last[index]:
            continue
        candidate_id = str(row["id"])
        key = family_key(index)
        surname = last[index] or family.get(key)
        if not surname:
            surname = choose_family_name(
                families={name: len(keys) for name, keys in members.items()},
                seed=_seed(candidate_id),
            )
        family.setdefault(key, surname)
        members.setdefault(surname, set()).add(key)
        last[index] = surname

        same = [
            other for other in range(len(rows))
            if other != index and last[other] == surname and first[other]
        ]
        given = choose_strategy_first_name(
            window=(
                first[max(0, index - FIRST_NAME_REUSE_GAP):index]
                + first[index + 1:index + 1 + FIRST_NAME_REUSE_GAP]
            ),
            family_first_names=[first[other] for other in same],
            family_window=[
                first[other] for other in same
                if abs(other - index) <= FULL_NAME_REUSE_GAP
            ],
            seed=_seed(candidate_id),
        )
        first[index] = given
        plans.append(
            AgentNamePlan(agent_id=candidate_id, first_name=given, last_name=surname)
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
            select last_name, count(*) as families
              from (
                select distinct last_name,
                       coalesce(lineage, 'id:' || id::text) as family
                  from public.strategy_candidates
                 where last_name is not null
                union all
                select distinct last_name, 'agent' as family
                  from public.agents
                 where last_name is not null
              ) carried
             group by last_name
            """
        )
        last_name = choose_family_name(
            families={
                row["last_name"]: int(row["families"])
                for row in await cur.fetchall()
            },
            seed=_seed(candidate["id"]),
        )

    await cur.execute(
        """
        (
          select first_name, last_name, 'before' as side
            from public.strategy_candidates
           where (created_at, id) < (%(created_at)s, %(id)s)
           order by created_at desc, id desc
           limit %(gap)s
        )
        union all
        (
          select first_name, last_name, 'after' as side
            from public.strategy_candidates
           where (created_at, id) > (%(created_at)s, %(id)s)
           order by created_at asc, id asc
           limit %(gap)s
        )
        """,
        {
            "created_at": candidate["created_at"],
            "id": candidate["id"],
            "gap": max(FIRST_NAME_REUSE_GAP, FULL_NAME_REUSE_GAP),
        },
    )
    neighbours = await cur.fetchall()
    window = [
        row["first_name"]
        for side in ("before", "after")
        for row in [r for r in neighbours if r["side"] == side][
            :FIRST_NAME_REUSE_GAP
        ]
    ]
    await cur.execute(
        """
        select first_name
          from public.strategy_candidates
         where last_name = %s
           and first_name is not null
           and id <> %s
        """,
        (last_name, candidate["id"]),
    )
    first_name = choose_strategy_first_name(
        window=window,
        family_first_names=[row["first_name"] for row in await cur.fetchall()],
        family_window=[
            row["first_name"]
            for side in ("before", "after")
            for row in [r for r in neighbours if r["side"] == side][
                :FULL_NAME_REUSE_GAP
            ]
            if row["last_name"] == last_name
        ],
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
