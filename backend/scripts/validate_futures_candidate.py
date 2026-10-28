"""Validate a research candidate on OKX FUTURES history, LONG or SHORT (P8c2).

docs/multi-venue-inventory.md, "Futures-validering (P8c2)". Reads stored
OKX history (P7) only; contract terms and position tiers are read live
from the public OKX API and stored in the result.

Dry-run by default: it checks the candidate, the contract, the fee and the
stored history and prints the plan; nothing runs and nothing is written.
``--apply`` runs the walk-forward, checkpoints completed windows, stores the
result in ``futures_research_validations`` (migration 113; never in
``research_experiments``, which Kraken SPOT readers use) and prints it.
``--strategy KEY`` tests one of the owner's hand-written SHORT strategies
(``futures_short_strategies``) straight from the code, before it is stored:
nothing is checkpointed or recorded, only printed.
``--funding-gaps not-modelled`` (owner's decision 2026-10-28, option A)
runs the windows that start before the first stored funding rate without
funding instead of refusing them; the run is exploratory, needs
``--apply`` to run, and nothing is checkpointed or stored.
``--import-json FILE`` stores an earlier printed report's result instead
(dry-run without ``--apply``); it needs no candidate, symbol or period. A
period longer than 90 days needs ``--long-range-approved``, the owner's
decision per run. ``--test-days`` (only shorter than the
research setting) and ``--anchor`` change the walk-forward windows for this
run; purge, embargo and the challenger gate stay the research settings.
Nothing writes a candidate, Challenger or
Champion, and nothing touches PAPER, Risk Guard, permissions or LIVE.

    python scripts/validate_futures_candidate.py --candidate-id UUID \\
        --symbol BTC/USD:XPERP --start 2026-06-01 --end 2026-09-01
"""
from __future__ import annotations

import argparse
import asyncio
import json
from datetime import datetime, timedelta, timezone
from decimal import Decimal
from typing import Any
from uuid import UUID

from app.config import get_settings
from app.services.backtest_fees import BacktestFeeUnavailable, backtest_fee
from app.services.futures_research_validation import (
    MARKET,
    FUNDING_GAPS_NOT_MODELLED,
    FuturesValidationRefused,
    contract_snapshot,
    futures_strategy_plan,
    futures_validation_record,
    futures_walk_forward_settings,
    futures_windows,
    load_futures_history,
    validate_futures_candidate,
    walk_forward_settings_report,
)
from app.services.market_data.okx_futures import OKXFuturesPublicClient
from app.services.trading_permissions import FUTURES_LEVERAGE_HARD_CAP

MAX_DAYS_WITHOUT_APPROVAL = 90


def _utc(value: str) -> datetime:
    parsed = datetime.fromisoformat(value)
    if parsed.tzinfo is None:
        parsed = parsed.replace(tzinfo=timezone.utc)
    return parsed.astimezone(timezone.utc)


def check_request(args: argparse.Namespace) -> tuple[datetime, datetime, Decimal]:
    start, end = _utc(args.start), _utc(args.end)
    if start >= end:
        raise SystemExit("--start must be before --end")
    if end > datetime.now(timezone.utc):
        raise SystemExit("--end may not be in the future")
    if end - start > timedelta(days=MAX_DAYS_WITHOUT_APPROVAL) and not args.long_range_approved:
        raise SystemExit(
            f"a period over {MAX_DAYS_WITHOUT_APPROVAL} days needs "
            "--long-range-approved (the owner's decision for this run)"
        )
    if Decimal(args.capital) <= 0:
        raise SystemExit("--capital must be positive")
    leverage = Decimal(args.leverage)
    if not Decimal("1") <= leverage <= FUTURES_LEVERAGE_HARD_CAP:
        raise SystemExit(f"--leverage must be between 1 and {FUTURES_LEVERAGE_HARD_CAP}")
    if ":" not in args.symbol:
        raise SystemExit("--symbol must be a futures symbol such as BTC/USD:XPERP")
    return start, end, leverage


async def run(
    args: argparse.Namespace,
    *,
    settings: Any,
    research_repository: Any,
    history_repository: Any,
    client: Any,
    checkpoint_repository: Any | None = None,
    record_repository: Any | None = None,
) -> dict[str, Any]:
    start, end, leverage = check_request(args)
    symbol = args.symbol.strip().upper()
    unsaved = getattr(args, "strategy", None)
    exploratory = getattr(args, "funding_gaps", "refuse") == "not-modelled"
    if exploratory:
        # Windows without published funding: printed, never kept.
        checkpoint_repository = record_repository = None
    if unsaved:
        # A strategy straight from futures_short_strategies, never stored:
        # no checkpoint and no stored result (both need a candidate row).
        candidate = unsaved_strategy_candidate(args)
        checkpoint_repository = record_repository = None
    else:
        candidate = await research_repository.get_strategy_candidate(
            candidate_id=UUID(args.candidate_id)
        )
        if candidate is None:
            raise SystemExit("candidate not found")
    report: dict[str, Any] = {
        "candidate_id": str(candidate["id"]), "market": MARKET, "symbol": symbol,
        "apply": bool(args.apply), "start": start.isoformat(), "end": end.isoformat(),
        **({"unsaved_strategy": candidate["title"], "stored": False} if unsaved else {}),
        **({"funding_gaps": FUNDING_GAPS_NOT_MODELLED, "stored": False} if exploratory else {}),
        "leverage": str(leverage), "capital": args.capital,
    }
    try:
        settings = futures_walk_forward_settings(
            settings,
            test_days=getattr(args, "test_days", None),
            anchor=getattr(args, "anchor", None),
        )
        windows = futures_windows(settings, start=start, end=end)
        report["walk_forward_settings"] = walk_forward_settings_report(settings)
        report["windows_planned"] = len(windows)
        fee = backtest_fee(settings, venue="okx", market_type="FUTURES")
        plan = futures_strategy_plan(candidate)
        spec = await client.resolve(
            symbol, pinned_instrument_id=settings.okx_futures_instrument_pin_map.get(symbol)
        )
        tiers = await client.fetch_position_tiers(spec)
        history = await load_futures_history(
            repository=history_repository, symbol=symbol, plan=plan,
            start=start, end=end, min_candles=settings.quant_min_candles,
        )
    except (BacktestFeeUnavailable, FuturesValidationRefused) as exc:
        report["refused"] = getattr(exc, "reason_code", "refused")
        report["detail"] = str(exc)
        return report
    report.update({
        # A two-sided plan takes each position's side from its signal.
        "direction": "both" if plan.get("two_sided") else plan["side"].value,
        "timeframes": plan["timeframes"],
        "fee_bps": str(fee.fee_bps),
        "contract": contract_snapshot(spec, tiers),
        "history": {
            "trade_candles": {str(k): len(v) for k, v in history["candle_sets"].items()},
            "mark_candles": len(history["mark_bars"]),
            "funding_rates": len(history["funding"]),
            "funding_interval_minutes": history["funding_interval_minutes"],
        },
    })
    if not args.apply:
        return report
    try:
        report["result"] = await validate_futures_candidate(
            candidate=candidate, settings=settings, symbol=symbol, spec=spec,
            tiers=tiers, history=history, plan=plan, start=start, end=end,
            leverage=leverage, initial_capital=Decimal(args.capital),
            checkpoint_repository=checkpoint_repository,
            funding_gaps=FUNDING_GAPS_NOT_MODELLED if exploratory else "refuse",
        )
    except FuturesValidationRefused as exc:
        report["refused"] = exc.reason_code
        report["detail"] = str(exc)
        return report
    if record_repository is not None:
        report["record"] = await record_repository.record_validation(
            futures_validation_record(report["result"], source="validation_run")
        )
    return report


async def import_json(
    args: argparse.Namespace, *, research_repository: Any, record_repository: Any | None
) -> dict[str, Any]:
    """Store the ``result`` of an earlier printed report (dry-run without
    ``--apply``). The candidate must still exist."""
    with open(args.import_json, encoding="utf-8") as handle:
        payload = json.load(handle)
    result = payload.get("result") if isinstance(payload, dict) else None
    if not isinstance(result, dict):
        raise SystemExit("--import-json: the file has no 'result' (was it run with --apply?)")
    try:
        row = futures_validation_record(
            result, source="json_import", source_file=args.import_json
        )
    except FuturesValidationRefused as exc:
        return {"import_json": args.import_json, "refused": exc.reason_code, "detail": str(exc)}
    candidate = await research_repository.get_strategy_candidate(
        candidate_id=UUID(row["candidate_id"])
    )
    if candidate is None:
        raise SystemExit("candidate not found")
    report = {
        "import_json": args.import_json, "apply": bool(args.apply),
        "candidate_id": row["candidate_id"], "symbol": row["symbol"],
        "direction": row["direction"], "gate_eligible": row["gate_eligible"],
        "validation_version": row["validation_version"],
        "checkpoint_fingerprint": row["checkpoint_fingerprint"],
    }
    if args.apply and record_repository is not None:
        report["record"] = await record_repository.record_validation(row)
    return report


def unsaved_strategy_candidate(args: argparse.Namespace) -> dict[str, Any]:
    """The owner's hand-written strategy as an in-memory candidate, to test
    it before anything is stored (``--strategy``)."""
    from app.services.futures_short_strategies import STRATEGIES, candidate_fields

    key = args.strategy
    if key not in STRATEGIES:
        raise SystemExit(f"unknown strategy: {key}")
    variant = getattr(args, "variant", None) or "full"
    options: dict[str, Any] = {"variant": variant}
    if key == "bearish-trend-short":
        options["regime_1d"] = not getattr(args, "no_regime", False)
    else:
        options["regime_4h"] = not getattr(args, "no_regime", False)
        options["timeframe"] = getattr(args, "fade_timeframe", None) or 60
    fields = candidate_fields(STRATEGIES[key](**options))
    return {
        "id": str(fields["candidate_id"]), "title": fields["title"],
        "lineage": fields["lineage"], "strategy_type": fields["strategy_type"],
        "genome": fields["genome"],
    }


def parser() -> argparse.ArgumentParser:
    result = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    result.add_argument("--candidate-id")
    result.add_argument("--symbol")
    result.add_argument("--start", help="UTC date or datetime")
    result.add_argument("--end", help="UTC date or datetime (exclusive)")
    result.add_argument(
        "--strategy", default=None,
        choices=("bearish-trend-short", "overbought-fade-short"),
        help="test the owner's hand-written strategy without storing it (no checkpoint, no record)",
    )
    result.add_argument("--variant", choices=("full", "approx"), default="full",
                        help="with --strategy: v2-full (default) or v1-approx")
    result.add_argument("--fade-timeframe", type=int, choices=(15, 60), default=60,
                        help="with --strategy overbought-fade-short")
    result.add_argument("--no-regime", action="store_true",
                        help="with --strategy: leave out the higher-timeframe regime filter")
    result.add_argument(
        "--funding-gaps", choices=("refuse", "not-modelled"), default="refuse",
        help="not-modelled: run windows before the first stored funding rate without "
             "funding (exploratory, never stored; owner's decision 2026-10-28)",
    )
    result.add_argument(
        "--import-json", default=None,
        help="store the result of an earlier printed report (dry-run without --apply)",
    )
    result.add_argument("--leverage", default="1", help="1..3, default 1")
    result.add_argument(
        "--test-days", type=int, default=None,
        help="shorter walk-forward test windows (7..research test days); default: research setting",
    )
    result.add_argument(
        "--anchor", choices=("train", "test_start"), default=None,
        help="walk-forward anchor; default: research setting",
    )
    result.add_argument(
        "--capital", default="100",
        help="capital per test window in the price currency (default 100, as Kraken research)",
    )
    result.add_argument(
        "--apply", action="store_true",
        help="run, checkpoint and store the result (default: dry-run)",
    )
    result.add_argument(
        "--long-range-approved", action="store_true",
        help=f"allow more than {MAX_DAYS_WITHOUT_APPROVAL} days (owner's decision)",
    )
    return result


async def main() -> None:
    args = parser().parse_args()
    if args.strategy and args.candidate_id:
        raise SystemExit("--strategy and --candidate-id exclude each other")
    if not args.import_json and not all(
        (args.candidate_id or args.strategy, args.symbol, args.start, args.end)
    ):
        raise SystemExit(
            "--candidate-id (or --strategy), --symbol, --start and --end are required"
        )
    settings = get_settings()
    if settings.database_backend != "postgres":
        raise SystemExit("futures validation requires DATABASE_BACKEND=postgres")
    from app.services.postgres_repositories import (
        PostgresFuturesResearchRepository,
        PostgresVenueHistoryRepository,
    )
    from app.services.research_repository import PostgresResearchRepository

    research = PostgresResearchRepository(database_url=settings.database_url)
    records = PostgresFuturesResearchRepository(database_url=settings.database_url)
    if args.import_json:
        report = await import_json(
            args, research_repository=research, record_repository=records
        )
        print(json.dumps(report, sort_keys=True, default=str))
        return
    report = await run(
        args,
        settings=settings,
        research_repository=research,
        checkpoint_repository=research,
        record_repository=records,
        history_repository=PostgresVenueHistoryRepository(database_url=settings.database_url),
        client=OKXFuturesPublicClient(
            base_url=settings.okx_api_url, user_agent=settings.okx_http_user_agent,
        ),
    )
    print(json.dumps(report, sort_keys=True, default=str))


if __name__ == "__main__":
    asyncio.run(main())
