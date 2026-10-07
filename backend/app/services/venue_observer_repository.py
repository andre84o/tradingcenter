from __future__ import annotations

from contextlib import asynccontextmanager
from typing import Any, AsyncIterator

from psycopg import AsyncConnection
from psycopg.rows import dict_row
from psycopg.types.json import Jsonb


class VenueObserverRepositoryError(RuntimeError):
    pass


class PostgresVenueObserverRepository:
    def __init__(self, *, database_url: str) -> None:
        if not database_url:
            raise ValueError(
                "DATABASE_URL is required for venue observer"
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

    async def save_observation(
        self,
        observation: dict[str, Any],
    ) -> None:
        try:
            async with self._connection() as conn:
                async with conn.cursor() as cur:
                    await cur.execute(
                        """
                        insert into public.venue_market_observations (
                            venue,
                            instrument_id,
                            base_asset,
                            quote_asset,
                            observed_at,
                            bbo_observed_at,
                            book_observed_at,
                            best_bid,
                            best_ask,
                            mid_price,
                            spread_quote,
                            spread_bps,
                            bid_size_base,
                            ask_size_base,
                            bid_depth_quote,
                            ask_depth_quote,
                            depth_levels,
                            bids,
                            asks,
                            source,
                            provenance
                        )
                        values (
                            %s, %s, %s, %s, %s, %s, %s,
                            %s, %s, %s, %s, %s, %s, %s,
                            %s, %s, %s, %s, %s, %s, %s
                        )
                        """,
                        (
                            observation["venue"],
                            observation["instrument_id"],
                            observation["base_asset"],
                            observation["quote_asset"],
                            observation["observed_at"],
                            observation["bbo_observed_at"],
                            observation["book_observed_at"],
                            observation["best_bid"],
                            observation["best_ask"],
                            observation["mid_price"],
                            observation["spread_quote"],
                            observation["spread_bps"],
                            observation["bid_size_base"],
                            observation["ask_size_base"],
                            observation["bid_depth_quote"],
                            observation["ask_depth_quote"],
                            observation["depth_levels"],
                            Jsonb(observation["bids"]),
                            Jsonb(observation["asks"]),
                            observation["source"],
                            Jsonb(
                                observation.get("provenance") or {}
                            ),
                        ),
                    )
        except Exception as exc:
            raise VenueObserverRepositoryError(
                f"Venue observation write failed: {exc}"
            ) from exc
