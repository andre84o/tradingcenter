"""Create the owner's hand-written SHORT futures strategies (B2).

docs/multi-venue-inventory.md, "Handskrivna SHORT-strategier (B2)". Shows the
frozen ``v1-approx`` genomes of "Bearish Trend Short v1" (4h) and "Overbought
Fade Short" (1h or 15m) as ``v2-full`` (default; the owner's rules on the
futures engine v2) or ``v1-approx``, with the choices and approximations
listed (dry-run by default);
``--apply --operator-approved`` stores them as frozen ``manual`` draft
candidates (idempotent per design fingerprint). Nothing validates them
automatically: a futures validation is the owner's decision per run
(``validate_futures_candidate.py``). Nothing touches PAPER, Risk Guard,
permissions or LIVE.

    python scripts/create_futures_short_strategies.py
    python scripts/create_futures_short_strategies.py --apply --operator-approved
"""
from __future__ import annotations

import argparse
import asyncio
import json
from typing import Any

from app.config import get_settings
from app.services.futures_short_strategies import STRATEGIES, candidate_fields


def build(args: argparse.Namespace) -> list[dict[str, Any]]:
    keys = args.strategy or sorted(STRATEGIES)
    unknown = sorted(set(keys) - set(STRATEGIES))
    if unknown:
        raise SystemExit(f"unknown strategy: {', '.join(unknown)}")
    built = []
    for key in keys:
        options: dict[str, Any] = (
            {"regime_1d": not args.no_regime} if key == "bearish-trend-short"
            else {"regime_4h": not args.no_regime, "timeframe": args.fade_timeframe}
        )
        options["variant"] = args.variant
        built.append(candidate_fields(STRATEGIES[key](**options)))
    return built


async def run(args: argparse.Namespace, *, repository: Any | None) -> dict[str, Any]:
    if args.apply and not args.operator_approved:
        raise SystemExit("--apply needs --operator-approved (the owner's decision)")
    report: dict[str, Any] = {"apply": bool(args.apply), "strategies": []}
    for fields in build(args):
        row = {
            "candidate_id": str(fields["candidate_id"]),
            "title": fields["title"],
            "side": fields["plan_side"],
            "timeframes": fields["plan_timeframes"],
            "approximations": fields["hypothesis"]["approximations"],
            "design_fingerprint": fields["design_fingerprint"],
        }
        if args.apply:
            stored, created = await repository.create_manual_research_candidate(
                **{k: v for k, v in fields.items() if not k.startswith("plan_")}
            )
            row.update(stored_id=str(stored["id"]), created=created,
                       full_name=stored.get("full_name"))
        report["strategies"].append(row)
    return report


def parser() -> argparse.ArgumentParser:
    result = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    result.add_argument("--strategy", action="append", choices=sorted(STRATEGIES),
                        help="one strategy (repeatable); default both")
    result.add_argument("--variant", choices=("full", "approx"), default="full",
                        help="full: the owner's rules (futures engine v2); approx: v1-approx")
    result.add_argument("--fade-timeframe", type=int, choices=(15, 60), default=60,
                        help="Overbought Fade Short timeframe (15 only with --variant full)")
    result.add_argument("--no-regime", action="store_true",
                        help="leave out the higher-timeframe regime filter")
    result.add_argument("--apply", action="store_true", help="store the candidates")
    result.add_argument("--operator-approved", action="store_true",
                        help="required with --apply: the owner approved these candidates")
    return result


async def main() -> None:
    args = parser().parse_args()
    repository = None
    if args.apply:
        settings = get_settings()
        if settings.database_backend != "postgres":
            raise SystemExit("needs DATABASE_BACKEND=postgres")
        from app.services.strategy_candidate_repository import (
            PostgresStrategyCandidateRepository,
        )

        repository = PostgresStrategyCandidateRepository(database_url=settings.database_url)
    report = await run(args, repository=repository)
    print(json.dumps(report, sort_keys=True, default=str, ensure_ascii=False))


if __name__ == "__main__":
    asyncio.run(main())
