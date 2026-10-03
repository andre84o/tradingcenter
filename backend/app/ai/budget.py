from dataclasses import dataclass
from decimal import Decimal
from typing import Awaitable, Callable

import psycopg
from psycopg.rows import dict_row

from app.config import Settings


ZERO = Decimal("0")
PROVIDER_BUDGET_PROVIDERS = (
    "deepseek",
    "anthropic",
    "openai",
    "gemini",
    "kimi",
)
SpendReader = Callable[[], Awaitable[tuple[Decimal, Decimal]]]
ProviderSpendReader = Callable[
    [str],
    Awaitable[tuple[Decimal, Decimal]],
]


class AIBudgetBlockedError(RuntimeError):
    pass


class AIBudgetExceededError(AIBudgetBlockedError):
    pass


class AIProviderBudgetExceededError(AIBudgetExceededError):
    def __init__(self, *, provider: str, reason: str) -> None:
        self.provider = provider
        self.reason = reason
        super().__init__(f"{reason}; provider={provider}")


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
                "global hourly AI spend limit reached "
                f"({self.hourly_spend_usd} >= "
                f"{self.hourly_limit_usd} USD)"
            )
        if (
            self.daily_limit_usd > ZERO
            and self.daily_spend_usd >= self.daily_limit_usd
        ):
            return (
                "global daily AI spend limit reached "
                f"({self.daily_spend_usd} >= "
                f"{self.daily_limit_usd} USD)"
            )
        return None


@dataclass(frozen=True)
class AIProviderBudgetSnapshot:
    provider: str
    hourly_spend_usd: Decimal
    daily_spend_usd: Decimal
    hourly_soft_limit_usd: Decimal
    hourly_hard_limit_usd: Decimal
    daily_soft_limit_usd: Decimal
    daily_hard_limit_usd: Decimal

    @property
    def enabled(self) -> bool:
        return any(
            value > ZERO
            for value in (
                self.hourly_soft_limit_usd,
                self.hourly_hard_limit_usd,
                self.daily_soft_limit_usd,
                self.daily_hard_limit_usd,
            )
        )

    def hard_exceeded_reason(self) -> str | None:
        if (
            self.hourly_hard_limit_usd > ZERO
            and self.hourly_spend_usd
            >= self.hourly_hard_limit_usd
        ):
            return (
                "hourly provider AI spend hard limit reached "
                f"({self.hourly_spend_usd} >= "
                f"{self.hourly_hard_limit_usd} USD)"
            )
        if (
            self.daily_hard_limit_usd > ZERO
            and self.daily_spend_usd
            >= self.daily_hard_limit_usd
        ):
            return (
                "daily provider AI spend hard limit reached "
                f"({self.daily_spend_usd} >= "
                f"{self.daily_hard_limit_usd} USD)"
            )
        return None

    def soft_warning_reason(self) -> str | None:
        if self.hard_exceeded_reason() is not None:
            return None
        if (
            self.hourly_soft_limit_usd > ZERO
            and self.hourly_spend_usd
            >= self.hourly_soft_limit_usd
        ):
            return (
                "hourly provider AI spend soft limit reached "
                f"({self.hourly_spend_usd} >= "
                f"{self.hourly_soft_limit_usd} USD)"
            )
        if (
            self.daily_soft_limit_usd > ZERO
            and self.daily_spend_usd
            >= self.daily_soft_limit_usd
        ):
            return (
                "daily provider AI spend soft limit reached "
                f"({self.daily_spend_usd} >= "
                f"{self.daily_soft_limit_usd} USD)"
            )
        return None

    @property
    def status(self) -> str:
        if not self.enabled:
            return "disabled"
        if self.hard_exceeded_reason() is not None:
            return "hard_limit"
        if self.soft_warning_reason() is not None:
            return "soft_limit"
        return "ok"


class AIBudgetGuard:
    def __init__(
        self,
        settings: Settings,
        *,
        spend_reader: SpendReader | None = None,
        provider_spend_reader: ProviderSpendReader | None = None,
    ) -> None:
        self.settings = settings
        self._spend_reader = spend_reader or self._read_postgres_spend
        self._provider_spend_reader = (
            provider_spend_reader
            or self._read_postgres_provider_spend
        )

    @property
    def enabled(self) -> bool:
        return (
            self.settings.ai_hourly_spend_limit_usd > ZERO
            or self.settings.ai_daily_spend_limit_usd > ZERO
        )

    @property
    def provider_budget_enabled(self) -> bool:
        return any(
            any(value > ZERO for value in limits.values())
            for limits in (
                self.settings.ai_provider_budget_limits(provider)
                for provider in PROVIDER_BUDGET_PROVIDERS
            )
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

    async def _read_postgres_provider_spend(
        self,
        provider: str,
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
                        where provider = %s
                        """,
                        (provider,),
                    )
                    row = await cur.fetchone()
        except Exception as exc:
            raise AIBudgetUnavailableError(
                "Provider AI spend budget could not be verified "
                f"for provider={provider}"
            ) from exc

        return (
            Decimal(str((row or {}).get("hourly_spend_usd") or 0)),
            Decimal(str((row or {}).get("daily_spend_usd") or 0)),
        )

    async def _read_postgres_provider_spends(
        self,
    ) -> dict[str, tuple[Decimal, Decimal]]:
        placeholders = ", ".join(
            "%s" for _ in PROVIDER_BUDGET_PROVIDERS
        )
        query = f"""
            select
                provider,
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
            where provider in ({placeholders})
            group by provider
        """
        try:
            async with await psycopg.AsyncConnection.connect(
                self.settings.database_url,
                row_factory=dict_row,
            ) as conn:
                async with conn.cursor() as cur:
                    await cur.execute(
                        query,
                        PROVIDER_BUDGET_PROVIDERS,
                    )
                    rows = await cur.fetchall()
        except Exception as exc:
            raise AIBudgetUnavailableError(
                "Provider AI spend budgets could not be verified"
            ) from exc

        return {
            str(row["provider"]): (
                Decimal(str(row.get("hourly_spend_usd") or 0)),
                Decimal(str(row.get("daily_spend_usd") or 0)),
            )
            for row in rows
        }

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

    def _provider_snapshot(
        self,
        *,
        provider: str,
        hourly_spend: Decimal,
        daily_spend: Decimal,
    ) -> AIProviderBudgetSnapshot:
        limits = self.settings.ai_provider_budget_limits(provider)
        return AIProviderBudgetSnapshot(
            provider=provider,
            hourly_spend_usd=hourly_spend,
            daily_spend_usd=daily_spend,
            hourly_soft_limit_usd=limits["hourly_soft"],
            hourly_hard_limit_usd=limits["hourly_hard"],
            daily_soft_limit_usd=limits["daily_soft"],
            daily_hard_limit_usd=limits["daily_hard"],
        )

    async def provider_snapshot(
        self,
        provider: str,
    ) -> AIProviderBudgetSnapshot:
        normalized = provider.strip().lower()
        limits = self.settings.ai_provider_budget_limits(normalized)
        enabled = any(value > ZERO for value in limits.values())
        if not enabled:
            return self._provider_snapshot(
                provider=normalized,
                hourly_spend=ZERO,
                daily_spend=ZERO,
            )

        try:
            hourly_spend, daily_spend = (
                await self._provider_spend_reader(normalized)
            )
        except AIBudgetBlockedError:
            raise
        except Exception as exc:
            raise AIBudgetUnavailableError(
                "Provider AI spend budget could not be verified "
                f"for provider={normalized}"
            ) from exc

        return self._provider_snapshot(
            provider=normalized,
            hourly_spend=hourly_spend,
            daily_spend=daily_spend,
        )

    async def provider_snapshots(
        self,
    ) -> list[AIProviderBudgetSnapshot]:
        if not self.provider_budget_enabled:
            return [
                self._provider_snapshot(
                    provider=provider,
                    hourly_spend=ZERO,
                    daily_spend=ZERO,
                )
                for provider in PROVIDER_BUDGET_PROVIDERS
            ]

        spends = await self._read_postgres_provider_spends()
        return [
            self._provider_snapshot(
                provider=provider,
                hourly_spend=spends.get(
                    provider,
                    (ZERO, ZERO),
                )[0],
                daily_spend=spends.get(
                    provider,
                    (ZERO, ZERO),
                )[1],
            )
            for provider in PROVIDER_BUDGET_PROVIDERS
        ]

    async def assert_available(
        self,
        *,
        provider: str,
        role: str,
    ) -> AIBudgetSnapshot:
        normalized_provider = provider.strip().lower()
        provider_budget = await self.provider_snapshot(
            normalized_provider
        )
        provider_hard_reason = (
            provider_budget.hard_exceeded_reason()
        )
        if provider_hard_reason is not None:
            raise AIProviderBudgetExceededError(
                provider=normalized_provider,
                reason=provider_hard_reason,
            )

        provider_soft_reason = (
            provider_budget.soft_warning_reason()
        )
        if provider_soft_reason is not None:
            print(
                "[ai-budget] provider soft limit warning "
                f"provider={normalized_provider} role={role} "
                f"reason={provider_soft_reason}",
                flush=True,
            )

        snapshot = await self.snapshot()
        reason = snapshot.exceeded_reason()
        if reason is not None:
            raise AIBudgetExceededError(
                f"{reason}; provider={normalized_provider}; role={role}"
            )
        return snapshot
