"""Approve or decline a verdict the research orchestrator proposed.

The Test-Robot (``run_research_orchestrator.py``) never writes the
Knowledge Bank: a rejected queue entry only gets a ``proposed_verdict``.
This script is the operator's decision. Dry run by default: it rebuilds the
``TESTED_NOT_SUPPORTED`` knowledge item from the entry's stored
``research_experiments`` rows (not from the queue file's numbers) and prints
it. ``--apply`` writes it through the normal projection path (idempotent: a
second run with the same evidence reuses the completed projection) and
marks the proposal ``applied``; ``--decline`` marks it ``declined`` and
writes nothing. Fails closed when an experiment is missing, not completed,
from another candidate or not ``REJECTED``. Research-only; changes no
candidate, PAPER, Risk Guard or LIVE state.

    $PY scripts/apply_research_verdict.py bt2-a-2020-2021
    $PY scripts/apply_research_verdict.py bt2-a-2020-2021 --apply
    $PY scripts/apply_research_verdict.py bt2-a-2020-2021 --decline --note "..."
"""

from __future__ import annotations

import argparse
import asyncio
import importlib.util
import json
from pathlib import Path
from typing import Any
from uuid import UUID

from app.config import get_settings
from app.services.knowledge_operator_verdict import (
    PROJECTOR_NAME,
    PROJECTOR_VERSION,
    SOURCE_KIND,
    VerdictEvidenceError,
    build_experiment_verdict_item,
    projection_run_key,
)

_PATH = Path(__file__).with_name("run_research_orchestrator.py")
_SPEC = importlib.util.spec_from_file_location("run_research_orchestrator", _PATH)
orchestrator = importlib.util.module_from_spec(_SPEC)
_SPEC.loader.exec_module(orchestrator)


def verdict_definition(entry: dict[str, Any]) -> dict[str, Any]:
    proposal = entry["proposed_verdict"]
    period = entry["test_period"]
    return {
        "strategy_family": entry["strategy_family"],
        "statement": (
            f"{entry['strategy_family']} spec {entry['spec_version']} was "
            f"rejected by walk-forward validation on "
            f"{', '.join(entry['symbols'])}, {period['start']} to "
            f"{period['end']} ({proposal.get('reason')}; "
            f"{proposal.get('rejection_reason')}). Scoped to this spec, "
            "period and these symbols."
        ),
        "recorded_on": str(proposal["proposed_at"])[:10],
        "documentation": "docs/architecture.md#research-orchestrator",
        "costs": proposal.get("costs"),
        "provenance": {
            "queue_entry_id": entry["id"],
            "test_period": dict(period),
            "proposed_by": proposal.get("proposed_by"),
            "proposed_at": proposal.get("proposed_at"),
        },
    }


def proposal_of(entry: dict[str, Any]) -> dict[str, Any]:
    proposal = entry.get("proposed_verdict")
    if entry["status"] != "rejected" or not isinstance(proposal, dict):
        raise SystemExit(
            f"entry {entry['id']} ({entry['status']}) has no proposed verdict"
        )
    return proposal


async def run(args: argparse.Namespace) -> dict[str, Any]:
    queue = orchestrator.Queue(args.queue)
    entry = orchestrator.find_entry(queue.load(), args.entry)
    proposal = proposal_of(entry)
    if args.decline:
        if proposal["status"] != "proposed":
            raise SystemExit(f"proposal is already {proposal['status']}")
        updated = {**proposal, "status": "declined",
                   "decided_at": orchestrator._now(), "note": args.note}
        queue.update_entry(entry["id"], {"proposed_verdict": updated})
        return {"entry": entry["id"], "proposed_verdict": updated}
    if proposal["status"] not in {"proposed", "applied"}:
        raise SystemExit(f"proposal is {proposal['status']}; not applying")

    from app.services.knowledge_repository import PostgresKnowledgeRepository
    from app.services.repository_factory import (
        create_research_results_repository,
    )

    settings = get_settings()
    results_repository = create_research_results_repository(settings)
    experiments = [
        await results_repository.get_experiment(experiment_id=UUID(str(value)))
        for value in proposal.get("experiment_ids") or []
    ]
    try:
        item = build_experiment_verdict_item(
            verdict_code=proposal["verdict_code"],
            verdict=verdict_definition(entry),
            candidate_id=proposal["candidate_id"],
            version=(entry.get("result") or {}).get("spec_version")
            or entry["spec_version"],
            timeframe=proposal.get("timeframe") or "unknown",
            experiments=experiments,
        )
    except VerdictEvidenceError as exc:
        raise SystemExit(f"verdict not registered: {exc}") from exc

    result: dict[str, Any] = {
        "entry": entry["id"],
        "verdict": proposal["verdict_code"],
        "projector": f"{PROJECTOR_NAME}:{PROJECTOR_VERSION}",
        "applied": False,
        "item": item,
    }
    if args.apply:
        projection = await PostgresKnowledgeRepository(
            database_url=settings.database_url
        ).project_items(
            run_key=projection_run_key(item),
            projector_name=PROJECTOR_NAME,
            projector_version=PROJECTOR_VERSION,
            source_kind=SOURCE_KIND,
            source_id=item["source_id"],
            source_fingerprint=item["source_fingerprint"],
            items=[item],
        )
        result["projection"] = projection
        result["applied"] = True
        queue.update_entry(
            entry["id"],
            {
                "proposed_verdict": {
                    **proposal,
                    "status": "applied",
                    "decided_at": proposal.get("decided_at")
                    or orchestrator._now(),
                    "note": args.note or proposal.get("note"),
                    "source_fingerprint": item["source_fingerprint"],
                    "projection_run_id": str(
                        projection.get("projection_run_id")
                    ),
                }
            },
        )
    return result


def main() -> None:
    parser = argparse.ArgumentParser(
        description=(
            "Operator approval of a research-orchestrator verdict proposal "
            "(TESTED_NOT_SUPPORTED in the Knowledge Bank)."
        )
    )
    parser.add_argument("entry", help="Queue entry id.")
    parser.add_argument("--queue", default=orchestrator.DEFAULT_QUEUE)
    action = parser.add_mutually_exclusive_group()
    action.add_argument("--apply", action="store_true")
    action.add_argument("--decline", action="store_true")
    parser.add_argument("--note", help="Operator note stored with the decision.")
    args = parser.parse_args()
    payload = asyncio.run(run(args))
    print(json.dumps(payload, indent=2, sort_keys=True, default=str))


if __name__ == "__main__":
    main()
