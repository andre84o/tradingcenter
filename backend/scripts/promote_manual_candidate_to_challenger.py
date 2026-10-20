"""Operator path: promote a validated manual candidate to Challenger.

Dry run by default: prints whether the candidate may take the path and
which symbols clear the Sharpe floor. ``--operator-approved`` with
``--operator`` and ``--motivation`` creates the immutable Strategy Version,
the Challenger (source_kind 'manual') and its append-only events, records
the operator decision, and moves the candidate to 'challenger'. Idempotent:
a second run returns the existing Challenger. The Challenger then goes
through PAPER Shadow and Promotion Gate like any other; this grants no
PAPER, Risk Guard or LIVE authority.

    $PY scripts/promote_manual_candidate_to_challenger.py <candidate-id>
    $PY scripts/promote_manual_candidate_to_challenger.py <candidate-id> \\
        --operator-approved --operator andre --motivation "..."
"""

from __future__ import annotations

import argparse
import asyncio
import json
from typing import Any
from uuid import UUID

from app.config import get_settings
from app.services.operator_manual_challenger import (
    OperatorManualChallengerError,
    PostgresOperatorManualChallengerService,
)


async def run(args: argparse.Namespace) -> dict[str, Any]:
    service = PostgresOperatorManualChallengerService(
        database_url=get_settings().database_url
    )
    candidate_id = UUID(args.candidate_id)
    plan = await service.plan(candidate_id=candidate_id)
    if not args.operator_approved:
        return {"applied": False, "plan": plan}
    try:
        result = await service.promote(
            candidate_id=candidate_id,
            operator_id=args.operator,
            motivation=args.motivation,
            operator_approved=True,
        )
    except OperatorManualChallengerError as exc:
        raise SystemExit(f"not promoted: {exc}") from exc
    return {"applied": True, "plan": plan, "result": result}


def main() -> None:
    parser = argparse.ArgumentParser(
        description=(
            "Operator path: validated manual candidate -> Challenger. "
            "Research authority only."
        )
    )
    parser.add_argument("candidate_id")
    parser.add_argument(
        "--operator-approved",
        action="store_true",
        help="Explicit operator approval; without it nothing is written.",
    )
    parser.add_argument("--operator", default="", help="Operator id.")
    parser.add_argument(
        "--motivation", default="", help="Why the operator approves."
    )
    args = parser.parse_args()
    if args.operator_approved and (
        not args.operator.strip() or not args.motivation.strip()
    ):
        raise SystemExit("--operator and --motivation are required")
    print(json.dumps(asyncio.run(run(args)), indent=2, default=str))


if __name__ == "__main__":
    main()
