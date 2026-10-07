from __future__ import annotations

import argparse
import asyncio
import json
from app.config import get_settings
from app.services.paper_experiment_repository import (
    PostgresPaperExperimentRepository,
)


def _json_object(value: str) -> dict:
    parsed = json.loads(value)
    if not isinstance(parsed, dict):
        raise argparse.ArgumentTypeError("expected a JSON object")
    return parsed


def _json_array(value: str) -> list:
    parsed = json.loads(value)
    if not isinstance(parsed, list):
        raise argparse.ArgumentTypeError("expected a JSON array")
    return parsed


async def main() -> None:
    parser = argparse.ArgumentParser(
        description=(
            "Create and explicitly start a bounded PAPER sizing experiment. "
            "Runtime variants may change only approved ephemeral sizing inputs; "
            "the tool never mutates stored genomes or bypasses Risk Guard, "
            "Champion or execution authority. Runtime effects require "
            "PAPER_EXPERIMENT_RUNTIME_ENABLED=true."
        )
    )
    parser.add_argument("--key", required=True)
    parser.add_argument("--name", required=True)
    parser.add_argument("--hypothesis", required=True)
    parser.add_argument(
        "--assignment-salt",
        required=True,
        help=(
            "Frozen assignment salt. Required so experiment creation "
            "is reproducible and safe to rerun."
        ),
    )
    parser.add_argument(
        "--variants-json",
        type=_json_array,
        required=True,
        help=(
            "Explicit Control/Treatment variants. Runtime v1 supports "
            "bounded entry_cash_pct only and requires every variant "
            "to define the same parameter keys with different values."
        ),
    )
    parser.add_argument(
        "--metrics-json",
        type=_json_object,
        default={
            "primary": "economic_pnl_after_entry_ai_cost_usd",
            "secondary": [
                "net_return_pct",
                "mfe_pct",
                "mae_pct",
                "exchange_fee_usd",
                "slippage_cost_usd",
            ],
        },
    )
    parser.add_argument(
        "--assign-active-agents",
        action="store_true",
    )
    parser.add_argument(
        "--start",
        action="store_true",
        help="Append STARTED after assignments. Exposure logging begins only then.",
    )
    args = parser.parse_args()

    settings = get_settings()
    repository = PostgresPaperExperimentRepository(
        database_url=settings.database_url
    )
    experiment, created = await repository.create_experiment(
        experiment_key=args.key,
        name=args.name,
        hypothesis=args.hypothesis,
        assignment_salt=args.assignment_salt,
        variants=args.variants_json,
        metrics_contract=args.metrics_json,
    )

    assignments = []
    if args.assign_active_agents:
        for agent in await repository.list_active_paper_agents():
            assignment = await repository.assign_agent(
                experiment_id=experiment["id"],
                agent_id=agent["id"],
            )
            assignments.append(
                {
                    "agent_number": agent["agent_number"],
                    "lineage": agent["lineage"],
                    "variant_key": assignment["variant_key"],
                }
            )

    event = None
    if args.start:
        event = await repository.append_event(
            experiment_id=experiment["id"],
            event_type="started",
            details={
                "operator_explicit": True,
                "treatment_execution_authority": False,
                "runtime_effect_scope": "risk_sizing_only",
            },
        )

    print(
        json.dumps(
            {
                "experiment_id": str(experiment["id"]),
                "created": created,
                "definition_fingerprint": (
                    experiment["definition_fingerprint"]
                ),
                "assignments": assignments,
                "event": event,
                "authority": experiment["authority"],
            },
            indent=2,
            default=str,
        )
    )


if __name__ == "__main__":
    asyncio.run(main())
