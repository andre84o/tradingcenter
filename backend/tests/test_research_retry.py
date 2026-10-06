from __future__ import annotations

from app.workers.research_retry import (
    research_retry_delay_seconds,
)


def test_research_retry_delay_is_exponential_and_capped() -> None:
    assert research_retry_delay_seconds(0) == 60
    assert research_retry_delay_seconds(1) == 60
    assert research_retry_delay_seconds(2) == 120
    assert research_retry_delay_seconds(3) == 240
    assert research_retry_delay_seconds(4) == 480
    assert research_retry_delay_seconds(5) == 900
    assert research_retry_delay_seconds(6) == 900
    assert research_retry_delay_seconds(20) == 900
