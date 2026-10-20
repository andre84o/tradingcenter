"""Register an operator verdict (TESTED_NOT_SUPPORTED) in the Knowledge Bank.

Dry run by default: prints the knowledge item built from the stored
candidate validation summaries. ``--apply`` writes it through the normal
projection path (idempotent: a second run with the same evidence reuses the
completed projection). Fails closed when a candidate is missing or not
rejected. Research-only; changes no candidate, PAPER, Risk Guard or LIVE
state.

    $PY scripts/register_operator_verdict.py MEAN_REVERSION_NO_EDGE
    $PY scripts/register_operator_verdict.py MEAN_REVERSION_NO_EDGE --apply
"""

from __future__ import annotations

import argparse
import asyncio
import json
from typing import Any
from uuid import UUID

from app.config import get_settings
from app.services.knowledge_operator_verdict import (
    PROJECTOR_NAME,
    PROJECTOR_VERSION,
    SOURCE_KIND,
    VERDICTS,
    VerdictEvidenceError,
    build_verdict_item,
    projection_run_key,
)


async def run(args: argparse.Namespace) -> dict[str, Any]:
    from app.services.knowledge_repository import PostgresKnowledgeRepository
    from app.services.research_repository import PostgresResearchRepository

    settings = get_settings()
    research_repository = PostgresResearchRepository(
        database_url=settings.database_url
    )
    candidates = {
        spec["id"]: await research_repository.get_strategy_candidate(
            candidate_id=UUID(spec["id"])
        )
        for spec in VERDICTS[args.verdict]["candidates"]
    }
    try:
        item = build_verdict_item(
            verdict_code=args.verdict, candidates=candidates
        )
    except VerdictEvidenceError as exc:
        raise SystemExit(f"verdict not registered: {exc}") from exc

    result: dict[str, Any] = {
        "verdict": args.verdict,
        "projector": f"{PROJECTOR_NAME}:{PROJECTOR_VERSION}",
        "applied": False,
        "item": item,
    }
    if args.apply:
        knowledge_repository = PostgresKnowledgeRepository(
            database_url=settings.database_url
        )
        result["projection"] = await knowledge_repository.project_items(
            run_key=projection_run_key(item),
            projector_name=PROJECTOR_NAME,
            projector_version=PROJECTOR_VERSION,
            source_kind=SOURCE_KIND,
            source_id=item["source_id"],
            source_fingerprint=item["source_fingerprint"],
            items=[item],
        )
        result["applied"] = True
    return result


def main() -> None:
    parser = argparse.ArgumentParser(
        description="Register an operator strategy verdict in Knowledge Bank."
    )
    parser.add_argument("verdict", choices=sorted(VERDICTS))
    parser.add_argument("--apply", action="store_true")
    args = parser.parse_args()
    payload = asyncio.run(run(args))
    print(json.dumps(payload, indent=2, sort_keys=True, default=str))


if __name__ == "__main__":
    main()
