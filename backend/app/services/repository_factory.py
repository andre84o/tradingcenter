from __future__ import annotations

from typing import Any

from app.config import Settings
from app.services.backtest_repository import SupabaseBacktestRepository
from app.services.colony_repository import SupabaseColonyRepository
from app.services.dashboard_repository import SupabaseDashboardRepository
from app.services.historical_data import SupabaseHistoricalDataRepository
from app.services.intelligence_repository import SupabaseIntelligenceRepository
from app.services.market_data.repository import SupabaseMarketDataRepository
from app.services.postgres_repositories import (
    PostgresBacktestRepository,
    PostgresColonyRepository,
    PostgresDashboardRepository,
    PostgresHistoricalDataRepository,
    PostgresIntelligenceRepository,
    PostgresMarketDataRepository,
    PostgresQuantRepository,
)
from app.services.quant_repository import SupabaseQuantRepository


def _postgres(settings: Settings, cls: type[Any]) -> Any:
    return cls(database_url=settings.database_url)


def create_market_data_repository(settings: Settings):
    if settings.database_backend == "postgres":
        return _postgres(settings, PostgresMarketDataRepository)
    return SupabaseMarketDataRepository(
        supabase_url=settings.supabase_url,
        secret_key=settings.supabase_secret_key,
    )


def create_quant_repository(settings: Settings):
    if settings.database_backend == "postgres":
        return _postgres(settings, PostgresQuantRepository)
    return SupabaseQuantRepository(
        supabase_url=settings.supabase_url,
        secret_key=settings.supabase_secret_key,
    )


def create_colony_repository(settings: Settings):
    if settings.database_backend == "postgres":
        return _postgres(settings, PostgresColonyRepository)
    return SupabaseColonyRepository(
        supabase_url=settings.supabase_url,
        secret_key=settings.supabase_secret_key,
    )


def create_intelligence_repository(settings: Settings):
    if settings.database_backend == "postgres":
        return _postgres(settings, PostgresIntelligenceRepository)
    return SupabaseIntelligenceRepository(
        supabase_url=settings.supabase_url,
        secret_key=settings.supabase_secret_key,
    )


def create_backtest_repository(settings: Settings):
    if settings.database_backend == "postgres":
        return _postgres(settings, PostgresBacktestRepository)
    return SupabaseBacktestRepository(
        supabase_url=settings.supabase_url,
        secret_key=settings.supabase_secret_key,
    )


def create_historical_data_repository(settings: Settings):
    if settings.database_backend == "postgres":
        return _postgres(settings, PostgresHistoricalDataRepository)
    return SupabaseHistoricalDataRepository(
        supabase_url=settings.supabase_url,
        secret_key=settings.supabase_secret_key,
    )


def create_dashboard_repository(settings: Settings):
    if settings.database_backend == "postgres":
        return _postgres(settings, PostgresDashboardRepository)
    return SupabaseDashboardRepository(
        supabase_url=settings.supabase_url,
        secret_key=settings.supabase_secret_key,
    )
