from __future__ import annotations

from collections import Counter, defaultdict
from datetime import datetime, timezone
from decimal import Decimal, InvalidOperation
from hashlib import sha256
import json
from statistics import median
from typing import Any, Iterable

from app.services.entry_failure_analyzer import (
    _regime_context,
    _snapshot,
    _structure_context_recorded,
    _validate_quant_context_point_in_time,
)
from app.services.strategy_baseline import get_strategy_baseline


ANALYZER_VERSION = "entry-counterfactual-research-v1"
ANALYSIS_POLICY_VERSION = "frozen-resistance-grid-paper-v1"
FEATURE_REGISTRY_VERSION = "entry-resistance-context-v1"
MULTIPLE_COMPARISONS_METHOD = "fixed-grid-no-ranking-v1"

ZERO = Decimal("0")
ONE = Decimal("1")
ONE_HUNDRED = Decimal("100")

DISTANCE_THRESHOLDS = (
    Decimal("0.05"),
    Decimal("0.10"),
    Decimal("0.15"),
    Decimal("0.25"),
    Decimal("0.50"),
    Decimal("0.85"),
)
STRENGTH_THRESHOLDS = (
    Decimal("20"),
    Decimal("40"),
    Decimal("60"),
    Decimal("80"),
)
RESISTANCE_INTERVALS = (5, 15, 60)

RULE_TESTED_BENEFICIAL = "RULE_TESTED_BENEFICIAL"
RULE_TESTED_NOT_BENEFICIAL = "RULE_TESTED_NOT_BENEFICIAL"
RULE_CANNOT_BE_RELIABLY_EVALUATED = (
    "RULE_CANNOT_BE_RELIABLY_EVALUATED"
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


def _rate(
    numerator: int,
    denominator: int,
) -> str | None:
    if denominator <= 0:
        return None
    return _metric(
        Decimal(numerator) / Decimal(denominator)
    )


def _canonical_number(value: Decimal) -> str:
    if value == ZERO:
        return "0"
    return format(value.normalize(), "f")


def _canonical_value(value: Any) -> Any:
    if isinstance(value, dict):
        return {
            str(key): _canonical_value(value[key])
            for key in sorted(value, key=str)
        }
    if isinstance(value, (list, tuple)):
        return [_canonical_value(item) for item in value]
    if isinstance(value, bool) or value is None:
        return value

    parsed = _d(value)
    if parsed is not None:
        return {"number": _canonical_number(parsed)}
    return str(value)


def _fingerprint(value: Any) -> str:
    encoded = json.dumps(
        _canonical_value(value),
        sort_keys=True,
        separators=(",", ":"),
        ensure_ascii=True,
    ).encode("utf-8")
    return sha256(encoded).hexdigest()


def _baseline_semantics(
    *,
    observation: dict[str, Any],
    baseline_genome: dict[str, Any],
) -> dict[str, Any]:
    genome = observation.get("entry_genome")
    if not isinstance(genome, dict) or not genome:
        return {
            "status": "BASELINE_UNVERIFIABLE",
            "missing_fields": sorted(baseline_genome),
            "mismatched_fields": [],
        }

    missing: list[str] = []
    mismatched: list[str] = []
    for key, expected in baseline_genome.items():
        if key not in genome:
            missing.append(str(key))
            continue
        if _canonical_value(genome[key]) != _canonical_value(expected):
            mismatched.append(str(key))

    if mismatched:
        status = "BASELINE_MISMATCH"
    elif missing:
        status = "BASELINE_UNVERIFIABLE"
    else:
        status = "BASELINE_MATCH"

    return {
        "status": status,
        "missing_fields": sorted(missing),
        "mismatched_fields": sorted(mismatched),
    }


def _level_candidates(
    *,
    snapshot: dict[str, Any],
    interval: int,
    decision_price: Decimal,
) -> list[dict[str, Any]]:
    raw: list[dict[str, Any]] = []
    for key in ("support_levels", "resistance_levels"):
        values = snapshot.get(key)
        if isinstance(values, list):
            raw.extend(
                dict(item)
                for item in values
                if isinstance(item, dict)
            )

    for prefix in ("nearest_support", "nearest_resistance"):
        price = snapshot.get(prefix)
        if price is None:
            continue
        raw.append(
            {
                "price": price,
                "strength": snapshot.get(f"{prefix}_strength"),
            }
        )

    candidates: list[dict[str, Any]] = []
    seen: set[tuple[str, str]] = set()
    for item in raw:
        price = _d(item.get("price"))
        if price is None or price <= decision_price:
            continue
        strength = _d(item.get("strength"))
        room = (
            (price / decision_price) - ONE
        ) * ONE_HUNDRED
        key = (
            _canonical_number(price),
            _canonical_number(strength)
            if strength is not None
            else "",
        )
        if key in seen:
            continue
        seen.add(key)
        candidates.append(
            {
                "interval_minutes": interval,
                "price": price,
                "strength": strength,
                "room_pct": room,
                "provenance": "absolute_zone_rebased_to_decision_price",
            }
        )
    return candidates


def _stored_distance_candidate(
    *,
    snapshot: dict[str, Any],
    interval: int,
) -> dict[str, Any] | None:
    room = _d(
        snapshot.get("nearest_resistance_distance_pct")
    )
    if room is None or room < ZERO:
        return None
    return {
        "interval_minutes": interval,
        "price": _d(snapshot.get("nearest_resistance")),
        "strength": _d(
            snapshot.get("nearest_resistance_strength")
        ),
        "room_pct": room,
        "provenance": "persisted_snapshot_distance",
    }


def _entry_resistance_context(
    observation: dict[str, Any],
) -> dict[str, Any]:
    symbol = str(observation.get("symbol") or "")
    entry_at_raw = (
        observation.get("entry_decision_at")
        or observation.get("opened_at")
    )
    if entry_at_raw is None:
        return {
            "context_available": False,
            "missing_reason": "missing_entry_decision_time",
        }
    entry_at = _time(entry_at_raw)

    quant_context = observation.get("entry_quant_context") or {}
    if not isinstance(quant_context, dict):
        quant_context = {}
    symbol_context = quant_context.get(symbol)
    if not isinstance(symbol_context, dict) or not symbol_context:
        return {
            "context_available": False,
            "missing_reason": "missing_quant_context",
        }

    point_in_time = _validate_quant_context_point_in_time(
        quant_context=quant_context,
        symbol=symbol,
        entry_at=entry_at,
    )

    snapshots = {
        interval: _snapshot(quant_context, symbol, interval)
        for interval in RESISTANCE_INTERVALS
    }
    structured = {
        interval: snapshot
        for interval, snapshot in snapshots.items()
        if _structure_context_recorded(snapshot)
    }
    if not structured:
        return {
            "context_available": False,
            "missing_reason": "missing_market_structure_snapshot",
            "point_in_time_validation": point_in_time,
        }

    market_snapshot = observation.get("entry_market_snapshot") or {}
    if not isinstance(market_snapshot, dict):
        market_snapshot = {}
    decision_price = _d(market_snapshot.get("price_usd"))

    absolute_level_data_available = any(
        (
            snapshot.get("nearest_support") is not None
            or snapshot.get("nearest_resistance") is not None
            or bool(snapshot.get("support_levels"))
            or bool(snapshot.get("resistance_levels"))
        )
        for snapshot in structured.values()
    )

    candidates: list[dict[str, Any]] = []
    if decision_price is not None and decision_price > ZERO:
        for interval, snapshot in structured.items():
            candidates.extend(
                _level_candidates(
                    snapshot=snapshot,
                    interval=interval,
                    decision_price=decision_price,
                )
            )

    provenance = "absolute_zone_rebased_to_decision_price"
    may_use_stored_distance = (
        decision_price is None
        or decision_price <= ZERO
        or not absolute_level_data_available
    )
    if not candidates and may_use_stored_distance:
        fallback = [
            row
            for interval, snapshot in structured.items()
            if (
                row := _stored_distance_candidate(
                    snapshot=snapshot,
                    interval=interval,
                )
            )
            is not None
        ]
        candidates.extend(fallback)
        if fallback:
            provenance = "persisted_snapshot_distance"

    regime = observation.get("entry_market_regime") or {}
    if not isinstance(regime, dict):
        regime = {}
    resolved_regime = _regime_context(
        recorded_regime=regime,
        quant_context=quant_context,
        symbol=symbol,
    )

    if not candidates:
        has_explicit_resistance = any(
            (
                snapshot.get("nearest_resistance") is not None
                or bool(snapshot.get("resistance_levels"))
            )
            for snapshot in structured.values()
        )
        if has_explicit_resistance and (
            decision_price is None or decision_price <= ZERO
        ):
            return {
                "context_available": False,
                "missing_reason": "missing_decision_price",
                "point_in_time_validation": point_in_time,
            }
        return {
            "context_available": True,
            "missing_reason": None,
            "resistance_present": False,
            "resistance_timeframe": None,
            "resistance_room_pct": None,
            "resistance_strength": None,
            "resistance_price": None,
            "decision_price_usd": _metric(decision_price),
            "context_provenance": provenance,
            "primary_regime": resolved_regime[
                "primary_regime"
            ],
            "regime_provenance": resolved_regime[
                "provenance"
            ],
            "point_in_time_validation": point_in_time,
        }

    controlling = min(
        candidates,
        key=lambda row: (
            row["room_pct"],
            int(row["interval_minutes"]),
        ),
    )
    return {
        "context_available": True,
        "missing_reason": None,
        "resistance_present": True,
        "resistance_timeframe": (
            f"{controlling['interval_minutes']}m"
        ),
        "resistance_room_pct": _metric(
            controlling["room_pct"]
        ),
        "resistance_strength": _metric(
            controlling["strength"]
        ),
        "resistance_price": _metric(controlling["price"]),
        "decision_price_usd": _metric(decision_price),
        "context_provenance": controlling["provenance"],
        "primary_regime": resolved_regime["primary_regime"],
        "regime_provenance": resolved_regime["provenance"],
        "point_in_time_validation": point_in_time,
    }


def _threshold_label(value: Decimal) -> str:
    return format(value, "f")


def _variant_id(
    family: str,
    distance: Decimal,
    strength: Decimal | None = None,
) -> str:
    value = _threshold_label(distance)
    if family == "distance_only":
        return f"distance_only:X={value}"
    if strength is None:
        raise ValueError("strength_aware variant requires Y")
    return (
        f"strength_aware:X={value}:Y="
        f"{_threshold_label(strength)}"
    )


def frozen_variants() -> list[dict[str, Any]]:
    rows: list[dict[str, Any]] = []
    for distance in DISTANCE_THRESHOLDS:
        rows.append(
            {
                "variant_id": _variant_id(
                    "distance_only",
                    distance,
                ),
                "family": "distance_only",
                "distance_threshold_pct": _metric(distance),
                "strength_threshold": None,
            }
        )
    for distance in DISTANCE_THRESHOLDS:
        for strength in STRENGTH_THRESHOLDS:
            rows.append(
                {
                    "variant_id": _variant_id(
                        "strength_aware",
                        distance,
                        strength,
                    ),
                    "family": "strength_aware",
                    "distance_threshold_pct": _metric(distance),
                    "strength_threshold": _metric(strength),
                }
            )
    return rows


def _mean_return(
    entries: Iterable[dict[str, Any]],
) -> Decimal | None:
    values = [
        _d(row.get("actual_net_return_pct"))
        for row in entries
    ]
    clean = [value for value in values if value is not None]
    if not clean:
        return None
    return sum(clean, ZERO) / Decimal(len(clean))


def _median_return(
    entries: Iterable[dict[str, Any]],
) -> Decimal | None:
    values = sorted(
        value
        for row in entries
        if (value := _d(row.get("actual_net_return_pct")))
        is not None
    )
    if not values:
        return None
    return Decimal(str(median(values)))


def _rule_status(
    *,
    winner_sample_size: int,
    loser_sample_size: int,
    accepted_entries: int,
    blocked_entries: int,
    blocked_losers: int,
    loss_avoidance_rate: Decimal | None,
    false_positive_block_rate: Decimal | None,
    mean_evaluable: Decimal | None,
    mean_accepted: Decimal | None,
    mean_blocked: Decimal | None,
) -> tuple[str, list[str]]:
    reasons: list[str] = []
    if winner_sample_size <= 0:
        reasons.append("insufficient_winner_sample")
    if loser_sample_size <= 0:
        reasons.append("insufficient_loser_sample")
    if accepted_entries <= 0:
        reasons.append("no_accepted_entries")
    if reasons:
        return RULE_CANNOT_BE_RELIABLY_EVALUATED, reasons

    if blocked_entries <= 0:
        return RULE_TESTED_NOT_BENEFICIAL, [
            "rule_blocks_no_entries"
        ]

    beneficial = (
        blocked_losers > 0
        and loss_avoidance_rate is not None
        and false_positive_block_rate is not None
        and loss_avoidance_rate > false_positive_block_rate
        and mean_evaluable is not None
        and mean_accepted is not None
        and mean_accepted > mean_evaluable
        and (
            mean_blocked is None
            or mean_accepted > mean_blocked
        )
    )
    if beneficial:
        return RULE_TESTED_BENEFICIAL, [
            "directional_tradeoff_improves_on_covered_sample"
        ]
    return RULE_TESTED_NOT_BENEFICIAL, [
        "covered_sample_does_not_show_directional_tradeoff_improvement"
    ]


def _evaluate_variant(
    *,
    definition: dict[str, Any],
    entries: list[dict[str, Any]],
    eligible_entry_universe: int,
    excluded_missing_context: int,
) -> dict[str, Any]:
    distance = _d(definition["distance_threshold_pct"])
    strength_threshold = _d(
        definition.get("strength_threshold")
    )
    if distance is None:
        raise ValueError("Variant distance threshold is invalid")

    evaluable: list[dict[str, Any]] = []
    excluded_variant_fields = 0
    for entry in entries:
        if not entry["context_available"]:
            continue
        if (
            definition["family"] == "strength_aware"
            and entry["resistance_present"]
            and _d(entry.get("resistance_strength")) is None
        ):
            excluded_variant_fields += 1
            continue
        evaluable.append(entry)

    accepted: list[dict[str, Any]] = []
    blocked: list[dict[str, Any]] = []
    for entry in evaluable:
        room = _d(entry.get("resistance_room_pct"))
        resistance_present = bool(
            entry.get("resistance_present")
        )
        block = False
        if resistance_present and room is not None:
            block = room < distance
            if (
                block
                and definition["family"] == "strength_aware"
            ):
                strength = _d(entry.get("resistance_strength"))
                block = (
                    strength is not None
                    and strength_threshold is not None
                    and strength >= strength_threshold
                )
        (blocked if block else accepted).append(entry)

    winner_sample = sum(
        1 for row in evaluable if row["actual_outcome"] == "win"
    )
    loser_sample = sum(
        1 for row in evaluable if row["actual_outcome"] == "loss"
    )
    flat_sample = sum(
        1 for row in evaluable if row["actual_outcome"] == "flat"
    )
    blocked_winners = sum(
        1 for row in blocked if row["actual_outcome"] == "win"
    )
    blocked_losers = sum(
        1 for row in blocked if row["actual_outcome"] == "loss"
    )
    blocked_flats = sum(
        1 for row in blocked if row["actual_outcome"] == "flat"
    )
    accepted_winners = sum(
        1 for row in accepted if row["actual_outcome"] == "win"
    )
    accepted_losers = sum(
        1 for row in accepted if row["actual_outcome"] == "loss"
    )
    accepted_flats = sum(
        1 for row in accepted if row["actual_outcome"] == "flat"
    )

    loss_rate = (
        Decimal(blocked_losers) / Decimal(loser_sample)
        if loser_sample
        else None
    )
    false_rate = (
        Decimal(blocked_winners) / Decimal(winner_sample)
        if winner_sample
        else None
    )
    mean_evaluable = _mean_return(evaluable)
    mean_accepted = _mean_return(accepted)
    mean_blocked = _mean_return(blocked)
    status, status_reasons = _rule_status(
        winner_sample_size=winner_sample,
        loser_sample_size=loser_sample,
        accepted_entries=len(accepted),
        blocked_entries=len(blocked),
        blocked_losers=blocked_losers,
        loss_avoidance_rate=loss_rate,
        false_positive_block_rate=false_rate,
        mean_evaluable=mean_evaluable,
        mean_accepted=mean_accepted,
        mean_blocked=mean_blocked,
    )

    return {
        "variant_id": definition["variant_id"],
        "family": definition["family"],
        "distance_threshold_pct": definition[
            "distance_threshold_pct"
        ],
        "strength_threshold": definition[
            "strength_threshold"
        ],
        "coverage_rate": _rate(
            len(evaluable),
            eligible_entry_universe,
        ),
        "evaluated_entries": len(evaluable),
        "excluded_missing_context": excluded_missing_context,
        "excluded_missing_variant_fields": (
            excluded_variant_fields
        ),
        "accepted_entries": len(accepted),
        "blocked_entries": len(blocked),
        "winner_sample_size": winner_sample,
        "loser_sample_size": loser_sample,
        "flat_sample_size": flat_sample,
        "accepted_winners": accepted_winners,
        "blocked_winners": blocked_winners,
        "accepted_losers": accepted_losers,
        "blocked_losers": blocked_losers,
        "accepted_flats": accepted_flats,
        "blocked_flats": blocked_flats,
        "loss_avoidance_rate": _metric(loss_rate),
        "loss_avoidance_rate_reason": (
            None
            if loss_rate is not None
            else "insufficient_loser_sample"
        ),
        "false_positive_block_rate": _metric(false_rate),
        "false_positive_block_rate_reason": (
            None
            if false_rate is not None
            else "insufficient_winner_sample"
        ),
        "mean_net_return_evaluable": _metric(
            mean_evaluable
        ),
        "mean_net_return_accepted": _metric(mean_accepted),
        "median_net_return_accepted": _metric(
            _median_return(accepted)
        ),
        "mean_net_return_blocked": _metric(mean_blocked),
        "median_net_return_blocked": _metric(
            _median_return(blocked)
        ),
        "rule_evidence_status": status,
        "rule_evidence_reasons": status_reasons,
    }


def _validate_monotonicity(
    variants: list[dict[str, Any]],
) -> dict[str, Any]:
    by_id = {
        str(row["variant_id"]): row
        for row in variants
    }
    checks: list[dict[str, Any]] = []

    previous = -1
    for distance in DISTANCE_THRESHOLDS:
        variant_id = _variant_id("distance_only", distance)
        blocked = int(by_id[variant_id]["blocked_entries"])
        passed = blocked >= previous
        checks.append(
            {
                "check": "distance_only_non_decreasing_blocks",
                "variant_id": variant_id,
                "passed": passed,
            }
        )
        if not passed:
            raise ValueError(
                "Distance-only monotonicity violation at "
                f"{variant_id}"
            )
        previous = blocked

    for distance in DISTANCE_THRESHOLDS:
        previous_strength_blocks: int | None = None
        for strength in STRENGTH_THRESHOLDS:
            variant_id = _variant_id(
                "strength_aware",
                distance,
                strength,
            )
            blocked = int(
                by_id[variant_id]["blocked_entries"]
            )
            passed = (
                previous_strength_blocks is None
                or blocked <= previous_strength_blocks
            )
            checks.append(
                {
                    "check": (
                        "strength_aware_non_increasing_blocks"
                    ),
                    "variant_id": variant_id,
                    "passed": passed,
                }
            )
            if not passed:
                raise ValueError(
                    "Strength-aware monotonicity violation at "
                    f"{variant_id}"
                )
            previous_strength_blocks = blocked

    return {
        "status": "passed",
        "checks_performed": len(checks),
        "failed_checks": 0,
        "checks": checks,
    }


def _coverage_breakdown(
    entries: list[dict[str, Any]],
    key: str,
) -> dict[str, dict[str, Any]]:
    grouped: dict[str, list[dict[str, Any]]] = defaultdict(list)
    for row in entries:
        grouped[str(row.get(key) or "unknown")].append(row)

    output: dict[str, dict[str, Any]] = {}
    for label in sorted(grouped):
        rows = grouped[label]
        covered = sum(
            1 for row in rows if row["context_available"]
        )
        output[label] = {
            "eligible_entries": len(rows),
            "trades_with_resistance_context": covered,
            "excluded_missing_context": len(rows) - covered,
            "coverage_rate": _rate(covered, len(rows)),
        }
    return output


def run_entry_counterfactual_research(
    *,
    observations: Iterable[dict[str, Any]],
    lineage: str,
    source_entry_analysis_run_id: str,
    source_result_fingerprint: str,
) -> dict[str, Any]:
    baseline = get_strategy_baseline(lineage)
    if baseline is None:
        raise ValueError(
            f"No registered strategy baseline for lineage={lineage}"
        )
    if baseline.source != "seed":
        raise ValueError(
            "Entry Counterfactual Research v1 requires a PAPER seed lineage"
        )
    if baseline.lineage != "momentum-day":
        raise ValueError(
            "Entry Counterfactual Research v1 is frozen to momentum-day"
        )

    rows = [
        dict(row)
        for row in observations
        if str(row.get("lineage") or "") == lineage
    ]

    known_outcomes: list[dict[str, Any]] = []
    excluded_missing_outcome = 0
    for row in rows:
        outcome = str(row.get("outcome") or "").lower()
        net_return = _d(row.get("net_return_pct"))
        if outcome not in {"win", "loss", "flat"} or net_return is None:
            excluded_missing_outcome += 1
            continue
        known_outcomes.append(row)

    eligible: list[dict[str, Any]] = []
    excluded_baseline_unverifiable = 0
    excluded_baseline_mismatch = 0
    baseline_audit: list[dict[str, Any]] = []

    for row in known_outcomes:
        semantics = _baseline_semantics(
            observation=row,
            baseline_genome=baseline.genome,
        )
        status = semantics["status"]
        if status == "BASELINE_MATCH":
            eligible.append(row)
        elif status == "BASELINE_MISMATCH":
            excluded_baseline_mismatch += 1
        else:
            excluded_baseline_unverifiable += 1
        baseline_audit.append(
            {
                "trade_learning_outcome_id": str(
                    row.get("id") or ""
                ),
                "status": status,
                "missing_fields": semantics["missing_fields"],
                "mismatched_fields": semantics[
                    "mismatched_fields"
                ],
            }
        )

    entry_rows: list[dict[str, Any]] = []
    for row in eligible:
        context = _entry_resistance_context(row)
        regime = str(
            context.get("primary_regime")
            or (
                (row.get("entry_market_regime") or {}).get(
                    "primary_regime"
                )
                if isinstance(
                    row.get("entry_market_regime"),
                    dict,
                )
                else None
            )
            or "unknown"
        )
        opened_at = _time(row["opened_at"])
        entry_rows.append(
            {
                "trade_learning_outcome_id": str(
                    row.get("id") or ""
                ),
                "closing_trade_id": str(
                    row.get("closing_trade_id") or ""
                ),
                "agent_id": str(row.get("agent_id") or ""),
                "symbol": str(row.get("symbol") or ""),
                "opened_at": opened_at.isoformat(),
                "closed_at": _time(row["closed_at"]).isoformat(),
                "calendar_period": opened_at.strftime("%Y-%m"),
                "primary_regime": regime,
                "actual_outcome": str(
                    row.get("outcome") or ""
                ).lower(),
                "actual_net_return_pct": _metric(
                    _d(row.get("net_return_pct"))
                ),
                **context,
            }
        )

    eligible_count = len(entry_rows)
    context_count = sum(
        1 for row in entry_rows if row["context_available"]
    )
    excluded_missing_context = eligible_count - context_count

    definitions = frozen_variants()
    variant_results = [
        _evaluate_variant(
            definition=definition,
            entries=entry_rows,
            eligible_entry_universe=eligible_count,
            excluded_missing_context=excluded_missing_context,
        )
        for definition in definitions
    ]
    integrity = _validate_monotonicity(variant_results)
    status_counts = Counter(
        str(row["rule_evidence_status"])
        for row in variant_results
    )

    winner_count = sum(
        1 for row in entry_rows if row["actual_outcome"] == "win"
    )
    loser_count = sum(
        1 for row in entry_rows if row["actual_outcome"] == "loss"
    )
    flat_count = sum(
        1 for row in entry_rows if row["actual_outcome"] == "flat"
    )

    if eligible_count <= 0 or context_count <= 0:
        evidence_quality = "insufficient"
    elif all(
        row["rule_evidence_status"]
        == RULE_CANNOT_BE_RELIABLY_EVALUATED
        for row in variant_results
    ):
        evidence_quality = "insufficient"
    else:
        evidence_quality = "weak"

    observation_times = [
        row["opened_at"]
        for row in entry_rows
    ]

    return {
        "analyzer_version": ANALYZER_VERSION,
        "analysis_policy_version": ANALYSIS_POLICY_VERSION,
        "feature_registry_version": FEATURE_REGISTRY_VERSION,
        "strategy_version": baseline.lineage,
        "data_source": "paper",
        "lineage": lineage,
        "symbol": None,
        "observation_start": (
            min(observation_times) if observation_times else None
        ),
        "observation_end": (
            max(observation_times) if observation_times else None
        ),
        "sample_size": eligible_count,
        "winner_count": winner_count,
        "loser_count": loser_count,
        "flat_count": flat_count,
        "features_tested": 3,
        "comparisons_performed": len(variant_results),
        "multiple_comparisons_method": (
            MULTIPLE_COMPARISONS_METHOD
        ),
        "evidence_quality": evidence_quality,
        "source_entry_analysis_run_id": (
            source_entry_analysis_run_id
        ),
        "source_result_fingerprint": (
            source_result_fingerprint
        ),
        "baseline": {
            "lineage": baseline.lineage,
            "source": baseline.source,
            "strategy_type": baseline.strategy_type,
            "genome_fingerprint": _fingerprint(
                baseline.genome
            ),
            "comparison": "all_registered_baseline_genome_fields",
        },
        "universe": {
            "completed_lineage_episodes": len(rows),
            "known_outcome_episodes": len(known_outcomes),
            "excluded_missing_outcome": (
                excluded_missing_outcome
            ),
            "excluded_baseline_unverifiable": (
                excluded_baseline_unverifiable
            ),
            "excluded_baseline_mismatch": (
                excluded_baseline_mismatch
            ),
            "eligible_entry_universe": eligible_count,
            "trades_with_resistance_context": context_count,
            "excluded_missing_context": (
                excluded_missing_context
            ),
            "context_coverage_rate": _rate(
                context_count,
                eligible_count,
            ),
        },
        "coverage_by_symbol": _coverage_breakdown(
            entry_rows,
            "symbol",
        ),
        "coverage_by_calendar_period": _coverage_breakdown(
            entry_rows,
            "calendar_period",
        ),
        "coverage_by_regime": _coverage_breakdown(
            entry_rows,
            "primary_regime",
        ),
        "frozen_grid": {
            "distance_thresholds_pct": [
                _metric(value)
                for value in DISTANCE_THRESHOLDS
            ],
            "strength_thresholds": [
                _metric(value)
                for value in STRENGTH_THRESHOLDS
            ],
            "distance_only_variants": 6,
            "strength_aware_variants": 24,
            "total_variants": 30,
        },
        "baseline_semantics_audit": baseline_audit,
        "entries": entry_rows,
        "variants": variant_results,
        "rule_evidence_status_counts": dict(
            sorted(status_counts.items())
        ),
        "integrity_checks": integrity,
        "authority": {
            "execution_authority": False,
            "paper_mutation_allowed": False,
            "candidate_creation_allowed": False,
            "production_threshold_selection_allowed": False,
            "automatic_experiment_start_allowed": False,
            "promotion_allowed": False,
            "live_execution_allowed": False,
        },
        "next_stage": "learning_decision_layer",
        "warnings": [
            "Entry Counterfactual Research v1 evaluates frozen rules only; it does not rank or select a production threshold.",
            "Rule decisions use point-in-time entry context only. Actual future trade outcomes are used only after accept/block classification for scoring.",
            "The source resistance hypothesis came from selected NO_OPPORTUNITY losses and is diagnostic, not predictive evidence by itself.",
            "Baseline comparability is fail-closed: incomplete or mismatched entry genomes are excluded rather than assumed equivalent.",
            "Coverage bias is reported by symbol, calendar period and available regime; no numeric representativeness threshold is invented in v1.",
            "Rates with absent denominators are null, never zero.",
            "RULE_TESTED_BENEFICIAL is research evidence on the covered PAPER sample, not validation or promotion authority.",
            "No candidate, PAPER mutation, Risk Guard change, historical walk-forward, promotion or LIVE action is started automatically.",
        ],
    }
