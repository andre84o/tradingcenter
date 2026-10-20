"""Give every existing strategy candidate a human name (presentation only).

Same scheme as the agents (``backfill_agent_names.py``): every candidate of
one lineage shares a last name (the family), a new lineage starts a new
family with the least used last name (agents included), first names keep
the reuse gap of ``FIRST_NAME_REUSE_GAP`` candidates in ``(created_at, id)``
order, and a full name is not repeated while the family has a free first
name (see ``app.services.strategy_names``). Candidates that already have a
name keep it; with ``--rename-duplicates`` a candidate whose full name an
earlier candidate carries gets a new first name (the oldest keeps it). Only ``first_name``/``last_name`` are written (``full_name``
is generated); id, lineage, genome, status, validation and every
Challenger/PAPER column are untouched.

Dry run by default; ``--apply`` writes the plan in one transaction.
"""

from __future__ import annotations

import argparse
import asyncio
import json
from typing import Any

from psycopg import AsyncConnection
from psycopg.rows import dict_row

from app.config import get_settings
from app.services.strategy_names import (
    STRATEGY_NAME_LOCK_KEY,
    plan_strategy_names,
)


async def run(
    *, database_url: str, apply: bool, rename_duplicates: bool = False
) -> dict[str, Any]:
    conn = await AsyncConnection.connect(database_url, row_factory=dict_row)
    try:
        async with conn.cursor() as cur:
            await cur.execute(
                "select pg_advisory_xact_lock(hashtext(%s))",
                (STRATEGY_NAME_LOCK_KEY,),
            )
            await cur.execute(
                """
                select id, lineage, title, status, created_at,
                       first_name, last_name
                  from public.strategy_candidates
                 order by created_at asc, id asc
                """
            )
            candidates = [dict(row) for row in await cur.fetchall()]
            await cur.execute(
                """
                select distinct last_name
                  from public.agents
                 where last_name is not null
                """
            )
            agent_families = [row["last_name"] for row in await cur.fetchall()]
            plans = plan_strategy_names(
                candidates,
                reserved_last_names=agent_families,
                rename_duplicates=rename_duplicates,
            )
            if apply:
                for plan in plans:
                    await cur.execute(
                        """
                        update public.strategy_candidates
                           set first_name = %s,
                               last_name = %s
                         where id = %s
                        """,
                        (plan.first_name, plan.last_name, plan.agent_id),
                    )
        if apply:
            await conn.commit()
        else:
            await conn.rollback()
    except BaseException:
        await conn.rollback()
        raise
    finally:
        await conn.close()

    by_id = {str(row["id"]): row for row in candidates}
    def previous(row: dict[str, Any]) -> str | None:
        if row.get("first_name") and row.get("last_name"):
            return f"{row['first_name']} {row['last_name']}"
        return None

    return {
        "mode": "apply" if apply else "dry_run",
        "rename_duplicates": rename_duplicates,
        "candidates": len(candidates),
        "named": len(plans),
        "plan": [
            {
                "candidate_id": plan.agent_id,
                "lineage": by_id[plan.agent_id]["lineage"],
                "status": by_id[plan.agent_id]["status"],
                "title": by_id[plan.agent_id]["title"],
                "previous_full_name": previous(by_id[plan.agent_id]),
                "full_name": plan.full_name,
            }
            for plan in plans
        ],
    }


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--apply",
        action="store_true",
        help="Write the names (default: dry run, nothing is written).",
    )
    parser.add_argument(
        "--rename-duplicates",
        action="store_true",
        help=(
            "Also give a new first name to every candidate whose full name "
            "an earlier candidate already carries (the oldest keeps it)."
        ),
    )
    args = parser.parse_args()
    result = asyncio.run(
        run(
            database_url=get_settings().database_url,
            apply=args.apply,
            rename_duplicates=args.rename_duplicates,
        )
    )
    print(json.dumps(result, ensure_ascii=False, indent=2, default=str))


if __name__ == "__main__":
    main()
