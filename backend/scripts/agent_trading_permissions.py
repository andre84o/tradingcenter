"""Operator view and control of agent trading permissions (migration 107).

Read-only by default (docs/okx-futures-long-short.md, "Agent trading
permissions"):

    $PY scripts/agent_trading_permissions.py list
    $PY scripts/agent_trading_permissions.py show <agent_id>

A change is a dry run that prints the exact new record unless
``--operator-approved`` is given; it then writes one new version, which the
table trigger records in ``agent_trading_permission_events``:

    $PY scripts/agent_trading_permissions.py set <agent_id> \\
        --futures-enabled --market-type SPOT --market-type FUTURES \\
        --direction LONG --direction SHORT \\
        --futures-symbol BTC/USD:XPERP --max-leverage 1 \\
        --max-position-notional-usd 25 --max-margin-utilization-pct 0.25 \\
        --expected-version 0 --reason "..." [--operator-approved]

    $PY scripts/agent_trading_permissions.py disable-futures <agent_id> \\
        --expected-version N --reason "..." [--operator-approved]

Nothing else grants permissions: no worker, API route, genome, evolution
step or AI output writes this table. A permission alone executes nothing;
futures PAPER execution is a separate phase behind its own flag.
"""

from __future__ import annotations

import argparse
import asyncio
import json
import sys
from decimal import Decimal
from typing import Any
from uuid import UUID

from app.config import get_settings
from app.domain.trading import MarketType, PositionSide
from app.services.postgres_repositories import PostgresColonyRepository
from app.services.trading_permissions import (
    AgentTradingPermissions,
    TradingPermissionError,
)


def _print(value: Any) -> None:
    print(json.dumps(value, indent=2, sort_keys=True, default=str))


def build_permissions(
    agent_id: str,
    args: argparse.Namespace,
) -> AgentTradingPermissions:
    if args.command == "disable-futures":
        return AgentTradingPermissions(agent_id=agent_id)
    return AgentTradingPermissions(
        agent_id=agent_id,
        futures_enabled=args.futures_enabled,
        allowed_market_types=frozenset(
            MarketType(item.upper()) for item in args.market_type
        ),
        allowed_directions=frozenset(
            PositionSide(item.upper()) for item in args.direction
        ),
        allowed_futures_symbols=frozenset(args.futures_symbol or ()),
        max_leverage=Decimal(args.max_leverage),
        max_position_notional_usd=(
            Decimal(args.max_position_notional_usd)
            if args.max_position_notional_usd is not None
            else None
        ),
        max_margin_utilization_pct=(
            Decimal(args.max_margin_utilization_pct)
            if args.max_margin_utilization_pct is not None
            else None
        ),
        source="operator_script",
    )


def parser() -> argparse.ArgumentParser:
    root = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    sub = root.add_subparsers(dest="command", required=True)
    sub.add_parser("list")
    show = sub.add_parser("show")
    show.add_argument("agent_id", type=UUID)
    set_cmd = sub.add_parser("set")
    set_cmd.add_argument("agent_id", type=UUID)
    set_cmd.add_argument("--futures-enabled", action="store_true")
    set_cmd.add_argument(
        "--market-type", action="append", required=True,
        choices=["SPOT", "FUTURES"],
    )
    set_cmd.add_argument(
        "--direction", action="append", required=True,
        choices=["LONG", "SHORT"],
    )
    set_cmd.add_argument("--futures-symbol", action="append")
    set_cmd.add_argument("--max-leverage", default="1")
    set_cmd.add_argument("--max-position-notional-usd")
    set_cmd.add_argument("--max-margin-utilization-pct")
    disable = sub.add_parser("disable-futures")
    disable.add_argument("agent_id", type=UUID)
    for command in (set_cmd, disable):
        command.add_argument("--expected-version", type=int, required=True)
        command.add_argument("--reason", required=True)
        command.add_argument("--operator-approved", action="store_true")
    return root


async def main(argv: list[str] | None = None) -> int:
    args = parser().parse_args(argv)
    settings = get_settings()
    if settings.database_backend != "postgres":
        print("agent trading permissions require PostgreSQL", file=sys.stderr)
        return 2
    repository = PostgresColonyRepository(database_url=settings.database_url)

    if args.command == "list":
        _print(await repository.list_agent_trading_permissions())
        return 0

    agent = await repository.get_agent(args.agent_id)
    current = await repository.get_agent_trading_permissions(args.agent_id)
    identity = {
        "agent_id": str(agent["id"]),
        "agent_number": agent.get("agent_number"),
        "full_name": agent.get("full_name"),
        "lineage": agent.get("lineage"),
    }
    if args.command == "show":
        _print({"agent": identity, "permissions": current.snapshot()})
        return 0

    try:
        proposed = build_permissions(str(args.agent_id), args)
    except (TradingPermissionError, ValueError, ArithmeticError) as exc:
        print(f"refused: {exc}", file=sys.stderr)
        return 2
    if args.expected_version != current.version:
        print(
            "refused: expected version "
            f"{args.expected_version} but current is {current.version}",
            file=sys.stderr,
        )
        return 2
    plan = {
        "agent": identity,
        "current": current.snapshot(),
        "proposed": proposed.snapshot(),
        "reason": args.reason,
        "dry_run": not args.operator_approved,
    }
    if not args.operator_approved:
        _print(plan)
        print("dry run: nothing written (add --operator-approved)")
        return 0
    if args.command == "disable-futures" and current.version == 0:
        print("nothing to disable: no permissions row", file=sys.stderr)
        return 0
    row = await repository.set_agent_trading_permissions(
        permissions=proposed,
        expected_version=args.expected_version,
        actor="operator:agent_trading_permissions.py",
        reason=args.reason,
    )
    _print({**plan, "written_version": row["version"]})
    return 0


if __name__ == "__main__":
    raise SystemExit(asyncio.run(main()))
