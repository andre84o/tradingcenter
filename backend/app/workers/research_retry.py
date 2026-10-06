from __future__ import annotations


RESEARCH_RETRY_BASE_SECONDS = 60
RESEARCH_RETRY_MAX_SECONDS = 15 * 60


def research_retry_delay_seconds(attempt: int) -> int:
    return min(
        RESEARCH_RETRY_BASE_SECONDS
        * (2 ** max(0, attempt - 1)),
        RESEARCH_RETRY_MAX_SECONDS,
    )


__all__ = [
    "RESEARCH_RETRY_BASE_SECONDS",
    "RESEARCH_RETRY_MAX_SECONDS",
    "research_retry_delay_seconds",
]
