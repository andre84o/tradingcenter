"""Strategy Lab strategies through the step 5b research chain.

A Strategy Lab strategy is built from an approved AI proposal
(app.services.strategy_lab_proposals): one frozen ``research_rule_spec_v1``
candidate per timeframe in ``strategy_candidates``, lineage
``strategy-lab-<12 hex>``, design version ``strategy-lab-candidates-v<n>-<tf>``.
This runner does not freeze specs in code like the other step 5b runners: it
loads the stored, built candidate by family and spec and fails closed when
it is missing or was not built by the Strategy Lab. Every subcommand reuses
the step 5b implementation in run_breakout_trend_candidates.py unchanged
(validate with PostgreSQL checkpoints, persist with the historical-validation
Knowledge Bank projection, diagnose, report). ``create`` is a no-op for an
existing candidate (same design fingerprint) and creates the derived
candidate of an approved Research Hub parameter proposal
(``RESEARCH_PARAMETER_OVERRIDES``).

The Research Test-Robot runs it for queue entries with a Strategy Lab
profile:

    $PY scripts/run_strategy_lab_candidates.py validate \\
        --family strategy-lab-3f2a9c1e0000 --spec v1-5m --only A

Zero PAPER/LIVE authority.
"""

from __future__ import annotations

import argparse
import asyncio
import importlib.util
import json
import re
from pathlib import Path
from typing import Any
from uuid import UUID

from app.services.strategy_lab_spec import (
    CANDIDATE_ORIGIN,
    DESIGN_VERSION_PREFIX,
    LINEAGE_PREFIX,
)

_BREAKOUT_PATH = Path(__file__).with_name("run_breakout_trend_candidates.py")
_SPEC = importlib.util.spec_from_file_location(
    "run_breakout_trend_candidates", _BREAKOUT_PATH
)
step5b = importlib.util.module_from_spec(_SPEC)
_SPEC.loader.exec_module(step5b)

# Strategy Lab specs live in the database, not in this file; the
# orchestrator resolves them with load_candidates().
SPEC_VERSIONS: dict[str, dict[str, Any]] = {}
_FAMILY = re.compile(r"^strategy-lab-[0-9a-f]{12}$")
_SPEC_RE = re.compile(r"^v[1-9][0-9]{0,2}-[0-9]+[mhd]$")


class StrategyLabCandidateMissing(LookupError):
    pass


def design_version(spec: str) -> str:
    return f"{DESIGN_VERSION_PREFIX}-{spec}"


def candidate_from_row(row: dict[str, Any]) -> dict[str, Any]:
    evidence = row.get("evidence") or {}
    if evidence.get("origin") != CANDIDATE_ORIGIN:
        raise StrategyLabCandidateMissing(
            f"candidate {row.get('id')} was not built by the Strategy Lab"
        )
    return {
        "label": "A",
        "id": UUID(str(row["id"])),
        "fingerprint": evidence["manual_design_fingerprint"],
        "title": row["title"],
        "strategy_type": row["strategy_type"],
        "lineage": row["lineage"],
        "hypothesis": row.get("hypothesis") or {},
        "evidence": evidence,
        "genome": row["genome"],
    }


async def _fetch(database_url: str, family: str, spec: str) -> list[dict[str, Any]]:
    from psycopg import AsyncConnection
    from psycopg.rows import dict_row

    conn = await AsyncConnection.connect(database_url, row_factory=dict_row)
    try:
        async with conn.cursor() as cur:
            await cur.execute(
                """
                select * from public.strategy_candidates
                 where lineage = %s
                   and origin_type = 'manual'
                   and evidence->>'origin' = %s
                   and evidence->>'design_version' = %s
                   and evidence->'provenance'->'parameter_overrides' is null
                 order by created_at, id
                """,
                (family, CANDIDATE_ORIGIN, design_version(spec)),
            )
            return [dict(r) for r in await cur.fetchall()]
    finally:
        await conn.close()


def load_candidates(family: str, spec: str, *, fetch=None) -> list[dict[str, Any]]:
    """The one frozen Strategy Lab candidate for a family and spec."""
    if not _FAMILY.match(family or "") or not family.startswith(LINEAGE_PREFIX):
        raise StrategyLabCandidateMissing(f"{family!r} is not a Strategy Lab family")
    if not _SPEC_RE.match(spec or ""):
        raise StrategyLabCandidateMissing(f"{spec!r} is not a Strategy Lab spec")
    if fetch is None:
        from app.config import get_settings

        settings = get_settings()
        if not settings.database_url:
            raise StrategyLabCandidateMissing("DATABASE_URL is required to load a Strategy Lab strategy")
        rows = asyncio.run(_fetch(settings.database_url, family, spec))
    else:
        rows = fetch(family, spec)
    if len(rows) != 1:
        raise StrategyLabCandidateMissing(
            f"{family} spec {spec}: expected one built Strategy Lab candidate, found {len(rows)}"
        )
    return [candidate_from_row(rows[0])]


COMMANDS = {
    name: step5b.COMMANDS[name]
    for name in ("plan", "create", "validate", "persist", "diagnose", "report")
}


def main() -> None:
    parser = argparse.ArgumentParser(
        description=(
            "Strategy Lab strategies (built from approved AI proposals) "
            "through the step 5b chain. Research-only; zero PAPER/LIVE authority."
        )
    )
    parser.add_argument("command", choices=sorted(COMMANDS))
    parser.add_argument("--family", required=True, help="e.g. strategy-lab-3f2a9c1e0000")
    parser.add_argument("--spec", required=True, help="e.g. v1-5m")
    parser.add_argument("--only", help="Candidate labels (only A exists).")
    parser.add_argument("--candidate", help="diagnose: one candidate label.")
    parser.add_argument("--symbol", help="diagnose: one symbol, e.g. BTC/USD.")
    parser.add_argument("--previous-candidate-id")
    parser.add_argument("--apply", action="store_true")
    parser.add_argument("--force", action="store_true")
    parser.add_argument("--output-dir", default="/var/lib/tradingcenter/strategy-lab")
    parser.add_argument("--output", help="Write the command result as JSON.")
    parser.add_argument(
        "--diagnosis-file",
        help="persist: store this `diagnose --output` file in the summaries.",
    )
    parser.add_argument(
        "--days", type=int, default=3,
        help="diagnose: trailing days for per-rule pass rates.",
    )
    args = parser.parse_args()

    step5b.SPEC_VERSION = design_version(args.spec)
    step5b.RUN_SUMMARY_KEY = "strategy_lab_run_v1"
    try:
        frozen = load_candidates(args.family, args.spec)
    except StrategyLabCandidateMissing as exc:
        raise SystemExit(str(exc)) from exc
    candidates = step5b._selected(frozen, args.candidate or args.only)
    payload = asyncio.run(COMMANDS[args.command](args, candidates))
    text = json.dumps(payload, indent=2, sort_keys=True, default=str)
    if args.output:
        Path(args.output).write_text(text + "\n", encoding="utf-8")
        print(f"output={args.output}")
    if args.command in {"plan", "report"}:
        print(text)


if __name__ == "__main__":
    main()
