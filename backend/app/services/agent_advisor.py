"""Agent Strategy Advisor v1: deterministic diagnosis of the PAPER colony.

The advisor answers three operator questions from evidence that the system
already persists:

* is something broken in the flow that keeps agents from working?
* why are agents not trading?
* why are agents not profitable, and what should be tested next?

Phase 1 is fully deterministic. No AI provider is called. Every finding
cites the evidence it was derived from, and every strategy suggestion is a
research proposal for the existing validation chain (Replay -> purged
walk-forward -> PAPER Shadow -> Promotion Gate). The advisor never mutates
genomes, Risk Guard, PAPER execution, Champion state or LIVE authority.
"""

from __future__ import annotations

from collections import Counter, defaultdict
from datetime import datetime, timedelta
from decimal import Decimal, InvalidOperation
from typing import Any, Iterable

from app.services.agent_advisor_statistics import (
    TIER_INDICATIVE,
    TIER_OBSERVATION,
    TIER_SUPPORTED,
    mean_test,
    proportion_test,
)
from app.services.agent_inactivity_learning import (
    CLASS_INSUFFICIENT_EVIDENCE,
    CLASS_MISCALIBRATED_THRESHOLD,
    CLASS_STRUCTURAL,
    CLASS_TECHNICAL_FAULT,
    CLASS_TRADING,
    analyze_agent_inactivity,
)
from app.services.agent_advisor_process import build_agent_process
from app.services.agent_self_diagnosis import build_agent_self_diagnosis
from app.services.probation_auto_recovery import plan_probation_recovery
from app.services.agent_advisor_counterfactual import evaluate_cold_normalization
from app.services.agent_economic_case import (
    build_agent_economic_case,
    economic_rationale,
)
from app.services.agent_recommendations import (
    build_agent_recommendations,
    run_status,
)
from app.services.agent_root_cause import analyze_agent_root_cause
from app.services.legacy_genome import classify_parent_relation
from app.services.legacy_runtime_parent import resolve_validation_parent
from app.services.strategy_baseline import get_strategy_baseline
from app.services.autonomous_strategy_evolution import (
    AUTONOMOUS_EVOLUTION_VERSION,
    EVIDENCE_FLOORS,
    MUTATION_KIND_CATEGORICAL,
    MUTATION_KIND_NUMERIC,
    genome_fingerprint,
    hypothesis_identity,
)
from app.services.knowledge_bank import (
    canonical_fingerprint,
    to_json_compatible,
)
from app.services.loss_path_analyzer import estimate_break_even_mfe_pct
from app.services.paper_agent_diagnostics import evidence_strength


ADVISOR_VERSION = "agent-strategy-advisor-v2"

CRITICAL = "critical"
WARNING = "warning"
INFO = "info"
SEVERITY_ORDER = {CRITICAL: 0, WARNING: 1, INFO: 2}

CATEGORY_FLOW = "flow"
CATEGORY_NO_TRADES = "no_trades"
CATEGORY_PROFITABILITY = "profitability"
CATEGORY_LEARNING = "learning"
CATEGORY_RESEARCH = "research"
CATEGORY_ORDER = {
    CATEGORY_FLOW: 0,
    CATEGORY_NO_TRADES: 1,
    CATEGORY_PROFITABILITY: 2,
    CATEGORY_LEARNING: 3,
    CATEGORY_RESEARCH: 4,
}

STATUS_CRITICAL = "CRITICAL"
STATUS_ATTENTION = "ATTENTION"
STATUS_INCOMPLETE = "INCOMPLETE"
STATUS_OK = "OK"

CORE_WORKER_UNITS = frozenset(
    {
        "tradingcenter-market-data.service",
        "tradingcenter-quant.service",
        "tradingcenter-intelligence.service",
        "tradingcenter-colony.service",
    }
)

VALIDATION_PATH = (
    "replay_runtime_faithful",
    "purged_walk_forward",
    "regime_analysis",
    "evidence_policy",
    "paper_shadow",
    "promotion_gate",
)

# Minimum closed outcomes before profitability rules are evaluated at all,
# and before they may exceed INFO severity.
MIN_OUTCOMES_FOR_RULES = 5
MIN_OUTCOMES_FOR_WARNING = 10

AUTHORITY: dict[str, Any] = {
    "observational_only": True,
    "ai_used": False,
    "paper_execution_authority": False,
    "live_execution_authority": False,
    "risk_guard_mutation": False,
    "genome_mutation": False,
    "candidate_creation": False,
    "promotion_authority": False,
}

LIMITATIONS: list[dict[str, str]] = [
    {
        "sv": (
            "Alla slutsatser är deskriptiva samband från persisterad "
            "PAPER-evidens, inte bevisad kausalitet."
        ),
        "en": (
            "All conclusions are descriptive associations from persisted "
            "PAPER evidence, not proven causality."
        ),
    },
    {
        "sv": (
            "Strategiförslag är testhypoteser. De måste gå genom Replay, "
            "purged walk-forward, PAPER Shadow och Promotion Gate innan "
            "något ändras."
        ),
        "en": (
            "Strategy suggestions are test hypotheses. They must pass "
            "Replay, purged walk-forward, PAPER Shadow and Promotion Gate "
            "before anything changes."
        ),
    },
    {
        "sv": (
            "Rådgivaren har ingen exekveringsmakt och ändrar aldrig "
            "genomer, Risk Guard, PAPER eller LIVE."
        ),
        "en": (
            "The advisor has no execution authority and never changes "
            "genomes, Risk Guard, PAPER or LIVE."
        ),
    },
]


def _text(sv: str, en: str) -> dict[str, str]:
    return {"sv": sv, "en": en}


def _d(value: Any) -> Decimal | None:
    if value is None or isinstance(value, bool):
        return None
    try:
        parsed = Decimal(str(value))
    except (InvalidOperation, ValueError):
        return None
    if not parsed.is_finite():
        return None
    return parsed


def _f(value: Any, digits: int = 4) -> float | None:
    parsed = _d(value)
    if parsed is None:
        return None
    return round(float(parsed), digits)


def _fmt(value: Any, digits: int = 2) -> str:
    parsed = _d(value)
    if parsed is None:
        return "?"
    return f"{float(parsed):.{digits}f}"


def _pct(numerator: int, denominator: int) -> float | None:
    if denominator <= 0:
        return None
    return round(numerator * 100 / denominator, 1)


def _agent_label(agent: dict[str, Any]) -> str:
    number = agent.get("agent_number")
    lineage = str(agent.get("lineage") or "agent")
    if number is not None:
        return f"#{number} {lineage}"
    return lineage


def _agent_scope(
    agent: dict[str, Any],
    symbol: str | None = None,
) -> dict[str, Any]:
    return {
        "type": "agent",
        "agent_id": str(agent.get("id")),
        "agent_number": agent.get("agent_number"),
        "lineage": agent.get("lineage"),
        "symbol": symbol,
        "strategy_version_id": str(agent["strategy_version_id"]) if agent.get("strategy_version_id") else None,
        "genome_fingerprint": agent.get("genome_fingerprint"),
    }


def _system_scope(**extra: Any) -> dict[str, Any]:
    return {"type": "system", **extra}


def _finding(
    *,
    code: str,
    severity: str,
    category: str,
    scope: dict[str, Any],
    title: dict[str, str],
    detail: dict[str, str],
    action: dict[str, str],
    evidence: dict[str, Any] | None = None,
    strength: str | None = None,
    hypothesis_family: str | None = None,
    requires_validation: bool = False,
) -> dict[str, Any]:
    scope_key = ":".join(
        str(scope.get(key))
        for key in (
            "agent_id",
            "lineage",
            "symbol",
            "unit",
            "component",
            "candidate_id",
            "recommendation_key",
            "strategy_version_id",
            "genome_fingerprint",
        )
        if scope.get(key) is not None
    )
    return {
        "id": f"{code}:{scope_key}" if scope_key else code,
        "code": code,
        "severity": severity,
        "category": category,
        "scope": scope,
        "title": title,
        "detail": detail,
        "action": action,
        "evidence": to_json_compatible(evidence or {}),
        "evidence_strength": strength,
        "hypothesis_family": hypothesis_family,
        "validation_path": (
            list(VALIDATION_PATH) if requires_validation else None
        ),
        "evidence_tier": None,
        "problem_domain": None,
    }


def _capped(severity: str, sample_size: int) -> str:
    """Small samples may inform, never alarm."""

    if sample_size < MIN_OUTCOMES_FOR_WARNING and severity != INFO:
        return INFO
    return severity


# ---------------------------------------------------------------------------
# Risk Guard reason guidance
# ---------------------------------------------------------------------------

RISK_REASON_GUIDANCE: dict[str, dict[str, dict[str, str]]] = {
    "confidence_below_threshold": {
        "why": _text(
            "Signalens confidence ligger under genomets min_confidence.",
            "Signal confidence is below the genome min_confidence.",
        ),
        "action": _text(
            "Jämför min_confidence med entry_threshold. För BUY är "
            "confidence lika med |score|, så min_confidence över "
            "entry_threshold blockerar en del av alla köpsignaler. Testa "
            "min_confidence via parameterspåret.",
            "Compare min_confidence with entry_threshold. For BUY, "
            "confidence equals |score|, so min_confidence above "
            "entry_threshold blocks part of every buy signal. Test "
            "min_confidence through the parameter track.",
        ),
    },
    "trade_cooldown": {
        "why": _text(
            "Köpet kom inom genomets cooldown efter förra affären.",
            "The buy arrived inside the genome cooldown after the last "
            "trade.",
        ),
        "action": _text(
            "Normalt skydd mot överhandel. Om det dominerar, granska om "
            "signalen flimrar runt tröskeln snarare än att sänka "
            "cooldown.",
            "Normal over-trading protection. If it dominates, check "
            "whether the signal flickers around the threshold rather "
            "than lowering the cooldown.",
        ),
    },
    "critic_entry_block": {
        "why": _text(
            "Claude Critic flaggade block_entry för symbolen.",
            "The Claude Critic flagged block_entry for the symbol.",
        ),
        "action": _text(
            "Critic körs bara när Quant och Macro är oense. Granska "
            "critic-utfallen i AI-shadow-utvärderingen innan något "
            "ändras.",
            "The critic only runs when Quant and Macro disagree. Review "
            "critic outcomes in the AI shadow evaluation before changing "
            "anything.",
        ),
    },
    "event_risk_guard": {
        "why": _text(
            "Händelserisken nådde genomets max_event_risk.",
            "Event risk reached the genome max_event_risk.",
        ),
        "action": _text(
            "Avsiktligt skydd vid kritiska Fed/SEC-händelser. Kontrollera "
            "att nyhetsflödena är färska och inte fastnat på en gammal "
            "händelse.",
            "Intentional protection around critical Fed/SEC events. "
            "Check that the event feeds are fresh and not stuck on an "
            "old event.",
        ),
    },
    "colony_daily_loss_guard": {
        "why": _text(
            "Kolonins dagliga förlustgräns är nådd.",
            "The colony daily loss limit has been reached.",
        ),
        "action": _text(
            "Inga nya köp förrän nästa UTC-dag. Granska vilka agenter "
            "som orsakade dagens förlust.",
            "No new entries until the next UTC day. Review which agents "
            "caused today's loss.",
        ),
    },
    "colony_total_exposure_guard": {
        "why": _text(
            "Kolonins totala exponering skulle överskrida gränsen.",
            "Colony total exposure would exceed its limit.",
        ),
        "action": _text(
            "Öppna positioner tar upp hela exponeringsutrymmet. "
            "Kontrollera att positioner faktiskt stängs av SL/TP eller "
            "max hold.",
            "Open positions consume the whole exposure budget. Check "
            "that positions actually close through SL/TP or max hold.",
        ),
    },
    "insufficient_risk_capacity": {
        "why": _text(
            "Godkänd positionsstorlek blev under minsta notional.",
            "The approved position size fell below the minimum "
            "notional.",
        ),
        "action": _text(
            "Agentens kapital eller riskbudget är för liten. Detta är "
            "ofta ett tecken på att agenten redan förlorat mycket.",
            "The agent capital or risk budget is too small. This often "
            "means the agent has already lost a lot.",
        ),
    },
    "risk_policy_below_min_notional": {
        "why": _text(
            "Recovery-policyns storlek blev under minsta notional.",
            "The recovery policy size fell below the minimum notional.",
        ),
        "action": _text(
            "PROBATION eller drawdown-tak krymper positionen under "
            "minimum. Agenten kan inte samla återhämtningsevidens.",
            "PROBATION or drawdown caps shrink the position below the "
            "minimum. The agent cannot collect recovery evidence.",
        ),
    },
    "critic_high_risk_below_min_notional": {
        "why": _text(
            "Critic-reducerad storlek blev under minsta notional.",
            "The critic-reduced size fell below the minimum notional.",
        ),
        "action": _text(
            "Kombinationen av critic high risk och litet kapital "
            "blockerar köp helt.",
            "The combination of critic high risk and small capital "
            "blocks entries entirely.",
        ),
    },
    "max_drawdown_guard": {
        "why": _text(
            "Agentens drawdown har nått genomets max_drawdown_pct "
            "(legacy-riskpolicy).",
            "The agent drawdown reached the genome max_drawdown_pct "
            "(legacy risk policy).",
        ),
        "action": _text(
            "Detta är ett flödeslås: en agent som inte får handla kan "
            "aldrig återhämta sin drawdown. Den befintliga opt-in-paret "
            "lifecycle-policy-v1 och risk-guard-recovery-v1 ersätter "
            "låset med PROBATION och mindre positioner. Migrering kräver "
            "ett separat beslut.",
            "This is a flow lock: an agent that may not trade can never "
            "recover its drawdown. The existing opt-in pair "
            "lifecycle-policy-v1 and risk-guard-recovery-v1 replaces the "
            "lock with PROBATION and smaller positions. Migration needs "
            "a separate decision.",
        ),
    },
    "lifecycle_no_new_entry": {
        "why": _text(
            "Agenten är RETIRED eller DEAD i lifecycle v1.",
            "The agent is RETIRED or DEAD in lifecycle v1.",
        ),
        "action": _text(
            "Förväntat beteende. Agenten bör ersättas av en ny linje "
            "eller klon.",
            "Expected behaviour. The agent should be replaced by a new "
            "lineage or clone.",
        ),
    },
    "execution_halted": {
        "why": _text(
            "Agenten har execution_halted satt.",
            "The agent has execution_halted set.",
        ),
        "action": _text(
            "Utred halt-orsaken innan haltet hävs.",
            "Investigate the halt reason before clearing the halt.",
        ),
    },
    "market_data_stale": {
        "why": _text(
            "Marknadsreferensen var för gammal vid beslutet.",
            "The market reference was too old at decision time.",
        ),
        "action": _text(
            "Kontrollera market-data- och realtime-execution-tjänsterna.",
            "Check the market-data and realtime-execution services.",
        ),
    },
    "market_data_freshness_unknown": {
        "why": _text(
            "Marknadsreferensens ålder var okänd vid beslutet.",
            "The market reference age was unknown at decision time.",
        ),
        "action": _text(
            "Kontrollera att marknadsobservationer persisteras.",
            "Check that market observations are persisted.",
        ),
    },
}

_GENERIC_REASON = {
    "why": _text(
        "Risk Guard avslog köpet.",
        "Risk Guard rejected the entry.",
    ),
    "action": _text(
        "Granska risk_evaluations för beslutet i Decision Provenance.",
        "Review risk_evaluations for the decision in Decision "
        "Provenance.",
    ),
}


def _reason_guidance(reason: str) -> dict[str, dict[str, str]]:
    return RISK_REASON_GUIDANCE.get(reason, _GENERIC_REASON)


# ---------------------------------------------------------------------------
# Flow rules
# ---------------------------------------------------------------------------


def _section_findings(
    sections: dict[str, dict[str, Any]],
) -> list[dict[str, Any]]:
    findings = []
    for name, section in sorted(sections.items()):
        if section.get("available", False):
            continue
        findings.append(
            _finding(
                code="advisor_evidence_unavailable",
                severity=WARNING,
                category=CATEGORY_FLOW,
                scope=_system_scope(component=name),
                title=_text(
                    f"Evidens saknas: {name}",
                    f"Evidence unavailable: {name}",
                ),
                detail=_text(
                    "Rådgivaren kunde inte läsa denna källa. Slutsatser "
                    "som beror på den saknas i rapporten.",
                    "The advisor could not read this source. Conclusions "
                    "that depend on it are missing from the report.",
                ),
                action=_text(
                    "Kontrollera databasen och tjänsten bakom källan.",
                    "Check the database and the service behind the "
                    "source.",
                ),
                evidence={"error": section.get("error")},
            )
        )
    return findings


def _worker_findings(
    workers: list[dict[str, Any]] | None,
) -> list[dict[str, Any]]:
    if not workers:
        return []
    findings = []
    observable = [
        worker
        for worker in workers
        if worker.get("status") not in {"unknown", "unavailable"}
    ]
    if not observable:
        findings.append(
            _finding(
                code="worker_health_unobservable",
                severity=INFO,
                category=CATEGORY_FLOW,
                scope=_system_scope(),
                title=_text(
                    "Workerstatus kan inte läsas härifrån",
                    "Worker status is not observable from here",
                ),
                detail=_text(
                    "API:t kan inte läsa systemd. Färskhetskontrollerna "
                    "nedan är då den enda hälsosignalen.",
                    "The API cannot read systemd. The freshness checks "
                    "below are then the only health signal.",
                ),
                action=_text(
                    "Kör API:t på samma VPS som workertjänsterna för "
                    "full hälsobild.",
                    "Run the API on the same VPS as the worker services "
                    "for a full health picture.",
                ),
            )
        )
        return findings

    for worker in observable:
        status = str(worker.get("status") or "")
        if status == "healthy":
            continue
        unit = str(worker.get("unit") or "")
        core = unit in CORE_WORKER_UNITS
        severity = (
            CRITICAL
            if status in {"failed", "degraded"} and core
            else WARNING
        )
        findings.append(
            _finding(
                code="worker_unhealthy",
                severity=severity,
                category=CATEGORY_FLOW,
                scope=_system_scope(unit=unit),
                title=_text(
                    f"{unit} är {status}",
                    f"{unit} is {status}",
                ),
                detail=_text(
                    "En tjänst i handelskedjan körs inte normalt. Alla "
                    "steg efter den stannar eller arbetar på gammal data.",
                    "A service in the trading chain is not running "
                    "normally. Every step after it stops or works on "
                    "stale data.",
                ),
                action=_text(
                    f"Kör 'journalctl -u {unit} -n 200' på VPS:en och "
                    "åtgärda felet. Watchdogen startar om kärntjänster "
                    "automatiskt men löser inte grundorsaken.",
                    f"Run 'journalctl -u {unit} -n 200' on the VPS and "
                    "fix the error. The watchdog restarts core services "
                    "automatically but does not fix the root cause.",
                ),
                evidence={
                    key: worker.get(key)
                    for key in (
                        "status",
                        "active_state",
                        "sub_state",
                        "restart_count",
                        "result",
                        "exit_status",
                    )
                },
            )
        )
    return findings


_FRESHNESS_LABELS = {
    "quant": _text("Quant-snapshots", "Quant snapshots"),
    "intelligence": _text("Intelligence-körningar", "Intelligence runs"),
    "colony_decisions": _text("Kolonibeslut", "Colony decisions"),
}


def _freshness_findings(
    freshness: dict[str, dict[str, Any]] | None,
) -> list[dict[str, Any]]:
    if not freshness:
        return []
    findings = []
    for key, label in _FRESHNESS_LABELS.items():
        row = freshness.get(key) or {}
        status = str(row.get("status") or "")
        if status in {"healthy", "observed", ""}:
            continue
        severity = CRITICAL if status == "stale" else WARNING
        age = row.get("age_seconds")
        if status == "unknown" or not isinstance(age, int):
            title = _text(
                f"Inga {label['sv'].lower()} hittades",
                f"No {label['en'].lower()} were found",
            )
        else:
            title = _text(
                f"{label['sv']} är {status} ({age // 60} min gamla)",
                f"{label['en']} are {status} ({age // 60} min old)",
            )
        findings.append(
            _finding(
                code="data_not_fresh",
                severity=severity,
                category=CATEGORY_FLOW,
                scope=_system_scope(component=key),
                title=title,
                detail=_text(
                    "Agenterna fattar beslut på data som inte "
                    "uppdateras. Risk Guard avslår då köp med "
                    "market_data_stale eller så uteblir beslut helt.",
                    "Agents decide on data that is not updating. Risk "
                    "Guard then rejects entries with market_data_stale or "
                    "decisions stop entirely.",
                ),
                action=_text(
                    "Kontrollera tjänsten som producerar datan och dess "
                    "beroenden (market-data → quant → intelligence → "
                    "colony).",
                    "Check the service producing this data and its "
                    "dependencies (market-data → quant → intelligence → "
                    "colony).",
                ),
                evidence=row,
            )
        )
    return findings


def _ai_budget_findings(
    ai_budget: dict[str, Any] | None,
) -> list[dict[str, Any]]:
    if not ai_budget:
        return []
    findings = []
    blocked = ai_budget.get("blocked_reason")
    if blocked:
        findings.append(
            _finding(
                code="ai_budget_blocked",
                severity=CRITICAL,
                category=CATEGORY_FLOW,
                scope=_system_scope(component="ai_budget"),
                title=_text(
                    "Global AI-budget är slut",
                    "Global AI budget is exhausted",
                ),
                detail=_text(
                    "När budgeten är blockerad pausas intelligence och "
                    "alla agenter hålls i HOLD (ai_budget_paused).",
                    "While the budget is blocked, intelligence pauses and "
                    "every agent is held in HOLD (ai_budget_paused).",
                ),
                action=_text(
                    "Höj AI_HOURLY/DAILY_SPEND_LIMIT_USD eller sänk "
                    "kostnaden, till exempel via längre "
                    "MACRO_ANALYSIS_CACHE_SECONDS.",
                    "Raise AI_HOURLY/DAILY_SPEND_LIMIT_USD or lower cost, "
                    "for example through a longer "
                    "MACRO_ANALYSIS_CACHE_SECONDS.",
                ),
                evidence={"blocked_reason": blocked},
            )
        )
    for provider in ai_budget.get("provider_hard_blocks") or []:
        name = str(provider.get("provider") or "")
        findings.append(
            _finding(
                code="ai_provider_budget_blocked",
                severity=WARNING,
                category=CATEGORY_FLOW,
                scope=_system_scope(component=f"ai_budget:{name}"),
                title=_text(
                    f"AI-budget för {name} är slut",
                    f"AI budget for {name} is exhausted",
                ),
                detail=_text(
                    "Rollerna hos denna leverantör faller tillbaka till "
                    "neutral output. Komponenter som agenterna kräver kan "
                    "då bli otillgängliga.",
                    "This provider's roles fall back to neutral output. "
                    "Components that agents require may then become "
                    "unavailable.",
                ),
                action=_text(
                    "Höj leverantörens hårda gräns eller acceptera att "
                    "komponenten saknas tills nästa period.",
                    "Raise the provider hard limit or accept the missing "
                    "component until the next period.",
                ),
                evidence=provider,
            )
        )
    return findings


def _component_findings(
    components: dict[str, dict[str, Any]] | None,
    agents: list[dict[str, Any]],
) -> list[dict[str, Any]]:
    if not components:
        return []
    findings = []
    for role, component in sorted(components.items()):
        availability = str(component.get("availability") or "")
        if component.get("contribution_available") or (
            availability == "neutral_reserve"
        ):
            continue
        affected = [
            agent
            for agent in agents
            if _d(((agent.get("genome") or {}).get("weights") or {}).get(role))
            not in (None, Decimal("0"))
        ]
        blocked = [
            agent
            for agent in affected
            if role
            in (
                (agent.get("reachability") or {}).get("blocking_components")
                or []
            )
        ]
        severity = CRITICAL if blocked else WARNING
        reason = str(component.get("reason") or availability)
        findings.append(
            _finding(
                code="component_unavailable",
                severity=severity,
                category=CATEGORY_FLOW,
                scope=_system_scope(component=role),
                title=_text(
                    f"Komponenten {role} bidrar inte till score",
                    f"The {role} component does not contribute to score",
                ),
                detail=_text(
                    f"Orsak: {reason}. {len(affected)} agenter har vikt "
                    f"på {role}, och för {len(blocked)} av dem blockerar "
                    "det köp helt.",
                    f"Reason: {reason}. {len(affected)} agents weight "
                    f"{role}, and for {len(blocked)} of them it blocks "
                    "entries entirely.",
                ),
                action=_text(
                    "Slå på komponenten (kill switch, API-nyckel, "
                    "nyhetsflöden eller market-intel-snapshot) eller "
                    "testa active-contributors-v2-normalisering för de "
                    "berörda linjerna via det befintliga autonoma spåret.",
                    "Enable the component (kill switch, API key, event "
                    "feeds or market-intel snapshot) or test "
                    "active-contributors-v2 normalization for the "
                    "affected lineages through the existing autonomous "
                    "track.",
                ),
                evidence={
                    "availability": availability,
                    "reason": reason,
                    "affected_agents": [
                        _agent_label(agent) for agent in affected
                    ],
                    "blocked_agents": [
                        _agent_label(agent) for agent in blocked
                    ],
                },
            )
        )
    return findings


# The autonomous improvement chain, in order (improvement_loop_disabled and
# its issue probe).
IMPROVEMENT_LOOP_FLAGS = (
    ("learning_auto_paper_analysis_enabled", "LEARNING_AUTO_PAPER_ANALYSIS_ENABLED"),
    ("learning_auto_strategy_evolution_enabled", "LEARNING_AUTO_STRATEGY_EVOLUTION_ENABLED"),
    ("research_isolated_runner_enabled", "RESEARCH_ISOLATED_RUNNER_ENABLED"),
    ("research_auto_parameter_evolution_enabled", "RESEARCH_AUTO_PARAMETER_EVOLUTION_ENABLED"),
    ("research_auto_challenger_enabled", "RESEARCH_AUTO_CHALLENGER_ENABLED"),
    ("paper_shadow_enabled", "PAPER_SHADOW_ENABLED"),
    ("paper_promotion_gate_enabled", "PAPER_PROMOTION_GATE_ENABLED"),
)


def halt_reason_constraint_ok(schema_checks: dict[str, Any] | None) -> bool | None:
    """True when the agents halt-reason check allows CHAMPION_HEALTH_DEGRADED,
    False when it does not, None when the definition cannot be read."""
    definition = (schema_checks or {}).get("agents_execution_halt_reason_check")
    if not definition:
        return None
    return "CHAMPION_HEALTH_DEGRADED" in str(definition).upper()


def entry_block_code(buy_requests: int, approved: int, rejected: int) -> str | None:
    """Which Risk Guard entry finding the counts raise: every entry rejected,
    at least half rejected, or none. Shared with the issue probe."""
    if buy_requests <= 0 or rejected <= 0:
        return None
    if approved == 0:
        return "entries_blocked_by_risk_guard"
    if rejected * 2 >= buy_requests:
        return "entries_partially_blocked"
    return None


def _settings_findings(
    settings: dict[str, Any],
    learning_backlog: dict[str, Any] | None,
    outcomes_total: int,
) -> list[dict[str, Any]]:
    findings = []
    backlog = int((learning_backlog or {}).get("missing_outcomes") or 0)
    if not settings.get("learning_enabled"):
        findings.append(
            _finding(
                code="learning_worker_disabled",
                severity=CRITICAL if backlog > 0 else WARNING,
                category=CATEGORY_LEARNING,
                scope=_system_scope(component="learning"),
                title=_text(
                    "Learning är avstängd",
                    "Learning is disabled",
                ),
                detail=_text(
                    "Utan learning-workern skapas inga "
                    "trade_learning_outcomes. Då kan lifecycle v1 inte "
                    "mäta edge, Learning Analyzer får ingen data och "
                    f"ingen förbättring kan ske. {backlog} stängda "
                    "affärer väntar på utfall.",
                    "Without the learning worker no "
                    "trade_learning_outcomes are created. Lifecycle v1 "
                    "cannot measure edge, the Learning Analyzer gets no "
                    f"data and no improvement can happen. {backlog} "
                    "closed trades are waiting for outcomes.",
                ),
                action=_text(
                    "Sätt LEARNING_ENABLED=true och starta "
                    "tradingcenter-learning.service.",
                    "Set LEARNING_ENABLED=true and start "
                    "tradingcenter-learning.service.",
                ),
                evidence={"missing_outcomes": backlog},
            )
        )
    elif backlog > 0:
        oldest = (learning_backlog or {}).get("oldest_closed_at")
        findings.append(
            _finding(
                code="learning_backlog",
                severity=WARNING,
                category=CATEGORY_LEARNING,
                scope=_system_scope(component="learning"),
                title=_text(
                    f"{backlog} stängda affärer saknar utfall",
                    f"{backlog} closed trades have no outcome",
                ),
                detail=_text(
                    "Learning-workern är påslagen men har inte skapat "
                    "trade_learning_outcomes för dessa positionsepisoder. "
                    "Inlärning och lifecycle-evidens släpar.",
                    "The learning worker is enabled but has not created "
                    "trade_learning_outcomes for these position "
                    "episodes. Learning and lifecycle evidence lag.",
                ),
                action=_text(
                    "Kontrollera tradingcenter-learning.service-loggen "
                    "för fel i episodrekonstruktionen.",
                    "Check the tradingcenter-learning.service log for "
                    "episode reconstruction errors.",
                ),
                evidence=learning_backlog,
            )
        )

    disabled = [env for key, env in IMPROVEMENT_LOOP_FLAGS if not settings.get(key)]
    if disabled:
        findings.append(
            _finding(
                code="improvement_loop_disabled",
                severity=INFO,
                category=CATEGORY_LEARNING,
                scope=_system_scope(component="improvement_loop"),
                title=_text(
                    "Den autonoma förbättringsloopen är inte helt påslagen",
                    "The autonomous improvement loop is not fully enabled",
                ),
                detail=_text(
                    "Kedjan PAPER-utfall → analys → evolution → "
                    "validering → challenger → shadow → promotion står "
                    f"still vid: {', '.join(disabled)}. Agenternas "
                    "strategier förbättras då bara genom manuella beslut.",
                    "The chain PAPER outcome → analysis → evolution → "
                    "validation → challenger → shadow → promotion stops "
                    f"at: {', '.join(disabled)}. Agent strategies then "
                    "improve only through manual decisions.",
                ),
                action=_text(
                    "Flaggorna är avstängda som standard med avsikt. Slå "
                    "på dem i kedjans ordning först när det finns minst "
                    "30 PAPER-utfall per linje och symbol.",
                    "The flags are off by default on purpose. Enable "
                    "them in chain order only once there are at least 30 "
                    "PAPER outcomes per lineage and symbol.",
                ),
                evidence={
                    "disabled_flags": disabled,
                    "closed_outcomes_in_window": outcomes_total,
                },
            )
        )
    return findings


def _schema_findings(
    schema_checks: dict[str, Any] | None,
    settings: dict[str, Any],
) -> list[dict[str, Any]]:
    if halt_reason_constraint_ok(schema_checks) is not False:
        return []
    definition = (schema_checks or {}).get("agents_execution_halt_reason_check")
    enabled = bool(settings.get("paper_champion_health_halt_enabled"))
    return [
        _finding(
            code="halt_reason_constraint_mismatch",
            severity=CRITICAL if enabled else WARNING,
            category=CATEGORY_FLOW,
            scope=_system_scope(component="champion_health_halt"),
            title=_text(
                "Champion-halt kan inte sparas i databasen",
                "Champion halt cannot be stored in the database",
            ),
            detail=_text(
                "champion-health-halt-v1 skriver execution_halt_reason "
                "'CHAMPION_HEALTH_DEGRADED_V1:<fingerprint>', men "
                "constrainten agents_execution_halt_reason_check tillåter "
                "bara TECHNICAL_FAILURE, DATA_INTEGRITY_FAILURE och "
                "MANUAL_SAFETY_STOP. Ett halt skulle avvisas med "
                "check-violation och en degraderad champion fortsätter "
                "handla.",
                "champion-health-halt-v1 writes execution_halt_reason "
                "'CHAMPION_HEALTH_DEGRADED_V1:<fingerprint>', but the "
                "agents_execution_halt_reason_check constraint only "
                "allows TECHNICAL_FAILURE, DATA_INTEGRITY_FAILURE and "
                "MANUAL_SAFETY_STOP. A halt would fail with a check "
                "violation and a degraded champion keeps trading.",
            ),
            action=_text(
                "Lägg till en migration som tillåter prefixet "
                "CHAMPION_HEALTH_DEGRADED_V1: i constrainten innan "
                "PAPER_CHAMPION_HEALTH_HALT_ENABLED slås på.",
                "Add a migration that allows the "
                "CHAMPION_HEALTH_DEGRADED_V1: prefix in the constraint "
                "before enabling PAPER_CHAMPION_HEALTH_HALT_ENABLED.",
            ),
            evidence={
                "constraint_definition": definition,
                "paper_champion_health_halt_enabled": enabled,
            },
        )
    ]


# ---------------------------------------------------------------------------
# Per-agent aggregation
# ---------------------------------------------------------------------------



def _matches_current_strategy(
    agent: dict[str, Any], row: dict[str, Any], *,
    genome_key: str, version_key: str,
) -> bool:
    """Use immutable Strategy Version first; genome hash for legacy only."""
    version = agent.get("strategy_version_id")
    observed = row.get(version_key)
    if version is not None:
        return str(observed or "") == str(version)
    if observed is not None:
        return False
    genome = agent.get("genome_fingerprint")
    return genome is None or row.get(genome_key) == genome


def _execution_findings(
    agent: dict[str, Any], rows: list[dict[str, Any]],
) -> tuple[list[dict[str, Any]], str | None]:
    missing = sum(int(r.get("missing_orders") or 0) for r in rows)
    unfilled = sum(int(r.get("unfilled_orders") or 0) for r in rows)
    terminal = sum(int(r.get("rejected_or_cancelled_orders") or 0) for r in rows)
    filled = sum(int(r.get("decisions_with_fills") or 0) for r in rows)
    evidence = {
        "approved_buy_decisions": sum(int(r.get("approved_buy_decisions") or 0) for r in rows),
        "decisions_with_orders": sum(int(r.get("decisions_with_orders") or 0) for r in rows),
        "decisions_with_fills": filled,
        "missing_orders_after_10m": missing,
        "unfilled_orders_after_10m": unfilled,
        "rejected_or_cancelled_orders_after_10m": terminal,
        "grace_minutes": 10,
        "strategy_version_id": str(agent["strategy_version_id"]) if agent.get("strategy_version_id") else None,
        "genome_fingerprint": agent.get("genome_fingerprint"),
    }
    findings = []
    label = _agent_label(agent)
    if missing:
        findings.append(_finding(
            code="approved_buy_missing_order",
            severity=CRITICAL if filled == 0 else WARNING,
            category=CATEGORY_FLOW,
            scope=_agent_scope(agent),
            title=_text(f"{label}: {missing} godkända köp utan order",
                        f"{label}: {missing} approved buys without orders"),
            detail=_text(
                "Risk Guard godkände köp, men ingen PAPER-köporder registrerades inom tio minuter.",
                "Risk Guard approved entries, but no PAPER buy order was recorded within ten minutes.",
            ),
            action=_text(
                "Spåra decision_id från Risk Guard till execution_orders och kontrollera colony/realtime-execution.",
                "Trace decision_id from Risk Guard to execution_orders and inspect colony/realtime-execution.",
            ),
            evidence=evidence,
        ))
    if unfilled:
        findings.append(_finding(
            code="buy_order_without_fill",
            severity=CRITICAL if filled == 0 else WARNING,
            category=CATEGORY_FLOW,
            scope=_agent_scope(agent),
            title=_text(f"{label}: {unfilled} order utan fill",
                        f"{label}: {unfilled} orders without fills"),
            detail=_text(
                f"Order finns men ingen BUY-fill efter tio minuter. {terminal} orderförsök är enbart avvisade eller annullerade.",
                f"Orders exist but no BUY fill after ten minutes. {terminal} orders were only rejected or cancelled.",
            ),
            action=_text(
                "Granska execution_order_events och execution_fills. Ändra inte Risk Guard för att kringgå problemet.",
                "Review execution_order_events and execution_fills. Do not bypass Risk Guard.",
            ),
            evidence=evidence,
        ))
    primary = ("approved_buy_missing_order" if missing else
               "buy_order_without_fill" if unfilled else None)
    return findings, primary


def _risk_profile(
    rows: Iterable[dict[str, Any]],
) -> dict[str, Any]:
    evaluations = 0
    buy_requests = 0
    approved_entries = 0
    rejected: Counter[str] = Counter()
    last_at: datetime | None = None
    for row in rows:
        count = int(row.get("n") or 0)
        evaluations += count
        row_last = row.get("last_at")
        if isinstance(row_last, datetime) and (
            last_at is None or row_last > last_at
        ):
            last_at = row_last
        if str(row.get("requested_action") or "") != "buy":
            continue
        buy_requests += count
        if row.get("approved"):
            approved_entries += count
        else:
            rejected[str(row.get("reason") or "unknown")] += count
    return {
        "evaluations": evaluations,
        "buy_requests": buy_requests,
        "approved_entries": approved_entries,
        "rejected_entry_reasons": dict(rejected.most_common()),
        "last_evaluated_at": last_at,
    }


def _decision_profile(
    rows: Iterable[dict[str, Any]],
) -> dict[str, Any]:
    decisions = 0
    buy_signals = 0
    critic = 0
    htf = 0
    required = 0
    max_score: Decimal | None = None
    p90_values: list[Decimal] = []
    for row in rows:
        decisions += int(row.get("decisions") or 0)
        buy_signals += int(row.get("buy_signals") or 0)
        critic += int(row.get("critic_vetoes") or 0)
        htf += int(row.get("higher_timeframe_vetoes") or 0)
        required += int(row.get("required_component_vetoes") or 0)
        row_max = _d(row.get("max_score"))
        if row_max is not None and (max_score is None or row_max > max_score):
            max_score = row_max
        row_p90 = _d(row.get("p90_score"))
        if row_p90 is not None:
            p90_values.append(row_p90)
    return {
        "decisions": decisions,
        "buy_signals": buy_signals,
        "critic_vetoes": critic,
        "higher_timeframe_vetoes": htf,
        "required_component_vetoes": required,
        "vetoed_buys": critic + htf + required,
        "max_score": max_score,
        "p90_score": max(p90_values) if p90_values else None,
    }


def _outcome_profile(
    rows: list[dict[str, Any]],
    *,
    break_even_pct: Decimal,
) -> dict[str, Any]:
    n = len(rows)
    wins = sum(1 for row in rows if row.get("outcome") == "win")
    losses_rows = [row for row in rows if row.get("outcome") == "loss"]
    winner_rows = [row for row in rows if row.get("outcome") == "win"]
    net = sum((_d(row.get("net_trade_pnl_usd")) or Decimal("0") for row in rows), Decimal("0"))
    friction = sum(
        (
            (_d(row.get("exchange_fee_usd")) or Decimal("0"))
            + (_d(row.get("slippage_cost_usd")) or Decimal("0"))
            for row in rows
        ),
        Decimal("0"),
    )
    returns = [
        value
        for row in rows
        if (value := _d(row.get("net_return_pct"))) is not None
    ]
    excess = [
        value
        for row in rows
        if (value := _d(row.get("excess_return_pct"))) is not None
    ]
    economic_values = [
        value
        for row in rows
        if (value := _d(row.get("economic_pnl_after_entry_ai_cost_usd")))
        is not None
    ]
    winner_mae = [
        value
        for row in winner_rows
        if (value := _d(row.get("mae_pct"))) is not None
    ]
    no_opportunity = 0
    giveback = 0
    for row in losses_rows:
        mfe = _d(row.get("mfe_pct"))
        if mfe is None:
            continue
        if mfe < break_even_pct:
            no_opportunity += 1
        else:
            giveback += 1

    def _group_stats(group: list[dict[str, Any]]) -> dict[str, Any]:
        group_returns = [
            value
            for row in group
            if (value := _d(row.get("net_return_pct"))) is not None
        ]
        return {
            "n": len(group),
            "losses": sum(1 for row in group if row.get("outcome") == "loss"),
            "net_pnl_usd": sum(
                (_d(row.get("net_trade_pnl_usd")) or Decimal("0") for row in group),
                Decimal("0"),
            ),
            "mean_net_return_pct": (
                sum(group_returns, Decimal("0")) / len(group_returns)
                if group_returns
                else None
            ),
            "return_test": mean_test(group_returns),
        }

    by_exit: dict[str, dict[str, Any]] = {}
    exit_groups: dict[str, list[dict[str, Any]]] = defaultdict(list)
    for row in rows:
        exit_groups[str(row.get("exit_reason") or "unknown")].append(row)
    for reason, group in sorted(exit_groups.items()):
        by_exit[reason] = _group_stats(group)

    by_regime: dict[str, dict[str, Any]] = {}
    regime_groups: dict[str, list[dict[str, Any]]] = defaultdict(list)
    for row in rows:
        regime_groups[str(row.get("primary_regime") or "unknown")].append(row)
    for regime, group in sorted(regime_groups.items()):
        by_regime[regime] = _group_stats(group)

    return {
        "n": n,
        "wins": wins,
        "losses": len(losses_rows),
        "win_rate_pct": _pct(wins, n),
        "net_pnl_usd": net,
        "friction_usd": friction,
        "gross_pnl_before_friction_usd": net + friction,
        "mean_net_return_pct": (
            sum(returns, Decimal("0")) / len(returns) if returns else None
        ),
        "return_test": mean_test(returns),
        "mean_excess_return_pct": (
            sum(excess, Decimal("0")) / len(excess) if excess else None
        ),
        "excess_test": mean_test(excess),
        "excess_samples": len(excess),
        "economic_pnl_after_ai_cost_usd": (
            sum(economic_values, Decimal("0")) if economic_values else None
        ),
        "break_even_move_pct": break_even_pct,
        "losses_without_opportunity": no_opportunity,
        "losses_after_giveback": giveback,
        "mean_mae_winners_pct": (
            sum(winner_mae, Decimal("0")) / len(winner_mae) if winner_mae else None
        ),
        "by_exit_reason": by_exit,
        "by_regime": by_regime,
    }


def _sample_tier(n: int) -> str:
    """Tier for window accounting facts whose generality depends on n only."""

    if n >= 30:
        return TIER_SUPPORTED
    if n >= 10:
        return TIER_INDICATIVE
    return TIER_OBSERVATION


_FINDING_DOMAIN = {
    "agent_losing_money": "overall",
    "agent_profitable": "overall",
    "friction_destroys_edge": "entry",
    "high_friction_drag": "entry",
    "entries_without_opportunity": "entry",
    "profit_giveback": "exit",
    "stop_loss_dominates": "risk",
    "max_hold_exits_losing": "exit",
    "underperforms_holding": "signal",
    "regime_concentrated_losses": "regime",
    "ai_cost_exceeds_profit": "flow",
    "agent_capital_eroding": "risk",
}


def _assign_evidence_tiers(
    findings: list[dict[str, Any]],
    profile: dict[str, Any],
) -> None:
    """Attach a statistical tier and problem domain to profitability findings.

    Observation: a pattern in the window. Indicative: survives a weak test.
    Statistically supported: n >= 30 and the statistic clears its bound.
    """

    n = int(profile.get("n") or 0)
    losses = int(profile.get("losses") or 0)
    for finding in findings:
        code = finding["code"]
        finding["problem_domain"] = _FINDING_DOMAIN.get(code)
        stats: dict[str, Any] | None = None
        if code in {"agent_losing_money", "agent_profitable"}:
            stats = profile.get("return_test")
        elif code in {"friction_destroys_edge", "high_friction_drag", "ai_cost_exceeds_profit"}:
            stats = {"n": n, "tier": _sample_tier(n), "rule": "window accounting; tier by sample size"}
        elif code == "entries_without_opportunity":
            stats = proportion_test(int(profile.get("losses_without_opportunity") or 0), losses, null_p=0.5)
        elif code == "profit_giveback":
            stats = proportion_test(int(profile.get("losses_after_giveback") or 0), losses, null_p=0.3)
        elif code == "stop_loss_dominates":
            stop = (profile.get("by_exit_reason") or {}).get("stop_loss_exit") or {}
            stats = proportion_test(int(stop.get("losses") or 0), losses, null_p=0.5)
        elif code == "max_hold_exits_losing":
            stats = ((profile.get("by_exit_reason") or {}).get("maximum_holding_time_exit") or {}).get("return_test")
        elif code == "underperforms_holding":
            stats = profile.get("excess_test")
        elif code == "regime_concentrated_losses":
            regime = (finding.get("evidence") or {}).get("regime")
            stats = ((profile.get("by_regime") or {}).get(str(regime)) or {}).get("return_test")
        if stats:
            finding["evidence_tier"] = stats.get("tier") or TIER_OBSERVATION
            finding["evidence"] = {**(finding.get("evidence") or {}), "statistics": to_json_compatible(stats)}
        elif code in _FINDING_DOMAIN:
            finding["evidence_tier"] = TIER_OBSERVATION


_REACHABILITY_SEVERITY = {
    "technically_broken": CRITICAL,
    "component_blocked": CRITICAL,
    "mathematically_unreachable": CRITICAL,
    "reachable_but_currently_below_threshold": WARNING,
    "legitimately_hold": INFO,
    "ready": INFO,
}


def _no_trade_findings(
    agent: dict[str, Any],
    risk: dict[str, Any],
    decisions: dict[str, Any],
    *,
    decision_hours: int,
    colony_fresh: bool,
) -> tuple[list[dict[str, Any]], str | None]:
    """Return findings and the agent's primary no-trade code."""

    label = _agent_label(agent)
    scope = _agent_scope(agent)
    findings: list[dict[str, Any]] = []

    if agent.get("execution_halted"):
        reason = str(agent.get("execution_halt_reason") or "unknown")
        findings.append(
            _finding(
                code="agent_execution_halted",
                severity=CRITICAL,
                category=CATEGORY_NO_TRADES,
                scope=scope,
                title=_text(
                    f"{label} är haltad",
                    f"{label} is halted",
                ),
                detail=_text(
                    f"execution_halted är satt med orsak {reason}. "
                    "Agenten får inte öppna nya positioner.",
                    f"execution_halted is set with reason {reason}. The "
                    "agent may not open new positions.",
                ),
                action=_text(
                    "Utred orsaken och häv haltet manuellt först när den "
                    "är åtgärdad.",
                    "Investigate the reason and clear the halt manually "
                    "only once it is fixed.",
                ),
                evidence={"execution_halt_reason": reason},
            )
        )
        return findings, "agent_execution_halted"

    lifecycle_state = str(agent.get("lifecycle_state") or "").upper()
    if lifecycle_state in {"RETIRED", "DEAD"}:
        return findings, None

    if risk["evaluations"] == 0:
        if int(decisions.get("decisions") or 0) > 0:
            count = int(decisions["decisions"])
            findings.append(
                _finding(
                    code="risk_evaluations_missing_for_decisions",
                    severity=CRITICAL,
                    category=CATEGORY_FLOW,
                    scope=scope,
                    title=_text(
                        f"{label}: beslut finns men Risk Guard-logg saknas",
                        f"{label}: decisions exist but Risk Guard records are missing",
                    ),
                    detail=_text(
                        f"{count} beslut finns under {decision_hours} h men inga "
                        "Risk Guard-utvärderingar. Agenten har utvärderats; "
                        "den efterföljande riskregistreringen måste undersökas.",
                        f"{count} decisions exist within {decision_hours} h, but "
                        "there are no Risk Guard evaluations. The agent is "
                        "evaluated; investigate risk-evaluation persistence.",
                    ),
                    action=_text(
                        "Granska colony-loggar och risk_evaluations för decision_id. "
                        "Ändra inte Risk Guard eller handelsläge.",
                        "Inspect colony logs and risk_evaluations by decision_id. "
                        "Do not change Risk Guard or execution mode.",
                    ),
                    evidence={"decisions": count, "risk_evaluations": 0},
                )
            )
            return findings, "risk_evaluations_missing_for_decisions"
        if not colony_fresh:
            # The system-level freshness finding already explains this.
            return findings, "colony_not_deciding"
        findings.append(
            _finding(
                code="agent_not_evaluated",
                severity=CRITICAL,
                category=CATEGORY_NO_TRADES,
                scope=scope,
                title=_text(
                    f"{label} har inte utvärderats på {decision_hours} h",
                    f"{label} has not been evaluated in {decision_hours} h",
                ),
                detail=_text(
                    "Kolonin fattar beslut men inte för denna agent. "
                    "Agenten kan ha fallit ur listan över aktiva "
                    "PAPER-agenter eller fastnat i en misslyckad cykel.",
                    "The colony is deciding, but not for this agent. The "
                    "agent may have dropped out of the active PAPER agent "
                    "list or be stuck in a failed cycle.",
                ),
                action=_text(
                    "Kontrollera agent_cycles för agenten och "
                    "tradingcenter-colony.service-loggen.",
                    "Check agent_cycles for the agent and the "
                    "tradingcenter-colony.service log.",
                ),
                evidence={"status": agent.get("status")},
            )
        )
        return findings, "agent_not_evaluated"

    buy_requests = risk["buy_requests"]
    approved = risk["approved_entries"]
    rejected = risk["rejected_entry_reasons"]
    if buy_requests > 0 and rejected:
        top_reason, top_count = next(iter(rejected.items()))
        guidance = _reason_guidance(top_reason)
        rejected_total = sum(rejected.values())
        block = entry_block_code(buy_requests, approved, rejected_total)
        if block == "entries_blocked_by_risk_guard":
            severity = CRITICAL if top_reason == "max_drawdown_guard" else WARNING
            code = "entries_blocked_by_risk_guard"
            title = _text(
                f"{label}: alla {buy_requests} köp avslogs av Risk Guard",
                f"{label}: all {buy_requests} entries were rejected by "
                "Risk Guard",
            )
        elif block == "entries_partially_blocked":
            severity = INFO
            code = "entries_partially_blocked"
            title = _text(
                f"{label}: {rejected_total} av {buy_requests} köp avslogs",
                f"{label}: {rejected_total} of {buy_requests} entries "
                "were rejected",
            )
        else:
            severity = ""
            code = ""
            title = _text("", "")
        min_confidence = _d(agent.get("min_confidence"))
        entry_threshold = _d(agent.get("entry_threshold"))
        mismatch = _text("", "")
        if (
            top_reason == "confidence_below_threshold"
            and min_confidence is not None
            and entry_threshold is not None
            and min_confidence > entry_threshold
        ):
            mismatch = _text(
                f" Genomet har min_confidence {_fmt(min_confidence, 3)} "
                f"över entry_threshold {_fmt(entry_threshold, 3)}, så "
                "varje köpsignal med score mellan dem avslås.",
                f" The genome has min_confidence "
                f"{_fmt(min_confidence, 3)} above entry_threshold "
                f"{_fmt(entry_threshold, 3)}, so every buy signal scoring "
                "between them is rejected.",
            )
        if code:
            findings.append(
                _finding(
                    code=code,
                    severity=severity,
                    category=CATEGORY_NO_TRADES,
                    scope=scope,
                    title=title,
                    detail=_text(
                        f"Vanligaste orsak: {top_reason} ({top_count} "
                        f"gånger). {guidance['why']['sv']}"
                        f"{mismatch['sv']}",
                        f"Most common reason: {top_reason} ({top_count} "
                        f"times). {guidance['why']['en']}"
                        f"{mismatch['en']}",
                    ),
                    action=guidance["action"],
                    evidence={
                        "buy_requests": buy_requests,
                        "approved_entries": approved,
                        "rejected_entry_reasons": rejected,
                        "genome_min_confidence": agent.get("min_confidence"),
                        "genome_entry_threshold": agent.get("entry_threshold"),
                    },
                )
            )
            if approved == 0:
                return findings, code

    if buy_requests > 0 or approved > 0:
        return findings, None

    # No buy request at all: explain through reachability and decisions.
    reachability = agent.get("reachability") or {}
    classification = reachability.get("classification")
    threshold = _d(agent.get("entry_threshold"))
    max_score = decisions.get("max_score")
    vetoed = int(decisions.get("vetoed_buys") or 0)
    evidence = {
        "decisions": decisions.get("decisions"),
        "max_score": max_score,
        "p90_score": decisions.get("p90_score"),
        "entry_threshold": threshold,
        "critic_vetoes": decisions.get("critic_vetoes"),
        "higher_timeframe_vetoes": decisions.get("higher_timeframe_vetoes"),
        "required_component_vetoes": decisions.get("required_component_vetoes"),
        "reachability_classification": classification,
        "blocking_gate_by_symbol": reachability.get("blocking_gate_by_symbol"),
        "max_reachable_buy_score": reachability.get("max_reachable_buy_score"),
    }

    if classification in {
        "technically_broken",
        "component_blocked",
        "mathematically_unreachable",
    }:
        gates = reachability.get("blocking_gate_by_symbol") or {}
        gate_text = ", ".join(
            f"{symbol}: {gate}" for symbol, gate in sorted(gates.items())
        ) or classification
        if classification == "mathematically_unreachable":
            detail = _text(
                f"Med de komponenter som är tillgängliga kan score som "
                f"mest bli {_fmt(reachability.get('max_reachable_buy_score'), 3)}, "
                f"men tröskeln är {_fmt(threshold, 3)}. Agenten kan "
                "aldrig köpa i nuvarande runtime.",
                "With the available components the score can reach at "
                f"most {_fmt(reachability.get('max_reachable_buy_score'), 3)}, "
                f"but the threshold is {_fmt(threshold, 3)}. The agent "
                "can never buy in the current runtime.",
            )
            action = _text(
                "Slå på de saknade komponenterna eller testa "
                "active-contributors-v2-normalisering som versionerat "
                "barn via det autonoma parameterspåret.",
                "Enable the missing components or test "
                "active-contributors-v2 normalization as a versioned "
                "child through the autonomous parameter track.",
            )
        else:
            detail = _text(
                f"Reachability-auditen klassar agenten som "
                f"{classification} ({gate_text}). Köp är omöjliga tills "
                "komponenten finns.",
                "The reachability audit classifies the agent as "
                f"{classification} ({gate_text}). Entries are impossible "
                "until the component is available.",
            )
            action = _text(
                "Åtgärda komponenten i flödet. Se komponentfyndet ovan "
                "för orsaken.",
                "Fix the component in the flow. See the component finding "
                "above for the cause.",
            )
        findings.append(
            _finding(
                code="agent_structurally_cannot_buy",
                severity=CRITICAL,
                category=CATEGORY_NO_TRADES,
                scope=scope,
                title=_text(
                    f"{label} kan inte köpa ({classification})",
                    f"{label} cannot buy ({classification})",
                ),
                detail=detail,
                action=action,
                evidence=evidence,
                requires_validation=(
                    classification == "mathematically_unreachable"
                ),
            )
        )
        return findings, "agent_structurally_cannot_buy"

    if vetoed > 0:
        findings.append(
            _finding(
                code="buy_signals_vetoed",
                severity=INFO,
                category=CATEGORY_NO_TRADES,
                scope=scope,
                title=_text(
                    f"{label}: {vetoed} köpsignaler stoppades av filter",
                    f"{label}: {vetoed} buy signals were stopped by "
                    "filters",
                ),
                detail=_text(
                    f"Score passerade tröskeln men stoppades: critic "
                    f"{decisions.get('critic_vetoes')}, högre tidsram "
                    f"{decisions.get('higher_timeframe_vetoes')}, krävd "
                    f"komponent {decisions.get('required_component_vetoes')}.",
                    "The score crossed the threshold but was stopped: "
                    f"critic {decisions.get('critic_vetoes')}, higher "
                    f"timeframe {decisions.get('higher_timeframe_vetoes')}, "
                    "required component "
                    f"{decisions.get('required_component_vetoes')}.",
                ),
                action=_text(
                    "Filtren är avsiktliga. Om det högre tidsramsfiltret "
                    "dominerar under en lång uppgång, granska om "
                    "allowed_biases är för strikt via ett forskningstest.",
                    "The filters are intentional. If the higher timeframe "
                    "filter dominates during a long uptrend, check "
                    "whether allowed_biases is too strict through a "
                    "research test.",
                ),
                evidence=evidence,
                hypothesis_family="regime_filter",
                requires_validation=True,
            )
        )
        return findings, "buy_signals_vetoed"

    if threshold is not None and max_score is not None and max_score < threshold:
        gap = threshold - max_score
        findings.append(
            _finding(
                code="score_never_reaches_threshold",
                severity=WARNING,
                category=CATEGORY_NO_TRADES,
                scope=scope,
                title=_text(
                    f"{label}: score nådde aldrig tröskeln på "
                    f"{decision_hours} h",
                    f"{label}: score never reached the threshold in "
                    f"{decision_hours} h",
                ),
                detail=_text(
                    f"Högsta score var {_fmt(max_score, 3)} mot tröskeln "
                    f"{_fmt(threshold, 3)} (gap {_fmt(gap, 3)}). 90:e "
                    f"percentilen var {_fmt(decisions.get('p90_score'), 3)}. "
                    "Agenten väntar på starkare signal.",
                    f"The highest score was {_fmt(max_score, 3)} against "
                    f"the threshold {_fmt(threshold, 3)} (gap "
                    f"{_fmt(gap, 3)}). The 90th percentile was "
                    f"{_fmt(decisions.get('p90_score'), 3)}. The agent is "
                    "waiting for a stronger signal.",
                ),
                action=_text(
                    "Att vänta kan vara rätt. Om det håller i sig över "
                    "flera regimer, testa en lägre entry_threshold som "
                    "barnkandidat i parameterspåret. Sänk den aldrig "
                    "direkt i PAPER.",
                    "Waiting may be correct. If it persists across "
                    "regimes, test a lower entry_threshold as a child "
                    "candidate in the parameter track. Never lower it "
                    "directly in PAPER.",
                ),
                evidence=evidence,
                hypothesis_family="entry_threshold_sensitivity",
                requires_validation=True,
            )
        )
        return findings, "score_never_reaches_threshold"

    return findings, None


def _profitability_findings(
    agent: dict[str, Any],
    profile: dict[str, Any],
    *,
    outcome_days: int,
) -> tuple[list[dict[str, Any]], str | None]:
    n = int(profile["n"])
    if n < MIN_OUTCOMES_FOR_RULES:
        return [], None

    label = _agent_label(agent)
    scope = _agent_scope(agent)
    strength = evidence_strength(n)
    findings: list[dict[str, Any]] = []
    primary: str | None = None
    net = profile["net_pnl_usd"]
    gross = profile["gross_pnl_before_friction_usd"]
    friction = profile["friction_usd"]
    losses = int(profile["losses"])
    break_even = profile["break_even_move_pct"]
    base_evidence = {
        "outcomes": n,
        "wins": profile["wins"],
        "losses": losses,
        "win_rate_pct": profile["win_rate_pct"],
        "net_pnl_usd": net,
        "friction_usd": friction,
        "gross_pnl_before_friction_usd": gross,
        "mean_net_return_pct": profile["mean_net_return_pct"],
        "break_even_move_pct": break_even,
    }

    if net < 0:
        findings.append(
            _finding(
                code="agent_losing_money",
                severity=_capped(WARNING, n),
                category=CATEGORY_PROFITABILITY,
                scope=scope,
                title=_text(
                    f"{label} förlorar pengar ({_fmt(net)} USD på "
                    f"{outcome_days} d)",
                    f"{label} is losing money ({_fmt(net)} USD over "
                    f"{outcome_days} d)",
                ),
                detail=_text(
                    f"{n} stängda affärer, vinstandel "
                    f"{profile['win_rate_pct']} %, snittavkastning "
                    f"{_fmt(profile['mean_net_return_pct'], 3)} % per affär. "
                    "Fynden nedan visar var förlusten uppstår.",
                    f"{n} closed trades, win rate "
                    f"{profile['win_rate_pct']} %, mean return "
                    f"{_fmt(profile['mean_net_return_pct'], 3)} % per "
                    "trade. The findings below show where the loss comes "
                    "from.",
                ),
                action=_text(
                    "Åtgärda den största orsaken först. Ändra en regel åt "
                    "gången och validera den.",
                    "Fix the largest cause first. Change one rule at a "
                    "time and validate it.",
                ),
                evidence=base_evidence,
                strength=strength,
            )
        )
    elif n >= MIN_OUTCOMES_FOR_WARNING:
        findings.append(
            _finding(
                code="agent_profitable",
                severity=INFO,
                category=CATEGORY_PROFITABILITY,
                scope=scope,
                title=_text(
                    f"{label} är lönsam ({_fmt(net)} USD på "
                    f"{outcome_days} d)",
                    f"{label} is profitable ({_fmt(net)} USD over "
                    f"{outcome_days} d)",
                ),
                detail=_text(
                    f"{n} stängda affärer, vinstandel "
                    f"{profile['win_rate_pct']} %. Lönsamhet i ett fönster "
                    "är inte bevis på edge.",
                    f"{n} closed trades, win rate "
                    f"{profile['win_rate_pct']} %. Profit in one window is "
                    "not proof of edge.",
                ),
                action=_text(
                    "Låt agenten samla mer evidens. Den är en kandidat "
                    "som förälder för parameterspåret.",
                    "Let the agent collect more evidence. It is a "
                    "candidate parent for the parameter track.",
                ),
                evidence=base_evidence,
                strength=strength,
            )
        )

    if gross > 0 and net <= 0:
        primary = "friction_destroys_edge"
        findings.append(
            _finding(
                code="friction_destroys_edge",
                severity=_capped(CRITICAL, n),
                category=CATEGORY_PROFITABILITY,
                scope=scope,
                title=_text(
                    f"{label}: avgifter äter upp en positiv edge",
                    f"{label}: costs eat a positive edge",
                ),
                detail=_text(
                    f"Före avgifter och slippage {_fmt(gross)} USD, efter "
                    f"{_fmt(net)} USD. Avgifter och slippage var "
                    f"{_fmt(friction)} USD. Varje affär måste röra sig "
                    f"minst {_fmt(break_even, 2)} % för att gå jämnt ut.",
                    f"Before fees and slippage {_fmt(gross)} USD, after "
                    f"{_fmt(net)} USD. Fees and slippage were "
                    f"{_fmt(friction)} USD. Every trade must move at least "
                    f"{_fmt(break_even, 2)} % to break even.",
                ),
                action=_text(
                    "Testa economic-entry-gate-v1 (kräver uppsida över "
                    "friktion plus marginal) eller färre affärer med "
                    "större förväntad rörelse, till exempel högre "
                    "tidsramsvikter. Gaten finns men är inte inkopplad i "
                    "runtime.",
                    "Test economic-entry-gate-v1 (requires upside above "
                    "friction plus margin) or fewer trades with larger "
                    "expected moves, for example higher timeframe weights. "
                    "The gate exists but is not wired into runtime.",
                ),
                evidence=base_evidence,
                strength=strength,
                hypothesis_family="cost_aware_breakeven",
                requires_validation=True,
            )
        )
    elif net < 0 and friction > 0 and friction * 2 >= -net:
        findings.append(
            _finding(
                code="high_friction_drag",
                severity=_capped(WARNING, n),
                category=CATEGORY_PROFITABILITY,
                scope=scope,
                title=_text(
                    f"{label}: avgifter står för minst halva förlusten",
                    f"{label}: costs make up at least half the loss",
                ),
                detail=_text(
                    f"Avgifter och slippage {_fmt(friction)} USD av en "
                    f"nettoförlust på {_fmt(-net)} USD. Break-even-"
                    f"rörelsen är {_fmt(break_even, 2)} %.",
                    f"Fees and slippage {_fmt(friction)} USD of a net loss "
                    f"of {_fmt(-net)} USD. The break-even move is "
                    f"{_fmt(break_even, 2)} %.",
                ),
                action=_text(
                    "Minska antalet affärer med liten förväntad rörelse. "
                    "Testa economic-entry-gate-v1 i replay.",
                    "Reduce trades with small expected moves. Test "
                    "economic-entry-gate-v1 in replay.",
                ),
                evidence=base_evidence,
                strength=strength,
                hypothesis_family="cost_aware_breakeven",
                requires_validation=True,
            )
        )

    if losses >= MIN_OUTCOMES_FOR_RULES:
        no_opportunity = int(profile["losses_without_opportunity"])
        giveback = int(profile["losses_after_giveback"])
        if no_opportunity * 2 >= losses:
            primary = primary or "entries_without_opportunity"
            findings.append(
                _finding(
                    code="entries_without_opportunity",
                    severity=_capped(WARNING, n),
                    category=CATEGORY_PROFITABILITY,
                    scope=scope,
                    title=_text(
                        f"{label}: köpen får sällan medvind",
                        f"{label}: entries rarely get follow-through",
                    ),
                    detail=_text(
                        f"{no_opportunity} av {losses} förluster nådde "
                        f"aldrig break-even ({_fmt(break_even, 2)} % "
                        "MFE). Problemet ligger i entry, inte exit.",
                        f"{no_opportunity} of {losses} losses never "
                        f"reached break-even ({_fmt(break_even, 2)} % "
                        "MFE). The problem is the entry, not the exit.",
                    ),
                    action=_text(
                        "Kör entry failure analyzer för linjen och testa "
                        "det vanligaste felet som ett enskilt "
                        "entryfilter (till exempel resistance room, "
                        "run-up eller multi-timeframe-bekräftelse).",
                        "Run the entry failure analyzer for the lineage "
                        "and test the most common failure as a single "
                        "entry filter (for example resistance room, "
                        "run-up or multi-timeframe confirmation).",
                    ),
                    evidence={
                        **base_evidence,
                        "losses_without_opportunity": no_opportunity,
                    },
                    strength=strength,
                    hypothesis_family="entry_quality_filter",
                    requires_validation=True,
                )
            )
        if giveback * 10 >= losses * 3:
            primary = primary or "profit_giveback"
            findings.append(
                _finding(
                    code="profit_giveback",
                    severity=_capped(WARNING, n),
                    category=CATEGORY_PROFITABILITY,
                    scope=scope,
                    title=_text(
                        f"{label}: vinster blir förluster",
                        f"{label}: winners turn into losers",
                    ),
                    detail=_text(
                        f"{giveback} av {losses} förluster var över "
                        f"break-even ({_fmt(break_even, 2)} %) innan de "
                        "stängdes med förlust. Exiten släpper tillbaka "
                        "vinsten.",
                        f"{giveback} of {losses} losses were above "
                        f"break-even ({_fmt(break_even, 2)} %) before "
                        "closing at a loss. The exit gives the profit "
                        "back.",
                    ),
                    action=_text(
                        "Testa profit lock eller trailing stop med andra "
                        "parametrar än den frysta +1,0 %/0,5 %-hypotesen, "
                        "som redan är testad utan nytta.",
                        "Test a profit lock or trailing stop with "
                        "parameters other than the frozen +1.0 %/0.5 % "
                        "hypothesis, which was already tested without "
                        "benefit.",
                    ),
                    evidence={
                        **base_evidence,
                        "losses_after_giveback": giveback,
                    },
                    strength=strength,
                    hypothesis_family="profit_lock",
                    requires_validation=True,
                )
            )

        stop_losses = int(
            (profile["by_exit_reason"].get("stop_loss_exit") or {}).get(
                "losses"
            )
            or 0
        )
        if stop_losses * 10 >= losses * 6:
            findings.append(
                _finding(
                    code="stop_loss_dominates",
                    severity=INFO,
                    category=CATEGORY_PROFITABILITY,
                    scope=scope,
                    title=_text(
                        f"{label}: de flesta förluster är stop loss",
                        f"{label}: most losses are stop losses",
                    ),
                    detail=_text(
                        f"{stop_losses} av {losses} förluster stängdes av "
                        f"stop loss (genomets stop_loss_pct "
                        f"{_fmt(agent.get('stop_loss_pct'), 4)}).",
                        f"{stop_losses} of {losses} losses closed by stop "
                        "loss (genome stop_loss_pct "
                        f"{_fmt(agent.get('stop_loss_pct'), 4)}).",
                    ),
                    action=_text(
                        "Jämför stoppavståndet med typisk MAE och ATR. "
                        "Testa stop_loss_pct som en enskild "
                        "parameterändring.",
                        "Compare the stop distance with typical MAE and "
                        "ATR. Test stop_loss_pct as a single parameter "
                        "change.",
                    ),
                    evidence={
                        **base_evidence,
                        "stop_loss_losses": stop_losses,
                    },
                    strength=strength,
                    hypothesis_family="stop_loss_sensitivity",
                    requires_validation=True,
                )
            )

    max_hold = profile["by_exit_reason"].get("maximum_holding_time_exit") or {}
    max_hold_return = _d(max_hold.get("mean_net_return_pct"))
    if int(max_hold.get("n") or 0) >= 3 and max_hold_return is not None and max_hold_return < 0:
        findings.append(
            _finding(
                code="max_hold_exits_losing",
                severity=INFO,
                category=CATEGORY_PROFITABILITY,
                scope=scope,
                title=_text(
                    f"{label}: tidsstopp stänger med förlust",
                    f"{label}: time stops close at a loss",
                ),
                detail=_text(
                    f"{max_hold.get('n')} affärer stängdes av max hold "
                    f"med snitt {_fmt(max_hold_return, 3)} %. Positionen "
                    "rör sig inte i förväntad riktning inom hålltiden.",
                    f"{max_hold.get('n')} trades closed by max hold with "
                    f"mean {_fmt(max_hold_return, 3)} %. The position does "
                    "not move as expected within the holding time.",
                ),
                action=_text(
                    "Testa tidigare signalexit eller kortare hålltid som "
                    "forskningshypotes.",
                    "Test an earlier signal exit or shorter holding time "
                    "as a research hypothesis.",
                ),
                evidence={**base_evidence, "max_hold": max_hold},
                strength=strength,
                hypothesis_family="earlier_signal_exit",
                requires_validation=True,
            )
        )

    excess = profile["mean_excess_return_pct"]
    if (
        excess is not None
        and excess < 0
        and int(profile["excess_samples"]) >= MIN_OUTCOMES_FOR_WARNING
    ):
        findings.append(
            _finding(
                code="underperforms_holding",
                severity=INFO,
                category=CATEGORY_PROFITABILITY,
                scope=scope,
                title=_text(
                    f"{label}: sämre än att bara hålla marknaden",
                    f"{label}: worse than simply holding the market",
                ),
                detail=_text(
                    f"Snittlig överavkastning mot marknaden under samma "
                    f"hålltid är {_fmt(excess, 3)} % per affär.",
                    "Mean excess return against the market over the same "
                    f"holding time is {_fmt(excess, 3)} % per trade.",
                ),
                action=_text(
                    "Timing tillför inget värde i nuvarande form. "
                    "Prioritera regimfilter och entrykvalitet.",
                    "Timing adds no value in its current form. Prioritise "
                    "regime filters and entry quality.",
                ),
                evidence={
                    **base_evidence,
                    "mean_excess_return_pct": excess,
                    "excess_samples": profile["excess_samples"],
                },
                strength=strength,
                hypothesis_family="regime_filter",
                requires_validation=True,
            )
        )

    regimes = profile["by_regime"]
    worst_regime: tuple[str, dict[str, Any]] | None = None
    for regime, stats in regimes.items():
        if regime == "unknown" or int(stats["n"]) < MIN_OUTCOMES_FOR_RULES:
            continue
        mean = _d(stats.get("mean_net_return_pct"))
        if mean is None or mean >= 0:
            continue
        if worst_regime is None or stats["net_pnl_usd"] < worst_regime[1]["net_pnl_usd"]:
            worst_regime = (regime, stats)
    if worst_regime is not None and net < 0:
        regime, stats = worst_regime
        others_net = net - stats["net_pnl_usd"]
        others_n = n - int(stats["n"])
        # A regime can only be "concentrated" against other observed regimes.
        if others_n >= MIN_OUTCOMES_FOR_RULES and (
            others_net >= 0 or stats["net_pnl_usd"] * 10 <= net * 6
        ):
            findings.append(
                _finding(
                    code="regime_concentrated_losses",
                    severity=_capped(WARNING, int(stats["n"])),
                    category=CATEGORY_PROFITABILITY,
                    scope=scope,
                    title=_text(
                        f"{label}: förlusterna samlas i regimen {regime}",
                        f"{label}: losses concentrate in the {regime} "
                        "regime",
                    ),
                    detail=_text(
                        f"{stats['n']} affärer i {regime} gav "
                        f"{_fmt(stats['net_pnl_usd'])} USD, övriga "
                        f"regimer {_fmt(others_net)} USD.",
                        f"{stats['n']} trades in {regime} returned "
                        f"{_fmt(stats['net_pnl_usd'])} USD, other regimes "
                        f"{_fmt(others_net)} USD.",
                    ),
                    action=_text(
                        f"Testa ett regimfilter som blockerar köp i "
                        f"{regime} för denna linje.",
                        f"Test a regime filter that blocks entries in "
                        f"{regime} for this lineage.",
                    ),
                    evidence={
                        **base_evidence,
                        "regime": regime,
                        "regime_stats": stats,
                        "other_regimes_net_pnl_usd": others_net,
                    },
                    strength=evidence_strength(int(stats["n"])),
                    hypothesis_family="regime_filter",
                    requires_validation=True,
                )
            )

    # AI costs are reported in platform accounting, never treated as a\n    # strategy profitability failure or a reason for strategy changes.\n\n    # The umbrella finding is only the primary issue when no specific cause
    # was identified.
    if primary is None and net < 0:
        primary = "agent_losing_money"
    return findings, primary


# An agent's capital is "eroding" while it is in PROBATION or its net equity
# is 10 % or more below its birth capital. Detection (_capital_findings) and
# the Strategy Advisor issue probe (agent_advisor_issues.probe) both use
# capital_erosion_state, so an issue can only be verified as resolved by the
# same condition that raised it.
CAPITAL_EROSION_THRESHOLD_PCT = Decimal("-10")


def capital_erosion_state(agent: dict[str, Any]) -> dict[str, Any] | None:
    """``None`` when capital or birth capital is unreadable; otherwise
    ``{"eroding": bool, "change_pct", "lifecycle_state"}``."""
    birth = _d(agent.get("birth_capital_usd"))
    equity = _d(agent.get("net_equity_usd"))
    if birth is None or equity is None or birth <= 0:
        return None
    lifecycle_state = str(agent.get("lifecycle_state") or "").upper()
    change_pct = (equity - birth) / birth * 100
    return {
        "eroding": lifecycle_state == "PROBATION" or change_pct <= CAPITAL_EROSION_THRESHOLD_PCT,
        "change_pct": change_pct,
        "lifecycle_state": lifecycle_state or None,
    }


def _capital_findings(agent: dict[str, Any]) -> list[dict[str, Any]]:
    state = capital_erosion_state(agent)
    if state is None or not state["eroding"]:
        return []
    birth = _d(agent.get("birth_capital_usd"))
    equity = _d(agent.get("net_equity_usd"))
    peak = _d(agent.get("peak_net_equity_usd"))
    lifecycle_state = state["lifecycle_state"] or ""
    change_pct = state["change_pct"]
    drawdown_pct = (
        (peak - equity) / peak * 100
        if peak is not None and peak > 0
        else None
    )
    label = _agent_label(agent)
    return [
        _finding(
            code="agent_capital_eroding",
            severity=WARNING,
            category=CATEGORY_PROFITABILITY,
            scope=_agent_scope(agent),
            title=_text(
                f"{label}: kapitalet har minskat {_fmt(-change_pct, 1)} %",
                f"{label}: capital is down {_fmt(-change_pct, 1)} %",
            ),
            detail=_text(
                f"Nettokapital {_fmt(equity)} USD mot startkapital "
                f"{_fmt(birth)} USD, drawdown från topp "
                f"{_fmt(drawdown_pct, 1)} %. Lifecycle-status "
                f"{lifecycle_state or 'legacy'}.",
                f"Net equity {_fmt(equity)} USD against birth capital "
                f"{_fmt(birth)} USD, drawdown from peak "
                f"{_fmt(drawdown_pct, 1)} %. Lifecycle state "
                f"{lifecycle_state or 'legacy'}.",
            ),
            action=_text(
                "Lifecycle avgör om agenten dör eller återhämtar sig. "
                "Använd dess förlustfynd som underlag för nästa barn.",
                "Lifecycle decides whether the agent dies or recovers. "
                "Use its loss findings as input for the next child.",
            ),
            evidence={
                "birth_capital_usd": birth,
                "net_equity_usd": equity,
                "peak_net_equity_usd": peak,
                "change_pct": change_pct,
                "drawdown_from_peak_pct": drawdown_pct,
                "lifecycle_state": lifecycle_state or None,
            },
        )
    ]


# ---------------------------------------------------------------------------
# Learning and research rules
# ---------------------------------------------------------------------------


def _learning_findings(
    *,
    agents: list[dict[str, Any]],
    outcomes: list[dict[str, Any]],
    analyses: list[dict[str, Any]] | None,
    settings: dict[str, Any],
) -> list[dict[str, Any]]:
    findings = []
    # Window diagnostics, not the complete sample used by the evolution gate.
    # Attribute each outcome to the active Strategy Version of that agent.
    counts: dict[tuple[str, str], Counter[str]] = defaultdict(Counter)
    for agent in agents:
        aid = str(agent.get("id"))
        for row in outcomes:
            if str(row.get("agent_id")) != aid:
                continue
            if not _matches_current_strategy(
                agent, row, genome_key="entry_genome_fingerprint",
                version_key="entry_strategy_version_id",
            ):
                continue
            key = (aid, str(row.get("symbol") or ""))
            counts[key]["total"] += 1
            counts[key][str(row.get("outcome") or "")] += 1

    analysed = {
        (str(row.get("lineage") or ""), str(row.get("symbol") or ""))
        for row in analyses or []
    }
    min_total = int(EVIDENCE_FLOORS["min_sample_size"])
    min_wins = int(EVIDENCE_FLOORS["min_winner_samples"])
    min_losses = int(EVIDENCE_FLOORS["min_loser_samples"])
    for agent in agents:
        lineage = str(agent.get("lineage") or "")
        aid = str(agent.get("id"))
        if not lineage:
            continue
        lineage_symbols = sorted({
            symbol for agent_id, symbol in counts
            if agent_id == aid
        })
        if not lineage_symbols:
            findings.append(
                _finding(
                    code="no_learning_evidence",
                    severity=INFO,
                    category=CATEGORY_LEARNING,
                    scope=_agent_scope(agent),
                    title=_text(
                        f"{lineage}: inga stängda affärer att lära av",
                        f"{lineage}: no closed trades to learn from",
                    ),
                    detail=_text(
                        "Linjen har inga trade_learning_outcomes i "
                        "fönstret. Den kan inte förbättras automatiskt "
                        "förrän den handlar.",
                        "The lineage has no trade_learning_outcomes in "
                        "the window. It cannot improve automatically until "
                        "it trades.",
                    ),
                    action=_text(
                        "Se fynden om varför linjens agenter inte handlar.",
                        "See the findings on why the lineage's agents do "
                        "not trade.",
                    ),
                )
            )
            continue
        for symbol in lineage_symbols:
            counter = counts[(aid, symbol)]
            total = counter["total"]
            wins = counter["win"]
            losses = counter["loss"]
            missing_total = max(0, min_total - total)
            missing_wins = max(0, min_wins - wins)
            missing_losses = max(0, min_losses - losses)
            evidence = {
                "outcomes": total,
                "wins": wins,
                "losses": losses,
                "population": "current_strategy_closed_outcomes_in_window",
                "floors": {
                    "min_sample_size": min_total,
                    "min_winner_samples": min_wins,
                    "min_loser_samples": min_losses,
                },
            }
            if missing_total or missing_wins or missing_losses:
                findings.append(
                    _finding(
                        code="learning_evidence_below_floor",
                        severity=INFO,
                        category=CATEGORY_LEARNING,
                        scope=_agent_scope(agent, symbol),
                        title=_text(
                            f"{lineage} {symbol}: {total} av {min_total} "
                            "utfall för autonom forskning",
                            f"{lineage} {symbol}: {total} of {min_total} "
                            "outcomes for autonomous research",
                        ),
                        detail=_text(
                            f"Det behövs {missing_total} fler utfall, "
                            f"{missing_wins} fler vinster och "
                            f"{missing_losses} fler förluster innan "
                            "denna fönsterpopulation når provstorleksgolven.",
                            f"{missing_total} more outcomes, "
                            f"{missing_wins} more wins and "
                            f"{missing_losses} more losses are needed "
                            "for these window counts to reach the preliminary "
                            "sample floors.",
                        ),
                        action=_text(
                            "Detta är fönsterstatistik, inte en behörighetskontroll. Sänk inte "
                            "golven, de skyddar mot överanpassning.",
                            "This is window evidence, not an eligibility decision. Do not lower "
                            "floors, they protect against overfitting.",
                        ),
                        evidence=evidence,
                    )
                )
            elif (
                settings.get("learning_enabled")
                and settings.get("learning_auto_paper_analysis_enabled")
                and (lineage, symbol) not in analysed
            ):
                findings.append(
                    _finding(
                        code="learning_analysis_missing",
                        severity=WARNING,
                        category=CATEGORY_LEARNING,
                        scope=_agent_scope(agent, symbol),
                        title=_text(
                            f"{lineage} {symbol}: tillräcklig evidens men "
                            "ingen analys",
                            f"{lineage} {symbol}: enough evidence but no "
                            "analysis",
                        ),
                        detail=_text(
                            "Golven är uppnådda och automatisk analys är "
                            "påslagen, men ingen Learning Analyzer-körning "
                            "finns för linjen och symbolen.",
                            "The floors are met and automatic analysis is "
                            "enabled, but no Learning Analyzer run exists "
                            "for the lineage and symbol.",
                        ),
                        action=_text(
                            "Kontrollera learning-workerns logg för fel i "
                            "run_auto_paper_learning_analyses.",
                            "Check the learning worker log for errors in "
                            "run_auto_paper_learning_analyses.",
                        ),
                        evidence=evidence,
                    )
                )
    return findings


def _champion_findings(
    champion_health: dict[str, Any] | None,
) -> list[dict[str, Any]]:
    if not champion_health:
        return []
    status = str(champion_health.get("status") or "")
    if status in {"", "HEALTHY"}:
        return []
    severity = {
        "DEGRADED": WARNING,
        "WATCH": INFO,
        "INSUFFICIENT_EVIDENCE": INFO,
        "NO_CHAMPION": INFO,
    }.get(status, INFO)
    reasons = list(champion_health.get("reasons") or [])
    if status == "NO_CHAMPION":
        detail = _text(
            "Ingen strategi har passerat Promotion Gate. Alla agenter "
            "kör evolution-genomer.",
            "No strategy has passed the Promotion Gate. Every agent runs "
            "evolution genomes.",
        )
        action = _text(
            "Förväntat tills en challenger klarar PAPER Shadow.",
            "Expected until a challenger passes PAPER Shadow.",
        )
    else:
        detail = _text(
            f"Champion health är {status}. Orsaker: "
            f"{', '.join(str(item) for item in reasons) or 'inga'}.",
            f"Champion health is {status}. Reasons: "
            f"{', '.join(str(item) for item in reasons) or 'none'}.",
        )
        action = _text(
            "Bevaka championen. Rollback kräver "
            "PAPER_AUTOMATIC_ROLLBACK_ENABLED eller ett operatörsbeslut.",
            "Watch the champion. Rollback requires "
            "PAPER_AUTOMATIC_ROLLBACK_ENABLED or an operator decision.",
        )
    return [
        _finding(
            code="champion_health",
            severity=severity,
            category=CATEGORY_LEARNING,
            scope=_system_scope(component="champion"),
            title=_text(
                f"Champion: {status}",
                f"Champion: {status}",
            ),
            detail=detail,
            action=action,
            evidence={
                "status": status,
                "reasons": reasons,
                "metrics": champion_health.get("metrics"),
                "sample_size": champion_health.get("sample_size"),
            },
        )
    ]


def _pipeline_findings(
    challenger_states: dict[str, int] | None,
    promotion_decisions: list[dict[str, Any]] | None,
) -> list[dict[str, Any]]:
    findings = []
    if challenger_states is not None and not challenger_states:
        findings.append(
            _finding(
                code="no_challengers",
                severity=INFO,
                category=CATEGORY_LEARNING,
                scope=_system_scope(component="challengers"),
                title=_text(
                    "Inga challengers i pipelinen",
                    "No challengers in the pipeline",
                ),
                detail=_text(
                    "Ingen strategi väntar på PAPER Shadow eller "
                    "Promotion Gate. Det finns inget som kan ersätta "
                    "dagens agenter.",
                    "No strategy is waiting for PAPER Shadow or the "
                    "Promotion Gate. Nothing can replace today's agents.",
                ),
                action=_text(
                    "Mata pipelinen via Research Learning-källor eller "
                    "det autonoma parameterspåret.",
                    "Feed the pipeline through Research Learning sources "
                    "or the autonomous parameter track.",
                ),
            )
        )
    rejected = Counter(
        str(row.get("primary_reason_code") or row.get("reason_code") or "")
        for row in promotion_decisions or []
        if str(row.get("decision") or "") != "PROMOTED"
    )
    rejected.pop("", None)
    if rejected:
        top = ", ".join(f"{code} ({count})" for code, count in rejected.most_common(3))
        findings.append(
            _finding(
                code="promotion_blockers",
                severity=INFO,
                category=CATEGORY_LEARNING,
                scope=_system_scope(component="promotion_gate"),
                title=_text(
                    "Vanligaste orsaker till att challengers inte befordras",
                    "Most common reasons challengers are not promoted",
                ),
                detail=_text(
                    f"Senaste Promotion Gate-beslut: {top}.",
                    f"Latest Promotion Gate decisions: {top}.",
                ),
                action=_text(
                    "Förbättra den evidens som oftast saknas i stället "
                    "för att sänka gatens trösklar.",
                    "Improve the evidence that is most often missing "
                    "instead of lowering the gate thresholds.",
                ),
                evidence={
                    "challenger_states": challenger_states,
                    "reason_counts": dict(rejected),
                },
            )
        )
    return findings


def _research_findings(
    recommendations: list[dict[str, Any]] | None,
) -> list[dict[str, Any]]:
    findings = []
    for row in recommendations or []:
        key = str(row.get("recommendation_key") or row.get("id") or "")
        hypothesis = str(row.get("hypothesis") or "")
        findings.append(
            _finding(
                code="research_recommendation",
                severity=INFO,
                category=CATEGORY_RESEARCH,
                scope={
                    "type": "candidate",
                    "candidate_id": (
                        str(row.get("candidate_id"))
                        if row.get("candidate_id") is not None
                        else None
                    ),
                    "candidate_title": row.get("candidate_title"),
                    "recommendation_key": key,
                },
                title=_text(
                    f"Föreslaget test: {hypothesis[:140]}",
                    f"Suggested test: {hypothesis[:140]}",
                ),
                detail=_text(
                    f"Från felanalysen av kandidaten "
                    f"'{row.get('candidate_title')}'. Sambandsevidens "
                    f"{row.get('association_evidence_strength')}, kausal "
                    f"evidens {row.get('causal_evidence_strength')}, "
                    f"testkostnad {row.get('estimated_test_cost')}.",
                    "From the failure diagnosis of candidate "
                    f"'{row.get('candidate_title')}'. Association "
                    f"evidence {row.get('association_evidence_strength')}, "
                    f"causal evidence {row.get('causal_evidence_strength')}, "
                    f"test cost {row.get('estimated_test_cost')}.",
                ),
                action=_text(
                    f"Kör testet som en enskild regeländring: "
                    f"{row.get('test_design')}",
                    "Run the test as a single rule change: "
                    f"{row.get('test_design')}",
                ),
                evidence={
                    "priority": row.get("priority"),
                    "priority_score": row.get("priority_score"),
                    "proposed_test": row.get("proposed_test"),
                    "status": row.get("status"),
                    "candidate_id": row.get("candidate_id"),
                },
                hypothesis_family="counterfactual_single_rule",
                requires_validation=True,
            )
        )
    return findings


RESEARCH_PROFILE_FINDINGS = 6


def _regime_list(names: list[str]) -> str:
    return ", ".join(names) if names else "-"


def _research_analysis_findings(
    analyses: dict[str, Any] | None,
) -> list[dict[str, Any]]:
    """One INFO finding per research strategy with a finished validation
    analysis: the regimes where it has positive and negative evidence (on
    development blocks only), its tail risk and liquidity sensitivity. A
    profile, not a problem: never an advisor issue, no authority."""
    findings = []
    for profile in ((analyses or {}).get("profiles") or [])[:RESEARCH_PROFILE_FINDINGS]:
        analysis = profile.get("analysis") or {}
        if analysis.get("status") == "unavailable":
            continue
        regimes = analysis.get("regimes") or {}
        best = list(regimes.get("best") or [])
        worst = list(regimes.get("worst") or [])
        risk = analysis.get("risk") or {}
        stress = analysis.get("liquidity_stress") or {}
        name = str(profile.get("profile_label") or profile.get("strategy_family") or profile.get("batch_id"))
        label = f"{name} {profile.get('symbol')} gen {profile.get('generation')}"
        cvar = (
            f"CVaR 95 % {risk.get('cvar_95_pct')} % per day"
            if risk.get("status") == "ok" else "CVaR: insufficient evidence"
        )
        survives = stress.get("edge_survives_all")
        stress_en = (
            "liquidity stress: insufficient evidence" if stress.get("status") != "ok"
            else f"edge survives every stress scenario: {survives}" if survives is not None
            else "no positive baseline edge to stress"
        )
        stress_sv = (
            "likviditetsstress: otillräcklig evidens" if stress.get("status") != "ok"
            else f"fördelen överlever alla stresscenarier: {survives}" if survives is not None
            else "ingen positiv grundfördel att stresstesta"
        )
        cvar_sv = cvar.replace("per day", "per dag").replace("insufficient evidence", "otillräcklig evidens")
        findings.append(
            _finding(
                code="research_regime_profile",
                severity=INFO,
                category=CATEGORY_RESEARCH,
                scope={
                    "type": "research_strategy",
                    "lineage": profile.get("lineage_root"),
                    "symbol": profile.get("symbol"),
                },
                title=_text(
                    f"Forskningsstrategi {label}: passar {_regime_list(best)}; "
                    f"passar inte {_regime_list(worst)}",
                    f"Research strategy {label}: fits {_regime_list(best)}; "
                    f"does not fit {_regime_list(worst)}",
                ),
                detail=_text(
                    "Historiska utvecklingsblock (holdout ingår inte), regim vid "
                    f"beslutstillfället. {cvar_sv}; {stress_sv}.",
                    "Historical development blocks (holdout excluded), regime at "
                    f"decision time. {cvar}; {stress_en}.",
                ),
                action=_text(
                    "Endast forskningsunderlag: bekräfta på osedd data eller PAPER "
                    "Shadow innan något används. Ingen aktivering sker.",
                    "Research input only: confirm on unseen data or PAPER Shadow "
                    "before anything is used. Nothing is activated.",
                ),
                evidence={
                    "batch_id": profile.get("batch_id"),
                    "regimes_best": best,
                    "regimes_worst": worst,
                    "regimes_insufficient": list(regimes.get("insufficient") or []),
                    "risk_status": risk.get("status"),
                    "cvar_95_pct": risk.get("cvar_95_pct"),
                    "stress_status": stress.get("status"),
                    "stress_worst_scenario": stress.get("worst_scenario"),
                    "edge_survives_all": survives,
                    "ai_risks": len(((profile.get("ai") or {}).get("risks")) or []),
                },
                hypothesis_family="research_regime_evidence",
            )
        )
    return findings


# ---------------------------------------------------------------------------
# Report
# ---------------------------------------------------------------------------


def _genome_identity(agent: dict[str, Any]) -> dict[str, Any] | None:
    """Stored-vs-effective genome comparability against the seed parent."""

    genome = agent.get("genome") if isinstance(agent.get("genome"), dict) else {}
    if not genome:
        return None
    try:
        baseline = get_strategy_baseline(str(agent.get("lineage") or ""))
    except ValueError:
        baseline = None
    if baseline is None:
        return {
            "relation": None,
            "legacy": False,
            "missing_keys": [],
            "filled_runtime_defaults": {},
            "parent_source": None,
            "identity_basis": "stored_genome_fingerprint",
        }
    relation = classify_parent_relation(agent_genome=genome, parent_genome=baseline.genome)
    resolved = resolve_validation_parent(
        lineage=str(agent.get("lineage") or ""), agent_genome=genome
    )
    return {
        "version": relation["version"],
        "validation_parent_kind": resolved.kind,
        "validation_parent_genome_fingerprint": (
            canonical_fingerprint(resolved.baseline.genome) if resolved.baseline else None
        ),
        "validation_parent_blockers": list(resolved.blockers),
        "relation": relation["relation"],
        "legacy": relation["legacy"],
        "missing_keys": relation["missing_keys"],
        "filled_runtime_defaults": relation["filled_runtime_defaults"],
        "differing_signal_keys": relation["differing_signal_keys"],
        "differing_sizing_keys": relation["differing_sizing_keys"],
        "effective_vs_parent": relation["effective_vs_parent"],
        "stored_genome_fingerprint": relation["stored_genome_fingerprint"],
        "effective_genome_fingerprint": relation["effective_genome_fingerprint"],
        "parent_genome_fingerprint": relation["parent_genome_fingerprint"],
        "parent_source": baseline.source,
        "identity_basis": relation["identity_basis"],
        "genome_mutation": False,
    }


def _legacy_genome_findings(
    agent: dict[str, Any],
    identity: dict[str, Any] | None,
) -> list[dict[str, Any]]:
    if not identity or not identity.get("legacy"):
        return []
    missing = list(identity.get("missing_keys") or [])
    defaults = identity.get("filled_runtime_defaults") or {}
    sizing_only = identity.get("relation") == "legacy_sizing_only"
    return [
        _finding(
            code="legacy_genome_runtime_defaults",
            severity=INFO,
            category=CATEGORY_LEARNING,
            scope=_agent_scope(agent),
            title=_text(
                f"{_agent_label(agent)}: äldre genom utan {', '.join(missing)}",
                f"{_agent_label(agent)}: legacy genome without {', '.join(missing)}",
            ),
            detail=_text(
                "Nycklarna saknas i det lagrade genomet; runtime använder fasta standardvärden "
                f"({', '.join(f'{k}={v}' for k, v in defaults.items())}). Det lagrade genomet och dess fingerprint "
                "är fortfarande agentens identitet och ändras inte. "
                + ("Signalnycklarna är identiska med seed-föräldern, men ekonomisk replay "
                   "skulle använda andra sizing-värden. Automatisk validering blockeras "
                   "tills en versionerad legacy-förälder kan replayas troget."
                   if sizing_only else
                   "Genomet skiljer sig även i signalnycklar, så ingen hypotes kan valideras mot seed-föräldern."),
                "The keys are absent from the stored genome; runtime applies fixed defaults "
                f"({', '.join(f'{k}={v}' for k, v in defaults.items())}). The stored genome and its fingerprint "
                "remain the agent's identity and are not changed. "
                + ("Signal keys equal the seed parent, but economic replay would use different "
                   "sizing values. Automatic validation stays blocked until a versioned "
                   "legacy parent can be replayed faithfully."
                   if sizing_only else
                   "The genome also differs in signal keys, so no hypothesis can be validated against the seed parent."),
            ),
            action=_text(
                "Ingen åtgärd krävs. Vill du testa sizing-hypoteser för agenten krävs ett versionerat barn med explicita värden, aldrig en tyst normalisering.",
                "No action required. To test sizing hypotheses for this agent, create a versioned child with explicit values, never a silent normalization.",
            ),
            evidence={
                "missing_keys": missing,
                "filled_runtime_defaults": defaults,
                "relation": identity.get("relation"),
                "stored_genome_fingerprint": identity.get("stored_genome_fingerprint"),
                "effective_genome_fingerprint": identity.get("effective_genome_fingerprint"),
            },
        )
    ]


def _analyzer_track(
    *,
    agent: dict[str, Any],
    validation_runs: list[dict[str, Any]] | None,
    settings: dict[str, Any],
    closed_outcomes_in_window: int | None,
) -> dict[str, Any]:
    """The Learning Analyzer track's latest run for this agent's parent.

    A run belongs to the agent when its hypothesis identity recomputes from
    the agent's own validation parent (seed or legacy runtime parent), so a
    run for another agent of the same lineage is never attributed here.
    """

    genome = agent.get("genome") if isinstance(agent.get("genome"), dict) else {}
    lineage = str(agent.get("lineage") or "")
    resolved = resolve_validation_parent(lineage=lineage, agent_genome=genome)
    parent_fp = (
        genome_fingerprint(resolved.baseline.genome)
        if resolved.baseline is not None and resolved.ok
        else None
    )
    matched = None
    if parent_fp:
        for run in validation_runs or []:
            if str(run.get("created_by") or "") != AUTONOMOUS_EVOLUTION_VERSION:
                continue
            if str(run.get("lineage") or "") != resolved.baseline.lineage:
                continue
            identity = str(run.get("hypothesis_identity_fingerprint") or "")
            if any(
                identity == hypothesis_identity(
                    lineage=resolved.baseline.lineage,
                    parent_genome_fingerprint=parent_fp,
                    mutation_kind=kind,
                    parameter=str(run.get("parameter") or ""),
                    direction=str(run.get("direction") or ""),
                )
                for kind in (MUTATION_KIND_NUMERIC, MUTATION_KIND_CATEGORICAL)
            ):
                matched = run
                break
    return {
        "enabled": bool(
            settings.get("learning_auto_paper_analysis_enabled")
            and settings.get("learning_auto_strategy_evolution_enabled")
        ),
        "run": matched,
        "validation": run_status(matched) if matched else None,
        "parent_kind": resolved.kind,
        "closed_outcomes_in_window": closed_outcomes_in_window,
        "min_sample_size": EVIDENCE_FLOORS["min_sample_size"],
        "min_winner_samples": EVIDENCE_FLOORS["min_winner_samples"],
        "min_loser_samples": EVIDENCE_FLOORS["min_loser_samples"],
    }


def _apply_economics_to_hypothesis(
    analysis: dict[str, Any],
    case: dict[str, Any],
) -> None:
    """Every autonomous hypothesis must carry an economic purpose."""

    hypothesis = analysis.get("hypothesis")
    if not isinstance(hypothesis, dict) or hypothesis.get("kind") != "parameter":
        return
    rationale = economic_rationale(
        case=case,
        parameter=hypothesis.get("parameter"),
        direction=hypothesis.get("direction"),
        evidence_tier=None,
    )
    hypothesis["economic_rationale"] = rationale
    blockers = list(hypothesis.get("blockers") or [])
    for blocker in rationale["blockers"]:
        if blocker not in blockers:
            blockers.append(blocker)
    hypothesis["blockers"] = blockers
    hypothesis["eligible_for_autonomous_validation"] = not blockers


def _apply_economics_to_recommendation(
    recommendation: dict[str, Any],
    case: dict[str, Any],
) -> None:
    change = recommendation.get("proposed_change") or {}
    rationale = economic_rationale(
        case=case,
        parameter=change.get("parameter"),
        direction=change.get("direction"),
        domain=recommendation.get("problem_domain"),
        evidence_tier=recommendation.get("evidence_tier"),
        missed_kind_override=(
            "normalization_v2_candidate"
            if recommendation.get("code") == "test_active_contributors_v2_cold_signal"
            else None
        ),
    )
    recommendation["economic_rationale"] = rationale
    validation = recommendation.get("validation")
    if not isinstance(validation, dict) or validation.get("mechanism") != "autonomous_parameter_track":
        return
    if validation.get("status") not in {None, "not_queued"}:
        return
    blockers = list(validation.get("blockers") or [])
    for blocker in rationale["blockers"]:
        if blocker not in blockers:
            blockers.append(blocker)
    validation["blockers"] = blockers
    if blockers:
        validation["queueable"] = False


def _agent_process(
    *,
    root_cause: dict[str, Any] | None,
    inactivity: dict[str, Any] | None,
    recommendations: list[dict[str, Any]],
    hypothesis_outcomes: list[dict[str, Any]],
    settings: dict[str, Any],
    diagnostics_ready: bool,
    analyzer_track: dict[str, Any] | None = None,
) -> dict[str, Any] | None:
    """Ordered process view: diagnosis → evidence → hypothesis → chain."""

    if not diagnostics_ready and root_cause is None and inactivity is None:
        return None
    identities = [
        str(rec.get("hypothesis_identity_fingerprint"))
        for rec in recommendations
        if rec.get("hypothesis_identity_fingerprint")
    ]
    inactivity_identity = (inactivity or {}).get("hypothesis_identity_fingerprint")
    if inactivity_identity:
        identities.insert(0, str(inactivity_identity))
    analyzer_run = (analyzer_track or {}).get("run") or {}
    if analyzer_run.get("hypothesis_identity_fingerprint") and str(
        (inactivity or {}).get("classification") or ""
    ) == CLASS_TRADING:
        identities.insert(0, str(analyzer_run["hypothesis_identity_fingerprint"]))
    outcome = next(
        (
            row for identity in identities
            for row in hypothesis_outcomes
            if str(row.get("base_hypothesis_identity_fingerprint") or row.get("hypothesis_identity_fingerprint")) == identity
        ),
        None,
    )
    return build_agent_process(
        root_cause=root_cause,
        inactivity=inactivity,
        recommendations=recommendations,
        hypothesis_outcome=outcome,
        settings=settings,
        analyzer_track=analyzer_track,
    )


def _persisted_inactivity(
    persisted: dict[str, Any] | None,
    analysis: dict[str, Any],
) -> dict[str, Any] | None:
    if not persisted:
        return None
    return {
        "dataset_fingerprint": persisted.get("dataset_fingerprint"),
        "current_dataset": persisted.get("dataset_fingerprint") == analysis.get("dataset_fingerprint"),
        "classification": persisted.get("classification"),
        "hand_off": persisted.get("hand_off") or {},
        "evidence_gaps": list(persisted.get("evidence_gaps") or []),
        "observed_at": persisted.get("observed_at"),
    }


def _inactivity_findings(
    agent: dict[str, Any],
    analysis: dict[str, Any],
) -> list[dict[str, Any]]:
    classification = str(analysis.get("classification") or "")
    if classification == CLASS_TRADING:
        return []
    summary = analysis.get("summary") or {}
    hypothesis = analysis.get("hypothesis") or {}
    gaps = list(analysis.get("evidence_gaps") or [])
    severity = (
        CRITICAL if classification == CLASS_TECHNICAL_FAULT
        else WARNING if classification in {CLASS_MISCALIBRATED_THRESHOLD, CLASS_STRUCTURAL}
        else INFO
    )
    if classification == CLASS_INSUFFICIENT_EVIDENCE:
        action = _text(
            "Ingen bedömning ännu. Systemet fortsätter samla beslut och omprövar automatiskt när underlaget förändras: "
            + "; ".join(str((gap.get("text") or {}).get("sv") or gap.get("code")) for gap in gaps),
            "No verdict yet. The system keeps collecting decisions and reassesses automatically when the dataset changes: "
            + "; ".join(str((gap.get("text") or {}).get("en") or gap.get("code")) for gap in gaps),
        )
    elif classification == CLASS_TECHNICAL_FAULT:
        action = _text(
            str(((hypothesis.get("reason") or {}).get("sv")) or "Åtgärda det tekniska felet; analysen omprövas när beslut åter persisteras."),
            str(((hypothesis.get("reason") or {}).get("en")) or "Fix the technical fault; the analysis reassesses once decisions are persisted again."),
        )
    elif classification == CLASS_MISCALIBRATED_THRESHOLD:
        action = _text(
            f"Hypotes {hypothesis.get('parameter')} {hypothesis.get('direction')} i parameterspåret"
            + (" är blockerad: " + ", ".join(hypothesis.get("blockers") or []) if hypothesis.get("blockers") else " kan köas (operatör eller ADVISOR_AUTO_HYPOTHESIS_ENABLED)."),
            f"Hypothesis {hypothesis.get('parameter')} {hypothesis.get('direction')} in the parameter track"
            + (" is blocked: " + ", ".join(hypothesis.get("blockers") or []) if hypothesis.get("blockers") else " can be queued (operator or ADVISOR_AUTO_HYPOTHESIS_ENABLED)."),
        )
    elif classification == CLASS_STRUCTURAL:
        action = _text(
            "Ingen parameterhypotes: åtgärda den strukturella orsaken i flödet eller forskningsspåret.",
            "No parameter hypothesis: fix the structural cause in the flow or the research track.",
        )
    else:
        action = _text(
            "Ingen ändring. Agenten väntar på sin regim; följ upp när nästan-träffar sprider sig över fler veckor och regimer.",
            "No change. The agent waits for its regime; revisit when near misses spread over more weeks and regimes.",
        )
    explanation = analysis.get("explanation") or {}
    return [
        _finding(
            code=f"inactivity_{classification}",
            severity=severity,
            category=CATEGORY_NO_TRADES,
            scope=_agent_scope(agent),
            title=_text(
                f"{_agent_label(agent)}: {summary.get('window_days')} dagar utan köp – {classification}",
                f"{_agent_label(agent)}: {summary.get('window_days')} days without entries – {classification}",
            ),
            detail=_text(str(explanation.get("sv") or ""), str(explanation.get("en") or "")),
            action=action,
            evidence={
                "classification": classification,
                "confidence": analysis.get("confidence"),
                "summary": summary,
                "hypothesis": hypothesis or None,
                "evidence_gaps": gaps,
                "reassessment": analysis.get("reassessment"),
            },
            strength=analysis.get("confidence"),
            hypothesis_family="inactivity_learning",
            requires_validation=bool(hypothesis.get("kind") == "parameter"),
        )
    ]


def _hypothesis_followup_findings(
    outcomes: list[dict[str, Any]] | None,
    validation_runs: list[dict[str, Any]] | None,
    settings: dict[str, Any],
) -> list[dict[str, Any]]:
    findings: list[dict[str, Any]] = []
    queued_advisor_runs = [
        run for run in validation_runs or []
        if str(run.get("run_status") or "") == "queued"
        and str(run.get("created_by") or "").startswith("agent-strategy-advisor")
    ]
    if queued_advisor_runs and not settings.get("research_auto_parameter_evolution_enabled"):
        findings.append(
            _finding(
                code="advisor_runs_queued_runner_disabled",
                severity=WARNING,
                category=CATEGORY_LEARNING,
                scope=_system_scope(component="research_runner"),
                title=_text(
                    f"{len(queued_advisor_runs)} köade advisor-hypoteser utan aktiv runner",
                    f"{len(queued_advisor_runs)} queued advisor hypotheses without an active runner",
                ),
                detail=_text(
                    "Parameterspårets körningar ligger i kön men RESEARCH_AUTO_PARAMETER_EVOLUTION_ENABLED är av, så ingen validering startar.",
                    "Parameter-track runs are queued but RESEARCH_AUTO_PARAMETER_EVOLUTION_ENABLED is off, so no validation starts.",
                ),
                action=_text(
                    "Slå på RESEARCH_ISOLATED_RUNNER_ENABLED och RESEARCH_AUTO_PARAMETER_EVOLUTION_ENABLED på runnern när kostnaden är accepterad, eller låt kön vänta.",
                    "Enable RESEARCH_ISOLATED_RUNNER_ENABLED and RESEARCH_AUTO_PARAMETER_EVOLUTION_ENABLED on the runner once the cost is accepted, or leave the queue waiting.",
                ),
                evidence={"queued_run_ids": [str(run.get("run_id")) for run in queued_advisor_runs[:10]]},
            )
        )
    for row in outcomes or []:
        reason = str(row.get("reason_code") or "")
        if row.get("stage") == "bridge_waiting" and reason.startswith("bridge_waiting_stale"):
            findings.append(
                _finding(
                    code="hypothesis_bridge_waiting_stale",
                    severity=WARNING,
                    category=CATEGORY_LEARNING,
                    scope=_system_scope(
                        lineage=row.get("lineage"),
                        candidate_id=str(row.get("candidate_id")) if row.get("candidate_id") else None,
                    ),
                    title=_text(
                        f"Hypotes {row.get('parameter')} {row.get('direction')} ({row.get('lineage')}) väntar i challenger-bron",
                        f"Hypothesis {row.get('parameter')} {row.get('direction')} ({row.get('lineage')}) is waiting in the challenger bridge",
                    ),
                    detail=_text(
                        f"Validerad hypotes har väntat på {reason.split(':', 1)[-1]} längre än 14 dagar. Kedjan löser inte detta själv.",
                        f"The validated hypothesis has waited on {reason.split(':', 1)[-1]} for more than 14 days. The chain does not resolve this by itself.",
                    ),
                    action=_text(
                        "Operatörsbeslut: komplettera evidensen eller arkivera kandidaten.",
                        "Operator decision: complete the evidence or archive the candidate.",
                    ),
                    evidence={"hypothesis_identity_fingerprint": row.get("hypothesis_identity_fingerprint"), "lesson": row.get("lesson")},
                )
            )
    return findings


def _autonomy_findings(
    settings: dict[str, Any],
    last_run: dict[str, Any] | None,
    generated_at: Any,
    run_log_available: bool,
) -> list[dict[str, Any]]:
    """Make a silent or blocked autonomous learning cycle visible."""

    if not settings.get("advisor_auto_hypothesis_enabled") or not run_log_available:
        return []
    interval = timedelta(hours=int(settings.get("advisor_auto_hypothesis_interval_hours") or 24))
    observed = (last_run or {}).get("observed_at")
    stale = (
        last_run is None
        or not isinstance(observed, datetime)
        or not isinstance(generated_at, datetime)
        or generated_at - observed > interval * 2 + timedelta(hours=1)
    )
    if stale:
        return [
            _finding(
                code="advisor_autonomy_not_running",
                severity=WARNING,
                category=CATEGORY_LEARNING,
                scope=_system_scope(component="advisor_autonomy"),
                title=_text(
                    "Autonom inlärning är påslagen men ingen cykel har körts",
                    "Autonomous learning is enabled but no cycle has run",
                ),
                detail=_text(
                    "ADVISOR_AUTO_HYPOTHESIS_ENABLED är på, men learning-tjänsten har inte loggat någon autonomicykel inom två intervall.",
                    "ADVISOR_AUTO_HYPOTHESIS_ENABLED is on, but the learning service has not logged an autonomy cycle within two intervals.",
                ),
                action=_text(
                    "Kontrollera tradingcenter-learning.service, LEARNING_ENABLED och att migration 081 är applicerad.",
                    "Check tradingcenter-learning.service, LEARNING_ENABLED and that migration 081 is applied.",
                ),
                evidence={"last_run": last_run},
            )
        ]
    status = str(last_run.get("status") or "")
    if status == "ran":
        return []
    return [
        _finding(
            code="advisor_autonomy_blocked",
            severity=WARNING,
            category=CATEGORY_LEARNING,
            scope=_system_scope(component="advisor_autonomy"),
            title=_text(
                f"Senaste autonoma inlärningscykel: {status}",
                f"Latest autonomous learning cycle: {status}",
            ),
            detail=_text(
                "Cykeln köade inget eftersom en evidenskälla saknades eller körningen misslyckades: "
                + (", ".join(last_run.get("missing_sources") or []) or str(last_run.get("error") or "-")),
                "The cycle queued nothing because an evidence source was missing or the run failed: "
                + (", ".join(last_run.get("missing_sources") or []) or str(last_run.get("error") or "-")),
            ),
            action=_text(
                "Åtgärda källan; jobbet försöker igen inom en timme utan att köra om tunga frågor varje cykel.",
                "Fix the source; the job retries within an hour without rerunning heavy queries every cycle.",
            ),
            evidence={"last_run": last_run},
        )
    ]


def _autonomy_status(
    settings: dict[str, Any],
    outcomes: list[dict[str, Any]],
    agent_rows: list[dict[str, Any]],
    last_run: dict[str, Any] | None = None,
) -> dict[str, Any]:
    stages = Counter(str(row.get("stage") or "") for row in outcomes)
    results = Counter(str(row.get("outcome") or "") for row in outcomes)
    classifications = Counter(
        str((row.get("inactivity") or {}).get("classification") or "")
        for row in agent_rows
        if row.get("inactivity")
    )
    return {
        "auto_hypothesis_enabled": bool(settings.get("advisor_auto_hypothesis_enabled")),
        "followup_enabled": bool(settings.get("advisor_followup_enabled")),
        "validation_queue_enabled": bool(settings.get("advisor_validation_queue_enabled")),
        "research_auto_parameter_evolution_enabled": bool(
            settings.get("research_auto_parameter_evolution_enabled")
        ),
        "hypotheses_tracked": len(outcomes),
        "stages": dict(stages),
        "outcomes": dict(results),
        "inactivity_classifications": dict(classifications),
        "last_run": (
            {
                key: last_run.get(key)
                for key in ("status", "observed_at", "counts", "missing_sources", "agents", "error")
            }
            if last_run else None
        ),
        "research_auto_challenger_enabled": bool(settings.get("research_auto_challenger_enabled")),
        "learning_analyzer_track_enabled": bool(
            settings.get("learning_auto_paper_analysis_enabled")
            and settings.get("learning_auto_strategy_evolution_enabled")
        ),
        "ai_calls": False,
        "authority": AUTHORITY,
    }


def _headline(
    findings: list[dict[str, Any]],
    status: str,
) -> dict[str, str]:
    counts = Counter(finding["severity"] for finding in findings)
    if status == STATUS_OK:
        return _text(
            "Inga problem hittades i flödet eller agenterna.",
            "No problems were found in the flow or the agents.",
        )
    top = findings[0] if findings else None
    top_title = top["title"] if top else _text("", "")
    if status == STATUS_CRITICAL:
        return _text(
            f"{counts[CRITICAL]} kritiska problem. Viktigast: "
            f"{top_title['sv']}",
            f"{counts[CRITICAL]} critical problems. Most important: "
            f"{top_title['en']}",
        )
    if status == STATUS_INCOMPLETE:
        return _text(
            "Rapporten är ofullständig eftersom evidens saknas.",
            "The report is incomplete because evidence is missing.",
        )
    return _text(
        f"{counts[WARNING]} saker behöver åtgärdas. Viktigast: "
        f"{top_title['sv']}",
        f"{counts[WARNING]} things need attention. Most important: "
        f"{top_title['en']}",
    )


def _sort_key(finding: dict[str, Any]) -> tuple[Any, ...]:
    scope = finding.get("scope") or {}
    return (
        SEVERITY_ORDER.get(finding["severity"], 9),
        CATEGORY_ORDER.get(finding["category"], 9),
        scope.get("agent_number") is None,
        scope.get("agent_number") or 0,
        finding["id"],
    )


def build_agent_advisor_report(evidence: dict[str, Any]) -> dict[str, Any]:
    """Turn collected evidence into a prioritised, cited advisor report."""

    generated_at = evidence.get("generated_at")
    window = evidence.get("window") or {}
    decision_hours = int(window.get("decision_hours") or 24)
    outcome_days = int(window.get("outcome_days") or 30)
    settings = evidence.get("settings") or {}
    sections = evidence.get("sections") or {}
    agents = list(evidence.get("agents") or [])
    outcomes = list(evidence.get("outcomes") or [])

    break_even = estimate_break_even_mfe_pct(
        fee_bps=Decimal(str(settings.get("paper_fee_bps") or "0")),
        slippage_bps=Decimal(str(settings.get("paper_slippage_bps") or "0")),
    )

    findings: list[dict[str, Any]] = []
    findings.extend(_section_findings(sections))
    findings.extend(_worker_findings(evidence.get("workers")))
    freshness = evidence.get("freshness") or {}
    findings.extend(_freshness_findings(freshness))
    findings.extend(_ai_budget_findings(evidence.get("ai_budget")))
    findings.extend(_component_findings(evidence.get("components"), agents))
    findings.extend(
        _settings_findings(
            settings,
            evidence.get("learning_backlog"),
            len(outcomes),
        )
    )
    findings.extend(_schema_findings(evidence.get("schema_checks"), settings))

    risk_ready = (sections.get("risk_evaluations") or {}).get("available", True)
    execution_ready = (sections.get("executions") or {}).get("available", evidence.get("execution_path") is not None)
    decisions_ready = (sections.get("decisions") or {}).get("available", True)
    outcomes_ready = (sections.get("outcomes") or {}).get("available", True)
    diagnostics_ready = (
        risk_ready
        and decisions_ready
        and (sections.get("decision_scores") or {}).get("available", True)
        and (sections.get("intelligence") or {}).get("available", True)
        and (sections.get("reachability") or {}).get("available", True)
        and evidence.get("components") is not None
    )

    agents_section_available = (sections.get("agents") or {}).get(
        "available",
        True,
    )
    if agents_section_available and not agents:
        findings.append(
            _finding(
                code="no_active_agents",
                severity=CRITICAL,
                category=CATEGORY_FLOW,
                scope=_system_scope(component="colony"),
                title=_text(
                    "Det finns inga aktiva PAPER-agenter",
                    "There are no active PAPER agents",
                ),
                detail=_text(
                    "Kolonin har inga levande agenter att fatta beslut "
                    "för. Ingen handel och ingen inlärning kan ske.",
                    "The colony has no living agents to decide for. No "
                    "trading and no learning can happen.",
                ),
                action=_text(
                    "Kontrollera lifecycle-beslut (MARK_DEAD) och seeda "
                    "nya agenter.",
                    "Check lifecycle decisions (MARK_DEAD) and seed new "
                    "agents.",
                ),
            )
        )

    colony_status = str(
        (freshness.get("colony_decisions") or {}).get("status") or "healthy"
    )
    colony_fresh = colony_status in {"healthy", "delayed", "observed"}

    risk_rows: dict[str, list[dict[str, Any]]] = defaultdict(list)
    for row in evidence.get("risk_reasons") or []:
        risk_rows[str(row.get("agent_id"))].append(row)
    decision_rows: dict[str, list[dict[str, Any]]] = defaultdict(list)
    for row in evidence.get("decision_stats") or []:
        decision_rows[str(row.get("agent_id"))].append(row)
    execution_rows: dict[str, list[dict[str, Any]]] = defaultdict(list)
    for row in evidence.get("execution_path") or []:
        execution_rows[str(row.get("agent_id"))].append(row)
    outcome_rows: dict[str, list[dict[str, Any]]] = defaultdict(list)
    for row in outcomes:
        outcome_rows[str(row.get("agent_id"))].append(row)
    bucket_rows: dict[str, list[dict[str, Any]]] = defaultdict(list)
    for row in evidence.get("decision_scores") or []:
        bucket_rows[str(row.get("agent_id"))].append(row)
    inactivity_rows: dict[str, list[dict[str, Any]]] = defaultdict(list)
    for row in evidence.get("inactivity_periods") or []:
        inactivity_rows[str(row.get("agent_id"))].append(row)
    inactivity_ready = (sections.get("inactivity_periods") or {}).get("available", False)
    missed_ready = (sections.get("missed_opportunities") or {}).get("available", False)
    missed_by_agent: dict[str, list[dict[str, Any]]] = defaultdict(list)
    for row in evidence.get("missed_opportunities") or []:
        missed_by_agent[str(row.get("agent_id"))].append(row)
    cold_ready = (sections.get("cold_normalization_candidates") or {}).get("available", False)
    cold_by_agent: dict[str, list[dict[str, Any]]] = defaultdict(list)
    for row in evidence.get("cold_normalization_candidates") or []:
        cold_by_agent[str(row.get("agent_id"))].append(row)
    inactivity_window_days = int(window.get("inactivity_window_days") or 0)
    persisted_inactivity: dict[str, dict[str, Any]] = {
        str(row.get("agent_id")): row
        for row in evidence.get("inactivity_analyses") or []
    }
    hypothesis_outcomes = list(evidence.get("hypothesis_outcomes") or [])

    probation_by_agent: dict[str, list[dict[str, Any]]] = defaultdict(list)
    for item in evidence.get("probation_rejections") or []:
        probation_by_agent[str(item.get("agent_id"))].append(item)
    positions_by_agent: dict[str, list[dict[str, Any]]] = defaultdict(list)
    for item in evidence.get("open_positions") or []:
        positions_by_agent[str(item.get("agent_id"))].append(item)

    agent_rows = []
    all_recommendations: list[dict[str, Any]] = []
    for agent in agents:
        agent_id = str(agent.get("id"))
        # Do not attribute previous genome decisions or trade outcomes to
        # the currently active strategy. Unknown historical identity is
        # excluded rather than silently treated as a current result.
        active_fp = agent.get("genome_fingerprint")
        agent_risk_rows = risk_rows.get(agent_id, [])
        agent_decision_rows = decision_rows.get(agent_id, [])
        historical_outcomes = outcome_rows.get(agent_id, [])
        agent_risk_rows = [
            row for row in agent_risk_rows
            if _matches_current_strategy(agent, row, genome_key="genome_fingerprint",
                                         version_key="strategy_version_id")
        ]
        agent_decision_rows = [
            row for row in agent_decision_rows
            if _matches_current_strategy(agent, row, genome_key="genome_fingerprint",
                                         version_key="strategy_version_id")
        ]
        current_execution_rows = [
            row for row in execution_rows.get(agent_id, [])
            if _matches_current_strategy(agent, row, genome_key="genome_fingerprint",
                                         version_key="strategy_version_id")
        ]
        current_outcomes = [
            row for row in historical_outcomes
            if _matches_current_strategy(agent, row,
                                         genome_key="entry_genome_fingerprint",
                                         version_key="entry_strategy_version_id")
        ]
        excluded_outcomes = len(historical_outcomes) - len(current_outcomes)
        if outcomes_ready and excluded_outcomes:
            findings.append(
                _finding(
                    code="historical_strategy_outcomes_excluded",
                    severity=INFO,
                    category=CATEGORY_PROFITABILITY,
                    scope=_agent_scope(agent),
                    title=_text(
                        f"{_agent_label(agent)}: äldre strategiutfall exkluderade",
                        f"{_agent_label(agent)}: older strategy outcomes excluded",
                    ),
                    detail=_text(
                        f"{excluded_outcomes} affärer tillhör en annan eller okänd "
                        "genomversion och ingår inte i nuvarande strategis P&L.",
                        f"{excluded_outcomes} trades have a different or unknown "
                        "genome identity and are not counted in current-strategy P&L.",
                    ),
                    action=_text(
                        "Granska äldre utfall separat i Decision Provenance. "
                        "Jämför inte olika strategiversioner som en enda population.",
                        "Review older outcomes separately in Decision Provenance. "
                        "Do not pool different strategy versions as one population.",
                    ),
                    evidence={
                        "current_genome_fingerprint": active_fp,
                        "current_strategy_version_id": str(agent["strategy_version_id"]) if agent.get("strategy_version_id") else None,
                        "excluded_outcomes": excluded_outcomes,
                        "current_outcomes": len(current_outcomes),
                    },
                )
            )
        risk = _risk_profile(agent_risk_rows)
        decisions = _decision_profile(agent_decision_rows)
        profile = _outcome_profile(current_outcomes, break_even_pct=break_even)
        trade_findings, trade_primary = (
            _no_trade_findings(
                agent,
                risk,
                decisions,
                decision_hours=decision_hours,
                colony_fresh=colony_fresh,
            )
            if risk_ready and decisions_ready else ([], None)
        )
        profit_findings, profit_primary = (
            _profitability_findings(agent, profile, outcome_days=outcome_days)
            if outcomes_ready else ([], None)
        )
        exec_findings, exec_primary = (
            _execution_findings(agent, current_execution_rows)
            if execution_ready else ([], None)
        )
        _assign_evidence_tiers(profit_findings, profile)
        capital_findings = _capital_findings(agent)
        for finding in capital_findings:
            finding["problem_domain"] = _FINDING_DOMAIN.get(finding["code"])
        findings.extend(trade_findings)
        findings.extend(exec_findings)
        findings.extend(profit_findings)
        findings.extend(capital_findings)

        agent_buckets = [
            row for row in bucket_rows.get(agent_id, [])
            if _matches_current_strategy(agent, row, genome_key="genome_fingerprint",
                                         version_key="strategy_version_id")
        ]
        root_cause = (
            analyze_agent_root_cause(
                agent=agent,
                risk=risk,
                decisions=decisions,
                buckets=agent_buckets,
                components=evidence.get("components"),
                colony_fresh=colony_fresh,
            )
            if diagnostics_ready and agent.get("reachability") is not None else None
        )
        if root_cause is not None and not root_cause.get("gate_integrity_ok", True):
            findings.append(
                _finding(
                    code="normalization_gate_integrity",
                    severity=CRITICAL,
                    category=CATEGORY_FLOW,
                    scope=_agent_scope(agent),
                    title=_text(
                        f"{_agent_label(agent)}: required-component-gate är inte enforced under v2",
                        f"{_agent_label(agent)}: required-component gate is not enforced under v2",
                    ),
                    detail=_text(
                        "Normalisering active-contributors-v2 skulle kunna låta agenten köpa utan en krävd komponent. Detta bryter säkerhetskontraktet.",
                        "Normalization active-contributors-v2 could let the agent buy without a required component. This breaks the safety contract.",
                    ),
                    action=_text(
                        "Stoppa all v2-forskning för linjen tills evaluate_required_component_gate rapporterar mode=enforced.",
                        "Stop all v2 research for the lineage until evaluate_required_component_gate reports mode=enforced.",
                    ),
                    evidence=(root_cause.get("normalization") or {}).get("safety_check") or {},
                )
            )
        genome_identity = _genome_identity(agent)
        findings.extend(_legacy_genome_findings(agent, genome_identity))
        agent_inactivity_rows = [
            row for row in inactivity_rows.get(agent_id, [])
            if _matches_current_strategy(agent, row, genome_key="genome_fingerprint",
                                         version_key="strategy_version_id")
        ]
        excluded_inactivity_decisions = sum(
            int(row.get("decisions") or 0)
            for row in inactivity_rows.get(agent_id, [])
            if not _matches_current_strategy(agent, row, genome_key="genome_fingerprint",
                                             version_key="strategy_version_id")
        )
        inactivity = (
            analyze_agent_inactivity(
                agent=agent,
                period_rows=agent_inactivity_rows,
                root_cause=root_cause,
                window_days=inactivity_window_days,
                excluded_decisions=excluded_inactivity_decisions,
            )
            if inactivity_ready and inactivity_window_days > 0 and root_cause is not None else None
        )
        if inactivity is not None:
            inactivity["persisted"] = _persisted_inactivity(
                persisted_inactivity.get(agent_id), inactivity
            )
            findings.extend(_inactivity_findings(agent, inactivity))
        cold_normalization = (
            evaluate_cold_normalization(
                rows=[
                    row for row in cold_by_agent.get(agent_id, [])
                    if _matches_current_strategy(
                        agent, row, genome_key="genome_fingerprint",
                        version_key="strategy_version_id",
                    )
                ],
                genome=agent.get("genome") or {},
                break_even_pct=break_even,
            )
            if cold_ready and inactivity is not None and
            agent.get("lifecycle_state") == "ACTIVE"
            else None
        )
        economic_case = build_agent_economic_case(
            agent=agent,
            profile=profile if outcomes_ready else None,
            profit_findings=profit_findings,
            root_cause=root_cause,
            inactivity=inactivity,
            missed_rows=(
                [
                    row for row in missed_by_agent.get(agent_id, [])
                    if _matches_current_strategy(agent, row, genome_key="genome_fingerprint",
                                                 version_key="strategy_version_id")
                ]
                if missed_ready else None
            ),
            break_even_pct=break_even,
            window_days=inactivity_window_days,
            cold_normalization=cold_normalization,
        )
        if inactivity is not None:
            _apply_economics_to_hypothesis(inactivity, economic_case)
        agent_recommendations = (
            build_agent_recommendations(
                agent=agent,
                root_cause=root_cause,
                profile=profile,
                profit_findings=profit_findings,
                buckets=agent_buckets,
                validation_runs=evidence.get("validation_runs"),
                settings=settings,
                components=evidence.get("components"),
                hypothesis_outcomes=hypothesis_outcomes,
                inactivity=inactivity,
                cold_normalization=cold_normalization,
            )
            if root_cause is not None and outcomes_ready and (sections.get("validation_runs") or {}).get("available", True) else []
        )
        for recommendation in agent_recommendations:
            _apply_economics_to_recommendation(recommendation, economic_case)
        all_recommendations.extend(agent_recommendations)
        process = _agent_process(
            root_cause=root_cause,
            inactivity=inactivity,
            recommendations=agent_recommendations,
            hypothesis_outcomes=hypothesis_outcomes,
            settings=settings,
            diagnostics_ready=diagnostics_ready,
            analyzer_track=_analyzer_track(
                agent=agent,
                validation_runs=evidence.get("validation_runs"),
                settings=settings,
                closed_outcomes_in_window=profile["n"] if outcomes_ready else None,
            ),
        )
        evidence_status = {
            "decisions_in_window": int(decisions.get("decisions") or 0),
            "buy_signals_in_window": int(decisions.get("buy_signals") or 0),
            "closed_outcomes_in_window": profile["n"] if outcomes_ready else None,
            "sufficient_for_no_trade_analysis": bool(
                root_cause is not None and not root_cause.get("insufficient_evidence")
            ),
            "sufficient_for_profitability_analysis": bool(
                outcomes_ready and profile["n"] >= MIN_OUTCOMES_FOR_RULES
            ),
            "statistically_supported_findings": sum(
                1 for finding in profit_findings
                if finding.get("evidence_tier") == TIER_SUPPORTED
            ),
        }
        agent_rows.append(
            {
                "root_cause": root_cause,
                "recommendations": agent_recommendations,
                "evidence_status": evidence_status,
                "genome_identity": genome_identity,
                "inactivity": inactivity,
                "cold_normalization": cold_normalization,
                "economics": economic_case,
                "process": process,
                "agent_id": agent_id,
                "agent_number": agent.get("agent_number"),
                "lineage": agent.get("lineage"),
                "generation": agent.get("generation"),
                "execution_role": agent.get("execution_role"),
                "strategy_version_id": str(agent["strategy_version_id"]) if agent.get("strategy_version_id") else None,
                "genome_fingerprint": agent.get("genome_fingerprint"),
                "lifecycle_state": agent.get("lifecycle_state"),
                "execution_halted": bool(agent.get("execution_halted")),
                "net_equity_usd": agent.get("net_equity_usd"),
                "birth_capital_usd": agent.get("birth_capital_usd"),
                "entry_threshold": agent.get("entry_threshold"),
                "reachability_classification": (
                    (agent.get("reachability") or {}).get("classification")
                ),
                "evaluations": risk["evaluations"] if risk_ready else None,
                "buy_requests": risk["buy_requests"] if risk_ready else None,
                "approved_entries": risk["approved_entries"] if risk_ready else None,
                "rejected_entries": sum(risk["rejected_entry_reasons"].values()) if risk_ready else None,
                "submitted_buy_orders": sum(int(r.get("decisions_with_orders") or 0) for r in current_execution_rows) if execution_ready else None,
                "filled_buy_decisions": sum(int(r.get("decisions_with_fills") or 0) for r in current_execution_rows) if execution_ready else None,
                # The execution findings' own counts, so the issue probes can
                # verify the same condition that raised them.
                "approved_buy_decisions": sum(int(r.get("approved_buy_decisions") or 0) for r in current_execution_rows) if execution_ready else None,
                "missing_buy_orders": sum(int(r.get("missing_orders") or 0) for r in current_execution_rows) if execution_ready else None,
                "unfilled_buy_orders": sum(int(r.get("unfilled_orders") or 0) for r in current_execution_rows) if execution_ready else None,
                "recovery_min_notional_rejections": sum(
                    int(item.get("n") or 0)
                    for item in agent_risk_rows
                    if item.get("requested_action") == "buy"
                    and item.get("approved") is False
                    and item.get("reason") == "risk_policy_below_min_notional"
                ),
                "latest_recovery_min_notional_rejection_at": max(
                    (
                        item.get("last_at")
                        for item in agent_risk_rows
                        if item.get("requested_action") == "buy"
                        and item.get("approved") is False
                        and item.get("reason") == "risk_policy_below_min_notional"
                        and item.get("last_at") is not None
                    ),
                    default=None,
                ),
                "latest_approved_buy_at": max(
                    (
                        item.get("last_at")
                        for item in agent_risk_rows
                        if item.get("requested_action") == "buy"
                        and item.get("approved") is True
                        and item.get("last_at") is not None
                    ),
                    default=None,
                ),
                "top_rejection_reason": (
                    next(iter(risk["rejected_entry_reasons"]), None)
                    if risk_ready else None
                ),
                "max_score": decisions["max_score"],
                "vetoed_buys": decisions["vetoed_buys"],
                "outcomes": profile["n"] if outcomes_ready else None,
                "excluded_historical_outcomes": excluded_outcomes,
                "wins": profile["wins"] if outcomes_ready else None,
                "losses": profile["losses"] if outcomes_ready else None,
                "win_rate_pct": profile["win_rate_pct"] if outcomes_ready else None,
                "net_pnl_usd": profile["net_pnl_usd"] if outcomes_ready else None,
                "friction_usd": profile["friction_usd"] if outcomes_ready else None,
                "mean_net_return_pct": profile["mean_net_return_pct"] if outcomes_ready else None,
                "primary_issue": exec_primary or trade_primary or profit_primary,
            }
        )
        # Shared evidence-only diagnosis, also persisted in each Learning
        # Worker's autonomous Advisor heartbeat. No second rule engine.
        # Only current-strategy denials are actionable; old-genome audit
        # evidence must not diagnose the new agent.
        current_denials = [
            item for item in probation_by_agent.get(agent_id, [])
            if _matches_current_strategy(
                agent, item, genome_key="genome_fingerprint",
                version_key="strategy_version_id",
            )
        ]
        current_denials.sort(
            key=lambda item: item.get("created_at") or generated_at, reverse=True
        )
        # Every symbol must be resolved independently. A newer approved ETH
        # entry cannot hide a BTC denial, nor can a resolved newest denial
        # hide another unresolved symbol.
        unresolved_denials = []
        for item in current_denials:
            approved_on_symbol = [
                row.get("last_at")
                for row in agent_risk_rows
                if row.get("requested_action") == "buy"
                and row.get("approved") is True
                and row.get("symbol") == item.get("symbol")
                and row.get("last_at") is not None
            ]
            if (
                approved_on_symbol
                and item.get("created_at") is not None
                and max(approved_on_symbol) >= item["created_at"]
            ):
                continue
            unresolved_denials.append(item)
        latest_denial = unresolved_denials[0] if unresolved_denials else None
        # The existing summary source also carries symbol + current-strategy
        # identity. Use it when detailed sizing audits are unavailable, so a
        # later ETH approval cannot silently clear an unresolved BTC denial.
        unresolved_from_risk_summary = any(
            item.get("requested_action") == "buy"
            and item.get("approved") is False
            and item.get("reason") == "risk_policy_below_min_notional"
            and item.get("last_at") is not None
            and not any(
                approved.get("requested_action") == "buy"
                and approved.get("approved") is True
                and approved.get("symbol") == item.get("symbol")
                and approved.get("last_at") is not None
                and approved["last_at"] >= item["last_at"]
                for approved in agent_risk_rows
            )
            for item in agent_risk_rows
        )
        if risk_ready:
            agent_rows[-1]["probation_recovery_unresolved"] = (
                bool(latest_denial) or unresolved_from_risk_summary
            )
        recovery_plan = plan_probation_recovery(
            agent=agent,
            rejection=latest_denial if risk_ready and
                (sections.get("probation_rejections") or {}).get("available", False)
                else None,
            positions=(
                positions_by_agent.get(agent_id, [])
                if (sections.get("open_positions") or {}).get("available", False)
                else None
            ),
            now=generated_at,
        )
        agent_rows[-1]["self_diagnosis"] = build_agent_self_diagnosis(
            agent=agent,
            row=agent_rows[-1],
            risk=risk if risk_ready else None,
            root_cause=root_cause,
            inactivity=inactivity,
            learning_analyses=evidence.get("learning_analyses"),
            recovery_plan=recovery_plan,
            source_status={
                "risk_evaluations": bool(risk_ready),
                "decisions": bool(decisions_ready),
                "outcomes": bool(outcomes_ready),
                "inactivity_periods": bool(inactivity_ready),
                "learning_analyses": bool((sections.get("learning_analyses") or {}).get("available", evidence.get("learning_analyses") is not None)),
            },
        )

    if outcomes_ready:
        findings.extend(
            _learning_findings(
                agents=agents,
                outcomes=outcomes,
                analyses=evidence.get("learning_analyses"),
                settings=settings,
            )
        )
    findings.extend(_champion_findings(evidence.get("champion_health")))
    findings.extend(
        _pipeline_findings(
            evidence.get("challenger_states"),
            evidence.get("promotion_decisions"),
        )
    )
    findings.extend(_research_findings(evidence.get("research_recommendations")))
    findings.extend(_research_analysis_findings(evidence.get("research_strategy_analyses")))
    findings.extend(
        _autonomy_findings(
            settings,
            evidence.get("autonomy_last_run"),
            generated_at,
            bool((sections.get("autonomy_runs") or {}).get("available")),
        )
    )
    findings.extend(
        _hypothesis_followup_findings(
            hypothesis_outcomes if (sections.get("hypothesis_outcomes") or {}).get("available") else None,
            evidence.get("validation_runs") if (sections.get("validation_runs") or {}).get("available") else None,
            settings,
        )
    )

    findings.sort(key=_sort_key)
    counts = Counter(finding["severity"] for finding in findings)
    incomplete = any(
        not section.get("available", False) for section in sections.values()
    )
    if counts[CRITICAL]:
        status = STATUS_CRITICAL
    elif incomplete:
        status = STATUS_INCOMPLETE
    elif counts[WARNING]:
        status = STATUS_ATTENTION
    else:
        status = STATUS_OK

    fingerprint_source = {
        key: value
        for key, value in evidence.items()
        if key != "generated_at"
    }
    # Sliding-window clock timestamps are not source evidence; otherwise
    # identical data receives a different fingerprint on every poll.
    fingerprint_source["window"] = {
        key: value for key, value in window.items()
        if key not in {"decision_since", "outcome_since"}
    }

    trading_agents = sum(1 for row in agent_rows if (row["approved_entries"] or 0) > 0)
    profitable_agents = sum(
        1
        for row in agent_rows
        if row["outcomes"] is not None and row["outcomes"] > 0
        and (_d(row["net_pnl_usd"]) or Decimal("0")) > 0
    )
    total_net = sum(
        (_d(row["net_pnl_usd"]) or Decimal("0") for row in agent_rows),
        Decimal("0"),
    )
    total_friction = sum(
        (_d(row["friction_usd"]) or Decimal("0") for row in agent_rows),
        Decimal("0"),
    )

    return to_json_compatible(
        {
            "version": ADVISOR_VERSION,
            "generated_at": generated_at,
            "window": window,
            "status": status,
            "headline": _headline(findings, status),
            "summary": {
                "critical": counts[CRITICAL],
                "warning": counts[WARNING],
                "info": counts[INFO],
                "agents_total": len(agent_rows),
                "agents_with_entries": trading_agents if risk_ready else None,
                "agents_profitable": profitable_agents,
                "agents_with_buy_fills": sum(1 for row in agent_rows if (row["filled_buy_decisions"] or 0) > 0) if execution_ready else None,
                "closed_outcomes": (
                    sum(row["outcomes"] for row in agent_rows)
                    if outcomes_ready else None
                ),
                "excluded_historical_outcomes": (
                    sum(row["excluded_historical_outcomes"] for row in agent_rows)
                    if outcomes_ready else None
                ),
                "net_pnl_usd": total_net if outcomes_ready else None,
                "friction_usd": total_friction if outcomes_ready else None,
                "break_even_move_pct": break_even,
            },
            "findings": findings,
            "agents": agent_rows,
            "recommendations": all_recommendations,
            "hypothesis_outcomes": hypothesis_outcomes,
            # Research strategies by market regime, tail risk and liquidity
            # stress (development blocks only, never the holdout).
            "research_strategy_analyses": evidence.get("research_strategy_analyses"),
            "autonomy": _autonomy_status(
                settings, hypothesis_outcomes, agent_rows,
                last_run=evidence.get("autonomy_last_run"),
            ),
            "ai_synthesis": evidence.get("ai_synthesis"),
            "evidence_sections": sections,
            "evidence_fingerprint": canonical_fingerprint(fingerprint_source),
            "authority": AUTHORITY,
            "limitations": LIMITATIONS,
        }
    )


__all__ = [
    "ADVISOR_VERSION",
    "AUTHORITY",
    "build_agent_advisor_report",
]
