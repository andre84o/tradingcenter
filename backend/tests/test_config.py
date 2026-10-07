from decimal import Decimal
import pytest
from pydantic import ValidationError

from app.config import Settings


def test_default_paper_seed_birth_capital_is_1000() -> None:
    settings = Settings()

    assert settings.agent_birth_capital_usd == Decimal("1000")


def test_default_analysis_timeframes_separate_macro_structure() -> None:
    settings = Settings()

    assert settings.quant_timeframe_list == [1, 5, 15, 60]
    assert settings.macro_structure_timeframe_list == [240, 1440]
    assert settings.analysis_timeframe_list == [
        1,
        5,
        15,
        60,
        240,
        1440,
    ]


def test_macro_structure_timeframes_must_be_supported() -> None:
    with pytest.raises(ValidationError):
        Settings(macro_structure_timeframes="240,999")


def test_news_research_is_disabled_by_default() -> None:
    settings = Settings()

    assert settings.news_research_enabled is False
    assert settings.market_event_feeds_enabled is False
    assert settings.python_chief_trader_enabled is True
    assert settings.macro_analysis_cache_seconds == 10800
    assert settings.critic_high_risk_size_multiplier == 0.50


def test_alpha_vantage_news_is_disabled_by_default() -> None:
    settings = Settings()

    assert settings.alpha_vantage_news_enabled is False


def test_gdelt_news_is_disabled_by_default() -> None:
    settings = Settings()

    assert settings.gdelt_news_enabled is False


def test_economic_calendar_is_disabled_by_default_and_requires_key() -> None:
    settings = Settings()

    assert settings.trading_economics_calendar_enabled is False
    assert settings.trading_economics_api_key == ""

    with pytest.raises(
        ValidationError,
        match="TRADING_ECONOMICS_API_KEY",
    ):
        Settings(trading_economics_calendar_enabled=True)


def test_market_event_freshness_window_defaults_to_24_hours() -> None:
    settings = Settings()

    assert settings.market_event_max_age_hours == 24


def test_market_event_freshness_window_is_bounded() -> None:
    with pytest.raises(
        ValidationError,
        match="MARKET_EVENT_MAX_AGE_HOURS",
    ):
        Settings(market_event_max_age_hours=0)

    with pytest.raises(
        ValidationError,
        match="MARKET_EVENT_MAX_AGE_HOURS",
    ):
        Settings(market_event_max_age_hours=169)


def test_ai_kill_switches_default_on_and_map_by_role() -> None:
    settings = Settings()

    assert settings.deepseek_quant_enabled is True
    assert settings.claude_macro_enabled is True
    assert settings.claude_critic_enabled is True
    assert settings.openai_synthesis_enabled is True
    assert settings.ai_role_enabled("quant") is True
    assert settings.ai_role_enabled("macro") is True
    assert settings.ai_role_enabled("critic") is True
    assert settings.ai_role_enabled("synthesis") is True

    disabled = Settings(
        deepseek_quant_enabled=False,
        claude_macro_enabled=False,
        claude_critic_enabled=False,
        openai_synthesis_enabled=False,
    )
    assert disabled.ai_role_enabled("quant") is False
    assert disabled.ai_role_enabled("macro") is False
    assert disabled.ai_role_enabled("critic") is False
    assert disabled.ai_role_enabled("synthesis") is False
    assert disabled.ai_role_enabled("chief_trader") is True


def test_research_validation_defaults_cover_full_history() -> None:
    settings = Settings()

    assert settings.research_validation_start_date == "2019-01-01"
    assert settings.research_validation_end_date == "2026-07-01"
    assert settings.research_backtest_days == 180
    assert settings.research_walk_forward_train_days == 365
    assert settings.research_walk_forward_test_days == 90
    assert settings.research_challenger_min_windows == 4
    assert settings.research_challenger_min_trades == 10
    assert settings.research_challenger_max_drawdown_pct == 20


def test_research_validation_rejects_reversed_dates() -> None:
    with pytest.raises(
        ValidationError,
        match="RESEARCH_VALIDATION_END_DATE",
    ):
        Settings(
            research_validation_start_date="2026-01-01",
            research_validation_end_date="2025-01-01",
        )


def test_learning_is_disabled_by_default() -> None:
    settings = Settings()

    assert settings.learning_enabled is False
    assert settings.learning_auto_paper_analysis_enabled is False
    assert settings.learning_horizon_list == [
        15,
        30,
        60,
        240,
        1440,
    ]


def test_learning_requires_local_postgres_backend() -> None:
    with pytest.raises(
        ValidationError,
        match="LEARNING_ENABLED requires DATABASE_BACKEND=postgres",
    ):
        Settings(learning_enabled=True)


def test_auto_paper_analysis_requires_learning_engine() -> None:
    with pytest.raises(
        ValidationError,
        match="LEARNING_AUTO_PAPER_ANALYSIS_ENABLED",
    ):
        Settings(
            learning_auto_paper_analysis_enabled=True,
        )


def test_learning_rejects_duplicate_horizons() -> None:
    with pytest.raises(
        ValidationError,
        match="cannot contain duplicates",
    ):
        Settings(
            learning_horizons_minutes="15,15,60",
        )



def test_provider_budget_limits_are_explicit_and_shared_by_provider() -> None:
    settings = Settings(
        database_backend="postgres",
        database_url="postgresql://test",
        ai_anthropic_hourly_soft_limit_usd="0.40",
        ai_anthropic_hourly_hard_limit_usd="0.50",
        ai_anthropic_daily_soft_limit_usd="1.60",
        ai_anthropic_daily_hard_limit_usd="2.00",
    )

    assert settings.ai_provider_budget_limits("anthropic") == {
        "hourly_soft": Decimal("0.40"),
        "hourly_hard": Decimal("0.50"),
        "daily_soft": Decimal("1.60"),
        "daily_hard": Decimal("2.00"),
    }


def test_provider_soft_limit_cannot_exceed_hard_limit() -> None:
    with pytest.raises(
        ValidationError,
        match="soft limit cannot exceed hard limit",
    ):
        Settings(
            database_backend="postgres",
            database_url="postgresql://test",
            ai_deepseek_hourly_soft_limit_usd="0.60",
            ai_deepseek_hourly_hard_limit_usd="0.50",
        )


def test_provider_soft_limit_requires_hard_limit() -> None:
    with pytest.raises(
        ValidationError,
        match="soft limit requires a hard limit",
    ):
        Settings(
            database_backend="postgres",
            database_url="postgresql://test",
            ai_openai_daily_soft_limit_usd="0.40",
        )


def test_provider_budget_requires_postgres() -> None:
    with pytest.raises(
        ValidationError,
        match="AI provider spend limits require",
    ):
        Settings(
            ai_openai_hourly_soft_limit_usd="0.08",
            ai_openai_hourly_hard_limit_usd="0.10",
        )


def test_champion_paper_activation_defaults_fully_disabled() -> None:
    settings = Settings()

    assert settings.paper_champion_activation_enabled is False
    assert settings.paper_automatic_rollback_enabled is False
    assert settings.paper_champion_health_halt_enabled is False
    assert settings.paper_champion_execution_enabled is False


def test_champion_paper_activation_requires_postgres_and_promotion_gate() -> None:
    with pytest.raises(
        ValidationError,
        match="PAPER_CHAMPION_ACTIVATION_ENABLED requires DATABASE_BACKEND=postgres",
    ):
        Settings(
            paper_shadow_enabled=True,
            paper_promotion_gate_enabled=True,
            paper_champion_activation_enabled=True,
        )

    with pytest.raises(
        ValidationError,
        match="PAPER_CHAMPION_ACTIVATION_ENABLED requires PAPER_PROMOTION_GATE_ENABLED=true",
    ):
        Settings(
            database_backend="postgres",
            database_url="postgresql://test",
            paper_champion_activation_enabled=True,
        )


def test_automatic_rollback_requires_activation_enabled() -> None:
    with pytest.raises(
        ValidationError,
        match=(
            "PAPER_AUTOMATIC_ROLLBACK_ENABLED requires "
            "PAPER_CHAMPION_ACTIVATION_ENABLED=true"
        ),
    ):
        Settings(
            database_backend="postgres",
            database_url="postgresql://test",
            paper_automatic_rollback_enabled=True,
        )


def test_champion_health_halt_requires_automatic_rollback() -> None:
    with pytest.raises(
        ValidationError,
        match=(
            "PAPER_CHAMPION_HEALTH_HALT_ENABLED requires "
            "PAPER_AUTOMATIC_ROLLBACK_ENABLED=true"
        ),
    ):
        Settings(
            database_backend="postgres",
            database_url="postgresql://test",
            paper_champion_health_halt_enabled=True,
        )


def test_champion_paper_execution_requires_activation_enabled() -> None:
    with pytest.raises(
        ValidationError,
        match="PAPER_CHAMPION_EXECUTION_ENABLED requires PAPER_CHAMPION_ACTIVATION_ENABLED=true",
    ):
        Settings(
            database_backend="postgres",
            database_url="postgresql://test",
            paper_champion_execution_enabled=True,
        )


def test_champion_paper_execution_requires_paper_mode() -> None:
    with pytest.raises(
        ValidationError,
        match="PAPER_CHAMPION_EXECUTION_ENABLED requires EXECUTION_MODE=paper",
    ):
        Settings(
            database_backend="postgres",
            database_url="postgresql://test",
            execution_mode="live",
            live_trading_enabled=True,
            exchange_provider="kraken",
            paper_shadow_enabled=True,
            paper_promotion_gate_enabled=True,
            paper_champion_activation_enabled=True,
            paper_champion_execution_enabled=True,
        )



def test_isolated_research_runner_defaults_are_safe() -> None:
    settings = Settings()

    assert settings.research_isolated_runner_enabled is False
    assert settings.research_runner_poll_seconds == 10
    assert settings.research_walk_forward_workers == 1


def test_research_walk_forward_workers_are_hard_capped_at_three() -> None:
    with pytest.raises(
        ValidationError,
        match="RESEARCH_WALK_FORWARD_WORKERS",
    ):
        Settings(research_walk_forward_workers=4)


def test_entry_market_reference_freshness_defaults_to_ten_seconds() -> None:
    settings = Settings()

    assert settings.entry_market_reference_max_age_seconds == 10


def test_entry_market_reference_freshness_window_is_bounded() -> None:
    with pytest.raises(
        ValidationError,
        match="ENTRY_MARKET_REFERENCE_MAX_AGE_SECONDS",
    ):
        Settings(entry_market_reference_max_age_seconds=1)

    with pytest.raises(
        ValidationError,
        match="ENTRY_MARKET_REFERENCE_MAX_AGE_SECONDS",
    ):
        Settings(entry_market_reference_max_age_seconds=301)
