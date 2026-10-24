from datetime import date, datetime, timedelta, timezone
from decimal import Decimal
from typing import Any
from uuid import UUID

import httpx

from app.domain.models import PaperFill, TradeAction
from app.services.risk import RiskApproval
from app.services.trading_permissions import (
    AgentTradingPermissions,
    default_permissions,
)


class ColonyRepositoryError(RuntimeError):
    pass


class SupabaseColonyRepository:
    def __init__(self, *, supabase_url: str, secret_key: str) -> None:
        if not supabase_url or not secret_key:
            raise ColonyRepositoryError(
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
            raise ColonyRepositoryError(
                f"Supabase {method} failed for {table}: "
                f"{response.status_code} {response.text[:500]}"
            )

        if not response.content:
            return None
        return response.json()

    async def assert_spot_positions_venue_compatible(
        self, *, venue: str,
    ) -> None:
        """No-op on the Supabase backend (development only).

        Production runs DATABASE_BACKEND=postgres, whose repository enforces
        the two-way SPOT venue preflight. The Supabase schema is not kept in
        step with the PostgreSQL migrations (no ``market_type`` guarantee),
        and OKX PAPER already requires PostgreSQL (``config.py``), so only
        the Kraken direction can reach this method. Execution itself is still
        guarded by the mandatory ``ExecutionContext`` check.
        """
        return None

    async def ensure_seed_agents(
        self,
        *,
        seed_genomes: list[dict[str, Any]],
        birth_capital_usd: Decimal,
        day_max_hold_minutes: int,
        swing_max_hold_minutes: int,
    ) -> list[dict[str, Any]]:
        for genome in seed_genomes:
            lineage = str(genome["lineage"])
            rows = await self._request(
                "GET",
                "agents",
                params={
                    "select": (
                        "id,genome,birth_capital_usd,"
                        "execution_role,strategy_version_id"
                    ),
                    "lineage": f"eq.{lineage}",
                    "generation": "eq.0",
                    "status": "neq.dead",
                    "order": "status.asc,born_at.desc",
                    "limit": "1",
                },
            )
            if rows:
                agent_id = str(rows[0]["id"])
                strategy_bound = (
                    rows[0].get("strategy_version_id") is not None
                )
                champion_bound = (
                    str(
                        rows[0].get("execution_role") or "evolution"
                    )
                    == "champion"
                )
                if not (strategy_bound or champion_bound):
                    existing_genome = rows[0].get("genome") or {}
                    synced_genome = dict(genome)
                    if "entry_cash_pct" in existing_genome:
                        synced_genome["entry_cash_pct"] = (
                            existing_genome["entry_cash_pct"]
                        )
                    else:
                        synced_genome.pop("entry_cash_pct", None)
                    style = str(
                        genome.get("trading_style") or "day"
                    )
                    max_hold = (
                        swing_max_hold_minutes
                        if style == "swing"
                        else day_max_hold_minutes
                    )
                    await self._request(
                        "PATCH",
                        "agents",
                        params={"id": f"eq.{agent_id}"},
                        json_body={
                            "genome": synced_genome,
                            "trading_style": style,
                            "max_holding_minutes": max_hold,
                            "updated_at": datetime.now(
                                timezone.utc
                            ).isoformat(),
                        },
                        prefer="return=minimal",
                    )
                account_rows = await self._request(
                    "GET",
                    "paper_accounts",
                    params={
                        "select": "agent_id",
                        "agent_id": f"eq.{agent_id}",
                        "limit": "1",
                    },
                )
                if not account_rows:
                    await self._request(
                        "POST",
                        "paper_accounts",
                        json_body={
                            "agent_id": agent_id,
                            "cash_balance_usd": str(
                                rows[0]["birth_capital_usd"]
                            ),
                        },
                        prefer="return=minimal",
                    )
                continue

            style = str(genome.get("trading_style") or "day")
            max_hold = (
                swing_max_hold_minutes
                if style == "swing"
                else day_max_hold_minutes
            )
            created = await self._request(
                "POST",
                "agents",
                json_body={
                    "lineage": lineage,
                    "model_provider": "shared-ai",
                    "model_name": "intelligence-v1",
                    "birth_capital_usd": str(birth_capital_usd),
                    "gross_equity_usd": str(birth_capital_usd),
                    "net_equity_usd": str(birth_capital_usd),
                    "peak_net_equity_usd": str(birth_capital_usd),
                    "status": "active",
                    "genome": genome,
                    "execution_mode": "paper",
                    "trading_style": style,
                    "max_holding_minutes": max_hold,
                },
                prefer="return=representation",
            )
            agent_id = str(created[0]["id"])
            await self._request(
                "POST",
                "paper_accounts",
                json_body={
                    "agent_id": agent_id,
                    "cash_balance_usd": str(birth_capital_usd),
                },
                prefer="return=minimal",
            )

        return await self.get_active_agents()

    async def get_active_agents(self) -> list[dict[str, Any]]:
        rows = await self._request(
            "GET",
            "agents",
            params={
                "select": "*",
                "status": "eq.active",
                "execution_mode": "eq.paper",
                "order": "born_at.asc",
            },
        )
        return rows or []

    async def get_colony_risk_net_equity(
        self,
        *,
        risk_date: date,
    ) -> Decimal:
        day_start = datetime.combine(
            risk_date,
            datetime.min.time(),
            tzinfo=timezone.utc,
        ).isoformat()
        rows = await self._request(
            "GET",
            "agents",
            params={
                "select": "net_equity_usd,status,died_at",
                "execution_mode": "eq.paper",
                "or": (
                    f"(status.neq.dead,died_at.gte.{day_start})"
                ),
            },
        )
        return sum(
            (
                Decimal(str(row.get("net_equity_usd") or "0"))
                for row in rows or []
            ),
            Decimal("0"),
        )

    async def get_colony_total_exposure_usd(
        self,
        *,
        exchange: str,
    ) -> Decimal:
        rows = await self._request(
            "GET",
            "paper_positions",
            params={
                "select": "symbol,quantity",
                "quantity": "gt.0",
            },
        )
        prices: dict[str, Decimal] = {}
        exposure = Decimal("0")
        for row in rows or []:
            symbol = str(row["symbol"])
            if symbol not in prices:
                prices[symbol] = await self.get_latest_market_price(
                    exchange=exchange,
                    symbol=symbol,
                )
            exposure += (
                Decimal(str(row["quantity"]))
                * prices[symbol]
            )
        return exposure

    async def list_colony_daily_baselines(
        self,
        *,
        start_date: date,
        end_date: date,
    ) -> list[dict[str, Any]]:
        """Persisted start-of-day colony equity rows, ascending by date.

        Read-only view over the same ``colony_daily_risk`` baselines the
        daily loss guard uses, so period P&L on the dashboard is measured
        against exactly the numbers Risk Guard measured against.
        """

        rows = await self._request(
            "GET",
            "colony_daily_risk",
            params={
                "select": "risk_date,starting_net_equity_usd,created_at",
                "and": (
                    f"(risk_date.gte.{start_date.isoformat()},"
                    f"risk_date.lte.{end_date.isoformat()})"
                ),
                "order": "risk_date.asc",
                "limit": "400",
            },
        )
        baselines: list[dict[str, Any]] = []
        for row in rows or []:
            try:
                baselines.append(
                    {
                        "risk_date": date.fromisoformat(
                            str(row["risk_date"])
                        ),
                        "starting_net_equity_usd": Decimal(
                            str(row["starting_net_equity_usd"])
                        ),
                        "created_at": row.get("created_at"),
                    }
                )
            except (KeyError, ValueError, TypeError):
                continue
        return baselines

    async def list_paper_trades_until(
        self,
        *,
        end_at: datetime,
        limit: int = 50000,
    ) -> list[dict[str, Any]]:
        """PAPER fills from the ``trades`` ledger up to ``end_at``, oldest first."""

        rows = await self._request(
            "GET",
            "trades",
            params={
                "select": (
                    "agent_id,symbol,side,quantity,average_price,"
                    "gross_notional_usd,opened_at"
                ),
                "execution_mode": "eq.paper",
                # P6: replay assumes SPOT (a buy opens).
                "market_type": "eq.SPOT",
                "opened_at": f"lte.{end_at.isoformat()}",
                "order": "opened_at.asc,created_at.asc",
                "limit": str(limit),
            },
        )
        return [dict(row) for row in rows or [] if isinstance(row, dict)]

    async def get_ai_cost_usd_between(
        self,
        *,
        start_at: datetime,
        end_at: datetime,
    ) -> Decimal:
        """Sum of ``ai_usage.cost_usd`` with ``start_at <= created_at < end_at``."""

        rows = await self._request(
            "GET",
            "ai_usage",
            params={
                "select": "cost_usd",
                "and": (
                    f"(created_at.gte.{start_at.isoformat()},"
                    f"created_at.lt.{end_at.isoformat()})"
                ),
                "limit": "100000",
            },
        )
        return sum(
            (Decimal(str(row.get("cost_usd") or "0")) for row in rows or [] if isinstance(row, dict)),
            Decimal("0"),
        )

    async def get_or_create_colony_daily_baseline(
        self,
        *,
        risk_date: date,
        starting_net_equity_usd: Decimal,
    ) -> Decimal:
        date_value = risk_date.isoformat()
        rows = await self._request(
            "GET",
            "colony_daily_risk",
            params={
                "select": "starting_net_equity_usd",
                "risk_date": f"eq.{date_value}",
                "limit": "1",
            },
        )
        if rows:
            return Decimal(
                str(rows[0]["starting_net_equity_usd"])
            )

        await self._request(
            "POST",
            "colony_daily_risk",
            params={"on_conflict": "risk_date"},
            json_body={
                "risk_date": date_value,
                "starting_net_equity_usd": str(
                    max(Decimal("0"), starting_net_equity_usd)
                ),
            },
            prefer="resolution=ignore-duplicates,return=minimal",
        )
        rows = await self._request(
            "GET",
            "colony_daily_risk",
            params={
                "select": "starting_net_equity_usd",
                "risk_date": f"eq.{date_value}",
                "limit": "1",
            },
        )
        if not rows:
            raise ColonyRepositoryError(
                "Colony daily risk baseline was not persisted"
            )
        return Decimal(
            str(rows[0]["starting_net_equity_usd"])
        )

    async def get_agent(self, agent_id: UUID | str) -> dict[str, Any]:
        rows = await self._request(
            "GET",
            "agents",
            params={
                "select": "*",
                "id": f"eq.{agent_id}",
                "limit": "1",
            },
        )
        if not rows:
            raise ColonyRepositoryError(
                f"Agent not found: {agent_id}"
            )
        return rows[0]

    async def mark_agent_dead(
        self,
        *,
        agent_id: UUID | str,
    ) -> None:
        now = datetime.now(timezone.utc).isoformat()
        await self._request(
            "PATCH",
            "agents",
            params={"id": f"eq.{agent_id}"},
            json_body={
                "status": "dead",
                "died_at": now,
                "updated_at": now,
            },
            prefer="return=minimal",
        )

    async def clone_agent(
        self,
        *,
        parent_id: UUID | str,
        child_genome: dict[str, Any],
    ) -> UUID | None:
        headers = {
            **self.headers,
            "Prefer": "return=representation",
        }
        async with httpx.AsyncClient(timeout=20.0) as client:
            response = await client.post(
                f"{self.rest_url}/rpc/clone_paper_agent",
                headers=headers,
                json={
                    "p_parent_id": str(parent_id),
                    "p_child_genome": child_genome,
                },
            )

        if response.status_code >= 400:
            raise ColonyRepositoryError(
                "Supabase clone_paper_agent failed: "
                f"{response.status_code} {response.text[:500]}"
            )

        payload = response.json()
        if payload is None:
            return None
        if isinstance(payload, str):
            return UUID(payload)
        if isinstance(payload, list) and payload:
            value = payload[0]
            if isinstance(value, str):
                return UUID(value)
        return None

    async def get_account(self, agent_id: UUID | str) -> dict[str, Any]:
        rows = await self._request(
            "GET",
            "paper_accounts",
            params={
                "select": "*",
                "agent_id": f"eq.{agent_id}",
                "limit": "1",
            },
        )
        if not rows:
            raise ColonyRepositoryError(
                f"Paper account missing for agent {agent_id}"
            )
        return rows[0]

    async def get_agent_trading_permissions(
        self,
        agent_id: UUID | str,
    ) -> AgentTradingPermissions:
        """Supabase never reads futures permissions: SPOT/LONG only.

        FUTURES needs the transactional PostgreSQL backend (migration 107).
        """
        return default_permissions(agent_id)

    async def get_position(
        self,
        *,
        agent_id: UUID | str,
        symbol: str,
    ) -> dict[str, Any] | None:
        rows = await self._request(
            "GET",
            "paper_positions",
            params={
                "select": "*",
                "agent_id": f"eq.{agent_id}",
                "symbol": f"eq.{symbol}",
                "limit": "1",
            },
        )
        return rows[0] if rows else None

    async def get_open_positions(
        self,
        agent_id: UUID | str,
    ) -> list[dict[str, Any]]:
        rows = await self._request(
            "GET",
            "paper_positions",
            params={
                "select": "*",
                "agent_id": f"eq.{agent_id}",
                "quantity": "gt.0",
            },
        )
        return rows or []

    async def get_latest_market_reference(
        self,
        *,
        exchange: str,
        symbol: str,
    ) -> dict[str, Any]:
        rows = await self._request(
            "GET",
            "market_snapshots",
            params={
                "select": (
                    "last_price,bid_price,ask_price,observed_at,exchange"
                ),
                "exchange": f"eq.{exchange}",
                "symbol": f"eq.{symbol}",
                "order": "observed_at.desc",
                "limit": "1",
            },
        )
        if not rows:
            raise ColonyRepositoryError(
                f"No market price for {exchange} {symbol}"
            )
        return {
            **rows[0],
            "source": exchange,
            "market_observation_id": None,
        }

    async def get_latest_market_price(
        self,
        *,
        exchange: str,
        symbol: str,
    ) -> Decimal:
        reference = await self.get_latest_market_reference(
            exchange=exchange,
            symbol=symbol,
        )
        return Decimal(str(reference["last_price"]))

    async def get_last_trade_at(
        self,
        agent_id: UUID | str,
    ) -> datetime | None:
        rows = await self._request(
            "GET",
            "trades",
            params={
                "select": "created_at",
                "agent_id": f"eq.{agent_id}",
                "order": "created_at.desc",
                "limit": "1",
            },
        )
        if not rows:
            return None
        return datetime.fromisoformat(
            str(rows[0]["created_at"]).replace("Z", "+00:00")
        )

    async def claim_cycle(
        self,
        *,
        agent_id: UUID | str,
        intelligence_run_id: UUID | str,
        decision_context_fingerprint: str,
        allocated_ai_cost_usd: Decimal,
    ) -> dict[str, Any] | None:
        existing = await self._request(
            "GET",
            "agent_cycles",
            params={
                "select": "id",
                "agent_id": f"eq.{agent_id}",
                "decision_context_fingerprint": (
                    f"eq.{decision_context_fingerprint}"
                ),
                "limit": "1",
            },
        )
        if existing:
            return None

        prior_cost = await self._request(
            "GET",
            "agent_cycles",
            params={
                "select": "id",
                "agent_id": f"eq.{agent_id}",
                "intelligence_run_id": f"eq.{intelligence_run_id}",
                "allocated_ai_cost_usd": "gt.0",
                "limit": "1",
            },
        )
        cycle_ai_cost = (
            Decimal("0")
            if prior_cost
            else allocated_ai_cost_usd
        )

        rows = await self._request(
            "POST",
            "agent_cycles",
            json_body={
                "agent_id": str(agent_id),
                "intelligence_run_id": str(intelligence_run_id),
                "status": "processing",
                "allocated_ai_cost_usd": str(cycle_ai_cost),
                "decision_context_fingerprint": (
                    decision_context_fingerprint
                ),
            },
            prefer="return=representation",
        )
        return {
            "id": rows[0]["id"],
            "allocated_ai_cost_usd": cycle_ai_cost,
        }

    async def complete_cycle(
        self,
        *,
        agent_id: UUID | str,
        decision_context_fingerprint: str,
    ) -> None:
        await self._request(
            "PATCH",
            "agent_cycles",
            params={
                "agent_id": f"eq.{agent_id}",
                "decision_context_fingerprint": (
                    f"eq.{decision_context_fingerprint}"
                ),
            },
            json_body={
                "status": "completed",
                "completed_at": datetime.now(
                    timezone.utc
                ).isoformat(),
                "error": None,
            },
            prefer="return=minimal",
        )

    async def fail_cycle(
        self,
        *,
        agent_id: UUID | str,
        decision_context_fingerprint: str,
        error: str,
    ) -> None:
        await self._request(
            "PATCH",
            "agent_cycles",
            params={
                "agent_id": f"eq.{agent_id}",
                "decision_context_fingerprint": (
                    f"eq.{decision_context_fingerprint}"
                ),
            },
            json_body={
                "status": "failed",
                "completed_at": datetime.now(
                    timezone.utc
                ).isoformat(),
                "error": error[:1500],
            },
            prefer="return=minimal",
        )

    async def allocate_ai_cost(
        self,
        *,
        agent_id: UUID | str,
        amount_usd: Decimal,
        intelligence_run_id: UUID | str,
    ) -> None:
        if amount_usd <= 0:
            return

        account = await self.get_account(agent_id)
        cumulative = Decimal(
            str(account["cumulative_ai_cost_usd"])
        ) + amount_usd

        await self._request(
            "PATCH",
            "paper_accounts",
            params={"agent_id": f"eq.{agent_id}"},
            json_body={
                "cumulative_ai_cost_usd": str(cumulative),
                "updated_at": datetime.now(
                    timezone.utc
                ).isoformat(),
            },
            prefer="return=minimal",
        )
        await self._request(
            "POST",
            "agent_ledger",
            json_body={
                "agent_id": str(agent_id),
                "category": "ai_cost",
                "amount_usd": str(-amount_usd),
                "reference_id": str(intelligence_run_id),
                "metadata": {
                    "allocation": "equal_share",
                    "shared_intelligence": True,
                },
            },
            prefer="return=minimal",
        )

    async def save_decision(
        self,
        *,
        agent_id: UUID | str,
        symbol: str,
        action: TradeAction,
        confidence: Decimal,
        rationale: str,
        strategy_score: Decimal,
        strategy_snapshot: dict[str, Any],
        intelligence_run_id: UUID | str | None,
        market_snapshot: dict[str, Any],
    ) -> UUID:
        body: dict[str, Any] = {
            "agent_id": str(agent_id),
            "symbol": symbol,
            "action": action.value,
            "confidence": str(confidence),
            "rationale_summary": rationale[:2000],
            "strategy_score": str(strategy_score),
            "strategy_snapshot": strategy_snapshot,
            "market_snapshot": market_snapshot,
        }
        market_observation_id = market_snapshot.get(
            "market_observation_id"
        )
        if market_observation_id is not None:
            body["market_observation_id"] = int(
                market_observation_id
            )
        if intelligence_run_id is not None:
            body["intelligence_run_id"] = str(
                intelligence_run_id
            )

        rows = await self._request(
            "POST",
            "agent_decisions",
            json_body=body,
            prefer="return=representation",
        )
        return UUID(str(rows[0]["id"]))

    async def save_risk_evaluation(
        self,
        *,
        decision_id: UUID,
        agent_id: UUID | str,
        symbol: str,
        approval: RiskApproval,
        snapshot: dict[str, Any],
    ) -> None:
        await self._request(
            "POST",
            "risk_evaluations",
            json_body={
                "decision_id": str(decision_id),
                "agent_id": str(agent_id),
                "symbol": symbol,
                "requested_action": (
                    approval.requested_action.value
                ),
                "approved_action": (
                    approval.approved_action.value
                    if approval.approved_action
                    else None
                ),
                "approved": approval.approved,
                "reason": approval.reason,
                "confidence": str(approval.confidence),
                "drawdown_pct": str(
                    approval.drawdown_pct
                ),
                "requested_notional_usd": str(
                    approval.requested_notional_usd
                ),
                "approved_notional_usd": str(
                    approval.approved_notional_usd
                ),
                "stop_loss_price_usd": (
                    str(approval.stop_loss_price_usd)
                    if approval.stop_loss_price_usd
                    else None
                ),
                "take_profit_price_usd": (
                    str(approval.take_profit_price_usd)
                    if approval.take_profit_price_usd
                    else None
                ),
                "snapshot": {**snapshot, **approval.audit_snapshot},
            },
            prefer="return=minimal",
        )

    async def apply_fill(
        self,
        *,
        decision_id: UUID,
        agent: dict[str, Any],
        fill: PaperFill,
        approval: RiskApproval,
    ) -> None:
        agent_id = str(agent["id"])
        account = await self.get_account(agent_id)
        now = datetime.now(timezone.utc)

        realized = Decimal(
            str(account["realized_pnl_usd"])
        ) + fill.realized_pnl_usd
        cumulative_fee = Decimal(
            str(account["cumulative_exchange_fee_usd"])
        ) + fill.exchange_fee_usd
        cumulative_slippage = Decimal(
            str(account["cumulative_slippage_cost_usd"])
        ) + fill.slippage_cost_usd

        await self._request(
            "PATCH",
            "paper_accounts",
            params={"agent_id": f"eq.{agent_id}"},
            json_body={
                "cash_balance_usd": str(
                    fill.cash_balance_after_usd
                ),
                "realized_pnl_usd": str(realized),
                "cumulative_exchange_fee_usd": str(
                    cumulative_fee
                ),
                "cumulative_slippage_cost_usd": str(
                    cumulative_slippage
                ),
                "updated_at": now.isoformat(),
            },
            prefer="return=minimal",
        )

        existing = await self.get_position(
            agent_id=agent_id,
            symbol=fill.symbol,
        )
        if fill.position_quantity_after > 0:
            opened_at = (
                existing["opened_at"]
                if existing
                else now.isoformat()
            )
            max_exit_at = (
                existing["max_exit_at"]
                if existing
                else (
                    now
                    + timedelta(
                        minutes=int(
                            agent["max_holding_minutes"]
                        )
                    )
                ).isoformat()
            )
            stop_loss = (
                approval.stop_loss_price_usd
                if approval.stop_loss_price_usd
                else (
                    Decimal(str(
                        existing["stop_loss_price_usd"]
                    ))
                    if existing
                    and existing.get(
                        "stop_loss_price_usd"
                    )
                    else None
                )
            )
            take_profit = (
                approval.take_profit_price_usd
                if approval.take_profit_price_usd
                else (
                    Decimal(str(
                        existing["take_profit_price_usd"]
                    ))
                    if existing
                    and existing.get(
                        "take_profit_price_usd"
                    )
                    else None
                )
            )
            await self._request(
                "POST",
                "paper_positions",
                params={
                    "on_conflict": "agent_id,symbol"
                },
                json_body={
                    "agent_id": agent_id,
                    "symbol": fill.symbol,
                    "quantity": str(
                        fill.position_quantity_after
                    ),
                    "average_entry_price_usd": str(
                        fill.average_entry_price_after_usd
                    ),
                    "opened_at": opened_at,
                    "max_exit_at": max_exit_at,
                    "stop_loss_price_usd": (
                        str(stop_loss)
                        if stop_loss is not None
                        else None
                    ),
                    "take_profit_price_usd": (
                        str(take_profit)
                        if take_profit is not None
                        else None
                    ),
                    "updated_at": now.isoformat(),
                },
                prefer=(
                    "resolution=merge-duplicates,"
                    "return=minimal"
                ),
            )
        elif existing:
            await self._request(
                "DELETE",
                "paper_positions",
                params={
                    "agent_id": f"eq.{agent_id}",
                    "symbol": f"eq.{fill.symbol}",
                },
                prefer="return=minimal",
            )

        side = (
            "buy"
            if fill.action == TradeAction.BUY
            else "sell"
        )
        await self._request(
            "POST",
            "trades",
            json_body={
                "agent_id": agent_id,
                "decision_id": str(decision_id),
                "exchange": "paper",
                "symbol": fill.symbol,
                "side": side,
                "quantity": str(fill.quantity),
                "average_price": str(fill.fill_price_usd),
                "realized_pnl_usd": str(
                    fill.realized_pnl_usd
                ),
                "exchange_fee_usd": str(
                    fill.exchange_fee_usd
                ),
                "slippage_cost_usd": str(
                    fill.slippage_cost_usd
                ),
                "execution_mode": "paper",
                "simulated": True,
                "gross_notional_usd": str(
                    fill.gross_notional_usd
                ),
                "opened_at": now.isoformat(),
                "closed_at": (
                    now.isoformat()
                    if side == "sell"
                    else None
                ),
            },
            prefer="return=minimal",
        )

        ledger_rows: list[dict[str, Any]] = []
        if fill.exchange_fee_usd > 0:
            ledger_rows.append({
                "agent_id": agent_id,
                "category": "exchange_fee",
                "amount_usd": str(
                    -fill.exchange_fee_usd
                ),
                "reference_id": str(decision_id),
            })
        if fill.slippage_cost_usd > 0:
            ledger_rows.append({
                "agent_id": agent_id,
                "category": "slippage_cost",
                "amount_usd": str(
                    -fill.slippage_cost_usd
                ),
                "reference_id": str(decision_id),
            })
        if fill.realized_pnl_usd != 0:
            gross_realized = (
                fill.realized_pnl_usd
                + fill.exchange_fee_usd
            )
            ledger_rows.append({
                "agent_id": agent_id,
                "category": "trading_pnl",
                "amount_usd": str(gross_realized),
                "reference_id": str(decision_id),
            })
        if ledger_rows:
            await self._request(
                "POST",
                "agent_ledger",
                json_body=ledger_rows,
                prefer="return=minimal",
            )

    async def refresh_agent_equity(
        self,
        *,
        agent: dict[str, Any],
        exchange: str,
    ) -> None:
        agent_id = str(agent["id"])
        account = await self.get_account(agent_id)
        positions = await self.get_open_positions(agent_id)
        position_value = Decimal("0")

        for position in positions:
            price = await self.get_latest_market_price(
                exchange=exchange,
                symbol=str(position["symbol"]),
            )
            position_value += (
                Decimal(str(position["quantity"]))
                * price
            )

        gross_equity = (
            Decimal(str(account["cash_balance_usd"]))
            + position_value
        )

        external_costs = (
            Decimal(str(
                account["cumulative_ai_cost_usd"]
            ))
            + Decimal(str(
                account["cumulative_funding_fee_usd"]
            ))
            + Decimal(str(
                account["cumulative_data_cost_usd"]
            ))
        )
        net_equity = max(
            Decimal("0"),
            gross_equity - external_costs,
        )
        peak = max(
            Decimal(str(agent["peak_net_equity_usd"])),
            net_equity,
        )

        await self._request(
            "PATCH",
            "agents",
            params={"id": f"eq.{agent_id}"},
            json_body={
                "gross_equity_usd": str(gross_equity),
                "net_equity_usd": str(net_equity),
                "peak_net_equity_usd": str(peak),
                "updated_at": datetime.now(
                    timezone.utc
                ).isoformat(),
            },
            prefer="return=minimal",
        )
