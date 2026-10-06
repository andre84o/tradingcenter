from __future__ import annotations

from decimal import Decimal
from typing import Any

from app.config import Settings
from app.services.agent_strategy import SEED_AGENT_GENOMES

AUDIT_VERSION = "component-availability-genome-reachability-audit-v1.1"

ZERO = Decimal("0")
ONE = Decimal("1")
_COMPONENTS = ("quant", "news", "macro", "chief")


def _d(value: Any, default: str = "0") -> Decimal:
    try:
        return Decimal(str(value))
    except Exception:
        return Decimal(default)


def _outputs_by_role(
    intelligence_run: dict[str, Any] | None,
) -> dict[str, dict[str, Any]]:
    if not isinstance(intelligence_run, dict):
        return {}
    return {
        str(item.get("role") or ""): item.get("output") or {}
        for item in intelligence_run.get("outputs") or []
        if isinstance(item, dict)
    }


def _python_chief_enabled(
    *,
    settings: Settings,
    intelligence_run: dict[str, Any] | None,
) -> bool:
    if isinstance(intelligence_run, dict):
        final_decisions = intelligence_run.get("final_decisions") or {}
        engine = str(final_decisions.get("decision_engine") or "").strip()
        if engine:
            return engine == "python_agent_strategy_v2"
    return bool(settings.python_chief_trader_enabled)


def _quant_context_available(
    intelligence_run: dict[str, Any] | None,
) -> bool:
    if not isinstance(intelligence_run, dict):
        return False
    context = intelligence_run.get("quant_context")
    if not isinstance(context, dict) or not context:
        return False
    return any(
        isinstance(symbol_context, dict) and bool(symbol_context)
        for symbol_context in context.values()
    )


def _component_availability(
    *,
    settings: Settings,
    intelligence_run: dict[str, Any] | None,
) -> dict[str, dict[str, Any]]:
    outputs = _outputs_by_role(intelligence_run)
    python_chief = _python_chief_enabled(
        settings=settings,
        intelligence_run=intelligence_run,
    )

    quant_available = _quant_context_available(intelligence_run)
    quant = {
        "configured": True,
        "availability": "available" if quant_available else "missing",
        "contribution_available": quant_available,
        "retained_in_denominator": True,
        "reason": (
            "deterministic_quant_context_available"
            if quant_available
            else "deterministic_quant_context_missing"
        ),
        "deepseek_quant_enabled": bool(settings.deepseek_quant_enabled),
        "note": (
            "Numeric Quant scoring is deterministic Python and does not depend "
            "on the DeepSeek Quant role kill switch."
        ),
    }

    news_configured = bool(
        settings.market_event_feeds_enabled
        or settings.news_research_enabled
    )
    news_output = outputs.get("news")
    if not news_configured:
        news_availability = "disabled"
        news_contribution = False
        news_reason = "all_news_event_sources_disabled"
    elif not isinstance(news_output, dict) or not news_output:
        news_availability = "missing"
        news_contribution = False
        news_reason = "configured_news_output_missing"
    elif news_output.get("provider_budget_reason"):
        news_availability = "temporarily_unavailable"
        news_contribution = False
        news_reason = "news_provider_budget_fallback"
    else:
        news_availability = "available"
        news_contribution = True
        news_reason = (
            "available_neutral"
            if not (news_output.get("events") or [])
            else "available_with_events"
        )
    news = {
        "configured": news_configured,
        "availability": news_availability,
        "contribution_available": news_contribution,
        "retained_in_denominator": True,
        "reason": news_reason,
        "market_event_feeds_enabled": bool(
            settings.market_event_feeds_enabled
        ),
        "news_research_enabled": bool(settings.news_research_enabled),
    }

    macro_configured = bool(settings.claude_macro_enabled)
    macro_output = outputs.get("macro")
    if not macro_configured:
        macro_availability = "disabled"
        macro_contribution = False
        macro_reason = "claude_macro_disabled"
    elif not isinstance(macro_output, dict) or not macro_output:
        macro_availability = "missing"
        macro_contribution = False
        macro_reason = "configured_macro_output_missing"
    elif macro_output.get("agent_disabled") is True:
        macro_availability = "temporarily_unavailable"
        macro_contribution = False
        macro_reason = str(
            macro_output.get("disabled_reason")
            or "macro_agent_unavailable"
        )
    else:
        macro_availability = "available"
        macro_contribution = True
        regime = str(
            macro_output.get("macro_regime") or "neutral"
        ).strip().lower()
        macro_reason = (
            "available_neutral"
            if regime == "neutral"
            else f"available_{regime}"
        )
    macro = {
        "configured": macro_configured,
        "availability": macro_availability,
        "contribution_available": macro_contribution,
        "retained_in_denominator": True,
        "reason": macro_reason,
    }

    if python_chief:
        chief = {
            "configured": False,
            "availability": "neutral_reserve",
            "contribution_available": False,
            "retained_in_denominator": True,
            "reason": "python_chief_preserves_legacy_normalization_scale",
        }
    else:
        final_decisions = (
            intelligence_run.get("final_decisions") or {}
            if isinstance(intelligence_run, dict)
            else {}
        )
        decisions = final_decisions.get("decisions") or []
        chief_available = bool(decisions)
        chief = {
            "configured": True,
            "availability": (
                "available" if chief_available else "missing"
            ),
            "contribution_available": chief_available,
            "retained_in_denominator": True,
            "reason": (
                "legacy_ai_chief_available"
                if chief_available
                else "legacy_ai_chief_decisions_missing"
            ),
        }

    return {
        "quant": quant,
        "news": news,
        "macro": macro,
        "chief": chief,
    }


def _signed_label(value: Any) -> Decimal:
    normalized = str(value or "").strip().lower()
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
        confidence = max(
            ZERO,
            min(ONE, _d(event.get("confidence"), "0.5")),
        )
        weighted += _signed_label(event.get("impact")) * confidence
        total_weight += confidence

    if total_weight <= ZERO:
        return ZERO
    return max(-ONE, min(ONE, weighted / total_weight))


def _chief_score(
    final_decisions: dict[str, Any],
    symbol: str,
) -> Decimal:
    for item in final_decisions.get("decisions") or []:
        if not isinstance(item, dict):
            continue
        if str(item.get("symbol") or "").upper() != symbol.upper():
            continue
        confidence = max(
            ZERO,
            min(ONE, _d(item.get("confidence"), "0")),
        )
        return _signed_label(item.get("action")) * confidence
    return ZERO


def _quant_score(
    *,
    intelligence_run: dict[str, Any] | None,
    genome: dict[str, Any],
    symbol: str,
) -> Decimal:
    if not isinstance(intelligence_run, dict):
        return ZERO
    quant_context = intelligence_run.get("quant_context") or {}
    symbol_context = (
        quant_context.get(symbol) or {}
        if isinstance(quant_context, dict)
        else {}
    )
    timeframe_weights = genome.get("timeframe_weights") or {}
    weighted = ZERO
    total_weight = ZERO

    if not isinstance(symbol_context, dict):
        return ZERO

    for interval, snapshot in symbol_context.items():
        if not isinstance(snapshot, dict):
            continue
        weight = _d(timeframe_weights.get(str(interval)), "0")
        if weight <= ZERO:
            continue
        score = max(
            -ONE,
            min(ONE, _d(snapshot.get("score"), "0")),
        )
        weighted += score * weight
        total_weight += weight

    if total_weight <= ZERO:
        return ZERO
    return max(-ONE, min(ONE, weighted / total_weight))


def _macro_regime(
    intelligence_run: dict[str, Any] | None,
) -> str:
    outputs = _outputs_by_role(intelligence_run)
    return str(
        outputs.get("macro", {}).get("macro_regime") or "neutral"
    ).strip().lower()


def _required_macro_state(
    *,
    entry_threshold: Decimal,
    denominator: Decimal,
    w_quant: Decimal,
    w_news: Decimal,
    w_macro: Decimal,
    w_chief: Decimal,
    news_score: Decimal,
    chief_score: Decimal,
    components: dict[str, dict[str, Any]],
    current_macro_score: Decimal,
) -> str:
    if not components["macro"]["contribution_available"]:
        return "unavailable"
    if w_macro == ZERO:
        return "not_weighted"

    quant_max = (
        ONE
        if components["quant"]["contribution_available"]
        else ZERO
    )
    current_max = (
        quant_max * w_quant
        + news_score * w_news
        + current_macro_score * w_macro
        + chief_score * w_chief
    ) / denominator
    if current_max >= entry_threshold:
        return "current"

    for macro_score, label in (
        (-ONE, "bearish_or_risk_off"),
        (ZERO, "neutral"),
        (ONE, "bullish_or_risk_on"),
    ):
        candidate = (
            quant_max * w_quant
            + news_score * w_news
            + macro_score * w_macro
            + chief_score * w_chief
        ) / denominator
        if candidate >= entry_threshold:
            return label

    return "insufficient_even_bullish"


def _current_state_by_symbol(
    *,
    genome: dict[str, Any],
    components: dict[str, dict[str, Any]],
    intelligence_run: dict[str, Any] | None,
    normalized_weights: dict[str, Decimal],
    denominator: Decimal,
    entry_threshold: Decimal,
    structural_buy_reachable: bool,
) -> dict[str, dict[str, Any]]:
    if not isinstance(intelligence_run, dict):
        return {}

    quant_context = intelligence_run.get("quant_context") or {}
    if not isinstance(quant_context, dict):
        return {}

    outputs = _outputs_by_role(intelligence_run)
    news_output = outputs.get("news", {})
    macro_score = (
        _signed_label(_macro_regime(intelligence_run))
        if components["macro"]["contribution_available"]
        else ZERO
    )
    final_decisions = intelligence_run.get("final_decisions") or {}

    result: dict[str, dict[str, Any]] = {}
    for symbol in sorted(
        str(item)
        for item in quant_context.keys()
        if str(item).strip()
    ):
        quant_score = (
            _quant_score(
                intelligence_run=intelligence_run,
                genome=genome,
                symbol=symbol,
            )
            if components["quant"]["contribution_available"]
            else ZERO
        )
        news_score = (
            _news_score(news_output, symbol)
            if components["news"]["contribution_available"]
            else ZERO
        )
        chief_score = (
            _chief_score(final_decisions, symbol)
            if components["chief"]["contribution_available"]
            else ZERO
        )

        w_quant = normalized_weights["quant"]
        w_news = normalized_weights["news"]
        w_macro = normalized_weights["macro"]
        w_chief = normalized_weights["chief"]

        fixed_without_quant = (
            news_score * w_news
            + macro_score * w_macro
            + chief_score * w_chief
        )
        current_score = (
            quant_score * w_quant + fixed_without_quant
        ) / denominator
        quant_max = (
            ONE
            if components["quant"]["contribution_available"]
            else ZERO
        )
        current_state_max = (
            quant_max * w_quant + fixed_without_quant
        ) / denominator

        if (
            components["quant"]["contribution_available"]
            and w_quant != ZERO
        ):
            required_quant = (
                entry_threshold * denominator
                - fixed_without_quant
            ) / w_quant
        else:
            required_quant = None

        if not structural_buy_reachable:
            status = "STRUCTURALLY_UNREACHABLE"
        elif current_state_max >= entry_threshold:
            status = "CURRENTLY_REACHABLE"
        else:
            status = "CURRENTLY_UNREACHABLE"

        result[symbol] = {
            "status": status,
            "current_score": float(
                max(-ONE, min(ONE, current_score))
            ),
            "current_quant_score": float(quant_score),
            "current_news_score": float(news_score),
            "current_macro_score": float(macro_score),
            "current_chief_score": float(chief_score),
            "current_state_max_score": float(
                max(-ONE, min(ONE, current_state_max))
            ),
            "required_quant_score": (
                float(required_quant)
                if required_quant is not None
                else None
            ),
            "required_macro_state": _required_macro_state(
                entry_threshold=entry_threshold,
                denominator=denominator,
                w_quant=w_quant,
                w_news=w_news,
                w_macro=w_macro,
                w_chief=w_chief,
                news_score=news_score,
                chief_score=chief_score,
                components=components,
                current_macro_score=macro_score,
            ),
        }

    return result


def _uniform_current_value(
    rows: dict[str, dict[str, Any]],
    key: str,
) -> Any:
    values = [
        row.get(key)
        for row in rows.values()
    ]
    if not values:
        return None
    first = values[0]
    if all(value == first for value in values[1:]):
        return first
    return None


def _current_values_vary(
    rows: dict[str, dict[str, Any]],
    key: str,
) -> bool:
    values = [
        row.get(key)
        for row in rows.values()
    ]
    if len(values) <= 1:
        return False
    first = values[0]
    return any(value != first for value in values[1:])


def _genome_reachability(
    *,
    genome: dict[str, Any],
    components: dict[str, dict[str, Any]],
    intelligence_run: dict[str, Any] | None,
) -> dict[str, Any]:
    weights = genome.get("weights") or {}
    normalized_weights = {
        role: _d(weights.get(role), "1")
        for role in _COMPONENTS
    }
    denominator = sum(
        (abs(weight) for weight in normalized_weights.values()),
        ZERO,
    )
    if denominator <= ZERO:
        denominator = ONE

    contributing_weight = sum(
        (
            abs(normalized_weights[role])
            for role in _COMPONENTS
            if components[role]["contribution_available"]
        ),
        ZERO,
    )
    unavailable_weight = sum(
        (
            abs(normalized_weights[role])
            for role in _COMPONENTS
            if (
                not components[role]["contribution_available"]
                and components[role]["availability"]
                != "neutral_reserve"
            )
        ),
        ZERO,
    )
    reserve_weight = sum(
        (
            abs(normalized_weights[role])
            for role in _COMPONENTS
            if components[role]["availability"] == "neutral_reserve"
        ),
        ZERO,
    )

    max_buy_score = contributing_weight / denominator
    entry_threshold = _d(genome.get("entry_threshold"), "0.35")
    threshold_margin = max_buy_score - entry_threshold
    structural_buy_reachable = max_buy_score >= entry_threshold
    current_state = _current_state_by_symbol(
        genome=genome,
        components=components,
        intelligence_run=intelligence_run,
        normalized_weights=normalized_weights,
        denominator=denominator,
        entry_threshold=entry_threshold,
        structural_buy_reachable=structural_buy_reachable,
    )

    return {
        "lineage": str(genome.get("lineage") or ""),
        "entry_threshold": float(entry_threshold),
        "denominator_weight": float(denominator),
        "contributing_weight": float(contributing_weight),
        "unavailable_weight": float(unavailable_weight),
        "neutral_reserve_weight": float(reserve_weight),
        "max_reachable_buy_score": float(max_buy_score),
        "threshold_margin": float(threshold_margin),
        "buy_reachable": structural_buy_reachable,
        "reachability_status": _uniform_current_value(
            current_state,
            "status",
        ),
        "current_state_max_score": _uniform_current_value(
            current_state,
            "current_state_max_score",
        ),
        "required_quant_score": _uniform_current_value(
            current_state,
            "required_quant_score",
        ),
        "required_macro_state": _uniform_current_value(
            current_state,
            "required_macro_state",
        ),
        "current_state_varies_by_symbol": any(
            _current_values_vary(current_state, key)
            for key in (
                "status",
                "current_state_max_score",
                "required_quant_score",
                "required_macro_state",
            )
        ),
        "current_state_by_symbol": current_state,
        "weights": {
            role: float(weight)
            for role, weight in normalized_weights.items()
        },
        "blocked_components": [
            role
            for role in _COMPONENTS
            if (
                not components[role]["contribution_available"]
                and components[role]["availability"]
                != "neutral_reserve"
                and normalized_weights[role] != ZERO
            )
        ],
        "blocking_components": [
            role
            for role in _COMPONENTS
            if (
                not components[role]["contribution_available"]
                and components[role]["availability"]
                != "neutral_reserve"
                and normalized_weights[role] != ZERO
            )
        ],
    }


def build_component_reachability_audit(
    *,
    settings: Settings,
    intelligence_run: dict[str, Any] | None,
    genomes: list[dict[str, Any]] | None = None,
) -> dict[str, Any]:
    components = _component_availability(
        settings=settings,
        intelligence_run=intelligence_run,
    )
    selected_genomes = (
        SEED_AGENT_GENOMES if genomes is None else genomes
    )
    reachability = [
        _genome_reachability(
            genome=genome,
            components=components,
            intelligence_run=intelligence_run,
        )
        for genome in selected_genomes
    ]

    return {
        "audit_version": AUDIT_VERSION,
        "intelligence_run_id": (
            str(intelligence_run.get("id"))
            if isinstance(intelligence_run, dict)
            and intelligence_run.get("id") is not None
            else None
        ),
        "decision_engine": (
            "python_agent_strategy_v2"
            if _python_chief_enabled(
                settings=settings,
                intelligence_run=intelligence_run,
            )
            else "legacy_ai_chief_v1"
        ),
        "normalization_policy": {
            "denominator": (
                "sum(abs(quant_weight), abs(news_weight), "
                "abs(macro_weight), abs(chief_weight))"
            ),
            "disabled_or_missing_weights_retained": True,
            "python_chief_neutral_reserve_retained": True,
            "score_behavior_changed": False,
            "reachability_scope": (
                "pre_critic_pre_higher_timeframe_score_gate"
            ),
            "structural_max_assumption": (
                "each contribution_available component may reach +1"
            ),
        },
        "components": components,
        "genomes": reachability,
        "unreachable_lineages": [
            item["lineage"]
            for item in reachability
            if not item["buy_reachable"]
        ],
        "authority": {
            "genome_mutation": False,
            "threshold_mutation": False,
            "paper": False,
            "live": False,
        },
    }
