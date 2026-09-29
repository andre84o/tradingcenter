from datetime import datetime, timedelta, timezone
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

    async def get_fresh_news_cache(self) -> dict[str, Any] | None:
        now = datetime.now(timezone.utc).isoformat()
        rows = await self._request(
            "GET",
            "news_intelligence_cache",
            params={
                "select": "*",
                "expires_at": f"gt.{now}",
                "order": "created_at.desc",
                "limit": "1",
            },
        )
        return rows[0] if rows else None

    async def save_news_cache(
        self,
        *,
        result: ProviderResult,
        parsed_output: dict[str, Any],
        ttl_seconds: int,
    ) -> UUID:
        expires_at = (
            datetime.now(timezone.utc)
            + timedelta(seconds=ttl_seconds)
        ).isoformat()
        rows = await self._request(
            "POST",
            "news_intelligence_cache",
            json_body={
                "provider": result.provider,
                "model": result.model,
                "output": parsed_output,
                "raw_text": result.text,
                "source_urls": result.source_urls,
                "input_tokens": result.input_tokens,
                "output_tokens": result.output_tokens,
                "cached_tokens": result.cached_tokens,
                "search_queries": result.search_queries,
                "estimated_cost_usd": str(
                    result.estimated_cost_usd
                ),
                "expires_at": expires_at,
            },
            prefer="return=representation",
        )
        return UUID(str(rows[0]["id"]))

    async def save_cached_news_output(
        self,
        *,
        run_id: UUID,
        cache: dict[str, Any],
    ) -> None:
        await self._request(
            "POST",
            "intelligence_outputs",
            json_body={
                "run_id": str(run_id),
                "role": "news",
                "provider": str(cache["provider"]),
                "model": str(cache["model"]),
                "output": cache["output"],
                "raw_text": str(cache["raw_text"]),
                "source_urls": cache.get("source_urls") or [],
                "input_tokens": 0,
                "output_tokens": 0,
                "cached_tokens": 0,
                "search_queries": 0,
                "estimated_cost_usd": "0",
                "reused_cache": True,
                "news_cache_id": str(cache["id"]),
            },
            prefer="return=minimal",
        )

    async def get_fresh_role_output(
        self,
        *,
        role: str,
        ttl_seconds: int,
    ) -> dict[str, Any] | None:
        cutoff = (
            datetime.now(timezone.utc)
            - timedelta(seconds=ttl_seconds)
        ).isoformat()
        rows = await self._request(
            "GET",
            "intelligence_outputs",
            params={
                "select": (
                    "role,provider,model,output,raw_text,"
                    "source_urls,created_at"
                ),
                "role": f"eq.{role}",
                "reused_cache": "eq.false",
                "created_at": f"gte.{cutoff}",
                "order": "created_at.desc",
                "limit": "1",
            },
        )
        return rows[0] if rows else None

    async def save_cached_role_output(
        self,
        *,
        run_id: UUID,
        role: str,
        cache: dict[str, Any],
    ) -> None:
        await self._request(
            "POST",
            "intelligence_outputs",
            json_body={
                "run_id": str(run_id),
                "role": role,
                "provider": str(cache["provider"]),
                "model": str(cache["model"]),
                "output": cache["output"],
                "raw_text": str(cache.get("raw_text") or ""),
                "source_urls": cache.get("source_urls") or [],
                "input_tokens": 0,
                "output_tokens": 0,
                "cached_tokens": 0,
                "search_queries": 0,
                "estimated_cost_usd": "0",
                "reused_cache": True,
            },
            prefer="return=minimal",
        )

    async def get_latest_quant_snapshots(
        self,
        *,
        exchange: str,
        symbols: list[str],
        interval_minutes: list[int],
    ) -> dict[str, dict[str, dict[str, Any]]]:
        snapshots: dict[str, dict[str, dict[str, Any]]] = {}

        for symbol in symbols:
            symbol_snapshots: dict[str, dict[str, Any]] = {}
            for interval in interval_minutes:
                rows = await self._request(
                    "GET",
                    "quant_snapshots",
                    params={
                        "select": "*",
                        "exchange": f"eq.{exchange}",
                        "symbol": f"eq.{symbol}",
                        "interval_minutes": f"eq.{interval}",
                        "order": "calculated_at.desc",
                        "limit": "1",
                    },
                )
                if rows:
                    symbol_snapshots[str(interval)] = rows[0]
            if symbol_snapshots:
                snapshots[symbol] = symbol_snapshots

        return snapshots

    async def create_run(
        self,
        *,
        exchange: str,
        symbols: list[str],
        quant_snapshot_ids: list[int],
        quant_context: dict[str, Any],
    ) -> UUID:
        rows = await self._request(
            "POST",
            "intelligence_runs",
            json_body={
                "exchange": exchange,
                "symbols": symbols,
                "quant_snapshot_ids": quant_snapshot_ids,
                "quant_context": quant_context,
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
                    "estimated_cost_usd,reused_cache,news_cache_id,created_at"
                ),
                "run_id": f"eq.{run['id']}",
                "order": "created_at.asc",
            },
        )

        return {**run, "outputs": outputs or []}
