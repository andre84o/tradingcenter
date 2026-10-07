from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime, timezone
from typing import Protocol


class Clock(Protocol):
    def now(self) -> datetime:
        ...


@dataclass(frozen=True)
class SystemClock:
    def now(self) -> datetime:
        return datetime.now(timezone.utc)


@dataclass(frozen=True)
class FixedClock:
    value: datetime

    def now(self) -> datetime:
        current = self.value
        if current.tzinfo is None:
            current = current.replace(tzinfo=timezone.utc)
        return current.astimezone(timezone.utc)


SYSTEM_CLOCK = SystemClock()


def utc_now() -> datetime:
    return SYSTEM_CLOCK.now()


__all__ = [
    "Clock",
    "FixedClock",
    "SYSTEM_CLOCK",
    "SystemClock",
    "utc_now",
]
