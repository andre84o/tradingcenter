"""Read-only UTC-day Quant AI reliability counters for operator monitoring.

Queries persisted provider usage and persisted completed Quant outputs. These
counts cannot prove provider-side billing or capture a network failure that
returned no billable usage. Never authorizes an execution or provider call.
"""
from __future__ import annotations

from typing import Any

from psycopg import AsyncConnection
from psycopg.rows import dict_row

QUANT_RELIABILITY_VERSION = "quant-reliability-utc-day-v1"

# Same UTC-day boundary as AIBudgetGuard. Purposes were established by the
# existing _call_and_store bounded retry path; no new event ledger required.
QUANT_RELIABILITY_SQL = """
with usage as (
    select
        count(*) filter (
            where purpose = 'shared_intelligence:quant'
        ) as first_calls,
        count(*) filter (
            where purpose = 'shared_intelligence:quant:json_retry'
        ) as retry_calls,
        coalesce(
            sum(cost_usd) filter (
                where purpose in (
                    'shared_intelligence:quant',
                    'shared_intelligence:quant:json_retry'
                )
            ), 0
        ) as estimated_cost_usd
    from public.ai_usage
    where created_at >= (
        date_trunc('day', now() at time zone 'UTC')
        at time zone 'UTC'
    )
      and purpose in (
          'shared_intelligence:quant',
          'shared_intelligence:quant:json_retry'
      )
), outputs as (
    select
        count(*) filter (
            where provider = 'deepseek'
        ) as saved_provider_outputs,
        count(*) filter (
            where provider = 'python'
              and model = 'provider-output-fallback-v1'
        ) as invalid_output_fallbacks
    from public.intelligence_outputs
    where created_at >= (
        date_trunc('day', now() at time zone 'UTC')
        at time zone 'UTC'
    )
      and role = 'quant'
)
select first_calls, retry_calls, estimated_cost_usd,
       saved_provider_outputs, invalid_output_fallbacks
from usage cross join outputs
"""


def normalize_quant_reliability(row: dict[str, Any]) -> dict[str, Any]:
    names = (
        "first_calls",
        "retry_calls",
        "saved_provider_outputs",
        "invalid_output_fallbacks",
    )
    values = {}
    for name in names:
        value = row.get(name)
        if type(value) is not int or value < 0:
            raise ValueError(f"invalid_quant_reliability_count:{name}")
        values[name] = value
    # Reject logically contradictory rollups rather than emitting invented
    # success rates; delayed persistence can still make totals partial.
    if (
        values["retry_calls"] > values["first_calls"]
        or values["invalid_output_fallbacks"]
        > values["first_calls"]
        or values["saved_provider_outputs"]
        + values["invalid_output_fallbacks"]
        > values["first_calls"]
    ):
        raise ValueError("inconsistent_quant_reliability_rollup")
    return {
        "available": True,
        "version": QUANT_RELIABILITY_VERSION,
        "period": "utc_day",
        **values,
        "estimated_cost_usd": str(row.get("estimated_cost_usd") or "0"),
        "billing_reconciled": False,
        "includes_unreported_failed_provider_calls": False,
        "execution_authority": False,
    }


class PostgresQuantReliabilityReader:
    def __init__(self, database_url: str) -> None:
        if not database_url:
            raise ValueError("database_url is required")
        self.database_url = database_url

    async def snapshot(self) -> dict[str, Any]:
        async with await AsyncConnection.connect(
            self.database_url, row_factory=dict_row,
        ) as conn:
            async with conn.cursor() as cur:
                await cur.execute(QUANT_RELIABILITY_SQL)
                row = await cur.fetchone()
        if row is None:
            raise ValueError("quant_reliability_query_no_result")
        return normalize_quant_reliability(dict(row))
