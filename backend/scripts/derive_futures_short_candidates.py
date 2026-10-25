"""Derive SHORT futures candidates from parked research ideas (B1).

docs/multi-venue-inventory.md, "SHORT-kandidater ur parkerade idéer (B1)".
Without arguments it lists every candidate parked for short-side execution
and why it can or cannot be derived (read-only). ``--candidate-id`` (one or
more) or ``--all-eligible`` show the derived candidates; with ``--apply
--operator-approved`` they are stored as frozen ``manual`` draft candidates
(idempotent per design fingerprint). The parked idea is never changed, and
nothing validates the derived candidate automatically: a futures validation
is the owner's decision per run (``validate_futures_candidate.py``). Nothing
touches PAPER, Risk Guard, permissions or LIVE.

    python scripts/derive_futures_short_candidates.py
    python scripts/derive_futures_short_candidates.py --all-eligible \\
        --atr-multiple 2 --take-profit-rr 2 --apply --operator-approved
"""
from __future__ import annotations

import argparse
import asyncio
import json
from typing import Any

from app.config import get_settings
from app.services.futures_short_derivation import (
    ShortDerivationRefused,
    derive_short_futures_candidate,
    parked_short_refusal,
)


def _summary(candidate: dict[str, Any]) -> dict[str, Any]:
    spec = (candidate.get("genome") or {}).get("rule_spec") or {}
    return {
        "candidate_id": str(candidate["id"]),
        "title": candidate.get("full_name") or candidate.get("title"),
        "direction": spec.get("direction"),
        "entry_rules": len(spec.get("entry_rules") or []),
        "exit_rules": len(spec.get("exit_rules") or []),
        "refusal": parked_short_refusal(candidate),
    }


async def run(args: argparse.Namespace, *, repository: Any) -> dict[str, Any]:
    if args.apply and not args.operator_approved:
        raise SystemExit("--apply needs --operator-approved (the owner's decision)")
    parked = await repository.list_parked_short_side_candidates(limit=args.limit)
    listing = [_summary(c) for c in parked]
    report: dict[str, Any] = {
        "parked": len(parked),
        "eligible": sum(1 for row in listing if row["refusal"] is None),
        "candidates": listing,
        "apply": bool(args.apply),
    }
    wanted = set(args.candidate_id or [])
    if not wanted and not args.all_eligible:
        return report
    by_id = {str(c["id"]): c for c in parked}
    unknown = sorted(wanted - set(by_id))
    if unknown:
        raise SystemExit(f"not a parked short-side candidate: {', '.join(unknown)}")
    selected = (
        [c for c in parked if parked_short_refusal(c) is None]
        if args.all_eligible else [by_id[i] for i in sorted(wanted)]
    )
    derived: list[dict[str, Any]] = []
    for candidate in selected:
        try:
            fields = derive_short_futures_candidate(
                candidate,
                atr_multiple=args.atr_multiple,
                take_profit_rr=None if args.no_take_profit else args.take_profit_rr,
                atr_timeframe_minutes=args.atr_timeframe_minutes,
            )
        except ShortDerivationRefused as exc:
            derived.append({"base_candidate_id": str(candidate["id"]),
                            "refused": exc.reason_code, "detail": str(exc)})
            continue
        row = {
            "base_candidate_id": str(candidate["id"]),
            "candidate_id": str(fields["candidate_id"]),
            "title": fields["title"],
            "side": fields["plan_side"],
            "research_entry_risk": fields["genome"]["research_entry_risk"],
            "design_fingerprint": fields["design_fingerprint"],
        }
        if args.apply:
            stored, created = await repository.create_manual_research_candidate(
                **{k: v for k, v in fields.items() if k != "plan_side"}
            )
            row.update(stored_id=str(stored["id"]), created=created,
                       full_name=stored.get("full_name"))
        derived.append(row)
    report["derived"] = derived
    return report


def parser() -> argparse.ArgumentParser:
    result = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    result.add_argument("--candidate-id", action="append", help="parked idea to derive (repeatable)")
    result.add_argument("--all-eligible", action="store_true", help="derive every eligible idea")
    result.add_argument("--atr-multiple", default="2", help="ATR stop distance, 0.5..6 (default 2)")
    result.add_argument("--take-profit-rr", default="2", help="take-profit in R, 0.5..10 (default 2)")
    result.add_argument("--no-take-profit", action="store_true", help="stop-loss only")
    result.add_argument("--atr-timeframe-minutes", type=int, default=None,
                        help="ATR timeframe; default the strategy's smallest timeframe")
    result.add_argument("--limit", type=int, default=500)
    result.add_argument("--apply", action="store_true", help="store the derived candidates")
    result.add_argument("--operator-approved", action="store_true",
                        help="required with --apply: the owner approved this derivation")
    return result


async def main() -> None:
    args = parser().parse_args()
    settings = get_settings()
    if settings.database_backend != "postgres":
        raise SystemExit("needs DATABASE_BACKEND=postgres")
    from app.services.strategy_candidate_repository import (
        PostgresStrategyCandidateRepository,
    )

    report = await run(
        args, repository=PostgresStrategyCandidateRepository(database_url=settings.database_url)
    )
    print(json.dumps(report, sort_keys=True, default=str, ensure_ascii=False))


if __name__ == "__main__":
    asyncio.run(main())
