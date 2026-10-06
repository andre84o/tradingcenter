from __future__ import annotations

from decimal import Decimal
from typing import Any

from app.config import Settings
from app.services.agent_strategy import SEED_AGENT_GENOMES

AUDIT_VERSION = "component-availability-genome-reachability-audit-v1"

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


def _genome_reachability(
    *,
    genome: dict[str, Any],
    components: dict[str, dict[str, Any]],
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

    return {
        "lineage": str(genome.get("lineage") or ""),
        "entry_threshold": float(entry_threshold),
        "denominator_weight": float(denominator),
        "contributing_weight": float(contributing_weight),
        "unavailable_weight": float(unavailable_weight),
        "neutral_reserve_weight": float(reserve_weight),
        "max_reachable_buy_score": float(max_buy_score),
        "threshold_margin": float(threshold_margin),
        "buy_reachable": max_buy_score >= entry_threshold,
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
