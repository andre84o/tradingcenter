"""Research robustness reports by hand: Volatility Intelligence v1 and Monte
Carlo Stress Testing v1 of stored walk-forward experiments
(docs/research-robustness.md).

Reads stored experiments, their windows and closed historical candles; never
runs a backtest, never calls an AI provider and has no PAPER/LIVE, Risk
Guard or promotion authority. Without ``--apply`` it only prints; with
``--apply`` it stores one append-only row per report in
``research_robustness_reports`` (an unchanged input is stored once).

    set -a; source /etc/tradingcenter/.env; set +a
    $PY scripts/run_research_robustness.py experiment --experiment-id <uuid> [--apply]
    $PY scripts/run_research_robustness.py entry --entry-id <queue entry> [--apply]
    $PY scripts/run_research_robustness.py pending --limit 2 [--apply]
    $PY scripts/run_research_robustness.py current --symbol BTC/USD --timeframe 60

Run it from a research clone, never from the deploy checkout.
"""

from __future__ import annotations

import argparse
import asyncio
import json
import sys
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any
from uuid import UUID

BACKEND_DIR = Path(__file__).resolve().parents[1]
if str(BACKEND_DIR) not in sys.path:
    sys.path.insert(0, str(BACKEND_DIR))

from app.services.monte_carlo_stress import (  # noqa: E402
    DEFAULT_SEED,
    MAX_SIMULATIONS,
    MIN_SIMULATIONS,
)


def _services():
    from app.config import get_settings
    from app.services.repository_factory import (
        create_backtest_repository,
        create_research_results_repository,
    )
    from app.services.research_robustness import PostgresResearchRobustnessRepository

    settings = get_settings()
    if settings.database_backend.strip().lower() != "postgres" or not settings.database_url:
        raise SystemExit("research robustness reports require DATABASE_BACKEND=postgres")
    return {
        "settings": settings,
        "results_repository": create_research_results_repository(settings),
        "candle_repository": create_backtest_repository(settings),
        "robustness_repository": PostgresResearchRobustnessRepository(database_url=settings.database_url),
        "exchange": settings.market_data_provider.lower(),
    }


def _simulations(value: str) -> int:
    number = int(value)
    if not MIN_SIMULATIONS <= number <= MAX_SIMULATIONS:
        raise argparse.ArgumentTypeError(f"between {MIN_SIMULATIONS} and {MAX_SIMULATIONS}")
    return number


def _summary(row: dict[str, Any]) -> dict[str, Any]:
    report = row.get("report") or {}
    out = {
        "report_kind": row["report_kind"],
        "status": row["status"],
        "experiment_ids": row["experiment_ids"],
        "symbol": row.get("symbol"),
        "timeframe_minutes": row.get("timeframe_minutes"),
        "reasons": report.get("reasons"),
        "input_fingerprint": row["input_fingerprint"],
    }
    if "stored" in row:
        out["stored"] = row["stored"]
    if row["report_kind"] == "volatility_profile":
        out["states_worked"] = report.get("states_worked")
        out["states_failed"] = report.get("states_failed")
    elif row["report_kind"] == "monte_carlo_stress" and report.get("scenarios"):
        out["probability_negative_net_pnl"] = {
            name: s["probability_negative_net_pnl"] for name, s in report["scenarios"].items()
        }
    elif row["report_kind"] == "joint_stress":
        out["probability_negative_combined_net_pnl"] = report.get("probability_negative_combined_net_pnl")
    return out


async def cmd_experiment(args) -> list[dict[str, Any]]:
    from app.services.research_robustness import analyze_experiment

    services = _services()
    result = await analyze_experiment(
        results_repository=services["results_repository"],
        candle_repository=services["candle_repository"],
        exchange=services["exchange"],
        experiment_id=UUID(args.experiment_id),
        seed=args.seed,
        simulations=args.simulations or services["settings"].research_monte_carlo_simulations,
    )
    rows = result["rows"]
    if args.apply:
        stored = []
        for row in rows:
            saved = await services["robustness_repository"].insert_report(row=row)
            stored.append({**row, "stored": saved is not None})
        rows = stored
    return rows


async def cmd_entry(args) -> list[dict[str, Any]]:
    from app.services.research_queue import Queue, find_entry
    from app.services.research_robustness import analyze_entry_experiments

    services = _services()
    entry = find_entry(Queue(args.queue).load(), args.entry_id)
    return await analyze_entry_experiments(
        results_repository=services["results_repository"],
        candle_repository=services["candle_repository"],
        robustness_repository=services["robustness_repository"],
        exchange=services["exchange"],
        entry=entry,
        seed=args.seed,
        simulations=args.simulations or services["settings"].research_monte_carlo_simulations,
        apply=args.apply,
    )


async def cmd_pending(args) -> list[str]:
    from app.services.research_queue import Queue
    from app.services.research_robustness import pending_entries, record_pending_reports

    services = _services()
    payload = Queue(args.queue).load()
    if not args.apply:
        analysed = await services["robustness_repository"].analysed_experiment_ids()
        return [e["id"] for e in pending_entries(payload, analysed)[: args.limit]]
    return await record_pending_reports(
        payload=payload,
        results_repository=services["results_repository"],
        candle_repository=services["candle_repository"],
        robustness_repository=services["robustness_repository"],
        exchange=services["exchange"],
        max_entries=args.limit,
        simulations=services["settings"].research_monte_carlo_simulations,
    )


async def cmd_current(args) -> dict[str, Any]:
    from app.services.research_timeframe_synthesis import load_research_timeframe_candles
    from app.services.volatility_intelligence import current_volatility, warmup_bars

    services = _services()
    bounds = await services["candle_repository"].get_historical_candle_bounds(
        exchange=services["exchange"], symbol=args.symbol, interval_minutes=args.timeframe,
    ) if args.timeframe not in (30, 180) else None
    end = datetime.now(timezone.utc)
    if bounds and bounds.get("last_open_time"):
        end = min(end, bounds["last_open_time"] + timedelta(minutes=args.timeframe))
    loaded = await load_research_timeframe_candles(
        repository=services["candle_repository"], exchange=services["exchange"], symbol=args.symbol,
        target_interval_minutes=args.timeframe,
        start=end - timedelta(minutes=args.timeframe * warmup_bars(args.timeframe)), end=end,
    )
    return current_volatility(loaded["rows"], symbol=args.symbol, interval_minutes=args.timeframe)


def main() -> None:
    from app.services.research_queue import DEFAULT_QUEUE

    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = parser.add_subparsers(dest="command", required=True)
    for name in ("experiment", "entry", "pending"):
        command = sub.add_parser(name)
        command.add_argument("--apply", action="store_true", help="store the reports")
        command.add_argument("--queue", default=DEFAULT_QUEUE)
        if name != "pending":
            command.add_argument("--seed", type=int, default=DEFAULT_SEED)
            command.add_argument("--simulations", type=_simulations, default=None)
    sub.choices["experiment"].add_argument("--experiment-id", required=True)
    sub.choices["entry"].add_argument("--entry-id", required=True)
    sub.choices["pending"].add_argument("--limit", type=int, default=2)
    current = sub.add_parser("current")
    current.add_argument("--symbol", required=True)
    current.add_argument("--timeframe", type=int, required=True)
    current.add_argument("--queue", default=DEFAULT_QUEUE)
    args = parser.parse_args()
    if getattr(args, "seed", 0) is not None and getattr(args, "seed", 0) < 0:
        raise SystemExit("--seed must be non-negative")

    if args.command == "experiment":
        output: Any = [_summary(r) for r in asyncio.run(cmd_experiment(args))]
    elif args.command == "entry":
        output = [_summary(r) for r in asyncio.run(cmd_entry(args))]
    elif args.command == "pending":
        output = asyncio.run(cmd_pending(args))
    else:
        output = asyncio.run(cmd_current(args))
    print(json.dumps(output, indent=2, default=str, sort_keys=True))


if __name__ == "__main__":
    main()
