from dataclasses import dataclass
from decimal import Decimal
from typing import Any

from app.domain.models import TradeAction

ZERO = Decimal("0")
ONE = Decimal("1")
ONE_HUNDRED = Decimal("100")


@dataclass(frozen=True)
class StrategyDefinition:
    strategy_type: str
    description: str
    required_timeframes: tuple[int, ...]
    research_only: bool


@dataclass(frozen=True)
class StrategySignal:
    action: TradeAction
    confidence: Decimal
    score: Decimal
    rationale: str
    snapshot: dict[str, Any]


WEIGHTED_SIGNAL_V1 = StrategyDefinition(
    strategy_type="weighted_signal_v1",
    description=(
        "Existing weighted Quant/News/Macro strategy used by the PAPER colony."
    ),
    required_timeframes=(),
    research_only=False,
)

TREND_PULLBACK_V1 = StrategyDefinition(
    strategy_type="trend_pullback_v1",
    description=(
        "Long-only deterministic trend pullback into strong support with "
        "local resistance room and short-horizon bounce confirmation."
    ),
    required_timeframes=(1, 5, 15, 60, 240, 1440),
    research_only=True,
)

STRATEGY_REGISTRY: dict[str, StrategyDefinition] = {
    WEIGHTED_SIGNAL_V1.strategy_type: WEIGHTED_SIGNAL_V1,
    TREND_PULLBACK_V1.strategy_type: TREND_PULLBACK_V1,
}


TREND_PULLBACK_RESEARCH_GENOME: dict[str, Any] = {
    "lineage": "trend-pullback-v1",
    "strategy_type": "trend_pullback_v1",
    "trading_style": "day",
    "timeframe_weights": {
        "1": 0.10,
        "5": 0.20,
        "15": 0.35,
        "60": 0.35,
        "240": 0.0,
        "1440": 0.0,
    },
    "weights": {
        "quant": 1.0,
        "news": 0.0,
        "macro": 0.0,
        "chief": 0.0,
    },
    "entry_threshold": 0.60,
    "exit_threshold": 0.25,
    "min_confidence": 0.55,
    "risk_per_trade_pct": 0.005,
    "max_position_pct": 0.12,
    "stop_loss_pct": 0.015,
    "take_profit_rr": 2.0,
    "max_drawdown_pct": 0.10,
    "cooldown_minutes": 60,
    "trend_pullback": {
        "higher_timeframes": [240, 1440],
        "min_higher_timeframe_score": 0.05,
        "exit_higher_timeframe_score": -0.10,
        "support_timeframes": [15, 60],
        "min_support_strength": 70.0,
        "max_support_distance_pct": 1.0,
        "min_support_confirmations": 1,
        "room_timeframes": [5, 15],
        "min_room_to_resistance_pct": 1.0,
        "min_1m_confirmations": 2,
        "min_5m_confirmations": 1,
        "min_total_bounce_confirmations": 3,
    },
}

RESEARCH_STRATEGY_GENOMES: list[dict[str, Any]] = [
    TREND_PULLBACK_RESEARCH_GENOME,
]


def _d(value: Any, default: str = "0") -> Decimal:
    try:
        return Decimal(str(value))
    except Exception:
        return Decimal(default)


def _clip(value: Decimal) -> Decimal:
    return max(-ONE, min(ONE, value))


def strategy_type_for_genome(genome: dict[str, Any]) -> str:
    value = str(
        genome.get("strategy_type") or WEIGHTED_SIGNAL_V1.strategy_type
    ).strip()
    return value or WEIGHTED_SIGNAL_V1.strategy_type


def get_strategy_definition(
    genome_or_type: dict[str, Any] | str,
) -> StrategyDefinition:
    strategy_type = (
        strategy_type_for_genome(genome_or_type)
        if isinstance(genome_or_type, dict)
        else str(genome_or_type).strip()
    )
    try:
        return STRATEGY_REGISTRY[strategy_type]
    except KeyError as exc:
        raise ValueError(
            f"Unknown strategy_type: {strategy_type}"
        ) from exc


def get_research_strategy_genome(
    lineage: str,
) -> dict[str, Any] | None:
    normalized = lineage.strip().lower()
    for genome in RESEARCH_STRATEGY_GENOMES:
        if str(genome.get("lineage") or "").lower() == normalized:
            return genome
    return None


def scoring_timeframes_for_genome(
    genome: dict[str, Any],
) -> tuple[int, ...]:
    weights = genome.get("timeframe_weights") or {}
    values = sorted(
        {
            int(interval)
            for interval, weight in weights.items()
            if _d(weight) > ZERO
        }
    )
    return tuple(values)


def required_timeframes_for_genome(
    genome: dict[str, Any],
) -> tuple[int, ...]:
    definition = get_strategy_definition(genome)
    return tuple(
        sorted(
            set(scoring_timeframes_for_genome(genome))
            | set(definition.required_timeframes)
        )
    )


def reference_price_from_snapshots(
    snapshots: dict[Any, dict[str, Any]],
) -> Decimal:
    for interval in (1, 5, 15, 60, 240, 1440):
        snapshot = _snapshot(snapshots, interval)
        price = _d(snapshot.get("close_price"))
        if price > ZERO:
            return price
    return ZERO


def _snapshot(
    snapshots: dict[Any, dict[str, Any]],
    interval: int,
) -> dict[str, Any]:
    value = snapshots.get(interval)
    if not isinstance(value, dict):
        value = snapshots.get(str(interval))
    return value if isinstance(value, dict) else {}


def _level_candidates(
    *,
    snapshot: dict[str, Any],
    current_price: Decimal,
    side: str,
    min_strength: Decimal = ZERO,
) -> list[dict[str, Decimal]]:
    # Market-structure lists were classified relative to each timeframe close.
    # At decision time combine both lists and reclassify every absolute level
    # against the actual decision price. Otherwise an old resistance that price
    # has reclaimed could never become support, and vice versa.
    raw_levels: list[dict[str, Any]] = []
    for key in ("support_levels", "resistance_levels"):
        values = snapshot.get(key) or []
        if isinstance(values, list):
            raw_levels.extend(
                item
                for item in values
                if isinstance(item, dict)
            )

    if not raw_levels:
        for prefix in (
            "nearest_support",
            "nearest_resistance",
        ):
            price = snapshot.get(prefix)
            if price is None:
                continue
            raw_levels.append(
                {
                    "price": price,
                    "strength": snapshot.get(
                        f"{prefix}_strength"
                    ),
                }
            )

    candidates: list[dict[str, Decimal]] = []
    seen_prices: set[Decimal] = set()
    for raw in raw_levels:
        price = _d(raw.get("price"))
        strength = _d(raw.get("strength"))
        if (
            price <= ZERO
            or price in seen_prices
            or strength < min_strength
        ):
            continue
        seen_prices.add(price)

        if side == "support":
            if price > current_price:
                continue
        elif side == "resistance":
            if price <= current_price:
                continue
        else:
            raise ValueError(
                f"Unsupported market-structure side: {side}"
            )

        distance = (
            abs(current_price - price)
            / current_price
            * ONE_HUNDRED
        )
        candidates.append(
            {
                "price": price,
                "strength": strength,
                "distance_pct": distance,
            }
        )

    return sorted(
        candidates,
        key=lambda item: item["distance_pct"],
    )


def _trend_pullback_signal(
    *,
    genome: dict[str, Any],
    snapshots: dict[Any, dict[str, Any]],
    current_price: Decimal,
) -> StrategySignal:
    params = genome.get("trend_pullback") or {}

    higher_timeframes = tuple(
        int(value)
        for value in params.get(
            "higher_timeframes",
            (240, 1440),
        )
    )
    min_htf_score = _d(
        params.get("min_higher_timeframe_score"),
        "0.05",
    )
    exit_htf_score = _d(
        params.get("exit_higher_timeframe_score"),
        "-0.10",
    )

    htf_scores: dict[str, Decimal] = {}
    for interval in higher_timeframes:
        snapshot = _snapshot(snapshots, interval)
        if not snapshot:
            return StrategySignal(
                action=TradeAction.HOLD,
                confidence=ZERO,
                score=ZERO,
                rationale=(
                    f"trend_pullback missing {interval}m higher-timeframe context"
                ),
                snapshot={
                    "strategy_type": "trend_pullback_v1",
                    "entry_allowed": False,
                    "failed_gate": "missing_higher_timeframe_context",
                    "missing_timeframe": interval,
                },
            )
        htf_scores[str(interval)] = _clip(
            _d(snapshot.get("score"))
        )

    htf_values = list(htf_scores.values())
    htf_average = (
        sum(htf_values, ZERO) / Decimal(len(htf_values))
        if htf_values
        else ZERO
    )

    if (
        htf_values
        and max(htf_values) <= exit_htf_score
    ):
        confidence = min(ONE, abs(htf_average))
        return StrategySignal(
            action=TradeAction.SELL,
            confidence=confidence,
            score=-confidence,
            rationale=(
                "trend_pullback higher-timeframe trend invalidated"
            ),
            snapshot={
                "strategy_type": "trend_pullback_v1",
                "entry_allowed": False,
                "exit_signal": "higher_timeframe_invalidation",
                "higher_timeframe_scores": {
                    key: float(value)
                    for key, value in htf_scores.items()
                },
            },
        )

    trend_allowed = all(
        value >= min_htf_score
        for value in htf_values
    )
    if not trend_allowed:
        return StrategySignal(
            action=TradeAction.HOLD,
            confidence=ZERO,
            score=ZERO,
            rationale=(
                "trend_pullback waiting for higher-timeframe trend permission"
            ),
            snapshot={
                "strategy_type": "trend_pullback_v1",
                "entry_allowed": False,
                "failed_gate": "higher_timeframe_trend",
                "higher_timeframe_scores": {
                    key: float(value)
                    for key, value in htf_scores.items()
                },
                "min_higher_timeframe_score": float(
                    min_htf_score
                ),
            },
        )

    support_timeframes = tuple(
        int(value)
        for value in params.get(
            "support_timeframes",
            (15, 60),
        )
    )
    min_support_strength = _d(
        params.get("min_support_strength"),
        "70",
    )
    max_support_distance = _d(
        params.get("max_support_distance_pct"),
        "1.0",
    )
    min_support_confirmations = int(
        params.get("min_support_confirmations", 1)
    )

    supports: dict[str, dict[str, float] | None] = {}
    support_matches = 0
    best_support_quality = ZERO

    for interval in support_timeframes:
        candidates = _level_candidates(
            snapshot=_snapshot(snapshots, interval),
            current_price=current_price,
            side="support",
            min_strength=min_support_strength,
        )
        nearest = candidates[0] if candidates else None
        if nearest is None:
            supports[str(interval)] = None
            continue

        supports[str(interval)] = {
            "price": float(nearest["price"]),
            "strength": float(nearest["strength"]),
            "distance_pct": float(nearest["distance_pct"]),
        }
        if nearest["distance_pct"] <= max_support_distance:
            support_matches += 1
            proximity_quality = (
                ONE
                - min(
                    ONE,
                    nearest["distance_pct"]
                    / max(max_support_distance, Decimal("0.0001")),
                )
            )
            strength_quality = min(
                ONE,
                nearest["strength"] / ONE_HUNDRED,
            )
            best_support_quality = max(
                best_support_quality,
                (
                    proximity_quality
                    + strength_quality
                )
                / Decimal("2"),
            )

    if support_matches < min_support_confirmations:
        return StrategySignal(
            action=TradeAction.HOLD,
            confidence=ZERO,
            score=ZERO,
            rationale=(
                "trend_pullback waiting for pullback into strong support"
            ),
            snapshot={
                "strategy_type": "trend_pullback_v1",
                "entry_allowed": False,
                "failed_gate": "strong_support_pullback",
                "supports": supports,
                "support_matches": support_matches,
                "min_support_confirmations": min_support_confirmations,
                "max_support_distance_pct": float(
                    max_support_distance
                ),
            },
        )

    room_timeframes = tuple(
        int(value)
        for value in params.get(
            "room_timeframes",
            (5, 15),
        )
    )
    min_room = _d(
        params.get("min_room_to_resistance_pct"),
        "1.0",
    )
    rooms: dict[str, float | None] = {}
    room_values: list[Decimal] = []

    for interval in room_timeframes:
        candidates = _level_candidates(
            snapshot=_snapshot(snapshots, interval),
            current_price=current_price,
            side="resistance",
        )
        nearest = candidates[0] if candidates else None
        if nearest is None:
            rooms[str(interval)] = None
            continue
        rooms[str(interval)] = float(nearest["distance_pct"])
        room_values.append(nearest["distance_pct"])

    room_allowed = (
        len(room_values) == len(room_timeframes)
        and all(value >= min_room for value in room_values)
    )
    if not room_allowed:
        return StrategySignal(
            action=TradeAction.HOLD,
            confidence=ZERO,
            score=ZERO,
            rationale=(
                "trend_pullback waiting for sufficient room to resistance"
            ),
            snapshot={
                "strategy_type": "trend_pullback_v1",
                "entry_allowed": False,
                "failed_gate": "room_to_resistance",
                "room_to_resistance_pct": rooms,
                "min_room_to_resistance_pct": float(min_room),
            },
        )

    one = _snapshot(snapshots, 1)
    five = _snapshot(snapshots, 5)
    one_conditions = {
        "momentum_positive": _d(
            one.get("momentum_10_pct")
        ) > ZERO,
        "macd_histogram_positive": _d(
            one.get("macd_histogram")
        ) > ZERO,
        "above_vwap": (
            _d(one.get("close_price")) > ZERO
            and _d(one.get("vwap_20")) > ZERO
            and _d(one.get("close_price"))
            > _d(one.get("vwap_20"))
        ),
    }
    five_conditions = {
        "momentum_positive": _d(
            five.get("momentum_10_pct")
        ) > ZERO,
        "macd_histogram_positive": _d(
            five.get("macd_histogram")
        ) > ZERO,
    }

    one_count = sum(
        1 for value in one_conditions.values() if value
    )
    five_count = sum(
        1 for value in five_conditions.values() if value
    )
    total_bounce = one_count + five_count
    min_one = int(
        params.get("min_1m_confirmations", 2)
    )
    min_five = int(
        params.get("min_5m_confirmations", 1)
    )
    min_total = int(
        params.get("min_total_bounce_confirmations", 3)
    )

    bounce_allowed = (
        one_count >= min_one
        and five_count >= min_five
        and total_bounce >= min_total
    )
    if not bounce_allowed:
        return StrategySignal(
            action=TradeAction.HOLD,
            confidence=ZERO,
            score=ZERO,
            rationale=(
                "trend_pullback waiting for 1m/5m bounce confirmation"
            ),
            snapshot={
                "strategy_type": "trend_pullback_v1",
                "entry_allowed": False,
                "failed_gate": "bounce_confirmation",
                "one_minute": one_conditions,
                "five_minute": five_conditions,
                "confirmation_count": total_bounce,
                "required_confirmation_count": min_total,
            },
        )

    room_quality = min(
        ONE,
        min(room_values) / max(min_room, Decimal("0.0001")),
    )
    bounce_quality = Decimal(total_bounce) / Decimal("5")
    trend_quality = max(
        ZERO,
        min(ONE, (htf_average + ONE) / Decimal("2")),
    )
    quality = (
        trend_quality
        + best_support_quality
        + room_quality
        + bounce_quality
    ) / Decimal("4")
    quality = max(
        _d(genome.get("min_confidence"), "0.55"),
        min(ONE, quality),
    )

    return StrategySignal(
        action=TradeAction.BUY,
        confidence=quality,
        score=quality,
        rationale=(
            "trend_pullback entry gates passed: trend, support, room, bounce"
        ),
        snapshot={
            "strategy_type": "trend_pullback_v1",
            "entry_allowed": True,
            "higher_timeframe_scores": {
                key: float(value)
                for key, value in htf_scores.items()
            },
            "supports": supports,
            "support_matches": support_matches,
            "room_to_resistance_pct": rooms,
            "one_minute": one_conditions,
            "five_minute": five_conditions,
            "confirmation_count": total_bounce,
            "quality_score": float(quality),
            "distance_method": "rebased_from_absolute_level_price",
        },
    )


def evaluate_registered_strategy(
    *,
    genome: dict[str, Any],
    snapshots: dict[Any, dict[str, Any]],
    current_price: Decimal | None = None,
) -> StrategySignal | None:
    definition = get_strategy_definition(genome)
    if definition.strategy_type == WEIGHTED_SIGNAL_V1.strategy_type:
        return None

    price = (
        current_price
        if current_price is not None
        else reference_price_from_snapshots(snapshots)
    )
    if price <= ZERO:
        return StrategySignal(
            action=TradeAction.HOLD,
            confidence=ZERO,
            score=ZERO,
            rationale="registered strategy missing a positive reference price",
            snapshot={
                "strategy_type": definition.strategy_type,
                "entry_allowed": False,
                "failed_gate": "missing_reference_price",
            },
        )

    if definition.strategy_type == TREND_PULLBACK_V1.strategy_type:
        return _trend_pullback_signal(
            genome=genome,
            snapshots=snapshots,
            current_price=price,
        )

    raise ValueError(
        f"No evaluator registered for {definition.strategy_type}"
    )
