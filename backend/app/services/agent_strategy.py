from dataclasses import dataclass
from decimal import Decimal
from typing import Any

from app.domain.models import TradeAction

ZERO = Decimal("0")
ONE = Decimal("1")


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
        "max_position_pct": 0.25,
        "stop_loss_pct": 0.018,
        "take_profit_rr": 2.0,
        "max_drawdown_pct": 0.18,
        "cooldown_minutes": 20,
    },
    {
        "lineage": "balanced-day",
        "trading_style": "day",
        "timeframe_weights": {"1": 0.25, "5": 0.30, "15": 0.30, "60": 0.15},
        "weights": {"quant": 1.0, "news": 0.9, "macro": 0.7, "chief": 1.1},
        "entry_threshold": 0.34,
        "exit_threshold": 0.30,
        "min_confidence": 0.34,
        "risk_per_trade_pct": 0.008,
        "max_position_pct": 0.20,
        "stop_loss_pct": 0.020,
        "take_profit_rr": 2.1,
        "max_drawdown_pct": 0.16,
        "cooldown_minutes": 30,
    },
    {
        "lineage": "news-reactive-day",
        "trading_style": "day",
        "timeframe_weights": {"1": 0.35, "5": 0.30, "15": 0.25, "60": 0.10},
        "weights": {"quant": 0.7, "news": 1.6, "macro": 0.6, "chief": 0.8},
        "entry_threshold": 0.31,
        "exit_threshold": 0.28,
        "min_confidence": 0.31,
        "risk_per_trade_pct": 0.008,
        "max_position_pct": 0.18,
        "stop_loss_pct": 0.022,
        "take_profit_rr": 1.8,
        "max_drawdown_pct": 0.15,
        "cooldown_minutes": 30,
    },
    {
        "lineage": "conservative-day",
        "trading_style": "day",
        "timeframe_weights": {"1": 0.15, "5": 0.25, "15": 0.35, "60": 0.25},
        "weights": {"quant": 1.0, "news": 0.5, "macro": 0.5, "chief": 1.4},
        "entry_threshold": 0.48,
        "exit_threshold": 0.40,
        "min_confidence": 0.48,
        "risk_per_trade_pct": 0.005,
        "max_position_pct": 0.12,
        "stop_loss_pct": 0.015,
        "take_profit_rr": 2.4,
        "max_drawdown_pct": 0.10,
        "cooldown_minutes": 45,
    },
    {
        "lineage": "macro-swing",
        "trading_style": "swing",
        "timeframe_weights": {"1": 0.05, "5": 0.10, "15": 0.35, "60": 0.50},
        "weights": {"quant": 0.6, "news": 0.8, "macro": 1.7, "chief": 0.9},
        "entry_threshold": 0.30,
        "exit_threshold": 0.27,
        "min_confidence": 0.30,
        "risk_per_trade_pct": 0.009,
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
    weighted = ZERO
    total_weight = ZERO

    for event in news.get("events") or []:
        if not isinstance(event, dict):
            continue
        event_symbols = {
            str(item).upper()
            for item in (event.get("symbols") or [])
        }
        if event_symbols and symbol.upper() not in event_symbols:
            continue
        weight = max(
            ZERO,
            min(ONE, _d(event.get("confidence"), "0.5")),
        )
        weighted += _signed_label(
            str(event.get("impact") or "")
        ) * weight
        total_weight += weight

    if total_weight <= ZERO:
        return ZERO
    return max(-ONE, min(ONE, weighted / total_weight))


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


def evaluate_agent_signal(
    *,
    genome: dict[str, Any],
    symbol: str,
    intelligence_run: dict[str, Any],
) -> AgentSignal:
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
    chief = _chief_score(
        intelligence_run.get("final_decisions") or {},
        symbol,
    )

    weights = genome.get("weights") or {}
    w_quant = _d(weights.get("quant"), "1")
    w_news = _d(weights.get("news"), "1")
    w_macro = _d(weights.get("macro"), "1")
    w_chief = _d(weights.get("chief"), "1")
    denominator = (
        abs(w_quant)
        + abs(w_news)
        + abs(w_macro)
        + abs(w_chief)
    )
    if denominator <= ZERO:
        denominator = ONE

    score = (
        quant * w_quant
        + news * w_news
        + macro * w_macro
        + chief * w_chief
    ) / denominator
    score = max(-ONE, min(ONE, score))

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

    snapshot = {
        "components": {
            "quant": float(quant),
            "news": float(news),
            "macro": float(macro),
            "chief": float(chief),
        },
        "weights": {
            "quant": float(w_quant),
            "news": float(w_news),
            "macro": float(w_macro),
            "chief": float(w_chief),
        },
        "entry_threshold": float(entry_threshold),
        "exit_threshold": float(exit_threshold),
        "timeframe_scores": timeframe_scores,
        "timeframe_weights": genome.get("timeframe_weights") or {},
    }

    rationale = (
        f"strategy_score={score:.4f}; "
        f"quant={quant:.3f}; news={news:.3f}; "
        f"macro={macro:.3f}; chief={chief:.3f}"
    )

    return AgentSignal(
        action=action,
        confidence=confidence,
        score=score,
        rationale=rationale,
        snapshot=snapshot,
    )
