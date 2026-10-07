from __future__ import annotations

from contextlib import asynccontextmanager
from datetime import datetime, timezone
from typing import Any, AsyncIterator

from psycopg import AsyncConnection
from psycopg.rows import dict_row
from psycopg.types.json import Jsonb


class MarketIntelligenceSnapshotRepositoryError(RuntimeError):
    pass


class PostgresMarketIntelligenceSnapshotRepository:
    def __init__(self, *, database_url: str) -> None:
        if not database_url:
            raise ValueError(
                "DATABASE_URL is required for market intelligence snapshots"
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

    @staticmethod
    def _decorate(
        row: dict[str, Any],
        *,
        max_age_seconds: int | None = None,
    ) -> dict[str, Any]:
        now = datetime.now(timezone.utc)
        observed_at = row.get("observed_at")
        freshness_seconds = None
        if isinstance(observed_at, datetime):
            freshness_seconds = max(
                0.0,
                (now - observed_at).total_seconds(),
            )
        is_fresh = (
            freshness_seconds is not None
            and (
                max_age_seconds is None
                or freshness_seconds <= max_age_seconds
            )
        )
        return {
            **row,
            "freshness_seconds": freshness_seconds,
            "is_fresh": is_fresh,
            "authority": {
                "execution_authority": False,
                "paper_mutation_authority": False,
                "risk_guard_mutation_authority": False,
                "promotion_authority": False,
                "live_execution_authority": False,
            },
        }

    async def save_snapshot(
        self,
        *,
        snapshot: dict[str, Any],
    ) -> tuple[dict[str, Any], bool]:
        try:
            async with self._connection() as conn:
                async with conn.cursor() as cur:
                    await cur.execute(
                        """
                        insert into public.market_intelligence_snapshots (
                          schema_version,
                          observed_at,
                          available_at,
                          symbols,
                          source_manifest,
                          news_context,
                          macro_context,
                          snapshot_fingerprint
                        )
                        values (%s, %s, %s, %s, %s, %s, %s, %s)
                        on conflict (snapshot_fingerprint) do nothing
                        returning *
                        """,
                        (
                            snapshot["schema_version"],
                            snapshot["observed_at"],
                            snapshot["available_at"],
                            snapshot["symbols"],
                            Jsonb(snapshot["source_manifest"]),
                            Jsonb(snapshot["news_context"]),
                            Jsonb(snapshot["macro_context"]),
                            snapshot["snapshot_fingerprint"],
                        ),
                    )
                    row = await cur.fetchone()
                    created = row is not None
                    if row is None:
                        await cur.execute(
                            """
                            select *
                            from public.market_intelligence_snapshots
                            where snapshot_fingerprint = %s
                            """,
                            (snapshot["snapshot_fingerprint"],),
                        )
                        row = await cur.fetchone()
                    if row is None:
                        raise MarketIntelligenceSnapshotRepositoryError(
                            "market intelligence snapshot returned no row"
                        )
                    return self._decorate(dict(row)), created
        except MarketIntelligenceSnapshotRepositoryError:
            raise
        except Exception as exc:
            raise MarketIntelligenceSnapshotRepositoryError(
                f"market intelligence snapshot write failed: {exc}"
            ) from exc

    async def link_intelligence_run(
        self,
        *,
        intelligence_run_id,
        snapshot_id,
    ) -> dict[str, Any]:
        try:
            async with self._connection() as conn:
                async with conn.cursor() as cur:
                    await cur.execute(
                        """
                        insert into public.intelligence_market_intelligence_snapshots (
                          intelligence_run_id,
                          snapshot_id
                        )
                        values (%s, %s)
                        on conflict (intelligence_run_id) do nothing
                        returning intelligence_run_id, snapshot_id, linked_at
                        """,
                        (intelligence_run_id, snapshot_id),
                    )
                    row = await cur.fetchone()
                    if row is None:
                        await cur.execute(
                            """
                            select intelligence_run_id, snapshot_id, linked_at
                            from public.intelligence_market_intelligence_snapshots
                            where intelligence_run_id = %s
                            """,
                            (intelligence_run_id,),
                        )
                        row = await cur.fetchone()
                    if row is None:
                        raise MarketIntelligenceSnapshotRepositoryError(
                            "Intelligence snapshot link returned no row"
                        )
                    if row["snapshot_id"] != snapshot_id:
                        raise MarketIntelligenceSnapshotRepositoryError(
                            "Intelligence run is already bound to another "
                            "market intelligence snapshot"
                        )
                    return dict(row)
        except MarketIntelligenceSnapshotRepositoryError:
            raise
        except Exception as exc:
            raise MarketIntelligenceSnapshotRepositoryError(
                f"Intelligence snapshot link failed: {exc}"
            ) from exc

    async def get_latest(
        self,
        *,
        max_age_seconds: int | None = None,
    ) -> dict[str, Any] | None:
        try:
            async with self._connection() as conn:
                async with conn.cursor() as cur:
                    await cur.execute(
                        """
                        select *
                        from public.market_intelligence_snapshots
                        where available_at <= now()
                        order by observed_at desc, created_at desc, id desc
                        limit 1
                        """
                    )
                    row = await cur.fetchone()
                    if row is None:
                        return None
                    return self._decorate(
                        dict(row),
                        max_age_seconds=max_age_seconds,
                    )
        except Exception as exc:
            raise MarketIntelligenceSnapshotRepositoryError(
                f"market intelligence snapshot read failed: {exc}"
            ) from exc

    async def get_latest_fresh(
        self,
        *,
        max_age_seconds: int,
    ) -> dict[str, Any] | None:
        if max_age_seconds <= 0:
            raise ValueError(
                "max_age_seconds must be positive"
            )
        row = await self.get_latest(
            max_age_seconds=max_age_seconds
        )
        if row is None or row.get("is_fresh") is not True:
            return None
        return row
