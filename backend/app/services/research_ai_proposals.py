"""AI proposals for research tests (Test-Robot, Research Hub).

Research Validation v2 (validation batches): after a whole batch finished
(generation 0: every block; generation 1+: the development blocks) the
robot makes ONE ``research_proposal`` call with the development blocks'
results only (``research_validation_batches.analysis_payload``: per block
and together, trades, net result, fees and slippage, drawdown, window
Sharpe, regimes, the parent comparison and the versions already tested).
The answer explains why the strategy works or fails and may contain
several separate changes; each is validated
(``research_validation_batches.validate_proposals``) and stored as its own
row (``batch_id``, ``proposal_index``, migration 103). An approved change
becomes a new generation batch; a declined one is kept as declined. No
proposal counts as an improvement before its generation was compared with
the parent on the same blocks.

Legacy step entries (below): one proposal after a rejected or no-trade test.

When a queued research test is rejected or makes no trades, the research
orchestrator asks the ``research_proposal`` AI role (DeepSeek Flash) to
explain the problem and to propose exactly one allow-listed parameter change
(app.services.research_parameter_overrides). The answer is stored in the
queue entry (``ai_proposal``) and in ``research_ai_proposals`` (migration
093), where the Research Hub shows it. Only after the operator approves it
is a rerun queued: for a profile entry on the profile's next test step
(app.services.research_test_profiles), for a free-form operator entry on the
next unused period of the same length. Nothing here changes a frozen spec, a
candidate, PAPER or LIVE.
"""

from __future__ import annotations

import json
from contextlib import asynccontextmanager
from datetime import date, timedelta
from decimal import Decimal
from typing import Any, AsyncIterator
from uuid import UUID

from psycopg import AsyncConnection
from psycopg.rows import dict_row
from psycopg.types.json import Jsonb

from app.config import get_settings
from app.services.backtest_fees import research_cost_text
from app.services.research_explain import _record_usage, answer_json
from app.services.research_parameter_overrides import (
    ALLOWED_PARAMETERS,
    ParameterOverrideError,
    apply_overrides,
    normalize_overrides,
)

PROPOSAL_ROLE = "research_proposal"
AI_USAGE_PURPOSE = "research:proposal"
PROPOSAL_VERSION = "research-ai-proposal-v2"
MAX_DATA_CHARS = 8000

SYSTEM_PROMPT = (
    "Du analyserar historiska strategitester för en utvecklare. Svara på "
    "svenska, kort och konkret, och hitta inte på siffror som inte finns i "
    "datan. Svara som ett JSON-objekt: "
    '{"forklaring": "<vad problemet är>", "parameter": "<ett namn ur '
    'listan>", "nytt_varde": <tal>}.'
)
# The operator's wording (2026-10-21). The list names the allow-listed
# parameters in plain Swedish; "tillatna_parametrar" in [DATA] maps them to
# the exact names, current values and bounds this strategy has.
PARAMETER_LIST = (
    "stoppavstånd min/max, stoppbuffert, ATR-stopp, trail-ATR, "
    "trail-aktivering, maxhålltid, volymtröskel"
)
PROMPT_TEMPLATE = (
    "Du är en trading-expert. Här är resultatet: {data}. Förklara på enkel "
    "svenska vad problemet är. Föreslå EN parameter att ändra (t.ex. "
    "stop-loss) och ett nytt värde. Välj parametern från denna lista: "
    "[" + PARAMETER_LIST + "]. Använd parameterns exakta namn ur "
    "\"tillatna_parametrar\" och ett nytt värde inom dess gränser."
)


class ResearchProposalError(RuntimeError):
    pass


BATCH_PROPOSAL_VERSION = "research-batch-proposal-v2"
BATCH_SYSTEM_PROMPT = (
    "Du analyserar en avslutad historisk valideringskörning av en "
    "tradingstrategi för en utvecklare. Svara på svenska, kort och konkret. "
    "Använd bara siffror som finns i datan. För få affärer eller saknad data "
    "är otillräcklig evidens, inte bevis för att strategin är olönsam. En "
    "analys med status insufficient_evidence eller unavailable får inte "
    "användas som stöd, och ett gynnsamt CVaR betyder aldrig att strategin "
    "är säker. Svara som ett JSON-objekt: "
    '{"forklaring": "<varför strategin fungerar eller misslyckas>", '
    '"risker": [{"risk": "<identifierad risk, med stöd i datan>", '
    '"analys": "<risk|likviditet|regim|resultat>"}], '
    '"forslag": [{"parameter": "<ett namn ur listan>", "nytt_varde": <tal>, '
    '"motivering": "<varför, med stöd i datan>", '
    '"analyser": ["<risk|likviditet|regim|resultat>"]}]}. '
    "Listorna får vara tomma om underlaget inte stöder något."
)
BATCH_PROMPT_TEMPLATE = (
    "Här är resultatet av utvecklings- och valideringsblocken (holdout-"
    "perioden är låst och ingår inte): {data}. Förklara varför strategin "
    "fungerar eller misslyckas, per block och sammantaget: affärer, "
    "nettoresultat, avgifter och slippage, drawdown, riskjusterad avkastning "
    "och marknadsregimer. \"analyses\" innehåller tre deterministiska "
    "analyser av samma block: risk (historisk VaR/CVaR 95 % på dagliga "
    "avkastningar efter kostnader), likviditet (samma affärer med bredare "
    "spread, högre slippage och avgifter och tunnare marknad) och regim "
    "(resultat per marknadsregim vid beslutstillfället, med evidensklass). "
    "Lista de risker du ser. Föreslå högst {max_count} separata, motiverade "
    "ändringar, var och en EN parameter ur \"allowed_parameters\" med ett "
    "nytt värde inom dess gränser, och ange i \"analyser\" vilka analyser "
    "förslaget bygger på. Upprepa inte en version ur "
    "\"already_tested_or_proposed\" och föreslå inget som inte ändrar något."
)

# The analyses an AI answer may cite (Swedish answer word -> key).
ANALYSIS_NAMES = {
    "risk": "risk",
    "cvar": "risk",
    "likviditet": "liquidity_stress",
    "liquidity": "liquidity_stress",
    "liquidity_stress": "liquidity_stress",
    "regim": "regime",
    "regime": "regime",
    "resultat": "results",
    "results": "results",
}
MAX_RISKS = 5


def _analysis_names(raw: Any) -> list[str]:
    values = raw if isinstance(raw, list) else [raw] if isinstance(raw, str) else []
    out: list[str] = []
    for value in values:
        name = ANALYSIS_NAMES.get(str(value or "").strip().lower())
        if name and name not in out:
            out.append(name)
    return out


def ground_citations(
    answer: dict[str, Any],
    usable: set[str],
) -> dict[str, Any]:
    """Keep only citations of analyses with sufficient evidence (``usable``,
    from ``research_risk_analysis.usable_analyses``); a dropped citation is
    recorded, so an insufficient analysis never backs a proposal or a risk."""
    usable = set(usable) | {"results"}
    proposals = []
    for item in answer.get("proposals") or []:
        cited = list(item.get("analyses_used") or [])
        proposals.append({
            **item,
            "analyses_used": [n for n in cited if n in usable],
            "unsupported_analyses": [n for n in cited if n not in usable],
        })
    risks = []
    for item in answer.get("risks") or []:
        name = item.get("analysis")
        risks.append({**item, "grounded": name is None or name in usable})
    return {**answer, "proposals": proposals, "risks": risks}


def batch_prompt_parameters(genome: dict[str, Any]) -> dict[str, Any]:
    """The allow-listed parameters of the tested version, with bounds."""
    from app.services.research_parameter_overrides import current_values

    return {
        name: {
            "description": ALLOWED_PARAMETERS[name][0],
            "current": format(value.normalize(), "f"),
            "min": format(ALLOWED_PARAMETERS[name][1], "f"),
            "max": format(ALLOWED_PARAMETERS[name][2], "f"),
        }
        for name, value in sorted(current_values(genome).items())
    }


def parse_batch_answer(raw: Any) -> dict[str, Any]:
    """The explanation and the raw changes of a batch analysis answer. An
    answer that is not a JSON object (cut off, or not JSON mode) fails
    closed instead of being shown as raw text."""
    payload = answer_json(raw)
    if payload is None:
        raise ResearchProposalError(
            "AI answer is not a complete JSON object (cut off?)"
        )
    explanation = str(payload.get("forklaring") or "").strip()
    if not explanation:
        raise ResearchProposalError("AI returned an empty analysis")
    changes = payload.get("forslag")
    proposals = []
    for item in changes if isinstance(changes, list) else []:
        if isinstance(item, dict):
            proposals.append({
                "parameter": item.get("parameter"),
                "value": item.get("nytt_varde"),
                "rationale": str(item.get("motivering") or "").strip(),
                "analyses_used": _analysis_names(item.get("analyser")),
            })
    risks = []
    raw_risks = payload.get("risker")
    for item in (raw_risks if isinstance(raw_risks, list) else [])[:MAX_RISKS]:
        text = str((item or {}).get("risk") if isinstance(item, dict) else item or "").strip()
        if text:
            names = _analysis_names((item or {}).get("analys")) if isinstance(item, dict) else []
            risks.append({"risk": text[:400], "analysis": names[0] if names else None})
    return {"explanation": explanation[:4000], "proposals": proposals, "risks": risks}


async def analyze_batch(
    *,
    payload: dict[str, Any],
    providers: Any,
    database_url: str | None,
    max_count: int,
) -> dict[str, Any]:
    """One research_proposal call for a finished batch; cost in ai_usage."""
    data = json.dumps(payload, ensure_ascii=False, default=str, sort_keys=True)[: MAX_DATA_CHARS * 2]
    answer = await providers.call(
        role=PROPOSAL_ROLE,
        system=BATCH_SYSTEM_PROMPT,
        prompt=BATCH_PROMPT_TEMPLATE.format(data=data, max_count=max_count),
    )
    if database_url:
        await _record_usage(database_url, answer, AI_USAGE_PURPOSE)
    if getattr(answer, "finish_reason", None) == "length":
        raise ResearchProposalError(
            "AI answer was cut off at the output limit (finish_reason=length)"
        )
    return {
        "version": BATCH_PROPOSAL_VERSION,
        **parse_batch_answer(answer.text),
        "provider": answer.provider,
        "model": answer.model,
        "input_tokens": int(answer.input_tokens),
        "output_tokens": int(answer.output_tokens),
        "estimated_cost_usd": str(answer.estimated_cost_usd),
    }


def needs_proposal(status: str, result: dict[str, Any]) -> bool:
    """A rejected test, or one that made no trades on any symbol."""
    if status == "rejected":
        return True
    per_symbol = result.get("per_symbol") or {}
    trades = [int((m or {}).get("trade_count") or 0) for m in per_symbol.values()]
    return bool(per_symbol) and sum(trades) == 0


def proposal_payload(
    entry: dict[str, Any],
    result: dict[str, Any],
    genome: dict[str, Any],
    diagnosis: dict[str, Any] | None,
) -> dict[str, Any]:
    from app.services.research_parameter_overrides import current_values

    values = current_values(genome)
    return {
        "strategi": entry["strategy_family"],
        "spec": entry["spec_version"],
        "period": entry["test_period"],
        **({"teststeg": entry["step"]} if entry.get("profile") else {}),
        "symboler": entry["symbols"],
        "kostnader": research_cost_text(get_settings()),
        "resultat": {
            "kandidatstatus": result.get("candidate_status"),
            "avvisningsorsak": result.get("rejection_reason"),
            "bevisniva": (result.get("evidence_level") or {}).get("evidence_level"),
            "per_symbol": result.get("per_symbol"),
            "alla_regler_uppfyllda": result.get("all_rules_pass_count"),
        },
        "regelpassage": [
            {k: row.get(k) for k in ("symbol", "rule_pass_rate", "all_rules_pass_count")}
            for row in (diagnosis or {}).get("rule_pass_rates") or []
        ][:4],
        "tillatna_parametrar": {
            name: {
                "beskrivning": ALLOWED_PARAMETERS[name][0],
                "nuvarande": format(value.normalize(), "f"),
                "min": format(ALLOWED_PARAMETERS[name][1], "f"),
                "max": format(ALLOWED_PARAMETERS[name][2], "f"),
            }
            for name, value in sorted(values.items())
        },
    }


def parse_proposal(raw: Any, genome: dict[str, Any]) -> dict[str, Any]:
    """Explanation plus a validated single change, or status ``invalid``."""
    from app.services.research_parameter_overrides import current_values

    payload = answer_json(raw) or {}
    explanation = str(payload.get("forklaring") or "").strip() or str(raw or "").strip()
    if not explanation:
        raise ResearchProposalError("AI returned an empty proposal")
    parameter = payload.get("parameter")
    value = payload.get("nytt_varde")
    try:
        normalized = normalize_overrides({parameter: value})
        apply_overrides(genome, normalized)
    except (ParameterOverrideError, TypeError) as exc:
        return {
            "status": "invalid",
            "explanation": explanation,
            "invalid_reason": str(exc),
            "parameter": parameter if isinstance(parameter, str) else None,
            "proposed_value": None,
            "current_value": None,
        }
    current = current_values(genome).get(parameter)
    return {
        "status": "proposed",
        "explanation": explanation,
        "parameter": parameter,
        "proposed_value": normalized[parameter],
        "current_value": None if current is None else format(current.normalize(), "f"),
    }


async def propose(
    *,
    entry: dict[str, Any],
    result: dict[str, Any],
    genome: dict[str, Any],
    diagnosis: dict[str, Any] | None,
    providers: Any,
    database_url: str | None,
) -> dict[str, Any]:
    """One research_proposal call; the cost is recorded in ai_usage."""
    data = json.dumps(
        proposal_payload(entry, result, genome, diagnosis),
        ensure_ascii=False, default=str, sort_keys=True,
    )[:MAX_DATA_CHARS]
    answer = await providers.call(
        role=PROPOSAL_ROLE,
        system=SYSTEM_PROMPT,
        prompt=PROMPT_TEMPLATE.format(data=data),
    )
    if database_url:
        await _record_usage(database_url, answer, AI_USAGE_PURPOSE)
    return {
        "version": PROPOSAL_VERSION,
        **parse_proposal(answer.text, genome),
        "provider": answer.provider,
        "model": answer.model,
        "input_tokens": int(answer.input_tokens),
        "output_tokens": int(answer.output_tokens),
        "estimated_cost_usd": str(answer.estimated_cost_usd),
    }


def next_period(start: str, end: str, *, today: date) -> tuple[dict[str, str], bool]:
    """The next unused period of the same length, ending before ``today``.

    Returns the period and whether the old one had to be reused because the
    next one is not complete yet.
    """
    first, last = date.fromisoformat(start), date.fromisoformat(end)
    length = last - first
    new_start = last + timedelta(days=1)
    new_end = new_start + length
    if new_end >= today:
        return {"start": start, "end": end}, True
    return {"start": new_start.isoformat(), "end": new_end.isoformat()}, False


def rerun_entry_id(parent_id: str, existing: set[str]) -> str:
    base = f"{parent_id[:70]}-ai"
    for n in range(1, 1000):
        candidate = f"{base}{n}"
        if candidate not in existing:
            return candidate
    raise ResearchProposalError("no free rerun entry id")


class PostgresResearchProposalRepository:
    def __init__(self, *, database_url: str) -> None:
        if not database_url:
            raise ValueError("DATABASE_URL is required for research proposals")
        self.database_url = database_url

    @asynccontextmanager
    async def _connection(self) -> AsyncIterator[AsyncConnection]:
        conn = await AsyncConnection.connect(self.database_url, row_factory=dict_row)
        try:
            yield conn
        finally:
            await conn.close()

    async def save(self, *, entry: dict[str, Any], proposal: dict[str, Any], experiment_ids: list[str]) -> dict[str, Any]:
        async with self._connection() as conn:
            async with conn.cursor() as cur:
                await cur.execute(
                    """
                    insert into public.research_ai_proposals (
                      queue_entry_id, strategy_family, spec_version, symbols,
                      test_period_start, test_period_end,
                      base_parameter_overrides, experiment_ids, status,
                      explanation, parameter, current_value, proposed_value,
                      provider, model, input_tokens, output_tokens,
                      estimated_cost_usd
                    )
                    values (%s, %s, %s, %s, %s, %s, %s, %s::uuid[], %s, %s,
                            %s, %s, %s, %s, %s, %s, %s, %s)
                    on conflict (queue_entry_id, proposal_index) do update set
                      experiment_ids = excluded.experiment_ids
                    returning *
                    """,
                    (
                        entry["id"],
                        entry["strategy_family"],
                        entry["spec_version"],
                        list(entry["symbols"]),
                        entry["test_period"]["start"],
                        entry["test_period"]["end"],
                        Jsonb(entry.get("parameter_overrides") or {}),
                        experiment_ids,
                        proposal["status"],
                        proposal["explanation"],
                        proposal.get("parameter"),
                        proposal.get("current_value"),
                        proposal.get("proposed_value"),
                        proposal["provider"],
                        proposal["model"],
                        proposal["input_tokens"],
                        proposal["output_tokens"],
                        Decimal(proposal["estimated_cost_usd"]),
                    ),
                )
                row = await cur.fetchone()
            await conn.commit()
            return dict(row)

    async def save_batch(
        self,
        *,
        anchor: dict[str, Any],
        batch: dict[str, Any],
        analysis: dict[str, Any],
        proposals: list[dict[str, Any]],
        experiment_ids: list[str],
    ) -> list[dict[str, Any]]:
        """One row per validated change of a batch analysis (idempotent per
        anchor entry and index). The call's cost is on the first row."""
        rows = []
        async with self._connection() as conn:
            async with conn.cursor() as cur:
                for index, proposal in enumerate(proposals):
                    await cur.execute(
                        """
                        insert into public.research_ai_proposals (
                          queue_entry_id, proposal_index, batch_id, generation,
                          lineage_root, strategy_family, spec_version, symbols,
                          test_period_start, test_period_end,
                          base_parameter_overrides, resulting_overrides,
                          experiment_ids, status, explanation, parameter,
                          current_value, proposed_value, invalid_reason,
                          variants_tested, provider, model, input_tokens,
                          output_tokens, estimated_cost_usd
                        )
                        values (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s,
                                %s, %s::uuid[], %s, %s, %s, %s, %s, %s, %s,
                                %s, %s, %s, %s, %s)
                        on conflict (queue_entry_id, proposal_index) do update set
                          experiment_ids = excluded.experiment_ids
                        returning *
                        """,
                        (
                            anchor["id"],
                            index,
                            batch["batch_id"],
                            batch["generation"],
                            batch["lineage_root"],
                            anchor["strategy_family"],
                            anchor["spec_version"],
                            list(anchor["symbols"]),
                            batch["period"]["start"],
                            batch["period"]["end"],
                            Jsonb(anchor.get("parameter_overrides") or {}),
                            Jsonb(proposal.get("resulting_overrides")) if proposal.get("resulting_overrides") else None,
                            experiment_ids,
                            proposal["status"],
                            proposal.get("explanation") or analysis["explanation"],
                            proposal.get("parameter") if proposal["status"] == "proposed" else proposal.get("parameter"),
                            proposal.get("current_value"),
                            proposal.get("proposed_value") if proposal["status"] == "proposed" else None,
                            proposal.get("invalid_reason"),
                            batch.get("variants_tested"),
                            analysis["provider"],
                            analysis["model"],
                            analysis["input_tokens"] if index == 0 else 0,
                            analysis["output_tokens"] if index == 0 else 0,
                            Decimal(analysis["estimated_cost_usd"]) if index == 0 else Decimal(0),
                        ),
                    )
                    rows.append(dict(await cur.fetchone()))
            await conn.commit()
        return rows

    async def for_batches(self, *, batch_ids: list[str]) -> dict[str, list[dict[str, Any]]]:
        """batch id -> its proposal rows in index order."""
        if not batch_ids:
            return {}
        async with self._connection() as conn:
            async with conn.cursor() as cur:
                await cur.execute(
                    """
                    select * from public.research_ai_proposals
                     where batch_id = any(%s)
                     order by batch_id, proposal_index
                    """,
                    (list(batch_ids),),
                )
                out: dict[str, list[dict[str, Any]]] = {}
                for row in await cur.fetchall():
                    out.setdefault(row["batch_id"], []).append(dict(row))
                return out

    async def lineage_versions(self, *, lineage_root: str) -> list[dict[str, Any]]:
        """Resulting overrides the lineage was already offered (any status
        but invalid), so the AI never gets the same version twice."""
        async with self._connection() as conn:
            async with conn.cursor() as cur:
                await cur.execute(
                    """
                    select resulting_overrides from public.research_ai_proposals
                     where lineage_root = %s
                       and status <> 'invalid'
                       and resulting_overrides is not null
                    """,
                    (lineage_root,),
                )
                return [dict(row["resulting_overrides"]) for row in await cur.fetchall()]

    async def decline(self, *, proposal_id: UUID, declined_by: str | None) -> dict[str, Any] | None:
        """proposed -> declined; None when the proposal is not proposed."""
        async with self._connection() as conn:
            async with conn.cursor() as cur:
                await cur.execute(
                    """
                    update public.research_ai_proposals
                       set status = 'declined',
                           declined_at = now(),
                           declined_by = %s
                     where id = %s
                       and status = 'proposed'
                    returning *
                    """,
                    (declined_by, proposal_id),
                )
                row = await cur.fetchone()
            await conn.commit()
            return dict(row) if row else None

    async def approve(self, *, proposal_id: UUID, approved_by: str | None) -> dict[str, Any] | None:
        """proposed -> approved; None when the proposal is not approvable."""
        async with self._connection() as conn:
            async with conn.cursor() as cur:
                await cur.execute(
                    """
                    update public.research_ai_proposals
                       set status = 'approved',
                           approved_at = now(),
                           approved_by = %s
                     where id = %s
                       and status = 'proposed'
                    returning *
                    """,
                    (approved_by, proposal_id),
                )
                row = await cur.fetchone()
            await conn.commit()
            return dict(row) if row else None

    async def get(self, *, proposal_id: UUID) -> dict[str, Any] | None:
        async with self._connection() as conn:
            async with conn.cursor() as cur:
                await cur.execute(
                    "select * from public.research_ai_proposals where id = %s",
                    (proposal_id,),
                )
                row = await cur.fetchone()
                return dict(row) if row else None

    async def for_entries(self, *, entry_ids: list[str]) -> dict[str, dict[str, Any]]:
        """Queue entry id -> its proposal row (the approval state)."""
        if not entry_ids:
            return {}
        async with self._connection() as conn:
            async with conn.cursor() as cur:
                await cur.execute(
                    """
                    select * from public.research_ai_proposals
                     where queue_entry_id = any(%s)
                       and batch_id is null
                    """,
                    (list(entry_ids),),
                )
                return {row["queue_entry_id"]: dict(row) for row in await cur.fetchall()}

    async def approved(self) -> list[dict[str, Any]]:
        async with self._connection() as conn:
            async with conn.cursor() as cur:
                await cur.execute(
                    """
                    select * from public.research_ai_proposals
                     where status = 'approved'
                     order by approved_at, id
                    """
                )
                return [dict(row) for row in await cur.fetchall()]

    async def mark_queued(self, *, proposal_id: UUID, rerun_entry_id: str) -> None:
        async with self._connection() as conn:
            async with conn.cursor() as cur:
                await cur.execute(
                    """
                    update public.research_ai_proposals
                       set status = 'queued',
                           queued_at = now(),
                           rerun_entry_id = %s
                     where id = %s
                       and status = 'approved'
                    """,
                    (rerun_entry_id, proposal_id),
                )
            await conn.commit()


def rerun_overrides(proposal: dict[str, Any]) -> dict[str, str]:
    """The tested entry's overrides plus the approved change."""
    return normalize_overrides(
        {
            **(proposal.get("base_parameter_overrides") or {}),
            proposal["parameter"]: proposal["proposed_value"],
        }
    )


def rerun_entry(
    proposal: dict[str, Any],
    *,
    existing_ids: set[str],
    today: date,
    parent: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """The pending queue entry for an approved proposal.

    A profile entry (``parent["profile"]``) is rerun on the profile's next
    test step, never on a period it was derived from; on the last step
    there is no rerun (ResearchProfileError). A free-form operator entry is
    rerun on the next unused period of the same length.
    """
    if parent is not None and parent.get("profile"):
        from app.services.research_test_profiles import next_step_entry

        return next_step_entry(
            parent,
            parameter_overrides=rerun_overrides(proposal),
            proposal_id=str(proposal["id"]),
            existing_ids=existing_ids,
        )
    period, reused = next_period(
        str(proposal["test_period_start"]), str(proposal["test_period_end"]), today=today,
    )
    overrides = rerun_overrides(proposal)
    return {
        "id": rerun_entry_id(proposal["queue_entry_id"], existing_ids),
        "strategy_family": proposal["strategy_family"],
        "spec_version": proposal["spec_version"],
        "test_period": period,
        "symbols": list(proposal["symbols"]),
        "status": "pending",
        "parameter_overrides": overrides,
        "parent_id": proposal["queue_entry_id"],
        "proposal_id": str(proposal["id"]),
        "period_reused": reused,
    }
