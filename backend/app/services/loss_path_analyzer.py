from __future__ import annotations

from collections import Counter
from datetime import datetime, timedelta, timezone
from decimal import Decimal, InvalidOperation
from typing import Any, Iterable


ANALYZER_VERSION = "loss-path-failure-analyzer-v1"
ANALYSIS_POLICY_VERSION = "cost-aware-path-descriptive-v1"
FEATURE_REGISTRY_VERSION = "trade-path-features-v1"
MULTIPLE_COMPARISONS_METHOD = "not_applicable_path_v1"

ZERO = Decimal("0")
ONE = Decimal("1")
ONE_HUNDRED = Decimal("100")
BPS = Decimal("10000")

PATH_METRICS = (
    "market_path_mfe_pct",
    "market_path_mae_pct",
    "cost_adjusted_mfe_pct",
    "giveback_pct",
    "giveback_ratio",
    "time_to_mfe_minutes",
    "time_above_breakeven_minutes",
    "post_mfe_drawdown_pct",
    "peak_to_exit_fill_pct",
)


def _d(value: Any) -> Decimal | None:
    if value is None or isinstance(value, bool):
        return None
    try:
        parsed = Decimal(str(value))
    except (InvalidOperation, TypeError, ValueError):
        return None
    return parsed if parsed.is_finite() else None


def _time(value: Any) -> datetime:
    if isinstance(value, datetime):
        parsed = value
    else:
        parsed = datetime.fromisoformat(
            str(value).replace("Z", "+00:00")
        )
    if parsed.tzinfo is None:
        parsed = parsed.replace(tzinfo=timezone.utc)
    return parsed.astimezone(timezone.utc)


def _candle_close_time(
    candle: dict[str, Any],
    interval_minutes: int = 1,
) -> datetime:
    return _time(candle["open_time"]) + timedelta(
        minutes=interval_minutes
    )


def _metric(value: Decimal | None) -> str | None:
    if value is None:
        return None
    return str(value.quantize(Decimal("0.00000001")))


def _minutes(value: timedelta) -> str:
    seconds = Decimal(str(value.total_seconds()))
    return _metric(seconds / Decimal("60")) or "0.00000000"


def estimate_break_even_mfe_pct(
    *,
    fee_bps: Decimal,
    slippage_bps: Decimal,
) -> Decimal:
    """Break-even market move measured from the recorded BUY fill price.

    The entry fill price already includes BUY slippage. The remaining hurdle is
    the entry fee plus SELL slippage and SELL fee, matching paper.py semantics.
    """

    fee = Decimal(str(fee_bps)) / BPS
    slippage = Decimal(str(slippage_bps)) / BPS
    if fee < ZERO or slippage < ZERO:
        raise ValueError("fee_bps and slippage_bps must be non-negative")
    if fee >= ONE or slippage >= ONE:
        raise ValueError("fee_bps and slippage_bps must be below 10000")

    exit_cash_factor = (ONE - slippage) * (ONE - fee)
    if exit_cash_factor <= ZERO:
        raise ValueError("Invalid paper friction configuration")

    required_market_ratio = (ONE + fee) / exit_cash_factor
    return (required_market_ratio - ONE) * ONE_HUNDRED


def _eligible_path(
    *,
    candles: Iterable[dict[str, Any]],
    opened_at: datetime,
    closed_at: datetime,
) -> list[dict[str, Any]]:
    rows = sorted(
        (dict(item) for item in candles),
        key=lambda item: _time(item["open_time"]),
    )
    return [
        row
        for row in rows
        if (
            _candle_close_time(row) > opened_at
            and _candle_close_time(row) <= closed_at
        )
    ]


def _primary_failure(
    *,
    exit_reason: str,
    cost_adjusted_mfe: Decimal,
) -> str:
    if exit_reason == "stop_loss_exit":
        return "STOP_LOSS_FAILURE"
    if cost_adjusted_mfe > ZERO:
        return "PROFIT_GIVEBACK_LOSS"
    return "NO_OPPORTUNITY_LOSS"


def analyze_loss_path(
    *,
    observation: dict[str, Any],
    candles: Iterable[dict[str, Any]],
    fee_bps: Decimal,
    slippage_bps: Decimal,
) -> dict[str, Any]:
    if str(observation.get("outcome") or "").lower() != "loss":
        raise ValueError("Loss/Path analyzer only accepts loss outcomes")

    opened_at = _time(observation["opened_at"])
    closed_at = _time(observation["closed_at"])
    entry_price = _d(observation.get("average_entry_price_usd"))
    exit_price = _d(observation.get("average_exit_price_usd"))
    final_return = _d(observation.get("net_return_pct"))
    if entry_price is None or entry_price <= ZERO:
        raise ValueError("Loss observation requires positive entry price")
    if exit_price is None or exit_price <= ZERO:
        raise ValueError("Loss observation requires positive exit price")
    if final_return is None:
        raise ValueError("Loss observation requires net_return_pct")

    break_even_mfe = estimate_break_even_mfe_pct(
        fee_bps=fee_bps,
        slippage_bps=slippage_bps,
    )
    break_even_price = (
        entry_price
        * (ONE + break_even_mfe / ONE_HUNDRED)
    )
    path = _eligible_path(
        candles=candles,
        opened_at=opened_at,
        closed_at=closed_at,
    )
    expected_candles = max(
        1,
        int((closed_at - opened_at).total_seconds() // 60),
    )
    coverage = (
        min(
            ONE,
            Decimal(len(path)) / Decimal(expected_candles),
        )
        if expected_candles > 0
        else ZERO
    )
    path_complete = len(path) >= expected_candles

    if not path or not path_complete:
        status = (
            "PATH_DATA_MISSING"
            if not path
            else "PATH_DATA_INCOMPLETE"
        )
        return {
            "trade_learning_outcome_id": str(observation.get("id") or ""),
            "closing_trade_id": str(
                observation.get("closing_trade_id") or ""
            ),
            "lineage": observation.get("lineage"),
            "symbol": observation.get("symbol"),
            "opened_at": opened_at.isoformat(),
            "closed_at": closed_at.isoformat(),
            "path_complete": False,
            "path_status": (
                "missing" if not path else "incomplete"
            ),
            "candle_samples": len(path),
            "expected_candle_samples": expected_candles,
            "path_coverage_ratio": _metric(coverage),
            "primary_failure": status,
            "tags": ["PATH_INCOMPLETE"],
            "exit_reason": observation.get("exit_reason"),
            "final_return_pct": _metric(final_return),
            "estimated_break_even_mfe_pct": _metric(break_even_mfe),
        }

    peak_row = max(
        path,
        key=lambda item: _d(item.get("high")) or ZERO,
    )
    peak_price = _d(peak_row.get("high")) or entry_price
    peak_at = _candle_close_time(peak_row)
    low_price = min(
        (_d(item.get("low")) or entry_price for item in path),
        default=entry_price,
    )
    market_mfe = max(
        ZERO,
        (peak_price / entry_price - ONE) * ONE_HUNDRED,
    )
    market_mae = max(
        ZERO,
        (ONE - low_price / entry_price) * ONE_HUNDRED,
    )
    cost_adjusted_mfe = market_mfe - break_even_mfe
    giveback = cost_adjusted_mfe - final_return
    giveback_ratio = (
        giveback / cost_adjusted_mfe
        if cost_adjusted_mfe > ZERO
        else None
    )

    after_peak = [
        item
        for item in path
        if _candle_close_time(item) > peak_at
    ]
    post_peak_low = min(
        (_d(item.get("low")) or peak_price for item in after_peak),
        default=peak_price,
    )
    post_mfe_drawdown = max(
        ZERO,
        (ONE - post_peak_low / peak_price) * ONE_HUNDRED,
    )
    peak_to_exit_fill = (
        (exit_price / peak_price - ONE) * ONE_HUNDRED
    )

    first_break_even_at: datetime | None = None
    above_break_even_closes = 0
    for item in path:
        close_time = _candle_close_time(item)
        high = _d(item.get("high")) or ZERO
        close = _d(item.get("close")) or ZERO
        if (
            first_break_even_at is None
            and high >= break_even_price
        ):
            first_break_even_at = close_time
        if close >= break_even_price:
            above_break_even_closes += 1

    exit_reason = str(observation.get("exit_reason") or "unknown")
    primary = _primary_failure(
        exit_reason=exit_reason,
        cost_adjusted_mfe=cost_adjusted_mfe,
    )
    tags: list[str] = []
    if exit_reason == "approved_exit":
        tags.append("SIGNAL_REVERSAL_EXIT")
        if primary == "PROFIT_GIVEBACK_LOSS":
            tags.append("LATE_SIGNAL_EXIT")
    elif exit_reason == "maximum_holding_time_exit":
        tags.append("MAX_HOLD_EXIT")
    elif exit_reason == "stop_loss_exit":
        tags.append("STOP_LOSS_EXIT")
    elif exit_reason == "take_profit_exit":
        tags.append("TAKE_PROFIT_EXIT")

    if market_mfe > ZERO and cost_adjusted_mfe <= ZERO:
        tags.append("HIGH_FRICTION")
    if cost_adjusted_mfe > ZERO:
        tags.append("ECONOMIC_PEAK_PROFIT")
    if market_mae > market_mfe:
        tags.append("ADVERSE_DOMINATED_PATH")

    stored_mfe = _d(observation.get("mfe_pct"))
    stored_mae = _d(observation.get("mae_pct"))

    return {
        "trade_learning_outcome_id": str(observation.get("id") or ""),
        "closing_trade_id": str(
            observation.get("closing_trade_id") or ""
        ),
        "lineage": observation.get("lineage"),
        "symbol": observation.get("symbol"),
        "opened_at": opened_at.isoformat(),
        "closed_at": closed_at.isoformat(),
        "path_complete": True,
        "path_status": "complete",
        "candle_samples": len(path),
        "expected_candle_samples": expected_candles,
        "path_coverage_ratio": _metric(coverage),
        "primary_failure": primary,
        "tags": tags,
        "exit_reason": exit_reason,
        "exit_action": observation.get("exit_action"),
        "exit_strategy_score": _metric(
            _d(observation.get("exit_strategy_score"))
        ),
        "exit_confidence": _metric(
            _d(observation.get("exit_confidence"))
        ),
        "final_return_pct": _metric(final_return),
        "stored_mfe_pct": _metric(stored_mfe),
        "stored_mae_pct": _metric(stored_mae),
        "market_path_mfe_pct": _metric(market_mfe),
        "market_path_mae_pct": _metric(market_mae),
        "estimated_break_even_mfe_pct": _metric(break_even_mfe),
        "cost_adjusted_mfe_pct": _metric(cost_adjusted_mfe),
        "giveback_pct": _metric(giveback),
        "giveback_ratio": _metric(giveback_ratio),
        "mfe_at": peak_at.isoformat(),
        "time_to_mfe_minutes": _minutes(peak_at - opened_at),
        "time_from_mfe_to_exit_minutes": _minutes(
            closed_at - peak_at
        ),
        "post_mfe_drawdown_pct": _metric(post_mfe_drawdown),
        "peak_to_exit_fill_pct": _metric(peak_to_exit_fill),
        "break_even_first_touched_at": (
            first_break_even_at.isoformat()
            if first_break_even_at is not None
            else None
        ),
        "time_above_breakeven_minutes": (
            above_break_even_closes
        ),
    }


def _mean_metric(
    rows: list[dict[str, Any]],
    key: str,
) -> str | None:
    values = [
        value
        for row in rows
        if (value := _d(row.get(key))) is not None
    ]
    if not values:
        return None
    return _metric(
        sum(values, ZERO) / Decimal(len(values))
    )


def _strategy_version(
    rows: list[dict[str, Any]],
    lineage: str | None,
) -> str:
    if lineage:
        return lineage
    versions: set[str] = set()
    for row in rows:
        genome = row.get("entry_genome") or {}
        if not isinstance(genome, dict):
            continue
        value = (
            genome.get("version")
            or genome.get("strategy_type")
            or genome.get("lineage")
        )
        if value:
            versions.add(str(value))
    if len(versions) == 1:
        return next(iter(versions))
    if versions:
        return "mixed:" + ",".join(sorted(versions))
    return "unknown"


def analyze_loss_paths(
    observations: Iterable[dict[str, Any]],
    *,
    path_candles_by_trade_id: dict[str, list[dict[str, Any]]],
    fee_bps: Decimal,
    slippage_bps: Decimal,
    lineage: str | None = None,
    symbol: str | None = None,
) -> dict[str, Any]:
    all_rows = [dict(item) for item in observations]
    losses = [
        row
        for row in all_rows
        if str(row.get("outcome") or "").lower() == "loss"
    ]

    trade_results: list[dict[str, Any]] = []
    for row in losses:
        trade_id = str(row.get("id") or "")
        trade_results.append(
            analyze_loss_path(
                observation=row,
                candles=path_candles_by_trade_id.get(trade_id, []),
                fee_bps=fee_bps,
                slippage_bps=slippage_bps,
            )
        )

    complete = [
        row for row in trade_results if row.get("path_complete")
    ]
    primary_counts = Counter(
        str(row.get("primary_failure"))
        for row in trade_results
    )
    tag_counts = Counter(
        tag
        for row in trade_results
        for tag in row.get("tags") or []
    )

    hypothesis_families: list[dict[str, Any]] = []
    if primary_counts.get("PROFIT_GIVEBACK_LOSS", 0):
        for family in (
            "cost_aware_breakeven",
            "profit_lock",
            "trailing_stop",
            "earlier_signal_exit",
            "take_profit_sensitivity",
        ):
            hypothesis_families.append(
                {
                    "family": family,
                    "authority_level": "none",
                    "parameter_values_selected": False,
                    "next_stage": "fixed_entry_counterfactual_replay",
                }
            )
    if primary_counts.get("NO_OPPORTUNITY_LOSS", 0):
        hypothesis_families.append(
            {
                "family": "entry_quality_filter",
                "authority_level": "none",
                "parameter_values_selected": False,
                "next_stage": "separate_entry_hypothesis_analysis",
            }
        )
    if primary_counts.get("STOP_LOSS_FAILURE", 0):
        hypothesis_families.append(
            {
                "family": "stop_loss_sensitivity",
                "authority_level": "none",
                "parameter_values_selected": False,
                "next_stage": "fixed_entry_counterfactual_replay",
            }
        )

    times = [
        row.get("closed_at") or row.get("opened_at")
        for row in losses
        if row.get("closed_at") or row.get("opened_at")
    ]
    observation_start = min(times, key=str) if times else None
    observation_end = max(times, key=str) if times else None

    break_even = estimate_break_even_mfe_pct(
        fee_bps=fee_bps,
        slippage_bps=slippage_bps,
    )
    evidence_quality = (
        "weak"
        if losses and complete
        else "insufficient"
    )

    return {
        "analyzer_version": ANALYZER_VERSION,
        "analysis_policy_version": ANALYSIS_POLICY_VERSION,
        "feature_registry_version": FEATURE_REGISTRY_VERSION,
        "strategy_version": _strategy_version(losses, lineage),
        "data_source": "paper",
        "lineage": lineage,
        "symbol": symbol,
        "observation_start": (
            _time(observation_start).isoformat()
            if observation_start is not None
            else None
        ),
        "observation_end": (
            _time(observation_end).isoformat()
            if observation_end is not None
            else None
        ),
        "sample_size": len(losses),
        "winner_count": 0,
        "loser_count": len(losses),
        "flat_count": 0,
        "path_complete_count": len(complete),
        "path_incomplete_count": sum(
            1
            for row in trade_results
            if row.get("path_status") == "incomplete"
        ),
        "path_missing_count": sum(
            1
            for row in trade_results
            if row.get("path_status") == "missing"
        ),
        "features_tested": len(PATH_METRICS),
        "comparisons_performed": 0,
        "multiple_comparisons_method": MULTIPLE_COMPARISONS_METHOD,
        "evidence_quality": evidence_quality,
        "fee_bps": str(Decimal(str(fee_bps))),
        "slippage_bps": str(Decimal(str(slippage_bps))),
        "estimated_break_even_mfe_pct": _metric(break_even),
        "primary_failure_counts": dict(sorted(primary_counts.items())),
        "diagnostic_tag_counts": dict(sorted(tag_counts.items())),
        "mean_metrics": {
            key: _mean_metric(complete, key)
            for key in PATH_METRICS
        },
        "hypothesis_families": hypothesis_families,
        "trade_paths": trade_results,
        "authority": {
            "execution_authority": False,
            "paper_mutation_allowed": False,
            "candidate_creation_allowed": False,
            "automatic_experiment_start_allowed": False,
        },
        "next_stage": (
            "fixed_entry_counterfactual_replay"
            if primary_counts.get("PROFIT_GIVEBACK_LOSS", 0)
            else "none"
        ),
        "warnings": [
            "Loss/Path Failure Analyzer v1 is descriptive only.",
            "weak means sufficient for hypothesis discovery only, not strategy mutation.",
            "1m OHLC cannot determine intrabar high/low ordering inside a candle.",
            "No candidate, experiment, challenger, promotion, or PAPER mutation is started automatically.",
        ],
        "feature_findings": [],
    }
