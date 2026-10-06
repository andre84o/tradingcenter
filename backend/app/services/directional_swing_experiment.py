from __future__ import annotations

from datetime import datetime
from decimal import Decimal
from typing import Any

from app.services.post_trade_experiment_policy import (
    fingerprint_payload,
)


DIRECTIONAL_SWING_EXPERIMENT_SCHEMA_VERSION = (
    "directional-swing-experiment-v1"
)
IDENTITY_USD_QUANTUM = Decimal("0.00000001")


def _identity_usd(value: Decimal) -> str:
    parsed = Decimal(str(value))
    if not parsed.is_finite():
        raise ValueError("initial_capital_usd must be finite")
    return format(
        parsed.quantize(IDENTITY_USD_QUANTUM),
        "f",
    )


def build_directional_swing_experiment_plan(
    *,
    exchange: str,
    symbol: str,
    lineage: str,
    profile: dict[str, Any],
    initial_capital_usd: Decimal,
    fee_bps: Decimal,
    slippage_bps: Decimal,
    evaluation_start: datetime,
    entry_window_end: datetime,
    exit_tail_end: datetime,
    base_interval_minutes: int,
    evaluation_interval_minutes: int,
    history_candles: int,
    warmup_required: int,
    timeframes: tuple[int, ...],
) -> dict[str, Any]:
    if evaluation_start >= entry_window_end:
        raise ValueError(
            "entry_window_end must be after evaluation_start"
        )
    if exit_tail_end < entry_window_end:
        raise ValueError(
            "exit_tail_end must be at or after entry_window_end"
        )
    policy_version = str(
        profile.get("policy_version") or ""
    ).strip()
    if not policy_version:
        raise ValueError("policy_version is required")

    identity = {
        "schema_version": (
            DIRECTIONAL_SWING_EXPERIMENT_SCHEMA_VERSION
        ),
        "research_kind": "directional_swing",
        "policy_version": policy_version,
        "exchange": exchange,
        "symbol": symbol,
        "lineage": lineage,
        "evaluation_start": evaluation_start.isoformat(),
        "entry_window_end": entry_window_end.isoformat(),
        "exit_tail_end": exit_tail_end.isoformat(),
        "initial_capital_usd": _identity_usd(
            initial_capital_usd
        ),
        "fee_bps": str(fee_bps),
        "slippage_bps": str(slippage_bps),
        "profile": profile,
        "execution_protocol": {
            "base_interval_minutes": base_interval_minutes,
            "evaluation_interval_minutes": (
                evaluation_interval_minutes
            ),
            "history_candles": history_candles,
            "warmup_required": warmup_required,
            "timeframes": list(timeframes),
            "synthetic_short": True,
            "short_funding_model": (
                "excluded_research_only"
            ),
            "paper_authority": False,
            "live_authority": False,
        },
    }
    fingerprint = fingerprint_payload(identity)
    config_snapshot = {
        "experiment_identity": identity,
        "experiment_fingerprint": fingerprint,
    }

    month_label = evaluation_start.strftime("%Y-%m")
    return {
        "name": (
            f"directional swing {policy_version} "
            f"{lineage} {symbol} {month_label}"
        ),
        "experiment_type": "strategy_experiment",
        "symbol": symbol,
        "lineage": lineage,
        "strategy_type": "directional_swing",
        "mode": "research",
        "evaluation_start": evaluation_start,
        "evaluation_end": exit_tail_end,
        "train_days": None,
        "test_days": None,
        "purge_minutes": None,
        "embargo_days": None,
        "benchmark_interval_minutes": None,
        "benchmark_sma_lookback": None,
        "structure_cache_mode": None,
        "strategy_version": policy_version,
        "config_snapshot": config_snapshot,
        "experiment_fingerprint": fingerprint,
    }


def directional_swing_summary(
    result: dict[str, Any],
) -> dict[str, Any]:
    return {
        "research_kind": "directional_swing",
        "policy_version": result.get("policy_version"),
        "symbol": result.get("symbol"),
        "month": result.get("month"),
        "return_pct": result.get("return_pct"),
        "max_drawdown_pct": result.get(
            "max_drawdown_pct"
        ),
        "trade_count": int(
            result.get("trade_count") or 0
        ),
        "wins": int(result.get("wins") or 0),
        "losses": int(result.get("losses") or 0),
        "flats": int(result.get("flats") or 0),
        "win_rate_pct": result.get("win_rate_pct"),
        "mean_holding_minutes": result.get(
            "mean_holding_minutes"
        ),
        "mean_allocation_pct": result.get(
            "mean_allocation_pct"
        ),
        "direction_entries": result.get(
            "direction_entries"
        )
        or {},
        "exit_reason_counts": result.get(
            "exit_reason_counts"
        )
        or {},
        "setup_rejection_counts": result.get(
            "setup_rejection_counts"
        )
        or {},
        "setup_rejection_detail_counts": result.get(
            "setup_rejection_detail_counts"
        )
        or {},
        "total_entry_fees_usd": result.get(
            "total_entry_fees_usd"
        ),
        "total_exit_fees_usd": result.get(
            "total_exit_fees_usd"
        ),
        "total_slippage_cost_usd": result.get(
            "total_slippage_cost_usd"
        ),
        "synthetic_short": bool(
            result.get("synthetic_short")
        ),
        "execution_authority": False,
        "paper_mutation_allowed": False,
        "live_authority": False,
    }
