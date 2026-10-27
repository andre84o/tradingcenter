from __future__ import annotations

import asyncio
import math

from collections.abc import Awaitable, Callable
from datetime import date, datetime, time, timedelta, timezone
from decimal import Decimal
from typing import Any
from uuid import UUID

from app.config import Settings
from app.domain.models import BacktestMode
from app.services.backtest_fees import backtest_fee_bps
from app.services.backtest import run_multitimeframe_backtest
from app.services.research_direction import (
    is_parked_direction,
    short_side_park_summary,
)
from app.services.research_rules import entry_rule_contradictions
from app.services.research_test_profiles import RESEARCH_WINDOW_CAPITAL_USD
from app.services.research_validation_checkpoint import (
    CHECKPOINT_VERSION,
    index_validation_checkpoints,
    preflight_checkpoint_matches,
    validation_checkpoint_fingerprint,
    walk_forward_checkpoint_matches,
)
from app.services.strategy_registry import (
    required_timeframes_for_genome,
    research_entry_risk_for_genome,
    research_evaluation_interval_for_genome,
    research_exit_policy_for_genome,
    research_history_candles_for_genome,
    research_max_hold_minutes_for_genome,
)
from app.services.backtest_analysis import build_research_entry_risk_plan
from app.services.research_timeframe_synthesis import (
    SYNTHETIC_TIMEFRAME_SOURCES,
    aggregate_synthetic_candles,
    candle_open_time,
    ceil_to_interval,
    floor_to_interval,
    load_research_timeframe_candles,
    source_interval_for,
)
from app.services.walk_forward import (
    build_walk_forward_windows,
    evaluate_walk_forward_window,
    summarize_walk_forward,
)
from app.services.walk_forward_runner import (
    build_walk_forward_execution_protocol,
    execute_walk_forward,
)

ZERO = Decimal("0")

# Compatibility alias for callers/tests that historically imported this
# private mapping from research_validation. The authoritative policy now lives
# in research_timeframe_synthesis and is shared with the process-pool runner.
_SYNTHETIC_TIMEFRAME_SOURCES = SYNTHETIC_TIMEFRAME_SOURCES

ValidationProgressCallback = Callable[
    [dict[str, Any]],
    Awaitable[None],
]


class ResearchValidationError(RuntimeError):
    pass


def _effective_walk_forward_workers(
    *,
    settings: Settings,
    validation_timeframes: set[int],
    pending_window_count: int,
) -> int:
    if pending_window_count <= 1:
        return 1
    requested = int(settings.research_walk_forward_workers)
    if requested <= 1:
        return 1
    # B4 gives the shared process-pool runner the same deterministic
    # synthesis loader as preflight validation, so synthetic timeframes no
    # longer require a single-worker fallback.
    return min(requested, pending_window_count)


async def _run_preflight_with_progress(
    *,
    runner: Callable[..., dict[str, Any]],
    runner_kwargs: dict[str, Any],
    progress_callback: ValidationProgressCallback | None,
    progress_context: dict[str, Any],
    overall_start: float,
    overall_span: float,
) -> dict[str, Any]:
    if progress_callback is None:
        return await asyncio.to_thread(
            runner,
            **runner_kwargs,
        )

    loop = asyncio.get_running_loop()
    queue: asyncio.Queue[dict[str, Any] | None] = (
        asyncio.Queue()
    )

    def sync_progress(detail: dict[str, Any]) -> None:
        loop.call_soon_threadsafe(
            queue.put_nowait,
            detail,
        )

    async def consume_progress() -> None:
        last_key: tuple[str, int] | None = None
        while True:
            detail = await queue.get()
            if detail is None:
                return
            engine_phase = str(
                detail.get("phase") or "running"
            )
            engine_percent = float(
                detail.get("percent") or 0.0
            )
            bucket = int(engine_percent // 10) * 10
            key = (engine_phase, bucket)
            if key == last_key:
                continue
            last_key = key

            if engine_phase == "quant_precompute":
                engine_fraction = (
                    max(0.0, min(100.0, engine_percent))
                    / 200.0
                )
            elif engine_phase == "strategy_replay":
                engine_fraction = 0.5 + (
                    max(0.0, min(100.0, engine_percent))
                    / 200.0
                )
            else:
                engine_fraction = (
                    max(0.0, min(100.0, engine_percent))
                    / 100.0
                )

            await progress_callback(
                {
                    **progress_context,
                    "engine_phase": engine_phase,
                    "engine_percent": engine_percent,
                    "fraction": min(
                        1.0,
                        overall_start
                        + overall_span * engine_fraction,
                    ),
                }
            )

    consumer = asyncio.create_task(
        consume_progress()
    )
    try:
        result = await asyncio.to_thread(
            runner,
            progress_callback=sync_progress,
            **runner_kwargs,
        )
    finally:
        loop.call_soon_threadsafe(
            queue.put_nowait,
            None,
        )
        await consumer

    return result


def _d(value: Any, default: str = "0") -> Decimal:
    try:
        return Decimal(str(value))
    except Exception:
        return Decimal(default)


def _utc(value: datetime) -> datetime:
    if value.tzinfo is None:
        return value.replace(tzinfo=timezone.utc)
    return value.astimezone(timezone.utc)


def _date_start(value: str) -> datetime:
    parsed = date.fromisoformat(value)
    return datetime.combine(
        parsed,
        time.min,
        tzinfo=timezone.utc,
    )


def _candle_open_time(value: Any) -> datetime:
    return candle_open_time(value)


def _floor_to_interval(
    value: datetime,
    *,
    interval_minutes: int,
) -> datetime:
    return floor_to_interval(
        value,
        interval_minutes=interval_minutes,
    )


def _ceil_to_interval(
    value: datetime,
    *,
    interval_minutes: int,
) -> datetime:
    return ceil_to_interval(
        value,
        interval_minutes=interval_minutes,
    )


def _validation_source_interval(
    interval_minutes: int,
) -> int:
    return source_interval_for(interval_minutes)


def _aggregate_candles(
    rows: list[dict[str, Any]],
    *,
    source_interval_minutes: int,
    target_interval_minutes: int,
) -> list[dict[str, Any]]:
    return aggregate_synthetic_candles(
        rows,
        source_interval_minutes=source_interval_minutes,
        target_interval_minutes=target_interval_minutes,
    )


def _compact_backtest(result: dict[str, Any]) -> dict[str, Any]:
    return {
        "symbol": result.get("symbol"),
        "strategy_type": result.get("strategy_type"),
        "signal_source": result.get("signal_source"),
        "interval_minutes": result.get("interval_minutes"),
        "timeframes": result.get("timeframes"),
        "context_timeframes": result.get("context_timeframes"),
        "evaluation_window_started_at": result.get(
            "evaluation_window_started_at"
        ),
        "evaluation_window_ended_at": result.get(
            "evaluation_window_ended_at"
        ),
        "return_pct": result.get("return_pct"),
        "max_drawdown_pct": result.get(
            "max_drawdown_pct"
        ),
        "trade_count": result.get("trade_count"),
        "wins": result.get("wins"),
        "losses": result.get("losses"),
        "exchange_fee_usd": result.get(
            "exchange_fee_usd"
        ),
        "slippage_cost_usd": result.get(
            "slippage_cost_usd"
        ),
        "score_diagnostics": result.get(
            "score_diagnostics"
        ),
        "exit_reason_counts": result.get(
            "exit_reason_counts"
        ),
    }


def _compact_walk_forward(
    results: list[dict[str, Any]],
) -> dict[str, Any]:
    return compact_walk_forward_summary(
        summarize_walk_forward(results)
    )


def compact_walk_forward_summary(
    summary: dict[str, Any],
) -> dict[str, Any]:
    """Canonical compact walk-forward shape stored in validation_summary.

    Promotion Gate reads this shape (window strategy returns, regime
    breakdown, aggregate strategy metrics), so every candidate source —
    research_source validation and autonomous evolution — must use it.
    """

    compact_windows = []
    for item in summary.get("windows") or []:
        compact_windows.append(
            {
                "window": item.get("window"),
                "strategy": _compact_backtest(
                    item.get("strategy") or {}
                ),
                "benchmarks": {
                    "buy_and_hold": {
                        key: value
                        for key, value in (
                            item.get("benchmarks", {})
                            .get("buy_and_hold", {})
                            .items()
                        )
                        if key in {
                            "return_pct",
                            "max_drawdown_pct",
                            "trade_count",
                            "wins",
                            "losses",
                        }
                    },
                    "sma_trend": {
                        key: value
                        for key, value in (
                            item.get("benchmarks", {})
                            .get("sma_trend", {})
                            .items()
                        )
                        if key in {
                            "return_pct",
                            "max_drawdown_pct",
                            "trade_count",
                            "wins",
                            "losses",
                        }
                    },
                },
                "regime": item.get("regime"),
            }
        )

    return {
        key: value
        for key, value in summary.items()
        if key != "windows"
    } | {
        "windows": compact_windows
    }


def _challenger_rejection_details(
    eligibility: dict[str, Any],
) -> dict[str, Any]:
    if eligibility.get("eligible") is True:
        return {}

    checks = (
        eligibility.get("checks")
        if isinstance(eligibility.get("checks"), dict)
        else {}
    )
    failed_checks = [
        name
        for name, detail in checks.items()
        if isinstance(detail, dict)
        and detail.get("passed") is False
    ]
    reason = str(
        eligibility.get("reason")
        or "challenger_eligibility_failed"
    )
    details: dict[str, Any] = {
        "rejection_reason": reason,
        "failed_challenger_checks": failed_checks,
    }
    risk_adjusted = eligibility.get("risk_adjusted_checks")
    if isinstance(risk_adjusted, dict):
        details["failed_risk_adjusted_checks"] = [
            name
            for name, detail in risk_adjusted.items()
            if isinstance(detail, dict) and detail.get("passed") is False
        ]
    return details


CHALLENGER_ELIGIBILITY_V1 = "challenger-eligibility-v1"
CHALLENGER_ELIGIBILITY_V2 = "challenger-eligibility-v2"
CHALLENGER_ELIGIBILITY_VERSIONS = frozenset(
    {CHALLENGER_ELIGIBILITY_V1, CHALLENGER_ELIGIBILITY_V2}
)
CHALLENGER_SYMBOL_MODE_ALL = "all"
CHALLENGER_SYMBOL_MODE_PER_SYMBOL = "per_symbol"
CHALLENGER_SYMBOL_MODES = frozenset(
    {CHALLENGER_SYMBOL_MODE_ALL, CHALLENGER_SYMBOL_MODE_PER_SYMBOL}
)


def challenger_eligibility(
    *,
    per_symbol: dict[str, dict[str, Any]],
    settings: Settings,
    version: str = CHALLENGER_ELIGIBILITY_V1,
    symbol_mode: str = CHALLENGER_SYMBOL_MODE_ALL,
) -> dict[str, Any]:
    """Challenger gate over every symbol's walk-forward summary.

    ``symbol_mode="all"`` (default) is the single verdict described below,
    with unchanged output. ``"per_symbol"`` gives every symbol its own
    verdict (see ``_per_symbol_challenger_eligibility``).

    v1 (default, unchanged output) requires beating fully invested buy &
    hold and SMA trend in raw mean return. v2 keeps v1 as one path and adds
    a risk-adjusted path: the same sample, return and drawdown checks plus
    every symbol's annualized window Sharpe at or above
    ``research_challenger_min_sharpe``. v2's ``checks`` are v1's checks
    unchanged, so readers of individual checks (Promotion Gate) see the
    same values; the risk-adjusted checks are reported separately.

    Every version fails closed when a requested symbol has no history
    (``status == "insufficient_history"``): the other symbols cannot
    validate a symbol that was never tested. Symbols carried over from an
    earlier run always have walk-forward results, so they never count as
    missing.
    """
    if version not in CHALLENGER_ELIGIBILITY_VERSIONS:
        raise ValueError(f"Unsupported challenger eligibility {version}")
    if symbol_mode not in CHALLENGER_SYMBOL_MODES:
        raise ValueError(f"Unsupported challenger symbol mode {symbol_mode}")
    if symbol_mode == CHALLENGER_SYMBOL_MODE_PER_SYMBOL:
        return _per_symbol_challenger_eligibility(
            per_symbol=per_symbol, settings=settings, version=version
        )
    v1 = _challenger_eligibility_v1(per_symbol=per_symbol, settings=settings)
    if version == CHALLENGER_ELIGIBILITY_V1:
        result = v1
    else:
        result = _challenger_eligibility_v2(
            v1=v1, per_symbol=per_symbol, settings=settings
        )
    missing = sorted(
        symbol
        for symbol, value in per_symbol.items()
        if isinstance(value, dict)
        and value.get("status") == "insufficient_history"
    )
    if not missing:
        return result
    return {
        **result,
        "eligible": False,
        "reason": "missing_history_for_symbol",
        "missing_history_symbols": missing,
    }


def _per_symbol_challenger_eligibility(
    *,
    per_symbol: dict[str, dict[str, Any]],
    settings: Settings,
    version: str,
) -> dict[str, Any]:
    """One challenger verdict per symbol.

    A symbol with fewer than ``research_challenger_symbol_min_windows``
    windows or ``research_challenger_symbol_min_trades`` trades (including
    a symbol without history) is ``insufficient_data`` and excluded: it
    neither validates nor blocks the candidate. Every other symbol is
    judged alone by the normal gate (``version``) and is ``validated`` or
    ``rejected``. The candidate is eligible when at least one symbol is
    validated; the top-level checks, paths and risk-adjusted checks are the
    normal gate over the validated symbols only, so readers of those fields
    see exactly the symbols that passed.
    """
    min_windows = int(settings.research_challenger_symbol_min_windows)
    min_trades = int(settings.research_challenger_symbol_min_trades)
    rows: list[dict[str, Any]] = []
    sufficient: dict[str, dict[str, Any]] = {}
    validated: dict[str, dict[str, Any]] = {}
    for symbol in sorted(per_symbol):
        value = per_symbol[symbol]
        if not isinstance(value, dict):
            continue
        walk_forward = value.get("walk_forward")
        walk_forward = walk_forward if isinstance(walk_forward, dict) else {}
        windows = int(walk_forward.get("window_count") or 0)
        trades = int(
            (walk_forward.get("strategy") or {}).get("trade_count") or 0
        )
        row: dict[str, Any] = {
            "symbol": symbol,
            "windows": windows,
            "trades": trades,
            "carried_over": bool(value.get("carried_over")),
        }
        if windows < min_windows or trades < min_trades:
            rows.append(
                {
                    **row,
                    "status": "insufficient_data",
                    "reason": (
                        "no_history"
                        if windows == 0
                        or value.get("status") == "insufficient_history"
                        else "below_minimum_sample"
                    ),
                    "required": {
                        "min_windows": min_windows,
                        "min_trades": min_trades,
                    },
                }
            )
            continue
        sufficient[symbol] = value
        single = challenger_eligibility(
            per_symbol={symbol: value}, settings=settings, version=version
        )
        sharpe = (
            (single.get("risk_adjusted_checks") or {}).get(
                "minimum_window_sharpe"
            )
            or {}
        ).get("actual_min")
        rows.append(
            {
                **row,
                "status": "validated" if single.get("eligible") else "rejected",
                "reason": single.get("reason"),
                "paths": single.get("paths"),
                "window_sharpe": sharpe,
            }
        )
        if single.get("eligible"):
            validated[symbol] = value

    pool = validated or sufficient or per_symbol
    pooled = (
        challenger_eligibility(
            per_symbol=pool, settings=settings, version=version
        )
        if pool
        else {"checks": {}}
    )
    if validated:
        reason = "per_symbol_challenger_gates_passed"
    elif sufficient:
        reason = "no_symbol_passed_challenger_gates"
    else:
        reason = "insufficient_data_for_every_symbol"
    return {
        **pooled,
        "eligible": bool(validated),
        "reason": reason,
        "paper_promotion_allowed": False,
        "symbol_mode": CHALLENGER_SYMBOL_MODE_PER_SYMBOL,
        "evaluated_symbols": sorted(pool) if validated else [],
        "validated_symbols": sorted(validated),
        "rejected_symbols": sorted(
            row["symbol"] for row in rows if row["status"] == "rejected"
        ),
        "insufficient_data_symbols": sorted(
            row["symbol"]
            for row in rows
            if row["status"] == "insufficient_data"
        ),
        "symbol_minimums": {
            "min_windows": min_windows,
            "min_trades": min_trades,
        },
        "symbols": rows,
    }


def window_sharpe_annualized(
    window_returns_pct: list[Decimal],
    *,
    test_days: int,
) -> Decimal | None:
    """Mean / sample stdev of window returns, annualized by sqrt(365/test).

    The same formula as the research report's ``window_sharpe_annualized``.
    None with fewer than two windows or zero variance.
    """
    if len(window_returns_pct) < 2 or test_days <= 0:
        return None
    mean = sum(window_returns_pct, ZERO) / Decimal(len(window_returns_pct))
    variance = sum(
        ((value - mean) ** 2 for value in window_returns_pct), ZERO
    ) / Decimal(len(window_returns_pct) - 1)
    if variance <= ZERO:
        return None
    return Decimal(
        str(
            float(mean)
            / math.sqrt(float(variance))
            * math.sqrt(365 / test_days)
        )
    )


def _symbol_window_returns(value: dict[str, Any]) -> list[Decimal]:
    walk_forward = value.get("walk_forward")
    if not isinstance(walk_forward, dict):
        return []
    returns = []
    for window in walk_forward.get("windows") or []:
        if not isinstance(window, dict):
            continue
        strategy = window.get("strategy") or {}
        if strategy.get("return_pct") is not None:
            returns.append(_d(strategy.get("return_pct")))
    return returns


def _challenger_eligibility_v2(
    *,
    v1: dict[str, Any],
    per_symbol: dict[str, dict[str, Any]],
    settings: Settings,
) -> dict[str, Any]:
    v1_checks = v1.get("checks") or {}
    raw_benchmark_passed = bool(v1.get("eligible"))
    test_days = int(settings.research_walk_forward_test_days)
    required = settings.research_challenger_min_sharpe
    sharpe_by_symbol: dict[str, str | None] = {}
    sharpe_values: list[Decimal] = []
    sharpe_missing = False
    for symbol, value in per_symbol.items():
        walk_forward = value.get("walk_forward")
        if not (
            isinstance(walk_forward, dict)
            and int(walk_forward.get("window_count") or 0) > 0
        ):
            continue
        sharpe = window_sharpe_annualized(
            _symbol_window_returns(value), test_days=test_days
        )
        sharpe_by_symbol[symbol] = None if sharpe is None else str(sharpe)
        if sharpe is None:
            sharpe_missing = True
        else:
            sharpe_values.append(sharpe)
    weakest = min(sharpe_values) if sharpe_values else None
    sharpe_check = {
        # Every symbol must clear the floor: a strong symbol cannot hide a
        # weak one. A symbol without a defined Sharpe fails closed.
        "passed": bool(
            sharpe_by_symbol
            and not sharpe_missing
            and weakest is not None
            and weakest >= required
        ),
        "actual_min": None if weakest is None else str(weakest),
        "per_symbol": sharpe_by_symbol,
        "required": f">= {required}",
        "annualization": f"sqrt(365 / {test_days})",
    }
    risk_adjusted_checks = {
        key: v1_checks[key]
        for key in (
            "minimum_windows",
            "minimum_trades",
            "positive_mean_return",
            "drawdown_limit",
        )
        if key in v1_checks
    }
    risk_adjusted_checks["minimum_window_sharpe"] = sharpe_check
    risk_adjusted_passed = len(risk_adjusted_checks) == 5 and all(
        bool(item.get("passed")) for item in risk_adjusted_checks.values()
    )
    eligible = raw_benchmark_passed or risk_adjusted_passed
    if raw_benchmark_passed:
        reason = "all_challenger_gates_passed"
    elif risk_adjusted_passed:
        reason = "risk_adjusted_challenger_gates_passed"
    else:
        reason = "one_or_more_challenger_gates_failed"
    return {
        **v1,
        "version": CHALLENGER_ELIGIBILITY_V2,
        "eligible": eligible,
        "reason": reason,
        "paths": {
            "raw_benchmark": raw_benchmark_passed,
            "risk_adjusted": risk_adjusted_passed,
        },
        "risk_adjusted_checks": risk_adjusted_checks,
    }


def _challenger_eligibility_v1(
    *,
    per_symbol: dict[str, dict[str, Any]],
    settings: Settings,
) -> dict[str, Any]:
    summaries = [
        value.get("walk_forward")
        for value in per_symbol.values()
        if isinstance(
            value.get("walk_forward"),
            dict,
        )
        and int(
            value["walk_forward"].get(
                "window_count"
            )
            or 0
        ) > 0
    ]
    if not summaries:
        return {
            "eligible": False,
            "reason": "no_walk_forward_results",
            "checks": {},
        }

    total_windows = sum(
        int(item.get("window_count") or 0)
        for item in summaries
    )
    total_trades = sum(
        int(
            (item.get("strategy") or {}).get(
                "trade_count"
            )
            or 0
        )
        for item in summaries
    )

    mean_returns = [
        _d(
            (item.get("strategy") or {}).get(
                "mean_return_pct"
            )
        )
        for item in summaries
        if (item.get("strategy") or {}).get(
            "mean_return_pct"
        )
        is not None
    ]
    bh_deltas = [
        _d(
            (item.get("paired_deltas") or {}).get(
                "strategy_minus_buy_and_hold_mean_pct"
            )
        )
        for item in summaries
        if (item.get("paired_deltas") or {}).get(
            "strategy_minus_buy_and_hold_mean_pct"
        )
        is not None
    ]
    sma_deltas = [
        _d(
            (item.get("paired_deltas") or {}).get(
                "strategy_minus_sma_trend_mean_pct"
            )
        )
        for item in summaries
        if (item.get("paired_deltas") or {}).get(
            "strategy_minus_sma_trend_mean_pct"
        )
        is not None
    ]
    drawdowns = [
        _d(
            (item.get("strategy") or {}).get(
                "worst_max_drawdown_pct"
            )
        )
        for item in summaries
        if (item.get("strategy") or {}).get(
            "worst_max_drawdown_pct"
        )
        is not None
    ]

    mean_return = (
        sum(mean_returns, ZERO)
        / Decimal(len(mean_returns))
        if mean_returns
        else ZERO
    )
    mean_bh_delta = (
        sum(bh_deltas, ZERO)
        / Decimal(len(bh_deltas))
        if bh_deltas
        else ZERO
    )
    mean_sma_delta = (
        sum(sma_deltas, ZERO)
        / Decimal(len(sma_deltas))
        if sma_deltas
        else ZERO
    )
    worst_drawdown = (
        max(drawdowns)
        if drawdowns
        else Decimal("100")
    )

    checks = {
        "minimum_windows": {
            "passed": (
                total_windows
                >= settings.research_challenger_min_windows
            ),
            "actual": total_windows,
            "required": (
                settings.research_challenger_min_windows
            ),
        },
        "minimum_trades": {
            "passed": (
                total_trades
                >= settings.research_challenger_min_trades
            ),
            "actual": total_trades,
            "required": (
                settings.research_challenger_min_trades
            ),
        },
        "positive_mean_return": {
            "passed": mean_return > ZERO,
            "actual_pct": str(mean_return),
            "required": "> 0",
        },
        "beats_buy_and_hold_mean": {
            "passed": mean_bh_delta > ZERO,
            "actual_pct": str(mean_bh_delta),
            "required": "> 0",
        },
        "beats_sma_trend_mean": {
            "passed": mean_sma_delta > ZERO,
            "actual_pct": str(mean_sma_delta),
            "required": "> 0",
        },
        "drawdown_limit": {
            "passed": (
                worst_drawdown
                <= settings.research_challenger_max_drawdown_pct
            ),
            "actual_pct": str(worst_drawdown),
            "maximum_pct": str(
                settings.research_challenger_max_drawdown_pct
            ),
        },
    }
    eligible = all(
        bool(value.get("passed"))
        for value in checks.values()
    )
    return {
        "eligible": eligible,
        "reason": (
            "all_challenger_gates_passed"
            if eligible
            else "one_or_more_challenger_gates_failed"
        ),
        "paper_promotion_allowed": False,
        "checks": checks,
        "aggregate": {
            "symbols_with_walk_forward": len(summaries),
            "total_windows": total_windows,
            "total_trades": total_trades,
            "mean_strategy_return_pct": str(
                mean_return
            ),
            "mean_strategy_minus_buy_hold_pct": str(
                mean_bh_delta
            ),
            "mean_strategy_minus_sma_pct": str(
                mean_sma_delta
            ),
            "worst_max_drawdown_pct": str(
                worst_drawdown
            ),
        },
    }


async def _common_history_bounds(
    *,
    repository: Any,
    exchange: str,
    symbol: str,
    timeframes: set[int],
    settings: Settings,
) -> tuple[datetime, datetime] | None:
    desired_start = _date_start(
        settings.research_validation_start_date
    )
    desired_end = _date_start(
        settings.research_validation_end_date
    )
    starts: list[datetime] = [desired_start]
    ends: list[datetime] = [desired_end]

    for interval in sorted(timeframes):
        source_interval = _validation_source_interval(
            interval
        )
        bounds = await repository.get_historical_candle_bounds(
            exchange=exchange,
            symbol=symbol,
            interval_minutes=source_interval,
        )
        if bounds is None:
            return None

        first_open = _utc(bounds["first_open_time"])
        last_end = _utc(bounds["last_open_time"]) + timedelta(
            minutes=source_interval
        )
        if source_interval != interval:
            first_open = _ceil_to_interval(
                first_open,
                interval_minutes=interval,
            )
            last_end = _floor_to_interval(
                last_end,
                interval_minutes=interval,
            )
            if last_end <= first_open:
                return None

        starts.append(first_open)
        ends.append(last_end)

    start = max(starts)
    end = min(ends)
    if end <= start:
        return None
    return start, end


async def _load_candle_sets(
    *,
    repository: Any,
    exchange: str,
    symbol: str,
    timeframes: set[int],
    start: datetime,
    end: datetime,
    settings: Settings,
    benchmark_sma_lookback: int = 20,
    benchmark_interval: int = 240,
    history_candles: int | None = None,
) -> dict[int, list[dict[str, Any]]]:
    candle_sets: dict[int, list[dict[str, Any]]] = {}
    for interval in sorted(timeframes):
        warmup_bars = (
            history_candles
            if history_candles is not None
            else settings.quant_history_candles
        ) + 2
        if interval == benchmark_interval:
            warmup_bars = max(
                warmup_bars,
                benchmark_sma_lookback + 5,
            )
        load_start = start - timedelta(
            minutes=interval * warmup_bars
        )
        loaded = await load_research_timeframe_candles(
            repository=repository,
            exchange=exchange,
            symbol=symbol,
            target_interval_minutes=interval,
            start=load_start,
            end=end,
        )
        source_interval = int(
            loaded["source_interval_minutes"]
        )
        rows = list(loaded["rows"])
        if len(rows) < settings.quant_min_candles:
            source_note = (
                f" synthesized from {source_interval}m"
                if source_interval != interval
                else ""
            )
            raise ResearchValidationError(
                f"{symbol} {interval}m has only {len(rows)} candles"
                f"{source_note} inside the validation range"
            )
        candle_sets[interval] = rows
    return candle_sets


def _carried_over_per_symbol(
    *,
    candidate: dict[str, Any],
    settings: Settings,
    benchmark_interval: int,
    current_symbols: list[str],
) -> dict[str, dict[str, Any]]:
    """Earlier per-symbol results this validation keeps for other symbols.

    A symbol validated in an earlier run (e.g. BTC/USD alone, then ETH/USD
    alone) is kept only when its checkpoint fingerprint is exactly the
    fingerprint this candidate, genome and settings would produce for that
    run's symbol list, i.e. the earlier run differs from this one only in
    which symbols it covered. Anything else is dropped (fail closed).
    """
    previous = candidate.get("validation_summary")
    if not isinstance(previous, dict):
        return {}
    previous_per_symbol = previous.get("per_symbol")
    if not isinstance(previous_per_symbol, dict):
        return {}
    run_fingerprint = (previous.get("checkpointing") or {}).get("fingerprint")
    run_symbols = (previous.get("checkpointing") or {}).get("symbols")
    expected: dict[tuple[str, ...], str] = {}

    def fingerprint_for(symbols: tuple[str, ...]) -> str:
        if symbols not in expected:
            expected[symbols] = validation_checkpoint_fingerprint(
                candidate=candidate,
                settings=settings.model_copy(
                    update={"market_data_symbols": ",".join(symbols)}
                ),
                benchmark_interval=benchmark_interval,
            )
        return expected[symbols]

    kept: dict[str, dict[str, Any]] = {}
    for symbol, value in previous_per_symbol.items():
        if symbol in current_symbols or not isinstance(value, dict):
            continue
        walk_forward = value.get("walk_forward")
        if not (
            isinstance(walk_forward, dict)
            and int(walk_forward.get("window_count") or 0) > 0
        ):
            continue
        fingerprint = value.get("checkpoint_fingerprint") or run_fingerprint
        if not fingerprint:
            continue
        symbols = value.get("checkpoint_symbols") or run_symbols
        if symbols:
            orders = [tuple(symbols)]
        else:
            # Summaries from before checkpointing.symbols existed: the
            # stored key order is not reliable (jsonb), so try every order.
            from itertools import permutations

            keys = tuple(previous_per_symbol)
            orders = list(permutations(keys)) if len(keys) <= 3 else []
        match = next(
            (
                order
                for order in orders
                if fingerprint_for(order) == fingerprint
            ),
            None,
        )
        if match is None:
            continue
        kept[symbol] = {
            **value,
            "checkpoint_fingerprint": fingerprint,
            "checkpoint_symbols": list(match),
            "carried_over": True,
        }
    return kept


async def validate_strategy_candidate(
    *,
    candidate: dict[str, Any],
    settings: Settings,
    backtest_repository: Any,
    progress_callback: ValidationProgressCallback | None = None,
    checkpoint_repository: Any | None = None,
) -> tuple[str, dict[str, Any]]:
    candidate_id = UUID(str(candidate["id"]))
    genome = candidate.get("genome") or {}
    rule_spec = genome.get("rule_spec") or {}

    contradictions = entry_rule_contradictions(
        rule_spec.get("entry_rules") or []
    )
    required_features = list(
        dict.fromkeys(
            str(value).strip()
            for value in (
                rule_spec.get("required_features")
                or []
            )
            if str(value).strip()
        )
    )
    direction = str(
        rule_spec.get("direction") or ""
    ).lower()
    genome_trading_style = str(
        genome.get("trading_style")
        or "unspecified"
    ).strip().lower()
    rule_trading_style = str(
        rule_spec.get("trading_style")
        or genome_trading_style
    ).strip().lower()
    trading_style = genome_trading_style

    hard_blockers: list[str] = []
    if contradictions:
        hard_blockers.append("contradictory_entry_rules")
    # The adapter is long-only spot. A short or ambiguous candidate is not
    # rejected for its side: it is parked below (needs_feature,
    # short_side_execution) unless another hard blocker rejects it.
    direction_parked = is_parked_direction(direction)

    required_timeframes = set(
        required_timeframes_for_genome(genome)
    )
    if not required_timeframes and not required_features:
        hard_blockers.append("no_required_timeframes")
    try:
        history_candles = research_history_candles_for_genome(
            genome,
            default=settings.quant_history_candles,
        )
    except ValueError:
        history_candles = settings.quant_history_candles
        hard_blockers.append("invalid_research_history_candles")
    default_evaluation_interval = max(
        1,
        settings.intelligence_poll_seconds // 60,
    )
    try:
        evaluation_interval = research_evaluation_interval_for_genome(
            genome,
            default=default_evaluation_interval,
        )
    except ValueError:
        evaluation_interval = default_evaluation_interval
        hard_blockers.append("invalid_research_evaluation_interval")
    # Research-only exit policy and ATR entry risk: frozen into every
    # preflight and window below; invalid specs reject the candidate.
    try:
        research_exit_policy = research_exit_policy_for_genome(genome)
    except ValueError:
        research_exit_policy = None
        hard_blockers.append("invalid_research_exit_policy")
    try:
        research_entry_risk = research_entry_risk_for_genome(genome)
    except ValueError:
        research_entry_risk = None
        hard_blockers.append("invalid_research_entry_risk")
    entry_risk_plan = build_research_entry_risk_plan(research_entry_risk)
    try:
        # Replay reads the field itself; validated here so an invalid value
        # rejects the candidate instead of failing inside a window.
        research_max_hold_minutes_for_genome(genome, default=1)
    except ValueError:
        hard_blockers.append("invalid_research_max_hold_minutes")

    evidence = (
        candidate.get("evidence")
        if isinstance(candidate.get("evidence"), dict)
        else {}
    )
    concepts = (
        evidence.get("concepts")
        if isinstance(evidence.get("concepts"), list)
        else []
    )
    feature_builder = (
        evidence.get("feature_builder")
        if isinstance(
            evidence.get("feature_builder"),
            dict,
        )
        else {}
    )
    required_feature_keys = {
        value.strip().lower().replace("-", "_").replace(" ", "_")
        for value in required_features
    }
    concept_evidence = [
        {
            "name": str(item.get("name") or ""),
            "description": str(item.get("description") or ""),
            "confidence": item.get("confidence"),
        }
        for item in concepts
        if isinstance(item, dict)
        and str(item.get("name") or "")
        .strip()
        .lower()
        .replace("-", "_")
        .replace(" ", "_")
        in required_feature_keys
    ]

    base_summary: dict[str, Any] = {
        "validation_version": "research-validation-v1",
        "candidate_id": str(candidate_id),
        "lineage": candidate.get("lineage"),
        "strategy_type": candidate.get(
            "strategy_type"
        ),
        "logical_consistency": {
            "passed": not contradictions,
            "contradictions": contradictions,
        },
        "adapter_blockers": hard_blockers,
        "required_timeframes": sorted(
            required_timeframes
        ),
        "validation_range_requested": {
            "start": settings.research_validation_start_date,
            "end": settings.research_validation_end_date,
        },
        "provider_calls": 0,
        "paper_promotion_allowed": False,
        "feature_builder": feature_builder,
        "trading_style": trading_style,
        "rule_trading_style": rule_trading_style,
    }

    if direction_parked and not hard_blockers:
        return "needs_feature", short_side_park_summary(
            candidate=candidate,
            direction=direction,
            ambiguous=bool(
                (candidate.get("hypothesis") or {}).get("direction_ambiguous")
                if isinstance(candidate.get("hypothesis"), dict)
                else False
            )
            or None,
            base=base_summary,
        )

    if hard_blockers:
        if direction_parked:
            # Rejected for another blocker; the side is recorded last so the
            # rejection reason stays the other blocker.
            hard_blockers.append("long_only_spot_adapter")
        return "rejected", {
            **base_summary,
            "rejection_reason": hard_blockers[0],
            "final_status": "rejected",
            "challenger_eligibility": {
                "eligible": False,
                "paper_promotion_allowed": False,
                "reason": hard_blockers[0],
            },
        }

    supported_trading_styles = {"day", "swing"}
    style_reason: str | None = None
    observed_style = trading_style
    if trading_style not in supported_trading_styles:
        style_reason = (
            "trading_style_unspecified"
            if trading_style in {"", "unspecified"}
            else "unsupported_trading_style"
        )
    elif rule_trading_style not in supported_trading_styles:
        observed_style = rule_trading_style
        style_reason = (
            "trading_style_unspecified"
            if rule_trading_style in {"", "unspecified"}
            else "unsupported_trading_style"
        )
    elif rule_trading_style != trading_style:
        observed_style = (
            f"genome={trading_style},rule_spec={rule_trading_style}"
        )
        style_reason = "trading_style_inconsistent"

    if style_reason is not None:
        return "needs_feature", {
            **base_summary,
            "final_status": "needs_feature",
            "feature_gap": {
                "reason": style_reason,
                "required_features": [],
                "concept_evidence": [],
                "next_action": (
                    "resolve_trading_style_from_source_evidence"
                ),
                "resume_policy": (
                    "automatic_revalidation_after_trading_style_resolution"
                ),
                "resolutions": [],
                "field": "trading_style",
                "observed_value": observed_style,
                "allowed_values": ["day", "swing"],
            },
            "challenger_eligibility": {
                "eligible": False,
                "paper_promotion_allowed": False,
                "reason": style_reason,
            },
        }

    if required_features:
        resolutions = (
            feature_builder.get("resolutions")
            if isinstance(
                feature_builder.get(
                    "resolutions"
                ),
                list,
            )
            else []
        )
        resolution_statuses = {
            str(item.get("status") or "")
            for item in resolutions
            if isinstance(item, dict)
        }
        if "reextract_required" in resolution_statuses:
            next_action = (
                "reextract_source_after_feature_support"
            )
        elif "spec_ready" in resolution_statuses:
            next_action = (
                "verify_feature_spec_or_add_engine_support"
            )
        else:
            next_action = (
                "run_feature_builder"
            )

        return "needs_feature", {
            **base_summary,
            "final_status": "needs_feature",
            "feature_gap": {
                "reason": "feature_support_required",
                "required_features": required_features,
                "concept_evidence": concept_evidence,
                "next_action": next_action,
                "resume_policy": (
                    "automatic_revalidation_when_registry_supports_feature"
                ),
                "resolutions": resolutions,
            },
            "challenger_eligibility": {
                "eligible": False,
                "paper_promotion_allowed": False,
                "reason": "feature_support_required",
            },
        }

    async def emit_progress(
        *,
        phase: str,
        fraction: float,
        symbol: str | None = None,
        symbol_index: int | None = None,
        symbol_total: int | None = None,
        window_index: int | None = None,
        window_total: int | None = None,
        window_status: str | None = None,
        resumed_from_checkpoint: bool | None = None,
        checkpoint_count: int | None = None,
    ) -> None:
        if progress_callback is None:
            return
        payload: dict[str, Any] = {
            "phase": phase,
            "fraction": max(0.0, min(1.0, fraction)),
        }
        if symbol is not None:
            payload["symbol"] = symbol
        if symbol_index is not None:
            payload["symbol_index"] = symbol_index
        if symbol_total is not None:
            payload["symbol_total"] = symbol_total
        if window_index is not None:
            payload["window_index"] = window_index
        if window_total is not None:
            payload["window_total"] = window_total
        if window_status is not None:
            payload["window_status"] = window_status
        if resumed_from_checkpoint is not None:
            payload["resumed_from_checkpoint"] = (
                resumed_from_checkpoint
            )
        if checkpoint_count is not None:
            payload["checkpoint_count"] = checkpoint_count
        await progress_callback(payload)

    benchmark_interval = 240
    # Research validation reads Kraken SPOT history only (historical_candles);
    # the fee owner is app.services.backtest_fees (the OKX SPOT taker fee
    # with FEE_MODEL=okx-fees-v1).
    fee_bps = backtest_fee_bps(settings)
    checkpoint_fingerprint = validation_checkpoint_fingerprint(
        candidate=candidate,
        settings=settings,
        benchmark_interval=benchmark_interval,
    )
    checkpoint_rows: list[dict[str, Any]] = []
    if checkpoint_repository is not None:
        # Only this run's symbols: another symbol's completed windows from
        # an earlier run stay (see _carried_over_per_symbol).
        await checkpoint_repository.prune_validation_checkpoints(
            candidate_id=candidate_id,
            validation_fingerprint=checkpoint_fingerprint,
            symbols=list(settings.market_data_symbol_list),
        )
        checkpoint_rows = (
            await checkpoint_repository.get_validation_checkpoints(
                candidate_id=candidate_id,
                validation_fingerprint=checkpoint_fingerprint,
            )
        )
    checkpoints = index_validation_checkpoints(
        checkpoint_rows
    )
    reused_preflights = 0
    reused_windows = 0
    saved_preflights = 0
    saved_windows = 0

    exchange = settings.market_data_provider.lower()
    validation_timeframes = (
        required_timeframes
        | {benchmark_interval}
    )
    per_symbol: dict[str, dict[str, Any]] = {}

    symbol_plans: list[dict[str, Any]] = []
    symbols = list(settings.market_data_symbol_list)
    for symbol in symbols:
        bounds = await _common_history_bounds(
            repository=backtest_repository,
            exchange=exchange,
            symbol=symbol,
            timeframes=validation_timeframes,
            settings=settings,
        )
        if bounds is None:
            symbol_plans.append(
                {
                    "symbol": symbol,
                    "bounds": None,
                    "windows": [],
                }
            )
            continue

        history_start, history_end = bounds
        windows = build_walk_forward_windows(
            evaluation_start=history_start,
            evaluation_end=history_end,
            train_days=(
                settings.research_walk_forward_train_days
            ),
            test_days=(
                settings.research_walk_forward_test_days
            ),
            purge_minutes=(
                settings.research_walk_forward_purge_minutes
            ),
            embargo_minutes=(
                settings.research_walk_forward_embargo_days
                * 24
                * 60
            ),
            anchor=settings.research_walk_forward_anchor,
        )
        symbol_plans.append(
            {
                "symbol": symbol,
                "bounds": bounds,
                "windows": windows,
            }
        )

    total_units = max(
        1,
        sum(
            1 + len(plan["windows"])
            for plan in symbol_plans
        ),
    )
    completed_units = 0
    symbol_total = len(symbol_plans)

    for symbol_index, plan in enumerate(
        symbol_plans,
        start=1,
    ):
        symbol = str(plan["symbol"])
        bounds = plan["bounds"]
        windows = list(plan["windows"])

        if bounds is None:
            per_symbol[symbol] = {
                "status": "insufficient_history",
            }
            completed_units += 1
            await emit_progress(
                phase="symbol_complete",
                fraction=completed_units / total_units,
                symbol=symbol,
                symbol_index=symbol_index,
                symbol_total=symbol_total,
                window_total=0,
                window_status="insufficient_history",
            )
            continue

        history_start, history_end = bounds
        base_interval = min(required_timeframes)
        preflight_start = max(
            history_start,
            history_end
            - timedelta(
                days=settings.research_backtest_days
            ),
        )

        preflight_key = (
            symbol,
            "preflight",
            0,
        )
        preflight_checkpoint = checkpoints.get(
            preflight_key
        )
        history_start_iso = history_start.isoformat()
        history_end_iso = history_end.isoformat()
        preflight_start_iso = preflight_start.isoformat()

        if preflight_checkpoint_matches(
            preflight_checkpoint,
            history_start=history_start_iso,
            history_end=history_end_iso,
            preflight_start=preflight_start_iso,
        ):
            preflight = dict(
                preflight_checkpoint["result"]
            )
            backtest_id = str(
                preflight_checkpoint["backtest_id"]
            )
            reused_preflights += 1
            completed_units += 1
            await emit_progress(
                phase="historical_preflight_complete",
                fraction=completed_units / total_units,
                symbol=symbol,
                symbol_index=symbol_index,
                symbol_total=symbol_total,
                window_total=len(windows),
                window_status="checkpoint",
                resumed_from_checkpoint=True,
                checkpoint_count=(
                    reused_preflights
                    + reused_windows
                ),
            )
        else:
            await emit_progress(
                phase="historical_preflight",
                fraction=completed_units / total_units,
                symbol=symbol,
                symbol_index=symbol_index,
                symbol_total=symbol_total,
                window_total=len(windows),
                window_status="running",
            )

            strategy_candles = await _load_candle_sets(
                repository=backtest_repository,
                exchange=exchange,
                symbol=symbol,
                timeframes=required_timeframes,
                start=preflight_start,
                end=history_end,
                settings=settings,
                history_candles=history_candles,
            )

            preflight = await _run_preflight_with_progress(
                runner=run_multitimeframe_backtest,
                runner_kwargs={
                    "candle_sets": strategy_candles,
                    "genome": genome,
                    "symbol": symbol,
                    "base_interval_minutes": base_interval,
                    "initial_capital_usd": Decimal("100"),
                    "fee_bps": fee_bps,
                    "slippage_bps": settings.paper_slippage_bps,
                    "mode": BacktestMode.RESEARCH,
                    "evaluation_interval_minutes": evaluation_interval,
                    "history_candles": history_candles,
                    "min_candles": settings.quant_min_candles,
                    "evaluation_start": preflight_start,
                    "evaluation_end": history_end,
                    "research_exit_policy": research_exit_policy,
                    "entry_risk_plan": entry_risk_plan,
                },
                progress_callback=progress_callback,
                progress_context={
                    "phase": "historical_preflight",
                    "symbol": symbol,
                    "symbol_index": symbol_index,
                    "symbol_total": symbol_total,
                    "window_total": len(windows),
                    "window_status": "running",
                },
                overall_start=completed_units / total_units,
                overall_span=1 / total_units,
            )
            backtest_id = await backtest_repository.save_run(
                agent_id=None,
                lineage=str(
                    candidate.get("lineage")
                    or candidate_id
                ),
                result=preflight,
            )
            if checkpoint_repository is not None:
                await checkpoint_repository.save_validation_checkpoint(
                    candidate_id=candidate_id,
                    validation_fingerprint=checkpoint_fingerprint,
                    symbol=symbol,
                    checkpoint_kind="preflight",
                    window_index=0,
                    payload={
                        "checkpoint_version": CHECKPOINT_VERSION,
                        "history_start": history_start_iso,
                        "history_end": history_end_iso,
                        "preflight_start": preflight_start_iso,
                        "backtest_id": str(backtest_id),
                        "result": preflight,
                    },
                )
                saved_preflights += 1

            completed_units += 1
            await emit_progress(
                phase="historical_preflight_complete",
                fraction=completed_units / total_units,
                symbol=symbol,
                symbol_index=symbol_index,
                symbol_total=symbol_total,
                window_total=len(windows),
                window_status="completed",
            )

        window_results: list[dict[str, Any]] = []
        pending_windows: list[tuple[int, Any]] = []
        windows_by_index: dict[int, Any] = {}

        for window_index, window in enumerate(
            windows,
            start=1,
        ):
            windows_by_index[int(window.index)] = window
            window_payload = window.as_dict()
            checkpoint_key = (
                symbol,
                "walk_forward",
                window_index,
            )
            window_checkpoint = checkpoints.get(
                checkpoint_key
            )
            if walk_forward_checkpoint_matches(
                window_checkpoint,
                window=window_payload,
            ):
                window_results.append(
                    dict(window_checkpoint["result"])
                )
                reused_windows += 1
                completed_units += 1
                await emit_progress(
                    phase="walk_forward",
                    fraction=completed_units / total_units,
                    symbol=symbol,
                    symbol_index=symbol_index,
                    symbol_total=symbol_total,
                    window_index=window_index,
                    window_total=len(windows),
                    window_status="checkpoint",
                    resumed_from_checkpoint=True,
                    checkpoint_count=(
                        reused_preflights
                        + reused_windows
                    ),
                )
            else:
                pending_windows.append(
                    (window_index, window)
                )

        effective_workers = _effective_walk_forward_workers(
            settings=settings,
            validation_timeframes=validation_timeframes,
            pending_window_count=len(pending_windows),
        )

        if pending_windows and effective_workers > 1:
            await emit_progress(
                phase="walk_forward",
                fraction=completed_units / total_units,
                symbol=symbol,
                symbol_index=symbol_index,
                symbol_total=symbol_total,
                window_index=pending_windows[0][0],
                window_total=len(windows),
                window_status=(
                    f"parallel:{effective_workers}"
                ),
            )

            async def persist_parallel_result(
                result: dict[str, Any],
                _results: list[dict[str, Any]],
            ) -> None:
                nonlocal saved_windows
                nonlocal completed_units

                result_window = result.get("window") or {}
                window_index = int(
                    result_window.get("index") or 0
                )
                window = windows_by_index.get(
                    window_index
                )
                if window is None:
                    raise ResearchValidationError(
                        "Parallel walk-forward returned "
                        f"unknown window index {window_index}"
                    )

                if checkpoint_repository is not None:
                    await checkpoint_repository.save_validation_checkpoint(
                        candidate_id=candidate_id,
                        validation_fingerprint=checkpoint_fingerprint,
                        symbol=symbol,
                        checkpoint_kind="walk_forward",
                        window_index=window_index,
                        payload={
                            "checkpoint_version": CHECKPOINT_VERSION,
                            "window": window.as_dict(),
                            "result": result,
                        },
                    )
                    saved_windows += 1

                completed_units += 1
                await emit_progress(
                    phase="walk_forward",
                    fraction=completed_units / total_units,
                    symbol=symbol,
                    symbol_index=symbol_index,
                    symbol_total=symbol_total,
                    window_index=window_index,
                    window_total=len(windows),
                    window_status="completed",
                )

            execution_protocol = build_walk_forward_execution_protocol(
                settings,
                genome=genome,
            )
            execution_protocol["base_interval_minutes"] = (
                base_interval
            )

            report = await execute_walk_forward(
                settings=settings,
                symbol=symbol,
                lineage=str(
                    candidate.get("lineage")
                    or candidate_id
                ),
                genome=genome,
                evaluation_start=history_start,
                evaluation_end=history_end,
                train_days=(
                    settings.research_walk_forward_train_days
                ),
                test_days=(
                    settings.research_walk_forward_test_days
                ),
                purge_minutes=(
                    settings.research_walk_forward_purge_minutes
                ),
                embargo_days=(
                    settings.research_walk_forward_embargo_days
                ),
                benchmark_interval_minutes=(
                    benchmark_interval
                ),
                benchmark_sma_lookback=20,
                structure_cache_mode="off",
                execution_protocol=execution_protocol,
                backtest_mode=BacktestMode.RESEARCH,
                workers=effective_workers,
                initial_results=window_results,
                on_result=persist_parallel_result,
                research_exit_policy=research_exit_policy,
                research_entry_risk=research_entry_risk,
                window_anchor=settings.research_walk_forward_anchor,
            )
            window_results = [
                dict(item)
                for item in (
                    report.get("summary", {}).get(
                        "windows",
                        [],
                    )
                    or []
                )
                if isinstance(item, dict)
            ]
        else:
            for window_index, window in pending_windows:
                window_payload = window.as_dict()
                await emit_progress(
                    phase="walk_forward",
                    fraction=completed_units / total_units,
                    symbol=symbol,
                    symbol_index=symbol_index,
                    symbol_total=symbol_total,
                    window_index=window_index,
                    window_total=len(windows),
                    window_status="running",
                )

                candle_sets = await _load_candle_sets(
                    repository=backtest_repository,
                    exchange=exchange,
                    symbol=symbol,
                    timeframes=validation_timeframes,
                    start=window.test_start,
                    end=window.test_end,
                    settings=settings,
                    benchmark_interval=benchmark_interval,
                    history_candles=history_candles,
                )
                window_result = await asyncio.to_thread(
                    evaluate_walk_forward_window,
                    window=window,
                    candle_sets=candle_sets,
                    genome=genome,
                    symbol=symbol,
                    base_interval_minutes=base_interval,
                    initial_capital_usd=RESEARCH_WINDOW_CAPITAL_USD,
                    fee_bps=fee_bps,
                    slippage_bps=settings.paper_slippage_bps,
                    mode=BacktestMode.RESEARCH,
                    evaluation_interval_minutes=evaluation_interval,
                    history_candles=history_candles,
                    min_candles=(
                        settings.quant_min_candles
                    ),
                    benchmark_interval_minutes=(
                        benchmark_interval
                    ),
                    benchmark_sma_lookback=20,
                    research_exit_policy=research_exit_policy,
                    entry_risk_plan=entry_risk_plan,
                )
                window_results.append(window_result)
                if checkpoint_repository is not None:
                    await checkpoint_repository.save_validation_checkpoint(
                        candidate_id=candidate_id,
                        validation_fingerprint=checkpoint_fingerprint,
                        symbol=symbol,
                        checkpoint_kind="walk_forward",
                        window_index=window_index,
                        payload={
                            "checkpoint_version": CHECKPOINT_VERSION,
                            "window": window_payload,
                            "result": window_result,
                        },
                    )
                    saved_windows += 1

                completed_units += 1
                await emit_progress(
                    phase="walk_forward",
                    fraction=completed_units / total_units,
                    symbol=symbol,
                    symbol_index=symbol_index,
                    symbol_total=symbol_total,
                    window_index=window_index,
                    window_total=len(windows),
                    window_status="completed",
                )

        per_symbol[symbol] = {
            "status": (
                "completed"
                if window_results
                else "insufficient_walk_forward_history"
            ),
            "history_start": history_start.isoformat(),
            "history_end": history_end.isoformat(),
            "base_interval_minutes": base_interval,
            "historical_preflight": {
                **_compact_backtest(preflight),
                "backtest_id": str(backtest_id),
            },
            "walk_forward": (
                _compact_walk_forward(window_results)
                if window_results
                else {
                    "window_count": 0,
                    "windows": [],
                }
            ),
            "walk_forward_workers": effective_workers,
        }

        await emit_progress(
            phase="symbol_complete",
            fraction=completed_units / total_units,
            symbol=symbol,
            symbol_index=symbol_index,
            symbol_total=symbol_total,
            window_total=len(windows),
            window_status="completed",
        )

    for value in per_symbol.values():
        value["checkpoint_fingerprint"] = checkpoint_fingerprint
        value["checkpoint_symbols"] = list(symbols)
    carried_over = _carried_over_per_symbol(
        candidate=candidate,
        settings=settings,
        benchmark_interval=benchmark_interval,
        current_symbols=list(symbols),
    )
    per_symbol.update(carried_over)

    await emit_progress(
        phase="challenger_eligibility",
        fraction=1.0,
        symbol_total=symbol_total,
    )
    eligibility_version = settings.research_challenger_eligibility_version
    eligibility = challenger_eligibility(
        per_symbol=per_symbol,
        settings=settings,
        version=eligibility_version,
        symbol_mode=settings.research_challenger_symbol_mode,
    )
    status = (
        "validated"
        if eligibility["eligible"]
        else "rejected"
    )
    return status, {
        **base_summary,
        "per_symbol": per_symbol,
        "challenger_eligibility_version": eligibility_version,
        "challenger_eligibility": eligibility,
        **_challenger_rejection_details(eligibility),
        "checkpointing": {
            "enabled": checkpoint_repository is not None,
            "version": CHECKPOINT_VERSION,
            "fingerprint": checkpoint_fingerprint,
            "symbols": list(symbols),
            "carried_over_symbols": sorted(carried_over),
            "reused_preflights": reused_preflights,
            "reused_windows": reused_windows,
            "saved_preflights": saved_preflights,
            "saved_windows": saved_windows,
            "walk_forward_workers_requested": int(
                settings.research_walk_forward_workers
            ),
        },
        "final_status": status,
    }
