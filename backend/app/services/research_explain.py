"""AI explanation of one research strategy test (Research Hub).

Operator-triggered from the dashboard. Sends a compact view of a persisted
walk-forward experiment (or a summary the caller supplies) to the
``research_explain`` role (DeepSeek Flash, thinking off) and returns the
plain-Swedish answer. Every call is budget guarded by AIProviderClient and
recorded in ``ai_usage``. The API stores the answer per experiment version
and prompt version (``research_experiment_explanations``, migration 092), so
the Research Hub shows it again without a second call.

Read-only: it never changes a candidate, an experiment, the Knowledge Bank,
PAPER, Risk Guard or any strategy.
"""

from __future__ import annotations

import json
from typing import Any

import psycopg

from app.config import get_settings
from app.services.backtest_fees import research_cost_text

EXPLAIN_ROLE = "research_explain"
AI_USAGE_PURPOSE = "research:explain"
# Part of the stored answer's identity: a changed prompt or payload gets a
# new answer instead of reusing one written for another question.
PROMPT_VERSION = "research-explain-v3"
MAX_DATA_CHARS = 8000
MAX_SUMMARY_INPUT_CHARS = 20000

# DeepSeek is called in JSON mode (response_format json_object, see
# app/ai/providers.py), which needs the word JSON in the prompt and always
# answers with a JSON object; the text is read from its "forklaring" field.
SYSTEM_PROMPT = (
    "Du förklarar resultat av historiska strategitester för en utvecklare. "
    "Svara på svenska, kort och konkret. Hitta inte på siffror som inte "
    "finns i datan. Svara som ett JSON-objekt med exakt ett fält: "
    '{"forklaring": "<din förklaring>"}.'
)
PROMPT_TEMPLATE = (
    "Du är en trading-expert. Här är resultatet av ett strategitest: {data}. "
    "Förklara på enkel svenska (som om du pratade med en utvecklare) vad "
    "problemet är och vad som behöver lösas. Var kortfattad och konkret."
)

# Keys of a walk-forward summary that carry the result; per-window lists
# are summarised separately so the prompt stays small.
_SUMMARY_KEYS = (
    "strategy",
    "buy_and_hold",
    "sma_trend",
    "paired_deltas",
    "evidence_level",
    "evidence_level_detail",
    "evidence_quality",
    "exit_reason_counts",
    "setup_rejection_counts",
    "direction_entries",
    "selection_bias_evidence",
    "diagnosis",
    "regimes",
)


class ResearchExplainError(RuntimeError):
    pass


def _window_rows(windows: list[dict[str, Any]]) -> list[dict[str, Any]]:
    keys = (
        "window_index",
        "test_start",
        "test_end",
        "strategy_return_pct",
        "max_drawdown_pct",
        "trade_count",
        "wins",
        "losses",
        "buy_hold_return_pct",
        "trend_regime",
    )
    return [
        {key: row.get(key) for key in keys if row.get(key) is not None}
        for row in windows[:24]
        if isinstance(row, dict)
    ]


def experiment_payload(
    experiment: dict[str, Any],
    windows: list[dict[str, Any]] | None = None,
) -> dict[str, Any]:
    """The compact, JSON-safe view of an experiment sent to the model."""
    summary = experiment.get("summary") or {}
    return {
        "name": experiment.get("name"),
        "lineage": experiment.get("lineage"),
        "symbol": experiment.get("symbol"),
        "status": experiment.get("status"),
        "strategy_type": experiment.get("strategy_type"),
        "evaluation_start": experiment.get("evaluation_start"),
        "evaluation_end": experiment.get("evaluation_end"),
        "costs": research_cost_text(get_settings()),
        "summary": {
            key: summary[key] for key in _SUMMARY_KEYS if key in summary
        },
        "windows": _window_rows(windows or []),
    }


def _data_text(payload: dict[str, Any]) -> str:
    text = json.dumps(payload, ensure_ascii=False, default=str, sort_keys=True)
    if len(text) > MAX_DATA_CHARS:
        text = text[:MAX_DATA_CHARS] + " …(avkortat)"
    return text


def summary_payload(summary: dict[str, Any]) -> dict[str, Any]:
    """A caller-supplied summary; refused when it is too large."""
    text = json.dumps(summary, ensure_ascii=False, default=str)
    if len(text) > MAX_SUMMARY_INPUT_CHARS:
        raise ResearchExplainError("summary is too large")
    return {"summary": summary}


def answer_json(raw: Any) -> dict[str, Any] | None:
    """The JSON object of a JSON-mode answer, tolerating a code fence."""
    text = str(raw or "").strip()
    if text.startswith("```"):
        text = text.strip("`")
        text = text[text.find("{"):] if "{" in text else text
    try:
        payload = json.loads(text)
    except ValueError:
        start, end = text.find("{"), text.rfind("}")
        if start < 0 or end <= start:
            return None
        try:
            payload = json.loads(text[start:end + 1])
        except ValueError:
            return None
    return payload if isinstance(payload, dict) else None


def answer_text(raw: Any, field: str) -> str:
    """The text field of a JSON answer; plain text is kept as it is."""
    payload = answer_json(raw)
    if payload is None:
        return str(raw or "").strip()
    value = payload.get(field)
    return str(value).strip() if isinstance(value, str) else ""


async def _record_usage(database_url: str, result: Any, purpose: str = AI_USAGE_PURPOSE) -> None:
    async with await psycopg.AsyncConnection.connect(database_url) as conn:
        await conn.execute(
            """
            insert into public.ai_usage (
              provider, model, input_tokens, output_tokens,
              cached_tokens, cost_usd, purpose
            )
            values (%s, %s, %s, %s, %s, %s, %s)
            """,
            (
                result.provider,
                result.model,
                int(result.input_tokens),
                int(result.output_tokens),
                int(result.cached_tokens),
                result.estimated_cost_usd,
                purpose,
            ),
        )
        await conn.commit()


async def explain_research_result(
    *,
    payload: dict[str, Any],
    providers: Any,
    database_url: str | None,
) -> dict[str, Any]:
    """One research_explain call; the cost is recorded in ai_usage."""
    result = await providers.call(
        role=EXPLAIN_ROLE,
        system=SYSTEM_PROMPT,
        prompt=PROMPT_TEMPLATE.format(data=_data_text(payload)),
    )
    if database_url:
        await _record_usage(database_url, result)
    text = answer_text(result.text, "forklaring")
    if not text:
        raise ResearchExplainError("AI returned an empty explanation")
    return {
        "explanation": text,
        "provider": result.provider,
        "model": result.model,
        "input_tokens": int(result.input_tokens),
        "output_tokens": int(result.output_tokens),
        "estimated_cost_usd": result.estimated_cost_usd,
    }


def explanation_response(row: dict[str, Any], *, cached: bool) -> dict[str, Any]:
    """The API shape of a stored or new explanation."""
    created = row.get("created_at")
    return {
        "explanation": row["explanation"],
        "provider": row["provider"],
        "model": row["model"],
        "estimated_cost_usd": str(row["estimated_cost_usd"]),
        "created_at": created.isoformat() if hasattr(created, "isoformat") else created,
        "cached": cached,
    }


def _number_text(value: Any) -> str | None:
    if value is None:
        return None
    if hasattr(value, "normalize"):
        return format(value.normalize(), "f")
    return str(value)


def research_hub_card(row: dict[str, Any]) -> dict[str, Any]:
    """A Research Hub card: the experiment listing row plus its latest answer.

    ``explanation.current`` is false when the answer was written for an
    older version of the experiment or another prompt version.
    """
    card = {
        key: value
        for key, value in row.items()
        if not key.startswith(("explanation_", "proposal_"))
    }
    if row.get("proposal_id"):
        created = row.get("proposal_created_at")
        card["ai_proposal"] = {
            "id": str(row["proposal_id"]),
            "status": row.get("proposal_status"),
            "explanation": row.get("proposal_explanation"),
            "parameter": row.get("proposal_parameter"),
            "current_value": _number_text(row.get("proposal_current_value")),
            "proposed_value": _number_text(row.get("proposal_proposed_value")),
            "created_at": created.isoformat() if hasattr(created, "isoformat") else created,
            "rerun_entry_id": row.get("proposal_rerun_entry_id"),
        }
    else:
        card["ai_proposal"] = None
    text = row.get("explanation_text")
    if text:
        created = row.get("explanation_created_at")
        card["explanation"] = {
            "explanation": text,
            "provider": row.get("explanation_provider"),
            "model": row.get("explanation_model"),
            "estimated_cost_usd": str(row.get("explanation_cost_usd")),
            "created_at": created.isoformat() if hasattr(created, "isoformat") else created,
            "current": (
                row.get("explanation_experiment_version") == str(row.get("updated_at") or "")
                and row.get("explanation_prompt_version") == PROMPT_VERSION
            ),
        }
    else:
        card["explanation"] = None
    return card
