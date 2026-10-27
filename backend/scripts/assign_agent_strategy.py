"""Give a PAPER agent a validated research strategy, or take it back.

Owner decision 2026-10-25 (docs/architecture.md, "Operator strategy
assignment", migration 114). A dry run by default: it prints the agent, the
strategy, what PAPER would run and every refusal, and writes nothing.

    $PY scripts/assign_agent_strategy.py assign --agent-number 4 --strategy-number 75 \\
        --operator andre --motivation "..." [--operator-approved]

    $PY scripts/assign_agent_strategy.py revert --agent-number 4 \\
        --operator andre [--operator-approved]

    $PY scripts/assign_agent_strategy.py show --agent-number 4

``assign`` swaps the agent's genome in place for the strategy's frozen
version (the agent keeps its id, capital, lineage, lifecycle and Risk Guard
policy) and sets ``execution_role = 'operator'``; the agent must be flat. The
strategy trades in PAPER only while ``PAPER_OPERATOR_STRATEGY_EXECUTION_ENABLED``
is true. ``revert`` restores the previous genome, version and role exactly.
The Champion is refused; Agent #1 only with ``--include-agent1`` while the
autonomous trader is off; futures and SHORT strategies are not assignable
yet. Nothing here touches LIVE, Risk Guard limits or a Champion.
"""

from __future__ import annotations

import argparse
import asyncio
import json
import sys
from typing import Any

from app.config import get_settings
from app.services.agent_plan import explain_genome
from app.services.operator_strategy import (
    OperatorStrategyError,
    PostgresOperatorStrategyRepository,
    assignment_refusals,
)
from app.services.strategy_registry import research_max_hold_minutes_for_genome


def _print(value: Any) -> None:
    print(json.dumps(value, indent=2, sort_keys=True, default=str, ensure_ascii=False))


def _summary(plan: dict[str, Any]) -> dict[str, Any]:
    agent = plan.get("agent") or {}
    candidate = plan.get("candidate") or {}
    return {
        "agent": {k: agent.get(k) for k in (
            "agent_number", "full_name", "lineage", "status", "execution_role",
            "strategy_version_id", "net_equity_usd")},
        "open_positions": plan.get("open_positions"),
        "active_assignment": (plan.get("active_assignment") or {}).get("id"),
        "strategy": {k: candidate.get(k) for k in (
            "strategy_number", "full_name", "title", "lineage", "status")} if candidate else None,
        "strategy_version": (plan.get("strategy_version") or {}).get("id") or "created on --operator-approved",
    }


async def run(args: argparse.Namespace, *, repository: Any = None) -> dict[str, Any]:
    settings = get_settings()
    repository = repository or PostgresOperatorStrategyRepository(database_url=settings.database_url)
    plan = await repository.plan(
        agent_number=args.agent_number,
        strategy_number=getattr(args, "strategy_number", None),
    )
    report: dict[str, Any] = {
        "command": args.command,
        **_summary(plan),
        "execution_enabled": bool(settings.paper_operator_strategy_execution_enabled),
    }
    agent = plan.get("agent")
    if args.command == "show":
        report["plan_now"] = explain_genome((agent or {}).get("genome"))
        return report

    if args.command == "revert":
        refusals = []
        if agent is None:
            refusals.append("agent_not_found")
        elif plan.get("active_assignment") is None:
            refusals.append("no_active_assignment")
        if plan.get("open_positions"):
            refusals.append(f"agent_has_open_positions:{plan['open_positions']}")
        report["refusals"] = refusals
        if refusals or not args.operator_approved:
            report["written"] = False
            return report
        report["reverted"] = await repository.revert(agent_id=agent["id"], operator=args.operator)
        report["written"] = True
        return report

    version = plan.get("strategy_version")
    candidate = plan.get("candidate")
    genome = (version or {}).get("config_snapshot") or (candidate or {}).get("genome")
    refusals = assignment_refusals(
        agent=agent,
        candidate=candidate,
        genome=genome,
        open_positions=int(plan.get("open_positions") or 0),
        agent1_id=getattr(settings, "agent1_autonomous_trader_agent_id", None),
        market_type=(version or {}).get("market_type"),
        include_agent1=bool(getattr(args, "include_agent1", False)),
        agent1_trader_enabled=bool(getattr(settings, "agent1_autonomous_trader_enabled", False)),
        paper_verdict=plan.get("paper_verdict"),
    )
    if plan.get("active_assignment") is not None:
        refusals.append("agent_already_has_an_active_assignment:revert_first")
    if len((args.motivation or "").strip()) < 10:
        refusals.append("motivation_must_be_at_least_10_characters")
    report["refusals"] = refusals
    report["new_plan"] = explain_genome(genome) if isinstance(genome, dict) else None
    if refusals or not args.operator_approved:
        report["written"] = False
        return report
    hold = research_max_hold_minutes_for_genome(genome, default=int(agent.get("max_holding_minutes") or 0) or 1)
    try:
        assignment = await repository.assign(
            agent_id=agent["id"], candidate=candidate, strategy_version=version,
            operator=args.operator, motivation=args.motivation.strip(), max_holding_minutes=hold,
        )
    except OperatorStrategyError as exc:
        report["refusals"] = [str(exc)]
        report["written"] = False
        return report
    report["assignment"] = assignment
    report["written"] = True
    return report


def parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = p.add_subparsers(dest="command", required=True)
    for name in ("assign", "revert", "show"):
        cmd = sub.add_parser(name)
        cmd.add_argument("--agent-number", type=int, required=True)
        if name == "assign":
            cmd.add_argument("--strategy-number", type=int, required=True)
            cmd.add_argument("--motivation", default="")
            cmd.add_argument(
                "--include-agent1", action="store_true",
                help="Allow Agent #1 while the autonomous trader is off (owner decision 2026-10-25).",
            )
        if name != "show":
            cmd.add_argument("--operator", required=True)
            cmd.add_argument("--operator-approved", action="store_true")
    return p


def main() -> int:
    args = parser().parse_args()
    report = asyncio.run(run(args))
    _print(report)
    return 0 if report.get("written") or args.command == "show" or not report.get("refusals") else 2


if __name__ == "__main__":
    sys.exit(main())
