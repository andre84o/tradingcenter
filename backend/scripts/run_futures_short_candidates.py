"""The owner's SHORT and two-sided (LONG + SHORT) strategies in the Research
Hub, on Kraken price history.

Owner's decision 2026-10-25: a SHORT strategy is tested in the Research Hub
like any other profile, on Kraken's long SPOT price history, through the
futures engine with OKX FUTURES costs (``futures_research_validation``,
"Kraken proxy"): mark = trade candles, a fixed proxy contract, funding not
modelled, gaps in Kraken's history carried over (nothing filled). The result
is labelled ``kraken-price:okx-futures-costs`` and is never OKX futures
evidence; an OKX validation (``validate_futures_candidate.py``) confirms a
passing strategy before anything goes further.

The strategies are the frozen ``v2-full`` genomes of
``app.services.futures_short_strategies``; ``create --apply`` stores one as a
manual draft the first time it is tested (idempotent per design
fingerprint). The subcommands follow the step 5b contract the Test-Robot
calls (create, validate, report, diagnose, persist):

* validate: walk-forward windows over the block period, checkpointed in
  ``research_validation_checkpoints`` under the proxy fingerprint, and the
  run summary file the robot reads;
* report: per-symbol metrics from the checkpointed windows;
* diagnose: no SPOT trade diagnosis (empty, labelled);
* persist: nothing; a SHORT simulation is never written to
  ``research_experiments``, which SPOT readers use.

Zero PAPER/LIVE authority: no order, permission, Risk Guard or Champion.

    $PY scripts/run_futures_short_candidates.py validate --spec v2-4h --only A
"""

from __future__ import annotations

import argparse
import asyncio
import importlib.util
import json
import os
from decimal import Decimal
from pathlib import Path
from typing import Any

from app.config import get_settings
from app.services.futures_backtest import side_check
from app.services.futures_research_validation import (
    KRAKEN_PROXY_MARKET,
    FuturesValidationRefused,
    futures_strategy_plan,
    kraken_proxy_contract,
    load_kraken_proxy_history,
    validate_futures_candidate,
)
from app.services.futures_short_strategies import (
    PULLBACK_RSI_AGGRESSIVE,
    PULLBACK_RSI_NORMAL,
    RSI_BAND_AGGRESSIVE,
    RSI_BAND_NORMAL,
    bear_rally_short,
    bearish_pullback_short,
    bearish_pullback_short_v2,
    bearish_trend_short,
    bearish_trend_short_loosened,
    candidate_fields,
    mft_health_long,
    mft_health_long_short,
    mft_health_short,
    mft_health_short_trend,
    overbought_fade_short,
    trend_long_short,
)
from app.services.research_test_profiles import RESEARCH_WINDOW_CAPITAL_USD

_BREAKOUT_PATH = Path(__file__).with_name("run_breakout_trend_candidates.py")
_SPEC = importlib.util.spec_from_file_location(
    "run_breakout_trend_candidates", _BREAKOUT_PATH
)
step5b = importlib.util.module_from_spec(_SPEC)
_SPEC.loader.exec_module(step5b)

RUN_SUMMARY_KEY = "futures_short_run_v1"
DESIGN_VERSION_PREFIX = "futures-short-candidates"
VALIDATION_VERSION = "futures-short-kraken-proxy-v1"

# spec -> the owner's frozen strategy (v2-full); its lineage is the Research
# Hub family. Bearish Trend runs without the optional 1d regime filter.
STRATEGIES: dict[str, Any] = {
    "v2-4h": lambda: bearish_trend_short(variant="full", regime_1d=False),
    # Owner's choice 2026-10-25: a swing stop beyond 2.3 ATR is capped there.
    "v3-4h": lambda: bearish_trend_short(variant="full", regime_1d=False, stop_cap=True),
    # Owner's v1.1 (2026-10-25): v3 with loosened entry filters; v5 is the
    # next step without the support-distance filter.
    "v4-4h": lambda: bearish_trend_short_loosened(structure=True),
    "v5-4h": lambda: bearish_trend_short_loosened(structure=False),
    # Owner's choice 2026-10-26: v3 plus the 1d regime (close < 1d EMA200)
    # from the original text, on Kraken's 1d history, with the owner's RSI
    # band: normal 30-70 (v6) or aggressive 20-80 (v7).
    "v6-4h": lambda: bearish_trend_short(variant="full", regime_1d=True, stop_cap=True,
                                         rsi=RSI_BAND_NORMAL),
    "v7-4h": lambda: bearish_trend_short(variant="full", regime_1d=True, stop_cap=True,
                                         rsi=RSI_BAND_AGGRESSIVE),
    # Owner's choice 2026-10-26: RSI as the overbought SHORT signal (>= 70
    # normal, >= 80 aggressive), shorting bounces in a 1d downtrend.
    "v8-4h": lambda: bearish_pullback_short(rsi_min=PULLBACK_RSI_NORMAL),
    "v9-4h": lambda: bearish_pullback_short(rsi_min=PULLBACK_RSI_AGGRESSIVE),
    # Owner's choice B (2026-10-26): Bear Rally Short on daily candles,
    # coin + BTC/USD regime from the bear-rally-features-v1 provider.
    "bear-rally-v1-1d": bear_rally_short,
    # Owner's diagnosis 2026-10-26: v8/v9 stay frozen. v10–v12 keep their
    # stop, partial, trail, 1d regime, risk and hold, and tighten the entry
    # (ADX > 25, volume_ratio_20 >= 1.2). v10 and v12 also require a bearish
    # closed candle; v11 is the same RSI-70 entry without that confirmation.
    "v10-4h-rsi70-adx25-vol-bearish": lambda: bearish_pullback_short_v2(
        rsi_min=PULLBACK_RSI_NORMAL, bearish_candle=True),
    "v11-4h-rsi70-adx25-vol": lambda: bearish_pullback_short_v2(
        rsi_min=PULLBACK_RSI_NORMAL, bearish_candle=False),
    "v12-4h-rsi80-adx25-vol-bearish": lambda: bearish_pullback_short_v2(
        rsi_min=PULLBACK_RSI_AGGRESSIVE, bearish_candle=True),
    # Owner's choice 2026-10-25: Overbought Fade's swing stop capped at 1.8 ATR.
    "v3-1h": lambda: overbought_fade_short(variant="full", timeframe=60, stop_cap=True),
    "v3-15m": lambda: overbought_fade_short(variant="full", timeframe=15, stop_cap=True),
    # Alternative 2: Bullish Trend Long (mirror) + Bearish Trend Short v3.
    "v1-4h": trend_long_short,
    # Owner's two-sided multi-factor-trend-a-4h-health (2026-10-25): each
    # side alone first (blocks 1-4), then the two-sided candidate.
    "health-long-4h": mft_health_long,
    "health-short-4h": mft_health_short,
    "health-ls-4h": mft_health_long_short,
    # Owner's SHORT-only health for the downside (2026-10-26): + ADX > 20,
    # -DI > +DI and 1d close < EMA200, no RSI, stop cap 2.3 ATR.
    "health-short-v2-4h": mft_health_short_trend,
    "v2-1h": lambda: overbought_fade_short(variant="full", timeframe=60),
    "v2-15m": lambda: overbought_fade_short(variant="full", timeframe=15),
}
# The orchestrator's allow-list contract (research_test_profiles.RUNNER_SCRIPTS).
SPEC_VERSIONS = {f"{DESIGN_VERSION_PREFIX}-{spec}": {} for spec in STRATEGIES}


class FuturesShortStrategyMissing(LookupError):
    pass


def design_version(spec: str) -> str:
    return f"{DESIGN_VERSION_PREFIX}-{spec}"


def build_candidates(spec_version: str) -> list[dict[str, Any]]:
    """The orchestrator's resolver: the candidates of a full spec version."""
    prefix = f"{DESIGN_VERSION_PREFIX}-"
    if not spec_version.startswith(prefix):
        return []
    return load_candidates(spec_version[len(prefix):])


def load_candidates(spec: str) -> list[dict[str, Any]]:
    """The one frozen strategy for a spec, in the step 5b shape."""
    build = STRATEGIES.get(spec)
    if build is None:
        raise FuturesShortStrategyMissing(f"{spec} is not an owner SHORT strategy")
    fields = candidate_fields(build())
    evidence = dict(fields["evidence"])
    evidence["design_version"] = design_version(spec)
    return [{
        "label": "A",
        "id": fields["candidate_id"],
        "fingerprint": fields["design_fingerprint"],
        "title": fields["title"],
        "strategy_type": fields["strategy_type"],
        "lineage": fields["lineage"],
        "hypothesis": fields["hypothesis"],
        "evidence": evidence,
        "genome": fields["genome"],
    }]


def _period(settings) -> tuple:
    from app.services.research_validation import _date_start

    return (
        _date_start(settings.research_validation_start_date),
        _date_start(settings.research_validation_end_date),
    )


async def cmd_create(args, candidates) -> dict[str, Any]:
    if os.environ.get("RESEARCH_PARAMETER_OVERRIDES", "").strip():
        raise SystemExit("parameter overrides are not supported for the owner's SHORT strategies")
    return await step5b.cmd_create(args, candidates)


async def validate_symbol(
    *, candidate, settings, backtest_repository, checkpoint_repository, symbol, start, end
) -> dict[str, Any]:
    plan = futures_strategy_plan(candidate)
    history = await load_kraken_proxy_history(
        repository=backtest_repository, exchange=settings.market_data_provider.lower(),
        symbol=symbol, plan=plan, start=start, end=end,
        min_candles=settings.quant_min_candles,
    )
    spec, tiers = kraken_proxy_contract(symbol)
    return await validate_futures_candidate(
        candidate=candidate, settings=settings, symbol=symbol, spec=spec, tiers=tiers,
        history=history, plan=plan, start=start, end=end, leverage=Decimal("1"),
        initial_capital=RESEARCH_WINDOW_CAPITAL_USD,
        checkpoint_repository=checkpoint_repository,
    )


def validation_summary(results: dict[str, dict[str, Any]], refused: dict[str, str],
                       settings) -> tuple[str, dict[str, Any]]:
    """The step 5b run summary for the proxy results of each symbol."""
    from app.services.research_validation import challenger_eligibility

    per_symbol = {
        symbol: {
            "status": "completed",
            "walk_forward": result["walk_forward"],
            "checkpoint_fingerprint": result["checkpoint_fingerprint"],
            "history_start": result["period"]["start"],
            "history_end": result["period"]["end"],
            "market": result["market"],
            "costs": result["costs"],
            "signals": result["signals"],
        }
        for symbol, result in results.items()
    }
    eligibility = (
        challenger_eligibility(per_symbol=per_symbol, settings=settings)
        if per_symbol and not refused else {"eligible": False, "reason": "symbol_refused"}
    )
    sides = side_check([
        window for value in per_symbol.values()
        for window in (value["walk_forward"].get("windows") or [])
    ])
    if sides is not None and not sides["passed"] and eligibility.get("eligible"):
        # Two-sided: every side must be net positive on its own.
        eligibility = {**eligibility, "eligible": False, "reason": "side_net_negative"}
    fingerprints = sorted({value["checkpoint_fingerprint"] for value in per_symbol.values()})
    summary = {
        "validation_version": VALIDATION_VERSION,
        "market": KRAKEN_PROXY_MARKET,
        "research_only": True,
        # "SHORT" or "both" (a two-sided strategy), from the runs themselves.
        "direction": ",".join(sorted({r["direction"] for r in results.values()})) or None,
        "per_symbol": per_symbol,
        "refused_symbols": refused,
        "challenger_eligibility": eligibility,
        "side_check": sides,
        "rejection_reason": (
            None if eligibility.get("eligible")
            else (next(iter(refused.values())) if refused else eligibility.get("reason"))
        ),
        "checkpointing": {
            "fingerprint": fingerprints[0] if fingerprints else None,
            "symbols": sorted(per_symbol),
            "reused_windows": sum(r["windows_reused"] for r in results.values()),
            "saved_windows": sum(r["windows_saved"] for r in results.values()),
        },
        "paper_promotion_allowed": False,
    }
    status = "validated" if eligibility.get("eligible") else "rejected"
    return status, summary


async def cmd_validate(args, candidates) -> dict[str, Any]:
    settings = get_settings()
    research_repository, backtest_repository, _ = await step5b._repositories(settings)
    start, end = _period(settings)
    outcomes = []
    for spec in candidates:
        candidate = await step5b._load_candidate(research_repository, spec, stored=True)
        results: dict[str, dict[str, Any]] = {}
        refused: dict[str, str] = {}
        for symbol in settings.market_data_symbol_list:
            try:
                results[symbol] = await validate_symbol(
                    candidate=candidate, settings=settings,
                    backtest_repository=backtest_repository,
                    checkpoint_repository=research_repository,
                    symbol=symbol, start=start, end=end,
                )
            except FuturesValidationRefused as exc:
                refused[symbol] = exc.reason_code
            print(f"candidate={spec['label']} symbol={symbol} "
                  f"refused={refused.get(symbol)}", flush=True)
        status, summary = validation_summary(results, refused, settings)
        summary[RUN_SUMMARY_KEY] = {"spec_version": step5b.SPEC_VERSION, "label": spec["label"]}
        await step5b._record_validation(
            research_repository, candidate_id=spec["id"], status=status,
            validation_summary=summary,
        )
        outcome = {
            "label": spec["label"],
            "id": str(spec["id"]),
            "status": status,
            "rejection_reason": summary["rejection_reason"],
            "reused_windows": summary["checkpointing"]["reused_windows"],
            "saved_windows": summary["checkpointing"]["saved_windows"],
            "checkpoint_fingerprint": summary["checkpointing"]["fingerprint"],
            "windows": gate_rows(summary, sorted(results)),
        }
        outcomes.append(outcome)
        print("candidate_validated " + " ".join(
            f"{key}={value}" for key, value in outcome.items() if key != "windows"
        ), flush=True)
    return {"validated": outcomes}


def gate_rows(summary: dict[str, Any], symbols: list[str]) -> dict[str, list[dict[str, Any]]]:
    """step 5b's gate rows plus each window's per-side figures, which the
    batch gate needs for a two-sided strategy's side check."""
    rows = step5b.gate_windows(summary, symbols)
    for symbol, items in rows.items():
        windows = ((summary["per_symbol"].get(symbol) or {}).get("walk_forward") or {}).get(
            "windows") or []
        by_index = {(w.get("window") or {}).get("index"): w for w in windows}
        for row in items:
            source = by_index.get(row["window"].get("index")) or {}
            by_side = (source.get("strategy") or {}).get("by_side")
            if by_side is not None:
                row["strategy"]["by_side"] = by_side
    return rows


def symbol_metrics(results: list[dict[str, Any]], *, test_days: int) -> dict[str, Any]:
    """step 5b's per-symbol metrics, with PnL, costs and exit reasons from
    the futures window rows (they carry no SPOT trade audit)."""
    metrics = step5b.window_metrics(results, test_days=test_days)
    exits: dict[str, int] = {}
    gross = net = costs = Decimal("0")
    for result in results:
        strategy = result.get("strategy") or {}
        for reason, count in (strategy.get("exit_reasons") or {}).items():
            exits[reason] = exits.get(reason, 0) + int(count)
        gross += Decimal(str(strategy.get("gross_profit_usd") or 0)) - Decimal(
            str(strategy.get("gross_loss_usd") or 0))
        net += Decimal(str(strategy.get("net_pnl_usd") or 0))
        costs += Decimal(str(strategy.get("total_execution_cost_usd") or 0))
    metrics.update({
        "exit_reasons": exits,
        "gross_pnl_usd": float(gross),
        "net_pnl_usd": float(net),
        "fees_and_slippage_usd": float(costs),
        "average_r": None,
        "market": KRAKEN_PROXY_MARKET,
        "funding": "not_modelled",
    })
    return metrics


async def cmd_report(args, candidates) -> dict[str, Any]:
    settings = get_settings()
    research_repository, _, _ = await step5b._repositories(settings)
    report = {"spec_version": step5b.SPEC_VERSION, "market": KRAKEN_PROXY_MARKET,
              "candidates": []}
    for spec in candidates:
        candidate = await step5b._load_candidate(research_repository, spec)
        summary = candidate.get("validation_summary") or {}
        windows = await step5b._checkpoint_windows(research_repository, candidate)
        per_symbol = {
            symbol: symbol_metrics(results, test_days=settings.research_walk_forward_test_days)
            for symbol, results in sorted(windows.items())
        }
        eligibility = summary.get("challenger_eligibility") or {}
        report["candidates"].append({
            "label": spec["label"],
            "id": str(spec["id"]),
            "lineage": spec["lineage"],
            "status": candidate.get("status"),
            "rejection_reason": summary.get("rejection_reason"),
            "evidence_level": step5b.evidence_label(per_symbol),
            "per_symbol": per_symbol,
            "pooled_challenger_eligibility": {
                "eligible": eligibility.get("eligible"),
                "reason": eligibility.get("reason"),
            },
            "checkpointing": summary.get("checkpointing"),
        })
    return report


async def cmd_diagnose(args, candidates) -> dict[str, Any]:
    # The SPOT trade diagnosis replays SPOT entries; it does not apply to a
    # SHORT simulation. Empty and labelled, never a fabricated analysis.
    return {"trade_diagnosis": [], "rule_pass_rates": [],
            "unavailable": "futures_short_kraken_proxy"}


async def cmd_persist(args, candidates) -> dict[str, Any]:
    if not args.apply:
        raise SystemExit("persist writes results; pass --apply")
    # Never research_experiments: SPOT readers use it.
    return {"persisted": [], "skipped": "futures_short_kraken_proxy"}


COMMANDS = {
    "create": cmd_create,
    "validate": cmd_validate,
    "report": cmd_report,
    "diagnose": cmd_diagnose,
    "persist": cmd_persist,
}


def main() -> None:
    parser = argparse.ArgumentParser(
        description=(
            "The owner's SHORT strategies on Kraken price history with OKX futures "
            "costs (Research Hub). Research-only; zero PAPER/LIVE authority."
        )
    )
    parser.add_argument("command", choices=sorted(COMMANDS))
    parser.add_argument("--spec", required=True, choices=sorted(STRATEGIES))
    parser.add_argument("--only")
    parser.add_argument("--candidate")
    parser.add_argument("--symbol")
    parser.add_argument("--apply", action="store_true")
    parser.add_argument("--output", help="Write the command result as JSON.")
    parser.add_argument("--diagnosis-file")
    parser.add_argument("--days", type=int, default=3)
    args = parser.parse_args()

    step5b.SPEC_VERSION = design_version(args.spec)
    step5b.RUN_SUMMARY_KEY = RUN_SUMMARY_KEY
    try:
        frozen = load_candidates(args.spec)
    except FuturesShortStrategyMissing as exc:
        raise SystemExit(str(exc)) from exc
    candidates = step5b._selected(frozen, args.candidate or args.only)
    payload = asyncio.run(COMMANDS[args.command](args, candidates))
    text = json.dumps(payload, indent=2, sort_keys=True, default=str)
    if args.output:
        Path(args.output).write_text(text + "\n", encoding="utf-8")
        print(f"output={args.output}")
    if args.command == "report":
        print(text)


if __name__ == "__main__":
    main()
