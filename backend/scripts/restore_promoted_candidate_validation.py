"""Operator path: restore Challengers whose candidate validation a later run
overwrote (docs/architecture.md, "Candidate validation is frozen once
promoted").

Dry run by default: lists every candidate with a Strategy Version and
whether it would be restored to ``challenger`` from the frozen
``provenance.candidate_validation_summary`` or skipped (no Challenger, no
frozen summary, already intact). ``--operator-approved`` with
``--operator`` and ``--reason`` writes the restores in one transaction,
keeping the replaced status and summary under ``restored``. Changes no
Challenger, Strategy Version, PAPER Shadow, Risk Guard or LIVE state.

    $PY scripts/restore_promoted_candidate_validation.py
    $PY scripts/restore_promoted_candidate_validation.py --candidate <id> \\
        --operator-approved --operator andre --reason "..."
"""

from __future__ import annotations

import argparse
import asyncio
import json
from typing import Any
from uuid import UUID

from app.config import get_settings
from app.services.candidate_validation_restore import (
    PostgresCandidateValidationRestore,
)


async def run(args: argparse.Namespace) -> dict[str, Any]:
    service = PostgresCandidateValidationRestore(
        database_url=get_settings().database_url
    )
    ids = [UUID(value) for value in args.candidate] or None
    if not args.operator_approved:
        return {"applied": False,
                "plan": await service.plan(candidate_ids=ids)}
    return {
        "applied": True,
        "result": await service.apply(
            candidate_ids=ids, operator=args.operator, reason=args.reason
        ),
    }


def main() -> None:
    parser = argparse.ArgumentParser(
        description="Restore overwritten Challenger candidate validation."
    )
    parser.add_argument(
        "--candidate", action="append", default=[],
        help="Limit to this candidate id (repeatable); default: all.",
    )
    parser.add_argument(
        "--operator-approved", action="store_true",
        help="Explicit operator approval; without it nothing is written.",
    )
    parser.add_argument("--operator", default="", help="Operator id.")
    parser.add_argument("--reason", default="", help="Why the operator restores.")
    args = parser.parse_args()
    if args.operator_approved and (
        not args.operator.strip() or not args.reason.strip()
    ):
        raise SystemExit("--operator and --reason are required")
    print(json.dumps(asyncio.run(run(args)), indent=2, default=str))


if __name__ == "__main__":
    main()
