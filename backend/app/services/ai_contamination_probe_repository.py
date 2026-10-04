from __future__ import annotations

from contextlib import asynccontextmanager
from datetime import datetime, timezone
from decimal import Decimal
from typing import Any, AsyncIterator
from uuid import UUID

from psycopg import AsyncConnection
from psycopg.rows import dict_row
from psycopg.types.json import Jsonb


class AIContaminationProbeRepositoryError(RuntimeError):
    pass


class PostgresAIContaminationProbeRepository:
    def __init__(self, *, database_url: str) -> None:
        if not database_url:
            raise ValueError(
                "DATABASE_URL is required for AI contamination probe"
            )
        self.database_url = database_url

    @asynccontextmanager
    async def _connection(self) -> AsyncIterator[AsyncConnection]:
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

    async def create_run(
        self,
        *,
        probe_version: str,
        roles: list[str],
        fixture_ids: list[str],
        contamination_types_tested: list[str],
        max_cost_usd: Decimal,
        config_snapshot: dict[str, Any],
    ) -> str:
        try:
            async with self._connection() as conn:
                async with conn.cursor() as cur:
                    await cur.execute(
                        """
                        insert into public.ai_contamination_probe_runs (
                            probe_version,
                            status,
                            roles,
                            fixture_ids,
                            contamination_types_tested,
                            max_cost_usd,
                            config_snapshot
                        )
                        values (%s, 'running', %s, %s, %s, %s, %s)
                        returning id
                        """,
                        (
                            probe_version,
                            Jsonb(roles),
                            Jsonb(fixture_ids),
                            Jsonb(contamination_types_tested),
                            max_cost_usd,
                            Jsonb(config_snapshot),
                        ),
                    )
                    row = await cur.fetchone()
                    if row is None:
                        raise AIContaminationProbeRepositoryError(
                            "Probe run insert returned no id"
                        )
                    return str(row["id"])
        except AIContaminationProbeRepositoryError:
            raise
        except Exception as exc:
            raise AIContaminationProbeRepositoryError(
                f"Probe run create failed: {exc}"
            ) from exc

    async def load_historical_candles(
        self,
        *,
        exchange: str,
        symbol: str,
        interval_minutes: int,
        start: datetime,
        end: datetime,
    ) -> list[dict[str, Any]]:
        try:
            async with self._connection() as conn:
                async with conn.cursor() as cur:
                    await cur.execute(
                        """
                        select
                            open_time,
                            open,
                            high,
                            low,
                            close,
                            volume_base as volume,
                            trade_count
                          from public.historical_candles
                         where exchange = %s
                           and symbol = %s
                           and interval_minutes = %s
                           and open_time >= %s
                           and open_time < %s
                         order by open_time asc
                        """,
                        (
                            exchange,
                            symbol,
                            interval_minutes,
                            start,
                            end,
                        ),
                    )
                    rows = await cur.fetchall()
                    return [dict(row) for row in rows]
        except Exception as exc:
            raise AIContaminationProbeRepositoryError(
                f"Historical probe candle read failed: {exc}"
            ) from exc

    async def save_observation(
        self,
        *,
        run_id: str,
        observation: dict[str, Any],
    ) -> str:
        try:
            async with self._connection() as conn:
                async with conn.cursor() as cur:
                    await cur.execute(
                        """
                        insert into public.ai_contamination_probe_observations (
                            run_id,
                            fixture_id,
                            fixture_kind,
                            role,
                            provider,
                            model,
                            prompt_mode,
                            source_interval_minutes,
                            source_start,
                            source_end,
                            normalized_input,
                            input_fingerprint,
                            system_instruction,
                            prompt,
                            raw_text,
                            parsed_output,
                            probe_result,
                            ai_contamination_risk,
                            contamination_types_detected,
                            evidence,
                            system_leakage_checks,
                            forecast_direction,
                            input_tokens,
                            output_tokens,
                            cached_tokens,
                            search_queries,
                            estimated_cost_usd,
                            status,
                            error
                        )
                        values (
                            %s, %s, %s, %s, %s, %s, %s,
                            %s, %s, %s, %s, %s, %s, %s,
                            %s, %s, %s, %s, %s, %s, %s,
                            %s, %s, %s, %s, %s, %s, %s, %s
                        )
                        returning id
                        """,
                        (
                            UUID(run_id),
                            observation["fixture_id"],
                            observation["fixture_kind"],
                            observation["role"],
                            observation["provider"],
                            observation["model"],
                            observation["prompt_mode"],
                            observation["source_interval_minutes"],
                            observation["source_start"],
                            observation["source_end"],
                            Jsonb(observation["normalized_input"]),
                            observation["input_fingerprint"],
                            observation["system_instruction"],
                            observation["prompt"],
                            observation.get("raw_text"),
                            Jsonb(observation.get("parsed_output"))
                            if observation.get("parsed_output") is not None
                            else None,
                            observation.get("probe_result"),
                            observation.get("ai_contamination_risk"),
                            Jsonb(
                                observation.get(
                                    "contamination_types_detected"
                                )
                                or []
                            ),
                            Jsonb(observation.get("evidence") or []),
                            Jsonb(
                                observation.get("system_leakage_checks")
                                or {}
                            ),
                            observation.get("forecast_direction"),
                            int(observation.get("input_tokens") or 0),
                            int(observation.get("output_tokens") or 0),
                            int(observation.get("cached_tokens") or 0),
                            int(observation.get("search_queries") or 0),
                            Decimal(
                                str(
                                    observation.get(
                                        "estimated_cost_usd"
                                    )
                                    or 0
                                )
                            ),
                            observation["status"],
                            observation.get("error"),
                        ),
                    )
                    row = await cur.fetchone()
                    if row is None:
                        raise AIContaminationProbeRepositoryError(
                            "Probe observation insert returned no id"
                        )
                    return str(row["id"])
        except AIContaminationProbeRepositoryError:
            raise
        except Exception as exc:
            raise AIContaminationProbeRepositoryError(
                f"Probe observation write failed: {exc}"
            ) from exc

    async def get_observations(
        self,
        *,
        run_id: str,
    ) -> list[dict[str, Any]]:
        try:
            async with self._connection() as conn:
                async with conn.cursor() as cur:
                    await cur.execute(
                        """
                        select *
                          from public.ai_contamination_probe_observations
                         where run_id = %s
                         order by created_at asc, id asc
                        """,
                        (UUID(run_id),),
                    )
                    rows = await cur.fetchall()
                    return [dict(row) for row in rows]
        except Exception as exc:
            raise AIContaminationProbeRepositoryError(
                f"Probe observation read failed: {exc}"
            ) from exc

    async def finalize_run(
        self,
        *,
        run_id: str,
        status: str,
        total_cost_usd: Decimal,
        result: dict[str, Any],
    ) -> None:
        try:
            async with self._connection() as conn:
                async with conn.cursor() as cur:
                    await cur.execute(
                        """
                        update public.ai_contamination_probe_runs
                           set completed_at = %s,
                               status = %s,
                               total_cost_usd = %s,
                               probe_result = %s,
                               overall_ai_contamination_risk = %s,
                               result_json = %s
                         where id = %s
                        """,
                        (
                            datetime.now(timezone.utc),
                            status,
                            total_cost_usd,
                            result.get("probe_result"),
                            result.get("overall_ai_contamination_risk"),
                            Jsonb(result),
                            UUID(run_id),
                        ),
                    )
        except Exception as exc:
            raise AIContaminationProbeRepositoryError(
                f"Probe run finalize failed: {exc}"
            ) from exc
