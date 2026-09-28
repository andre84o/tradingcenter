import argparse
import asyncio
import json
from calendar import monthrange
from datetime import datetime, timedelta, timezone
from decimal import Decimal
from pathlib import Path
from typing import Any

from app.config import get_settings
from app.domain.models import BacktestMode
from app.services.agent_strategy import SEED_AGENT_GENOMES
from app.services.backtest import (
    prepare_multitimeframe_backtest,
    run_multitimeframe_backtest,
)
from app.services.backtest_analysis import (
    analyze_entry_indicator_profiles,
    build_price_runup_gate,
    evaluate_directional_hypotheses,
    summarize_entry_indicator_samples,
)
from app.services.backtest_repository import (
    SupabaseBacktestRepository,
)

DEFAULT_MONTHS = ("2026-04", "2026-05", "2026-06")
DEFAULT_SYMBOLS = ("BTC/USD", "ETH/USD")
DEFAULT_LOOKBACK_MINUTES = 120
DEFAULT_MAX_RUNUP_PCT = Decimal("0.25")

Q2_DIRECTION_HYPOTHESES = {
    "5m.range_position_pct": "winner_lower",
    "15m.resistance_distance_pct": "winner_higher",
    "15m.range_position_pct": "winner_lower",
    "1m.rsi_14": "winner_higher",
    "5m.resistance_distance_pct": "winner_higher",
    "60m.macd_pct": "winner_lower",
    "1m.vwap_distance_pct": "winner_higher",
    "1m.resistance_distance_pct": "winner_higher",
    "60m.rsi_14": "winner_lower",
    "1m.quant_score": "winner_higher",
    "1m.momentum_10_pct": "winner_higher",
    "60m.momentum_10_pct": "winner_lower",
}


def _parse_csv(value: str) -> list[str]:
    return [
        item.strip()
        for item in value.split(",")
        if item.strip()
    ]


def _month_window(value: str) -> tuple[datetime, datetime]:
    try:
        year_text, month_text = value.split("-", 1)
        year = int(year_text)
        month = int(month_text)
        monthrange(year, month)
    except (ValueError, TypeError) as exc:
        raise ValueError(
            f"Invalid month {value!r}; expected YYYY-MM"
        ) from exc

    start = datetime(
        year,
        month,
        1,
        tzinfo=timezone.utc,
    )
    if month == 12:
        end = datetime(
            year + 1,
            1,
            1,
            tzinfo=timezone.utc,
        )
    else:
        end = datetime(
            year,
            month + 1,
            1,
            tzinfo=timezone.utc,
        )
    return start, end


def _open_time(row: dict[str, Any]) -> datetime:
    parsed = datetime.fromisoformat(
        str(row["open_time"]).replace(
            "Z",
            "+00:00",
        )
    )
    if parsed.tzinfo is None:
        parsed = parsed.replace(
            tzinfo=timezone.utc
        )
    return parsed.astimezone(timezone.utc)


async def _load_window(
    *,
    repository: SupabaseBacktestRepository,
    exchange: str,
    symbol: str,
    timeframes: list[int],
    history_candles: int,
    evaluation_start: datetime,
    evaluation_end: datetime,
) -> dict[int, list[dict[str, Any]]]:
    async def load(interval: int):
        warmup_start = (
            evaluation_start
            - timedelta(
                minutes=(
                    interval
                    * history_candles
                    * 2
                )
            )
        )
        rows = await repository.get_historical_candles_between(
            exchange=exchange,
            symbol=symbol,
            interval_minutes=interval,
            start=warmup_start,
            end=evaluation_end,
        )
        return interval, rows

    loaded = await asyncio.gather(
        *[
            load(interval)
            for interval in timeframes
        ]
    )
    return dict(loaded)


def _warmup_complete(
    *,
    candle_sets: dict[int, list[dict[str, Any]]],
    evaluation_start: datetime,
    required: int,
) -> tuple[bool, dict[int, int]]:
    counts = {
        interval: sum(
            1
            for row in rows
            if _open_time(row) < evaluation_start
        )
        for interval, rows in candle_sets.items()
    }
    return (
        all(
            count >= required
            for count in counts.values()
        ),
        counts,
    )


async def main() -> None:
    parser = argparse.ArgumentParser(
        description=(
            "Compare winner and loser entry indicators "
            "after the selected run-up gate."
        )
    )
    parser.add_argument(
        "--symbols",
        default=",".join(DEFAULT_SYMBOLS),
    )
    parser.add_argument(
        "--months",
        default=",".join(DEFAULT_MONTHS),
    )
    parser.add_argument(
        "--lineage",
        default="momentum-day",
    )
    parser.add_argument(
        "--lookback",
        type=int,
        default=DEFAULT_LOOKBACK_MINUTES,
    )
    parser.add_argument(
        "--max-runup",
        type=Decimal,
        default=DEFAULT_MAX_RUNUP_PCT,
    )
    parser.add_argument(
        "--output",
        default=(
            "/tmp/"
            "tradingcenter-gated-entry-analysis.json"
        ),
    )
    parser.add_argument(
        "--validate-q2-hypotheses",
        action="store_true",
        help=(
            "Compare observed winner/loser directions "
            "with the exploratory Q2 direction profile."
        ),
    )
    args = parser.parse_args()

    if args.lookback <= 0:
        raise SystemExit("--lookback must be positive")
    if args.max_runup < 0:
        raise SystemExit("--max-runup cannot be negative")

    settings = get_settings()
    symbols = [
        item.upper()
        for item in _parse_csv(args.symbols)
    ]
    months = _parse_csv(args.months)

    unsupported = [
        symbol
        for symbol in symbols
        if symbol
        not in settings.market_data_symbol_list
    ]
    if unsupported:
        raise SystemExit(
            "Unsupported symbols: "
            + ", ".join(unsupported)
        )

    genome = next(
        (
            item
            for item in SEED_AGENT_GENOMES
            if item["lineage"] == args.lineage
        ),
        None,
    )
    if genome is None:
        raise SystemExit(
            f"Unknown lineage: {args.lineage}"
        )

    repository = SupabaseBacktestRepository(
        supabase_url=settings.supabase_url,
        secret_key=settings.supabase_secret_key,
    )
    exchange = settings.market_data_provider.lower()
    timeframes = settings.quant_timeframe_list
    base_interval = min(timeframes)
    evaluation_interval = max(
        1,
        settings.intelligence_poll_seconds // 60,
    )

    print(
        "AI provider calls=0 "
        "(deterministic entry analysis only)",
        flush=True,
    )
    print(
        f"gate={args.lookback}m/"
        f"{args.max_runup}% max run-up "
        "cost_model=PAPER",
        flush=True,
    )

    all_samples: list[dict[str, Any]] = []
    windows: list[dict[str, Any]] = []
    skipped: list[dict[str, Any]] = []

    for symbol in symbols:
        for month in months:
            start, end = _month_window(month)
            print(
                f"\n=== {symbol} {month} ===",
                flush=True,
            )
            candle_sets = await _load_window(
                repository=repository,
                exchange=exchange,
                symbol=symbol,
                timeframes=timeframes,
                history_candles=(
                    settings.quant_history_candles
                ),
                evaluation_start=start,
                evaluation_end=end,
            )
            ready, warmup_counts = _warmup_complete(
                candle_sets=candle_sets,
                evaluation_start=start,
                required=settings.quant_history_candles,
            )
            if not ready:
                skipped.append(
                    {
                        "symbol": symbol,
                        "month": month,
                        "warmup_counts": warmup_counts,
                    }
                )
                print(
                    "SKIP insufficient warm-up "
                    f"counts={warmup_counts}",
                    flush=True,
                )
                continue

            prepared = prepare_multitimeframe_backtest(
                candle_sets=candle_sets,
                symbol=symbol,
                base_interval_minutes=base_interval,
                evaluation_interval_minutes=(
                    evaluation_interval
                ),
                history_candles=(
                    settings.quant_history_candles
                ),
                min_candles=settings.quant_min_candles,
                evaluation_start=start,
                evaluation_end=end,
            )
            gate = build_price_runup_gate(
                base_candles=candle_sets[base_interval],
                base_interval_minutes=base_interval,
                lookback_minutes=args.lookback,
                max_runup_pct=args.max_runup,
            )
            result = run_multitimeframe_backtest(
                candle_sets=candle_sets,
                genome=genome,
                symbol=symbol,
                base_interval_minutes=base_interval,
                initial_capital_usd=Decimal("100"),
                fee_bps=settings.paper_fee_bps,
                slippage_bps=settings.paper_slippage_bps,
                assumed_ai_cost_per_15m_usd=Decimal("0"),
                evaluation_interval_minutes=(
                    evaluation_interval
                ),
                mode=BacktestMode.FAITHFUL,
                history_candles=(
                    settings.quant_history_candles
                ),
                min_candles=settings.quant_min_candles,
                prepared=prepared,
                entry_gate=gate,
            )
            analysis = analyze_entry_indicator_profiles(
                prepared=prepared,
                trade_audit=result["trade_audit"],
            )
            summary = analysis["summary"]

            for sample in analysis["samples"]:
                sample["symbol"] = symbol
                sample["month"] = month
                all_samples.append(sample)

            windows.append(
                {
                    "symbol": symbol,
                    "month": month,
                    "return_pct": result["return_pct"],
                    "max_drawdown_pct": result[
                        "max_drawdown_pct"
                    ],
                    "trade_count": result["trade_count"],
                    "wins": result["wins"],
                    "losses": result["losses"],
                    "entry_gate_rejections": result[
                        "entry_gate_rejections"
                    ],
                    "profile_trade_count": summary[
                        "trade_count"
                    ],
                }
            )
            print(
                f"return={result['return_pct']}% "
                f"trades={result['trade_count']} "
                f"wins={result['wins']} "
                f"losses={result['losses']} "
                f"gate_rejections="
                f"{result['entry_gate_rejections']}",
                flush=True,
            )

    aggregate = summarize_entry_indicator_samples(
        all_samples
    )

    print("\n=== GATED ENTRY WINNER/LOSER PROFILE ===")
    print(
        f"trades={aggregate['trade_count']} "
        f"winners={aggregate['winner_count']} "
        f"losers={aggregate['loser_count']}",
        flush=True,
    )
    print(
        "Top standardized winner/loser separators "
        "(exploratory, not trading rules):",
        flush=True,
    )
    for item in aggregate["top_separators"][:12]:
        print(
            f"{item['feature']}: "
            f"d={item['standardized_mean_difference']} "
            f"{item['direction']} "
            f"winner_mean={item['winner_mean']} "
            f"loser_mean={item['loser_mean']} "
            f"n={item['winner_samples']}/"
            f"{item['loser_samples']}",
            flush=True,
        )

    directional_validation = None
    if args.validate_q2_hypotheses:
        directional_validation = (
            evaluate_directional_hypotheses(
                summary=aggregate,
                hypotheses=Q2_DIRECTION_HYPOTHESES,
            )
        )
        print(
            "\n=== Q2 DIRECTIONAL HYPOTHESIS CHECK ===",
            flush=True,
        )
        print(
            "evaluated="
            f"{directional_validation['evaluated_count']} "
            "replicated="
            f"{directional_validation['replicated_count']} "
            "replication_rate="
            f"{directional_validation['replication_rate_pct']}%",
            flush=True,
        )
        for item in directional_validation["rows"]:
            print(
                f"{item['feature']}: "
                f"expected={item['expected_direction']} "
                f"observed={item.get('observed_direction')} "
                f"status={item['status']} "
                f"replicated={item.get('replicated')}",
                flush=True,
            )

    payload = {
        "lineage": args.lineage,
        "mode": "faithful",
        "cost_model": {
            "fee_bps": str(settings.paper_fee_bps),
            "slippage_bps": str(
                settings.paper_slippage_bps
            ),
            "ai_cost_per_evaluation_usd": "0",
        },
        "gate": {
            "lookback_minutes": args.lookback,
            "max_runup_pct": str(args.max_runup),
        },
        "symbols": symbols,
        "months": months,
        "windows": windows,
        "aggregate": aggregate,
        "directional_validation": directional_validation,
        "samples": all_samples,
        "skipped": skipped,
        "ai_provider_calls": 0,
    }
    output = Path(args.output)
    output.write_text(
        json.dumps(
            payload,
            indent=2,
            sort_keys=True,
        ),
        encoding="utf-8",
    )
    print(
        f"\nresults_json={output}",
        flush=True,
    )


if __name__ == "__main__":
    asyncio.run(main())
