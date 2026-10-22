from datetime import datetime, timedelta, timezone
from decimal import Decimal
from types import SimpleNamespace
from uuid import uuid4

from app.domain.models import ExecutionMode
from app.services import paper_protective_execution as protective_module
from app.services.execution import PaperExecutionVenue
from app.services.execution_context import build_spot_execution_context
from app.services.paper_protective_execution import (
    execute_paper_protective_exit,
    protective_exit_reason,
)


NOW = datetime(2026, 10, 4, 12, 0, tzinfo=timezone.utc)


def _position(
    *,
    stop: str = "95",
    take: str = "110",
    max_exit_at: datetime | None = None,
) -> dict:
    return {
        "stop_loss_price_usd": stop,
        "take_profit_price_usd": take,
        "max_exit_at": (
            max_exit_at or NOW + timedelta(hours=1)
        ).isoformat(),
    }


def test_stop_loss_has_priority() -> None:
    assert protective_exit_reason(
        position=_position(stop="100", take="90"),
        trigger_price=Decimal("95"),
        now=NOW,
    ) == "stop_loss_exit"


def test_take_profit_exit() -> None:
    assert protective_exit_reason(
        position=_position(),
        trigger_price=Decimal("111"),
        now=NOW,
    ) == "take_profit_exit"


def test_maximum_holding_exit() -> None:
    assert protective_exit_reason(
        position=_position(
            max_exit_at=NOW - timedelta(seconds=1)
        ),
        trigger_price=Decimal("100"),
        now=NOW,
    ) == "maximum_holding_time_exit"


def test_no_protective_exit() -> None:
    assert protective_exit_reason(
        position=_position(),
        trigger_price=Decimal("100"),
        now=NOW,
    ) is None



class FakeProtectiveRepository:
    def __init__(self, position: dict) -> None:
        self.position = position
        self.saved_decisions: list[dict] = []
        self.saved_risk: list[dict] = []
        self.applied_fills: list[dict] = []
        self.equity_refreshes = 0

    async def get_account(self, agent_id):
        return {"cash_balance_usd": Decimal("900")}

    async def get_position(self, *, agent_id, symbol):
        return self.position

    async def get_last_trade_at(self, agent_id):
        return None

    async def save_decision(self, **kwargs):
        self.saved_decisions.append(kwargs)
        return uuid4()

    async def save_risk_evaluation(self, **kwargs):
        self.saved_risk.append(kwargs)

    async def apply_fill(self, **kwargs):
        self.applied_fills.append(kwargs)

    async def refresh_agent_equity(self, **kwargs):
        self.equity_refreshes += 1


def test_protective_exit_routes_through_execution_venue_and_fill_path(
    monkeypatch,
) -> None:
    agent_id = uuid4()
    position = {
        "agent_id": agent_id,
        "symbol": "BTC/USD",
        "quantity": Decimal("1"),
        "average_entry_price_usd": Decimal("100"),
        "stop_loss_price_usd": Decimal("95"),
        "take_profit_price_usd": Decimal("110"),
        "max_exit_at": (NOW + timedelta(hours=1)).isoformat(),
    }
    repository = FakeProtectiveRepository(position)
    agent = {
        "id": agent_id,
        "status": "active",
        "net_equity_usd": Decimal("1000"),
        "peak_net_equity_usd": Decimal("1000"),
        "genome": {},
        "trading_style": "day",
        "strategy_version_id": None,
    }
    settings = SimpleNamespace(
        execution_mode=ExecutionMode.PAPER,
        exchange_provider="paper",
        market_data_provider="kraken",
        paper_fee_bps=Decimal("0"),
        paper_slippage_bps=Decimal("0"),
        critic_high_risk_size_multiplier=Decimal("0.50"),
    )
    factory_calls: list[object] = []

    def recording_factory(received_settings):
        factory_calls.append(received_settings)
        return PaperExecutionVenue()

    monkeypatch.setattr(
        protective_module,
        "create_execution_venue",
        recording_factory,
    )

    executed = __import__("asyncio").run(
        execute_paper_protective_exit(
            repository=repository,
            agent=agent,
            position=position,
            exchange="kraken",
            trigger_price=Decimal("94"),
            execution_price=Decimal("94"),
            settings=settings,
            now=NOW,
            source="kraken_ws_v2",
            market_reference={
                "price_usd": "94",
                "market_observation_id": 123,
                "source": "kraken_ws_v2",
            },
            execution_context=build_spot_execution_context(
                venue="kraken",
                symbol="BTC/USD",
                reference={
                    "last_price": Decimal("94"),
                    "bid_price": Decimal("94"),
                    "market_observation_id": 123,
                    "source": "kraken_ws_v2",
                },
            ),
        )
    )

    assert executed is True
    assert factory_calls == [settings]
    assert len(repository.saved_decisions) == 1
    assert len(repository.saved_risk) == 1
    assert len(repository.applied_fills) == 1
    fill = repository.applied_fills[0]["fill"]
    assert fill.filled is True
    assert fill.action.value == "close"
    assert fill.position_quantity_after == Decimal("0")
    assert repository.equity_refreshes == 1
    stored = repository.saved_decisions[0]["market_snapshot"]
    assert stored["execution_context"]["venue"] == "kraken"
    assert stored["execution_context"]["market_observation_id"] == 123
