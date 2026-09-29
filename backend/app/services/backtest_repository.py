from datetime import datetime, timezone
from decimal import Decimal
from typing import Any
from uuid import UUID

import httpx


class BacktestRepositoryError(RuntimeError):
    pass


class SupabaseBacktestRepository:
    def __init__(self, *, supabase_url: str, secret_key: str) -> None:
        if not supabase_url or not secret_key:
            raise BacktestRepositoryError(
                "Supabase server credentials are missing"
            )
        self.rest_url = f"{supabase_url.rstrip('/')}/rest/v1"
        self.headers = {
            "apikey": secret_key,
            "Content-Type": "application/json",
        }

    async def get_candles(
        self,
        *,
        exchange: str,
        symbol: str,
        interval_minutes: int,
        limit: int,
    ) -> list[dict[str, Any]]:
        async with httpx.AsyncClient(timeout=20.0) as client:
            response = await client.get(
                f"{self.rest_url}/market_candles",
                headers=self.headers,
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

        if response.status_code != 200:
            raise BacktestRepositoryError(
                "Supabase candle read failed: "
                f"{response.status_code} {response.text[:400]}"
            )

        rows = response.json()
        return list(reversed(rows or []))

    async def get_historical_candles(
        self,
        *,
        exchange: str,
        symbol: str,
        interval_minutes: int,
        limit: int,
    ) -> list[dict[str, Any]]:
        rows_desc: list[dict[str, Any]] = []
        offset = 0
        page_size = 1000

        async with httpx.AsyncClient(timeout=30.0) as client:
            while len(rows_desc) < limit:
                batch = min(page_size, limit - len(rows_desc))
                response = await client.get(
                    f"{self.rest_url}/historical_candles",
                    headers=self.headers,
                    params={
                        "select": (
                            "open_time,open,high,low,close,"
                            "volume_base,trade_count,source"
                        ),
                        "exchange": f"eq.{exchange}",
                        "symbol": f"eq.{symbol}",
                        "interval_minutes": f"eq.{interval_minutes}",
                        "order": "open_time.desc",
                        "limit": str(batch),
                        "offset": str(offset),
                    },
                )

                if response.status_code != 200:
                    raise BacktestRepositoryError(
                        "Supabase historical candle read failed: "
                        f"{response.status_code} "
                        f"{response.text[:400]}"
                    )

                page = response.json() or []
                rows_desc.extend(page)
                if len(page) < batch:
                    break
                offset += len(page)

        rows = list(reversed(rows_desc))
        for row in rows:
            high = Decimal(str(row["high"]))
            low = Decimal(str(row["low"]))
            close = Decimal(str(row["close"]))
            row["vwap"] = str(
                (high + low + close) / Decimal("3")
            )
            row["_vwap_estimated"] = True

        return rows

    async def get_historical_candles_between(
        self,
        *,
        exchange: str,
        symbol: str,
        interval_minutes: int,
        start: datetime,
        end: datetime,
    ) -> list[dict[str, Any]]:
        def utc_iso(value: datetime) -> str:
            if value.tzinfo is None:
                value = value.replace(tzinfo=timezone.utc)
            return value.astimezone(timezone.utc).isoformat()

        if end <= start:
            raise ValueError("Historical range end must be after start")

        rows: list[dict[str, Any]] = []
        offset = 0
        page_size = 1000

        async with httpx.AsyncClient(timeout=30.0) as client:
            while True:
                response = await client.get(
                    f"{self.rest_url}/historical_candles",
                    headers=self.headers,
                    params={
                        "select": (
                            "open_time,open,high,low,close,"
                            "volume_base,trade_count,source"
                        ),
                        "exchange": f"eq.{exchange}",
                        "symbol": f"eq.{symbol}",
                        "interval_minutes": f"eq.{interval_minutes}",
                        "and": (
                            f"(open_time.gte.{utc_iso(start)},"
                            f"open_time.lt.{utc_iso(end)})"
                        ),
                        "order": "open_time.asc",
                        "limit": str(page_size),
                        "offset": str(offset),
                    },
                )

                if response.status_code != 200:
                    raise BacktestRepositoryError(
                        "Supabase historical range read failed: "
                        f"{response.status_code} "
                        f"{response.text[:400]}"
                    )

                page = response.json() or []
                rows.extend(page)
                if len(page) < page_size:
                    break
                offset += len(page)

        for row in rows:
            high = Decimal(str(row["high"]))
            low = Decimal(str(row["low"]))
            close = Decimal(str(row["close"]))
            row["vwap"] = str(
                (high + low + close) / Decimal("3")
            )
            row["_vwap_estimated"] = True

        return rows

    async def get_historical_candle_bounds(
        self,
        *,
        exchange: str,
        symbol: str,
        interval_minutes: int,
    ) -> dict[str, Any] | None:
        async with httpx.AsyncClient(timeout=30.0) as client:
            first_response = await client.get(
                f"{self.rest_url}/historical_candles",
                headers=self.headers,
                params={
                    "select": "open_time",
                    "exchange": f"eq.{exchange}",
                    "symbol": f"eq.{symbol}",
                    "interval_minutes": f"eq.{interval_minutes}",
                    "order": "open_time.asc",
                    "limit": "1",
                },
            )
            last_response = await client.get(
                f"{self.rest_url}/historical_candles",
                headers=self.headers,
                params={
                    "select": "open_time",
                    "exchange": f"eq.{exchange}",
                    "symbol": f"eq.{symbol}",
                    "interval_minutes": f"eq.{interval_minutes}",
                    "order": "open_time.desc",
                    "limit": "1",
                },
            )

        for response in (first_response, last_response):
            if response.status_code != 200:
                raise BacktestRepositoryError(
                    "Supabase historical bounds read failed: "
                    f"{response.status_code} "
                    f"{response.text[:400]}"
                )

        first_rows = first_response.json() or []
        last_rows = last_response.json() or []
        if not first_rows or not last_rows:
            return None

        def parsed(value: Any) -> datetime:
            result = datetime.fromisoformat(
                str(value).replace("Z", "+00:00")
            )
            if result.tzinfo is None:
                result = result.replace(tzinfo=timezone.utc)
            return result.astimezone(timezone.utc)

        return {
            "first_open_time": parsed(
                first_rows[0]["open_time"]
            ),
            "last_open_time": parsed(
                last_rows[0]["open_time"]
            ),
            "candle_count": None,
        }

    async def save_run(
        self,
        *,
        agent_id: UUID | None,
        lineage: str,
        result: dict[str, Any],
    ) -> UUID:
        body = {
            "agent_id": str(agent_id) if agent_id else None,
            "lineage": lineage,
            "symbol": result["symbol"],
            "interval_minutes": result["interval_minutes"],
            "signal_source": result["signal_source"],
            "candle_count": result["candle_count"],
            "initial_capital_usd": result["initial_capital_usd"],
            "ending_net_equity_usd": result[
                "ending_net_equity_usd"
            ],
            "return_pct": result["return_pct"],
            "max_drawdown_pct": result["max_drawdown_pct"],
            "trade_count": result["trade_count"],
            "wins": result["wins"],
            "losses": result["losses"],
            "exchange_fee_usd": result["exchange_fee_usd"],
            "slippage_cost_usd": result["slippage_cost_usd"],
            "ai_cost_usd": result["ai_cost_usd"],
            "result": result,
        }

        async with httpx.AsyncClient(timeout=20.0) as client:
            response = await client.post(
                f"{self.rest_url}/backtest_runs",
                headers={
                    **self.headers,
                    "Prefer": "return=representation",
                },
                json=body,
            )

        if response.status_code not in (200, 201):
            raise BacktestRepositoryError(
                "Supabase backtest insert failed: "
                f"{response.status_code} {response.text[:400]}"
            )

        rows = response.json()
        return UUID(str(rows[0]["id"]))
