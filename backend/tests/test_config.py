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
    assert settings.python_chief_trader_enabled is False
