from __future__ import annotations

from collections import Counter
from datetime import datetime, timedelta, timezone
from decimal import Decimal, InvalidOperation
from typing import Any, Iterable

from app.services.market_regime import (
    classify_point_in_time_regime,
)


ANALYZER_VERSION = "entry-failure-analyzer-v1.1"
ANALYSIS_POLICY_VERSION = "point-in-time-family-testability-v2"
FEATURE_REGISTRY_VERSION = "entry-context-features-v1.1"
MULTIPLE_COMPARISONS_METHOD = "not_applicable_diagnostic_v1"

ZERO = Decimal("0")
ONE = Decimal("1")
ONE_HUNDRED = Decimal("100")
PRE_ENTRY_RUNUP_MINUTES = 60
RUNUP_MAX_CANDLE_GAP_MINUTES = 2

ENTRY_FEATURE_NAMES = (
    "entry_strategy_score",
    "entry_confidence",
    "entry_threshold",
    "entry_threshold_margin",
    "pre_entry_runup_60m_pct",
    "time_since_last_signal_change_minutes",
    "consecutive_same_signal_count",
    "strategy_score_change_from_previous",
    "positive_weighted_timeframe_count",
    "nonpositive_weighted_timeframe_count",
    "primary_regime",
    "volatility_state",
    "1m.score",
    "1m.momentum_10_pct",
    "1m.macd_histogram_pct",
    "1m.vwap_distance_pct",
    "1m.atr_pct",
    "5m.score",
    "5m.momentum_10_pct",
    "5m.macd_histogram_pct",
    "5m.vwap_distance_pct",
    "5m.atr_pct",
    "15m.score",
    "15m.momentum_10_pct",
    "15m.macd_histogram_pct",
    "15m.vwap_distance_pct",
    "15m.atr_pct",
    "15m.nearest_support_strength",
    "15m.nearest_support_distance_pct",
    "15m.nearest_resistance_strength",
    "15m.nearest_resistance_distance_pct",
    "60m.score",
    "60m.momentum_10_pct",
    "60m.macd_histogram_pct",
    "60m.vwap_distance_pct",
    "60m.atr_pct",
    "60m.nearest_support_strength",
    "60m.nearest_support_distance_pct",
    "60m.nearest_resistance_strength",
    "60m.nearest_resistance_distance_pct",
)

PRIMARY_PRIORITY = (
    "ADVERSE_REGIME",
    "POOR_RESISTANCE_ROOM",
    "MOMENTUM_EXHAUSTION",
    "WEAK_MULTI_TIMEFRAME_CONFIRMATION",
    "LATE_ENTRY",
    "HIGH_VOLATILITY_ENTRY",
    "WEAK_SUPPORT_CONTEXT",
)

FAILURE_FAMILIES = (
    "POOR_RESISTANCE_ROOM",
    "MOMENTUM_EXHAUSTION",
    "ADVERSE_REGIME",
    "HIGH_VOLATILITY_ENTRY",
    "WEAK_SUPPORT_CONTEXT",
    "WEAK_MULTI_TIMEFRAME_CONFIRMATION",
    "LATE_ENTRY",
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


def _metric(value: Decimal | None) -> str | None:
    if value is None:
        return None
    return str(value.quantize(Decimal("0.00000001")))


def _minutes(delta: timedelta) -> str:
    return _metric(
        Decimal(str(delta.total_seconds())) / Decimal("60")
    ) or "0.00000000"


def _snapshot(
    quant_context: dict[str, Any],
    symbol: str,
    interval: int,
) -> dict[str, Any]:
    symbol_context = quant_context.get(symbol)
    if not isinstance(symbol_context, dict):
        return {}
    value = (
        symbol_context.get(str(interval))
        or symbol_context.get(interval)
        or {}
    )
    return value if isinstance(value, dict) else {}


def _ratio_pct(
    numerator: Decimal | None,
    denominator: Decimal | None,
    *,
    subtract_one: bool = False,
) -> Decimal | None:
    if (
        numerator is None
        or denominator is None
        or denominator <= ZERO
    ):
        return None
    ratio = numerator / denominator
    if subtract_one:
        ratio -= ONE
    return ratio * ONE_HUNDRED


def _timeframe_features(
    snapshot: dict[str, Any],
) -> dict[str, Any]:
    close = _d(snapshot.get("close_price"))
    macd_hist = _d(snapshot.get("macd_histogram"))
    vwap = _d(snapshot.get("vwap_20"))
    atr = _d(snapshot.get("atr_14"))
    return {
        "source_candle_open_time": (
            str(snapshot.get("source_candle_open_time"))
            if snapshot.get("source_candle_open_time") is not None
            else None
        ),
        "close_price": _metric(close),
        "score": _metric(_d(snapshot.get("score"))),
        "bias": snapshot.get("bias"),
        "rsi_14": _metric(_d(snapshot.get("rsi_14"))),
        "momentum_10_pct": _metric(
            _d(snapshot.get("momentum_10_pct"))
        ),
        "macd_histogram": _metric(macd_hist),
        "macd_histogram_pct": _metric(
            _ratio_pct(macd_hist, close)
        ),
        "vwap_20": _metric(vwap),
        "vwap_distance_pct": _metric(
            _ratio_pct(close, vwap, subtract_one=True)
        ),
        "atr_14": _metric(atr),
        "atr_pct": _metric(_ratio_pct(atr, close)),
        "volatility_20_pct": _metric(
            _d(snapshot.get("volatility_20_pct"))
        ),
        "nearest_support_strength": _metric(
            _d(snapshot.get("nearest_support_strength"))
        ),
        "nearest_support_distance_pct": _metric(
            _d(snapshot.get("nearest_support_distance_pct"))
        ),
        "nearest_resistance_strength": _metric(
            _d(snapshot.get("nearest_resistance_strength"))
        ),
        "nearest_resistance_distance_pct": _metric(
            _d(snapshot.get("nearest_resistance_distance_pct"))
        ),
    }


def _signal_timing(
    *,
    entry_decision_id: str | None,
    entry_action: str,
    entry_at: datetime,
    signal_history: Iterable[dict[str, Any]],
) -> dict[str, Any]:
    rows = sorted(
        (
            dict(row)
            for row in signal_history
            if row.get("created_at") is not None
            and _time(row["created_at"]) <= entry_at
        ),
        key=lambda row: (
            _time(row["created_at"]),
            str(row.get("id") or ""),
        ),
    )
    if entry_decision_id:
        matching = [
            index
            for index, row in enumerate(rows)
            if str(row.get("id") or "") == entry_decision_id
        ]
        if matching:
            rows = rows[: matching[-1] + 1]

    if not rows:
        return {
            "signal_history_available": False,
            "time_since_last_signal_change_minutes": None,
            "signal_change_direction": None,
            "consecutive_same_signal_count": 0,
            "previous_action": None,
            "previous_strategy_score": None,
            "strategy_score_change_from_previous": None,
            "time_since_previous_decision_minutes": None,
        }

    current = rows[-1]
    current_action = str(
        current.get("action") or entry_action or "unknown"
    ).lower()
    current_score = _d(current.get("strategy_score"))

    start_index = len(rows) - 1
    while (
        start_index > 0
        and str(
            rows[start_index - 1].get("action") or "unknown"
        ).lower()
        == current_action
    ):
        start_index -= 1

    first_same = rows[start_index]
    previous_different = (
        rows[start_index - 1]
        if start_index > 0
        else None
    )
    previous_decision = rows[-2] if len(rows) >= 2 else None

    duration = entry_at - _time(first_same["created_at"])
    previous_action = (
        str(previous_different.get("action") or "unknown").lower()
        if previous_different is not None
        else None
    )
    previous_score = (
        _d(previous_decision.get("strategy_score"))
        if previous_decision is not None
        else None
    )
    previous_time = (
        _time(previous_decision["created_at"])
        if previous_decision is not None
        else None
    )

    return {
        "signal_history_available": True,
        "time_since_last_signal_change_minutes": _minutes(duration),
        "signal_change_direction": (
            f"{previous_action}_to_{current_action}"
            if previous_action is not None
            else f"unknown_to_{current_action}"
        ),
        "consecutive_same_signal_count": len(rows) - start_index,
        "previous_action": (
            str(previous_decision.get("action") or "unknown").lower()
            if previous_decision is not None
            else None
        ),
        "previous_strategy_score": _metric(previous_score),
        "strategy_score_change_from_previous": _metric(
            (
                current_score - previous_score
                if current_score is not None
                and previous_score is not None
                else None
            )
        ),
        "time_since_previous_decision_minutes": (
            _minutes(entry_at - previous_time)
            if previous_time is not None
            else None
        ),
    }


def _pre_entry_runup(
    *,
    entry_at: datetime,
    entry_reference_price: Decimal | None,
    candles: Iterable[dict[str, Any]],
) -> tuple[Decimal | None, str]:
    if entry_reference_price is None or entry_reference_price <= ZERO:
        return None, "missing_entry_reference_price"

    rows = sorted(
        (dict(row) for row in candles),
        key=lambda row: _time(row["open_time"]),
    )
    target = entry_at - timedelta(
        minutes=PRE_ENTRY_RUNUP_MINUTES
    )
    eligible = []
    for row in rows:
        close_time = _time(row["open_time"]) + timedelta(minutes=1)
        if close_time <= target:
            eligible.append((close_time, row))

    if not eligible:
        return None, "missing_pre_entry_reference_candle"

    close_time, row = eligible[-1]
    if (
        target - close_time
        > timedelta(minutes=RUNUP_MAX_CANDLE_GAP_MINUTES)
    ):
        return None, "pre_entry_reference_gap"

    prior_close = _d(row.get("close"))
    if prior_close is None or prior_close <= ZERO:
        return None, "invalid_pre_entry_reference_price"

    return (
        (entry_reference_price / prior_close - ONE) * ONE_HUNDRED,
        "complete",
    )


def _validate_quant_context_point_in_time(
    *,
    quant_context: dict[str, Any],
    symbol: str,
    entry_at: datetime,
) -> dict[str, int]:
    symbol_context = quant_context.get(symbol)
    if not isinstance(symbol_context, dict):
        return {
            "snapshots_checked": 0,
            "future_snapshots": 0,
        }

    checked = 0
    future = 0
    for raw_interval, snapshot in symbol_context.items():
        if not isinstance(snapshot, dict):
            continue
        source_open = snapshot.get("source_candle_open_time")
        if source_open is None:
            continue
        try:
            interval = int(raw_interval)
        except (TypeError, ValueError):
            continue
        if interval <= 0:
            continue
        checked += 1
        source_close = _time(source_open) + timedelta(
            minutes=interval
        )
        if source_close > entry_at:
            future += 1

    if future:
        raise ValueError(
            "Entry quant_context contains future/unclosed snapshots"
        )
    return {
        "snapshots_checked": checked,
        "future_snapshots": future,
    }


def _weighted_confirmation(
    *,
    genome: dict[str, Any],
    strategy_snapshot: dict[str, Any],
    quant_context: dict[str, Any],
    symbol: str,
) -> dict[str, Any]:
    weights = genome.get("timeframe_weights") or {}
    snapshot_scores = (
        strategy_snapshot.get("timeframe_scores")
        if isinstance(strategy_snapshot, dict)
        else {}
    )
    if not isinstance(snapshot_scores, dict):
        snapshot_scores = {}

    rows: list[dict[str, Any]] = []
    for raw_interval, raw_weight in weights.items():
        weight = _d(raw_weight)
        if weight is None or weight <= ZERO:
            continue
        interval = str(raw_interval)
        score = _d(snapshot_scores.get(interval))
        if score is None:
            score = _d(
                _snapshot(
                    quant_context,
                    symbol,
                    int(interval),
                ).get("score")
            )
        rows.append(
            {
                "interval_minutes": int(interval),
                "weight": _metric(weight),
                "score": _metric(score),
                "positive": (
                    score > ZERO if score is not None else None
                ),
            }
        )

    observed = [
        row for row in rows if row["positive"] is not None
    ]
    positive = sum(1 for row in observed if row["positive"])
    nonpositive = len(observed) - positive
    weak = (
        len(observed) > 0
        and nonpositive * 2 >= len(observed)
    )
    return {
        "timeframes": rows,
        "observed_timeframes": len(observed),
        "positive_weighted_timeframe_count": positive,
        "nonpositive_weighted_timeframe_count": nonpositive,
        "weak_multi_timeframe_confirmation": weak,
    }


def _support_is_weaker_than_resistance(
    timeframe_features: dict[str, dict[str, Any]],
) -> bool:
    comparable = 0
    support_wins = 0
    for interval in ("15", "60"):
        features = timeframe_features.get(interval) or {}
        support = _d(features.get("nearest_support_strength"))
        resistance = _d(features.get("nearest_resistance_strength"))
        if support is None or resistance is None:
            continue
        comparable += 1
        if support >= resistance:
            support_wins += 1
    return comparable > 0 and support_wins == 0


def _poor_resistance_room(
    *,
    timeframe_features: dict[str, dict[str, Any]],
    break_even_mfe_pct: Decimal,
) -> tuple[bool, Decimal | None]:
    values: list[Decimal] = []
    for interval in ("5", "15", "60"):
        value = _d(
            (timeframe_features.get(interval) or {}).get(
                "nearest_resistance_distance_pct"
            )
        )
        if value is not None:
            values.append(value)
    if not values:
        return False, None
    minimum = min(values)
    return minimum <= break_even_mfe_pct, minimum


def _normalize_primary_regime(value: Any) -> str:
    raw = str(value or "unknown").strip().lower()
    return {
        "trending_up": "trend_up",
        "trending_down": "trend_down",
        "ranging": "range",
        "mixed": "transition",
    }.get(raw, raw)


def _valid_bias(snapshot: dict[str, Any]) -> bool:
    return str(snapshot.get("bias") or "").strip().lower() in {
        "bullish",
        "neutral",
        "bearish",
    }


def _has_numeric(
    snapshot: dict[str, Any],
    key: str,
) -> bool:
    return _d(snapshot.get(key)) is not None


def _structure_context_recorded(
    snapshot: dict[str, Any],
) -> bool:
    if snapshot.get("market_structure_version"):
        return True
    if any(
        snapshot.get(key) is not None
        for key in (
            "nearest_support",
            "nearest_support_strength",
            "nearest_support_distance_pct",
            "nearest_resistance",
            "nearest_resistance_strength",
            "nearest_resistance_distance_pct",
        )
    ):
        return True
    for key in ("support_levels", "resistance_levels"):
        value = snapshot.get(key)
        if isinstance(value, list) and bool(value):
            return True
    return False


def _regime_context(
    *,
    recorded_regime: dict[str, Any],
    quant_context: dict[str, Any],
    symbol: str,
) -> dict[str, Any]:
    primary = _normalize_primary_regime(
        recorded_regime.get("primary_regime")
        or recorded_regime.get("regime")
    )
    volatility = str(
        recorded_regime.get("volatility_state")
        or "unknown"
    ).strip().lower()

    directional_source = (
        "recorded_at_entry"
        if primary != "unknown"
        else "unavailable"
    )
    volatility_source = (
        "recorded_at_entry"
        if volatility != "unknown"
        else "unavailable"
    )

    symbol_context = quant_context.get(symbol)
    if not isinstance(symbol_context, dict):
        symbol_context = {}

    local_direction_available = any(
        _valid_bias(_snapshot(quant_context, symbol, interval))
        for interval in (60, 15, 5, 1)
    )
    macro_direction_available = any(
        _valid_bias(_snapshot(quant_context, symbol, interval))
        for interval in (240, 1440)
    )
    local_volatility_available = any(
        _has_numeric(
            _snapshot(quant_context, symbol, interval),
            "volatility_20_pct",
        )
        for interval in (5, 15, 60)
    )
    baseline_volatility_available = any(
        _has_numeric(
            _snapshot(quant_context, symbol, interval),
            "volatility_20_pct",
        )
        for interval in (240, 1440)
    )

    reconstructed: dict[str, Any] = {}
    if (
        primary == "unknown"
        and local_direction_available
        and macro_direction_available
    ) or (
        volatility == "unknown"
        and local_volatility_available
        and baseline_volatility_available
    ):
        reconstructed = classify_point_in_time_regime(
            symbol_context
        )

    if (
        primary == "unknown"
        and local_direction_available
        and macro_direction_available
    ):
        reconstructed_primary = _normalize_primary_regime(
            reconstructed.get("primary_regime")
            or reconstructed.get("regime")
        )
        if reconstructed_primary != "unknown":
            primary = reconstructed_primary
            directional_source = (
                "reconstructed_from_entry_quant_context"
            )

    if (
        volatility == "unknown"
        and local_volatility_available
        and baseline_volatility_available
    ):
        reconstructed_volatility = str(
            reconstructed.get("volatility_state")
            or "unknown"
        ).strip().lower()
        if reconstructed_volatility != "unknown":
            volatility = reconstructed_volatility
            volatility_source = (
                "reconstructed_from_entry_quant_context"
            )

    return {
        "primary_regime": primary,
        "volatility_state": volatility,
        "directional_testable": primary != "unknown",
        "volatility_testable": volatility != "unknown",
        "provenance": {
            "directional": directional_source,
            "volatility": volatility_source,
        },
        "reconstruction_inputs": {
            "local_direction_available": (
                local_direction_available
            ),
            "macro_direction_available": (
                macro_direction_available
            ),
            "local_volatility_available": (
                local_volatility_available
            ),
            "baseline_volatility_available": (
                baseline_volatility_available
            ),
        },
    }


def _missing_feature(
    feature: str,
    reason: str,
    *,
    detail: str | None = None,
) -> dict[str, str]:
    row = {
        "feature": feature,
        "reason": reason,
    }
    if detail:
        row["detail"] = detail
    return row


def _dedupe_missing_features(
    rows: Iterable[dict[str, str]],
) -> list[dict[str, str]]:
    outputs: list[dict[str, str]] = []
    seen: set[tuple[str, str, str]] = set()
    for row in rows:
        key = (
            str(row.get("feature") or ""),
            str(row.get("reason") or ""),
            str(row.get("detail") or ""),
        )
        if key in seen:
            continue
        seen.add(key)
        outputs.append(dict(row))
    return outputs


def _runup_missing_reason(status: str) -> str:
    if status in {
        "missing_pre_entry_reference_candle",
        "pre_entry_reference_gap",
        "invalid_pre_entry_reference_price",
    }:
        return "missing_historical_candles"
    return "not_recorded_at_entry"


def _family_testability(
    *,
    quant_context: dict[str, Any],
    symbol: str,
    timeframe_features: dict[str, dict[str, Any]],
    genome: dict[str, Any],
    runup: Decimal | None,
    runup_status: str,
    signal: dict[str, Any],
    confirmation: dict[str, Any],
    regime_context: dict[str, Any],
) -> dict[str, Any]:
    rows: list[dict[str, Any]] = []

    resistance_structure = any(
        _structure_context_recorded(
            _snapshot(quant_context, symbol, interval)
        )
        for interval in (5, 15, 60)
    )
    resistance_missing = (
        []
        if resistance_structure
        else [
            _missing_feature(
                "5m_15m_60m_resistance_structure",
                "missing_market_structure_snapshot",
            )
        ]
    )
    rows.append(
        {
            "family": "POOR_RESISTANCE_ROOM",
            "testable": resistance_structure,
            "required_features": [
                "5m_15m_60m_resistance_structure"
            ],
            "missing_features": resistance_missing,
        }
    )

    one_minute = timeframe_features.get("1") or {}
    short_signal_available = any(
        _d(one_minute.get(key)) is not None
        for key in (
            "momentum_10_pct",
            "macd_histogram_pct",
        )
    )
    exhaustion_missing: list[dict[str, str]] = []
    if runup is None:
        exhaustion_missing.append(
            _missing_feature(
                "pre_entry_runup_60m_pct",
                _runup_missing_reason(runup_status),
                detail=runup_status,
            )
        )
    if not short_signal_available:
        exhaustion_missing.append(
            _missing_feature(
                "1m_momentum_or_macd",
                "not_recorded_at_entry",
            )
        )
    rows.append(
        {
            "family": "MOMENTUM_EXHAUSTION",
            "testable": (
                runup is not None
                and short_signal_available
            ),
            "required_features": [
                "pre_entry_runup_60m_pct",
                "1m_momentum_or_macd",
            ],
            "missing_features": exhaustion_missing,
        }
    )

    directional_testable = bool(
        regime_context.get("directional_testable")
    )
    rows.append(
        {
            "family": "ADVERSE_REGIME",
            "testable": directional_testable,
            "required_features": ["market_regime_direction"],
            "missing_features": (
                []
                if directional_testable
                else [
                    _missing_feature(
                        "market_regime_direction",
                        "missing_regime_snapshot",
                    )
                ]
            ),
        }
    )

    volatility_testable = bool(
        regime_context.get("volatility_testable")
    )
    rows.append(
        {
            "family": "HIGH_VOLATILITY_ENTRY",
            "testable": volatility_testable,
            "required_features": ["market_regime_volatility"],
            "missing_features": (
                []
                if volatility_testable
                else [
                    _missing_feature(
                        "market_regime_volatility",
                        "missing_regime_snapshot",
                    )
                ]
            ),
        }
    )

    comparable_structure = any(
        (
            _d(
                (timeframe_features.get(str(interval)) or {}).get(
                    "nearest_support_strength"
                )
            )
            is not None
            and _d(
                (timeframe_features.get(str(interval)) or {}).get(
                    "nearest_resistance_strength"
                )
            )
            is not None
        )
        for interval in (15, 60)
    )
    structure_recorded = any(
        _structure_context_recorded(
            _snapshot(quant_context, symbol, interval)
        )
        for interval in (15, 60)
    )
    support_missing = []
    if not comparable_structure:
        support_missing.append(
            _missing_feature(
                "15m_60m_support_resistance_strength",
                (
                    "insufficient_market_structure_levels"
                    if structure_recorded
                    else "missing_market_structure_snapshot"
                ),
            )
        )
    rows.append(
        {
            "family": "WEAK_SUPPORT_CONTEXT",
            "testable": comparable_structure,
            "required_features": [
                "15m_60m_support_resistance_strength"
            ],
            "missing_features": support_missing,
        }
    )

    weights = genome.get("timeframe_weights") or {}
    expected_weighted = [
        str(raw_interval)
        for raw_interval, raw_weight in weights.items()
        if (
            _d(raw_weight) is not None
            and _d(raw_weight) > ZERO
        )
    ]
    observed_weighted = int(
        confirmation.get("observed_timeframes") or 0
    )
    mtf_testable = (
        bool(expected_weighted)
        and observed_weighted == len(expected_weighted)
    )
    mtf_missing = []
    if not expected_weighted:
        mtf_missing.append(
            _missing_feature(
                "timeframe_weights",
                "not_recorded_at_entry",
            )
        )
    elif not mtf_testable:
        mtf_missing.append(
            _missing_feature(
                "weighted_timeframe_scores",
                "not_recorded_at_entry",
            )
        )
    rows.append(
        {
            "family": "WEAK_MULTI_TIMEFRAME_CONFIRMATION",
            "testable": mtf_testable,
            "required_features": [
                "timeframe_weights",
                "weighted_timeframe_scores",
            ],
            "missing_features": mtf_missing,
        }
    )

    signal_direction = str(
        signal.get("signal_change_direction") or ""
    )
    late_entry_testable = (
        bool(signal.get("signal_history_available"))
        and bool(signal_direction)
        and not signal_direction.startswith("unknown_to_")
    )
    rows.append(
        {
            "family": "LATE_ENTRY",
            "testable": late_entry_testable,
            "required_features": [
                "point_in_time_signal_change_history"
            ],
            "missing_features": (
                []
                if late_entry_testable
                else [
                    _missing_feature(
                        "point_in_time_signal_change_history",
                        "insufficient_signal_history",
                    )
                ]
            ),
        }
    )

    testable = [
        str(row["family"])
        for row in rows
        if row["testable"]
    ]
    untestable = [
        str(row["family"])
        for row in rows
        if not row["testable"]
    ]
    missing = _dedupe_missing_features(
        item
        for row in rows
        for item in row["missing_features"]
    )

    if len(testable) == len(FAILURE_FAMILIES):
        coverage = "ENTRY_FEATURES_COMPLETE"
    elif testable:
        coverage = "ENTRY_FEATURES_PARTIAL"
    else:
        coverage = "ENTRY_FEATURES_INSUFFICIENT"

    return {
        "feature_coverage": coverage,
        "failure_family_testability": rows,
        "testable_failure_families": testable,
        "untestable_failure_families": untestable,
        "missing_features": missing,
    }


def _primary_failure(
    tags: list[str],
    *,
    all_failure_families_testable: bool,
) -> str:
    tag_set = set(tags)
    for value in PRIMARY_PRIORITY:
        if value in tag_set:
            return value
    if all_failure_families_testable:
        return "NO_CLEAR_ENTRY_FAILURE"
    return "INSUFFICIENT_ENTRY_FEATURES"


def classify_entry_failure_families(
    *,
    family_flags: dict[str, bool | None],
) -> dict[str, Any]:
    """Classify normalized entry-failure family flags.

    True means the family is observed, False means it is testable and not
    observed, and None means the available evidence cannot test that family.
    This keeps PAPER and Research adapters on the same priority semantics
    without pretending missing historical features are negative evidence.
    """

    unknown = sorted(
        set(family_flags) - set(FAILURE_FAMILIES)
    )
    if unknown:
        raise ValueError(
            "Unknown entry failure families: "
            + ", ".join(unknown)
        )

    normalized: dict[str, bool | None] = {}
    for family in FAILURE_FAMILIES:
        value = family_flags.get(family)
        if value is not None and not isinstance(value, bool):
            raise ValueError(
                f"Entry failure family {family} must be bool or None"
            )
        normalized[family] = value

    testable = [
        family
        for family in FAILURE_FAMILIES
        if normalized[family] is not None
    ]
    untestable = [
        family
        for family in FAILURE_FAMILIES
        if normalized[family] is None
    ]
    tags = [
        family
        for family in PRIMARY_PRIORITY
        if normalized.get(family) is True
    ]

    all_testable = len(testable) == len(FAILURE_FAMILIES)
    primary = _primary_failure(
        tags,
        all_failure_families_testable=all_testable,
    )
    if not tags:
        tags = [primary]

    if all_testable:
        coverage = "ENTRY_FEATURES_COMPLETE"
    elif testable:
        coverage = "ENTRY_FEATURES_PARTIAL"
    else:
        coverage = "ENTRY_FEATURES_INSUFFICIENT"

    return {
        "family_flags": normalized,
        "feature_coverage": coverage,
        "testable_failure_families": testable,
        "untestable_failure_families": untestable,
        "primary_entry_failure": primary,
        "diagnostic_tags": tags,
    }


def build_entry_failure_family_context(
    *,
    symbol: str,
    entry_at: Any,
    quant_context: dict[str, Any],
    strategy_snapshot: dict[str, Any],
    genome: dict[str, Any],
    pre_entry_candles: Iterable[dict[str, Any]],
    break_even_mfe_pct: Decimal,
    signal_history: Iterable[dict[str, Any]] | None = None,
    late_entry_supported: bool = False,
) -> dict[str, Any]:
    """Evaluate Entry Failure Analyzer v1.1 families from point-in-time data.

    Missing families remain untestable instead of being interpreted as
    negative evidence. LATE_ENTRY is unsupported unless explicit point-in-time
    signal history is supplied by a future signal replay.
    """

    resolved_entry_at = _time(entry_at)
    quant_context = (
        quant_context if isinstance(quant_context, dict) else {}
    )
    strategy_snapshot = (
        strategy_snapshot
        if isinstance(strategy_snapshot, dict)
        else {}
    )
    genome = genome if isinstance(genome, dict) else {}

    point_in_time_validation = (
        _validate_quant_context_point_in_time(
            quant_context=quant_context,
            symbol=symbol,
            entry_at=resolved_entry_at,
        )
    )
    timeframe_features = {
        str(interval): _timeframe_features(
            _snapshot(quant_context, symbol, interval)
        )
        for interval in (1, 5, 15, 60, 240, 1440)
    }

    entry_reference_price = _d(
        (timeframe_features.get("1") or {}).get("close_price")
    )
    if entry_reference_price is None:
        for interval in ("5", "15", "60"):
            entry_reference_price = _d(
                (timeframe_features.get(interval) or {}).get(
                    "close_price"
                )
            )
            if entry_reference_price is not None:
                break

    runup, runup_status = _pre_entry_runup(
        entry_at=resolved_entry_at,
        entry_reference_price=entry_reference_price,
        candles=pre_entry_candles,
    )
    signal = _signal_timing(
        entry_decision_id=None,
        entry_action="buy",
        entry_at=resolved_entry_at,
        signal_history=(
            signal_history
            if late_entry_supported and signal_history is not None
            else []
        ),
    )
    confirmation = _weighted_confirmation(
        genome=genome,
        strategy_snapshot=strategy_snapshot,
        quant_context=quant_context,
        symbol=symbol,
    )

    poor_room, minimum_room = _poor_resistance_room(
        timeframe_features=timeframe_features,
        break_even_mfe_pct=break_even_mfe_pct,
    )
    one_minute = timeframe_features.get("1") or {}
    one_momentum = _d(one_minute.get("momentum_10_pct"))
    one_macd_pct = _d(one_minute.get("macd_histogram_pct"))
    exhaustion = (
        runup is not None
        and runup >= break_even_mfe_pct
        and (
            (one_momentum is not None and one_momentum <= ZERO)
            or (one_macd_pct is not None and one_macd_pct <= ZERO)
        )
    )

    resolved_regime = _regime_context(
        recorded_regime={},
        quant_context=quant_context,
        symbol=symbol,
    )
    primary_regime = str(resolved_regime["primary_regime"])
    volatility_state = str(resolved_regime["volatility_state"])
    late_entry = (
        late_entry_supported
        and int(signal["consecutive_same_signal_count"]) >= 2
        and _d(signal["time_since_last_signal_change_minutes"])
        not in {None, ZERO}
    )
    weak_support = _support_is_weaker_than_resistance(
        timeframe_features
    )

    coverage = _family_testability(
        quant_context=quant_context,
        symbol=symbol,
        timeframe_features=timeframe_features,
        genome=genome,
        runup=runup,
        runup_status=runup_status,
        signal=signal,
        confirmation=confirmation,
        regime_context=resolved_regime,
    )
    testable = set(coverage["testable_failure_families"])

    family_flags: dict[str, bool | None] = {
        "ADVERSE_REGIME": (
            primary_regime == "trend_down"
            if "ADVERSE_REGIME" in testable
            else None
        ),
        "POOR_RESISTANCE_ROOM": (
            poor_room
            if "POOR_RESISTANCE_ROOM" in testable
            else None
        ),
        "MOMENTUM_EXHAUSTION": (
            exhaustion
            if "MOMENTUM_EXHAUSTION" in testable
            else None
        ),
        "WEAK_MULTI_TIMEFRAME_CONFIRMATION": (
            bool(
                confirmation[
                    "weak_multi_timeframe_confirmation"
                ]
            )
            if "WEAK_MULTI_TIMEFRAME_CONFIRMATION" in testable
            else None
        ),
        "LATE_ENTRY": (
            late_entry
            if late_entry_supported and "LATE_ENTRY" in testable
            else None
        ),
        "HIGH_VOLATILITY_ENTRY": (
            volatility_state == "expanded"
            if "HIGH_VOLATILITY_ENTRY" in testable
            else None
        ),
        "WEAK_SUPPORT_CONTEXT": (
            weak_support
            if "WEAK_SUPPORT_CONTEXT" in testable
            else None
        ),
    }

    missing_features = [
        dict(item)
        for item in coverage["missing_features"]
        if not (
            str(item.get("feature") or "")
            == "point_in_time_signal_change_history"
            and not late_entry_supported
        )
    ]
    if not late_entry_supported:
        missing_features.append(
            _missing_feature(
                "point_in_time_signal_change_history",
                "unsupported_in_backfill_v1",
            )
        )

    classification = classify_entry_failure_families(
        family_flags=family_flags
    )
    return {
        "analyzer_version": ANALYZER_VERSION,
        "analysis_policy_version": ANALYSIS_POLICY_VERSION,
        "feature_registry_version": FEATURE_REGISTRY_VERSION,
        "feature_cutoff_at": resolved_entry_at.isoformat(),
        "point_in_time_validation": point_in_time_validation,
        "family_flags": family_flags,
        "classification": classification,
        "feature_coverage": classification["feature_coverage"],
        "testable_failure_families": classification[
            "testable_failure_families"
        ],
        "untestable_failure_families": classification[
            "untestable_failure_families"
        ],
        "missing_features": _dedupe_missing_features(
            missing_features
        ),
        "entry_features": {
            "entry_reference_price_usd": _metric(
                entry_reference_price
            ),
            "pre_entry_runup_60m_pct": _metric(runup),
            "pre_entry_runup_status": runup_status,
            "primary_regime": primary_regime,
            "volatility_state": volatility_state,
            "regime_provenance": resolved_regime["provenance"],
            "regime_reconstruction_inputs": resolved_regime[
                "reconstruction_inputs"
            ],
            "weighted_confirmation": confirmation,
            "minimum_resistance_room_pct": _metric(
                minimum_room
            ),
            "break_even_mfe_pct": _metric(
                break_even_mfe_pct
            ),
            "timeframes": timeframe_features,
        },
        "late_entry": {
            "supported": late_entry_supported,
            "status": (
                "evaluated"
                if late_entry_supported
                and family_flags["LATE_ENTRY"] is not None
                else "unsupported_in_backfill_v1"
            ),
        },
    }


def analyze_entry_failure(
    *,
    observation: dict[str, Any],
    source_trade: dict[str, Any],
    signal_history: Iterable[dict[str, Any]],
    pre_entry_candles: Iterable[dict[str, Any]],
    break_even_mfe_pct: Decimal,
) -> dict[str, Any]:
    if source_trade.get("primary_failure") != "NO_OPPORTUNITY_LOSS":
        raise ValueError(
            "Entry Failure Analyzer only accepts NO_OPPORTUNITY_LOSS"
        )
    if not source_trade.get("path_complete"):
        raise ValueError(
            "Entry Failure Analyzer requires a complete source path"
        )

    symbol = str(observation.get("symbol") or "")
    entry_decision_id = str(
        observation.get("entry_decision_id") or ""
    ) or None
    entry_at_raw = (
        observation.get("entry_decision_at")
        or observation.get("opened_at")
    )
    if entry_at_raw is None:
        raise ValueError("Entry observation requires entry timestamp")
    entry_at = _time(entry_at_raw)

    quant_context = observation.get("entry_quant_context") or {}
    if not isinstance(quant_context, dict):
        quant_context = {}
    strategy_snapshot = observation.get("entry_strategy_snapshot") or {}
    if not isinstance(strategy_snapshot, dict):
        strategy_snapshot = {}
    genome = observation.get("entry_genome") or {}
    if not isinstance(genome, dict):
        genome = {}
    regime = observation.get("entry_market_regime") or {}
    if not isinstance(regime, dict):
        regime = {}

    point_in_time_validation = (
        _validate_quant_context_point_in_time(
            quant_context=quant_context,
            symbol=symbol,
            entry_at=entry_at,
        )
    )

    timeframe_features = {
        str(interval): _timeframe_features(
            _snapshot(quant_context, symbol, interval)
        )
        for interval in (1, 5, 15, 60, 240, 1440)
    }

    entry_reference_price = _d(
        (timeframe_features.get("1") or {}).get("close_price")
    )
    if entry_reference_price is None:
        for interval in ("5", "15", "60"):
            entry_reference_price = _d(
                (timeframe_features.get(interval) or {}).get(
                    "close_price"
                )
            )
            if entry_reference_price is not None:
                break

    runup, runup_status = _pre_entry_runup(
        entry_at=entry_at,
        entry_reference_price=entry_reference_price,
        candles=pre_entry_candles,
    )
    signal = _signal_timing(
        entry_decision_id=entry_decision_id,
        entry_action=str(observation.get("entry_action") or "buy"),
        entry_at=entry_at,
        signal_history=signal_history,
    )
    confirmation = _weighted_confirmation(
        genome=genome,
        strategy_snapshot=strategy_snapshot,
        quant_context=quant_context,
        symbol=symbol,
    )

    entry_score = _d(observation.get("entry_strategy_score"))
    confidence = _d(observation.get("entry_confidence"))
    entry_threshold = _d(genome.get("entry_threshold"))
    threshold_margin = (
        entry_score - entry_threshold
        if entry_score is not None and entry_threshold is not None
        else None
    )

    poor_room, minimum_room = _poor_resistance_room(
        timeframe_features=timeframe_features,
        break_even_mfe_pct=break_even_mfe_pct,
    )
    one_minute = timeframe_features.get("1") or {}
    one_momentum = _d(one_minute.get("momentum_10_pct"))
    one_macd_pct = _d(one_minute.get("macd_histogram_pct"))
    exhaustion = (
        runup is not None
        and runup >= break_even_mfe_pct
        and (
            (one_momentum is not None and one_momentum <= ZERO)
            or (one_macd_pct is not None and one_macd_pct <= ZERO)
        )
    )

    resolved_regime = _regime_context(
        recorded_regime=regime,
        quant_context=quant_context,
        symbol=symbol,
    )
    primary_regime = str(
        resolved_regime["primary_regime"]
    )
    volatility_state = str(
        resolved_regime["volatility_state"]
    )

    late_entry = (
        str(observation.get("entry_action") or "buy").lower() == "buy"
        and int(signal["consecutive_same_signal_count"]) >= 2
        and _d(signal["time_since_last_signal_change_minutes"])
        not in {None, ZERO}
    )
    weak_support = _support_is_weaker_than_resistance(
        timeframe_features
    )

    coverage = _family_testability(
        quant_context=quant_context,
        symbol=symbol,
        timeframe_features=timeframe_features,
        genome=genome,
        runup=runup,
        runup_status=runup_status,
        signal=signal,
        confirmation=confirmation,
        regime_context=resolved_regime,
    )
    testable = set(
        coverage["testable_failure_families"]
    )

    classification = classify_entry_failure_families(
        family_flags={
            "ADVERSE_REGIME": (
                primary_regime == "trend_down"
                if "ADVERSE_REGIME" in testable
                else None
            ),
            "POOR_RESISTANCE_ROOM": (
                poor_room
                if "POOR_RESISTANCE_ROOM" in testable
                else None
            ),
            "MOMENTUM_EXHAUSTION": (
                exhaustion
                if "MOMENTUM_EXHAUSTION" in testable
                else None
            ),
            "WEAK_MULTI_TIMEFRAME_CONFIRMATION": (
                bool(
                    confirmation[
                        "weak_multi_timeframe_confirmation"
                    ]
                )
                if "WEAK_MULTI_TIMEFRAME_CONFIRMATION" in testable
                else None
            ),
            "LATE_ENTRY": (
                late_entry
                if "LATE_ENTRY" in testable
                else None
            ),
            "HIGH_VOLATILITY_ENTRY": (
                volatility_state == "expanded"
                if "HIGH_VOLATILITY_ENTRY" in testable
                else None
            ),
            "WEAK_SUPPORT_CONTEXT": (
                weak_support
                if "WEAK_SUPPORT_CONTEXT" in testable
                else None
            ),
        }
    )
    primary_failure = classification[
        "primary_entry_failure"
    ]
    tags = classification["diagnostic_tags"]

    quant_symbol_context = quant_context.get(symbol)
    context_status = (
        "complete"
        if entry_decision_id
        and isinstance(quant_symbol_context, dict)
        and bool(quant_symbol_context)
        else (
            "missing_entry_decision"
            if not entry_decision_id
            else "missing_quant_context"
        )
    )

    return {
        "trade_learning_outcome_id": str(observation.get("id") or ""),
        "closing_trade_id": str(
            observation.get("closing_trade_id") or ""
        ),
        "agent_id": str(observation.get("agent_id") or ""),
        "lineage": observation.get("lineage"),
        "symbol": symbol,
        "opened_at": _time(observation["opened_at"]).isoformat(),
        "entry_decision_id": entry_decision_id,
        "entry_intelligence_run_id": (
            str(observation.get("entry_intelligence_run_id"))
            if observation.get("entry_intelligence_run_id")
            else None
        ),
        "entry_decision_at": entry_at.isoformat(),
        "feature_cutoff_at": entry_at.isoformat(),
        "entry_context_status": context_status,
        "future_fields_used_as_entry_features": False,
        "point_in_time_validation": point_in_time_validation,
        "feature_coverage": coverage["feature_coverage"],
        "testable_failure_families": coverage[
            "testable_failure_families"
        ],
        "untestable_failure_families": coverage[
            "untestable_failure_families"
        ],
        "failure_family_testability": coverage[
            "failure_family_testability"
        ],
        "missing_features": _dedupe_missing_features(
            [
                *coverage["missing_features"],
                *(
                    [
                        _missing_feature(
                            "entry_threshold",
                            "not_recorded_at_entry",
                        )
                    ]
                    if entry_threshold is None
                    else []
                ),
            ]
        ),
        "primary_entry_failure": primary_failure,
        "diagnostic_tags": tags,
        "outcome_label": {
            "source_primary_failure": "NO_OPPORTUNITY_LOSS",
            "source_market_path_mfe_pct": source_trade.get(
                "market_path_mfe_pct"
            ),
            "source_cost_adjusted_mfe_pct": source_trade.get(
                "cost_adjusted_mfe_pct"
            ),
            "source_final_return_pct": source_trade.get(
                "final_return_pct"
            ),
        },
        "entry_features": {
            "entry_action": observation.get("entry_action"),
            "entry_strategy_score": _metric(entry_score),
            "entry_confidence": _metric(confidence),
            "entry_threshold": _metric(entry_threshold),
            "entry_threshold_margin": _metric(threshold_margin),
            "entry_reference_price_usd": _metric(
                entry_reference_price
            ),
            "pre_entry_runup_60m_pct": _metric(runup),
            "pre_entry_runup_status": runup_status,
            "time_since_last_signal_change_minutes": signal[
                "time_since_last_signal_change_minutes"
            ],
            "signal_change_direction": signal[
                "signal_change_direction"
            ],
            "consecutive_same_signal_count": signal[
                "consecutive_same_signal_count"
            ],
            "previous_action": signal["previous_action"],
            "previous_strategy_score": signal[
                "previous_strategy_score"
            ],
            "strategy_score_change_from_previous": signal[
                "strategy_score_change_from_previous"
            ],
            "time_since_previous_decision_minutes": signal[
                "time_since_previous_decision_minutes"
            ],
            "primary_regime": primary_regime,
            "volatility_state": volatility_state,
            "regime_provenance": resolved_regime[
                "provenance"
            ],
            "regime_reconstruction_inputs": resolved_regime[
                "reconstruction_inputs"
            ],
            "weighted_confirmation": confirmation,
            "minimum_resistance_room_pct": _metric(minimum_room),
            "break_even_mfe_pct": _metric(break_even_mfe_pct),
            "timeframes": timeframe_features,
        },
    }


def _hypothesis_families(
    tag_counts: Counter[str],
) -> list[dict[str, Any]]:
    families: list[str] = []
    if tag_counts.get("MOMENTUM_EXHAUSTION", 0):
        families.extend(
            (
                "runup_filter",
                "momentum_confirmation",
                "macd_confirmation",
            )
        )
    if tag_counts.get("POOR_RESISTANCE_ROOM", 0):
        families.append("resistance_room_filter")
    if tag_counts.get("WEAK_SUPPORT_CONTEXT", 0):
        families.append("support_strength_filter")
    if tag_counts.get(
        "WEAK_MULTI_TIMEFRAME_CONFIRMATION",
        0,
    ):
        families.append("multi_timeframe_confirmation")
    if (
        tag_counts.get("ADVERSE_REGIME", 0)
        or tag_counts.get("HIGH_VOLATILITY_ENTRY", 0)
    ):
        families.append("regime_filter")
    if tag_counts.get("LATE_ENTRY", 0):
        families.append("entry_timing_filter")

    seen: set[str] = set()
    outputs: list[dict[str, Any]] = []
    for family in families:
        if family in seen:
            continue
        seen.add(family)
        outputs.append(
            {
                "family": family,
                "authority_level": "none",
                "parameter_values_selected": False,
                "next_stage": "entry_counterfactual_research",
            }
        )
    return outputs


def analyze_entry_failures(
    *,
    observations_by_id: dict[str, dict[str, Any]],
    source_trade_paths: Iterable[dict[str, Any]],
    signal_history_by_trade_id: dict[str, list[dict[str, Any]]],
    pre_entry_candles_by_trade_id: dict[
        str, list[dict[str, Any]]
    ],
    break_even_mfe_pct: Decimal,
    source_loss_path_run_id: str,
    source_result_fingerprint: str,
    lineage: str | None = None,
    symbol: str | None = None,
) -> dict[str, Any]:
    source_trades = [
        dict(row)
        for row in source_trade_paths
        if (
            isinstance(row, dict)
            and row.get("path_complete")
            and row.get("primary_failure")
            == "NO_OPPORTUNITY_LOSS"
        )
    ]
    if not source_trades:
        raise ValueError(
            "No complete NO_OPPORTUNITY_LOSS trades in source run"
        )

    trade_results: list[dict[str, Any]] = []
    for source_trade in source_trades:
        trade_id = str(
            source_trade.get("trade_learning_outcome_id") or ""
        )
        observation = observations_by_id.get(trade_id)
        if observation is None:
            raise ValueError(
                f"Missing PAPER observation for source trade {trade_id}"
            )
        trade_results.append(
            analyze_entry_failure(
                observation=observation,
                source_trade=source_trade,
                signal_history=signal_history_by_trade_id.get(
                    trade_id, []
                ),
                pre_entry_candles=pre_entry_candles_by_trade_id.get(
                    trade_id, []
                ),
                break_even_mfe_pct=break_even_mfe_pct,
            )
        )

    primary_counts = Counter(
        str(row["primary_entry_failure"])
        for row in trade_results
    )
    tag_counts = Counter(
        tag
        for row in trade_results
        for tag in row["diagnostic_tags"]
    )
    context_complete = sum(
        1
        for row in trade_results
        if row["entry_context_status"] == "complete"
    )
    coverage_counts = Counter(
        str(row["feature_coverage"])
        for row in trade_results
    )
    testable_family_counts = Counter(
        family
        for row in trade_results
        for family in row["testable_failure_families"]
    )
    untestable_family_counts = Counter(
        family
        for row in trade_results
        for family in row["untestable_failure_families"]
    )
    missing_reason_counts = Counter(
        str(item["reason"])
        for row in trade_results
        for item in row["missing_features"]
    )
    reconstructed_regime_count = sum(
        1
        for row in trade_results
        if (
            row["entry_features"]["regime_provenance"][
                "directional"
            ]
            == "reconstructed_from_entry_quant_context"
            or row["entry_features"]["regime_provenance"][
                "volatility"
            ]
            == "reconstructed_from_entry_quant_context"
        )
    )
    total_testable_family_checks = sum(
        testable_family_counts.values()
    )

    times = [
        row["entry_decision_at"]
        for row in trade_results
    ]

    return {
        "analyzer_version": ANALYZER_VERSION,
        "analysis_policy_version": ANALYSIS_POLICY_VERSION,
        "feature_registry_version": FEATURE_REGISTRY_VERSION,
        "strategy_version": lineage or "unknown",
        "data_source": "paper",
        "lineage": lineage,
        "symbol": symbol,
        "observation_start": min(times) if times else None,
        "observation_end": max(times) if times else None,
        "sample_size": len(trade_results),
        "winner_count": 0,
        "loser_count": len(trade_results),
        "flat_count": 0,
        "features_tested": len(ENTRY_FEATURE_NAMES),
        "comparisons_performed": 0,
        "multiple_comparisons_method": (
            MULTIPLE_COMPARISONS_METHOD
        ),
        "evidence_quality": (
            "weak"
            if total_testable_family_checks > 0
            else "insufficient"
        ),
        "source_loss_path_run_id": source_loss_path_run_id,
        "source_result_fingerprint": source_result_fingerprint,
        "source_failure_filter": "NO_OPPORTUNITY_LOSS",
        "break_even_mfe_pct": _metric(break_even_mfe_pct),
        "entry_context_complete_count": context_complete,
        "entry_context_incomplete_count": (
            len(trade_results) - context_complete
        ),
        "feature_coverage_counts": dict(
            sorted(coverage_counts.items())
        ),
        "testable_failure_family_counts": dict(
            sorted(testable_family_counts.items())
        ),
        "untestable_failure_family_counts": dict(
            sorted(untestable_family_counts.items())
        ),
        "missing_feature_reason_counts": dict(
            sorted(missing_reason_counts.items())
        ),
        "reconstructed_entry_regime_count": (
            reconstructed_regime_count
        ),
        "primary_failure_counts": dict(
            sorted(primary_counts.items())
        ),
        "diagnostic_tag_counts": dict(
            sorted(tag_counts.items())
        ),
        "hypothesis_families": _hypothesis_families(
            tag_counts
        ),
        "trade_entries": trade_results,
        "authority": {
            "execution_authority": False,
            "paper_mutation_allowed": False,
            "candidate_creation_allowed": False,
            "automatic_experiment_start_allowed": False,
            "promotion_allowed": False,
        },
        "next_stage": "entry_counterfactual_research",
        "warnings": [
            "Entry Failure Analyzer v1.1 is descriptive and diagnostic only; primary labels are not causal proof.",
            "Only information available at or before the entry decision is used as an entry feature.",
            "Future path fields are retained only as the NO_OPPORTUNITY outcome label and are never used to classify entry context.",
            "NO_CLEAR_ENTRY_FAILURE is emitted only when every supported failure family is testable and none is detected; otherwise an undiagnosed trade is INSUFFICIENT_ENTRY_FEATURES.",
            "Coverage status and primary diagnosis are separate dimensions: a trade can have a diagnosed failure while other families remain untestable.",
            "Missing features include explicit reasons so absent historical data is not treated as evidence that a failure was absent.",
            "Market regime may be reconstructed only from the exact persisted entry quant_context using the deterministic point-in-time regime classifier; current AI/model outputs are never replayed.",
            "Post-entry signal deterioration is intentionally excluded from the entry-feature registry because it is future information.",
            "weak means hypothesis discovery only, not strategy mutation or validation.",
            "No candidate, experiment, strategy version, promotion, or PAPER mutation is started automatically.",
        ],
        "feature_findings": [],
    }
