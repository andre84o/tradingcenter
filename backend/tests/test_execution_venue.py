import asyncio
from decimal import Decimal
from types import SimpleNamespace
from uuid import uuid4

import pytest

from app.domain.models import ExecutionMode, TradeAction
from app.services.execution import (
    ExecutionVenueCapabilityError,
    ExecutionVenueError,
    PaperExecutionVenue,
    create_execution_venue,
)
from app.services.execution_context import build_spot_execution_context


def _kraken_context(symbol="BTC/USD", price=Decimal("100")):
    return build_spot_execution_context(
        venue="kraken",
        symbol=symbol,
        reference={"last_price": price, "source": "kraken_ws_v2"},
    )


class FakeRepository:
    def __init__(self) -> None:
        self.applied = []
        self.account_reads = 0
        self.position_reads = 0

    async def get_account(self, agent_id):
        self.account_reads += 1
        return {"cash_balance_usd": Decimal("1000")}

    async def get_position(self, *, agent_id, symbol):
        self.position_reads += 1
        return None

    async def apply_fill(
        self,
        *,
        decision_id,
        agent,
        fill,
        approval,
    ):
        self.applied.append(
            {
                "decision_id": decision_id,
                "agent": agent,
                "fill": fill,
                "approval": approval,
            }
        )


def _settings(
    *,
    mode=ExecutionMode.PAPER,
    provider="paper",
):
    return SimpleNamespace(
        execution_mode=mode,
        exchange_provider=provider,
        market_data_provider="kraken",
        paper_fee_bps=Decimal("0"),
        paper_slippage_bps=Decimal("0"),
    )


def test_factory_returns_only_registered_paper_venue() -> None:
    venue = create_execution_venue(_settings())

    assert isinstance(venue, PaperExecutionVenue)
    assert venue.provider == "paper"
    assert venue.execution_mode == ExecutionMode.PAPER
    assert venue.simulated is True
    assert venue.capabilities.supported_order_types == frozenset({"market"})
    assert venue.capabilities.supported_actions == frozenset(
        {
            TradeAction.BUY,
            TradeAction.SELL,
            TradeAction.CLOSE,
        }
    )
    assert venue.capabilities.supports_cancel is False
    assert venue.capabilities.supports_update is False
    assert venue.capabilities.supports_partial_fills is False


def test_factory_fails_closed_for_unimplemented_paper_provider() -> None:
    with pytest.raises(
        ExecutionVenueError,
        match="kraken",
    ):
        create_execution_venue(
            _settings(provider="kraken")
        )


def test_factory_fails_closed_for_live_execution() -> None:
    with pytest.raises(
        ExecutionVenueError,
        match="LIVE",
    ):
        create_execution_venue(
            _settings(
                mode=ExecutionMode.LIVE,
                provider="kraken",
            )
        )


def test_paper_venue_reuses_existing_fill_and_repository_path() -> None:
    repository = FakeRepository()
    agent = {
        "id": uuid4(),
        "trading_style": "day",
    }
    decision_id = uuid4()
    approval = SimpleNamespace(
        approved=True,
        approved_action=TradeAction.BUY,
        approved_notional_usd=Decimal("100"),
    )
    venue = create_execution_venue(_settings())

    executed = asyncio.run(
        venue.execute_approved(
            repository=repository,
            agent=agent,
            symbol="BTC/USD",
            market_price_usd=Decimal("100"),
            decision_id=decision_id,
            approval=approval,
            settings=_settings(),
            execution_context=_kraken_context(),
        )
    )

    assert executed is True
    assert repository.account_reads == 1
    assert repository.position_reads == 1
    assert len(repository.applied) == 1
    fill = repository.applied[0]["fill"]
    assert fill.filled is True
    assert fill.simulated is True
    assert fill.action == TradeAction.BUY
    assert fill.gross_notional_usd == Decimal("100")
    assert repository.applied[0]["decision_id"] == decision_id


def test_paper_venue_does_not_execute_rejected_approval() -> None:
    repository = FakeRepository()
    venue = create_execution_venue(_settings())
    approval = SimpleNamespace(
        approved=False,
        approved_action=None,
        approved_notional_usd=Decimal("0"),
    )

    executed = asyncio.run(
        venue.execute_approved(
            repository=repository,
            agent={
                "id": uuid4(),
                "trading_style": "day",
            },
            symbol="BTC/USD",
            market_price_usd=Decimal("100"),
            decision_id=uuid4(),
            approval=approval,
            settings=_settings(),
            execution_context=_kraken_context(),
        )
    )

    assert executed is False
    assert repository.account_reads == 0
    assert repository.position_reads == 0
    assert repository.applied == []


def test_paper_venue_capability_gate_rejects_unsupported_action() -> None:
    repository = FakeRepository()
    venue = create_execution_venue(_settings())
    approval = SimpleNamespace(
        approved=True,
        approved_action=TradeAction.HOLD,
        approved_notional_usd=Decimal("0"),
    )

    with pytest.raises(
        ExecutionVenueCapabilityError,
        match="hold",
    ):
        asyncio.run(
            venue.execute_approved(
                repository=repository,
                agent={
                    "id": uuid4(),
                    "trading_style": "day",
                },
                symbol="BTC/USD",
                market_price_usd=Decimal("100"),
                decision_id=uuid4(),
                approval=approval,
                settings=_settings(),
                execution_context=_kraken_context(),
            )
        )

    assert repository.account_reads == 0
    assert repository.position_reads == 0
    assert repository.applied == []
