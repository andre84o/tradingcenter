from __future__ import annotations

from contextlib import asynccontextmanager
from typing import Any, AsyncIterator

from psycopg import AsyncConnection
from psycopg.rows import dict_row
from psycopg.types.json import Jsonb


class ConfidenceCalibrationRepositoryError(RuntimeError):
    pass


class PostgresConfidenceCalibrationRepository:
    def __init__(self, *, database_url: str) -> None:
        if not database_url:
            raise ValueError(
                "DATABASE_URL is required for confidence calibration"
            )
        self.database_url = database_url

    @asynccontextmanager
    async def _connection(
        self,
    ) -> AsyncIterator[AsyncConnection]:
        conn = await AsyncConnection.connect(
            self.database_url,
            row_factory=dict_row,
        )
        try:
            yield conn
            await conn.commit()
        except Exception:
            await conn.rollback()
            raise
        finally:
            await conn.close()

    async def get_pending_sources(
        self,
        *,
        calibration_version: str,
        limit: int = 500,
    ) -> list[dict[str, Any]]:
        try:
            async with self._connection() as conn:
                async with conn.cursor() as cur:
                    await cur.execute(
                        """
                        select
                          t.id,
                          t.position_episode_id,
                          t.agent_id,
                          a.lineage,
                          t.symbol,
                          t.entry_strategy_version_id,
                          t.entry_market_regime,
                          t.economic_pnl_after_entry_ai_cost_usd,
                          t.closed_at,
                          entry_decision.id as entry_decision_id,
                          entry_decision.action as entry_action,
                          entry_decision.confidence as entry_confidence
                        from public.trade_learning_outcomes t
                        join public.agents a
                          on a.id = t.agent_id
                        join lateral (
                          select
                            d.id,
                            d.action,
                            d.confidence,
                            d.created_at
                          from public.agent_decisions d
                          where d.id = any(t.entry_decision_ids)
                          order by d.created_at asc, d.id asc
                          limit 1
                        ) entry_decision on true
                        left join public.confidence_calibration_observations o
                          on o.trade_learning_outcome_id = t.id
                         and o.calibration_version = %s
                        where o.id is null
                          and entry_decision.action = 'buy'
                          and entry_decision.confidence is not null
                          and entry_decision.confidence >= 0
                          and entry_decision.confidence <= 1
                        order by t.closed_at asc, t.id asc
                        limit %s
                        """,
                        (calibration_version, limit),
                    )
                    return [
                        dict(row)
                        for row in await cur.fetchall()
                    ]
        except Exception as exc:
            raise ConfidenceCalibrationRepositoryError(
                f"confidence calibration source read failed: {exc}"
            ) from exc

    async def save_observation(
        self,
        observation: dict[str, Any],
    ) -> bool:
        try:
            async with self._connection() as conn:
                async with conn.cursor() as cur:
                    await cur.execute(
                        """
                        insert into public.confidence_calibration_observations (
                          calibration_version,
                          trade_learning_outcome_id,
                          position_episode_id,
                          entry_decision_id,
                          agent_id,
                          lineage,
                          symbol,
                          strategy_version_id,
                          primary_regime,
                          confidence,
                          success,
                          economic_pnl_usd,
                          brier_component,
                          closed_at
                        )
                        values (
                          %s, %s, %s, %s, %s, %s, %s,
                          %s, %s, %s, %s, %s, %s, %s
                        )
                        on conflict (
                          calibration_version,
                          trade_learning_outcome_id
                        )
                        do nothing
                        returning id
                        """,
                        (
                            observation["calibration_version"],
                            observation["trade_learning_outcome_id"],
                            observation.get("position_episode_id"),
                            observation["entry_decision_id"],
                            observation["agent_id"],
                            observation["lineage"],
                            observation["symbol"],
                            observation.get("strategy_version_id"),
                            observation["primary_regime"],
                            observation["confidence"],
                            observation["success"],
                            observation["economic_pnl_usd"],
                            observation["brier_component"],
                            observation["closed_at"],
                        ),
                    )
                    return await cur.fetchone() is not None
        except Exception as exc:
            raise ConfidenceCalibrationRepositoryError(
                f"confidence calibration observation write failed: {exc}"
            ) from exc

    async def list_observations(
        self,
        *,
        calibration_version: str,
    ) -> list[dict[str, Any]]:
        try:
            async with self._connection() as conn:
                async with conn.cursor() as cur:
                    await cur.execute(
                        """
                        select
                          trade_learning_outcome_id,
                          position_episode_id,
                          entry_decision_id,
                          agent_id,
                          lineage,
                          symbol,
                          strategy_version_id,
                          primary_regime,
                          confidence,
                          success,
                          economic_pnl_usd,
                          brier_component,
                          closed_at
                        from public.confidence_calibration_observations
                        where calibration_version = %s
                        order by closed_at asc, id asc
                        """,
                        (calibration_version,),
                    )
                    return [
                        dict(row)
                        for row in await cur.fetchall()
                    ]
        except Exception as exc:
            raise ConfidenceCalibrationRepositoryError(
                f"confidence calibration observation read failed: {exc}"
            ) from exc

    async def get_latest_run(self) -> dict[str, Any] | None:
        try:
            async with self._connection() as conn:
                async with conn.cursor() as cur:
                    await cur.execute(
                        """
                        select
                          id,
                          calibration_version,
                          observation_count,
                          minimum_scope_samples,
                          trained_through_closed_at,
                          summary,
                          summary_fingerprint,
                          created_at
                        from public.confidence_calibration_runs
                        order by created_at desc, id desc
                        limit 1
                        """
                    )
                    row = await cur.fetchone()
                    return dict(row) if row else None
        except Exception as exc:
            raise ConfidenceCalibrationRepositoryError(
                f"confidence calibration run read failed: {exc}"
            ) from exc

    async def save_run(
        self,
        summary: dict[str, Any],
    ) -> bool:
        try:
            async with self._connection() as conn:
                async with conn.cursor() as cur:
                    await cur.execute(
                        """
                        insert into public.confidence_calibration_runs (
                          calibration_version,
                          observation_count,
                          minimum_scope_samples,
                          trained_through_closed_at,
                          summary,
                          summary_fingerprint,
                          execution_authority
                        )
                        values (%s, %s, %s, %s, %s, %s, false)
                        on conflict (summary_fingerprint)
                        do nothing
                        returning id
                        """,
                        (
                            summary["calibration_version"],
                            summary["observation_count"],
                            summary["minimum_scope_samples"],
                            summary.get("trained_through_closed_at"),
                            Jsonb(summary),
                            summary["summary_fingerprint"],
                        ),
                    )
                    return await cur.fetchone() is not None
        except Exception as exc:
            raise ConfidenceCalibrationRepositoryError(
                f"confidence calibration run write failed: {exc}"
            ) from exc
