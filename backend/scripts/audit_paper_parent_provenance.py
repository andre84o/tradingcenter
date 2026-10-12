"""Read-only, no-backtest audit of original PAPER parent evidence.

Usage:
  python -m scripts.audit_paper_parent_provenance --lineage momentum-day --symbol BTC/USD

Reads existing evidence and prospective registration but neither enrolls nor
advances an epoch. Never backfills missing genomes or changes research gates.
"""
from __future__ import annotations

import argparse
import asyncio
import json

from app.config import get_settings
from app.services.learning_analysis_repository import PostgresLearningAnalysisRepository
from app.services.paper_parent_evidence_audit import audit_paper_parent_evidence


async def run(*, lineage: str, symbol: str) -> dict:
    repository = PostgresLearningAnalysisRepository(
        database_url=get_settings().database_url
    )
    return await audit_paper_parent_evidence(
        repository=repository,
        lineage=lineage,
        symbol=symbol,
    )


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--lineage", required=True)
    parser.add_argument("--symbol", required=True)
    args = parser.parse_args()
    result = asyncio.run(run(lineage=args.lineage, symbol=args.symbol))
    print(json.dumps(result, indent=2, sort_keys=True, default=str))


if __name__ == "__main__":
    main()
