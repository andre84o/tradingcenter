"""Backfill the research risk analysis (CVaR, liquidity stress, regime
performance) of finished validation blocks that have none
(app.services.research_risk_backfill; docs/architecture.md, "Research risk
analysis: CVaR, liquidity stress and regime performance", "Backfill").

Reads the blocks' own persisted experiments (``research_experiment_windows``)
and closed historical candles; never runs a backtest, never calls an AI
provider, never changes a test result, verdict, AI analysis or proposal and
has no PAPER, Risk Guard or LIVE authority. Without ``--apply`` it only
prints what it would write. With ``--apply`` it holds the Test-Robot's run
lock (it refuses while a test run is active), backs up the queue file and
writes only ``result.research_analysis[<symbol>]`` of entries that did not
change since they were read. Running it again changes nothing.

    cd /opt/tradingcenter/releases/<sha>/backend
    set -a; source /etc/tradingcenter/.env; set +a
    .venv/bin/python scripts/backfill_research_risk_analysis.py --batch-id <id>            # dry-run
    .venv/bin/python scripts/backfill_research_risk_analysis.py --batch-id <id> --apply

Run it as the queue's owner (``andre``), outside the Test-Robot's slots.
"""

from __future__ import annotations

import argparse
import asyncio
import json
import sys
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

BACKEND_DIR = Path(__file__).resolve().parents[1]
if str(BACKEND_DIR) not in sys.path:
    sys.path.insert(0, str(BACKEND_DIR))


def _parse(argv: list[str] | None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--queue", default=None, help="queue file (default RESEARCH_ORCHESTRATOR_QUEUE_PATH)")
    parser.add_argument("--batch-id", default=None, help="only this validation batch")
    parser.add_argument("--entry-id", default=None, help="only this block entry")
    parser.add_argument("--apply", action="store_true", help="write (default: dry-run, nothing written)")
    parser.add_argument("--retry-unavailable", action="store_true",
                        help="also replace a recorded analysis failure ({status: unavailable})")
    parser.add_argument("--backup", default=None, help="backup file (default next to the queue, timestamped)")
    parser.add_argument("--output", default=None, help="also write the JSON report to this file")
    return parser.parse_args(argv)


async def run(args: argparse.Namespace, *, services: dict[str, Any] | None = None) -> dict[str, Any]:
    from app.services import research_risk_backfill as backfill
    from app.services.research_queue import Queue, locked
    from app.services.research_risk_analysis import parse_stress_scenarios

    services = services or _services()
    settings = services["settings"]
    queue = Queue(args.queue or settings.research_orchestrator_queue_path)
    now = datetime.now(timezone.utc)
    scenarios = parse_stress_scenarios(settings.research_liquidity_stress_scenarios)

    async def body() -> dict[str, Any]:
        payload = queue.load()
        planned = backfill.plan(
            payload, batch_id=args.batch_id, entry_id=args.entry_id,
            retry_unavailable=args.retry_unavailable,
        )
        entries = {e["id"]: e for e in payload["entries"]}
        computed = []
        for item in planned:
            if item["action"] != backfill.CANDIDATE:
                continue
            computed.append(await backfill.compute(
                entries[item["entry_id"]],
                results_repository=services["results_repository"],
                candle_repository=services["candle_repository"],
                exchange=services["exchange"],
                scenarios=scenarios,
                computed_at=now.isoformat(),
            ))
        report: dict[str, Any] = {
            "version": backfill.BACKFILL_VERSION,
            "analysis_version": backfill.RISK_ANALYSIS_VERSION,
            "mode": "apply" if args.apply else "dry-run",
            "queue": str(queue.path),
            "planned": [{k: v for k, v in p.items() if k != "fingerprint"} for p in planned],
            "computed": [{k: v for k, v in c.items() if k != "analysis"} for c in computed],
            "written": [],
            "backup": None,
        }
        preview = json.loads(json.dumps(payload, default=str))
        for item in computed:
            if item.get("outcome") == backfill.READY:
                entry = next(e for e in preview["entries"] if e["id"] == item["entry_id"])
                entry["result"].setdefault("research_analysis", {})[item["symbol"]] = item["analysis"]
        batch_ids = {p["batch_id"] for p in planned if p.get("batch_id")}
        report["batches_after"] = backfill.batch_preview(preview, batch_ids)
        if args.apply:
            backup = Path(args.backup) if args.backup else backfill.default_backup_path(queue.path, now)
            outcomes, written = backfill.apply(queue, computed, planned, backup_to=backup)
            report["written"] = outcomes
            report["backup"] = str(backup) if written else None
        return report

    if not args.apply:
        return await body()
    # The Test-Robot's run lock: no test run may write the queue meanwhile
    # (exits 75 when a run is active, like an overlapping timer run).
    with locked(queue.run_lock_path, blocking=False):
        return await body()


def _services() -> dict[str, Any]:
    from app.config import get_settings
    from app.services.repository_factory import (
        create_backtest_repository,
        create_research_results_repository,
    )

    settings = get_settings()
    if settings.database_backend.strip().lower() != "postgres" or not settings.database_url:
        raise SystemExit("the backfill needs DATABASE_BACKEND=postgres (research_experiment_windows)")
    return {
        "settings": settings,
        "results_repository": create_research_results_repository(settings),
        "candle_repository": create_backtest_repository(settings),
        "exchange": settings.market_data_provider.lower(),
    }


def main(argv: list[str] | None = None) -> int:
    args = _parse(argv)
    report = asyncio.run(run(args))
    text = json.dumps(report, indent=2, default=str, sort_keys=True)
    print(text)
    if args.output:
        Path(args.output).write_text(text + "\n", encoding="utf-8")
    refused = [c for c in report["computed"] if c.get("outcome") == "refused"]
    conflicts = [w for w in report["written"] if w.get("outcome") != "written" and w.get("outcome") != "already_present"]
    print(
        f"backfill mode={report['mode']} planned={len(report['planned'])} "
        f"computed={len(report['computed'])} refused={len(refused)} "
        f"written={sum(1 for w in report['written'] if w.get('outcome') == 'written')} "
        f"conflicts={len(conflicts)} backup={report['backup']}",
        file=sys.stderr,
    )
    return 1 if refused or conflicts else 0


if __name__ == "__main__":
    raise SystemExit(main())
