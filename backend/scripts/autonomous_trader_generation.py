"""Operator view and generation control for the Agent #1 autonomous trader.

Read-only by default (docs/agent1-autonomous-trader.md):

    $PY scripts/autonomous_trader_generation.py status
    $PY scripts/autonomous_trader_generation.py diff <version_id>
    $PY scripts/autonomous_trader_generation.py memory [--limit 20]

Generation changes need an explicit operator decision:

    $PY scripts/autonomous_trader_generation.py activate <version_id> \\
        --operator-approved --reason "..."
    $PY scripts/autonomous_trader_generation.py rollback \\
        --operator-approved --reason "..."
    $PY scripts/autonomous_trader_generation.py requeue <validation_run_id> \\
        --operator-approved --reason "..."

``requeue`` puts one ``failed`` validation run back in the research-runner
queue with the same parent and children (for example after a code fix).

``activate`` accepts only a version the research runner VALIDATED against
exactly the currently active genome, and only while she is flat and not
halted. ``rollback`` restores the previously active genome. Neither touches
another agent, agents.genome, the fixed risk policy, Champion state or LIVE.
Automatic activation is not implemented: a per-agent PAPER Shadow does not
exist yet.
"""

from __future__ import annotations

import argparse
import asyncio
import json
from typing import Any
from uuid import UUID

from app.config import get_settings
from app.services.autonomous_trader import genome_diff
from app.services.autonomous_trader_repository import (
    AutonomousTraderActivationRefused,
    PostgresAutonomousTraderRepository,
)


def _print(value: Any) -> None:
    print(json.dumps(value, indent=2, sort_keys=True, default=str))


async def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    sub = parser.add_subparsers(dest="command", required=True)
    sub.add_parser("status")
    diff = sub.add_parser("diff")
    diff.add_argument("version_id")
    memory = sub.add_parser("memory")
    memory.add_argument("--limit", type=int, default=20)
    activate = sub.add_parser("activate")
    activate.add_argument("version_id")
    requeue = sub.add_parser("requeue")
    requeue.add_argument("run_id")
    for command in (activate, sub.add_parser("rollback"), requeue):
        command.add_argument("--operator-approved", action="store_true")
        command.add_argument("--reason", required=True)
    args = parser.parse_args()

    settings = get_settings()
    agent_id = UUID(str(settings.agent1_autonomous_trader_agent_id).strip())
    repository = PostgresAutonomousTraderRepository(
        database_url=settings.database_url
    )

    if args.command == "status":
        versions = await repository.list_versions(agent_id=agent_id)
        _print(
            {
                "agent_id": str(agent_id),
                "flag_enabled": settings.agent1_autonomous_trader_enabled,
                "versions": [
                    {
                        "id": str(row["id"]),
                        "generation": f"G{row['generation']}",
                        "status": row["status"],
                        "active": row["active"],
                        "genome_fingerprint": row["genome_fingerprint"],
                        "parent_version_id": row["parent_version_id"],
                        "diff": row["diff"],
                        "created_at": row["created_at"],
                    }
                    for row in versions
                ],
                "validation_runs": [
                    {
                        "id": str(run["id"]),
                        "status": run["status"],
                        "hypothesis": (run["hypothesis"] or {}).get("kind"),
                        "decision": (run["result"] or {}).get("decision"),
                        "validated_version_id": (run["result"] or {}).get(
                            "validated_version_id"
                        ),
                        "error": run["error"],
                    }
                    for run in await repository.get_validation_runs(
                        agent_id=agent_id
                    )
                ],
            }
        )
        return 0
    if args.command == "diff":
        versions = await repository.get_versions_by_id(
            version_ids=[args.version_id]
        )
        version = versions.get(args.version_id)
        if version is None:
            print("version not found")
            return 2
        if version["parent_version_id"] is None:
            _print({"generation": "G0", "diff": []})
            return 0
        parent = (
            await repository.get_versions_by_id(
                version_ids=[version["parent_version_id"]]
            )
        )[str(version["parent_version_id"])]
        _print(
            {
                "generation": f"G{version['generation']}",
                "parent_generation": f"G{parent['generation']}",
                "diff": genome_diff(parent["genome"], version["genome"]),
            }
        )
        return 0
    if args.command == "memory":
        _print(
            await repository.list_memory(agent_id=agent_id, limit=args.limit)
        )
        return 0

    if not args.operator_approved:
        print("refused: --operator-approved is required")
        return 2
    if args.command == "requeue":
        row = await repository.requeue_failed_validation(
            agent_id=agent_id, run_id=args.run_id
        )
        if row is None:
            print("refused: no failed validation run with that id")
            return 2
        _print({**row, "reason": args.reason})
        return 0
    try:
        if args.command == "activate":
            active = await repository.activate(
                agent_id=agent_id,
                version_id=args.version_id,
                actor="operator",
                reason=args.reason,
            )
        else:
            active = await repository.rollback(
                agent_id=agent_id,
                actor="operator",
                reason=args.reason,
            )
    except AutonomousTraderActivationRefused as exc:
        print(f"refused: {exc}")
        return 2
    _print(
        {
            "active_version_id": str(active["id"]),
            "generation": f"G{active['generation']}",
            "genome_fingerprint": active["genome_fingerprint"],
            "takes_effect": "next colony cycle",
        }
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(asyncio.run(main()))
