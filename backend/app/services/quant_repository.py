from typing import Any

import httpx


class QuantRepositoryError(RuntimeError):
    pass


class SupabaseQuantRepository:
    def __init__(self, *, supabase_url: str, secret_key: str) -> None:
        if not supabase_url or not secret_key:
            raise QuantRepositoryError("Supabase server credentials are missing")

        self.rest_url = f"{supabase_url.rstrip('/')}/rest/v1"
        self.headers = {
            "apikey": secret_key,
            "Content-Type": "application/json",
        }

    async def _get(
        self,
        table: str,
        *,
        params: dict[str, Any],
    ) -> list[dict[str, Any]]:
        async with httpx.AsyncClient(timeout=15.0) as client:
            response = await client.get(
                f"{self.rest_url}/{table}",
                headers=self.headers,
                params=params,
            )

        if response.status_code != 200:
            raise QuantRepositoryError(
                f"Supabase read failed for {table}: "
                f"{response.status_code} {response.text[:300]}"
            )

        payload = response.json()
        if not isinstance(payload, list):
            raise QuantRepositoryError(
                f"Supabase returned invalid data for {table}"
            )

        return payload

    async def get_candles(
        self,
        *,
        exchange: str,
        symbol: str,
        interval_minutes: int,
        limit: int,
    ) -> list[dict[str, Any]]:
        rows = await self._get(
            "market_candles",
            params={
                "select": (
                    "open_time,open,high,low,close,vwap,"
                    "volume_base,trade_count"
                ),
                "exchange": f"eq.{exchange}",
                "symbol": f"eq.{symbol}",
                "interval_minutes": f"eq.{interval_minutes}",
                "order": "open_time.desc",
                "limit": str(limit),
            },
        )

        return list(reversed(rows))

    async def get_latest_order_book(
        self,
        *,
        exchange: str,
        symbol: str,
    ) -> dict[str, Any] | None:
        rows = await self._get(
            "market_order_book_snapshots",
            params={
                "select": "observed_at,imbalance,best_bid,best_ask",
                "exchange": f"eq.{exchange}",
                "symbol": f"eq.{symbol}",
                "order": "observed_at.desc",
                "limit": "1",
            },
        )

        return rows[0] if rows else None

    async def save_snapshot(self, snapshot: dict[str, Any]) -> None:
        async with httpx.AsyncClient(timeout=15.0) as client:
            response = await client.post(
                f"{self.rest_url}/quant_snapshots",
                params={
                    "on_conflict": (
                        "exchange,symbol,interval_minutes,"
                        "source_candle_open_time"
                    )
                },
                headers={
                    **self.headers,
                    "Prefer": "resolution=merge-duplicates,return=minimal",
                },
                json=snapshot,
            )

        if response.status_code not in (200, 201):
            raise QuantRepositoryError(
                "Supabase upsert failed for quant_snapshots: "
                f"{response.status_code} {response.text[:300]}"
            )

    async def get_latest_snapshot(
        self,
        *,
        exchange: str,
        symbol: str,
        interval_minutes: int,
    ) -> dict[str, Any] | None:
        rows = await self._get(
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

        return rows[0] if rows else None
