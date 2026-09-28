import argparse
import asyncio
import json
import os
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
    slice_prepared_multitimeframe_backtest,
)
from app.services.backtest_analysis import (
    analyze_candidate_first_hits,
    build_market_structure_entry_gate,
    build_price_runup_gate,
    build_resistance_room_entry_gate,
    build_room_bounce_entry_gate,
    build_structure_risk_plan,
    build_support_entry_confirmation_gate,
    collect_entry_indicator_samples,
    collect_entry_structure_snapshots,
    collect_entry_reward_risk_candidates,
    summarize_candidate_first_hits,
    summarize_entry_indicator_samples,
    summarize_entry_reward_risk_candidates,
    summarize_market_structure_experiments,
    trade_audit_entry_candidates,
)
from app.services.backtest_cache import (
    load_prepared_backtest_cache,
    prepared_backtest_fingerprint,
    prepared_cache_path,
    save_prepared_backtest_cache,
)
from app.services.backtest_repository import (
    SupabaseBacktestRepository,
)

DEFAULT_MONTHS = (
    "2026-04",
    "2026-05",
    "2026-06",
)
DEFAULT_SYMBOLS = (
    "BTC/USD",
    "ETH/USD",
)


def _parse_csv(value: str) -> list[str]:
    return [
        item.strip()
        for item in value.split(",")
        if item.strip()
    ]


def _month_window(
    value: str,
) -> tuple[datetime, datetime]:
    try:
        year_text, month_text = value.split(
            "-",
            1,
        )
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
    end = (
        datetime(
            year + 1,
            1,
            1,
            tzinfo=timezone.utc,
        )
        if month == 12
        else datetime(
            year,
            month + 1,
            1,
            tzinfo=timezone.utc,
        )
    )
    return start, end


def _open_time(
    row: dict[str, Any],
) -> datetime:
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
    async def load(
        interval: int,
    ) -> tuple[int, list[dict[str, Any]]]:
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
        rows = await (
            repository.get_historical_candles_between(
                exchange=exchange,
                symbol=symbol,
                interval_minutes=interval,
                start=warmup_start,
                end=evaluation_end,
            )
        )
        return interval, rows

    return dict(
        await asyncio.gather(
            *[
                load(interval)
                for interval in timeframes
            ]
        )
    )


def _warmup_complete(
    *,
    candle_sets: dict[
        int,
        list[dict[str, Any]],
    ],
    evaluation_start: datetime,
    required: int,
) -> tuple[bool, dict[int, int]]:
    counts = {
        interval: sum(
            1
            for row in rows
            if _open_time(row)
            < evaluation_start
        )
        for interval, rows
        in candle_sets.items()
    }
    return (
        all(
            count >= required
            for count in counts.values()
        ),
        counts,
    )


def _print_first_hit_summary(
    rows: list[dict[str, Any]],
) -> None:
    print(
        "\n=== CANDIDATE FIRST-HIT SUMMARY ===",
        flush=True,
    )
    for row in rows:
        profit = row[
            "profit_before_full_stop"
        ]
        print(
            f"{row['symbol']} "
            f"regime={row['regime']} "
            f"candidates={row['candidates']} "
            f"truncated={row['truncated_horizons']} "
            f"+0.25R_before_-1R="
            f"{profit['0.25R']['profit_first']}/"
            f"{row['candidates']} "
            f"+0.5R_before_-1R="
            f"{profit['0.5R']['profit_first']}/"
            f"{row['candidates']} "
            f"+0.75R_before_-1R="
            f"{profit['0.75R']['profit_first']}/"
            f"{row['candidates']} "
            f"+1R_before_-1R="
            f"{profit['1R']['profit_first']}/"
            f"{row['candidates']}",
            flush=True,
        )


def _print_structure_failures(
    rows: list[dict[str, Any]],
) -> None:
    print(
        "\n=== STRUCTURE AVAILABILITY / FAILURE REASONS ===",
        flush=True,
    )
    for row in rows:
        reasons = ", ".join(
            f"{key}={value}"
            for key, value
            in row["reasons"].items()
        )
        print(
            f"{row['symbol']} "
            f"regime={row['regime']} "
            f"candidates={row['candidates']} "
            f"with_rr={row['with_reward_risk']} "
            f"reasons=[{reasons}]",
            flush=True,
        )


def _fmt_usd(value: Any) -> str:
    if value is None:
        return "none"
    return f"$" + format(
        Decimal(str(value)),
        ",.2f",
    )


def _fmt_value(value: Any) -> str:
    return (
        "none"
        if value is None
        else str(value)
    )


def _print_entry_structures(
    rows: list[dict[str, Any]],
) -> None:
    print(
        "\n=== ACTUAL ENTRY SUPPORT / RESISTANCE ===",
        flush=True,
    )
    for row in rows:
        gate_tfs = ",".join(
            f"{value}m"
            for value in row.get(
                "qualifying_support_timeframes",
                [],
            )
        ) or "none"
        print(
            f"{row.get('symbol', 'unknown')} "
            f"{row.get('month', '')} "
            f"time={row['entry_time']} "
            f"entry={_fmt_usd(row['entry_price_usd'])} "
            f"outcome={row['outcome']} "
            f"support_gate_by={gate_tfs}",
            flush=True,
        )
        for interval, structure in (
            row.get("timeframes") or {}
        ).items():
            support = (
                structure.get("nearest_support")
                or {}
            )
            resistance = (
                structure.get(
                    "nearest_resistance"
                )
                or {}
            )
            marker = (
                " [ENTRY-GATE]"
                if support.get(
                    "entry_gate_qualified"
                )
                else ""
            )
            print(
                f"  {interval}m "
                f"support="
                f"{_fmt_usd(support.get('price_usd'))} "
                f"strength="
                f"{_fmt_value(support.get('strength'))} "
                f"distance="
                f"{_fmt_value(support.get('distance_pct'))}%"
                f"{marker} | "
                f"resistance="
                f"{_fmt_usd(resistance.get('price_usd'))} "
                f"strength="
                f"{_fmt_value(resistance.get('strength'))} "
                f"distance="
                f"{_fmt_value(resistance.get('distance_pct'))}%",
                flush=True,
            )


def _print_feature_summary(
    *,
    label: str,
    summary: dict[str, Any],
) -> None:
    print(
        f"\n=== WINNER/LOSER ENTRY FEATURES {label} ===",
        flush=True,
    )
    print(
        f"trades={summary['trade_count']} "
        f"winners={summary['winner_count']} "
        f"losers={summary['loser_count']}",
        flush=True,
    )
    for row in summary["top_separators"][:12]:
        print(
            f"{row['feature']}: "
            f"{row['direction']} "
            f"winner_mean={row['winner_mean']} "
            f"loser_mean={row['loser_mean']} "
            f"effect="
            f"{row['standardized_mean_difference']} "
            f"samples="
            f"{row['winner_samples']}/"
            f"{row['loser_samples']}",
            flush=True,
        )


async def main() -> None:
    parser = argparse.ArgumentParser(
        description=(
            "Diagnose entry candidates using first-hit "
            "paths, structure availability and "
            "winner/loser indicator profiles."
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
        default=120,
    )
    parser.add_argument(
        "--max-runup",
        type=Decimal,
        default=Decimal("0.25"),
    )
    parser.add_argument(
        "--entry-structure-timeframes",
        default="15,60",
    )
    parser.add_argument(
        "--risk-structure-timeframes",
        default="15,60,240,1440",
    )
    parser.add_argument(
        "--support-min",
        type=Decimal,
        default=Decimal("70"),
    )
    parser.add_argument(
        "--resistance-min",
        type=Decimal,
        default=Decimal("45"),
    )
    parser.add_argument(
        "--support-max-distance",
        type=Decimal,
        default=Decimal("1"),
    )
    parser.add_argument(
        "--stop-buffer",
        type=Decimal,
        default=Decimal("0.25"),
    )
    parser.add_argument(
        "--target-buffer",
        type=Decimal,
        default=Decimal("0.10"),
    )
    parser.add_argument(
        "--cache-dir",
        default=(
            f"/tmp/tradingcenter-quant-cache-"
            f"{os.getuid()}"
        ),
    )
    parser.add_argument(
        "--rebuild-cache",
        action="store_true",
    )
    parser.add_argument(
        "--room-thresholds",
        default="0.05,0.10,0.15",
    )
    parser.add_argument(
        "--bounce-room",
        type=Decimal,
        default=Decimal("0.10"),
    )
    parser.add_argument(
        "--bounce-max-range-position",
        type=Decimal,
        default=Decimal("90"),
    )
    parser.add_argument(
        "--bounce-min-1m-macd-pct",
        type=Decimal,
        default=Decimal("0.05"),
    )
    parser.add_argument(
        "--bounce-min-1m-momentum-pct",
        type=Decimal,
        default=Decimal("0.15"),
    )
    parser.add_argument(
        "--output",
        default=(
            "/tmp/"
            "tradingcenter-entry-failure-analysis.json"
        ),
    )
    args = parser.parse_args()
    room_thresholds = tuple(
        Decimal(value)
        for value in _parse_csv(
            args.room_thresholds
        )
    )
    if (
        not room_thresholds
        or any(
            value < 0
            for value in room_thresholds
        )
    ):
        raise SystemExit(
            "--room-thresholds must contain "
            "non-negative values"
        )

    settings = get_settings()
    symbols = [
        item.upper()
        for item in _parse_csv(args.symbols)
    ]
    months = _parse_csv(args.months)
    entry_tfs = tuple(
        int(value)
        for value in _parse_csv(
            args.entry_structure_timeframes
        )
    )
    risk_tfs = tuple(
        int(value)
        for value in _parse_csv(
            args.risk_structure_timeframes
        )
    )
    if not months or not symbols:
        raise SystemExit(
            "symbols/months cannot be empty"
        )
    if not entry_tfs or not risk_tfs:
        raise SystemExit(
            "structure timeframes cannot be empty"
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

    stop_loss_pct = Decimal(
        str(genome["stop_loss_pct"])
    )
    max_hold_minutes = (
        4320
        if str(
            genome.get("trading_style")
            or "day"
        )
        == "swing"
        else 1080
    )

    repository = SupabaseBacktestRepository(
        supabase_url=settings.supabase_url,
        secret_key=settings.supabase_secret_key,
    )
    exchange = (
        settings.market_data_provider.lower()
    )
    timeframes = (
        settings.analysis_timeframe_list
    )
    base_interval = min(
        settings.quant_timeframe_list
    )
    evaluation_interval = max(
        1,
        settings.intelligence_poll_seconds
        // 60,
    )
    month_windows = {
        month: _month_window(month)
        for month in months
    }
    period_start = min(
        start
        for start, _ in month_windows.values()
    )
    period_end = max(
        end
        for _, end in month_windows.values()
    )
    cache_dir = Path(args.cache_dir)

    print(
        "AI provider calls=0 "
        "(entry failure research only)",
        flush=True,
    )
    print(
        "PAPER strategy changed=false "
        "entry="
        "120m/0.25%+strong_support_15m_60m"
        "+positive_15m_macd "
        f"first_hit_risk="
        f"{stop_loss_pct} "
        f"max_hold_minutes={max_hold_minutes}",
        flush=True,
    )

    all_candidates: list[
        dict[str, Any]
    ] = []
    all_first_hits: list[
        dict[str, Any]
    ] = []
    actual_entry_first_hits: list[
        dict[str, Any]
    ] = []
    entry_filter_rows: list[
        dict[str, Any]
    ] = []
    all_trade_samples: list[
        dict[str, Any]
    ] = []
    all_entry_structures: list[
        dict[str, Any]
    ] = []
    baseline_windows: list[
        dict[str, Any]
    ] = []
    cache_report: list[
        dict[str, Any]
    ] = []
    skipped: list[
        dict[str, Any]
    ] = []

    for symbol in symbols:
        print(
            f"\n=== {symbol} PREPARE "
            f"{period_start.date()} -> "
            f"{period_end.date()} ===",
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
            evaluation_start=period_start,
            evaluation_end=period_end,
        )
        ready, warmup_counts = (
            _warmup_complete(
                candle_sets=candle_sets,
                evaluation_start=period_start,
                required=(
                    settings.quant_min_candles
                ),
            )
        )
        if not ready:
            skipped.append(
                {
                    "symbol": symbol,
                    "reason": (
                        "insufficient_warmup"
                    ),
                    "warmup_counts": (
                        warmup_counts
                    ),
                }
            )
            print(
                "SKIP insufficient warm-up "
                f"{warmup_counts}",
                flush=True,
            )
            continue

        fingerprint = (
            prepared_backtest_fingerprint(
                symbol=symbol,
                candle_sets=candle_sets,
                base_interval_minutes=(
                    base_interval
                ),
                evaluation_interval_minutes=(
                    evaluation_interval
                ),
                history_candles=(
                    settings.quant_history_candles
                ),
                min_candles=(
                    settings.quant_min_candles
                ),
                evaluation_start=period_start,
                evaluation_end=period_end,
            )
        )
        cache_path = prepared_cache_path(
            cache_dir=cache_dir,
            symbol=symbol,
            fingerprint=fingerprint,
        )
        prepared_full = None
        cache_status = "miss"

        if not args.rebuild_cache:
            prepared_full = (
                load_prepared_backtest_cache(
                    path=cache_path,
                    fingerprint=fingerprint,
                    ordered_sets=candle_sets,
                )
            )
            if prepared_full is not None:
                cache_status = "hit"
                print(
                    "quant_cache=hit "
                    f"path={cache_path} "
                    f"points="
                    f"{len(prepared_full.evaluation_points)}",
                    flush=True,
                )

        if prepared_full is None:
            cache_status = (
                "rebuilt"
                if args.rebuild_cache
                else "miss"
            )
            print(
                "quant_cache="
                f"{cache_status} "
                "precomputing requested period",
                flush=True,
            )

            def progress(
                update: dict[str, Any],
            ) -> None:
                print(
                    f"{update['phase']} "
                    f"{update['completed']}/"
                    f"{update['total']} "
                    f"({update['percent']}%)",
                    flush=True,
                )

            prepared_full = (
                prepare_multitimeframe_backtest(
                    candle_sets=candle_sets,
                    symbol=symbol,
                    base_interval_minutes=(
                        base_interval
                    ),
                    evaluation_interval_minutes=(
                        evaluation_interval
                    ),
                    history_candles=(
                        settings.quant_history_candles
                    ),
                    min_candles=(
                        settings.quant_min_candles
                    ),
                    evaluation_start=period_start,
                    evaluation_end=period_end,
                    progress_callback=progress,
                    progress_every=500,
                )
            )
            save_prepared_backtest_cache(
                path=cache_path,
                fingerprint=fingerprint,
                prepared=prepared_full,
            )

        cache_report.append(
            {
                "symbol": symbol,
                "status": cache_status,
                "path": str(cache_path),
                "evaluation_points": len(
                    prepared_full.evaluation_points
                ),
            }
        )

        runup_gate = build_price_runup_gate(
            base_candles=candle_sets[
                base_interval
            ],
            base_interval_minutes=(
                base_interval
            ),
            lookback_minutes=args.lookback,
            max_runup_pct=args.max_runup,
        )
        support_gate = (
            build_market_structure_entry_gate(
                mode="strong_support_near",
                base_gate=runup_gate,
                timeframes=entry_tfs,
                min_strength=args.support_min,
                max_support_distance_pct=(
                    args.support_max_distance
                ),
            )
        )
        entry_gate = (
            build_support_entry_confirmation_gate(
                mode="15m_macd_hist_positive",
                base_gate=support_gate,
            )
        )
        room_variants = []
        for threshold in room_thresholds:
            room_gate = (
                build_resistance_room_entry_gate(
                    base_gate=entry_gate,
                    timeframes=(5, 15),
                    min_distance_pct=threshold,
                )
            )
            label = str(threshold).replace(
                ".",
                "_",
            )
            room_variants.append(
                (
                    f"ROOM_{label}pct",
                    room_gate,
                )
            )

        bounce_gate = (
            build_room_bounce_entry_gate(
                base_gate=entry_gate,
                resistance_timeframes=(5, 15),
                min_resistance_distance_pct=(
                    args.bounce_room
                ),
                max_15m_range_position_pct=(
                    args.bounce_max_range_position
                ),
                min_1m_macd_pct=(
                    args.bounce_min_1m_macd_pct
                ),
                min_1m_momentum_pct=(
                    args.bounce_min_1m_momentum_pct
                ),
            )
        )
        filter_variants = (
            ("BASELINE", entry_gate),
            *room_variants,
            ("ROOM_BOUNCE", bounce_gate),
        )

        structure_plan = (
            build_structure_risk_plan(
                timeframes=risk_tfs,
                min_support_strength=(
                    args.support_min
                ),
                min_resistance_strength=(
                    args.resistance_min
                ),
                stop_buffer_pct=(
                    args.stop_buffer
                ),
                target_buffer_pct=(
                    args.target_buffer
                ),
                min_reward_risk=Decimal(
                    "0"
                ),
            )
        )

        for month in months:
            start, end = month_windows[month]
            print(
                f"\n=== {symbol} {month} ===",
                flush=True,
            )
            try:
                prepared = (
                    slice_prepared_multitimeframe_backtest(
                        prepared=prepared_full,
                        evaluation_start=start,
                        evaluation_end=end,
                    )
                )
            except ValueError:
                skipped.append(
                    {
                        "symbol": symbol,
                        "month": month,
                        "reason": (
                            "no_evaluation_points"
                        ),
                    }
                )
                continue

            candidates = (
                collect_entry_reward_risk_candidates(
                    prepared=prepared,
                    genome=genome,
                    entry_gate=entry_gate,
                    risk_plan=structure_plan,
                    mode=BacktestMode.FAITHFUL,
                )
            )
            for candidate in candidates:
                candidate["symbol"] = symbol
                candidate["month"] = month
            all_candidates.extend(candidates)

            first_hits = (
                analyze_candidate_first_hits(
                    candidates=candidates,
                    base_candles=candle_sets[
                        base_interval
                    ],
                    base_interval_minutes=(
                        base_interval
                    ),
                    initial_risk_pct=(
                        stop_loss_pct
                    ),
                    max_hold_minutes=(
                        max_hold_minutes
                    ),
                    evaluation_end=end,
                )
            )
            all_first_hits.extend(first_hits)

            baseline = (
                run_multitimeframe_backtest(
                    candle_sets=candle_sets,
                    genome=genome,
                    symbol=symbol,
                    base_interval_minutes=(
                        base_interval
                    ),
                    initial_capital_usd=Decimal(
                        "100"
                    ),
                    fee_bps=(
                        settings.paper_fee_bps
                    ),
                    slippage_bps=(
                        settings.paper_slippage_bps
                    ),
                    assumed_ai_cost_per_15m_usd=(
                        Decimal("0")
                    ),
                    evaluation_interval_minutes=(
                        evaluation_interval
                    ),
                    mode=BacktestMode.FAITHFUL,
                    history_candles=(
                        settings.quant_history_candles
                    ),
                    min_candles=(
                        settings.quant_min_candles
                    ),
                    prepared=prepared,
                    entry_gate=entry_gate,
                )
            )
            baseline_windows.append(
                {
                    "symbol": symbol,
                    "month": month,
                    "return_pct": baseline[
                        "return_pct"
                    ],
                    "max_drawdown_pct": baseline[
                        "max_drawdown_pct"
                    ],
                    "trades": baseline[
                        "trade_count"
                    ],
                    "wins": baseline["wins"],
                    "losses": baseline[
                        "losses"
                    ],
                }
            )

            actual_entries = (
                trade_audit_entry_candidates(
                    trade_audit=baseline[
                        "trade_audit"
                    ],
                    symbol=symbol,
                    month=month,
                )
            )
            actual_entry_first_hits.extend(
                analyze_candidate_first_hits(
                    candidates=actual_entries,
                    base_candles=candle_sets[
                        base_interval
                    ],
                    base_interval_minutes=(
                        base_interval
                    ),
                    initial_risk_pct=(
                        stop_loss_pct
                    ),
                    max_hold_minutes=(
                        max_hold_minutes
                    ),
                    evaluation_end=end,
                )
            )

            for (
                filter_name,
                filter_gate,
            ) in filter_variants:
                if filter_name == "BASELINE":
                    filter_result = baseline
                else:
                    filter_result = (
                        run_multitimeframe_backtest(
                            candle_sets=candle_sets,
                            genome=genome,
                            symbol=symbol,
                            base_interval_minutes=(
                                base_interval
                            ),
                            initial_capital_usd=(
                                Decimal("100")
                            ),
                            fee_bps=(
                                settings.paper_fee_bps
                            ),
                            slippage_bps=(
                                settings.paper_slippage_bps
                            ),
                            assumed_ai_cost_per_15m_usd=(
                                Decimal("0")
                            ),
                            evaluation_interval_minutes=(
                                evaluation_interval
                            ),
                            mode=BacktestMode.FAITHFUL,
                            history_candles=(
                                settings.quant_history_candles
                            ),
                            min_candles=(
                                settings.quant_min_candles
                            ),
                            prepared=prepared,
                            entry_gate=filter_gate,
                        )
                    )

                entry_filter_rows.append(
                    {
                        "symbol": symbol,
                        "month": month,
                        "variant": filter_name,
                        "return_pct": (
                            filter_result[
                                "return_pct"
                            ]
                        ),
                        "max_drawdown_pct": (
                            filter_result[
                                "max_drawdown_pct"
                            ]
                        ),
                        "trade_count": (
                            filter_result[
                                "trade_count"
                            ]
                        ),
                        "wins": (
                            filter_result["wins"]
                        ),
                        "losses": (
                            filter_result["losses"]
                        ),
                        "entry_gate_rejections": (
                            filter_result[
                                "entry_gate_rejections"
                            ]
                        ),
                        "net_trade_pnl_usd": (
                            filter_result[
                                "net_trade_pnl_usd"
                            ]
                        ),
                    }
                )

            trade_samples = (
                collect_entry_indicator_samples(
                    prepared=prepared,
                    trade_audit=baseline[
                        "trade_audit"
                    ],
                )
            )
            for sample in trade_samples:
                sample["symbol"] = symbol
                sample["month"] = month
            all_trade_samples.extend(
                trade_samples
            )

            entry_structures = (
                collect_entry_structure_snapshots(
                    prepared=prepared,
                    trade_audit=baseline[
                        "trade_audit"
                    ],
                    support_gate_timeframes=(
                        entry_tfs
                    ),
                    support_min_strength=(
                        args.support_min
                    ),
                    support_max_distance_pct=(
                        args.support_max_distance
                    ),
                )
            )
            for structure in entry_structures:
                structure["symbol"] = symbol
                structure["month"] = month
            all_entry_structures.extend(
                entry_structures
            )

            print(
                f"candidates={len(candidates)} "
                f"baseline_trades="
                f"{baseline['trade_count']} "
                f"W/L="
                f"{baseline['wins']}/"
                f"{baseline['losses']}",
                flush=True,
            )

    first_hit_summary = (
        summarize_candidate_first_hits(
            all_first_hits
        )
    )
    actual_entry_first_hit_summary = (
        summarize_candidate_first_hits(
            actual_entry_first_hits
        )
    )
    entry_filter_summary = (
        summarize_market_structure_experiments(
            entry_filter_rows
        )
    )
    rr_summary = (
        summarize_entry_reward_risk_candidates(
            all_candidates
        )
    )
    overall_features = (
        summarize_entry_indicator_samples(
            all_trade_samples
        )
    )
    symbol_features = {}
    for symbol in symbols:
        symbol_features[symbol] = (
            summarize_entry_indicator_samples(
                [
                    sample
                    for sample in all_trade_samples
                    if sample.get("symbol")
                    == symbol
                ]
            )
        )

    _print_first_hit_summary(
        first_hit_summary
    )
    print(
        "\n=== ACTUAL ENTRY FIRST-HIT SUMMARY ===",
        flush=True,
    )
    for row in actual_entry_first_hit_summary:
        profit = row[
            "profit_before_full_stop"
        ]
        print(
            f"{row['symbol']} "
            f"regime={row['regime']} "
            f"entries={row['candidates']} "
            f"+0.25R_before_-1R="
            f"{profit['0.25R']['profit_first']}/"
            f"{row['candidates']} "
            f"+0.5R_before_-1R="
            f"{profit['0.5R']['profit_first']}/"
            f"{row['candidates']} "
            f"+0.75R_before_-1R="
            f"{profit['0.75R']['profit_first']}/"
            f"{row['candidates']} "
            f"+1R_before_-1R="
            f"{profit['1R']['profit_first']}/"
            f"{row['candidates']}",
            flush=True,
        )

    print(
        "\n=== ENTRY FILTER DISCOVERY SUMMARY ===",
        flush=True,
    )
    for row in entry_filter_summary:
        print(
            f"{row['variant']}: "
            f"mean_return={row['mean_return_pct']}% "
            f"mean_dd={row['mean_drawdown_pct']}% "
            f"trades={row['total_trades']} "
            f"wins={row['wins']} "
            f"losses={row['losses']} "
            f"win_rate={row['win_rate_pct']}% "
            f"positive_windows="
            f"{row['positive_windows']}/"
            f"{row['windows']}",
            flush=True,
        )
    _print_entry_structures(
        all_entry_structures
    )
    _print_structure_failures(
        rr_summary
    )
    _print_feature_summary(
        label="ALL",
        summary=overall_features,
    )
    for symbol in symbols:
        _print_feature_summary(
            label=symbol,
            summary=symbol_features[symbol],
        )

    payload = {
        "lineage": args.lineage,
        "mode": "faithful",
        "production_strategy_changed": False,
        "ai_provider_calls": 0,
        "symbols": symbols,
        "months": months,
        "entry_hypothesis": {
            "lookback_minutes": (
                args.lookback
            ),
            "max_runup_pct": str(
                args.max_runup
            ),
            "support_timeframes": list(
                entry_tfs
            ),
            "support_min_strength": str(
                args.support_min
            ),
            "support_max_distance_pct": (
                str(
                    args.support_max_distance
                )
            ),
            "confirmation": (
                "positive_15m_macd_histogram"
            ),
        },
        "first_hit_reference": {
            "r_definition": (
                "entry_price * genome.stop_loss_pct"
            ),
            "stop_loss_pct": str(
                stop_loss_pct
            ),
            "max_hold_minutes": (
                max_hold_minutes
            ),
            "same_candle_policy": (
                "adverse_first_conservative"
            ),
        },
        "cache": cache_report,
        "baseline_windows": baseline_windows,
        "entry_candidates": all_candidates,
        "first_hit_samples": all_first_hits,
        "first_hit_summary": (
            first_hit_summary
        ),
        "actual_entry_first_hit_samples": (
            actual_entry_first_hits
        ),
        "actual_entry_first_hit_summary": (
            actual_entry_first_hit_summary
        ),
        "entry_filter_discovery": {
            "room_thresholds_pct": [
                str(value)
                for value in room_thresholds
            ],
            "room_bounce": {
                "min_resistance_distance_pct": (
                    str(args.bounce_room)
                ),
                "max_15m_range_position_pct": (
                    str(
                        args.bounce_max_range_position
                    )
                ),
                "min_1m_macd_pct": (
                    str(
                        args.bounce_min_1m_macd_pct
                    )
                ),
                "min_1m_momentum_pct": (
                    str(
                        args.bounce_min_1m_momentum_pct
                    )
                ),
            },
            "windows": entry_filter_rows,
            "summary": entry_filter_summary,
        },
        "actual_entry_structure_snapshots": (
            all_entry_structures
        ),
        "structure_availability": (
            rr_summary
        ),
        "winner_loser_features": {
            "overall": overall_features,
            "by_symbol": symbol_features,
            "samples": all_trade_samples,
        },
        "skipped": skipped,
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
