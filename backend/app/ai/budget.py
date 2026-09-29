from dataclasses import dataclass
from decimal import Decimal
from typing import Awaitable, Callable

import psycopg
from psycopg.rows import dict_row

from app.config import Settings


ZERO = Decimal("0")
SpendReader = Callable[[], Awaitable[tuple[Decimal, Decimal]]]


class AIBudgetBlockedError(RuntimeError):
    pass


class AIBudgetExceededError(AIBudgetBlockedError):
    pass


class AIBudgetUnavailableError(AIBudgetBlockedError):
    pass


@dataclass(frozen=True)
class AIBudgetSnapshot:
    hourly_spend_usd: Decimal
    daily_spend_usd: Decimal
    hourly_limit_usd: Decimal
    daily_limit_usd: Decimal

    @property
    def enabled(self) -> bool:
        return (
            self.hourly_limit_usd > ZERO
            or self.daily_limit_usd > ZERO
        )

    def exceeded_reason(self) -> str | None:
        if (
            self.hourly_limit_usd > ZERO
            and self.hourly_spend_usd >= self.hourly_limit_usd
        ):
            return (
                "hourly AI spend limit reached "
                f"({self.hourly_spend_usd} >= {self.hourly_limit_usd} USD)"
            )
        if (
            self.daily_limit_usd > ZERO
            and self.daily_spend_usd >= self.daily_limit_usd
        ):
            return (
                "daily AI spend limit reached "
                f"({self.daily_spend_usd} >= {self.daily_limit_usd} USD)"
            )
        return None


class AIBudgetGuard:
    def __init__(
        self,
        settings: Settings,
        *,
        spend_reader: SpendReader | None = None,
    ) -> None:
        self.settings = settings
        self._spend_reader = spend_reader or self._read_postgres_spend

    @property
    def enabled(self) -> bool:
        return (
            self.settings.ai_hourly_spend_limit_usd > ZERO
            or self.settings.ai_daily_spend_limit_usd > ZERO
        )

    async def _read_postgres_spend(
        self,
    ) -> tuple[Decimal, Decimal]:
        try:
            async with await psycopg.AsyncConnection.connect(
                self.settings.database_url,
                row_factory=dict_row,
            ) as conn:
                async with conn.cursor() as cur:
                    await cur.execute(
                        """
                        select
                            coalesce(
                                sum(cost_usd) filter (
                                    where created_at >= now() - interval '1 hour'
                                ),
                                0
                            ) as hourly_spend_usd,
                            coalesce(
                                sum(cost_usd) filter (
                                    where created_at >= (
                                        date_trunc(
                                            'day',
                                            now() at time zone 'UTC'
                                        ) at time zone 'UTC'
                                    )
                                ),
                                0
                            ) as daily_spend_usd
                        from public.ai_usage
                        """
                    )
                    row = await cur.fetchone()
        except Exception as exc:
            raise AIBudgetUnavailableError(
                "AI spend budget could not be verified"
            ) from exc

        return (
            Decimal(str((row or {}).get("hourly_spend_usd") or 0)),
            Decimal(str((row or {}).get("daily_spend_usd") or 0)),
        )

    async def snapshot(self) -> AIBudgetSnapshot:
        hourly_limit = self.settings.ai_hourly_spend_limit_usd
        daily_limit = self.settings.ai_daily_spend_limit_usd
        if not self.enabled:
            return AIBudgetSnapshot(
                hourly_spend_usd=ZERO,
                daily_spend_usd=ZERO,
                hourly_limit_usd=hourly_limit,
                daily_limit_usd=daily_limit,
            )

        try:
            hourly_spend, daily_spend = await self._spend_reader()
        except AIBudgetBlockedError:
            raise
        except Exception as exc:
            raise AIBudgetUnavailableError(
                "AI spend budget could not be verified"
            ) from exc

        return AIBudgetSnapshot(
            hourly_spend_usd=hourly_spend,
            daily_spend_usd=daily_spend,
            hourly_limit_usd=hourly_limit,
            daily_limit_usd=daily_limit,
        )

    async def assert_available(
        self,
        *,
        provider: str,
        role: str,
    ) -> AIBudgetSnapshot:
        snapshot = await self.snapshot()
        reason = snapshot.exceeded_reason()
        if reason is not None:
            raise AIBudgetExceededError(
                f"{reason}; provider={provider}; role={role}"
            )
        return snapshot
