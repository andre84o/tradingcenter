from __future__ import annotations

import asyncio
from datetime import date, datetime, timezone
from decimal import Decimal

import pytest
from fastapi.testclient import TestClient

from app import main as main_module
from app.dependencies.auth import require_authenticated_user
from app.main import app
from app.services.portfolio_pnl import (
    PortfolioPeriodError,
    build_portfolio_period_pnl,
    validate_period,
)

NOW = datetime(2026, 10, 19, 21, 0, tzinfo=timezone.utc)


class FakeColony:
    def __init__(self, baselines: dict[str, str], live: str = "530") -> None:
        self.baselines = {
            date.fromisoformat(day): Decimal(value) for day, value in baselines.items()
        }
        self.live = Decimal(live)
        self.calls: list[tuple[date, date]] = []

    async def list_colony_daily_baselines(self, *, start_date, end_date):
        self.calls.append((start_date, end_date))
        return [
            {"risk_date": day, "starting_net_equity_usd": value, "created_at": None}
            for day, value in sorted(self.baselines.items())
            if start_date <= day <= end_date
        ]

    async def get_colony_risk_net_equity(self, *, risk_date):
        assert risk_date == NOW.date()
        return self.live


def _run(coro):
    return asyncio.run(coro)


def test_period_ending_today_uses_live_equity() -> None:
    colony = FakeColony({"2026-10-13": "500", "2026-10-15": "510", "2026-10-19": "520"})
    result = _run(
        build_portfolio_period_pnl(
            colony=colony, start_date=date(2026, 10, 13), end_date=date(2026, 10, 19), now=NOW
        )
    )
    assert result["status"] == "ok"
    assert result["start_equity_usd"] == "500"
    assert result["end_equity_usd"] == "530"
    assert result["pnl_usd"] == "30"
    assert Decimal(result["pnl_pct"]) == Decimal("6")
    assert result["used"] == {"start": "2026-10-13", "end": "2026-10-19", "end_is_live": True}
    assert [p["kind"] for p in result["series"]] == ["day_start"] * 3 + ["live"]
    # the lookup reaches one day past the end so a closed period can use the next baseline
    assert colony.calls == [(date(2026, 10, 13), date(2026, 10, 20))]


def test_closed_period_uses_next_day_baseline_as_close() -> None:
    colony = FakeColony({"2026-10-13": "500", "2026-10-15": "510", "2026-10-16": "505"})
    result = _run(
        build_portfolio_period_pnl(
            colony=colony, start_date=date(2026, 10, 13), end_date=date(2026, 10, 15), now=NOW
        )
    )
    assert result["status"] == "ok"
    assert result["end_equity_usd"] == "505"
    assert result["used"]["end"] == "2026-10-15"
    assert result["used"]["end_is_live"] is False
    assert result["pnl_usd"] == "5"


def test_start_snaps_forward_to_first_available_baseline() -> None:
    colony = FakeColony({"2026-10-15": "510"})
    result = _run(
        build_portfolio_period_pnl(
            colony=colony, start_date=date(2026, 10, 1), end_date=date(2026, 10, 19), now=NOW
        )
    )
    assert result["status"] == "ok"
    assert result["used"]["start"] == "2026-10-15"
    assert result["requested"] == {"start": "2026-10-01", "end": "2026-10-19"}


def test_missing_history_fails_closed() -> None:
    colony = FakeColony({})
    result = _run(
        build_portfolio_period_pnl(
            colony=colony, start_date=date(2026, 10, 1), end_date=date(2026, 10, 19), now=NOW
        )
    )
    assert result["status"] == "insufficient_history"
    assert result["reason"] == "no_baseline_on_or_after_start"
    assert result["pnl_usd"] is None

    colony = FakeColony({"2026-10-13": "500"})
    result = _run(
        build_portfolio_period_pnl(
            colony=colony, start_date=date(2026, 10, 13), end_date=date(2026, 10, 15), now=NOW
        )
    )
    assert result["status"] == "insufficient_history"
    assert result["reason"] == "no_baseline_after_end"


def test_future_end_is_clamped_to_today() -> None:
    colony = FakeColony({"2026-10-19": "520"})
    result = _run(
        build_portfolio_period_pnl(
            colony=colony, start_date=date(2026, 10, 19), end_date=date(2026, 12, 31), now=NOW
        )
    )
    assert result["status"] == "ok"
    assert result["used"]["end"] == "2026-10-19"
    assert result["pnl_usd"] == "10"


def test_period_validation() -> None:
    with pytest.raises(PortfolioPeriodError):
        validate_period(date(2026, 10, 19), date(2026, 10, 18))
    with pytest.raises(PortfolioPeriodError):
        validate_period(date(2025, 1, 1), date(2026, 10, 19))
    validate_period(date(2026, 10, 19), date(2026, 10, 19))


def test_endpoint_validates_and_returns_period(monkeypatch) -> None:
    async def authenticated_user() -> dict[str, str]:
        return {"id": "test-user"}

    colony = FakeColony({"2026-10-13": "500"})
    app.dependency_overrides[require_authenticated_user] = authenticated_user
    monkeypatch.setattr(main_module, "create_colony_repository", lambda settings: colony)
    monkeypatch.setattr(
        "app.services.portfolio_pnl.utc_now", lambda: NOW
    )
    client = TestClient(app)
    try:
        response = client.get("/v1/portfolio/pnl?start=2026-10-13&end=2026-10-19")
        assert response.status_code == 200
        assert response.json()["pnl_usd"] == "30"

        response = client.get("/v1/portfolio/pnl?start=2026-10-19&end=2026-10-13")
        assert response.status_code == 422

        response = client.get("/v1/portfolio/pnl?start=nope&end=2026-10-13")
        assert response.status_code == 422
    finally:
        app.dependency_overrides.clear()


def test_postgres_repository_lists_baselines_with_bounded_query(monkeypatch) -> None:
    from app.services.postgres_repositories import PostgresColonyRepository

    captured: list[tuple[str, tuple]] = []

    async def fake_fetchall(self, sql, params=None):
        captured.append((" ".join(sql.split()), params))
        return [
            {"risk_date": date(2026, 10, 13), "starting_net_equity_usd": Decimal("500"), "created_at": None},
            {"risk_date": "2026-10-14", "starting_net_equity_usd": "510.5", "created_at": None},
        ]

    monkeypatch.setattr(PostgresColonyRepository, "_fetchall", fake_fetchall)
    repository = PostgresColonyRepository.__new__(PostgresColonyRepository)
    rows = _run(
        repository.list_colony_daily_baselines(start_date=date(2026, 10, 13), end_date=date(2026, 10, 20))
    )
    assert [r["risk_date"] for r in rows] == [date(2026, 10, 13), date(2026, 10, 14)]
    assert rows[1]["starting_net_equity_usd"] == Decimal("510.5")
    sql, params = captured[0]
    assert "from public.colony_daily_risk" in sql
    assert "order by risk_date asc" in sql
    assert params == (date(2026, 10, 13), date(2026, 10, 20))


def test_both_colony_repositories_expose_the_baseline_listing() -> None:
    from app.services.colony_repository import SupabaseColonyRepository
    from app.services.postgres_repositories import PostgresColonyRepository

    for cls in (SupabaseColonyRepository, PostgresColonyRepository):
        assert callable(getattr(cls, "list_colony_daily_baselines"))
        assert callable(getattr(cls, "get_colony_risk_net_equity"))
