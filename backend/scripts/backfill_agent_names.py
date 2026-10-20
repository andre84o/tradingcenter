"""Give every existing agent a human name (presentation metadata only).

Seed agents (no parent) start a new family; children inherit the parent's
last name. First names keep the reuse gap of ``FIRST_NAME_REUSE_GAP``
agents in ``agent_number`` order. Agents that already have a name keep it.
Only ``first_name``/``last_name`` are written (``full_name`` is generated);
lineage, generation, id and every strategy/PAPER column are untouched.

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
from app.services.agent_names import plan_agent_names
from app.services.postgres_repositories import AGENT_NAME_LOCK_KEY


async def run(*, database_url: str, apply: bool) -> dict[str, Any]:
    conn = await AsyncConnection.connect(database_url, row_factory=dict_row)
    try:
        async with conn.cursor() as cur:
            await cur.execute(
                "select pg_advisory_xact_lock(hashtext(%s))",
                (AGENT_NAME_LOCK_KEY,),
            )
            await cur.execute(
                """
                select id, agent_number, parent_id, generation, lineage,
                       first_name, last_name
                  from public.agents
                 order by agent_number asc
                """
            )
            agents = [dict(row) for row in await cur.fetchall()]
            plans = plan_agent_names(agents)
            if apply:
                for plan in plans:
                    await cur.execute(
                        """
                        update public.agents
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

    by_id = {str(agent["id"]): agent for agent in agents}
    return {
        "mode": "apply" if apply else "dry_run",
        "agents": len(agents),
        "named": len(plans),
        "plan": [
            {
                "agent_id": plan.agent_id,
                "agent_number": by_id[plan.agent_id]["agent_number"],
                "lineage": by_id[plan.agent_id]["lineage"],
                "generation": by_id[plan.agent_id]["generation"],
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
    args = parser.parse_args()
    result = asyncio.run(
        run(database_url=get_settings().database_url, apply=args.apply)
    )
    print(json.dumps(result, ensure_ascii=False, indent=2, default=str))


if __name__ == "__main__":
    main()
