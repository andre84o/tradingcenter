from datetime import datetime, timezone
from decimal import Decimal
from typing import Any
from uuid import UUID

import httpx

from app.ai.providers import ProviderResult


class IntelligenceRepositoryError(RuntimeError):
    pass


class SupabaseIntelligenceRepository:
    def __init__(self, *, supabase_url: str, secret_key: str) -> None:
        if not supabase_url or not secret_key:
            raise IntelligenceRepositoryError(
                "Supabase server credentials are missing"
            )

        self.rest_url = f"{supabase_url.rstrip('/')}/rest/v1"
        self.headers = {
            "apikey": secret_key,
            "Content-Type": "application/json",
        }

    async def _request(
        self,
        method: str,
        table: str,
        *,
        params: dict[str, Any] | None = None,
        json_body: Any = None,
        prefer: str | None = None,
    ) -> Any:
        headers = dict(self.headers)
        if prefer:
            headers["Prefer"] = prefer

        async with httpx.AsyncClient(timeout=20.0) as client:
            response = await client.request(
                method,
                f"{self.rest_url}/{table}",
                headers=headers,
                params=params,
                json=json_body,
            )

        if response.status_code >= 400:
            raise IntelligenceRepositoryError(
                f"Supabase {method} failed for {table}: "
                f"{response.status_code} {response.text[:400]}"
            )

        if not response.content:
            return None

        return response.json()

    async def get_latest_quant_snapshots(
        self,
        *,
        exchange: str,
        symbols: list[str],
        interval_minutes: int,
    ) -> dict[str, dict[str, Any]]:
        snapshots: dict[str, dict[str, Any]] = {}

        for symbol in symbols:
            rows = await self._request(
                "GET",
                "quant_snapshots",
                params={
                    "select": "*",
                    "exchange": f"eq.{exchange}",
                    "symbol": f"eq.{symbol}",
                    "interval_minutes": f"eq.{interval_minutes}",
                    "order": "calculated_at.desc",
                    "limit": "1",
                },
            )
            if rows:
                snapshots[symbol] = rows[0]

        return snapshots

    async def create_run(
        self,
        *,
        exchange: str,
        symbols: list[str],
        quant_snapshot_ids: list[int],
    ) -> UUID:
        rows = await self._request(
            "POST",
            "intelligence_runs",
            json_body={
                "exchange": exchange,
                "symbols": symbols,
                "quant_snapshot_ids": quant_snapshot_ids,
                "status": "running",
            },
            prefer="return=representation",
        )

        if not rows or not rows[0].get("id"):
            raise IntelligenceRepositoryError(
                "Supabase did not return intelligence run id"
            )

        return UUID(str(rows[0]["id"]))

    async def record_usage(
        self,
        *,
        run_id: UUID,
        result: ProviderResult,
        purpose: str,
    ) -> None:
        await self._request(
            "POST",
            "ai_usage",
            json_body={
                "intelligence_run_id": str(run_id),
                "provider": result.provider,
                "model": result.model,
                "input_tokens": result.input_tokens,
                "output_tokens": result.output_tokens,
                "cached_tokens": result.cached_tokens,
                "cost_usd": str(result.estimated_cost_usd),
                "purpose": purpose,
            },
            prefer="return=minimal",
        )

    async def save_output(
        self,
        *,
        run_id: UUID,
        result: ProviderResult,
        parsed_output: dict[str, Any],
    ) -> None:
        await self._request(
            "POST",
            "intelligence_outputs",
            json_body={
                "run_id": str(run_id),
                "role": result.role,
                "provider": result.provider,
                "model": result.model,
                "output": parsed_output,
                "raw_text": result.text,
                "source_urls": result.source_urls,
                "input_tokens": result.input_tokens,
                "output_tokens": result.output_tokens,
                "cached_tokens": result.cached_tokens,
                "search_queries": result.search_queries,
                "estimated_cost_usd": str(result.estimated_cost_usd),
            },
            prefer="return=minimal",
        )

    async def get_run_cost(self, *, run_id: UUID) -> Decimal:
        rows = await self._request(
            "GET",
            "ai_usage",
            params={
                "select": "cost_usd",
                "intelligence_run_id": f"eq.{run_id}",
            },
        )

        total = Decimal("0")
        for row in rows or []:
            total += Decimal(str(row.get("cost_usd") or "0"))

        return total.quantize(Decimal("0.00000001"))

    async def complete_run(
        self,
        *,
        run_id: UUID,
        final_decisions: dict[str, Any],
    ) -> Decimal:
        total_cost = await self.get_run_cost(run_id=run_id)

        await self._request(
            "PATCH",
            "intelligence_runs",
            params={"id": f"eq.{run_id}"},
            json_body={
                "status": "completed",
                "final_decisions": final_decisions,
                "total_ai_cost_usd": str(total_cost),
                "completed_at": datetime.now(timezone.utc).isoformat(),
                "error": None,
            },
            prefer="return=minimal",
        )

        return total_cost

    async def fail_run(self, *, run_id: UUID, error: str) -> None:
        total_cost = await self.get_run_cost(run_id=run_id)

        await self._request(
            "PATCH",
            "intelligence_runs",
            params={"id": f"eq.{run_id}"},
            json_body={
                "status": "failed",
                "error": error[:2000],
                "total_ai_cost_usd": str(total_cost),
                "completed_at": datetime.now(timezone.utc).isoformat(),
            },
            prefer="return=minimal",
        )

    async def get_latest_completed_run(self) -> dict[str, Any] | None:
        runs = await self._request(
            "GET",
            "intelligence_runs",
            params={
                "select": "*",
                "status": "eq.completed",
                "order": "completed_at.desc",
                "limit": "1",
            },
        )

        if not runs:
            return None

        run = runs[0]
        outputs = await self._request(
            "GET",
            "intelligence_outputs",
            params={
                "select": (
                    "role,provider,model,output,source_urls,input_tokens,"
                    "output_tokens,cached_tokens,search_queries,"
                    "estimated_cost_usd,created_at"
                ),
                "run_id": f"eq.{run['id']}",
                "order": "created_at.asc",
            },
        )

        return {**run, "outputs": outputs or []}
