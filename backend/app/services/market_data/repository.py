from typing import Any

import httpx


class MarketDataRepositoryError(RuntimeError):
    pass


class SupabaseMarketDataRepository:
    def __init__(self, *, supabase_url: str, secret_key: str) -> None:
        if not supabase_url or not secret_key:
            raise MarketDataRepositoryError(
                "Supabase server credentials are missing"
            )

        self.rest_url = f"{supabase_url.rstrip('/')}/rest/v1"
        self.headers = {
            "apikey": secret_key,
            "Content-Type": "application/json",
        }

    async def _insert(
        self,
        table: str,
        rows: list[dict[str, Any]],
    ) -> None:
        async with httpx.AsyncClient(timeout=15.0) as client:
            response = await client.post(
                f"{self.rest_url}/{table}",
                headers={
                    **self.headers,
                    "Prefer": "return=minimal",
                },
                json=rows,
            )

        if response.status_code not in (200, 201):
            raise MarketDataRepositoryError(
                f"Supabase insert failed for {table}: "
                f"{response.status_code} {response.text[:300]}"
            )

    async def _upsert(
        self,
        table: str,
        rows: list[dict[str, Any]],
        *,
        on_conflict: str,
    ) -> None:
        async with httpx.AsyncClient(timeout=15.0) as client:
            response = await client.post(
                f"{self.rest_url}/{table}",
                params={"on_conflict": on_conflict},
                headers={
                    **self.headers,
                    "Prefer": "resolution=merge-duplicates,return=minimal",
                },
                json=rows,
            )

        if response.status_code not in (200, 201):
            raise MarketDataRepositoryError(
                f"Supabase upsert failed for {table}: "
                f"{response.status_code} {response.text[:300]}"
            )

    async def upsert_candles(
        self,
        candles: list[dict[str, Any]],
    ) -> None:
        if not candles:
            return

        await self._upsert(
            "market_candles",
            candles,
            on_conflict="exchange,symbol,interval_minutes,open_time",
        )

    async def save_market_data(
        self,
        *,
        ticker: dict[str, Any],
        candles: list[dict[str, Any]],
        order_book: dict[str, Any],
    ) -> None:
        await self._insert("market_snapshots", [ticker])
        await self.upsert_candles(candles)
        await self._insert(
            "market_order_book_snapshots",
            [order_book],
        )
