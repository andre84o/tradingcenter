"""Close every open SPOT position of one PAPER agent, as the operator.

Owner decision 2026-10-25: an agent that should switch strategy
(``assign_agent_strategy.py``) must be flat; the operator may close its
positions instead of waiting for its own exits. A dry run by default: it
prints the open positions with the latest price and writes nothing.

    $PY scripts/close_agent_positions.py --agent-number 3 --operator andre \\
        --reason "switch to #280" [--operator-approved]

It closes through the colony's own lifecycle path
(``colony._close_all_positions_for_lifecycle``): a CLOSE decision, Risk
Guard's forced-exit approval (``operator_close``; a position already closed
by the colony is refused ``no_open_position``, so nothing closes twice) and
the normal PAPER fill at the latest market price with fees and slippage.
PAPER only; futures positions, other agents, LIVE and Risk Guard limits are
not touched. Run it right after a colony cycle.
"""

from __future__ import annotations

import argparse
import asyncio
import json
import sys
from typing import Any

from app.config import get_settings
from app.services.repository_factory import create_colony_repository

FORCED_EXIT_REASON = "operator_close"


def _print(value: Any) -> None:
    print(json.dumps(value, indent=2, sort_keys=True, default=str, ensure_ascii=False))


async def run(args: argparse.Namespace, *, repository: Any = None, close_all: Any = None) -> dict[str, Any]:
    settings = get_settings()
    mode = getattr(settings.execution_mode, "value", settings.execution_mode)
    if str(mode).strip().lower() != "paper":
        return {"refusals": ["paper_only"], "written": False}
    repository = repository or create_colony_repository(settings)
    agents = await repository.get_active_agents()
    agent = next((a for a in agents if int(a.get("agent_number") or 0) == args.agent_number), None)
    report: dict[str, Any] = {"agent_number": args.agent_number, "written": False}
    if agent is None:
        report["refusals"] = ["agent_not_active"]
        return report
    positions = await repository.get_open_positions(agent["id"])
    report["agent"] = {"id": agent["id"], "full_name": agent.get("full_name"), "lineage": agent.get("lineage")}
    report["open_positions"] = [
        {k: p.get(k) for k in ("symbol", "quantity", "average_entry_price_usd", "stop_loss_price_usd",
                               "take_profit_price_usd", "opened_at")}
        for p in positions
    ]
    refusals = []
    if not positions:
        refusals.append("no_open_positions")
    if len((args.reason or "").strip()) < 5:
        refusals.append("reason_must_be_at_least_5_characters")
    report["refusals"] = refusals
    if refusals or not args.operator_approved:
        return report
    if close_all is None:
        from app.workers.colony import _close_all_positions_for_lifecycle as close_all
    flat = await close_all(
        repository=repository,
        agent=agent,
        exchange=settings.market_data_provider.lower(),
        settings=settings,
        forced_exit_reason=f"{FORCED_EXIT_REASON}:{args.operator}:{args.reason.strip()}"[:200],
    )
    report["written"] = True
    report["flat"] = bool(flat)
    report["remaining_positions"] = [p.get("symbol") for p in await repository.get_open_positions(agent["id"])]
    return report


def parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument("--agent-number", type=int, required=True)
    p.add_argument("--operator", required=True)
    p.add_argument("--reason", default="")
    p.add_argument("--operator-approved", action="store_true")
    return p


def main() -> int:
    report = asyncio.run(run(parser().parse_args()))
    _print(report)
    return 0 if report.get("written") or not report.get("refusals") else 2


if __name__ == "__main__":
    sys.exit(main())
