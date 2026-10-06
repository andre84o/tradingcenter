from __future__ import annotations

from decimal import Decimal, InvalidOperation
import re
from typing import Any

from app.services.knowledge_bank import (
    INSUFFICIENT,
    OBSERVED,
    canonical_fingerprint,
)


PROJECTOR_NAME = "historical-validation"
PROJECTOR_VERSION = "v1"
SOURCE_KIND = "research_experiment"

_VALID_EVIDENCE_QUALITY = {
    "insufficient",
    "weak",
    "medium",
    "strong",
    "unknown",
}
_SAFE_TOKEN = re.compile(r"[^a-z0-9._:-]+")


def _decimal(value: Any) -> Decimal | None:
    if value is None or isinstance(value, bool):
        return None
    try:
        parsed = Decimal(str(value))
    except (InvalidOperation, TypeError, ValueError):
        return None
    return parsed if parsed.is_finite() else None


def _mean(values: list[Decimal]) -> Decimal | None:
    if not values:
        return None
    return sum(values, Decimal("0")) / Decimal(len(values))


def _token(value: Any, *, fallback: str) -> str:
    normalized = _SAFE_TOKEN.sub(
        "_",
        str(value or "").strip().lower(),
    ).strip("_")
    return normalized or fallback


def _timeframe_scope(
    experiment: dict[str, Any],
) -> list[str]:
    config = experiment.get("config_snapshot")
    config = dict(config) if isinstance(config, dict) else {}
    minutes: set[int] = set()

    genome = config.get("genome")
    if isinstance(genome, dict) and genome:
        try:
            from app.services.strategy_registry import (
                required_timeframes_for_genome,
            )

            minutes.update(
                int(value)
                for value in required_timeframes_for_genome(genome)
                if int(value) > 0
            )
        except (KeyError, TypeError, ValueError):
            pass

    protocol = config.get("execution_protocol")
    if isinstance(protocol, dict):
        value = protocol.get("evaluation_interval_minutes")
        try:
            parsed = int(value)
        except (TypeError, ValueError):
            parsed = 0
        if parsed > 0:
            minutes.add(parsed)

    return [
        f"{value}m"
        for value in sorted(minutes)
    ]


def _regime_labels(
    *,
    trend_regime: Any,
    volatility_regime: Any,
) -> tuple[str, str, list[str]]:
    trend = str(trend_regime or "unknown").strip().lower() or "unknown"
    volatility = (
        str(volatility_regime or "unknown").strip().lower()
        or "unknown"
    )
    scope: list[str] = []
    if trend != "unknown":
        scope.append(f"trend:{trend}")
    if volatility != "unknown":
        scope.append(f"volatility:{volatility}")
    return trend, volatility, scope


def _effect_direction(
    rows: list[dict[str, Any]],
) -> str:
    returns = [
        value
        for row in rows
        if (
            value := _decimal(row.get("strategy_return_pct"))
        )
        is not None
    ]
    if not returns:
        return "unknown"

    positive = sum(1 for value in returns if value > 0)
    negative = sum(1 for value in returns if value < 0)
    if positive and negative:
        return "mixed"
    if positive:
        return "positive"
    if negative:
        return "negative"
    return "neutral"


def _evidence_quality(
    *,
    experiment: dict[str, Any],
    rows: list[dict[str, Any]],
) -> str:
    if not rows:
        return "insufficient"
    summary = experiment.get("summary")
    if isinstance(summary, dict):
        explicit = str(
            summary.get("evidence_quality") or ""
        ).strip().lower()
        if explicit in _VALID_EVIDENCE_QUALITY:
            return explicit
    return "unknown"


def _performance_metrics(
    rows: list[dict[str, Any]],
) -> dict[str, Any]:
    returns = [
        value
        for row in rows
        if (
            value := _decimal(row.get("strategy_return_pct"))
        )
        is not None
    ]
    drawdowns = [
        value
        for row in rows
        if (
            value := _decimal(row.get("max_drawdown_pct"))
        )
        is not None
    ]
    buy_hold_deltas = [
        value
        for row in rows
        if (
            value := _decimal(
                row.get("strategy_minus_buy_hold_pct")
            )
        )
        is not None
    ]
    sma_deltas = [
        value
        for row in rows
        if (
            value := _decimal(
                row.get("strategy_minus_sma_pct")
            )
        )
        is not None
    ]

    trade_count = sum(
        int(row.get("trade_count") or 0)
        for row in rows
    )
    wins = sum(
        int(row.get("wins") or 0)
        for row in rows
    )
    losses = sum(
        int(row.get("losses") or 0)
        for row in rows
    )
    completed = wins + losses
    positive_windows = sum(
        1 for value in returns if value > 0
    )
    negative_windows = sum(
        1 for value in returns if value < 0
    )
    flat_windows = sum(
        1 for value in returns if value == 0
    )

    compound_return_pct: Decimal | None = None
    if returns:
        factor = Decimal("1")
        for value in returns:
            factor *= Decimal("1") + value / Decimal("100")
        compound_return_pct = (
            factor - Decimal("1")
        ) * Decimal("100")

    return {
        "window_count": len(rows),
        "windows_with_return": len(returns),
        "trade_count": trade_count,
        "wins": wins,
        "losses": losses,
        "win_rate_pct": (
            Decimal(wins)
            / Decimal(completed)
            * Decimal("100")
            if completed > 0
            else None
        ),
        "compound_strategy_return_pct": compound_return_pct,
        "mean_strategy_return_pct": _mean(returns),
        "best_window_return_pct": (
            max(returns)
            if returns
            else None
        ),
        "worst_window_return_pct": (
            min(returns)
            if returns
            else None
        ),
        "positive_windows": positive_windows,
        "negative_windows": negative_windows,
        "flat_windows": flat_windows,
        "positive_window_rate_pct": (
            Decimal(positive_windows)
            / Decimal(len(returns))
            * Decimal("100")
            if returns
            else None
        ),
        "worst_max_drawdown_pct": (
            max(drawdowns)
            if drawdowns
            else None
        ),
        "mean_strategy_minus_buy_hold_pct": (
            _mean(buy_hold_deltas)
        ),
        "mean_strategy_minus_sma_pct": _mean(sma_deltas),
        "beats_buy_hold_windows": sum(
            1 for value in buy_hold_deltas if value > 0
        ),
        "beats_sma_windows": sum(
            1 for value in sma_deltas if value > 0
        ),
    }


def _stable_experiment_snapshot(
    experiment: dict[str, Any],
) -> dict[str, Any]:
    return {
        key: experiment.get(key)
        for key in (
            "id",
            "candidate_id",
            "name",
            "experiment_type",
            "status",
            "symbol",
            "lineage",
            "strategy_type",
            "mode",
            "evaluation_start",
            "evaluation_end",
            "train_days",
            "test_days",
            "purge_minutes",
            "embargo_days",
            "benchmark_interval_minutes",
            "benchmark_sma_lookback",
            "structure_cache_mode",
            "strategy_version",
            "config_snapshot",
            "summary",
            "error_metadata",
            "started_at",
            "completed_at",
        )
    }


def _stable_window_snapshot(
    window: dict[str, Any],
) -> dict[str, Any]:
    return {
        key: window.get(key)
        for key in (
            "window_index",
            "train_start",
            "train_end",
            "test_start",
            "test_end",
            "embargo_end",
            "strategy_return_pct",
            "max_drawdown_pct",
            "trade_count",
            "wins",
            "losses",
            "win_rate_pct",
            "profit_factor",
            "buy_hold_return_pct",
            "buy_hold_max_drawdown_pct",
            "sma_return_pct",
            "sma_max_drawdown_pct",
            "strategy_minus_buy_hold_pct",
            "strategy_minus_sma_pct",
            "trend_regime",
            "volatility_regime",
            "realized_bar_volatility_pct",
            "historical_structure_cache",
            "regime_metadata",
            "result",
        )
    }


def historical_validation_source_fingerprint(
    *,
    experiment: dict[str, Any],
    windows: list[dict[str, Any]],
) -> str:
    payload = {
        "experiment": _stable_experiment_snapshot(experiment),
        "windows": sorted(
            [
                _stable_window_snapshot(dict(row))
                for row in windows
            ],
            key=lambda row: int(
                row.get("window_index") or 0
            ),
        ),
    }
    return canonical_fingerprint(payload)


def projection_run_key(
    *,
    source_id: str,
    source_fingerprint: str,
) -> str:
    return canonical_fingerprint(
        {
            "projector_name": PROJECTOR_NAME,
            "projector_version": PROJECTOR_VERSION,
            "source_kind": SOURCE_KIND,
            "source_id": source_id,
            "source_fingerprint": source_fingerprint,
        }
    )


def _period(
    *,
    experiment: dict[str, Any],
    rows: list[dict[str, Any]],
) -> tuple[Any, Any]:
    starts = [
        row.get("test_start")
        for row in rows
        if row.get("test_start") is not None
    ]
    ends = [
        row.get("test_end")
        for row in rows
        if row.get("test_end") is not None
    ]
    return (
        min(starts, key=str)
        if starts
        else experiment.get("evaluation_start"),
        max(ends, key=str)
        if ends
        else experiment.get("evaluation_end"),
    )


def _base_item(
    *,
    experiment: dict[str, Any],
    source_id: str,
    source_fingerprint: str,
    subject: dict[str, Any],
    subject_key: str,
    claim: dict[str, Any],
    scope: dict[str, Any],
    rows: list[dict[str, Any]],
    knowledge_type: str,
) -> dict[str, Any]:
    evidence_period_start, evidence_period_end = _period(
        experiment=experiment,
        rows=rows,
    )
    summary = experiment.get("summary")
    summary = dict(summary) if isinstance(summary, dict) else {}
    metrics = _performance_metrics(rows)
    claim_fingerprint = canonical_fingerprint(
        {
            "subject": subject,
            "claim": claim,
            "scope": scope,
        }
    )
    config = experiment.get("config_snapshot")
    config = dict(config) if isinstance(config, dict) else {}

    return {
        "knowledge_type": knowledge_type,
        "subject_key": subject_key,
        "subject": subject,
        "claim": claim,
        "scope": scope,
        "symbol_scope": scope["symbols"],
        "timeframe_scope": scope["timeframes"],
        "regime_scope": scope["regimes"],
        "lineage": experiment.get("lineage"),
        "strategy_version": experiment.get("strategy_version"),
        "strategy_version_id": None,
        "evidence_state": (
            OBSERVED
            if rows
            else INSUFFICIENT
        ),
        "evidence_type": "historical_validation",
        "effect_direction": _effect_direction(rows),
        "evidence_quality": _evidence_quality(
            experiment=experiment,
            rows=rows,
        ),
        "sample_size": metrics["trade_count"],
        "metrics": {
            **metrics,
            "reported_strategy_summary": summary.get(
                "strategy"
            ),
            "reported_paired_deltas": summary.get(
                "paired_deltas"
            ),
        },
        "evidence_period_start": evidence_period_start,
        "evidence_period_end": evidence_period_end,
        "source_kind": SOURCE_KIND,
        "source_id": source_id,
        "source_fingerprint": source_fingerprint,
        "claim_fingerprint": claim_fingerprint,
        "projector_name": PROJECTOR_NAME,
        "projector_version": PROJECTOR_VERSION,
        "provenance": {
            "research_experiment_id": source_id,
            "candidate_id": (
                str(experiment.get("candidate_id"))
                if experiment.get("candidate_id") is not None
                else None
            ),
            "experiment_type": experiment.get(
                "experiment_type"
            ),
            "mode": experiment.get("mode"),
            "experiment_fingerprint": config.get(
                "experiment_fingerprint"
            ),
            "config_snapshot_fingerprint": (
                canonical_fingerprint(config)
            ),
            "window_indexes": [
                int(row.get("window_index") or 0)
                for row in rows
            ],
            "methodology": summary.get("methodology"),
            "regime_labels_used_for_trading": False,
        },
    }


def build_historical_validation_items(
    *,
    experiment: dict[str, Any],
    windows: list[dict[str, Any]],
) -> tuple[str, str, list[dict[str, Any]]]:
    source_id = str(experiment.get("id") or "").strip()
    if not source_id:
        raise ValueError("research experiment id is required")
    status = str(
        experiment.get("status") or ""
    ).strip().lower()
    if status != "completed":
        raise ValueError(
            "historical validation knowledge requires "
            "a completed research experiment"
        )

    ordered_windows = sorted(
        [dict(row) for row in windows],
        key=lambda row: int(
            row.get("window_index") or 0
        ),
    )
    source_fingerprint = (
        historical_validation_source_fingerprint(
            experiment=experiment,
            windows=ordered_windows,
        )
    )
    run_key = projection_run_key(
        source_id=source_id,
        source_fingerprint=source_fingerprint,
    )

    lineage = str(
        experiment.get("lineage") or "unknown"
    ).strip()
    strategy_type = str(
        experiment.get("strategy_type") or "unknown"
    ).strip()
    subject = {
        "kind": "strategy",
        "lineage": lineage,
        "strategy_type": strategy_type,
        "experiment_type": experiment.get(
            "experiment_type"
        ),
    }
    subject_key = (
        "strategy:"
        f"{_token(lineage, fallback='unknown')}:"
        f"{_token(strategy_type, fallback='unknown')}"
    )
    timeframes = _timeframe_scope(experiment)
    aggregate_scope = {
        "symbols": [
            str(experiment.get("symbol")).strip()
        ]
        if str(experiment.get("symbol") or "").strip()
        else [],
        "timeframes": timeframes,
        "regimes": [],
        "lineage": experiment.get("lineage"),
        "strategy_version": experiment.get(
            "strategy_version"
        ),
    }
    aggregate_claim = {
        "predicate": "historical_validation_performance",
        "scope_kind": "aggregate",
        "experiment_type": experiment.get(
            "experiment_type"
        ),
        "status": "completed",
    }

    items = [
        _base_item(
            experiment=experiment,
            source_id=source_id,
            source_fingerprint=source_fingerprint,
            subject=subject,
            subject_key=subject_key,
            claim=aggregate_claim,
            scope=aggregate_scope,
            rows=ordered_windows,
            knowledge_type=(
                "STRATEGY_HISTORICAL_VALIDATION"
            ),
        )
    ]

    groups: dict[
        tuple[str, str],
        list[dict[str, Any]],
    ] = {}
    for row in ordered_windows:
        trend, volatility, regime_scope = _regime_labels(
            trend_regime=row.get("trend_regime"),
            volatility_regime=row.get(
                "volatility_regime"
            ),
        )
        if not regime_scope:
            continue
        groups.setdefault(
            (trend, volatility),
            [],
        ).append(row)

    for (trend, volatility), rows in sorted(
        groups.items()
    ):
        _, _, regime_scope = _regime_labels(
            trend_regime=trend,
            volatility_regime=volatility,
        )
        scope = {
            **aggregate_scope,
            "regimes": regime_scope,
        }
        claim = {
            "predicate": "historical_regime_performance",
            "scope_kind": "regime",
            "trend_regime": trend,
            "volatility_regime": volatility,
            "experiment_type": experiment.get(
                "experiment_type"
            ),
            "status": "completed",
        }
        items.append(
            _base_item(
                experiment=experiment,
                source_id=source_id,
                source_fingerprint=source_fingerprint,
                subject=subject,
                subject_key=subject_key,
                claim=claim,
                scope=scope,
                rows=rows,
                knowledge_type=(
                    "STRATEGY_REGIME_HISTORICAL_VALIDATION"
                ),
            )
        )

    return source_fingerprint, run_key, items
