from decimal import Decimal
from typing import Any

import httpx


class DashboardRepositoryError(RuntimeError):
    pass


class SupabaseDashboardRepository:
    def __init__(self, *, supabase_url: str, secret_key: str) -> None:
        if not supabase_url or not secret_key:
            raise DashboardRepositoryError(
                "Supabase server credentials are missing"
            )
        self.rest_url = f"{supabase_url.rstrip('/')}/rest/v1"
        self.headers = {
            "apikey": secret_key,
            "Content-Type": "application/json",
        }

    async def _get(
        self,
        table: str,
        params: dict[str, Any],
    ) -> list[dict[str, Any]]:
        async with httpx.AsyncClient(timeout=20.0) as client:
            response = await client.get(
                f"{self.rest_url}/{table}",
                headers=self.headers,
                params=params,
            )
        if response.status_code != 200:
            raise DashboardRepositoryError(
                f"Supabase dashboard read failed for {table}: "
                f"{response.status_code} {response.text[:400]}"
            )
        payload = response.json()
        if not isinstance(payload, list):
            raise DashboardRepositoryError(
                f"Invalid dashboard response for {table}"
            )
        return payload

    async def get_overview(self) -> dict[str, Any]:
        agents = await self._get(
            "agents",
            {
                "select": (
                    "id,agent_number,parent_id,generation,lineage,birth_capital_usd,"
                    "gross_equity_usd,net_equity_usd,peak_net_equity_usd,"
                    "status,trading_style,reproduction_count,born_at,died_at"
                ),
                "order": "agent_number.asc",
            },
        )
        accounts = await self._get(
            "paper_accounts",
            {
                "select": (
                    "agent_id,cash_balance_usd,realized_pnl_usd,"
                    "cumulative_ai_cost_usd,cumulative_exchange_fee_usd,"
                    "cumulative_slippage_cost_usd,updated_at"
                )
            },
        )
        positions = await self._get(
            "paper_positions",
            {
                "select": (
                    "agent_id,symbol,quantity,average_entry_price_usd,"
                    "stop_loss_price_usd,take_profit_price_usd,"
                    "opened_at,max_exit_at,updated_at"
                ),
                "quantity": "gt.0",
                "order": "updated_at.desc",
            },
        )
        decisions = await self._get(
            "agent_decisions",
            {
                "select": (
                    "id,agent_id,symbol,action,confidence,strategy_score,"
                    "rationale_summary,created_at"
                ),
                "order": "created_at.desc",
                "limit": "20",
            },
        )
        trades = await self._get(
            "trades",
            {
                "select": (
                    "id,agent_id,symbol,side,quantity,average_price,"
                    "realized_pnl_usd,exchange_fee_usd,slippage_cost_usd,"
                    "created_at"
                ),
                # P6: the trade list is SPOT-only (futures: P9).
                "market_type": "eq.SPOT",
                "order": "created_at.desc",
                "limit": "20",
            },
        )
        intelligence = await self._get(
            "intelligence_runs",
            {
                "select": (
                    "id,status,total_ai_cost_usd,final_decisions,"
                    "started_at,completed_at,error"
                ),
                "order": "started_at.desc",
                "limit": "1",
            },
        )
        quant_rows = await self._get(
            "quant_snapshots",
            {
                "select": (
                    "symbol,interval_minutes,close_price,rsi_14,score,"
                    "bias,calculated_at"
                ),
                "order": "calculated_at.desc",
                "limit": "100",
            },
        )
        backtests = await self._get(
            "backtest_runs",
            {
                "select": (
                    "id,lineage,symbol,interval_minutes,signal_source,"
                    "ending_net_equity_usd,return_pct,max_drawdown_pct,"
                    "trade_count,wins,losses,created_at"
                ),
                "order": "created_at.desc",
                "limit": "5",
            },
        )

        account_map = {
            str(row["agent_id"]): row
            for row in accounts
        }
        agent_name = {
            str(row["id"]): (
                f"{row['lineage']} · G{row['generation']}"
            )
            for row in agents
        }

        enriched_agents = []
        for agent in agents:
            account = account_map.get(str(agent["id"])) or {}
            enriched_agents.append({
                **agent,
                "cash_balance_usd": account.get(
                    "cash_balance_usd",
                    "0",
                ),
                "realized_pnl_usd": account.get(
                    "realized_pnl_usd",
                    "0",
                ),
                "cumulative_ai_cost_usd": account.get(
                    "cumulative_ai_cost_usd",
                    "0",
                ),
            })

        latest_quant: list[dict[str, Any]] = []
        seen: set[tuple[str, int]] = set()
        for row in quant_rows:
            key = (
                str(row["symbol"]),
                int(row["interval_minutes"]),
            )
            if key in seen:
                continue
            seen.add(key)
            latest_quant.append(row)

        total_net = sum(
            (
                Decimal(str(row.get("net_equity_usd") or "0"))
                for row in agents
                if str(row.get("status")) != "dead"
            ),
            Decimal("0"),
        )
        total_ai = sum(
            (
                Decimal(
                    str(
                        row.get("cumulative_ai_cost_usd")
                        or "0"
                    )
                )
                for row in accounts
            ),
            Decimal("0"),
        )

        enriched_decisions = [
            {
                **row,
                "agent_name": agent_name.get(
                    str(row["agent_id"]),
                    "Unknown agent",
                ),
            }
            for row in decisions
        ]
        enriched_trades = [
            {
                **row,
                "agent_name": agent_name.get(
                    str(row["agent_id"]),
                    "Unknown agent",
                ),
            }
            for row in trades
        ]

        return {
            "summary": {
                "active_agents": sum(
                    1 for row in agents
                    if str(row.get("status")) == "active"
                ),
                "dead_agents": sum(
                    1 for row in agents
                    if str(row.get("status")) == "dead"
                ),
                "total_agents_created": max(
                    (
                        int(row.get("agent_number") or 0)
                        for row in agents
                    ),
                    default=0,
                ),
                "generations": (
                    max(
                        (int(row["generation"]) for row in agents),
                        default=0,
                    )
                    + 1
                ),
                "total_net_equity_usd": str(
                    total_net.quantize(Decimal("0.00000001"))
                ),
                "total_ai_cost_usd": str(
                    total_ai.quantize(Decimal("0.00000001"))
                ),
                "open_positions": len(positions),
                "reproductions": sum(
                    int(row.get("reproduction_count") or 0)
                    for row in agents
                ),
            },
            "agents": enriched_agents,
            "positions": positions,
            "recent_decisions": enriched_decisions,
            "recent_trades": enriched_trades,
            "latest_intelligence": (
                intelligence[0] if intelligence else None
            ),
            "latest_quant": latest_quant,
            "recent_backtests": backtests,
        }
