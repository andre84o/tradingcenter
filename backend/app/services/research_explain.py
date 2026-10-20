"""AI explanation of one research strategy test (Research Hub).

Operator-triggered from the dashboard. Sends a compact view of a persisted
walk-forward experiment (or a summary the caller supplies) to the
``research_explain`` role (DeepSeek Flash, thinking off) and returns the
plain-Swedish answer. Every call is budget guarded by AIProviderClient and
recorded in ``ai_usage``; an identical request for the same experiment
version is served from a small in-process cache instead of a second call.

Read-only: it never changes a candidate, an experiment, the Knowledge Bank,
PAPER, Risk Guard or any strategy.
"""

from __future__ import annotations

import json
from collections import OrderedDict
from typing import Any

import psycopg

EXPLAIN_ROLE = "research_explain"
AI_USAGE_PURPOSE = "research:explain"
MAX_DATA_CHARS = 8000
MAX_SUMMARY_INPUT_CHARS = 20000
CACHE_SIZE = 50

SYSTEM_PROMPT = (
    "Du förklarar resultat av historiska strategitester för en utvecklare. "
    "Svara på svenska, kort och konkret, utan rubriker längre än en rad. "
    "Hitta inte på siffror som inte finns i datan."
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


_cache: OrderedDict[tuple[str, str], dict[str, Any]] = OrderedDict()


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
        "costs": "10 bps avgift + 5 bps slippage per sida (0,30 % tur och retur)",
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


async def _record_usage(database_url: str, result: Any) -> None:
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
                AI_USAGE_PURPOSE,
            ),
        )
        await conn.commit()


async def explain_research_result(
    *,
    payload: dict[str, Any],
    providers: Any,
    database_url: str | None,
    cache_key: tuple[str, str] | None = None,
) -> dict[str, Any]:
    """Ask the research_explain role; cache per experiment version."""
    if cache_key is not None and cache_key in _cache:
        _cache.move_to_end(cache_key)
        return {**_cache[cache_key], "cached": True}

    result = await providers.call(
        role=EXPLAIN_ROLE,
        system=SYSTEM_PROMPT,
        prompt=PROMPT_TEMPLATE.format(data=_data_text(payload)),
    )
    if database_url:
        await _record_usage(database_url, result)
    text = str(result.text or "").strip()
    if not text:
        raise ResearchExplainError("AI returned an empty explanation")
    response = {
        "explanation": text,
        "provider": result.provider,
        "model": result.model,
        "estimated_cost_usd": str(result.estimated_cost_usd),
        "cached": False,
    }
    if cache_key is not None:
        _cache[cache_key] = response
        while len(_cache) > CACHE_SIZE:
            _cache.popitem(last=False)
    return response
