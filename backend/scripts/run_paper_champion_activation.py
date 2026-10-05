from __future__ import annotations

import argparse
import asyncio
import json

from app.config import get_settings
from app.services.paper_activation import (
    ACTIVE,
    PostgresPaperActivationRepository,
)


async def _run(args: argparse.Namespace) -> dict:
    settings = get_settings()
    if settings.database_backend != "postgres":
        raise RuntimeError(
            "Champion PAPER Activation requires DATABASE_BACKEND=postgres"
        )
    if not settings.paper_champion_activation_enabled:
        raise RuntimeError(
            "PAPER_CHAMPION_ACTIVATION_ENABLED must be true"
        )

    repository = PostgresPaperActivationRepository(
        database_url=settings.database_url
    )

    if args.sync_pending:
        activation = (
            await repository.ensure_pending_for_current_champion()
        )
        return {
            "action": "sync_pending",
            "activation": activation,
            "execution_enabled": (
                settings.paper_champion_execution_enabled
            ),
        }

    if args.activation_id is None or not args.to_status:
        raise RuntimeError(
            "--activation-id and --to-status are required for transitions"
        )

    evidence = {
        "operator_approved": bool(args.operator_approved),
        "no_lookahead_approved": bool(
            args.no_lookahead_approved
        ),
    }
    if args.evidence_json:
        extra = json.loads(args.evidence_json)
        if not isinstance(extra, dict):
            raise RuntimeError("--evidence-json must be a JSON object")
        evidence.update(extra)

    if (
        args.to_status.upper() == ACTIVE
        and not args.operator_approved
    ):
        raise RuntimeError(
            "ACTIVE requires explicit --operator-approved"
        )

    event = await repository.transition(
        activation_id=args.activation_id,
        to_status=args.to_status,
        reason_code=args.reason_code,
        actor=args.actor,
        evidence=evidence,
        execution_enabled=settings.paper_champion_execution_enabled,
        birth_capital_usd=settings.agent_birth_capital_usd,
        day_max_hold_minutes=settings.day_max_hold_minutes,
        swing_max_hold_minutes=settings.swing_max_hold_minutes,
    )
    return {
        "action": "transition",
        "event": event,
        "execution_enabled": settings.paper_champion_execution_enabled,
    }


def main() -> None:
    parser = argparse.ArgumentParser(
        description=(
            "Explicit operator entrypoint for Champion PAPER Activation v1. "
            "It cannot create a promotion and respects the global execution "
            "kill switch."
        )
    )
    parser.add_argument(
        "--sync-pending",
        action="store_true",
        help=(
            "Register the current PROMOTED/ROLLBACK Champion as PENDING. "
            "Never grants execution authority."
        ),
    )
    parser.add_argument("--activation-id", type=int)
    parser.add_argument(
        "--to-status",
        choices=["ACTIVE", "DRAINING", "SUSPENDED", "REVOKED"],
    )
    parser.add_argument(
        "--reason-code",
        default="OPERATOR_STATE_TRANSITION",
    )
    parser.add_argument(
        "--actor",
        default="operator:cli",
    )
    parser.add_argument(
        "--operator-approved",
        action="store_true",
    )
    parser.add_argument(
        "--no-lookahead-approved",
        action="store_true",
    )
    parser.add_argument(
        "--evidence-json",
        default="",
    )
    args = parser.parse_args()

    if args.sync_pending and (
        args.activation_id is not None or args.to_status
    ):
        parser.error(
            "--sync-pending cannot be combined with a transition"
        )
    if not args.sync_pending and args.activation_id is None:
        parser.error(
            "choose --sync-pending or provide --activation-id"
        )

    result = asyncio.run(_run(args))
    print(json.dumps(result, default=str, sort_keys=True))


if __name__ == "__main__":
    main()
