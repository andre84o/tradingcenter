from dataclasses import dataclass
from decimal import Decimal
from typing import Any

from app.domain.models import TradeAction
from app.services.research_feature_builder import (
    evaluate_feature_adapter,
)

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

RESEARCH_RULE_SPEC_V1 = StrategyDefinition(
    strategy_type="research_rule_spec_v1",
    description=(
        "Research-only declarative closed-candle rule adapter extracted "
        "from source evidence. Current execution semantics are long spot only."
    ),
    required_timeframes=(),
    research_only=True,
)

RESEARCH_ENTRY_GATE_OVERLAY_V1 = StrategyDefinition(
    strategy_type="research_entry_gate_overlay_v1",
    description=(
        "Research-only wrapper that preserves a frozen registered base "
        "strategy and applies one evidence-backed deterministic entry gate."
    ),
    required_timeframes=(),
    research_only=True,
)

# Agent #1 autonomous trader (docs/agent1-autonomous-trader.md). Not
# research-only so FAITHFUL replay and walk-forward can validate her
# children; PAPER evaluation of this type is refused unless the colony has
# verified the configured Agent #1 identity (agent_strategy).
AUTONOMOUS_TRADER_V1 = StrategyDefinition(
    strategy_type="autonomous_trader_v1",
    description=(
        "Agent #1 own closed-candle indicator strategy without News, Macro, "
        "Chief Trader, Critic or AI-confidence inputs."
    ),
    required_timeframes=(),
    research_only=False,
)

STRATEGY_REGISTRY: dict[str, StrategyDefinition] = {
    WEIGHTED_SIGNAL_V1.strategy_type: WEIGHTED_SIGNAL_V1,
    AUTONOMOUS_TRADER_V1.strategy_type: AUTONOMOUS_TRADER_V1,
    TREND_PULLBACK_V1.strategy_type: TREND_PULLBACK_V1,
    RESEARCH_RULE_SPEC_V1.strategy_type: RESEARCH_RULE_SPEC_V1,
    RESEARCH_ENTRY_GATE_OVERLAY_V1.strategy_type: (
        RESEARCH_ENTRY_GATE_OVERLAY_V1
    ),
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


def higher_timeframe_filter_timeframes(
    genome: dict[str, Any],
) -> tuple[int, ...]:
    htf_filter = genome.get("higher_timeframe_entry_filter")
    if not isinstance(htf_filter, dict):
        return ()
    # Legacy Agent #1 G0 stored an inherited 4h filter. Its signal now
    # ignores that rule unless explicitly enabled, so faithful replay must
    # also avoid requiring 4h candle data for the unused gate.
    if (
        strategy_type_for_genome(genome) == AUTONOMOUS_TRADER_V1.strategy_type
        and htf_filter.get("enabled") is not True
    ):
        return ()
    intervals: set[int] = set()
    for rule in htf_filter.get("rules") or []:
        if not isinstance(rule, dict):
            continue
        try:
            interval = int(rule.get("timeframe_minutes"))
        except (TypeError, ValueError):
            continue
        if interval > 0:
            intervals.add(interval)
    return tuple(sorted(intervals))


def primary_timeframe_filter_timeframes(
    genome: dict[str, Any],
) -> tuple[int, ...]:
    intervals: set[int] = set()
    raw_confirmations = genome.get("confirmation_timeframes")
    for value in [
        genome.get("primary_timeframe"),
        *(raw_confirmations if isinstance(raw_confirmations, list) else []),
    ]:
        if value is None or isinstance(value, bool):
            continue
        try:
            interval = int(value)
        except (TypeError, ValueError):
            continue
        if interval > 0:
            intervals.add(interval)
    return tuple(sorted(intervals))


RESEARCH_HISTORY_CANDLES_MAX = 1000


def research_history_candles_for_genome(
    genome: dict[str, Any],
    *,
    default: int,
) -> int:
    """Research Quant history; LIVE keeps the runtime setting.

    PAPER and Shadow honour it for research_rule_spec_v1 genomes
    (research_history_runtime).

    A genome may raise (never lower) the closed-candle window per replay
    snapshot, e.g. 240 so EMA200 indicators complete their warm-up.
    """
    raw = (
        genome.get("research_history_candles")
        if isinstance(genome, dict)
        else None
    )
    if raw is None:
        return int(default)
    if isinstance(raw, bool) or not isinstance(raw, int):
        raise ValueError(
            "research_history_candles must be an integer"
        )
    if not int(default) <= raw <= RESEARCH_HISTORY_CANDLES_MAX:
        raise ValueError(
            "research_history_candles must be between "
            f"{int(default)} and {RESEARCH_HISTORY_CANDLES_MAX}"
        )
    return raw


def research_evaluation_interval_for_genome(
    genome: dict[str, Any],
    *,
    default: int,
) -> int:
    """Research-replay decision cadence; PAPER/LIVE keep the runtime poll.

    A genome may lower (never raise) the minutes between replay decisions,
    e.g. 5 so a 5m rule is evaluated on every closed 5m candle.
    """
    raw = (
        genome.get("research_evaluation_interval_minutes")
        if isinstance(genome, dict)
        else None
    )
    if raw is None:
        return int(default)
    if isinstance(raw, bool) or not isinstance(raw, int):
        raise ValueError(
            "research_evaluation_interval_minutes must be an integer"
        )
    if not 1 <= raw <= int(default):
        raise ValueError(
            "research_evaluation_interval_minutes must be between "
            f"1 and {int(default)}"
        )
    return raw


# Research-only genome fields read by candidate validation and the
# walk-forward runner. PAPER/LIVE do not execute them: Champion activation
# refuses a genome carrying either (paper_runtime_compatibility).
RESEARCH_EXIT_POLICY_TRAILING_V1 = "profit-protection-trailing-v1"
# v2 adds scale-out, move-to-breakeven and ATR trailing. Every mechanism is
# optional; v1 keeps its exact validation and replay behaviour.
RESEARCH_EXIT_POLICY_V2 = "research-exit-policy-v2"
RESEARCH_ENTRY_RISK_ATR_V1 = "atr-entry-risk-v1"
RESEARCH_ENTRY_RISK_STRUCTURE_V1 = "structure-20-atr-research-v1"
# high_20/low_20 are the Quant snapshot's 20-bar range, which includes the
# latest closed candle. prior_high_20 / prior_high_10 are the highest high of
# the 20 / 10 closed candles before it (the level a breakout candle broke),
# read from the genome's feature history; research replay only.
RESEARCH_STRUCTURE_REFERENCES = frozenset(
    {"high_20", "low_20", "prior_high_20", "prior_high_10"}
)
_EXIT_POLICY_KEYS = frozenset(
    {"policy_version", "activation_pct", "trail_pct"}
)
_EXIT_POLICY_V2_KEYS = frozenset(
    {
        "policy_version",
        "activation_pct",
        "trail_pct",
        "partial_exit",
        "breakeven",
        "atr_trail",
    }
)
_ENTRY_RISK_KEYS = frozenset(
    {
        "policy_version",
        "atr_timeframe_minutes",
        "atr_multiple",
        "take_profit_rr",
    }
)
_STRUCTURE_ENTRY_RISK_KEYS = frozenset({
    "policy_version", "atr_timeframe_minutes", "reference",
    "buffer_atr_multiple", "min_distance_atr", "max_distance_atr",
    "take_profit_rr", "cap_distance_atr",
})


def _finite_decimal(value: Any, field: str) -> Decimal:
    if isinstance(value, bool) or value is None:
        raise ValueError(f"{field} must be a number")
    try:
        parsed = Decimal(str(value))
    except Exception as exc:
        raise ValueError(f"{field} must be a number") from exc
    if not parsed.is_finite():
        raise ValueError(f"{field} must be a finite number")
    return parsed


def normalize_research_exit_policy(
    policy: Any,
) -> dict[str, Any]:
    """Validate a research exit policy; values are returned as strings."""
    if not isinstance(policy, dict):
        raise ValueError("research_exit_policy must be a mapping")
    if policy.get("policy_version") == RESEARCH_EXIT_POLICY_V2:
        return _normalize_research_exit_policy_v2(policy)
    unknown = set(policy) - _EXIT_POLICY_KEYS
    if unknown:
        raise ValueError(
            "research_exit_policy has unknown keys: "
            + ",".join(sorted(unknown))
        )
    if policy.get("policy_version") != RESEARCH_EXIT_POLICY_TRAILING_V1:
        raise ValueError(
            "research_exit_policy.policy_version must be "
            f"{RESEARCH_EXIT_POLICY_TRAILING_V1}"
        )
    normalized: dict[str, Any] = {
        "policy_version": RESEARCH_EXIT_POLICY_TRAILING_V1
    }
    for field in ("activation_pct", "trail_pct"):
        value = _finite_decimal(
            policy.get(field), f"research_exit_policy.{field}"
        )
        if not ZERO < value < Decimal("1"):
            raise ValueError(
                f"research_exit_policy.{field} must be a fraction "
                "> 0 and < 1"
            )
        normalized[field] = str(value)
    return normalized


def _positive_int(value: Any, field: str) -> int:
    if isinstance(value, bool) or not isinstance(value, int) or value <= 0:
        raise ValueError(f"{field} must be a positive integer")
    return value


def _normalize_research_exit_policy_v2(
    policy: dict[str, Any],
) -> dict[str, Any]:
    """v2: optional percent trail, ATR trail, scale-out and breakeven.

    A mechanism is only active when its block is present and complete;
    a present but malformed block fails closed instead of being skipped.
    """
    unknown = set(policy) - _EXIT_POLICY_V2_KEYS
    if unknown:
        raise ValueError(
            "research_exit_policy has unknown keys: "
            + ",".join(sorted(unknown))
        )
    normalized: dict[str, Any] = {"policy_version": RESEARCH_EXIT_POLICY_V2}

    has_activation = policy.get("activation_pct") is not None
    has_trail = policy.get("trail_pct") is not None
    if has_activation != has_trail:
        raise ValueError(
            "research_exit_policy.activation_pct and trail_pct must be "
            "set together"
        )
    if has_activation:
        for field in ("activation_pct", "trail_pct"):
            value = _finite_decimal(
                policy.get(field), f"research_exit_policy.{field}"
            )
            if not ZERO < value < Decimal("1"):
                raise ValueError(
                    f"research_exit_policy.{field} must be a fraction "
                    "> 0 and < 1"
                )
            normalized[field] = str(value)

    def _block(name: str, keys: frozenset[str]) -> dict[str, Any] | None:
        raw = policy.get(name)
        if raw is None:
            return None
        if not isinstance(raw, dict):
            raise ValueError(f"research_exit_policy.{name} must be a mapping")
        extra = set(raw) - keys
        if extra:
            raise ValueError(
                f"research_exit_policy.{name} has unknown keys: "
                + ",".join(sorted(extra))
            )
        return raw

    partial = _block("partial_exit", frozenset({"trigger_r", "fraction"}))
    if partial is not None:
        trigger_r = _finite_decimal(
            partial.get("trigger_r"), "research_exit_policy.partial_exit.trigger_r"
        )
        fraction = _finite_decimal(
            partial.get("fraction"), "research_exit_policy.partial_exit.fraction"
        )
        if trigger_r <= ZERO:
            raise ValueError(
                "research_exit_policy.partial_exit.trigger_r must be positive"
            )
        if not ZERO < fraction < Decimal("1"):
            raise ValueError(
                "research_exit_policy.partial_exit.fraction must be a "
                "fraction > 0 and < 1"
            )
        normalized["partial_exit"] = {
            "trigger_r": str(trigger_r),
            "fraction": str(fraction),
        }

    breakeven = _block("breakeven", frozenset({"trigger_r", "offset_r"}))
    if breakeven is not None:
        trigger_r = _finite_decimal(
            breakeven.get("trigger_r"), "research_exit_policy.breakeven.trigger_r"
        )
        offset_raw = breakeven.get("offset_r", 0)
        offset_r = _finite_decimal(
            offset_raw, "research_exit_policy.breakeven.offset_r"
        )
        if trigger_r <= ZERO:
            raise ValueError(
                "research_exit_policy.breakeven.trigger_r must be positive"
            )
        if offset_r < ZERO or offset_r >= trigger_r:
            raise ValueError(
                "research_exit_policy.breakeven.offset_r must be >= 0 and "
                "below trigger_r"
            )
        normalized["breakeven"] = {
            "trigger_r": str(trigger_r),
            "offset_r": str(offset_r),
        }

    atr_trail = _block(
        "atr_trail",
        frozenset({"atr_multiple", "atr_timeframe", "activation_r"}),
    )
    if atr_trail is not None:
        multiple = _finite_decimal(
            atr_trail.get("atr_multiple"),
            "research_exit_policy.atr_trail.atr_multiple",
        )
        if multiple <= ZERO:
            raise ValueError(
                "research_exit_policy.atr_trail.atr_multiple must be positive"
            )
        normalized["atr_trail"] = {
            "atr_multiple": str(multiple),
            "atr_timeframe": _positive_int(
                atr_trail.get("atr_timeframe"),
                "research_exit_policy.atr_trail.atr_timeframe",
            ),
        }
        # Optional: the trail starts only once the high since entry is
        # activation_r x R above the entry. Absent = trail from entry.
        if atr_trail.get("activation_r") is not None:
            activation_r = _finite_decimal(
                atr_trail.get("activation_r"),
                "research_exit_policy.atr_trail.activation_r",
            )
            if activation_r <= ZERO:
                raise ValueError(
                    "research_exit_policy.atr_trail.activation_r must be "
                    "positive"
                )
            normalized["atr_trail"]["activation_r"] = str(activation_r)

    if len(normalized) == 1:
        raise ValueError(
            "research_exit_policy v2 must configure at least one mechanism"
        )
    return normalized


def research_exit_policy_timeframes(
    genome: dict[str, Any],
) -> tuple[int, ...]:
    """ATR-trail timeframe that the research replay must load."""
    raw = (
        genome.get("research_exit_policy")
        if isinstance(genome, dict)
        else None
    )
    if not isinstance(raw, dict):
        return ()
    atr_trail = raw.get("atr_trail")
    if not isinstance(atr_trail, dict):
        return ()
    timeframe = atr_trail.get("atr_timeframe")
    if isinstance(timeframe, bool) or not isinstance(timeframe, int):
        return ()
    return (timeframe,) if timeframe > 0 else ()


def research_exit_policy_for_genome(
    genome: dict[str, Any],
) -> dict[str, Any] | None:
    """Research-replay trailing exit; None when the genome has no policy."""
    raw = (
        genome.get("research_exit_policy")
        if isinstance(genome, dict)
        else None
    )
    if raw is None:
        return None
    return normalize_research_exit_policy(raw)


def normalize_research_entry_risk(
    spec: Any,
) -> dict[str, Any]:
    """Validate a research entry-risk spec; numbers are returned as strings.

    ``take_profit_rr`` null (or absent) means no fixed take-profit: the
    trade then exits on the ATR stop, a research exit policy, a rule exit or
    the maximum hold.
    """
    if not isinstance(spec, dict):
        raise ValueError("research_entry_risk must be a mapping")
    if spec.get("policy_version") == RESEARCH_ENTRY_RISK_STRUCTURE_V1:
        unknown = set(spec) - _STRUCTURE_ENTRY_RISK_KEYS
        if unknown:
            raise ValueError(
                "research_entry_risk has unknown keys: "
                + ",".join(sorted(unknown))
            )
        timeframe = spec.get("atr_timeframe_minutes")
        if isinstance(timeframe, bool) or not isinstance(timeframe, int) or timeframe <= 0:
            raise ValueError("research_entry_risk.atr_timeframe_minutes invalid")
        reference = spec.get("reference")
        if reference not in RESEARCH_STRUCTURE_REFERENCES:
            raise ValueError(
                "research_entry_risk.reference must be one of "
                + ",".join(sorted(RESEARCH_STRUCTURE_REFERENCES))
            )
        buffer = _finite_decimal(spec.get("buffer_atr_multiple"), "buffer_atr_multiple")
        lower = _finite_decimal(spec.get("min_distance_atr"), "min_distance_atr")
        upper = _finite_decimal(spec.get("max_distance_atr"), "max_distance_atr")
        if buffer < ZERO or lower <= ZERO or upper < lower:
            raise ValueError("research_entry_risk.invalid_structure_atr_distance")
        # Optional cap: a structure stop farther than cap_distance_atr is
        # tightened to exactly that distance instead of rejected. Absent
        # (every pre-existing spec), the bounds reject as before.
        cap = spec.get("cap_distance_atr")
        if cap is not None:
            cap = _finite_decimal(cap, "cap_distance_atr")
            if not lower <= cap <= upper:
                raise ValueError("research_entry_risk.invalid_structure_atr_cap")
        take_profit_rr = spec.get("take_profit_rr")
        if take_profit_rr is not None:
            take_profit_rr = _finite_decimal(
                take_profit_rr, "research_entry_risk.take_profit_rr"
            )
            if take_profit_rr <= ZERO:
                raise ValueError("research_entry_risk.take_profit_rr must be positive")
        return {
            "policy_version": RESEARCH_ENTRY_RISK_STRUCTURE_V1,
            "atr_timeframe_minutes": timeframe,
            "reference": reference,
            "buffer_atr_multiple": str(buffer),
            "min_distance_atr": str(lower),
            "max_distance_atr": str(upper),
            "take_profit_rr": None if take_profit_rr is None else str(take_profit_rr),
            **({} if cap is None else {"cap_distance_atr": str(cap)}),
        }

    unknown = set(spec) - _ENTRY_RISK_KEYS
    if unknown:
        raise ValueError(
            "research_entry_risk has unknown keys: "
            + ",".join(sorted(unknown))
        )
    if spec.get("policy_version") != RESEARCH_ENTRY_RISK_ATR_V1:
        raise ValueError(
            "research_entry_risk.policy_version must be "
            f"{RESEARCH_ENTRY_RISK_ATR_V1}"
        )
    timeframe = spec.get("atr_timeframe_minutes")
    if (
        isinstance(timeframe, bool)
        or not isinstance(timeframe, int)
        or timeframe <= 0
    ):
        raise ValueError(
            "research_entry_risk.atr_timeframe_minutes must be a "
            "positive integer"
        )
    atr_multiple = _finite_decimal(
        spec.get("atr_multiple"), "research_entry_risk.atr_multiple"
    )
    if atr_multiple <= ZERO:
        raise ValueError(
            "research_entry_risk.atr_multiple must be positive"
        )
    take_profit_rr = spec.get("take_profit_rr")
    if take_profit_rr is not None:
        take_profit_rr = _finite_decimal(
            take_profit_rr, "research_entry_risk.take_profit_rr"
        )
        if take_profit_rr <= ZERO:
            raise ValueError(
                "research_entry_risk.take_profit_rr must be positive "
                "or null"
            )
    return {
        "policy_version": RESEARCH_ENTRY_RISK_ATR_V1,
        "atr_timeframe_minutes": timeframe,
        "atr_multiple": str(atr_multiple),
        "take_profit_rr": (
            None if take_profit_rr is None else str(take_profit_rr)
        ),
    }


def research_entry_risk_for_genome(
    genome: dict[str, Any],
) -> dict[str, Any] | None:
    """Research-replay ATR entry risk; None when the genome has no spec."""
    raw = (
        genome.get("research_entry_risk")
        if isinstance(genome, dict)
        else None
    )
    if raw is None:
        return None
    return normalize_research_entry_risk(raw)


# Research maximum hold. Replay otherwise uses the runtime style limit
# (swing 4320 min, day 1080). PAPER Champion activation writes it to the
# agent row's max_holding_minutes for research_rule_spec_v1 genomes.
RESEARCH_MAX_HOLD_MINUTES_MAX = 90 * 24 * 60


def research_max_hold_minutes_for_genome(
    genome: dict[str, Any],
    *,
    default: int,
) -> int:
    """Research-replay maximum hold in minutes; ``default`` without the field."""
    raw = (
        genome.get("research_max_hold_minutes")
        if isinstance(genome, dict)
        else None
    )
    if raw is None:
        return int(default)
    if isinstance(raw, bool) or not isinstance(raw, int):
        raise ValueError("research_max_hold_minutes must be an integer")
    if not 1 <= raw <= RESEARCH_MAX_HOLD_MINUTES_MAX:
        raise ValueError(
            "research_max_hold_minutes must be between 1 and "
            f"{RESEARCH_MAX_HOLD_MINUTES_MAX}"
        )
    return raw


def research_entry_risk_timeframes(
    genome: dict[str, Any],
) -> tuple[int, ...]:
    raw = (
        genome.get("research_entry_risk")
        if isinstance(genome, dict)
        else None
    )
    if not isinstance(raw, dict):
        return ()
    timeframe = raw.get("atr_timeframe_minutes")
    if isinstance(timeframe, bool) or not isinstance(timeframe, int):
        return ()
    return (timeframe,) if timeframe > 0 else ()


def required_timeframes_for_genome(
    genome: dict[str, Any],
) -> tuple[int, ...]:
    definition = get_strategy_definition(genome)
    dynamic: set[int] = set()

    if (
        definition.strategy_type
        == RESEARCH_RULE_SPEC_V1.strategy_type
    ):
        rule_spec = genome.get("rule_spec") or {}
        for key in ("entry_rules", "exit_rules"):
            for rule in rule_spec.get(key) or []:
                if not isinstance(rule, dict):
                    continue
                try:
                    interval = int(
                        rule.get("timeframe_minutes")
                    )
                except (TypeError, ValueError):
                    continue
                if interval > 0:
                    dynamic.add(interval)

    if (
        definition.strategy_type
        == RESEARCH_ENTRY_GATE_OVERLAY_V1.strategy_type
    ):
        base_genome = genome.get("base_genome")
        if isinstance(base_genome, dict) and base_genome:
            dynamic.update(
                required_timeframes_for_genome(base_genome)
            )
        gate = (
            genome.get("entry_gate_overlay")
            if isinstance(
                genome.get("entry_gate_overlay"),
                dict,
            )
            else {}
        )
        for value in gate.get("timeframes") or []:
            try:
                interval = int(value)
            except (TypeError, ValueError):
                continue
            if interval > 0:
                dynamic.add(interval)

    # The higher-timeframe entry filter is part of the live weighted
    # decision, so replay must load its timeframes too.
    dynamic.update(higher_timeframe_filter_timeframes(genome))
    # Likewise the primary-timeframe entry filter.
    dynamic.update(primary_timeframe_filter_timeframes(genome))
    # The ATR entry-risk timeframe must be loaded for the research replay.
    dynamic.update(research_entry_risk_timeframes(genome))
    # Likewise the ATR-trail timeframe of a v2 research exit policy.
    dynamic.update(research_exit_policy_timeframes(genome))

    return tuple(
        sorted(
            set(scoring_timeframes_for_genome(genome))
            | set(definition.required_timeframes)
            | dynamic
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


def _coerce_bool(value: Any) -> bool | None:
    if isinstance(value, bool):
        return value
    normalized = str(value).strip().lower()
    if normalized in {"true", "1", "yes"}:
        return True
    if normalized in {"false", "0", "no"}:
        return False
    return None


def _rule_compare(
    actual: Any,
    *,
    operator: str,
    expected: Any,
) -> bool:
    if actual is None:
        return False

    if operator == "eq":
        actual_bool = _coerce_bool(actual)
        expected_bool = _coerce_bool(expected)
        if (
            isinstance(actual, bool)
            or isinstance(expected, bool)
        ):
            return (
                actual_bool is not None
                and expected_bool is not None
                and actual_bool == expected_bool
            )

        try:
            actual_number = Decimal(str(actual))
            expected_number = Decimal(str(expected))
        except Exception:
            return (
                str(actual).strip().lower()
                == str(expected).strip().lower()
            )
        return actual_number == expected_number

    try:
        actual_number = Decimal(str(actual))
    except Exception:
        return False

    if operator == "between":
        if (
            not isinstance(expected, list)
            or len(expected) != 2
        ):
            return False
        try:
            lower = Decimal(str(expected[0]))
            upper = Decimal(str(expected[1]))
        except Exception:
            return False
        if lower > upper:
            lower, upper = upper, lower
        return lower <= actual_number <= upper

    try:
        expected_number = Decimal(str(expected))
    except Exception:
        return False

    if operator == "gt":
        return actual_number > expected_number
    if operator == "gte":
        return actual_number >= expected_number
    if operator == "lt":
        return actual_number < expected_number
    if operator == "lte":
        return actual_number <= expected_number
    return False


def _evaluate_declarative_rule(
    *,
    rule: dict[str, Any],
    snapshots: dict[Any, dict[str, Any]],
    feature_adapters: dict[str, Any] | None = None,
    feature_history: dict[int, list[dict[str, Any]]] | None = None,
) -> dict[str, Any]:
    try:
        interval = int(
            rule.get("timeframe_minutes")
        )
    except (TypeError, ValueError):
        interval = 0
    feature = str(
        rule.get("feature") or ""
    ).strip()
    operator = str(
        rule.get("operator") or ""
    ).strip().lower()
    snapshot = _snapshot(
        snapshots,
        interval,
    )
    actual = None
    feature_source = "missing"
    if snapshot and feature:
        if feature in snapshot:
            actual = snapshot.get(feature)
            feature_source = "snapshot"
        else:
            actual = evaluate_feature_adapter(
                snapshot=snapshot,
                feature=feature,
                adapters=feature_adapters,
                history=(
                    (feature_history or {}).get(interval)
                ),
            )
            if actual is not None:
                feature_source = "feature_adapter"
    passed = _rule_compare(
        actual,
        operator=operator,
        expected=rule.get("value"),
    )
    return {
        "timeframe_minutes": interval,
        "feature": feature,
        "operator": operator,
        "expected": rule.get("value"),
        "actual": actual,
        "feature_source": feature_source,
        "passed": passed,
    }


def _research_rule_spec_signal(
    *,
    genome: dict[str, Any],
    snapshots: dict[Any, dict[str, Any]],
    feature_history: dict[int, list[dict[str, Any]]] | None = None,
) -> StrategySignal:
    rule_spec = genome.get("rule_spec") or {}
    direction = str(
        rule_spec.get("direction") or ""
    ).strip().lower()

    if direction != "long":
        return StrategySignal(
            action=TradeAction.HOLD,
            confidence=ZERO,
            score=ZERO,
            rationale=(
                "research_rule_spec_v1 is long-spot only; "
                f"candidate direction={direction or 'missing'}"
            ),
            snapshot={
                "strategy_type": (
                    RESEARCH_RULE_SPEC_V1.strategy_type
                ),
                "entry_allowed": False,
                "failed_gate": (
                    "unsupported_direction_for_spot_backtest"
                ),
                "direction": direction or None,
            },
        )

    required_features = [
        str(value)
        for value in (
            rule_spec.get("required_features")
            or []
        )
        if str(value).strip()
    ]
    if required_features:
        return StrategySignal(
            action=TradeAction.HOLD,
            confidence=ZERO,
            score=ZERO,
            rationale=(
                "research rule still requires unsupported features"
            ),
            snapshot={
                "strategy_type": (
                    RESEARCH_RULE_SPEC_V1.strategy_type
                ),
                "entry_allowed": False,
                "failed_gate": "required_features",
                "required_features": required_features,
            },
        )

    feature_adapters = (
        rule_spec.get("feature_adapters")
        if isinstance(
            rule_spec.get("feature_adapters"),
            dict,
        )
        else {}
    )

    entry_rules = [
        rule
        for rule in (
            rule_spec.get("entry_rules")
            or []
        )
        if isinstance(rule, dict)
    ]
    exit_rules = [
        rule
        for rule in (
            rule_spec.get("exit_rules")
            or []
        )
        if isinstance(rule, dict)
    ]
    if not entry_rules:
        return StrategySignal(
            action=TradeAction.HOLD,
            confidence=ZERO,
            score=ZERO,
            rationale="research rule has no deterministic entry rules",
            snapshot={
                "strategy_type": (
                    RESEARCH_RULE_SPEC_V1.strategy_type
                ),
                "entry_allowed": False,
                "failed_gate": "missing_entry_rules",
            },
        )

    entry_results = [
        _evaluate_declarative_rule(
            rule=rule,
            snapshots=snapshots,
            feature_adapters=feature_adapters,
            feature_history=feature_history,
        )
        for rule in entry_rules
    ]
    exit_results = [
        _evaluate_declarative_rule(
            rule=rule,
            snapshots=snapshots,
            feature_adapters=feature_adapters,
            feature_history=feature_history,
        )
        for rule in exit_rules
    ]

    exit_triggered = bool(
        exit_results
        and any(
            item["passed"]
            for item in exit_results
        )
    )
    entry_allowed = all(
        item["passed"]
        for item in entry_results
    )

    if exit_triggered:
        return StrategySignal(
            action=TradeAction.SELL,
            confidence=ONE,
            score=-ONE,
            rationale=(
                "research rule exit condition matched"
            ),
            snapshot={
                "strategy_type": (
                    RESEARCH_RULE_SPEC_V1.strategy_type
                ),
                "entry_allowed": False,
                "exit_triggered": True,
                "entry_logic": "all",
                "exit_logic": "any",
                "entry_rules": entry_results,
                "exit_rules": exit_results,
            },
        )

    if entry_allowed:
        return StrategySignal(
            action=TradeAction.BUY,
            confidence=ONE,
            score=ONE,
            rationale=(
                "research rule entry conditions matched"
            ),
            snapshot={
                "strategy_type": (
                    RESEARCH_RULE_SPEC_V1.strategy_type
                ),
                "entry_allowed": True,
                "exit_triggered": False,
                "entry_logic": "all",
                "exit_logic": "any",
                "entry_rules": entry_results,
                "exit_rules": exit_results,
            },
        )

    passed_count = sum(
        1
        for item in entry_results
        if item["passed"]
    )
    confidence = (
        Decimal(passed_count)
        / Decimal(len(entry_results))
    )
    return StrategySignal(
        action=TradeAction.HOLD,
        confidence=confidence,
        score=ZERO,
        rationale=(
            "research rule entry conditions not fully matched"
        ),
        snapshot={
            "strategy_type": (
                RESEARCH_RULE_SPEC_V1.strategy_type
            ),
            "entry_allowed": False,
            "failed_gate": "entry_rules",
            "entry_logic": "all",
            "exit_logic": "any",
            "entry_rules": entry_results,
            "exit_rules": exit_results,
        },
    )


def _research_entry_gate_overlay_signal(
    *,
    genome: dict[str, Any],
    snapshots: dict[Any, dict[str, Any]],
    current_price: Decimal,
    feature_history: dict[int, list[dict[str, Any]]] | None = None,
) -> StrategySignal:
    base_genome = genome.get("base_genome")
    if not isinstance(base_genome, dict) or not base_genome:
        return StrategySignal(
            action=TradeAction.HOLD,
            confidence=ZERO,
            score=ZERO,
            rationale="research entry-gate overlay missing frozen base genome",
            snapshot={
                "strategy_type": (
                    RESEARCH_ENTRY_GATE_OVERLAY_V1.strategy_type
                ),
                "entry_allowed": False,
                "failed_gate": "missing_base_genome",
            },
        )

    base_type = strategy_type_for_genome(base_genome)
    if base_type in {
        WEIGHTED_SIGNAL_V1.strategy_type,
        RESEARCH_ENTRY_GATE_OVERLAY_V1.strategy_type,
    }:
        return StrategySignal(
            action=TradeAction.HOLD,
            confidence=ZERO,
            score=ZERO,
            rationale=(
                "research entry-gate overlay requires a non-overlay "
                "registered base strategy"
            ),
            snapshot={
                "strategy_type": (
                    RESEARCH_ENTRY_GATE_OVERLAY_V1.strategy_type
                ),
                "entry_allowed": False,
                "failed_gate": "unsupported_base_strategy",
                "base_strategy_type": base_type,
            },
        )

    base_signal = evaluate_registered_strategy(
        genome=base_genome,
        snapshots=snapshots,
        current_price=current_price,
        feature_history=feature_history,
    )
    if base_signal is None:
        return StrategySignal(
            action=TradeAction.HOLD,
            confidence=ZERO,
            score=ZERO,
            rationale="research entry-gate overlay base strategy unavailable",
            snapshot={
                "strategy_type": (
                    RESEARCH_ENTRY_GATE_OVERLAY_V1.strategy_type
                ),
                "entry_allowed": False,
                "failed_gate": "base_strategy_unavailable",
                "base_strategy_type": base_type,
            },
        )

    base_snapshot = dict(base_signal.snapshot)
    if base_signal.action != TradeAction.BUY:
        return StrategySignal(
            action=base_signal.action,
            confidence=base_signal.confidence,
            score=base_signal.score,
            rationale=base_signal.rationale,
            snapshot={
                **base_snapshot,
                "strategy_type": (
                    RESEARCH_ENTRY_GATE_OVERLAY_V1.strategy_type
                ),
                "base_strategy_type": base_type,
                "entry_gate_overlay": {
                    "evaluated": False,
                    "reason": "base_strategy_not_entering",
                },
            },
        )

    gate = (
        genome.get("entry_gate_overlay")
        if isinstance(
            genome.get("entry_gate_overlay"),
            dict,
        )
        else {}
    )
    if str(gate.get("version") or "") != "resistance-room-gate-v1":
        return StrategySignal(
            action=TradeAction.HOLD,
            confidence=ZERO,
            score=ZERO,
            rationale="research entry-gate overlay has unsupported gate version",
            snapshot={
                **base_snapshot,
                "strategy_type": (
                    RESEARCH_ENTRY_GATE_OVERLAY_V1.strategy_type
                ),
                "entry_allowed": False,
                "failed_gate": "unsupported_entry_gate_overlay",
                "base_strategy_type": base_type,
            },
        )

    timeframes: list[int] = []
    for value in gate.get("timeframes") or []:
        try:
            interval = int(value)
        except (TypeError, ValueError):
            continue
        if interval > 0 and interval not in timeframes:
            timeframes.append(interval)

    min_distance = _d(gate.get("min_distance_pct"), "-1")
    if not timeframes or min_distance < ZERO:
        return StrategySignal(
            action=TradeAction.HOLD,
            confidence=ZERO,
            score=ZERO,
            rationale="research entry-gate overlay configuration invalid",
            snapshot={
                **base_snapshot,
                "strategy_type": (
                    RESEARCH_ENTRY_GATE_OVERLAY_V1.strategy_type
                ),
                "entry_allowed": False,
                "failed_gate": "invalid_entry_gate_overlay",
                "base_strategy_type": base_type,
            },
        )

    absolute_level_data_available = False
    candidates: list[dict[str, Any]] = []
    structured_snapshots: dict[int, dict[str, Any]] = {}
    for interval in timeframes:
        snapshot = _snapshot(snapshots, interval)
        if not _structure_context_recorded(snapshot):
            continue
        structured_snapshots[interval] = snapshot
        if (
            snapshot.get("nearest_support") is not None
            or snapshot.get("nearest_resistance") is not None
            or bool(snapshot.get("support_levels"))
            or bool(snapshot.get("resistance_levels"))
        ):
            absolute_level_data_available = True
        raw_levels: list[dict[str, Any]] = []
        for key in ("support_levels", "resistance_levels"):
            values = snapshot.get(key)
            if isinstance(values, list):
                raw_levels.extend(
                    dict(item)
                    for item in values
                    if isinstance(item, dict)
                )
        for prefix in (
            "nearest_support",
            "nearest_resistance",
        ):
            level_price = snapshot.get(prefix)
            if level_price is None:
                continue
            raw_levels.append(
                {
                    "price": level_price,
                    "strength": snapshot.get(
                        f"{prefix}_strength"
                    ),
                }
            )

        seen: set[tuple[Decimal, Decimal | None]] = set()
        for raw in raw_levels:
            level_price = _d(raw.get("price"))
            if (
                level_price <= current_price
                or level_price <= ZERO
            ):
                continue
            level_strength_raw = raw.get("strength")
            level_strength = (
                _d(level_strength_raw)
                if level_strength_raw is not None
                else None
            )
            dedupe_key = (
                level_price,
                level_strength,
            )
            if dedupe_key in seen:
                continue
            seen.add(dedupe_key)
            candidates.append(
                {
                    "price": level_price,
                    "strength": level_strength,
                    "distance_pct": (
                        (level_price / current_price) - ONE
                    ) * ONE_HUNDRED,
                    "interval_minutes": interval,
                    "provenance": (
                        "absolute_zone_rebased_to_decision_price"
                    ),
                }
            )

    if not structured_snapshots:
        return StrategySignal(
            action=TradeAction.HOLD,
            confidence=base_signal.confidence,
            score=ZERO,
            rationale=(
                "research entry-gate overlay missing recorded "
                "market-structure context"
            ),
            snapshot={
                **base_snapshot,
                "strategy_type": (
                    RESEARCH_ENTRY_GATE_OVERLAY_V1.strategy_type
                ),
                "entry_allowed": False,
                "failed_gate": (
                    "missing_resistance_structure_context"
                ),
                "base_strategy_type": base_type,
                "entry_gate_overlay": {
                    "evaluated": False,
                    "version": "resistance-room-gate-v1",
                    "rule_family": "resistance_room_gate",
                    "timeframes": timeframes,
                    "structured_timeframes": [],
                    "min_distance_pct": float(min_distance),
                    "missing_resistance_policy": "allow",
                    "passed": False,
                },
            },
        )

    provenance = "absolute_zone_rebased_to_decision_price"
    if not candidates and not absolute_level_data_available:
        for interval, snapshot in structured_snapshots.items():
            room = _d(
                snapshot.get(
                    "nearest_resistance_distance_pct"
                ),
                "-1",
            )
            if room < ZERO:
                continue
            candidates.append(
                {
                    "price": _d(
                        snapshot.get("nearest_resistance")
                    ),
                    "strength": _d(
                        snapshot.get(
                            "nearest_resistance_strength"
                        )
                    ),
                    "distance_pct": room,
                    "interval_minutes": interval,
                    "provenance": (
                        "persisted_snapshot_distance"
                    ),
                }
            )
        if candidates:
            provenance = "persisted_snapshot_distance"

    controlling = (
        min(
            candidates,
            key=lambda row: (
                row["distance_pct"],
                int(row["interval_minutes"]),
            ),
        )
        if candidates
        else None
    )
    resistance_present = controlling is not None
    room_pct = (
        controlling["distance_pct"]
        if controlling is not None
        else None
    )
    gate_passed = (
        not resistance_present
        or (
            room_pct is not None
            and room_pct >= min_distance
        )
    )

    gate_snapshot = {
        "evaluated": True,
        "version": "resistance-room-gate-v1",
        "rule_family": "resistance_room_gate",
        "timeframes": timeframes,
        "structured_timeframes": sorted(
            structured_snapshots
        ),
        "min_distance_pct": float(min_distance),
        "missing_resistance_policy": "allow",
        "resistance_present": resistance_present,
        "resistance_timeframe": (
            int(controlling["interval_minutes"])
            if controlling is not None
            else None
        ),
        "resistance_room_pct": (
            float(room_pct)
            if room_pct is not None
            else None
        ),
        "resistance_price": (
            float(controlling["price"])
            if (
                controlling is not None
                and controlling.get("price") is not None
            )
            else None
        ),
        "resistance_strength": (
            float(controlling["strength"])
            if (
                controlling is not None
                and controlling.get("strength") is not None
            )
            else None
        ),
        "context_provenance": (
            controlling.get("provenance")
            if controlling is not None
            else provenance
        ),
        "passed": gate_passed,
    }

    if not gate_passed:
        return StrategySignal(
            action=TradeAction.HOLD,
            confidence=base_signal.confidence,
            score=ZERO,
            rationale=(
                "research entry-gate overlay blocked entry: "
                "insufficient room to closest resistance"
            ),
            snapshot={
                **base_snapshot,
                "strategy_type": (
                    RESEARCH_ENTRY_GATE_OVERLAY_V1.strategy_type
                ),
                "entry_allowed": False,
                "failed_gate": "resistance_room_gate",
                "base_strategy_type": base_type,
                "entry_gate_overlay": gate_snapshot,
            },
        )

    return StrategySignal(
        action=base_signal.action,
        confidence=base_signal.confidence,
        score=base_signal.score,
        rationale=(
            base_signal.rationale
            + "; resistance-room overlay passed"
        ),
        snapshot={
            **base_snapshot,
            "strategy_type": (
                RESEARCH_ENTRY_GATE_OVERLAY_V1.strategy_type
            ),
            "entry_allowed": True,
            "base_strategy_type": base_type,
            "entry_gate_overlay": gate_snapshot,
        },
    )


def evaluate_registered_strategy(
    *,
    genome: dict[str, Any],
    snapshots: dict[Any, dict[str, Any]],
    current_price: Decimal | None = None,
    feature_history: dict[int, list[dict[str, Any]]] | None = None,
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

    if definition.strategy_type == AUTONOMOUS_TRADER_V1.strategy_type:
        # Imported here: the module builds on agent_strategy's filters,
        # which import this registry.
        from app.services.autonomous_trader import (
            evaluate_autonomous_trader_signal,
        )

        return evaluate_autonomous_trader_signal(
            genome=genome,
            snapshots=snapshots,
            current_price=price,
        )

    if definition.strategy_type == TREND_PULLBACK_V1.strategy_type:
        return _trend_pullback_signal(
            genome=genome,
            snapshots=snapshots,
            current_price=price,
        )

    if (
        definition.strategy_type
        == RESEARCH_RULE_SPEC_V1.strategy_type
    ):
        return _research_rule_spec_signal(
            genome=genome,
            snapshots=snapshots,
            feature_history=feature_history,
        )

    if (
        definition.strategy_type
        == RESEARCH_ENTRY_GATE_OVERLAY_V1.strategy_type
    ):
        return _research_entry_gate_overlay_signal(
            genome=genome,
            snapshots=snapshots,
            current_price=price,
            feature_history=feature_history,
        )

    raise ValueError(
        f"No evaluator registered for {definition.strategy_type}"
    )
