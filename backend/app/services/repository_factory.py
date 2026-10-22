from __future__ import annotations

from app.config import Settings
from app.services.backtest_repository import SupabaseBacktestRepository
from app.services.colony_repository import SupabaseColonyRepository
from app.services.dashboard_repository import SupabaseDashboardRepository
from app.services.historical_data import SupabaseHistoricalDataRepository
from app.services.intelligence_repository import SupabaseIntelligenceRepository
from app.services.market_data.repository import SupabaseMarketDataRepository
from app.services.quant_repository import SupabaseQuantRepository


def create_market_data_repository(settings: Settings):
    if settings.database_backend == "postgres":
        from app.services.postgres_repositories import (
            PostgresMarketDataRepository,
        )
        return PostgresMarketDataRepository(
            database_url=settings.database_url
        )
    return SupabaseMarketDataRepository(
        supabase_url=settings.supabase_url,
        secret_key=settings.supabase_secret_key,
    )


def create_quant_repository(settings: Settings):
    if settings.database_backend == "postgres":
        from app.services.postgres_repositories import (
            PostgresQuantRepository,
        )
        return PostgresQuantRepository(
            database_url=settings.database_url
        )
    return SupabaseQuantRepository(
        supabase_url=settings.supabase_url,
        secret_key=settings.supabase_secret_key,
    )


def create_colony_repository(settings: Settings):
    if settings.database_backend == "postgres":
        from app.services.postgres_repositories import (
            PostgresColonyRepository,
        )
        fx_converter = None
        if (
            settings.market_data_provider == "okx"
            and settings.execution_mode.value == "paper"
            and settings.okx_paper_cutover_enabled
        ):
            from app.services.market_data.paper_usdc_fx import (
                PaperUSDQuoteConverter,
                USDCUSDOracle,
            )
            fx_converter = PaperUSDQuoteConverter(
                USDCUSDOracle(api_url=settings.kraken_api_url)
            )
        repository = PostgresColonyRepository(
            database_url=settings.database_url,
            paper_fx_converter=fx_converter,
        )
        if settings.okx_futures_market_data_enabled:
            # Futures equity/exposure valuation of USDC-settled positions
            # (docs/okx-futures-long-short.md, "Futures in equity and
            # exposure"). Off by default; without it only USD/USD futures
            # can be valued and everything else fails closed.
            from app.services.futures_paper_market_data import (
                usdc_fx_resolver,
            )
            from app.services.market_data.paper_usdc_fx import USDCUSDOracle

            repository.futures_fx_resolver = usdc_fx_resolver(
                USDCUSDOracle(api_url=settings.kraken_api_url)
            )
        return repository
    return SupabaseColonyRepository(
        supabase_url=settings.supabase_url,
        secret_key=settings.supabase_secret_key,
    )


def create_intelligence_repository(settings: Settings):
    if settings.database_backend == "postgres":
        from app.services.postgres_repositories import (
            PostgresIntelligenceRepository,
        )
        return PostgresIntelligenceRepository(
            database_url=settings.database_url
        )
    return SupabaseIntelligenceRepository(
        supabase_url=settings.supabase_url,
        secret_key=settings.supabase_secret_key,
    )


def create_backtest_repository(settings: Settings):
    if settings.database_backend == "postgres":
        from app.services.postgres_repositories import (
            PostgresBacktestRepository,
        )
        return PostgresBacktestRepository(
            database_url=settings.database_url
        )
    return SupabaseBacktestRepository(
        supabase_url=settings.supabase_url,
        secret_key=settings.supabase_secret_key,
    )


def create_historical_data_repository(settings: Settings):
    if settings.database_backend == "postgres":
        from app.services.postgres_repositories import (
            PostgresHistoricalDataRepository,
        )
        return PostgresHistoricalDataRepository(
            database_url=settings.database_url
        )
    return SupabaseHistoricalDataRepository(
        supabase_url=settings.supabase_url,
        secret_key=settings.supabase_secret_key,
    )


def create_dashboard_repository(settings: Settings):
    if settings.database_backend == "postgres":
        from app.services.postgres_repositories import (
            PostgresDashboardRepository,
        )
        return PostgresDashboardRepository(
            database_url=settings.database_url
        )
    return SupabaseDashboardRepository(
        supabase_url=settings.supabase_url,
        secret_key=settings.supabase_secret_key,
    )


def create_research_results_repository(settings: Settings):
    if settings.database_backend != "postgres":
        raise ValueError("Research results require PostgreSQL")
    from app.services.research_results_repository import (
        PostgresResearchResultsRepository,
    )
    return PostgresResearchResultsRepository(
        database_url=settings.database_url
    )
