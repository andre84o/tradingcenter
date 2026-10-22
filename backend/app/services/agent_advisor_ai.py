"""Optional AI synthesis for the Strategy Advisor (v2).

The deterministic report stays the source of truth. The model is asked only
to explain the findings in plain language and to rank the recommendations
the deterministic layer already produced. Its answer is validated against
the report: every referenced recommendation or agent id must exist, unknown
ids are dropped and recorded, and the text is stored next to the evidence
it refers to. The synthesis has no execution, genome, Risk Guard, candidate
or promotion authority, and one unchanged situation costs one provider call
because results are cached by a semantic fingerprint of the report.
"""

from __future__ import annotations

from decimal import Decimal
from math import isfinite
from typing import Any

from app.ai.providers import ProviderResult
from app.services.intelligence import parse_json_object
from app.services.knowledge_bank import canonical_fingerprint, to_json_compatible


SYNTHESIS_VERSION = "agent-advisor-ai-synthesis-v4"
AI_ROLE = "advisor"
AI_USAGE_PURPOSE = "agent_advisor:synthesis"
MAX_TEXT_CHARS = 1200
MAX_CAVEATS = 6

SYSTEM_INSTRUCTION = (
    "You are the explanation layer of TradingCenter's Strategy Advisor. "
    "You receive a deterministic diagnostic report about PAPER trading "
    "agents. The report's numbers, findings and recommendations are facts "
    "you may explain and prioritise but never alter, extend or contradict. "
    "Do not invent evidence, numbers, parameters or recommendations. "
    "Reference recommendations only by the exact ids given. "
    "You have no authority: you cannot change strategies, thresholds, risk "
    "settings, PAPER or LIVE trading, and you must say so if asked. "
    "Write for an operator who knows trading but has not read the code. "
    "Return JSON only, no prose outside the JSON."
)

OUTPUT_SCHEMA_TEXT = """{
  "headline": {"sv": "...", "en": "..."},
  "flow_summary": {"sv": "...", "en": "..."},
  "agents": [
    {"agent_id": "<id from report>",
     "finding_ids": ["<finding id from report the explanation rests on>"],
     "explanation": {"sv": "...", "en": "..."},
     "caveats": [{"sv": "...", "en": "..."}]}
  ],
  "priorities": [
    {"recommendation_id": "<id from report>", "rank": 1,
     "reason": {"sv": "...", "en": "..."}}
  ]
}"""


class AdvisorSynthesisError(RuntimeError):
    pass


# Tiers that may carry a "proven/verified" wording. Everything else is a
# pattern or a hypothesis and must not be presented as established fact.
_ESTABLISHED_TIERS = frozenset({"deterministic", "statistically_supported"})
_CERTAINTY_WORDS = (
    "proven",
    "proves",
    "verified",
    "confirmed",
    "statistically significant",
    "definitely",
    "certainly",
    "bevisad",
    "bevisat",
    "bevisar",
    "verifierad",
    "verifierat",
    "bekräftad",
    "bekräftat",
    "statistiskt signifikant",
    "definitivt",
)


# ---------------------------------------------------------------------------
# Semantic fingerprint and prompt
# ---------------------------------------------------------------------------


def _material_number(value: Any) -> float | None:
    """Ignore insignificant precision without masking new trade outcomes."""
    try:
        number = float(value)
    except (TypeError, ValueError, OverflowError):
        return None
    return round(number, 2) if isfinite(number) else None


def _as_float(value: Any) -> float | None:
    try:
        number = float(value)
    except (TypeError, ValueError, OverflowError):
        return None
    return number if isfinite(number) else None


def _count_bucket(value: Any) -> str | None:
    """Rolling-window decision counts drift every minute; bucket them.

    Observed in production (2026-10-20): the fingerprint changed three
    times in a few hours with no closed trade, which would have made the
    daily synthesis pay every day and hidden the last explanation. Only
    order-of-magnitude changes are diagnostic.
    """

    number = _as_float(value)
    if number is None:
        return None
    if number <= 0:
        return "0"
    for edge, label in ((5, "1-4"), (20, "5-19"), (100, "20-99")):
        if number < edge:
            return label
    return "100+"


def _money_bucket(value: Any) -> float | None:
    number = _as_float(value)
    return None if number is None else float(round(number))


def _pct_bucket(value: Any, step: float = 5.0) -> float | None:
    number = _as_float(value)
    return None if number is None else round(number / step) * step


def _score_bucket(value: Any, step: float = 0.1) -> float | None:
    number = _as_float(value)
    return None if number is None else round(round(number / step) * step, 2)


def semantic_fingerprint(report: dict[str, Any]) -> str:
    """Stable across routine HOLD polls; invalidated by material new evidence.

    Blockers, safety-gate states, closed-trade economics and proposal details
    must change the key even if the diagnosis has the same classification.
    """
    findings = sorted(
        (
            str(finding.get("id")),
            str(finding.get("severity")),
            str(finding.get("evidence_tier")),
        )
        for finding in report.get("findings") or []
    )
    agents = []
    for agent in report.get("agents") or []:
        root = agent.get("root_cause") or {}
        normalization = root.get("normalization") or {}
        gate = normalization.get("required_component_gate_under_v2") or {}
        recs = sorted(
            (
                str(rec.get("id")),
                str(rec.get("evidence_tier")),
                str((rec.get("validation") or {}).get("status")),
                tuple(sorted(str(value) for value in
                             ((rec.get("validation") or {}).get("blockers") or []))),
                tuple(str(value) for value in
                      ((rec.get("proposed_change") or {}).get("candidate_values") or [])),
            )
            for rec in agent.get("recommendations") or []
        )
        agents.append(
            (
                str(agent.get("agent_id")),
                str(root.get("classification")),
                str(root.get("confidence")),
                tuple(sorted(str(value) for value in root.get("blockers") or [])),
                str(normalization.get("live_policy")),
                str(gate.get("passed")),
                tuple(sorted(str(value) for value in
                             gate.get("missing_required_components") or [])),
                agent.get("outcomes"),
                _count_bucket(agent.get("buy_requests")),
                _count_bucket(agent.get("approved_entries")),
                _money_bucket(agent.get("net_pnl_usd")),
                _money_bucket(agent.get("friction_usd")),
                _pct_bucket(agent.get("win_rate_pct")),
                _score_bucket(agent.get("max_score")),
                tuple(recs),
            )
        )
    return canonical_fingerprint(
        {
            "synthesis_version": SYNTHESIS_VERSION,
            "advisor_version": report.get("version"),
            "status": report.get("status"),
            "findings": findings,
            "agents": sorted(agents),
        }
    )


def _compact_finding(finding: dict[str, Any]) -> dict[str, Any]:
    return {
        "id": finding.get("id"),
        "agent_id": (finding.get("scope") or {}).get("agent_id"),
        "severity": finding.get("severity"),
        "category": finding.get("category"),
        "evidence_tier": finding.get("evidence_tier"),
        "title": (finding.get("title") or {}).get("en"),
        "detail": (finding.get("detail") or {}).get("en"),
        "action": (finding.get("action") or {}).get("en"),
    }


def _compact_recommendation(rec: dict[str, Any]) -> dict[str, Any]:
    validation = rec.get("validation") or {}
    return {
        "id": rec.get("id"),
        "agent_id": rec.get("agent_id"),
        "code": rec.get("code"),
        "problem_domain": rec.get("problem_domain"),
        "root_cause_code": rec.get("root_cause_code"),
        "evidence_tier": rec.get("evidence_tier"),
        "title": (rec.get("title") or {}).get("en"),
        "rationale": (rec.get("rationale") or {}).get("en"),
        "expected_effect": {
            "kind": (rec.get("expected_effect") or {}).get("kind"),
            "estimate": (rec.get("expected_effect") or {}).get("estimate"),
            "unit": (rec.get("expected_effect") or {}).get("unit"),
        },
        "uncertainty": (rec.get("uncertainty") or {}).get("level"),
        "proposed_change": rec.get("proposed_change"),
        "validation": {
            "mechanism": validation.get("mechanism"),
            "status": validation.get("status"),
            "blockers": validation.get("blockers"),
        },
    }


def build_synthesis_prompt(report: dict[str, Any]) -> str:
    agents = []
    for agent in report.get("agents") or []:
        root_cause = agent.get("root_cause") or {}
        agents.append(
            {
                "agent_id": agent.get("agent_id"),
                "label": f"#{agent.get('agent_number')} {agent.get('lineage')}",
                "primary_issue": agent.get("primary_issue"),
                "root_cause": {
                    "classification": root_cause.get("classification"),
                    "confidence": root_cause.get("confidence"),
                    "summary": (root_cause.get("summary") or {}).get("en"),
                    "blockers": root_cause.get("blockers"),
                },
                "evidence_status": agent.get("evidence_status"),
                "window_stats": {
                    key: agent.get(key)
                    for key in (
                        "evaluations",
                        "buy_requests",
                        "approved_entries",
                        "outcomes",
                        "win_rate_pct",
                        "net_pnl_usd",
                        "friction_usd",
                    )
                },
                "recommendation_ids": [
                    rec.get("id") for rec in agent.get("recommendations") or []
                ],
            }
        )
    payload = {
        "advisor_version": report.get("version"),
        "status": report.get("status"),
        "headline": (report.get("headline") or {}).get("en"),
        "summary": report.get("summary"),
        "findings": [_compact_finding(f) for f in report.get("findings") or []],
        "agents": agents,
        "recommendations": [
            _compact_recommendation(rec)
            for rec in report.get("recommendations") or []
        ],
        "limitations": [item.get("en") for item in report.get("limitations") or []],
    }
    import json

    return (
        "Deterministic advisor report (JSON):\n"
        + json.dumps(to_json_compatible(payload), ensure_ascii=False, separators=(",", ":"))
        + "\n\nTask: explain, per agent, why it does not trade or does not make "
        "money in plain language, and rank ALL recommendation ids from most to "
        "least worth testing first, with a one-sentence reason each. Avoid "
        "quoting volatile evaluation/HOLD counts because the analysis is "
        "cached while routine decisions continue. Prefer "
        "recommendations whose evidence_tier is statistically_supported or "
        "deterministic and whose validation has no blockers. Be explicit when "
        "evidence is insufficient. Write every text in both Swedish (sv) and "
        "English (en). Use only ids that appear in the report. For every agent "
        "list in finding_ids the ids of the findings your explanation rests on "
        "(that agent's or system findings). Never call something proven or "
        "verified unless its evidence_tier is deterministic or "
        "statistically_supported. Be brief: each "
        "explanation at most two sentences, each caveat and each reason one "
        "short sentence, at most three caveats per agent, and no repetition "
        "between agents.\n"
        "Return exactly this JSON shape:\n" + OUTPUT_SCHEMA_TEXT
    )


# ---------------------------------------------------------------------------
# Validation
# ---------------------------------------------------------------------------


def _clean_text(value: Any) -> dict[str, str] | None:
    if not isinstance(value, dict):
        return None
    sv = str(value.get("sv") or "").strip()[:MAX_TEXT_CHARS]
    en = str(value.get("en") or "").strip()[:MAX_TEXT_CHARS]
    if not sv and not en:
        return None
    return {"sv": sv or en, "en": en or sv}


def validate_synthesis(
    parsed: dict[str, Any],
    report: dict[str, Any],
) -> tuple[dict[str, Any], dict[str, Any]]:
    """Keep only text that references ids present in the report."""

    known_agents = {str(agent.get("agent_id")) for agent in report.get("agents") or []}
    known_recs = {str(rec.get("id")) for rec in report.get("recommendations") or []}
    findings_by_id = {
        str(finding.get("id")): finding for finding in report.get("findings") or []
    }
    dropped_agents: list[str] = []
    dropped_recs: list[str] = []
    dropped_findings: list[str] = []
    ungrounded_agents: list[str] = []
    overclaiming_agents: list[str] = []

    agents_out = []
    seen_agents: set[str] = set()
    for item in parsed.get("agents") or []:
        if not isinstance(item, dict):
            continue
        agent_id = str(item.get("agent_id") or "")
        if agent_id not in known_agents or agent_id in seen_agents:
            dropped_agents.append(agent_id)
            continue
        explanation = _clean_text(item.get("explanation"))
        if explanation is None:
            continue
        caveats = [
            cleaned
            for raw in (item.get("caveats") or [])[:MAX_CAVEATS]
            if (cleaned := _clean_text(raw)) is not None
        ]
        cited: list[str] = []
        for raw_id in item.get("finding_ids") or []:
            finding_id = str(raw_id or "")
            finding = findings_by_id.get(finding_id)
            scope = (finding or {}).get("scope") or {}
            # A citation must exist and concern this agent or the system.
            if finding is None or (
                scope.get("type") == "agent" and str(scope.get("agent_id")) != agent_id
            ):
                dropped_findings.append(finding_id)
                continue
            if finding_id not in cited:
                cited.append(finding_id)
        grounded = bool(cited)
        if not grounded:
            ungrounded_agents.append(agent_id)
        text = f"{explanation['sv']} {explanation['en']}".lower()
        established = any(
            str(findings_by_id[fid].get("evidence_tier") or "deterministic")
            in _ESTABLISHED_TIERS
            for fid in cited
        )
        unsupported_certainty = (
            any(word in text for word in _CERTAINTY_WORDS) and not established
        )
        if unsupported_certainty:
            overclaiming_agents.append(agent_id)
        seen_agents.add(agent_id)
        agents_out.append(
            {
                "agent_id": agent_id,
                "explanation": explanation,
                "caveats": caveats,
                "cited_finding_ids": cited,
                "grounded": grounded,
                "unsupported_certainty": unsupported_certainty,
            }
        )

    priorities_out = []
    seen_recs: set[str] = set()
    for item in parsed.get("priorities") or []:
        if not isinstance(item, dict):
            continue
        rec_id = str(item.get("recommendation_id") or "")
        if rec_id not in known_recs or rec_id in seen_recs:
            dropped_recs.append(rec_id)
            continue
        seen_recs.add(rec_id)
        priorities_out.append(
            {
                "recommendation_id": rec_id,
                "rank": len(priorities_out) + 1,
                "reason": _clean_text(item.get("reason")) or {"sv": "", "en": ""},
            }
        )
    missing_recs = sorted(known_recs - seen_recs)

    headline = _clean_text(parsed.get("headline"))
    flow_summary = _clean_text(parsed.get("flow_summary"))
    if headline is None:
        raise AdvisorSynthesisError("synthesis has no headline")

    synthesis = {
        "version": SYNTHESIS_VERSION,
        "headline": headline,
        "flow_summary": flow_summary,
        "agents": agents_out,
        "priorities": priorities_out,
        "authority": {
            "explanation_only": True,
            "execution_authority": False,
            "genome_mutation": False,
            "candidate_creation": False,
            "promotion_authority": False,
        },
    }
    validation = {
        "dropped_unknown_agent_ids": dropped_agents,
        "dropped_unknown_recommendation_ids": dropped_recs,
        "dropped_finding_citations": dropped_findings,
        "agents_without_cited_findings": ungrounded_agents,
        "agents_with_unsupported_certainty": overclaiming_agents,
        "recommendations_not_ranked": missing_recs,
        "agents_explained": len(agents_out),
        "recommendations_ranked": len(priorities_out),
    }
    return synthesis, validation


# ---------------------------------------------------------------------------
# Orchestration
# ---------------------------------------------------------------------------


async def synthesize_advisor_report(
    *,
    report: dict[str, Any],
    providers: Any,
    repository: Any,
    force_refresh: bool = False,
) -> dict[str, Any]:
    """Return a cached or freshly generated synthesis for ``report``."""

    fingerprint = semantic_fingerprint(report)
    if not force_refresh:
        cached = await repository.get_ai_synthesis(semantic_fingerprint=fingerprint)
        if cached is not None:
            return {**cached, "cached": True}

    prompt = build_synthesis_prompt(report)
    result: ProviderResult = await providers.call(
        role=AI_ROLE,
        system=SYSTEM_INSTRUCTION,
        prompt=prompt,
    )
    await repository.record_ai_usage(result=result, purpose=AI_USAGE_PURPOSE)
    if result.finish_reason in {"max_tokens", "length"}:
        raise AdvisorSynthesisError("synthesis output hit the provider token limit")
    if result.finish_reason == "refusal":
        raise AdvisorSynthesisError("provider declined the synthesis request")
    try:
        parsed = parse_json_object(result.text)
    except Exception as exc:
        raise AdvisorSynthesisError(f"synthesis returned invalid JSON: {exc}") from exc
    synthesis, validation = validate_synthesis(parsed, report)
    saved = await repository.save_ai_synthesis(
        advisor_version=str(report.get("version")),
        synthesis_version=SYNTHESIS_VERSION,
        semantic_fingerprint=fingerprint,
        report_fingerprint=str(report.get("evidence_fingerprint")),
        result=result,
        synthesis=synthesis,
        validation=validation,
    )
    return {**saved, "cached": False}


def synthesis_cost(result: ProviderResult) -> Decimal:
    return Decimal(str(result.estimated_cost_usd))


__all__ = [
    "AI_ROLE",
    "AI_USAGE_PURPOSE",
    "SYNTHESIS_VERSION",
    "AdvisorSynthesisError",
    "build_synthesis_prompt",
    "semantic_fingerprint",
    "synthesize_advisor_report",
    "validate_synthesis",
]
