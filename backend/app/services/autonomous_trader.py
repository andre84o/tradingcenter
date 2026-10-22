"""Agent #1 Autonomous Trader v1 (docs/agent1-autonomous-trader.md).

One bounded PAPER experiment for exactly one agent, identified by its
persistent ``agents.id`` and ``agent_number`` (never by lineage alone):

- her own deterministic BUY/SELL/HOLD decision from closed-candle Quant
  snapshots (``autonomous_trader_v1``) with no News, Macro, Chief Trader,
  Critic or AI-confidence input;
- a strict, bounded genome she may change herself (thresholds, indicator and
  timeframe selection/weights, confirmation filters, size, risk, stop,
  target, exit method, cooldown) — every value is checked here and the
  capital limits live outside the genome in
  ``autonomous_trader_risk_policy``;
- a deterministic runtime risk adaptation (more cautious after losses, more
  risk only with enough own evidence, never above the fixed policy);
- deterministic hypotheses from her own outcomes, HOLD near misses and the
  Knowledge Bank, each turned into single-parameter children that the
  isolated research runner validates against her active genome.

Everything here is pure. Persistence lives in
``autonomous_trader_repository``; the colony, learning worker and research
runner only call in when ``AGENT1_AUTONOMOUS_TRADER_ENABLED=true``.
"""

from __future__ import annotations

from copy import deepcopy
from decimal import Decimal, InvalidOperation
from typing import Any
from uuid import UUID

from app.domain.models import TradeAction
from app.services.agent_strategy import (
    HIGHER_TIMEFRAME_ENTRY_FILTER_V1,
    evaluate_higher_timeframe_entry_filter,
    evaluate_primary_timeframe_entry_filter,
)
from app.services.autonomous_trader_risk_policy import (
    AUTONOMOUS_TRADER_RISK_POLICY,
    AUTONOMOUS_TRADER_RISK_POLICY_VERSION,
    genome_risk_violations,
)
from app.services.knowledge_bank import canonical_fingerprint
from app.services.strategy_registry import StrategySignal

ZERO = Decimal("0")
ONE = Decimal("1")

AUTONOMOUS_TRADER_STRATEGY_TYPE = "autonomous_trader_v1"
AUTONOMOUS_TRADER_GENOME_VERSION = "autonomous-trader-genome-v1"
AUTONOMOUS_TRADER_SIGNAL_VERSION = "autonomous-trader-signal-v1"
AUTONOMOUS_TRADER_IDENTITY_VERSION = "agent1-autonomous-identity-v1"
RISK_ADAPTATION_VERSION = "autonomous-risk-adaptation-v1"
DIAGNOSIS_VERSION = "autonomous-trader-diagnosis-v1"
# Research lineage of her validation experiments, separate from the seed
# lineage so Evidence Policy and Knowledge never mix her children with the
# conservative-day seed track.
AUTONOMOUS_TRADER_RESEARCH_LINEAGE = "agent1-autonomous-trader"

# Same cut-offs as the Quant snapshot bias.
BIAS_THRESHOLD = Decimal("0.25")

# Timeframes the colony guarantees fresh every cycle (QUANT_TIMEFRAMES).
SCORING_TIMEFRAMES = (1, 5, 15, 60)
# Context timeframes a higher-timeframe confirmation may use.
CONFIRMATION_FILTER_TIMEFRAMES = (60, 240, 1440)
ALLOWED_TRADING_STYLES = ("day",)
_BIASES = ("bullish", "neutral", "bearish")


def _d(value: Any) -> Decimal | None:
    if value is None or isinstance(value, bool):
        return None
    try:
        parsed = Decimal(str(value))
    except (InvalidOperation, TypeError, ValueError):
        return None
    return parsed if parsed.is_finite() else None


def _clip(value: Decimal) -> Decimal:
    return max(-ONE, min(ONE, value))


# ---------------------------------------------------------------- indicators
# Each indicator maps one stored closed-candle Quant snapshot to [-1, 1], or
# None when its inputs are missing. Order-book imbalance is deliberately not
# offered: historical replay cannot reconstruct it, so a strategy using it
# could not be validated faithfully.


def _rsi(snapshot: dict[str, Any]) -> Decimal | None:
    rsi = _d(snapshot.get("rsi_14"))
    return None if rsi is None else _clip((rsi - Decimal("50")) / 20)


def _macd(snapshot: dict[str, Any]) -> Decimal | None:
    histogram = _d(snapshot.get("macd_histogram"))
    atr = _d(snapshot.get("atr_14"))
    if histogram is None or atr is None or atr <= ZERO:
        return None
    return _clip(histogram / atr)


def _momentum(snapshot: dict[str, Any]) -> Decimal | None:
    momentum = _d(snapshot.get("momentum_10_pct"))
    atr = _d(snapshot.get("atr_14"))
    close = _d(snapshot.get("close_price"))
    if momentum is None or atr is None or close is None or close <= ZERO:
        return None
    scale = max(atr / close * 100 * 2, Decimal("0.01"))
    return _clip(momentum / scale)


def _vwap(snapshot: dict[str, Any]) -> Decimal | None:
    close = _d(snapshot.get("close_price"))
    vwap = _d(snapshot.get("vwap_20"))
    atr = _d(snapshot.get("atr_14"))
    if close is None or vwap is None or atr is None or atr <= ZERO:
        return None
    return _clip((close - vwap) / atr)


def _ema_200_trend(snapshot: dict[str, Any]) -> Decimal | None:
    if snapshot.get("ema_200_warmup_complete") is not True:
        return None
    distance = _d(snapshot.get("ema_200_distance_pct"))
    return None if distance is None else _clip(distance / 5)


def _ema_50_trend(snapshot: dict[str, Any]) -> Decimal | None:
    distance = _d(snapshot.get("ema_50_distance_pct"))
    return None if distance is None else _clip(distance / 3)


def _bollinger(snapshot: dict[str, Any]) -> Decimal | None:
    close = _d(snapshot.get("close_price"))
    middle = _d(snapshot.get("bollinger_middle_20"))
    upper = _d(snapshot.get("bollinger_upper_20"))
    lower = _d(snapshot.get("bollinger_lower_20"))
    if None in (close, middle, upper, lower) or upper <= lower:
        return None
    return _clip((close - middle) / ((upper - lower) / 2))


INDICATORS = {
    "rsi": _rsi,
    "macd": _macd,
    "momentum": _momentum,
    "vwap": _vwap,
    "ema_200_trend": _ema_200_trend,
    "ema_50_trend": _ema_50_trend,
    "bollinger": _bollinger,
}


# ---------------------------------------------------------------- bounds
# (minimum, maximum, mutation step, integer). Risk keys are also capped by
# the fixed policy; these bounds can only be narrower, never wider.
NUMERIC_BOUNDS: dict[str, tuple[Decimal, Decimal, Decimal, bool]] = {
    "entry_threshold": (Decimal("0.10"), Decimal("0.90"), Decimal("0.02"), False),
    "exit_threshold": (Decimal("0.05"), Decimal("0.90"), Decimal("0.02"), False),
    "min_confidence": (Decimal("0.05"), Decimal("0.90"), Decimal("0.02"), False),
    "stop_loss_pct": (
        AUTONOMOUS_TRADER_RISK_POLICY.min_stop_loss_pct,
        AUTONOMOUS_TRADER_RISK_POLICY.max_stop_loss_pct,
        Decimal("0.0025"),
        False,
    ),
    "take_profit_rr": (Decimal("1.0"), Decimal("5.0"), Decimal("0.2"), False),
    "risk_per_trade_pct": (
        Decimal("0.001"),
        AUTONOMOUS_TRADER_RISK_POLICY.max_risk_per_trade_pct,
        Decimal("0.001"),
        False,
    ),
    "entry_cash_pct": (
        Decimal("0.01"),
        AUTONOMOUS_TRADER_RISK_POLICY.max_entry_cash_pct,
        Decimal("0.01"),
        False,
    ),
    "max_position_pct": (
        Decimal("0.01"),
        AUTONOMOUS_TRADER_RISK_POLICY.max_position_pct,
        Decimal("0.01"),
        False,
    ),
    "max_drawdown_pct": (
        Decimal("0.02"),
        AUTONOMOUS_TRADER_RISK_POLICY.max_drawdown_pct,
        Decimal("0.01"),
        False,
    ),
    "cooldown_minutes": (Decimal("5"), Decimal("1440"), Decimal("15"), True),
    "min_volume_ratio": (Decimal("0.5"), Decimal("3.0"), Decimal("0.1"), False),
}
INDICATOR_WEIGHT_BOUNDS = (Decimal("0"), Decimal("3"), Decimal("0.25"))
TIMEFRAME_WEIGHT_BOUNDS = (Decimal("0"), Decimal("1"), Decimal("0.05"))
RISK_ADAPTATION_BOUNDS: dict[str, tuple[Decimal, Decimal, bool]] = {
    "loss_streak_reduce_after": (Decimal("2"), Decimal("10"), True),
    "loss_streak_multiplier": (Decimal("0.10"), Decimal("1.0"), False),
    "evidence_min_outcomes": (Decimal("20"), Decimal("500"), True),
    "evidence_min_profit_factor": (Decimal("1.1"), Decimal("5.0"), False),
    "max_scale_up": (
        Decimal("1.0"),
        AUTONOMOUS_TRADER_RISK_POLICY.max_risk_multiplier,
        False,
    ),
}

ALLOWED_GENOME_KEYS = frozenset(
    {
        "strategy_type",
        "autonomous_genome_version",
        "lineage",
        "trading_style",
        "indicator_weights",
        "timeframe_weights",
        "primary_timeframe",
        "confirmation_timeframes",
        "higher_timeframe_entry_filter",
        "min_volume_ratio",
        "entry_threshold",
        "exit_threshold",
        "exit_on_signal",
        "min_confidence",
        "risk_per_trade_pct",
        "entry_cash_pct",
        "max_position_pct",
        "stop_loss_pct",
        "take_profit_rr",
        "cooldown_minutes",
        "max_drawdown_pct",
        "risk_adaptation",
    }
)
# Keys that would reintroduce shared AI/News/Macro inputs or research-only
# execution semantics. Named explicitly so the rejection reason is clear.
FORBIDDEN_GENOME_KEYS = frozenset(
    {
        "weights",
        "news_entry_filter",
        "max_event_risk",
        "score_normalization_policy",
        "required_components",
        "required_component_gate_policy",
    }
)
REQUIRED_GENOME_KEYS = frozenset(
    {
        "strategy_type",
        "autonomous_genome_version",
        "lineage",
        "trading_style",
        "indicator_weights",
        "timeframe_weights",
        "primary_timeframe",
        "confirmation_timeframes",
        "entry_threshold",
        "exit_threshold",
        "exit_on_signal",
        "min_confidence",
        "risk_per_trade_pct",
        "entry_cash_pct",
        "max_position_pct",
        "stop_loss_pct",
        "take_profit_rr",
        "cooldown_minutes",
        "max_drawdown_pct",
        "risk_adaptation",
    }
)

DEFAULT_RISK_ADAPTATION = {
    "version": RISK_ADAPTATION_VERSION,
    "loss_streak_reduce_after": 3,
    "loss_streak_multiplier": 0.5,
    "evidence_min_outcomes": 30,
    "evidence_min_profit_factor": 1.3,
    "max_scale_up": 1.5,
}


def is_autonomous_trader_genome(genome: Any) -> bool:
    return (
        isinstance(genome, dict)
        and str(genome.get("strategy_type") or "")
        == AUTONOMOUS_TRADER_STRATEGY_TYPE
    )


def _interval(value: Any) -> int | None:
    if isinstance(value, bool):
        return None
    try:
        parsed = int(value)
    except (TypeError, ValueError):
        return None
    return parsed if parsed > 0 and str(parsed) == str(value).strip() else None


def _within(
    value: Any,
    low: Decimal,
    high: Decimal,
    integer: bool,
) -> bool:
    parsed = _d(value)
    if parsed is None or not low <= parsed <= high:
        return False
    if integer and (
        isinstance(value, float) or parsed != parsed.to_integral_value()
    ):
        return False
    return True


def validate_autonomous_genome(genome: Any) -> list[str]:
    """Every reason the genome is not an allowed autonomous genome.

    Empty means valid. The check is strict: unknown keys, shared-AI keys,
    out-of-bounds values and risk values above the fixed policy all fail.
    """
    if not isinstance(genome, dict):
        return ["genome:not_object"]
    errors: list[str] = []
    keys = set(genome)
    for key in sorted(keys & FORBIDDEN_GENOME_KEYS):
        errors.append(f"{key}:forbidden_shared_ai_or_research_key")
    for key in sorted(keys - ALLOWED_GENOME_KEYS - FORBIDDEN_GENOME_KEYS):
        errors.append(f"{key}:unknown_key")
    for key in sorted(REQUIRED_GENOME_KEYS - keys):
        errors.append(f"{key}:missing")
    if errors:
        return errors

    if genome["strategy_type"] != AUTONOMOUS_TRADER_STRATEGY_TYPE:
        errors.append("strategy_type:not_autonomous_trader_v1")
    if genome["autonomous_genome_version"] != AUTONOMOUS_TRADER_GENOME_VERSION:
        errors.append("autonomous_genome_version:unsupported")
    if not str(genome.get("lineage") or "").strip():
        errors.append("lineage:missing")
    if genome["trading_style"] not in ALLOWED_TRADING_STYLES:
        errors.append("trading_style:unsupported")

    indicators = genome["indicator_weights"]
    if not isinstance(indicators, dict) or not indicators:
        errors.append("indicator_weights:not_object")
    else:
        low, high, _ = INDICATOR_WEIGHT_BOUNDS
        for name, weight in indicators.items():
            if name not in INDICATORS:
                errors.append(f"indicator_weights.{name}:unknown_indicator")
            elif not _within(weight, low, high, False):
                errors.append(f"indicator_weights.{name}:out_of_bounds")
        if not any((_d(w) or ZERO) > ZERO for w in indicators.values()):
            errors.append("indicator_weights:no_indicator_selected")

    timeframes = genome["timeframe_weights"]
    if not isinstance(timeframes, dict) or not timeframes:
        errors.append("timeframe_weights:not_object")
    else:
        low, high, _ = TIMEFRAME_WEIGHT_BOUNDS
        for key, weight in timeframes.items():
            if _interval(key) not in SCORING_TIMEFRAMES:
                errors.append(f"timeframe_weights.{key}:unsupported_timeframe")
            elif not _within(weight, low, high, False):
                errors.append(f"timeframe_weights.{key}:out_of_bounds")
        if not any((_d(w) or ZERO) > ZERO for w in timeframes.values()):
            errors.append("timeframe_weights:no_timeframe_selected")

    primary = _interval(genome["primary_timeframe"])
    confirmations = genome["confirmation_timeframes"]
    if primary not in SCORING_TIMEFRAMES:
        errors.append("primary_timeframe:unsupported")
    if (
        not isinstance(confirmations, list)
        or not confirmations
        or any(_interval(v) not in SCORING_TIMEFRAMES for v in confirmations)
        or primary in [_interval(v) for v in confirmations]
        or len(set(confirmations)) != len(confirmations)
    ):
        errors.append("confirmation_timeframes:invalid")

    htf = genome.get("higher_timeframe_entry_filter")
    if htf is not None:
        rules = htf.get("rules") if isinstance(htf, dict) else None
        if (
            not isinstance(htf, dict)
            or htf.get("version") != HIGHER_TIMEFRAME_ENTRY_FILTER_V1
            or not isinstance(rules, list)
            or not rules
            or (
                "enabled" in htf
                and not isinstance(htf["enabled"], bool)
            )
        ):
            errors.append("higher_timeframe_entry_filter:invalid")
        else:
            for index, rule in enumerate(rules):
                biases = (
                    rule.get("allowed_biases")
                    if isinstance(rule, dict)
                    else None
                )
                if (
                    not isinstance(rule, dict)
                    or _interval(rule.get("timeframe_minutes"))
                    not in CONFIRMATION_FILTER_TIMEFRAMES
                    or not isinstance(biases, list)
                    or not biases
                    or any(b not in _BIASES for b in biases)
                ):
                    errors.append(
                        f"higher_timeframe_entry_filter.rules[{index}]:invalid"
                    )

    if not isinstance(genome["exit_on_signal"], bool):
        errors.append("exit_on_signal:not_boolean")

    for key, (low, high, _, integer) in NUMERIC_BOUNDS.items():
        if key == "min_volume_ratio" and genome.get(key) is None:
            continue
        if key not in genome:
            continue
        if not _within(genome[key], low, high, integer):
            errors.append(f"{key}:out_of_bounds")

    adaptation = genome["risk_adaptation"]
    if (
        not isinstance(adaptation, dict)
        or adaptation.get("version") != RISK_ADAPTATION_VERSION
    ):
        errors.append("risk_adaptation:invalid")
    else:
        for key in sorted(set(adaptation) - set(RISK_ADAPTATION_BOUNDS) - {"version"}):
            errors.append(f"risk_adaptation.{key}:unknown_key")
        for key, (low, high, integer) in RISK_ADAPTATION_BOUNDS.items():
            if not _within(adaptation.get(key), low, high, integer):
                errors.append(f"risk_adaptation.{key}:out_of_bounds")

    # The fixed external policy, independent of the bounds above.
    errors.extend(
        f"risk_policy:{item}" for item in genome_risk_violations(genome)
    )
    return errors


def bootstrap_genome_from_seed(seed_genome: dict[str, Any]) -> dict[str, Any]:
    """G0: her current seed genome translated to her own strategy type.

    Keeps her thresholds, timeframe weights, confirmation filters, stop,
    target and cooldown. Drops every shared-AI input (Quant/News/Macro/Chief
    weights, News filter, event-risk threshold). The four Quant score
    indicators except order-book imbalance start with equal weight. Risk
    values are clamped down to the fixed policy, never up.
    """
    policy = AUTONOMOUS_TRADER_RISK_POLICY

    def capped(key: str, ceiling: Decimal, fallback: str) -> float:
        value = _d(seed_genome.get(key)) or Decimal(fallback)
        return float(min(value, ceiling))

    stop = _d(seed_genome.get("stop_loss_pct")) or Decimal("0.015")
    stop = min(max(stop, policy.min_stop_loss_pct), policy.max_stop_loss_pct)
    timeframes = {
        str(key): float(value)
        for key, value in (seed_genome.get("timeframe_weights") or {}).items()
        if _interval(key) in SCORING_TIMEFRAMES and (_d(value) or ZERO) > ZERO
    } or {"15": 1.0}
    primary = _interval(seed_genome.get("primary_timeframe")) or 15
    confirmations = [
        int(value)
        for value in (seed_genome.get("confirmation_timeframes") or [])
        if _interval(value) in SCORING_TIMEFRAMES and int(value) != primary
    ] or [tf for tf in (5, 60) if tf != primary][:1]
    genome: dict[str, Any] = {
        "strategy_type": AUTONOMOUS_TRADER_STRATEGY_TYPE,
        "autonomous_genome_version": AUTONOMOUS_TRADER_GENOME_VERSION,
        "lineage": str(seed_genome.get("lineage") or "conservative-day"),
        "trading_style": "day",
        "indicator_weights": {
            "rsi": 1.0,
            "macd": 1.0,
            "momentum": 1.0,
            "vwap": 1.0,
            "ema_200_trend": 0.0,
            "ema_50_trend": 0.0,
            "bollinger": 0.0,
        },
        "timeframe_weights": timeframes,
        "primary_timeframe": primary,
        "confirmation_timeframes": confirmations,
        "entry_threshold": float(_d(seed_genome.get("entry_threshold")) or Decimal("0.48")),
        "exit_threshold": float(_d(seed_genome.get("exit_threshold")) or Decimal("0.40")),
        "exit_on_signal": True,
        "min_confidence": float(_d(seed_genome.get("min_confidence")) or Decimal("0.48")),
        "risk_per_trade_pct": capped(
            "risk_per_trade_pct", policy.max_risk_per_trade_pct, "0.005"
        ),
        "entry_cash_pct": capped(
            "entry_cash_pct", policy.max_entry_cash_pct, "0.05"
        ),
        "max_position_pct": capped(
            "max_position_pct", policy.max_position_pct, "0.12"
        ),
        "stop_loss_pct": float(stop),
        "take_profit_rr": float(_d(seed_genome.get("take_profit_rr")) or Decimal("2.0")),
        "cooldown_minutes": int(seed_genome.get("cooldown_minutes") or 45),
        "max_drawdown_pct": capped(
            "max_drawdown_pct", policy.max_drawdown_pct, "0.10"
        ),
        "risk_adaptation": dict(DEFAULT_RISK_ADAPTATION),
    }
    # Never inherit Conservative Day's mandatory 4h bullish entry filter.
    # Persisted old G0 still contains it; evaluation requires explicit opt-in.
    return genome


# ---------------------------------------------------------------- identity


def resolve_autonomous_trader_identity(
    *,
    agent: dict[str, Any],
    settings: Any,
) -> dict[str, Any]:
    """Whether ``agent`` is the configured Agent #1 autonomous trader.

    Requires the flag, the exact configured agent UUID *and* the configured
    agent number, a PAPER agent and PAPER execution mode. Lineage is never
    sufficient: a child or another agent of the same lineage never matches.
    """
    enabled = bool(getattr(settings, "agent1_autonomous_trader_enabled", False))
    base = {
        "version": AUTONOMOUS_TRADER_IDENTITY_VERSION,
        "enabled": enabled,
        "matched": False,
    }
    if not enabled:
        return {**base, "reason": "flag_disabled"}
    configured_id = str(
        getattr(settings, "agent1_autonomous_trader_agent_id", "") or ""
    ).strip()
    try:
        expected_id = UUID(configured_id)
    except ValueError:
        return {**base, "reason": "configured_agent_id_invalid"}
    if str(agent.get("id") or "") != str(expected_id):
        return {**base, "reason": "different_agent"}
    expected_number = int(
        getattr(settings, "agent1_autonomous_trader_agent_number", 1)
    )
    try:
        number = int(agent.get("agent_number"))
    except (TypeError, ValueError):
        number = None
    if number != expected_number:
        return {**base, "reason": "agent_number_mismatch"}
    if str(agent.get("execution_mode") or "paper") != "paper":
        return {**base, "reason": "not_paper_agent"}
    mode = getattr(settings, "execution_mode", None)
    if str(getattr(mode, "value", mode) or "").lower() != "paper":
        return {**base, "reason": "execution_mode_not_paper"}
    return {
        **base,
        "matched": True,
        "reason": "matched",
        "agent_id": str(expected_id),
        "agent_number": number,
        "lineage": str(agent.get("lineage") or ""),
        "risk_policy_version": AUTONOMOUS_TRADER_RISK_POLICY_VERSION,
        "live_trading_allowed": AUTONOMOUS_TRADER_RISK_POLICY.live_trading_allowed,
    }


# ---------------------------------------------------------------- signal

INDEPENDENCE = {
    "news": "not_used",
    "macro": "not_used",
    "chief_trader": "not_used",
    "critic": "not_used",
    "ai_confidence": "not_used",
    "shared_intelligence_outputs": "not_used",
}


def _snapshot(snapshots: dict[Any, Any], interval: int) -> dict[str, Any]:
    value = snapshots.get(interval)
    if not isinstance(value, dict):
        value = snapshots.get(str(interval))
    return value if isinstance(value, dict) else {}


def timeframe_score(
    *,
    snapshot: dict[str, Any],
    indicator_weights: dict[str, Any],
) -> tuple[Decimal | None, dict[str, float | None]]:
    """Her weighted indicator score for one timeframe, or None."""
    numerator = ZERO
    denominator = ZERO
    components: dict[str, float | None] = {}
    for name, raw_weight in indicator_weights.items():
        weight = _d(raw_weight) or ZERO
        if weight <= ZERO or name not in INDICATORS:
            continue
        value = INDICATORS[name](snapshot) if snapshot else None
        components[name] = None if value is None else float(value)
        if value is None:
            continue
        numerator += value * weight
        denominator += weight
    if denominator <= ZERO:
        return None, components
    return _clip(numerator / denominator), components


def _bias(score: Decimal) -> str:
    if score >= BIAS_THRESHOLD:
        return "bullish"
    if score <= -BIAS_THRESHOLD:
        return "bearish"
    return "neutral"


def _hold(reason: str, snapshot: dict[str, Any]) -> StrategySignal:
    return StrategySignal(
        action=TradeAction.HOLD,
        confidence=ZERO,
        score=ZERO,
        rationale=f"autonomous_trader_v1 hold: {reason}",
        snapshot={**snapshot, "entry_allowed": False, "failed_gate": reason},
    )


def evaluate_autonomous_trader_signal(
    *,
    genome: dict[str, Any],
    snapshots: dict[Any, dict[str, Any]],
    current_price: Decimal | None = None,
) -> StrategySignal:
    """Her own BUY/SELL/HOLD from closed-candle Quant snapshots only.

    Shared by PAPER (colony) and historical replay through
    ``evaluate_registered_strategy``. Missing market data or an invalid
    genome fails closed to HOLD; protective stops and exits are unaffected.
    """
    base_snapshot: dict[str, Any] = {
        "strategy_type": AUTONOMOUS_TRADER_STRATEGY_TYPE,
        "signal_version": AUTONOMOUS_TRADER_SIGNAL_VERSION,
        "independence": dict(INDEPENDENCE),
        "event_risk": 0.0,
        "critic_risk_level": "low",
        "critic_block_entry": False,
    }
    errors = validate_autonomous_genome(genome)
    if errors:
        return _hold(
            "invalid_autonomous_genome",
            {**base_snapshot, "genome_errors": errors[:20]},
        )
    if current_price is not None and current_price <= ZERO:
        return _hold("missing_reference_price", base_snapshot)

    indicator_weights = genome["indicator_weights"]
    scores: dict[int, Decimal] = {}
    components: dict[str, dict[str, float | None]] = {}
    needed = set(SCORING_TIMEFRAMES) | set(CONFIRMATION_FILTER_TIMEFRAMES)
    for interval in sorted(needed):
        snapshot = _snapshot(snapshots, interval)
        if not snapshot:
            continue
        score, parts = timeframe_score(
            snapshot=snapshot,
            indicator_weights=indicator_weights,
        )
        components[str(interval)] = parts
        if score is not None:
            scores[interval] = score

    weighted = {
        int(key): _d(weight) or ZERO
        for key, weight in genome["timeframe_weights"].items()
        if (_d(weight) or ZERO) > ZERO
    }
    missing = sorted(tf for tf in weighted if tf not in scores)
    snapshot_audit = {
        **base_snapshot,
        "indicator_weights": dict(indicator_weights),
        "timeframe_weights": dict(genome["timeframe_weights"]),
        "indicator_components": components,
        "timeframe_scores": {str(k): float(v) for k, v in scores.items()},
    }
    if missing:
        return _hold(
            "missing_weighted_timeframe",
            {**snapshot_audit, "missing_timeframes": missing},
        )
    total = sum(weighted.values(), ZERO)
    score = _clip(
        sum((scores[tf] * w for tf, w in weighted.items()), ZERO) / total
    )

    entry_threshold = Decimal(str(genome["entry_threshold"]))
    exit_threshold = Decimal(str(genome["exit_threshold"]))
    own_snapshots = {
        interval: {
            **_snapshot(snapshots, interval),
            "score": float(value),
            "bias": _bias(value),
        }
        for interval, value in scores.items()
    }
    # Old G0 has an inherited 4h filter without explicit "enabled".
    # Treat it as disabled, while allowing validated genomes to opt in.
    configured_htf = genome.get("higher_timeframe_entry_filter")
    htf_filter = evaluate_higher_timeframe_entry_filter(
        genome=(
            genome
            if isinstance(configured_htf, dict)
            and configured_htf.get("enabled") is True
            else {**genome, "higher_timeframe_entry_filter": None}
        ),
        symbol_snapshots=own_snapshots,
    )
    primary_filter = evaluate_primary_timeframe_entry_filter(
        genome=genome,
        symbol_snapshots=own_snapshots,
        entry_threshold=entry_threshold,
    )
    volume_filter: dict[str, Any] = {"enabled": False, "passed": True}
    if genome.get("min_volume_ratio") is not None:
        minimum = Decimal(str(genome["min_volume_ratio"]))
        ratio = _d(
            _snapshot(snapshots, int(genome["primary_timeframe"])).get(
                "volume_ratio_20"
            )
        )
        volume_filter = {
            "enabled": True,
            "timeframe_minutes": int(genome["primary_timeframe"]),
            "min_volume_ratio": float(minimum),
            "volume_ratio": None if ratio is None else float(ratio),
            "passed": ratio is not None and ratio >= minimum,
            "reason": (
                "missing_volume_ratio"
                if ratio is None
                else "passed"
                if ratio >= minimum
                else "volume_below_minimum"
            ),
        }

    vetoes: list[str] = []
    if score >= entry_threshold:
        if htf_filter["enabled"] and not htf_filter["passed"]:
            vetoes.append("higher_timeframe_filter")
        if primary_filter["enabled"] and not primary_filter["passed"]:
            vetoes.append("primary_timeframe_filter")
        if volume_filter["enabled"] and not volume_filter["passed"]:
            vetoes.append("volume_filter")
        if vetoes:
            action = TradeAction.HOLD
            confidence = ONE - min(ONE, abs(score))
        else:
            action = TradeAction.BUY
            confidence = abs(score)
    elif score <= -exit_threshold and genome["exit_on_signal"]:
        action = TradeAction.SELL
        confidence = abs(score)
    else:
        action = TradeAction.HOLD
        confidence = ONE - min(ONE, abs(score))

    return StrategySignal(
        action=action,
        confidence=confidence,
        score=score,
        rationale=(
            f"autonomous_trader_v1 score={score:.4f} "
            f"entry={entry_threshold} exit={exit_threshold} "
            f"vetoes={','.join(vetoes) or 'none'}"
        ),
        snapshot={
            **snapshot_audit,
            "strategy_score": float(score),
            "entry_threshold": float(entry_threshold),
            "exit_threshold": float(exit_threshold),
            "exit_on_signal": genome["exit_on_signal"],
            "higher_timeframe_entry_filter": htf_filter,
            "primary_timeframe_entry_filter": primary_filter,
            "volume_entry_filter": volume_filter,
            "entry_vetoes": vetoes,
            "entry_allowed": action == TradeAction.BUY,
        },
    )


# ---------------------------------------------------------------- risk adaptation


def _consecutive_losses(outcomes: list[dict[str, Any]]) -> int:
    streak = 0
    for item in outcomes:
        if str(item.get("outcome") or "") != "loss":
            break
        streak += 1
    return streak


def outcome_statistics(outcomes: list[dict[str, Any]]) -> dict[str, Any]:
    """Descriptive statistics of closed outcomes (newest first)."""
    pnl = [_d(item.get("net_trade_pnl_usd")) or ZERO for item in outcomes]
    gains = sum((value for value in pnl if value > ZERO), ZERO)
    losses = -sum((value for value in pnl if value < ZERO), ZERO)
    returns = [_d(item.get("net_return_pct")) or ZERO for item in outcomes]
    return {
        "outcomes": len(outcomes),
        "wins": sum(1 for item in outcomes if item.get("outcome") == "win"),
        "losses": sum(1 for item in outcomes if item.get("outcome") == "loss"),
        "net_pnl_usd": sum(pnl, ZERO),
        "profit_factor": (gains / losses) if losses > ZERO else None,
        "mean_net_return_pct": (
            sum(returns, ZERO) / Decimal(len(returns)) if returns else None
        ),
        "consecutive_losses": _consecutive_losses(outcomes),
    }


def risk_adaptation(
    *,
    genome: dict[str, Any],
    outcomes: list[dict[str, Any]],
    drawdown_pct: Decimal,
) -> tuple[Decimal, dict[str, Any]]:
    """Deterministic runtime risk multiplier from her own closed outcomes.

    ``outcomes`` are her closed PAPER outcomes on the *current* genome,
    newest first. Losses and drawdown reduce risk; only a long enough,
    profitable record raises it, and the fixed policy caps the result in
    Risk Guard. No AI answer can change it.
    """
    config = genome.get("risk_adaptation") or {}
    stats = outcome_statistics(outcomes)
    reduce_after = int(config.get("loss_streak_reduce_after", 3))
    loss_multiplier = Decimal(str(config.get("loss_streak_multiplier", 0.5)))
    min_outcomes = int(config.get("evidence_min_outcomes", 30))
    min_pf = Decimal(str(config.get("evidence_min_profit_factor", 1.3)))
    scale_up = Decimal(str(config.get("max_scale_up", 1.0)))
    half_drawdown = AUTONOMOUS_TRADER_RISK_POLICY.max_drawdown_pct / 2

    multiplier = ONE
    reasons: list[str] = []
    streak = stats["consecutive_losses"]
    if streak >= reduce_after:
        multiplier = loss_multiplier
        reasons.append("loss_streak")
        if streak >= 2 * reduce_after:
            multiplier = loss_multiplier * loss_multiplier
            reasons.append("long_loss_streak")
    if drawdown_pct >= half_drawdown:
        multiplier = min(multiplier, Decimal("0.5"))
        reasons.append("drawdown_above_half_policy_limit")
    if (
        not reasons
        and stats["outcomes"] >= min_outcomes
        and stats["profit_factor"] is not None
        and stats["profit_factor"] >= min_pf
        and (stats["mean_net_return_pct"] or ZERO) > ZERO
    ):
        multiplier = scale_up
        reasons.append("evidence_supports_more_risk")
    multiplier = min(
        max(multiplier, Decimal("0.01")),
        AUTONOMOUS_TRADER_RISK_POLICY.max_risk_multiplier,
    )
    return multiplier, {
        "version": RISK_ADAPTATION_VERSION,
        "multiplier": str(multiplier),
        "reasons": reasons or ["baseline"],
        "outcomes_considered": stats["outcomes"],
        "consecutive_losses": streak,
        "profit_factor": (
            None
            if stats["profit_factor"] is None
            else str(stats["profit_factor"])
        ),
        "drawdown_pct": str(drawdown_pct),
        "authority": "sizing_only_capped_by_fixed_policy",
    }


# ---------------------------------------------------------------- mutation


def _get(genome: dict[str, Any], path: str) -> Any:
    current: Any = genome
    for part in path.split("."):
        if not isinstance(current, dict):
            return None
        current = current.get(part)
    return current


def _set(genome: dict[str, Any], path: str, value: Any) -> None:
    parts = path.split(".")
    current = genome
    for part in parts[:-1]:
        current = current.setdefault(part, {})
    current[parts[-1]] = value


def parameter_bounds(path: str) -> tuple[Decimal, Decimal, Decimal, bool] | None:
    if path in NUMERIC_BOUNDS:
        return NUMERIC_BOUNDS[path]
    head, _, tail = path.partition(".")
    if head == "indicator_weights" and tail in INDICATORS:
        low, high, step = INDICATOR_WEIGHT_BOUNDS
        return low, high, step, False
    if head == "timeframe_weights" and _interval(tail) in SCORING_TIMEFRAMES:
        low, high, step = TIMEFRAME_WEIGHT_BOUNDS
        return low, high, step, False
    return None


def mutate_genome(
    parent: dict[str, Any],
    *,
    parameter: str,
    direction: str,
    steps: int = 1,
) -> dict[str, Any] | None:
    """One-parameter child moved ``steps`` steps, or None when impossible.

    A child that leaves its bounds or the fixed policy is never built.
    """
    bounds = parameter_bounds(parameter)
    if bounds is None or direction not in {"increase", "decrease"}:
        return None
    low, high, step, integer = bounds
    current = _d(_get(parent, parameter))
    if current is None:
        return None
    sign = ONE if direction == "increase" else -ONE
    value = current + sign * step * steps
    if value < low or value > high or value == current:
        return None
    child = deepcopy(parent)
    _set(
        child,
        parameter,
        int(value) if integer else float(value.normalize()),
    )
    if validate_autonomous_genome(child):
        return None
    return child


def genome_diff(
    parent: dict[str, Any],
    child: dict[str, Any],
    prefix: str = "",
) -> list[dict[str, Any]]:
    """Leaf-level differences, for comparing a version with its parent."""
    rows: list[dict[str, Any]] = []
    for key in sorted(set(parent) | set(child)):
        path = f"{prefix}{key}"
        left, right = parent.get(key), child.get(key)
        if isinstance(left, dict) and isinstance(right, dict):
            rows.extend(genome_diff(left, right, f"{path}."))
        elif left != right:
            rows.append({"path": path, "parent": left, "child": right})
    return rows


# ---------------------------------------------------------------- diagnosis

MIN_OUTCOMES_FOR_HYPOTHESIS = 10
MIN_NEAR_MISS_HOLDS = 20
MAX_CHILDREN = 4


def _share(numerator: int, denominator: int) -> Decimal:
    return (
        Decimal(numerator) / Decimal(denominator)
        if denominator > 0
        else ZERO
    )


def diagnose(
    *,
    genome: dict[str, Any],
    digest: dict[str, Any],
    knowledge_evidence: list[dict[str, Any]] | None = None,
    round_trip_cost_pct: Decimal = Decimal("0.30"),
) -> list[dict[str, Any]]:
    """Deterministic hypotheses, highest priority first.

    ``digest`` summarises her closed outcomes and HOLD near misses on the
    current genome (``autonomous_trader_repository.build_learning_digest``).
    Each hypothesis names single-parameter moves; the research runner
    decides with walk-forward evidence, never this function.
    """
    n = int(digest.get("outcomes") or 0)
    losses = int(digest.get("losses") or 0)
    exits = digest.get("exit_reasons") or {}
    stop_exits = int(exits.get("stop_loss_exit") or 0)
    target_exits = int(exits.get("take_profit_exit") or 0)
    max_hold_exits = int(exits.get("maximum_holding_time_exit") or 0)
    stop_pct = Decimal(str(genome["stop_loss_pct"])) * 100
    hypotheses: list[dict[str, Any]] = []

    def add(kind: str, moves: list[tuple[str, str]], evidence: dict[str, Any]):
        hypotheses.append(
            {
                "version": DIAGNOSIS_VERSION,
                "kind": kind,
                "moves": [
                    {"parameter": parameter, "direction": direction}
                    for parameter, direction in moves
                ],
                "evidence": evidence,
            }
        )

    if int(digest.get("consecutive_losses") or 0) >= 4:
        add(
            "losing_streak_more_selective",
            [("entry_threshold", "increase"), ("cooldown_minutes", "increase")],
            {"consecutive_losses": digest.get("consecutive_losses")},
        )
    if (
        n >= MIN_OUTCOMES_FOR_HYPOTHESIS
        and _share(losses, n) >= Decimal("0.6")
        and _share(stop_exits, losses) >= Decimal("0.6")
    ):
        add(
            "stop_loss_dominated_losses",
            [("entry_threshold", "increase"), ("stop_loss_pct", "increase")],
            {"outcomes": n, "losses": losses, "stop_loss_exits": stop_exits},
        )
    mfe_losers = _d(digest.get("mean_mfe_losers_pct"))
    if (
        n >= MIN_OUTCOMES_FOR_HYPOTHESIS
        and _share(target_exits, n) <= Decimal("0.1")
        and mfe_losers is not None
        and mfe_losers >= stop_pct
    ):
        add(
            "profit_giveback",
            [("take_profit_rr", "decrease"), ("exit_threshold", "decrease")],
            {
                "outcomes": n,
                "take_profit_exits": target_exits,
                "mean_mfe_losers_pct": str(mfe_losers),
                "stop_loss_pct": str(stop_pct),
            },
        )
    if n >= MIN_OUTCOMES_FOR_HYPOTHESIS and _share(
        max_hold_exits, n
    ) >= Decimal("0.4"):
        add(
            "max_hold_dominated",
            [("take_profit_rr", "decrease")],
            {"outcomes": n, "maximum_holding_time_exits": max_hold_exits},
        )
    near = int(digest.get("near_miss_holds") or 0)
    near_positive = int(digest.get("near_miss_positive_forward") or 0)
    near_mean = _d(digest.get("near_miss_mean_forward_return_pct"))
    if (
        int(digest.get("entries_last_7d") or 0) < 2
        and near >= MIN_NEAR_MISS_HOLDS
        and _share(near_positive, near) >= Decimal("0.55")
        and near_mean is not None
        and near_mean > round_trip_cost_pct
    ):
        moves = [("entry_threshold", "decrease")]
        if Decimal(str(genome["min_confidence"])) >= Decimal(
            str(genome["entry_threshold"])
        ):
            moves.append(("min_confidence", "decrease"))
        add(
            "missed_opportunities",
            moves,
            {
                "entries_last_7d": digest.get("entries_last_7d"),
                "near_miss_holds": near,
                "near_miss_positive_forward": near_positive,
                "near_miss_mean_forward_return_pct": str(near_mean),
                "round_trip_cost_pct": str(round_trip_cost_pct),
            },
        )
    pf = _d(digest.get("profit_factor"))
    mean_return = _d(digest.get("mean_net_return_pct"))
    if (
        n >= 30
        and pf is not None
        and pf >= Decimal("1.3")
        and mean_return is not None
        and mean_return > ZERO
    ):
        add(
            "positive_edge_more_risk",
            [("risk_per_trade_pct", "increase")],
            {"outcomes": n, "profit_factor": str(pf)},
        )
    for row in knowledge_evidence or []:
        other = row.get("genome") if isinstance(row.get("genome"), dict) else {}
        metrics = row.get("metrics") if isinstance(row.get("metrics"), dict) else {}
        compound = _d(metrics.get("compound_strategy_return_pct"))
        trades = int(row.get("sample_size") or 0)
        other_rr = _d(other.get("take_profit_rr"))
        own_rr = Decimal(str(genome["take_profit_rr"]))
        if (
            trades < 30
            or compound is None
            or compound <= ZERO
            or other_rr is None
            or other_rr == own_rr
        ):
            continue
        add(
            "knowledge_bank_exit_reference",
            [("take_profit_rr", "increase" if other_rr > own_rr else "decrease")],
            {
                "knowledge_item_id": str(row.get("knowledge_item_id") or ""),
                "source_lineage": row.get("lineage"),
                "source_take_profit_rr": str(other_rr),
                "source_compound_return_pct": str(compound),
                "source_trade_count": trades,
            },
        )
        break
    return hypotheses


def build_children(
    *,
    parent: dict[str, Any],
    hypothesis: dict[str, Any],
) -> list[dict[str, Any]]:
    """In-bounds single-parameter children for one hypothesis (max 4)."""
    children: list[dict[str, Any]] = []
    seen: set[str] = set()
    for move in hypothesis.get("moves") or []:
        child = mutate_genome(
            parent,
            parameter=str(move["parameter"]),
            direction=str(move["direction"]),
        )
        if child is None:
            continue
        fingerprint = canonical_fingerprint(child)
        if fingerprint in seen:
            continue
        seen.add(fingerprint)
        children.append(
            {
                "parameter": move["parameter"],
                "direction": move["direction"],
                "parent_value": _get(parent, str(move["parameter"])),
                "value": _get(child, str(move["parameter"])),
                "genome": child,
                "genome_fingerprint": fingerprint,
                "diff": genome_diff(parent, child),
            }
        )
        if len(children) >= MAX_CHILDREN:
            break
    return children


def hypothesis_fingerprint(
    *,
    parent_fingerprint: str,
    hypothesis: dict[str, Any],
) -> str:
    """Identity of one hypothesis on one parent (evidence excluded)."""
    return canonical_fingerprint(
        {
            "version": DIAGNOSIS_VERSION,
            "parent_genome_fingerprint": parent_fingerprint,
            "kind": hypothesis.get("kind"),
            "moves": hypothesis.get("moves"),
        }
    )


AUTHORITY = {
    "paper_execution": "own_paper_agent_only",
    "live_authority": False,
    "risk_policy_mutation_allowed": False,
    "champion_activation": False,
    "other_agents_affected": False,
}


__all__ = [
    "AUTHORITY",
    "AUTONOMOUS_TRADER_RESEARCH_LINEAGE",
    "AUTONOMOUS_TRADER_STRATEGY_TYPE",
    "INDICATORS",
    "bootstrap_genome_from_seed",
    "build_children",
    "diagnose",
    "evaluate_autonomous_trader_signal",
    "genome_diff",
    "hypothesis_fingerprint",
    "is_autonomous_trader_genome",
    "mutate_genome",
    "outcome_statistics",
    "resolve_autonomous_trader_identity",
    "risk_adaptation",
    "validate_autonomous_genome",
]
