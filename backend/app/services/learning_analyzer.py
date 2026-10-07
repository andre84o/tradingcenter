from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime
from decimal import Decimal, InvalidOperation
from hashlib import sha256
import json
from math import sqrt
from statistics import mean, median, stdev
from typing import Any, Iterable

ANALYZER_VERSION = "learning-analyzer-v1.3"
ANALYSIS_POLICY_VERSION = "descriptive-v1"
FEATURE_REGISTRY_VERSION = "decision-features-v1"
MULTIPLE_COMPARISONS_METHOD = "none_v1"
COST_DRAG_ATTRIBUTION_VERSION = "cost-drag-attribution-v1"
FEATURE_EFFECTIVENESS_VERSION = "feature-effectiveness-v1"
FEATURE_EFFECTIVENESS_TARGET = "net_return_pct"


@dataclass(frozen=True)
class FeatureSpec:
    name: str
    path: tuple[str, ...]


FEATURE_REGISTRY: tuple[FeatureSpec, ...] = (
    FeatureSpec("entry_strategy_score", ("entry_strategy_score",)),
    FeatureSpec("entry_confidence", ("entry_confidence",)),
    FeatureSpec(
        "quant_component",
        ("entry_strategy_snapshot", "components", "quant"),
    ),
    FeatureSpec(
        "news_component",
        ("entry_strategy_snapshot", "components", "news"),
    ),
    FeatureSpec(
        "macro_component",
        ("entry_strategy_snapshot", "components", "macro"),
    ),
    FeatureSpec(
        "event_risk",
        ("entry_strategy_snapshot", "event_risk"),
    ),
    FeatureSpec(
        "timeframe_score_1m",
        ("entry_strategy_snapshot", "timeframe_scores", "1"),
    ),
    FeatureSpec(
        "timeframe_score_5m",
        ("entry_strategy_snapshot", "timeframe_scores", "5"),
    ),
    FeatureSpec(
        "timeframe_score_15m",
        ("entry_strategy_snapshot", "timeframe_scores", "15"),
    ),
    FeatureSpec(
        "timeframe_score_60m",
        ("entry_strategy_snapshot", "timeframe_scores", "60"),
    ),
    FeatureSpec(
        "trend_pullback_quality",
        ("entry_strategy_snapshot", "quality_score"),
    ),
    FeatureSpec(
        "trend_pullback_htf_240m",
        ("entry_strategy_snapshot", "higher_timeframe_scores", "240"),
    ),
    FeatureSpec(
        "trend_pullback_htf_1440m",
        ("entry_strategy_snapshot", "higher_timeframe_scores", "1440"),
    ),
    FeatureSpec(
        "support_15m_strength",
        ("entry_strategy_snapshot", "supports", "15", "strength"),
    ),
    FeatureSpec(
        "support_15m_distance_pct",
        ("entry_strategy_snapshot", "supports", "15", "distance_pct"),
    ),
    FeatureSpec(
        "support_60m_strength",
        ("entry_strategy_snapshot", "supports", "60", "strength"),
    ),
    FeatureSpec(
        "support_60m_distance_pct",
        ("entry_strategy_snapshot", "supports", "60", "distance_pct"),
    ),
    FeatureSpec(
        "resistance_room_5m_pct",
        ("entry_strategy_snapshot", "room_to_resistance_pct", "5"),
    ),
    FeatureSpec(
        "resistance_room_15m_pct",
        ("entry_strategy_snapshot", "room_to_resistance_pct", "15"),
    ),
    FeatureSpec(
        "bounce_confirmation_count",
        ("entry_strategy_snapshot", "confirmation_count"),
    ),
)


def _decimal(value: Any) -> Decimal | None:
    if value is None or isinstance(value, bool):
        return None
    try:
        parsed = Decimal(str(value))
    except (InvalidOperation, ValueError, TypeError):
        return None
    if not parsed.is_finite():
        return None
    return parsed


def _path_value(item: dict[str, Any], path: tuple[str, ...]) -> Any:
    current: Any = item
    for key in path:
        if not isinstance(current, dict):
            return None
        current = current.get(key)
    return current


def _iso_month(value: Any) -> str | None:
    if value is None:
        return None
    if isinstance(value, datetime):
        return value.strftime("%Y-%m")
    raw = str(value)
    return raw[:7] if len(raw) >= 7 else None


def _partition_key(item: dict[str, Any]) -> str | None:
    for key in ("analysis_partition", "window_index", "window_id"):
        value = item.get(key)
        if value is not None:
            return str(value)
    return _iso_month(item.get("closed_at"))


def _primary_regime(item: dict[str, Any]) -> str:
    regime = item.get("entry_market_regime") or {}
    if not isinstance(regime, dict):
        return "unknown"
    return str(
        regime.get("primary_regime")
        or regime.get("regime")
        or "unknown"
    )


def _volatility_regime(item: dict[str, Any]) -> str:
    regime = item.get("entry_market_regime") or {}
    if not isinstance(regime, dict):
        return "unknown"
    return str(regime.get("volatility_state") or "unknown")


def _mean_decimal(values: list[Decimal]) -> Decimal | None:
    if not values:
        return None
    return sum(values, Decimal("0")) / Decimal(len(values))


def _sample_stdev(values: list[Decimal]) -> Decimal | None:
    if len(values) < 2:
        return None
    return Decimal(str(stdev([float(value) for value in values])))


def _effect_size(
    winner_values: list[Decimal],
    loser_values: list[Decimal],
) -> Decimal | None:
    if len(winner_values) < 2 or len(loser_values) < 2:
        return None
    winner_sd = _sample_stdev(winner_values)
    loser_sd = _sample_stdev(loser_values)
    if winner_sd is None or loser_sd is None:
        return None
    denominator = len(winner_values) + len(loser_values) - 2
    if denominator <= 0:
        return None
    pooled_variance = (
        Decimal(len(winner_values) - 1) * winner_sd * winner_sd
        + Decimal(len(loser_values) - 1) * loser_sd * loser_sd
    ) / Decimal(denominator)
    if pooled_variance <= 0:
        return None
    pooled_sd = Decimal(str(sqrt(float(pooled_variance))))
    if pooled_sd <= 0:
        return None
    winner_mean = _mean_decimal(winner_values)
    loser_mean = _mean_decimal(loser_values)
    assert winner_mean is not None and loser_mean is not None
    return (winner_mean - loser_mean) / pooled_sd


def _direction(
    winner_mean: Decimal | None,
    loser_mean: Decimal | None,
) -> str | None:
    if winner_mean is None or loser_mean is None:
        return None
    if winner_mean > loser_mean:
        return "higher_in_wins"
    if winner_mean < loser_mean:
        return "lower_in_wins"
    return "equal"


def _direction_consistency(
    observations: list[dict[str, Any]],
    spec: FeatureSpec,
    global_direction: str | None,
) -> tuple[Decimal | None, int]:
    if global_direction not in {"higher_in_wins", "lower_in_wins"}:
        return None, 0

    grouped: dict[str, dict[str, list[Decimal]]] = {}
    for item in observations:
        partition = _partition_key(item)
        outcome = str(item.get("outcome") or "").lower()
        value = _decimal(_path_value(item, spec.path))
        if partition is None or outcome not in {"win", "loss"} or value is None:
            continue
        grouped.setdefault(partition, {"win": [], "loss": []})[outcome].append(
            value
        )

    comparable = 0
    matching = 0
    for cohorts in grouped.values():
        winner_mean = _mean_decimal(cohorts["win"])
        loser_mean = _mean_decimal(cohorts["loss"])
        local_direction = _direction(winner_mean, loser_mean)
        if local_direction not in {"higher_in_wins", "lower_in_wins"}:
            continue
        comparable += 1
        if local_direction == global_direction:
            matching += 1

    if comparable == 0:
        return None, 0
    return Decimal(matching) / Decimal(comparable), comparable


def _rank_values(values: list[Decimal]) -> list[float]:
    indexed = sorted(
        enumerate(values),
        key=lambda item: item[1],
    )
    ranks = [0.0] * len(values)
    cursor = 0
    while cursor < len(indexed):
        end = cursor + 1
        while (
            end < len(indexed)
            and indexed[end][1] == indexed[cursor][1]
        ):
            end += 1
        average_rank = (
            (cursor + 1) + end
        ) / 2.0
        for index in range(cursor, end):
            ranks[indexed[index][0]] = average_rank
        cursor = end
    return ranks


def _pearson(
    left: list[float],
    right: list[float],
) -> Decimal | None:
    if len(left) != len(right) or len(left) < 3:
        return None
    left_mean = mean(left)
    right_mean = mean(right)
    numerator = sum(
        (x - left_mean) * (y - right_mean)
        for x, y in zip(left, right)
    )
    left_ss = sum(
        (x - left_mean) ** 2
        for x in left
    )
    right_ss = sum(
        (y - right_mean) ** 2
        for y in right
    )
    if left_ss <= 0 or right_ss <= 0:
        return None
    correlation = numerator / sqrt(left_ss * right_ss)
    return Decimal(str(max(-1.0, min(1.0, correlation))))


def _spearman(
    feature_values: list[Decimal],
    target_values: list[Decimal],
) -> Decimal | None:
    if (
        len(feature_values) != len(target_values)
        or len(feature_values) < 3
    ):
        return None
    return _pearson(
        _rank_values(feature_values),
        _rank_values(target_values),
    )


def _sign_consistency(
    values: list[Decimal],
    reference: Decimal | None,
) -> Decimal | None:
    if reference is None or reference == 0 or not values:
        return None
    comparable = [
        value
        for value in values
        if value != 0
    ]
    if len(comparable) < 2:
        return None
    matching = sum(
        1
        for value in comparable
        if (value > 0) == (reference > 0)
    )
    return Decimal(matching) / Decimal(len(comparable))


def _feature_effectiveness(
    observations: list[dict[str, Any]],
    spec: FeatureSpec,
) -> dict[str, Any]:
    pairs: list[tuple[dict[str, Any], Decimal, Decimal]] = []
    for item in observations:
        feature_value = _decimal(
            _path_value(item, spec.path)
        )
        target_value = _decimal(
            item.get(FEATURE_EFFECTIVENESS_TARGET)
        )
        if feature_value is None or target_value is None:
            continue
        pairs.append(
            (item, feature_value, target_value)
        )

    feature_values = [
        feature
        for _, feature, _ in pairs
    ]
    target_values = [
        target
        for _, _, target in pairs
    ]
    global_ic = _spearman(
        feature_values,
        target_values,
    )

    partition_groups: dict[
        str,
        list[tuple[Decimal, Decimal]],
    ] = {}
    regime_groups: dict[
        str,
        list[tuple[Decimal, Decimal]],
    ] = {}
    symbol_groups: dict[
        str,
        list[tuple[Decimal, Decimal]],
    ] = {}

    for item, feature, target in pairs:
        partition = _partition_key(item)
        if partition is not None:
            partition_groups.setdefault(
                partition,
                [],
            ).append((feature, target))
        regime_groups.setdefault(
            _primary_regime(item),
            [],
        ).append((feature, target))
        item_symbol = str(
            item.get("symbol")
            or item.get("entry_symbol")
            or "unknown"
        )
        symbol_groups.setdefault(
            item_symbol,
            [],
        ).append((feature, target))

    def group_ics(
        groups: dict[
            str,
            list[tuple[Decimal, Decimal]],
        ],
    ) -> dict[str, Decimal]:
        result: dict[str, Decimal] = {}
        for key, rows in groups.items():
            ic = _spearman(
                [row[0] for row in rows],
                [row[1] for row in rows],
            )
            if ic is not None:
                result[key] = ic
        return result

    partition_ics = group_ics(partition_groups)
    regime_ics = group_ics(regime_groups)
    symbol_ics = group_ics(symbol_groups)
    partition_values = list(partition_ics.values())
    ic_mean = _mean_decimal(partition_values)
    ic_std = _sample_stdev(partition_values)
    icir = (
        ic_mean / ic_std
        if (
            ic_mean is not None
            and ic_std is not None
            and ic_std > 0
        )
        else None
    )

    median_positive_rate = None
    median_sample_count = 0
    if global_ic is not None and pairs:
        feature_median = Decimal(
            str(median([float(value) for value in feature_values]))
        )
        favorable = [
            target
            for _, feature, target in pairs
            if (
                feature >= feature_median
                if global_ic >= 0
                else feature <= feature_median
            )
        ]
        median_sample_count = len(favorable)
        if favorable:
            positives = sum(
                1
                for target in favorable
                if target > 0
            )
            median_positive_rate = (
                Decimal(positives)
                / Decimal(len(favorable))
                * Decimal("100")
            )

    return {
        "version": FEATURE_EFFECTIVENESS_VERSION,
        "status": (
            "available"
            if global_ic is not None
            else "insufficient_data"
        ),
        "target": FEATURE_EFFECTIVENESS_TARGET,
        "sample_count": len(pairs),
        "coverage_pct": (
            _metric(
                Decimal(len(pairs))
                / Decimal(len(observations))
                * Decimal("100")
            )
            if observations
            else None
        ),
        "rank_ic": _metric(global_ic),
        "partition_ic_mean": _metric(ic_mean),
        "partition_ic_std": _metric(ic_std),
        "icir": _metric(icir),
        "partition_ic_count": len(partition_ics),
        "partition_sign_consistency": _metric(
            _sign_consistency(
                partition_values,
                global_ic,
            )
        ),
        "regime_ic_count": len(regime_ics),
        "regime_sign_consistency": _metric(
            _sign_consistency(
                list(regime_ics.values()),
                global_ic,
            )
        ),
        "symbol_ic_count": len(symbol_ics),
        "cross_symbol_sign_consistency": _metric(
            _sign_consistency(
                list(symbol_ics.values()),
                global_ic,
            )
        ),
        "median_split_positive_return_rate_pct": _metric(
            median_positive_rate
        ),
        "median_split_sample_count": median_sample_count,
        "decay_half_life": None,
        "decay_status": "not_estimated_v1",
        "descriptive_only": True,
        "automatic_feature_selection": False,
        "execution_authority": False,
        "risk_guard_mutation_allowed": False,
        "paper_mutation_allowed": False,
        "live_authority": False,
    }


def _metric(value: Decimal | None) -> str | None:
    if value is None:
        return None
    return str(value.quantize(Decimal("0.00000001")))


def _strategy_version(observations: list[dict[str, Any]]) -> str:
    versions: set[str] = set()
    genomes: list[dict[str, Any]] = []
    for item in observations:
        explicit = item.get("strategy_version")
        if explicit:
            versions.add(str(explicit))
        genome = item.get("entry_genome") or {}
        if isinstance(genome, dict) and genome:
            genomes.append(genome)
            for key in ("version", "strategy_type", "lineage"):
                if genome.get(key):
                    versions.add(str(genome[key]))
                    break
    if len(versions) == 1:
        return next(iter(versions))
    if len(versions) > 1:
        return "mixed:" + ",".join(sorted(versions))
    if genomes:
        payload = json.dumps(genomes, sort_keys=True, default=str)
        return "genome-sha256:" + sha256(payload.encode()).hexdigest()[:16]
    return "unknown"


def _regime_summaries(
    observations: list[dict[str, Any]],
) -> list[dict[str, Any]]:
    groups: dict[tuple[str, str], list[dict[str, Any]]] = {}
    for item in observations:
        key = (_primary_regime(item), _volatility_regime(item))
        groups.setdefault(key, []).append(item)

    rows: list[dict[str, Any]] = []
    for (regime, volatility), items in sorted(groups.items()):
        wins = sum(1 for item in items if item.get("outcome") == "win")
        losses = sum(1 for item in items if item.get("outcome") == "loss")
        flats = len(items) - wins - losses
        returns = [
            value
            for item in items
            if (value := _decimal(item.get("net_return_pct"))) is not None
        ]
        mfe = [
            value
            for item in items
            if (value := _decimal(item.get("mfe_pct"))) is not None
        ]
        mae = [
            value
            for item in items
            if (value := _decimal(item.get("mae_pct"))) is not None
        ]
        attributed = [
            item
            for item in items
            if bool(item.get("return_attribution_available"))
        ]
        raw_returns = [
            value
            for item in attributed
            if (
                value := _decimal(item.get("raw_return_pct"))
            )
            is not None
        ]
        benchmark_returns = [
            value
            for item in attributed
            if (
                value := _decimal(
                    item.get("benchmark_return_pct")
                )
            )
            is not None
        ]
        excess_returns = [
            value
            for item in attributed
            if (
                value := _decimal(item.get("excess_return_pct"))
            )
            is not None
        ]
        cost_attributed = [
            item
            for item in items
            if bool(item.get("cost_drag_attribution_available"))
            and (
                item.get("cost_drag_attribution_version")
                == COST_DRAG_ATTRIBUTION_VERSION
            )
        ]
        market_reference_returns = [
            value
            for item in cost_attributed
            if (
                value := _decimal(
                    item.get("market_reference_return_pct")
                )
            )
            is not None
        ]
        slippage_drags = [
            value
            for item in cost_attributed
            if (
                value := _decimal(item.get("slippage_drag_pct"))
            )
            is not None
        ]
        fee_drags = [
            value
            for item in cost_attributed
            if (
                value := _decimal(item.get("fee_drag_pct"))
            )
            is not None
        ]
        ai_drags = [
            value
            for item in cost_attributed
            if (
                value := _decimal(item.get("ai_drag_pct"))
            )
            is not None
        ]
        economic_returns = [
            value
            for item in cost_attributed
            if (
                value := _decimal(item.get("economic_return_pct"))
            )
            is not None
        ]
        total_frictions = [
            value
            for item in cost_attributed
            if (
                value := _decimal(item.get("total_friction_pct"))
            )
            is not None
        ]
        rows.append(
            {
                "primary_regime": regime,
                "volatility_state": volatility,
                "samples": len(items),
                "wins": wins,
                "losses": losses,
                "flats": flats,
                "win_rate_pct": (
                    _metric(
                        Decimal(wins) / Decimal(wins + losses) * Decimal("100")
                    )
                    if wins + losses
                    else None
                ),
                "mean_return_pct": _metric(_mean_decimal(returns)),
                "mean_raw_return_pct": _metric(
                    _mean_decimal(raw_returns)
                ),
                "mean_benchmark_return_pct": _metric(
                    _mean_decimal(benchmark_returns)
                ),
                "mean_excess_return_pct": _metric(
                    _mean_decimal(excess_returns)
                ),
                "return_attribution_samples": len(attributed),
                "cost_drag_attribution_samples": len(cost_attributed),
                "mean_market_reference_return_pct": _metric(
                    _mean_decimal(market_reference_returns)
                ),
                "mean_slippage_drag_pct": _metric(
                    _mean_decimal(slippage_drags)
                ),
                "mean_fee_drag_pct": _metric(
                    _mean_decimal(fee_drags)
                ),
                "mean_ai_drag_pct": _metric(
                    _mean_decimal(ai_drags)
                ),
                "mean_economic_return_pct": _metric(
                    _mean_decimal(economic_returns)
                ),
                "mean_total_friction_pct": _metric(
                    _mean_decimal(total_frictions)
                ),
                "mean_mfe_pct": _metric(_mean_decimal(mfe)),
                "mean_mae_pct": _metric(_mean_decimal(mae)),
            }
        )
    return rows


def _return_attribution_summary(
    rows: list[dict[str, Any]],
) -> dict[str, Any]:
    attributed = [
        item
        for item in rows
        if bool(item.get("return_attribution_available"))
        and _decimal(item.get("benchmark_return_pct")) is not None
        and _decimal(item.get("excess_return_pct")) is not None
    ]
    raw_returns = [
        value
        for item in attributed
        if (
            value := _decimal(item.get("raw_return_pct"))
        )
        is not None
    ]
    net_returns = [
        value
        for item in attributed
        if (
            value := _decimal(item.get("net_return_pct"))
        )
        is not None
    ]
    benchmark_returns = [
        value
        for item in attributed
        if (
            value := _decimal(item.get("benchmark_return_pct"))
        )
        is not None
    ]
    excess_returns = [
        value
        for item in attributed
        if (
            value := _decimal(item.get("excess_return_pct"))
        )
        is not None
    ]
    positive_excess = sum(
        1 for value in excess_returns if value > 0
    )
    versions = sorted(
        {
            str(item.get("return_attribution_version"))
            for item in attributed
            if item.get("return_attribution_version")
        }
    )
    return {
        "descriptive_only": True,
        "semantics": (
            "raw=weighted_execution_price_return_before_explicit_fees;"
            "benchmark=passive_market_return_over_observable_1m_episode_path;"
            "excess=net_return_minus_benchmark"
        ),
        "sample_count": len(rows),
        "available_count": len(attributed),
        "coverage_pct": (
            _metric(
                Decimal(len(attributed))
                / Decimal(len(rows))
                * Decimal("100")
            )
            if rows
            else None
        ),
        "mean_raw_return_pct": _metric(
            _mean_decimal(raw_returns)
        ),
        "mean_net_return_pct": _metric(
            _mean_decimal(net_returns)
        ),
        "mean_benchmark_return_pct": _metric(
            _mean_decimal(benchmark_returns)
        ),
        "mean_excess_return_pct": _metric(
            _mean_decimal(excess_returns)
        ),
        "positive_excess_count": positive_excess,
        "positive_excess_rate_pct": (
            _metric(
                Decimal(positive_excess)
                / Decimal(len(excess_returns))
                * Decimal("100")
            )
            if excess_returns
            else None
        ),
        "versions": versions,
    }


def _cost_drag_attribution_summary(
    rows: list[dict[str, Any]],
) -> dict[str, Any]:
    attributed = [
        item
        for item in rows
        if bool(item.get("cost_drag_attribution_available"))
        and (
            item.get("cost_drag_attribution_version")
            == COST_DRAG_ATTRIBUTION_VERSION
        )
        and _decimal(item.get("market_reference_return_pct")) is not None
        and _decimal(item.get("slippage_drag_pct")) is not None
        and _decimal(item.get("fee_drag_pct")) is not None
        and _decimal(item.get("ai_drag_pct")) is not None
        and _decimal(item.get("economic_return_pct")) is not None
        and _decimal(item.get("total_friction_pct")) is not None
    ]

    def values(name: str) -> list[Decimal]:
        return [
            value
            for item in attributed
            if (value := _decimal(item.get(name))) is not None
        ]

    market_reference = values("market_reference_return_pct")
    slippage_drag = values("slippage_drag_pct")
    fee_drag = values("fee_drag_pct")
    ai_drag = values("ai_drag_pct")
    economic_return = values("economic_return_pct")
    total_friction = values("total_friction_pct")

    return {
        "version": COST_DRAG_ATTRIBUTION_VERSION,
        "descriptive_only": True,
        "feature_registry_input": False,
        "execution_authority": False,
        "semantics": (
            "market_reference=reconstructed_pre_slippage_execution_market_return;"
            "slippage_drag=market_reference_minus_raw_return;"
            "fee_drag=raw_return_minus_net_return;"
            "ai_drag=net_return_minus_economic_return;"
            "total_friction=market_reference_minus_economic_return"
        ),
        "sample_count": len(rows),
        "available_count": len(attributed),
        "coverage_pct": (
            _metric(
                Decimal(len(attributed))
                / Decimal(len(rows))
                * Decimal("100")
            )
            if rows
            else None
        ),
        "mean_market_reference_return_pct": _metric(
            _mean_decimal(market_reference)
        ),
        "mean_slippage_drag_pct": _metric(
            _mean_decimal(slippage_drag)
        ),
        "mean_fee_drag_pct": _metric(_mean_decimal(fee_drag)),
        "mean_ai_drag_pct": _metric(_mean_decimal(ai_drag)),
        "mean_economic_return_pct": _metric(
            _mean_decimal(economic_return)
        ),
        "mean_total_friction_pct": _metric(
            _mean_decimal(total_friction)
        ),
    }


def analyze_learning_observations(
    observations: Iterable[dict[str, Any]],
    *,
    data_source: str,
    lineage: str | None = None,
    symbol: str | None = None,
) -> dict[str, Any]:
    if data_source not in {
        "historical_discovery",
        "historical_validation",
        "paper",
    }:
        raise ValueError(f"Unsupported data_source={data_source}")

    rows = [dict(item) for item in observations]
    wins = [item for item in rows if str(item.get("outcome")).lower() == "win"]
    losses = [
        item for item in rows if str(item.get("outcome")).lower() == "loss"
    ]

    findings: list[dict[str, Any]] = []
    comparisons_performed = 0
    for spec in FEATURE_REGISTRY:
        winner_values = [
            value
            for item in wins
            if (value := _decimal(_path_value(item, spec.path))) is not None
        ]
        loser_values = [
            value
            for item in losses
            if (value := _decimal(_path_value(item, spec.path))) is not None
        ]
        winner_mean = _mean_decimal(winner_values)
        loser_mean = _mean_decimal(loser_values)
        comparable = bool(winner_values and loser_values)
        if comparable:
            comparisons_performed += 1
        direction = _direction(winner_mean, loser_mean)
        consistency, partitions = _direction_consistency(
            rows,
            spec,
            direction,
        )
        effectiveness = _feature_effectiveness(
            rows,
            spec,
        )
        finding = {
            "feature": spec.name,
            "status": "unscored" if comparable else "no_data",
            "winner_samples": len(winner_values),
            "loser_samples": len(loser_values),
            "winner_mean": _metric(winner_mean),
            "loser_mean": _metric(loser_mean),
            "mean_difference": _metric(
                (
                    winner_mean - loser_mean
                    if winner_mean is not None and loser_mean is not None
                    else None
                )
            ),
            "effect_size": _metric(
                _effect_size(winner_values, loser_values)
            ),
            "direction": direction,
            "direction_consistency": _metric(consistency),
            "partitions_observed": partitions,
            "effectiveness": effectiveness,
        }
        findings.append(finding)

    effectiveness_rows = [
        finding["effectiveness"]
        for finding in findings
        if isinstance(finding.get("effectiveness"), dict)
    ]
    feature_effectiveness_summary = {
        "version": FEATURE_EFFECTIVENESS_VERSION,
        "target": FEATURE_EFFECTIVENESS_TARGET,
        "features_with_rank_ic": sum(
            1
            for item in effectiveness_rows
            if item.get("rank_ic") is not None
        ),
        "features_with_icir": sum(
            1
            for item in effectiveness_rows
            if item.get("icir") is not None
        ),
        "descriptive_only": True,
        "automatic_feature_selection": False,
        "execution_authority": False,
        "risk_guard_mutation_allowed": False,
        "paper_mutation_allowed": False,
        "live_authority": False,
    }

    regimes = _regime_summaries(rows)
    failure_modes = [
        {
            "type": "negative_regime_performance",
            **item,
        }
        for item in regimes
        if (
            (mean_return := _decimal(item.get("mean_return_pct"))) is not None
            and mean_return < 0
            and int(item["losses"]) > int(item["wins"])
        )
    ]

    partitions = {
        value
        for item in rows
        if (value := _partition_key(item)) is not None
    }
    primary_regimes = sorted({_primary_regime(item) for item in rows})
    volatility_regimes = sorted({_volatility_regime(item) for item in rows})

    observation_times = [
        item.get("closed_at") or item.get("opened_at")
        for item in rows
        if item.get("closed_at") or item.get("opened_at")
    ]
    observation_start = min(observation_times, key=str) if observation_times else None
    observation_end = max(observation_times, key=str) if observation_times else None

    evidence_quality = (
        "insufficient"
        if not rows or not wins or not losses or comparisons_performed == 0
        else "weak"
    )
    warnings = [
        "Feature comparisons are descriptive only in analysis-policy descriptive-v1.",
        "Feature Effectiveness v1 reports rank IC/ICIR and stability metrics but does not select, mutate or promote features.",
        "Decay half-life is intentionally not estimated in v1 because the current Learning Analyzer input is trade-level rather than fixed forward-horizon factor data.",
        "No multiple-comparisons correction is applied in v1.",
        "medium/strong evidence is intentionally reserved for later cross-run validation policy.",
    ]

    return {
        "analyzer_version": ANALYZER_VERSION,
        "analysis_policy_version": ANALYSIS_POLICY_VERSION,
        "feature_registry_version": FEATURE_REGISTRY_VERSION,
        "strategy_version": _strategy_version(rows),
        "data_source": data_source,
        "lineage": lineage,
        "symbol": symbol,
        "observation_start": (
            observation_start.isoformat()
            if isinstance(observation_start, datetime)
            else observation_start
        ),
        "observation_end": (
            observation_end.isoformat()
            if isinstance(observation_end, datetime)
            else observation_end
        ),
        "sample_size": len(rows),
        "winner_count": len(wins),
        "loser_count": len(losses),
        "flat_count": len(rows) - len(wins) - len(losses),
        "windows_observed": len(partitions),
        "regimes_observed": primary_regimes,
        "volatility_regimes_observed": volatility_regimes,
        "features_tested": len(FEATURE_REGISTRY),
        "comparisons_performed": comparisons_performed,
        "features_with_signal": 0,
        "features_with_strong_signal": 0,
        "multiple_comparisons_method": MULTIPLE_COMPARISONS_METHOD,
        "multiple_comparisons_warning": comparisons_performed > 1,
        "evidence_quality": evidence_quality,
        "feature_findings": findings,
        "feature_effectiveness": feature_effectiveness_summary,
        "return_attribution": _return_attribution_summary(rows),
        "cost_drag_attribution": _cost_drag_attribution_summary(rows),
        "regime_summaries": regimes,
        "failure_modes": failure_modes,
        "positive_patterns": [],
        "warnings": warnings,
    }
