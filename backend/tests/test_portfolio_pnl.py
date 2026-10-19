from __future__ import annotations

import asyncio
from datetime import date, datetime, timezone
from decimal import Decimal

import pytest
from fastapi.testclient import TestClient

from app import main as main_module
from app.dependencies.auth import require_authenticated_user
from app.main import app
from app.services.colony_repository import ColonyRepositoryError
from app.services.portfolio_pnl import (
    PortfolioPeriodError,
    build_portfolio_period_pnl,
    replay_exposure,
    summarize_loss,
    validate_period,
)

NOW = datetime(2026, 10, 19, 21, 0, tzinfo=timezone.utc)
UTC = timezone.utc


class FakeColony:
    def __init__(
        self,
        baselines: dict[str, str],
        live: str = "530",
        trades: list[dict] | None = None,
        ai_cost: str = "1.25",
        live_exposure: str = "240",
    ) -> None:
        self.baselines = {
            date.fromisoformat(day): Decimal(value) for day, value in baselines.items()
        }
        self.live = Decimal(live)
        self.trades = trades or []
        self.ai_cost = Decimal(ai_cost)
        self.live_exposure = Decimal(live_exposure)
        self.calls: list[tuple[date, date]] = []
        self.ai_calls: list[tuple[datetime, datetime]] = []
        self.trade_calls: list[datetime] = []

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

    async def list_paper_trades_until(self, *, end_at, limit=50000):
        self.trade_calls.append(end_at)
        return [t for t in self.trades if t["opened_at"] <= end_at]

    async def get_colony_total_exposure_usd(self, *, exchange):
        assert exchange == "kraken"
        return self.live_exposure

    async def get_ai_cost_usd_between(self, *, start_at, end_at):
        self.ai_calls.append((start_at, end_at))
        return self.ai_cost


def _run(coro):
    return asyncio.run(coro)


def _trade(day: int, hour: int, side: str, qty: str, price: str, agent="a1", symbol="BTC/USD"):
    return {
        "agent_id": agent,
        "symbol": symbol,
        "side": side,
        "quantity": Decimal(qty),
        "average_price": Decimal(price),
        "gross_notional_usd": Decimal(qty) * Decimal(price),
        "opened_at": datetime(2026, 10, day, hour, 0, tzinfo=UTC),
    }


# ---------------------------------------------------------------- P&L core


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
    # a closed period has no live exposure or limit
    assert "current_usd" not in result["exposure"]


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


# ---------------------------------------------------------------- loss


def test_loss_reports_worst_day_against_cap_and_max_drawdown() -> None:
    series = [
        {"date": date(2026, 10, 13), "equity_usd": Decimal("500"), "kind": "day_start"},
        {"date": date(2026, 10, 14), "equity_usd": Decimal("520"), "kind": "day_start"},
        {"date": date(2026, 10, 15), "equity_usd": Decimal("470"), "kind": "day_start"},  # 14th lost 50
        {"date": date(2026, 10, 16), "equity_usd": Decimal("480"), "kind": "day_start"},
        {"date": date(2026, 10, 19), "equity_usd": Decimal("490"), "kind": "day_start"},  # gap 17-18
        {"date": date(2026, 10, 19), "equity_usd": Decimal("485"), "kind": "live"},
    ]
    loss = summarize_loss(series=series, max_daily_loss_pct=Decimal("0.10"))
    assert loss["available"] is True
    assert loss["days_measured"] == 4  # 13, 14, 15 and live 19
    assert loss["gaps"] == 1
    worst = loss["worst_day"]
    assert worst["date"] == date(2026, 10, 14)
    assert worst["loss_usd"] == Decimal("50")
    assert worst["cap_usd"] == Decimal("52.0")
    assert worst["cap_utilization_pct"].quantize(Decimal("0.1")) == Decimal("96.2")
    assert worst["is_live"] is False
    assert loss["max_drawdown_usd"] == Decimal("50")
    assert loss["max_drawdown_peak_at"] == date(2026, 10, 14)
    assert loss["max_drawdown_trough_at"] == date(2026, 10, 15)


def test_loss_counts_today_live_change_as_a_day() -> None:
    series = [
        {"date": date(2026, 10, 19), "equity_usd": Decimal("500"), "kind": "day_start"},
        {"date": date(2026, 10, 19), "equity_usd": Decimal("488"), "kind": "live"},
    ]
    loss = summarize_loss(series=series, max_daily_loss_pct=Decimal("0"))
    assert loss["worst_day"]["loss_usd"] == Decimal("12")
    assert loss["worst_day"]["is_live"] is True
    assert loss["worst_day"]["cap_utilization_pct"] is None


def test_loss_without_points_is_unavailable() -> None:
    assert summarize_loss(series=[], max_daily_loss_pct=Decimal("0.1"))["available"] is False


# ---------------------------------------------------------------- exposure


def test_exposure_replays_ledger_at_entry_cost_and_tracks_peak_in_period() -> None:
    trades = [
        _trade(10, 9, "buy", "0.01", "80000"),            # before period: 800 open
        _trade(14, 10, "buy", "0.01", "82000"),           # 800 + 820 = 1620
        _trade(14, 12, "buy", "0.5", "2400", symbol="ETH/USD"),  # +1200 = 2820 peak
        _trade(15, 9, "sell", "0.02", "83000"),           # BTC closed at avg cost 1620 -> 1200
        _trade(16, 9, "sell", "0.5", "2500", symbol="ETH/USD"),  # 0
    ]
    exposure = replay_exposure(
        trades=trades,
        start_at=datetime(2026, 10, 13, tzinfo=UTC),
        end_at=datetime(2026, 10, 19, 21, tzinfo=UTC),
    )
    assert exposure["available"] is True
    assert exposure["basis"] == "entry_cost"
    assert exposure["peak_usd"] == Decimal("2820")
    assert exposure["peak_at"] == datetime(2026, 10, 14, 12, tzinfo=UTC)
    assert exposure["end_usd"] == Decimal("0")
    assert exposure["fills_considered"] == 5
    assert exposure["fills_in_period"] == 4
    assert exposure["open_lots_at_end"] == 0


def test_exposure_carried_into_period_counts_from_period_start() -> None:
    trades = [_trade(10, 9, "buy", "0.01", "80000")]
    exposure = replay_exposure(
        trades=trades,
        start_at=datetime(2026, 10, 13, tzinfo=UTC),
        end_at=datetime(2026, 10, 19, tzinfo=UTC),
    )
    assert exposure["peak_usd"] == Decimal("800")
    assert exposure["peak_at"] == datetime(2026, 10, 13, tzinfo=UTC)
    assert exposure["fills_in_period"] == 0


def test_exposure_never_goes_negative_on_unmatched_sell() -> None:
    trades = [_trade(14, 9, "sell", "1", "100")]
    exposure = replay_exposure(
        trades=trades,
        start_at=datetime(2026, 10, 13, tzinfo=UTC),
        end_at=datetime(2026, 10, 19, tzinfo=UTC),
    )
    assert exposure["peak_usd"] == Decimal("0")
    assert exposure["end_usd"] == Decimal("0")


# ---------------------------------------------------------------- full summary


def test_summary_includes_loss_exposure_and_ai_cost_with_live_limits() -> None:
    trades = [_trade(14, 10, "buy", "0.01", "82000")]
    colony = FakeColony(
        {"2026-10-13": "500", "2026-10-14": "520", "2026-10-15": "470", "2026-10-19": "520"},
        live="530",
        trades=trades,
        ai_cost="3.5",
        live_exposure="810",
    )
    result = _run(
        build_portfolio_period_pnl(
            colony=colony,
            start_date=date(2026, 10, 13),
            end_date=date(2026, 10, 19),
            now=NOW,
            max_daily_loss_pct=Decimal("0.10"),
            max_exposure_pct=Decimal("0.60"),
        )
    )
    assert result["status"] == "ok"
    assert result["loss"]["worst_day"]["date"] == "2026-10-14"
    assert result["loss"]["worst_day"]["loss_usd"] == "50"
    assert result["loss"]["max_daily_loss_pct"] == "10.00"
    assert result["exposure"]["peak_usd"] == "820.00"
    assert result["exposure"]["current_usd"] == "810"
    assert result["exposure"]["limit_usd"] == "318.00"
    assert result["ai_cost"] == {
        "available": True,
        "cost_usd": "3.5",
        "from": "2026-10-13T00:00:00+00:00",
        "to": NOW.isoformat(),
    }
    assert colony.ai_calls == [(datetime(2026, 10, 13, tzinfo=UTC), NOW)]
    assert colony.trade_calls == [NOW]


def test_closed_period_bounds_trades_and_ai_cost_to_period_end() -> None:
    colony = FakeColony({"2026-10-13": "500", "2026-10-16": "505"})
    _run(
        build_portfolio_period_pnl(
            colony=colony, start_date=date(2026, 10, 13), end_date=date(2026, 10, 15), now=NOW
        )
    )
    end_at = datetime(2026, 10, 16, tzinfo=UTC)
    assert colony.ai_calls == [(datetime(2026, 10, 13, tzinfo=UTC), end_at)]
    assert colony.trade_calls == [end_at]


def test_failing_secondary_source_does_not_hide_pnl() -> None:
    class Broken(FakeColony):
        async def list_paper_trades_until(self, *, end_at, limit=50000):
            raise ColonyRepositoryError("trades down")

        async def get_ai_cost_usd_between(self, *, start_at, end_at):
            raise ColonyRepositoryError("ai_usage down")

    colony = Broken({"2026-10-13": "500"})
    result = _run(
        build_portfolio_period_pnl(
            colony=colony, start_date=date(2026, 10, 13), end_date=date(2026, 10, 19), now=NOW
        )
    )
    assert result["status"] == "ok"
    assert result["pnl_usd"] == "30"
    assert result["exposure"]["available"] is False
    assert "trades down" in result["exposure"]["reason"]
    assert result["ai_cost"]["available"] is False


# ---------------------------------------------------------------- endpoint + repos


def test_endpoint_validates_and_returns_period(monkeypatch) -> None:
    async def authenticated_user() -> dict[str, str]:
        return {"id": "test-user"}

    colony = FakeColony({"2026-10-13": "500"})
    app.dependency_overrides[require_authenticated_user] = authenticated_user
    monkeypatch.setattr(main_module, "create_colony_repository", lambda settings: colony)
    monkeypatch.setattr("app.services.portfolio_pnl.utc_now", lambda: NOW)
    client = TestClient(app)
    try:
        response = client.get("/v1/portfolio/pnl?start=2026-10-13&end=2026-10-19")
        assert response.status_code == 200
        body = response.json()
        assert body["pnl_usd"] == "30"
        assert body["ai_cost"]["cost_usd"] == "1.25"
        assert body["exposure"]["current_usd"] == "240"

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


def test_postgres_repository_reads_paper_trades_and_ai_cost(monkeypatch) -> None:
    from app.services.postgres_repositories import PostgresColonyRepository

    captured: list[tuple[str, tuple]] = []

    async def fake_fetchall(self, sql, params=None):
        captured.append((" ".join(sql.split()), params))
        return [{"agent_id": "a1", "symbol": "BTC/USD", "side": "buy", "quantity": Decimal("1"),
                 "average_price": Decimal("2"), "gross_notional_usd": Decimal("2"), "opened_at": NOW}]

    async def fake_fetchone(self, sql, params=None):
        captured.append((" ".join(sql.split()), params))
        return {"total": Decimal("4.25")}

    monkeypatch.setattr(PostgresColonyRepository, "_fetchall", fake_fetchall)
    monkeypatch.setattr(PostgresColonyRepository, "_fetchone", fake_fetchone)
    repository = PostgresColonyRepository.__new__(PostgresColonyRepository)

    trades = _run(repository.list_paper_trades_until(end_at=NOW))
    assert trades[0]["symbol"] == "BTC/USD"
    sql, params = captured[0]
    assert "from public.trades" in sql and "execution_mode = 'paper'" in sql
    assert "order by opened_at asc" in sql
    assert params == (NOW, 50000)

    start = datetime(2026, 10, 13, tzinfo=UTC)
    cost = _run(repository.get_ai_cost_usd_between(start_at=start, end_at=NOW))
    assert cost == Decimal("4.25")
    sql, params = captured[1]
    assert "from public.ai_usage" in sql and "created_at >= %s" in sql and "created_at < %s" in sql
    assert params == (start, NOW)


def test_both_colony_repositories_expose_the_period_sources() -> None:
    from app.services.colony_repository import SupabaseColonyRepository
    from app.services.postgres_repositories import PostgresColonyRepository

    for cls in (SupabaseColonyRepository, PostgresColonyRepository):
        for name in (
            "list_colony_daily_baselines",
            "get_colony_risk_net_equity",
            "get_colony_total_exposure_usd",
            "list_paper_trades_until",
            "get_ai_cost_usd_between",
        ):
            assert callable(getattr(cls, name)), f"{cls.__name__} lacks {name}"
