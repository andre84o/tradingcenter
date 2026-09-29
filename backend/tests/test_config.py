import pytest
from pydantic import ValidationError

from app.config import Settings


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


def test_learning_rejects_duplicate_horizons() -> None:
    with pytest.raises(
        ValidationError,
        match="cannot contain duplicates",
    ):
        Settings(
            learning_horizons_minutes="15,15,60",
        )
