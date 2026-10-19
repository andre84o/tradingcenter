from __future__ import annotations

from contextlib import asynccontextmanager
from typing import Any, AsyncIterator

from psycopg import AsyncConnection
from psycopg.rows import dict_row

from app.services.champion_health import evaluate_champion_health


class ChampionHealthRepositoryError(RuntimeError):
    pass


class PostgresChampionHealthRepository:
    def __init__(self, *, database_url: str) -> None:
        if not database_url:
            raise ValueError("DATABASE_URL is required for Champion Health")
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

    async def get_current_health(
        self,
        *,
        outcome_limit: int = 80,
    ) -> dict[str, Any]:
        if not 10 <= outcome_limit <= 500:
            raise ValueError("outcome_limit must be between 10 and 500")
        try:
            async with self._connection() as conn:
                async with conn.cursor() as cur:
                    await cur.execute(
                        """
                        select
                          ch.id as champion_history_id,
                          ch.strategy_version_id,
                          ch.action,
                          ch.created_at as champion_since,
                          sv.version as strategy_version,
                          sv.lineage,
                          act.activation_id,
                          act.execution_authority_status
                        from public.champion_history ch
                        join public.strategy_versions sv
                          on sv.id = ch.strategy_version_id
                        left join public.current_paper_strategy_activations act
                          on act.champion_history_id = ch.id
                        order by ch.created_at desc, ch.id desc
                        limit 1
                        """
                    )
                    champion = await cur.fetchone()
                    if champion is None:
                        return {
                            "version": "champion-health-trading-only-v2",
                            "status": "NO_CHAMPION",
                            "authority": {
                                "observational_only": True,
                                "automatic_rollback": False,
                            },
                        }

                    await cur.execute(
                        """
                        select
                          id,
                          closed_at,
                          outcome,
                          net_return_pct,
                          excess_return_pct,
                          net_trade_pnl_usd,
                          economic_pnl_after_entry_ai_cost_usd,
                          mfe_pct,
                          mae_pct
                        from public.trade_learning_outcomes
                        where entry_strategy_version_id = %s
                          and closed_at >= %s
                        order by closed_at desc, id desc
                        limit %s
                        """,
                        (
                            champion["strategy_version_id"],
                            champion["champion_since"],
                            outcome_limit,
                        ),
                    )
                    outcomes = [
                        dict(row)
                        for row in await cur.fetchall()
                    ]
                    outcomes.reverse()

                    health = evaluate_champion_health(
                        strategy_version_id=str(
                            champion["strategy_version_id"]
                        ),
                        outcomes=outcomes,
                    )
                    return {
                        **health,
                        "champion": dict(champion),
                    }
        except Exception as exc:
            raise ChampionHealthRepositoryError(
                f"Champion Health read failed: {exc}"
            ) from exc


__all__ = [
    "ChampionHealthRepositoryError",
    "PostgresChampionHealthRepository",
]
