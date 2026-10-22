from dataclasses import dataclass
from decimal import Decimal
from typing import Any

from app.domain.models import TradeAction
from app.services.market_regime import classify_point_in_time_regime
from app.services.seed_genome_capability import (
    SEED_GENOME_CAPABILITY_CONTRACTS,
)
from app.services.strategy_registry import (
    WEIGHTED_SIGNAL_V1,
    evaluate_registered_strategy,
    get_strategy_definition,
    reference_price_from_snapshots,
)

ZERO = Decimal("0")
ONE = Decimal("1")

HIGHER_TIMEFRAME_ENTRY_FILTER_V1 = "higher-timeframe-entry-filter-v1"
NEWS_SCORE_VERSION = "news-score-v2"
SCORE_NORMALIZATION_LEGACY_V1 = "legacy-retained-v1"
SCORE_NORMALIZATION_ACTIVE_V2 = "active-contributors-v2"
# PAPER/Shadow runtime only (decision 2026-10-20): a component that is
# unavailable or contributes exactly 0 (Macro "neutral", News without events)
# leaves the denominator, so the score reflects the evidence that exists.
# Never read from a genome, so replay and backtests keep their policy.
SCORE_NORMALIZATION_NONZERO_V3 = "paper-nonzero-contributors-v3"
REQUIRED_COMPONENT_GATE_V1 = "required-component-gate-v1"
# v2 enforces the gate whenever a contract resolves (seed lineage contract or
# explicit genome contract), also under legacy-retained-v1.
REQUIRED_COMPONENT_GATE_V2 = "required-component-gate-v2"
_GATED_COMPONENTS = ("quant", "news", "macro")
# Entry requires the genome's primary timeframe to reach the entry threshold
# and at least one confirmation timeframe to be positive. BUY-only veto;
# genomes without primary_timeframe keep the pre-filter behaviour.
PRIMARY_TIMEFRAME_ENTRY_FILTER_V1 = "primary-timeframe-entry-filter-v1"
# News can block an entry (score below veto_below) but never trigger one: the
# primary timeframe filter decides whether an entry is possible at all.
NEWS_ENTRY_FILTER_V1 = "news-entry-filter-v1"
_NEWS_ENTRY_FILTER = {"version": NEWS_ENTRY_FILTER_V1, "veto_below": -0.5}


SEED_AGENT_GENOMES: list[dict[str, Any]] = [
    {
        "lineage": "momentum-day",
        "trading_style": "day",
        "timeframe_weights": {"1": 0.40, "5": 0.30, "15": 0.20, "60": 0.10},
        "weights": {"quant": 1.5, "news": 0.5, "macro": 0.3, "chief": 0.9},
        "entry_threshold": 0.26,
        "exit_threshold": 0.22,
        "min_confidence": 0.26,
        "risk_per_trade_pct": 0.010,
        "entry_cash_pct": 0.10,
        "max_position_pct": 0.25,
        "stop_loss_pct": 0.018,
        "take_profit_rr": 2.0,
        "max_drawdown_pct": 0.18,
        "cooldown_minutes": 20,
    },
    {
        "lineage": "balanced-day",
        "trading_style": "day",
        # 1m removed (was 0.25); the rest rescaled proportionally to 1.0.
        "timeframe_weights": {"5": 0.40, "15": 0.40, "60": 0.20},
        "primary_timeframe": 15,
        "confirmation_timeframes": [5, 60],
        "news_entry_filter": dict(_NEWS_ENTRY_FILTER),
        "higher_timeframe_entry_filter": {
            "version": HIGHER_TIMEFRAME_ENTRY_FILTER_V1,
            "rules": [
                {
                    "timeframe_minutes": 240,
                    "allowed_biases": ["bullish", "neutral"],
                }
            ],
        },
        "weights": {"quant": 1.0, "news": 0.9, "macro": 0.7, "chief": 1.1},
        "entry_threshold": 0.34,
        "exit_threshold": 0.30,
        "min_confidence": 0.34,
        "risk_per_trade_pct": 0.008,
        "entry_cash_pct": 0.08,
        "max_position_pct": 0.20,
        "stop_loss_pct": 0.020,
        "take_profit_rr": 2.1,
        "max_drawdown_pct": 0.16,
        "cooldown_minutes": 30,
    },
    {
        "lineage": "news-reactive-day",
        "trading_style": "day",
        # 1m removed (was 0.35); the rest rescaled proportionally to 1.0
        # (6:5:2, rounded to three decimals).
        "timeframe_weights": {"5": 0.461, "15": 0.385, "60": 0.154},
        "primary_timeframe": 5,
        "confirmation_timeframes": [15, 60],
        "news_entry_filter": dict(_NEWS_ENTRY_FILTER),
        "weights": {"quant": 0.7, "news": 1.6, "macro": 0.6, "chief": 0.8},
        "entry_threshold": 0.31,
        "exit_threshold": 0.28,
        "min_confidence": 0.31,
        "risk_per_trade_pct": 0.008,
        "entry_cash_pct": 0.08,
        "max_position_pct": 0.18,
        "stop_loss_pct": 0.022,
        "take_profit_rr": 1.8,
        "max_drawdown_pct": 0.15,
        "cooldown_minutes": 30,
    },
    {
        "lineage": "conservative-day",
        "trading_style": "day",
        # 1m removed (was 0.15); the rest rescaled proportionally to 1.0
        # (5:7:5, rounded to three decimals).
        "timeframe_weights": {"5": 0.294, "15": 0.412, "60": 0.294},
        "primary_timeframe": 15,
        "confirmation_timeframes": [5, 60],
        "news_entry_filter": dict(_NEWS_ENTRY_FILTER),
        "higher_timeframe_entry_filter": {
            "version": HIGHER_TIMEFRAME_ENTRY_FILTER_V1,
            "rules": [
                {
                    "timeframe_minutes": 240,
                    "allowed_biases": ["bullish"],
                }
            ],
        },
        "weights": {"quant": 1.0, "news": 0.5, "macro": 0.5, "chief": 1.4},
        "entry_threshold": 0.48,
        "exit_threshold": 0.40,
        "min_confidence": 0.48,
        "risk_per_trade_pct": 0.005,
        "entry_cash_pct": 0.05,
        "max_position_pct": 0.12,
        "stop_loss_pct": 0.015,
        "take_profit_rr": 2.4,
        "max_drawdown_pct": 0.10,
        "cooldown_minutes": 45,
    },
    {
        "lineage": "macro-swing",
        "trading_style": "swing",
        "timeframe_weights": {"15": 0.40, "60": 0.60},
        "primary_timeframe": 60,
        "confirmation_timeframes": [15],
        "news_entry_filter": dict(_NEWS_ENTRY_FILTER),
        "higher_timeframe_entry_filter": {
            "version": HIGHER_TIMEFRAME_ENTRY_FILTER_V1,
            "rules": [
                {
                    "timeframe_minutes": 240,
                    "allowed_biases": ["bullish"],
                },
                {
                    "timeframe_minutes": 1440,
                    "allowed_biases": ["bullish", "neutral"],
                },
            ],
        },
        # Macro is a binary LLM label (MISSING_DETERMINISTIC_MACRO_SCORE):
        # 0.5 keeps it from reaching the entry threshold on its own, and the
        # 0.35 threshold keeps Quant alone from reaching it as well.
        "weights": {"quant": 0.6, "news": 0.8, "macro": 0.5, "chief": 0.9},
        "entry_threshold": 0.35,
        "exit_threshold": 0.27,
        "min_confidence": 0.30,
        "risk_per_trade_pct": 0.009,
        "entry_cash_pct": 0.07,
        "max_position_pct": 0.22,
        "stop_loss_pct": 0.030,
        "take_profit_rr": 2.2,
        "max_drawdown_pct": 0.18,
        "cooldown_minutes": 90,
    },
]


@dataclass(frozen=True)
class AgentSignal:
    action: TradeAction
    confidence: Decimal
    score: Decimal
    rationale: str
    snapshot: dict[str, Any]


def _d(value: Any, default: str = "0") -> Decimal:
    try:
        return Decimal(str(value))
    except Exception:
        return Decimal(default)


def _snapshot_for_interval(
    snapshots: dict[Any, dict[str, Any]],
    interval_minutes: int,
) -> dict[str, Any]:
    snapshot = snapshots.get(interval_minutes)
    if snapshot is None:
        snapshot = snapshots.get(str(interval_minutes))
    return snapshot if isinstance(snapshot, dict) else {}


def _higher_timeframe_entry_filter(
    *,
    genome: dict[str, Any],
    symbol_snapshots: dict[Any, dict[str, Any]],
) -> dict[str, Any]:
    config = genome.get("higher_timeframe_entry_filter")
    if not isinstance(config, dict):
        return {
            "version": HIGHER_TIMEFRAME_ENTRY_FILTER_V1,
            "enabled": False,
            "passed": True,
            "reason": "not_configured",
            "decision_effect": "entry_filter_only",
            "rules": [],
            "context": {},
        }

    version = str(config.get("version") or "").strip()
    rules = config.get("rules")
    if (
        version != HIGHER_TIMEFRAME_ENTRY_FILTER_V1
        or not isinstance(rules, list)
        or not rules
    ):
        return {
            "version": version or None,
            "enabled": True,
            "passed": False,
            "reason": "invalid_filter_configuration",
            "decision_effect": "entry_filter_only",
            "rules": [],
            "context": {},
        }

    evaluated_rules: list[dict[str, Any]] = []
    context: dict[str, dict[str, Any]] = {}
    first_failure: str | None = None

    for raw_rule in rules:
        if not isinstance(raw_rule, dict):
            first_failure = first_failure or "invalid_filter_rule"
            continue

        try:
            interval = int(raw_rule.get("timeframe_minutes"))
        except (TypeError, ValueError):
            first_failure = first_failure or "invalid_filter_rule"
            continue

        allowed_biases = {
            str(value).strip().lower()
            for value in (raw_rule.get("allowed_biases") or [])
            if str(value).strip().lower()
            in {"bullish", "neutral", "bearish"}
        }
        if interval <= 0 or not allowed_biases:
            first_failure = first_failure or "invalid_filter_rule"
            continue

        snapshot = _snapshot_for_interval(
            symbol_snapshots,
            interval,
        )
        if not snapshot:
            evaluated_rules.append(
                {
                    "timeframe_minutes": interval,
                    "available": False,
                    "allowed_biases": sorted(allowed_biases),
                    "passed": False,
                }
            )
            first_failure = (
                first_failure or "missing_required_timeframe"
            )
            continue

        bias = str(snapshot.get("bias") or "").strip().lower()
        bias_valid = bias in {"bullish", "neutral", "bearish"}
        passed = bias_valid and bias in allowed_biases
        context[str(interval)] = {
            "bias": bias if bias_valid else None,
            "score": snapshot.get("score"),
            "market_structure_version": snapshot.get(
                "market_structure_version"
            ),
            "nearest_support": snapshot.get("nearest_support"),
            "nearest_support_strength": snapshot.get(
                "nearest_support_strength"
            ),
            "nearest_support_distance_pct": snapshot.get(
                "nearest_support_distance_pct"
            ),
            "nearest_resistance": snapshot.get(
                "nearest_resistance"
            ),
            "nearest_resistance_strength": snapshot.get(
                "nearest_resistance_strength"
            ),
            "nearest_resistance_distance_pct": snapshot.get(
                "nearest_resistance_distance_pct"
            ),
        }
        evaluated_rules.append(
            {
                "timeframe_minutes": interval,
                "available": True,
                "bias": bias if bias_valid else None,
                "allowed_biases": sorted(allowed_biases),
                "passed": passed,
            }
        )
        if not bias_valid:
            first_failure = first_failure or "invalid_context_bias"
        elif not passed:
            first_failure = first_failure or "bias_not_allowed"

    passed = (
        first_failure is None
        and len(evaluated_rules) == len(rules)
        and all(bool(rule.get("passed")) for rule in evaluated_rules)
    )
    return {
        "version": HIGHER_TIMEFRAME_ENTRY_FILTER_V1,
        "enabled": True,
        "passed": passed,
        "reason": "passed" if passed else first_failure,
        "decision_effect": "entry_filter_only",
        "rules": evaluated_rules,
        "context": context,
    }


def _positive_interval(value: Any) -> int | None:
    if isinstance(value, bool):
        return None
    try:
        interval = int(value)
    except (TypeError, ValueError):
        return None
    return interval if interval > 0 else None


def evaluate_primary_timeframe_entry_filter(
    *,
    genome: dict[str, Any],
    symbol_snapshots: dict[Any, dict[str, Any]],
    entry_threshold: Decimal,
) -> dict[str, Any]:
    """BUY-only filter: the primary timeframe must trigger the entry.

    The primary timeframe's Quant score must reach the entry threshold and at
    least one confirmation timeframe must be positive. Missing snapshots or an
    invalid configuration fail closed. Live and replay call this function.
    """
    if "primary_timeframe" not in genome:
        return {
            "version": PRIMARY_TIMEFRAME_ENTRY_FILTER_V1,
            "enabled": False,
            "passed": True,
            "reason": "not_configured",
            "decision_effect": "entry_filter_only",
        }

    primary = _positive_interval(genome.get("primary_timeframe"))
    raw_confirmations = genome.get("confirmation_timeframes")
    confirmations = (
        [_positive_interval(value) for value in raw_confirmations]
        if isinstance(raw_confirmations, list)
        else []
    )
    if (
        primary is None
        or not confirmations
        or any(value is None for value in confirmations)
        or primary in confirmations
    ):
        return {
            "version": PRIMARY_TIMEFRAME_ENTRY_FILTER_V1,
            "enabled": True,
            "passed": False,
            "reason": "invalid_filter_configuration",
            "decision_effect": "entry_filter_only",
        }

    def score_of(interval: int) -> Decimal | None:
        snapshot = _snapshot_for_interval(symbol_snapshots, interval)
        if not snapshot or snapshot.get("score") is None:
            return None
        return max(-ONE, min(ONE, _d(snapshot.get("score"))))

    primary_score = score_of(primary)
    confirmation_scores = {
        str(interval): score_of(interval) for interval in confirmations
    }
    if primary_score is None:
        reason = "missing_primary_timeframe"
    elif primary_score < entry_threshold:
        reason = "primary_timeframe_below_threshold"
    elif all(score is None for score in confirmation_scores.values()):
        reason = "missing_confirmation_timeframes"
    elif not any(
        score is not None and score > ZERO
        for score in confirmation_scores.values()
    ):
        reason = "no_positive_confirmation"
    else:
        reason = "passed"
    return {
        "version": PRIMARY_TIMEFRAME_ENTRY_FILTER_V1,
        "enabled": True,
        "passed": reason == "passed",
        "reason": reason,
        "decision_effect": "entry_filter_only",
        "primary_timeframe": primary,
        "primary_score": (
            None if primary_score is None else float(primary_score)
        ),
        "threshold": float(entry_threshold),
        "confirmation_scores": {
            key: None if value is None else float(value)
            for key, value in confirmation_scores.items()
        },
    }


def evaluate_news_entry_filter(
    *,
    genome: dict[str, Any],
    news: Decimal,
    news_available: bool,
) -> dict[str, Any]:
    """BUY-only filter: strongly negative News blocks an entry.

    Unavailable News carries no evidence and never vetoes; whether News is
    required at all is the required-component gate's decision.
    """
    config = genome.get("news_entry_filter")
    if not isinstance(config, dict):
        return {
            "version": NEWS_ENTRY_FILTER_V1,
            "enabled": False,
            "passed": True,
            "reason": "not_configured",
            "decision_effect": "entry_filter_only",
        }
    try:
        veto_below = Decimal(str(config.get("veto_below")))
        valid = (
            str(config.get("version") or "") == NEWS_ENTRY_FILTER_V1
            and veto_below.is_finite()
            and -ONE <= veto_below <= ZERO
        )
    except Exception:
        valid = False
    if not valid:
        return {
            "version": NEWS_ENTRY_FILTER_V1,
            "enabled": True,
            "passed": False,
            "reason": "invalid_filter_configuration",
            "decision_effect": "entry_filter_only",
        }
    if not news_available:
        reason = "news_unavailable"
    elif news < veto_below:
        reason = "news_below_veto"
    else:
        reason = "passed"
    return {
        "version": NEWS_ENTRY_FILTER_V1,
        "enabled": True,
        "passed": reason != "news_below_veto",
        "reason": reason,
        "decision_effect": "entry_filter_only",
        "news_score": float(news) if news_available else None,
        "veto_below": float(veto_below),
    }


def news_unavailable_reason(news_output: Any) -> str | None:
    """Return why a persisted News output cannot contribute, if it cannot.

    A neutral fallback written because the required Market Intelligence
    snapshot was missing, or because the provider budget was exhausted, is
    not real neutral evidence and must not be reported as available.
    """
    if not isinstance(news_output, dict) or not news_output:
        return "news_output_missing"
    if news_output.get("provider_budget_reason"):
        return "news_provider_budget_fallback"
    snapshot = news_output.get("market_intel_snapshot")
    if (
        isinstance(snapshot, dict)
        and snapshot.get("required") is True
        and snapshot.get("available") is not True
    ):
        return "market_intel_snapshot_missing"
    return None


def macro_unavailable_reason(macro_output: Any) -> str | None:
    """Return why a persisted Macro output cannot contribute, if it cannot."""
    if not isinstance(macro_output, dict) or not macro_output:
        return "macro_output_missing"
    if macro_output.get("agent_disabled") is True:
        return str(
            macro_output.get("disabled_reason")
            or "macro_agent_unavailable"
        )
    if macro_output.get("provider_budget_reason"):
        return "macro_provider_budget_fallback"
    return None


def _required_component_contract(
    genome: dict[str, Any],
) -> tuple[list[str] | None, str]:
    explicit = genome.get("required_components")
    if explicit is not None:
        if not isinstance(explicit, list) or not explicit:
            return None, "invalid_genome_contract"
        required = [str(item).strip().lower() for item in explicit]
        if any(item not in _GATED_COMPONENTS for item in required):
            return None, "invalid_genome_contract"
        return sorted(set(required)), "genome"
    contract = SEED_GENOME_CAPABILITY_CONTRACTS.get(
        str(genome.get("lineage") or "").strip()
    )
    if contract is None:
        return None, "missing"
    return list(contract["required"]), "seed_lineage_contract"


def evaluate_required_component_gate(
    *,
    genome: dict[str, Any],
    normalization_policy: str,
    contribution_available: dict[str, bool],
) -> dict[str, Any]:
    """Component capability gate, separate from normalization and threshold.

    ``active-contributors-v2`` rescales the score over available components,
    which would otherwise let a lineage BUY without a component its strategy
    requires (for example balanced-day without Macro). Under v2 the gate is
    therefore always enforced and fails closed when no contract resolves.
    Since required-component-gate-v2 the gate is also enforced under legacy
    v1 whenever a contract resolves (every seed lineage), so a missing
    required component blocks BUY instead of silently diluting the score.
    Legacy v1 without a resolvable contract stays observational unless the
    genome explicitly opts in through ``required_component_gate_policy``.
    """
    required, source = _required_component_contract(genome)
    enforced = (
        normalization_policy
        in {SCORE_NORMALIZATION_ACTIVE_V2, SCORE_NORMALIZATION_NONZERO_V3}
        or str(genome.get("required_component_gate_policy") or "").strip()
        == REQUIRED_COMPONENT_GATE_V1
        or required is not None
    )
    if required is None:
        return {
            "version": REQUIRED_COMPONENT_GATE_V2,
            "mode": "enforced" if enforced else "observe_only",
            "decision_effect": "entry_filter_only",
            "contract_source": source,
            "required_components": [],
            "missing_required_components": [],
            "passed": False,
            "reason": "required_component_contract_unresolved",
        }
    missing = [
        role
        for role in required
        if not bool(contribution_available.get(role))
    ]
    return {
        "version": REQUIRED_COMPONENT_GATE_V2,
        "mode": "enforced" if enforced else "observe_only",
        "decision_effect": "entry_filter_only",
        "contract_source": source,
        "required_components": required,
        "missing_required_components": missing,
        "passed": not missing,
        "reason": (
            "passed"
            if not missing
            else "required_component_unavailable"
        ),
    }


# Public name so replay calls the exact live filter instead of a copy.
evaluate_higher_timeframe_entry_filter = _higher_timeframe_entry_filter


def _signed_label(value: str) -> Decimal:
    normalized = value.strip().lower()
    if normalized in {"bullish", "risk_on", "buy"}:
        return ONE
    if normalized in {"bearish", "risk_off", "sell"}:
        return -ONE
    return ZERO


def _news_score(
    news: dict[str, Any],
    symbol: str,
) -> Decimal:
    score = ZERO

    for event in news.get("events") or []:
        if not isinstance(event, dict):
            continue
        if event.get("is_observation") is True:
            continue

        direction = _signed_label(
            str(event.get("impact") or "")
        )
        if direction == ZERO:
            continue

        event_symbols = {
            str(item).upper()
            for item in (event.get("symbols") or [])
        }
        if event_symbols and symbol.upper() not in event_symbols:
            continue

        strength = max(
            ZERO,
            min(ONE, _d(event.get("event_risk"), "0")),
        )
        if strength <= ZERO:
            continue

        score += direction * strength

    return max(-ONE, min(ONE, score))


def _quant_score(
    *,
    quant_analysis: dict[str, Any],
    quant_context: dict[str, Any],
    genome: dict[str, Any],
    symbol: str,
) -> tuple[Decimal, dict[str, float]]:
    raw_symbol = quant_context.get(symbol) or {}
    weights = genome.get("timeframe_weights") or {}
    weighted = ZERO
    total = ZERO
    used: dict[str, float] = {}

    if isinstance(raw_symbol, dict):
        for interval, snapshot in raw_symbol.items():
            if not isinstance(snapshot, dict):
                continue
            weight = _d(weights.get(str(interval)), "0")
            if weight <= ZERO:
                continue
            score = max(
                -ONE,
                min(ONE, _d(snapshot.get("score"), "0")),
            )
            weighted += score * weight
            total += weight
            used[str(interval)] = float(score)

    if total > ZERO:
        return max(-ONE, min(ONE, weighted / total)), used

    item = (quant_analysis.get("symbols") or {}).get(symbol) or {}
    direction = _signed_label(str(item.get("bias") or ""))
    strength = max(
        ZERO,
        min(ONE, _d(item.get("strength"), "0")),
    )
    return direction * strength, used


def _chief_score(
    final_decisions: dict[str, Any],
    symbol: str,
) -> Decimal:
    for item in final_decisions.get("decisions") or []:
        if str(item.get("symbol") or "").upper() != symbol.upper():
            continue
        direction = _signed_label(str(item.get("action") or ""))
        confidence = max(
            ZERO,
            min(ONE, _d(item.get("confidence"), "0")),
        )
        return direction * confidence
    return ZERO


def _critic_guard(
    critic: dict[str, Any],
    symbol: str,
) -> tuple[str, bool, str]:
    global_risk = str(critic.get("risk_level") or "low").strip().lower()
    if global_risk not in {"low", "medium", "high"}:
        global_risk = "low"

    per_symbol = critic.get("per_symbol") or {}
    item = per_symbol.get(symbol) if isinstance(per_symbol, dict) else None
    if not isinstance(item, dict):
        item = {}

    risk_level = str(
        item.get("risk_level")
        or item.get("risk")
        or global_risk
    ).strip().lower()
    if risk_level not in {"low", "medium", "high"}:
        risk_level = global_risk

    block_entry = item.get("block_entry") is True
    warning = str(item.get("warning") or "").strip()[:400]
    return risk_level, block_entry, warning


SCORE_COMPONENTS = ("quant", "news", "macro", "chief")
# Recorded in every weighted decision snapshot so persisted scores computed
# before and after the availability fix remain distinguishable.
SCORE_FORMULA_VERSION = "score-agent-availability-v2"


@dataclass(frozen=True)
class ScoreResult:
    score: Decimal
    numerator: Decimal
    denominator: Decimal
    denominator_components: dict[str, Decimal]
    weights: dict[str, Decimal]
    weighted_terms: dict[str, Decimal]
    component_contributions: dict[str, Decimal]


def score_agent(
    *,
    genome: dict[str, Any],
    quant: Decimal | None,
    news: Decimal | None,
    macro: Decimal | None,
    chief: Decimal | None,
    component_availability: dict[str, bool],
    normalization_policy: str,
    exclude_python_chief_reserve: bool,
) -> ScoreResult:
    """Pure weighted component score shared by live and replay.

    Only an available component adds a numerator term; an unavailable one
    never does, whatever value it carries. A missing availability entry is
    unavailable (fail-closed). An available component without a value is a
    caller error. Whether a weight stays in the denominator is decided by
    the normalization policy, ``component_availability`` and
    ``exclude_python_chief_reserve``.
    """
    configured = genome.get("weights") or {}
    weights = {
        role: _d(configured.get(role), "1")
        for role in SCORE_COMPONENTS
    }
    values = {
        "quant": quant,
        "news": news,
        "macro": macro,
        "chief": chief,
    }

    if normalization_policy == SCORE_NORMALIZATION_ACTIVE_V2:
        denominator_components = {
            role: (
                abs(weights[role])
                if component_availability.get(role)
                else ZERO
            )
            for role in SCORE_COMPONENTS
        }
    elif normalization_policy == SCORE_NORMALIZATION_NONZERO_V3:
        denominator_components = {
            role: (
                abs(weights[role])
                if component_availability.get(role)
                and values[role] is not None
                and values[role] != ZERO
                else ZERO
            )
            for role in SCORE_COMPONENTS
        }
    else:
        # Legacy v1 deliberately retains the weights of components that are
        # temporarily unavailable (News/Macro outage, a failed legacy AI
        # chief): losing evidence dilutes the score instead of inflating it.
        #
        # In Python-Chief mode the chief is structurally absent, not
        # temporarily missing, so its weight is excluded. This is keyed on
        # the decision engine rather than on chief availability: when the
        # legacy AI chief is configured but fails, dropping its weight would
        # inflate the score exactly when evidence is missing (fail-open).
        #
        # Historical score scale: persisted decisions keep their stored
        # score, denominator and SCORE_FORMULA_VERSION and are never
        # recomputed; only new evaluations use this denominator.
        denominator_components = {
            role: (
                ZERO
                if role == "chief" and exclude_python_chief_reserve
                else abs(weights[role])
            )
            for role in SCORE_COMPONENTS
        }

    denominator = sum(
        denominator_components.values(),
        ZERO,
    )
    if denominator <= ZERO:
        denominator = ONE

    weighted_terms: dict[str, Decimal] = {}
    for role in SCORE_COMPONENTS:
        if not component_availability.get(role):
            continue
        value = values[role]
        if value is None:
            raise ValueError(
                f"score component {role} is available but has no value"
            )
        weighted_terms[role] = value * weights[role]
    numerator: Decimal | None = None
    for term in weighted_terms.values():
        numerator = term if numerator is None else numerator + term
    if numerator is None:
        numerator = ZERO

    score = numerator / denominator
    score = max(-ONE, min(ONE, score))

    return ScoreResult(
        score=score,
        numerator=numerator,
        denominator=denominator,
        denominator_components=denominator_components,
        weights=weights,
        weighted_terms=weighted_terms,
        component_contributions={
            role: term / denominator
            for role, term in weighted_terms.items()
        },
    )


def evaluate_agent_signal(
    *,
    genome: dict[str, Any],
    symbol: str,
    intelligence_run: dict[str, Any],
    paper_execution_authorized: bool = False,
    feature_history: dict[
        int,
        list[dict[str, Any]],
    ] | None = None,
    runtime_score_normalization: str | None = None,
    autonomous_trader_authorized: bool = False,
) -> AgentSignal:
    """Decide one symbol for one agent.

    ``autonomous_trader_authorized`` is set by the colony only for the
    verified Agent #1 identity; any other agent carrying an
    ``autonomous_trader_v1`` genome holds (docs/agent1-autonomous-trader.md).

    ``runtime_score_normalization`` is passed by the PAPER colony and PAPER
    Shadow only. ``paper-nonzero-contributors-v3`` applies to a
    weighted_signal_v1 genome without an explicit
    ``score_normalization_policy`` whose required-component contract
    resolves (so the gate keeps blocking BUY without a required component);
    anything else keeps the genome's policy.
    """
    quant_context = intelligence_run.get("quant_context") or {}
    symbol_snapshots = quant_context.get(symbol) or {}
    deterministic_regime = classify_point_in_time_regime(
        symbol_snapshots
        if isinstance(symbol_snapshots, dict)
        else {}
    )

    definition = get_strategy_definition(genome)
    if definition.strategy_type != WEIGHTED_SIGNAL_V1.strategy_type:

        if (
            definition.strategy_type == "autonomous_trader_v1"
            and not autonomous_trader_authorized
        ):
            return AgentSignal(
                action=TradeAction.HOLD,
                confidence=ZERO,
                score=ZERO,
                rationale=(
                    "strategy_type=autonomous_trader_v1 requires the "
                    "verified Agent #1 identity"
                ),
                snapshot={
                    "strategy_type": definition.strategy_type,
                    "autonomous_trader_authorized": False,
                    "paper_entry_allowed": False,
                    "deterministic_market_regime": (
                        deterministic_regime
                    ),
                },
            )

        if definition.research_only and not paper_execution_authorized:
            return AgentSignal(
                action=TradeAction.HOLD,
                confidence=ZERO,
                score=ZERO,
                rationale=(
                    f"strategy_type={definition.strategy_type} is research-only"
                ),
                snapshot={
                    "strategy_type": definition.strategy_type,
                    "research_only": True,
                    "paper_execution_authorized": False,
                    "paper_entry_allowed": False,
                    "deterministic_market_regime": (
                        deterministic_regime
                    ),
                },
            )

        registered = evaluate_registered_strategy(
            genome=genome,
            snapshots=symbol_snapshots,
            current_price=reference_price_from_snapshots(
                symbol_snapshots
            ),
            feature_history=feature_history,
        )
        if registered is None:
            raise ValueError(
                f"No registered evaluator for {definition.strategy_type}"
            )
        return AgentSignal(
            action=registered.action,
            confidence=registered.confidence,
            score=registered.score,
            rationale=registered.rationale,
            snapshot={
                **registered.snapshot,
                "research_only": definition.research_only,
                "paper_execution_authorized": (
                    paper_execution_authorized
                ),
                "deterministic_market_regime": (
                    deterministic_regime
                ),
            },
        )

    outputs = {
        str(item.get("role")): item.get("output") or {}
        for item in intelligence_run.get("outputs") or []
        if isinstance(item, dict)
    }

    quant, timeframe_scores = _quant_score(
        quant_analysis=outputs.get("quant", {}),
        quant_context=intelligence_run.get("quant_context") or {},
        genome=genome,
        symbol=symbol,
    )
    news = _news_score(outputs.get("news", {}), symbol)
    macro = _signed_label(
        str(
            outputs.get("macro", {}).get(
                "macro_regime",
                "neutral",
            )
        )
    )

    final_decisions = intelligence_run.get("final_decisions") or {}
    python_chief_enabled = (
        final_decisions.get("decision_engine")
        == "python_agent_strategy_v2"
    )

    weights = genome.get("weights") or {}
    w_quant = _d(weights.get("quant"), "1")
    w_news = _d(weights.get("news"), "1")
    w_macro = _d(weights.get("macro"), "1")
    w_chief = _d(weights.get("chief"), "1")

    if python_chief_enabled:
        chief = ZERO
        critic_risk_level, critic_block_entry, critic_warning = _critic_guard(
            outputs.get("critic", {}),
            symbol,
        )
        event_risk = max(
            ZERO,
            min(
                ONE,
                _d(outputs.get("news", {}).get("event_risk"), "0"),
            ),
        )
    else:
        chief = _chief_score(final_decisions, symbol)
        critic_risk_level = "low"
        critic_block_entry = False
        critic_warning = ""
        event_risk = ZERO

    normalization_policy = str(
        genome.get("score_normalization_policy")
        or SCORE_NORMALIZATION_LEGACY_V1
    ).strip()
    if normalization_policy not in {
        SCORE_NORMALIZATION_LEGACY_V1,
        SCORE_NORMALIZATION_ACTIVE_V2,
    }:
        normalization_policy = SCORE_NORMALIZATION_LEGACY_V1
    runtime_normalization: dict[str, Any] | None = None
    if runtime_score_normalization == SCORE_NORMALIZATION_NONZERO_V3:
        explicit = genome.get("score_normalization_policy")
        contract, _ = _required_component_contract(genome)
        applied = not explicit and contract is not None
        if applied:
            normalization_policy = SCORE_NORMALIZATION_NONZERO_V3
        runtime_normalization = {
            "requested": SCORE_NORMALIZATION_NONZERO_V3,
            "applied": applied,
            "reason": (
                "applied"
                if applied
                else "genome_explicit_policy"
                if explicit
                else "required_component_contract_unresolved"
            ),
        }

    contribution_available = {
        "quant": bool(
            isinstance(symbol_snapshots, dict)
            and symbol_snapshots
        )
        or bool(outputs.get("quant")),
        "news": news_unavailable_reason(outputs.get("news")) is None,
        "macro": macro_unavailable_reason(outputs.get("macro")) is None,
        "chief": not python_chief_enabled
        and bool(final_decisions.get("decisions")),
    }

    scored = score_agent(
        genome=genome,
        quant=quant,
        news=news,
        macro=macro,
        chief=chief,
        component_availability=contribution_available,
        normalization_policy=normalization_policy,
        exclude_python_chief_reserve=python_chief_enabled,
    )
    denominator_components = scored.denominator_components
    denominator = scored.denominator
    score = scored.score

    entry_threshold = _d(
        genome.get("entry_threshold"),
        "0.35",
    )
    exit_threshold = _d(
        genome.get("exit_threshold"),
        "0.30",
    )

    if score >= entry_threshold:
        action = TradeAction.BUY
        confidence = abs(score)
    elif score <= -exit_threshold:
        action = TradeAction.SELL
        confidence = abs(score)
    else:
        action = TradeAction.HOLD
        confidence = ONE - min(ONE, abs(score))

    critic_veto_applied = False
    if (
        python_chief_enabled
        and critic_block_entry
        and action == TradeAction.BUY
    ):
        action = TradeAction.HOLD
        critic_veto_applied = True

    required_component_gate = evaluate_required_component_gate(
        genome=genome,
        normalization_policy=normalization_policy,
        contribution_available=contribution_available,
    )
    required_component_veto_applied = False
    if (
        action == TradeAction.BUY
        and required_component_gate["mode"] == "enforced"
        and not required_component_gate["passed"]
    ):
        action = TradeAction.HOLD
        required_component_veto_applied = True

    higher_timeframe_filter = _higher_timeframe_entry_filter(
        genome=genome,
        symbol_snapshots=(
            symbol_snapshots
            if isinstance(symbol_snapshots, dict)
            else {}
        ),
    )
    higher_timeframe_veto_applied = False
    if (
        action == TradeAction.BUY
        and higher_timeframe_filter["enabled"]
        and not higher_timeframe_filter["passed"]
    ):
        action = TradeAction.HOLD
        higher_timeframe_veto_applied = True

    primary_timeframe_filter = evaluate_primary_timeframe_entry_filter(
        genome=genome,
        symbol_snapshots=(
            symbol_snapshots
            if isinstance(symbol_snapshots, dict)
            else {}
        ),
        entry_threshold=entry_threshold,
    )
    primary_timeframe_veto_applied = False
    if (
        action == TradeAction.BUY
        and primary_timeframe_filter["enabled"]
        and not primary_timeframe_filter["passed"]
    ):
        action = TradeAction.HOLD
        primary_timeframe_veto_applied = True

    news_filter = evaluate_news_entry_filter(
        genome=genome,
        news=news,
        news_available=contribution_available["news"],
    )
    news_veto_applied = False
    if (
        action == TradeAction.BUY
        and news_filter["enabled"]
        and not news_filter["passed"]
    ):
        action = TradeAction.HOLD
        news_veto_applied = True

    components = {
        "quant": float(quant),
        "news": float(news),
        "macro": float(macro),
    }
    score_weights = {
        "quant": float(w_quant),
        "news": float(w_news),
        "macro": float(w_macro),
    }
    if python_chief_enabled:
        score_weights["neutral_reserve"] = float(w_chief)
    else:
        components["chief"] = float(chief)
        score_weights["chief"] = float(w_chief)

    snapshot = {
        "decision_engine": (
            "python_weighted_v2"
            if python_chief_enabled
            else "legacy_ai_chief_v1"
        ),
        "python_chief_trader_enabled": python_chief_enabled,
        "llm_synthesis_used_for_decision": not python_chief_enabled,
        "components": components,
        "weights": score_weights,
        "score_normalization_policy": normalization_policy,
        "runtime_score_normalization": runtime_normalization,
        "score_formula_version": SCORE_FORMULA_VERSION,
        "score_denominator": float(denominator),
        "score_denominator_components": {
            key: float(value)
            for key, value in denominator_components.items()
        },
        "score_contribution_available": contribution_available,
        "event_risk": float(event_risk),
        "news_score_version": NEWS_SCORE_VERSION,
        "critic_risk_level": critic_risk_level,
        "critic_block_entry": critic_block_entry,
        "critic_warning": critic_warning,
        "critic_veto_applied": critic_veto_applied,
        "required_component_gate": required_component_gate,
        "required_component_veto_applied": (
            required_component_veto_applied
        ),
        "higher_timeframe_entry_filter": higher_timeframe_filter,
        "higher_timeframe_veto_applied": (
            higher_timeframe_veto_applied
        ),
        "primary_timeframe_entry_filter": primary_timeframe_filter,
        "primary_timeframe_veto_applied": (
            primary_timeframe_veto_applied
        ),
        "news_entry_filter": news_filter,
        "news_veto_applied": news_veto_applied,
        "entry_threshold": float(entry_threshold),
        "exit_threshold": float(exit_threshold),
        "timeframe_scores": timeframe_scores,
        "timeframe_weights": genome.get("timeframe_weights") or {},
        "deterministic_market_regime": deterministic_regime,
    }

    rationale = (
        f"strategy_score={score:.4f}; "
        f"quant={quant:.3f}; news={news:.3f}; "
        f"macro={macro:.3f}; "
        f"decision_engine={snapshot['decision_engine']}"
    )
    if python_chief_enabled:
        rationale += (
            f"; event_risk={event_risk:.3f}; "
            f"critic_risk={critic_risk_level}; "
            f"critic_block_entry={critic_block_entry}"
        )
    else:
        rationale += f"; chief={chief:.3f}"

    if required_component_veto_applied:
        rationale += (
            "; required_component_gate=block:"
            + ",".join(
                required_component_gate["missing_required_components"]
            )
            if required_component_gate["missing_required_components"]
            else "; required_component_gate=block:"
            + required_component_gate["reason"]
        )

    if higher_timeframe_filter["enabled"]:
        rationale += (
            "; htf_entry_filter="
            + (
                "pass"
                if higher_timeframe_filter["passed"]
                else "block"
            )
            + f":{higher_timeframe_filter['reason']}"
        )

    if primary_timeframe_filter["enabled"]:
        rationale += (
            "; primary_tf_filter="
            + ("pass" if primary_timeframe_filter["passed"] else "block")
            + f":{primary_timeframe_filter['reason']}"
        )
    if news_veto_applied:
        rationale += "; news_entry_filter=block:news_below_veto"

    return AgentSignal(
        action=action,
        confidence=confidence,
        score=score,
        rationale=rationale,
        snapshot=snapshot,
    )

