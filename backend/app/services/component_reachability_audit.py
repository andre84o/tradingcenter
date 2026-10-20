from __future__ import annotations

from decimal import Decimal
from typing import Any

from app.config import Settings
from app.domain.models import TradeAction
from app.services.agent_strategy import (
    SCORE_NORMALIZATION_ACTIVE_V2,
    SCORE_NORMALIZATION_LEGACY_V1,
    SCORE_NORMALIZATION_NONZERO_V3,
    SEED_AGENT_GENOMES,
    _required_component_contract,
    evaluate_agent_signal,
    evaluate_required_component_gate,
    macro_unavailable_reason,
    news_unavailable_reason,
)

AUDIT_VERSION = "component-availability-genome-reachability-audit-v1.5"

TECHNICALLY_BROKEN = "technically_broken"
COMPONENT_BLOCKED = "component_blocked"
MATHEMATICALLY_UNREACHABLE = "mathematically_unreachable"
REACHABLE_BELOW_THRESHOLD = "reachable_but_currently_below_threshold"
LEGITIMATELY_HOLD = "legitimately_hold"
READY_CLASSIFICATION = "ready"
# Most severe first; a lineage takes the most severe symbol classification.
_CLASSIFICATION_SEVERITY = (
    TECHNICALLY_BROKEN,
    COMPONENT_BLOCKED,
    MATHEMATICALLY_UNREACHABLE,
    REACHABLE_BELOW_THRESHOLD,
    LEGITIMATELY_HOLD,
    READY_CLASSIFICATION,
)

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
    elif news_unavailable_reason(news_output) is not None:
        news_availability = "temporarily_unavailable"
        news_contribution = False
        news_reason = str(news_unavailable_reason(news_output))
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
    elif macro_unavailable_reason(macro_output) is not None:
        macro_availability = "temporarily_unavailable"
        macro_contribution = False
        macro_reason = str(macro_unavailable_reason(macro_output))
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
            "retained_in_denominator": False,
            "reason": "python_chief_structurally_absent_excluded_from_denominator",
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
    runtime_score_normalization: str | None = None,
) -> dict[str, dict[str, Any]]:
    if not isinstance(intelligence_run, dict):
        return {}
    nonzero = runtime_score_normalization == SCORE_NORMALIZATION_NONZERO_V3

    quant_context = intelligence_run.get("quant_context") or {}
    if not isinstance(quant_context, dict):
        return {}

    result: dict[str, dict[str, Any]] = {}
    for symbol in sorted(
        str(item)
        for item in quant_context.keys()
        if str(item).strip()
    ):
        signal = evaluate_agent_signal(
            genome=genome,
            symbol=symbol,
            intelligence_run=intelligence_run,
            runtime_score_normalization=runtime_score_normalization,
        )
        signal_components = signal.snapshot.get("components") or {}
        snapshot = signal.snapshot

        quant_score = _d(signal_components.get("quant"), "0")
        news_score = _d(signal_components.get("news"), "0")
        macro_score = _d(signal_components.get("macro"), "0")
        chief_score = _d(signal_components.get("chief"), "0")

        w_quant = normalized_weights["quant"]
        w_news = normalized_weights["news"]
        w_macro = normalized_weights["macro"]
        w_chief = normalized_weights["chief"]

        # Only components the runtime treated as available contribute to
        # the numerator (score-agent-availability-v2).
        available = snapshot.get("score_contribution_available") or {}
        news_term = news_score if available.get("news") else ZERO
        macro_term = macro_score if available.get("macro") else ZERO
        chief_term = chief_score if available.get("chief") else ZERO
        fixed_without_quant = (
            news_term * w_news
            + macro_term * w_macro
            + chief_term * w_chief
        )
        quant_max = (
            ONE
            if components["quant"]["contribution_available"]
            else ZERO
        )
        symbol_denominator = denominator
        if nonzero:
            # PAPER runtime: only components contributing a non-zero value
            # stay in the denominator; Quant at its maximum is non-zero.
            symbol_denominator = sum(
                (
                    abs(weight)
                    for weight, term in (
                        (w_news, news_term),
                        (w_macro, macro_term),
                        (w_chief, chief_term),
                    )
                    if term != ZERO
                ),
                abs(w_quant) if quant_max else ZERO,
            )
            if symbol_denominator <= ZERO:
                symbol_denominator = ONE
        current_state_max = (
            quant_max * w_quant + fixed_without_quant
        ) / symbol_denominator

        if (
            components["quant"]["contribution_available"]
            and w_quant != ZERO
        ):
            required_quant = (
                entry_threshold * symbol_denominator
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

        gate = snapshot.get("required_component_gate") or {}
        htf = snapshot.get("higher_timeframe_entry_filter") or {}
        score_crosses = signal.score >= entry_threshold
        missing_required = list(
            gate.get("missing_required_components") or []
        )
        if not components["quant"]["contribution_available"]:
            classification = TECHNICALLY_BROKEN
            blocking_gate = "quant_context_missing"
        elif missing_required:
            classification = COMPONENT_BLOCKED
            blocking_gate = "required_component:" + ",".join(
                missing_required
            )
        elif not structural_buy_reachable:
            classification = MATHEMATICALLY_UNREACHABLE
            blocking_gate = "structural_max_below_threshold"
        elif signal.action == TradeAction.BUY:
            classification = READY_CLASSIFICATION
            blocking_gate = "none"
        elif score_crosses and snapshot.get("critic_veto_applied"):
            classification = LEGITIMATELY_HOLD
            blocking_gate = "critic_veto"
        elif score_crosses and snapshot.get(
            "higher_timeframe_veto_applied"
        ):
            classification = LEGITIMATELY_HOLD
            blocking_gate = (
                f"higher_timeframe_filter:{htf.get('reason')}"
            )
        elif current_state_max < entry_threshold:
            # Even Quant=+1 cannot reach the threshold with the current
            # News/Macro state: the lineage waits for supportive context.
            classification = LEGITIMATELY_HOLD
            blocking_gate = (
                "current_component_state:required_quant_gt_1"
                if required_quant is not None and required_quant > ONE
                else "current_component_state"
            )
        else:
            classification = REACHABLE_BELOW_THRESHOLD
            blocking_gate = "score_below_threshold"

        result[symbol] = {
            "status": status,
            "current_score": float(signal.score),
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
                news_score=news_term,
                chief_score=chief_term,
                components=components,
                current_macro_score=macro_score,
            ),
            "action": signal.action.value,
            "classification": classification,
            "blocking_gate": blocking_gate,
            "timeframe_scores": snapshot.get("timeframe_scores") or {},
            "score_denominator": snapshot.get("score_denominator"),
            "score_denominator_components": snapshot.get(
                "score_denominator_components"
            ),
            "critic_block_entry": snapshot.get("critic_block_entry"),
            "critic_veto_applied": snapshot.get("critic_veto_applied"),
            "higher_timeframe_filter": {
                "enabled": htf.get("enabled"),
                "passed": htf.get("passed"),
                "reason": htf.get("reason"),
                "rules": htf.get("rules"),
            },
            "required_component_gate": gate,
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
    runtime_score_normalization: str | None = None,
) -> dict[str, Any]:
    weights = genome.get("weights") or {}
    normalized_weights = {
        role: _d(weights.get(role), "1")
        for role in _COMPONENTS
    }
    normalization_policy = str(
        genome.get("score_normalization_policy")
        or SCORE_NORMALIZATION_LEGACY_V1
    ).strip()
    if normalization_policy not in {
        SCORE_NORMALIZATION_LEGACY_V1,
        SCORE_NORMALIZATION_ACTIVE_V2,
    }:
        normalization_policy = SCORE_NORMALIZATION_LEGACY_V1
    # Same rule as evaluate_agent_signal for the PAPER runtime policy.
    if (
        runtime_score_normalization == SCORE_NORMALIZATION_NONZERO_V3
        and not genome.get("score_normalization_policy")
        and _required_component_contract(genome)[0] is not None
    ):
        normalization_policy = SCORE_NORMALIZATION_NONZERO_V3
    else:
        runtime_score_normalization = None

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

    if normalization_policy in {
        SCORE_NORMALIZATION_ACTIVE_V2,
        SCORE_NORMALIZATION_NONZERO_V3,
    }:
        # Under the PAPER nonzero policy every component at its maximum is
        # non-zero, so the structural maximum equals active-contributors.
        denominator = contributing_weight
    else:
        # legacy-retained-v1 keeps temporarily unavailable weights but not
        # the structurally absent Python-Chief reserve.
        denominator = sum(
            (
                abs(normalized_weights[role])
                for role in _COMPONENTS
                if components[role]["availability"] != "neutral_reserve"
            ),
            ZERO,
        )
    if denominator <= ZERO:
        denominator = ONE

    max_buy_score = contributing_weight / denominator
    entry_threshold = _d(genome.get("entry_threshold"), "0.35")
    threshold_margin = max_buy_score - entry_threshold
    structural_buy_reachable = max_buy_score >= entry_threshold
    required_gate = evaluate_required_component_gate(
        genome=genome,
        normalization_policy=normalization_policy,
        contribution_available={
            role: bool(components[role]["contribution_available"])
            for role in _COMPONENTS
        },
    )
    current_state = _current_state_by_symbol(
        genome=genome,
        components=components,
        intelligence_run=intelligence_run,
        normalized_weights=normalized_weights,
        denominator=denominator,
        entry_threshold=entry_threshold,
        structural_buy_reachable=structural_buy_reachable,
        runtime_score_normalization=runtime_score_normalization,
    )

    return {
        "lineage": str(genome.get("lineage") or ""),
        "score_normalization_policy": normalization_policy,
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
        "blocking_components": (
            list(required_gate["missing_required_components"])
            if required_gate["mode"] == "enforced"
            else [
                role
                for role in _COMPONENTS
                if (
                    not components[role]["contribution_available"]
                    and components[role]["availability"]
                    != "neutral_reserve"
                    and normalized_weights[role] != ZERO
                )
            ]
        ),
        "required_component_gate": required_gate,
        "higher_timeframe_entry_filter_rules": (
            (genome.get("higher_timeframe_entry_filter") or {}).get(
                "rules"
            )
            or []
        ),
        "classification": _lineage_classification(current_state),
        "classification_by_symbol": {
            symbol: row.get("classification")
            for symbol, row in current_state.items()
        },
        "blocking_gate_by_symbol": {
            symbol: row.get("blocking_gate")
            for symbol, row in current_state.items()
        },
    }


def _lineage_classification(
    current_state: dict[str, dict[str, Any]],
) -> str | None:
    values = [
        row.get("classification")
        for row in current_state.values()
        if row.get("classification")
    ]
    for candidate in _CLASSIFICATION_SEVERITY:
        if candidate in values:
            return candidate
    return None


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
            runtime_score_normalization=(
                settings.paper_score_normalization_policy
            ),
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
            "supported": [
                SCORE_NORMALIZATION_LEGACY_V1,
                SCORE_NORMALIZATION_ACTIVE_V2,
            ],
            "default_when_missing": SCORE_NORMALIZATION_LEGACY_V1,
            "seed_policy": SCORE_NORMALIZATION_LEGACY_V1,
            "active_contributors_v2": (
                "denominator includes only contribution-available "
                "component weights"
            ),
            "legacy_retained_v1": (
                "denominator retains all configured component weights "
                "except the structurally absent Python-Chief reserve"
            ),
            "score_behavior_changed": False,
            "versioned_alternative_available": True,
            "change_is_explicitly_versioned": True,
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
