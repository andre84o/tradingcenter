from __future__ import annotations

from datetime import datetime, timezone
from decimal import Decimal

from app.services.agent_replay import (
    RESEARCH_TAKE_PROFIT_VARIANT,
    build_decision_timeline,
    build_episode_replay,
    build_live_replay,
)


def _episode() -> dict:
    return {
        "id": "11111111-1111-4111-8111-111111111111",
        "agent_id": "22222222-2222-4222-8222-222222222222",
        "lineage": "momentum-day",
        "generation": 0,
        "symbol": "BTC/USD",
        "opened_at": datetime(
            2026, 10, 1, 10, 0, tzinfo=timezone.utc
        ),
        "closed_at": datetime(
            2026, 10, 1, 11, 0, tzinfo=timezone.utc
        ),
        "holding_minutes": 60,
        "average_entry_price_usd": "100",
        "average_exit_price_usd": "98.8",
        "net_trade_pnl_usd": "-1.2",
        "net_return_pct": "-1.2",
        "outcome": "loss",
        "exit_reason": "signal_exit",
        "entry_decision_id": "33333333-3333-4333-8333-333333333333",
        "exit_decision_id": "44444444-4444-4444-8444-444444444444",
        "entry_strategy_score": "0.78",
        "entry_confidence": "0.81",
        "entry_rationale_summary": "test rationale",
        "exit_strategy_score": "-0.31",
        "exit_confidence": "0.31",
        "exit_rationale_summary": "exit rationale",
        "entry_market_regime": {
            "primary_regime": "trend_up"
        },
        "entry_stop_loss_price_usd": "98",
        "entry_take_profit_price_usd": "104",
        "entry_quant_context": {
            "BTC/USD": {
                "15": {
                    "nearest_support": "99.10",
                    "nearest_support_strength": "72",
                    "nearest_support_distance_pct": "0.9",
                    "nearest_resistance": "101.40",
                    "nearest_resistance_strength": "64",
                    "nearest_resistance_distance_pct": "1.4",
                },
                "60": {
                    "nearest_support": "97.50",
                    "nearest_support_strength": "80",
                    "nearest_support_distance_pct": "2.5",
                },
            }
        },
    }


def _candles() -> list[dict]:
    return [
        {
            "open_time": datetime(
                2026, 10, 1, 10, 0, tzinfo=timezone.utc
            ),
            "open": "100",
            "high": "101",
            "low": "99",
            "close": "100.5",
            "volume_base": "12.5",
            "trade_count": 10,
        }
    ]


def _decisions() -> list[dict]:
    return [
        {
            "id": "33333333-3333-4333-8333-333333333333",
            "agent_id": "22222222-2222-4222-8222-222222222222",
            "created_at": datetime(
                2026, 10, 1, 10, 0, tzinfo=timezone.utc
            ),
            "action": "buy",
            "confidence": "0.81",
            "strategy_score": "0.78",
            "rationale_summary": "buy",
            "market_snapshot": {
                "price_usd": "100",
                "bid_price_usd": "99.90",
                "ask_price_usd": "100.10",
            },
            "strategy_snapshot": {
                "components": {
                    "quant": 0.9,
                    "news": 0.2,
                    "macro": 0.4,
                },
                "deterministic_market_regime": {
                    "primary_regime": "trend_up"
                },
            },
            "risk_approved": True,
            "risk_reason": "approved_entry",
            "stop_loss_price_usd": "98",
            "take_profit_price_usd": "104",
            "executed_trade_id": "55555555-5555-4555-8555-555555555555",
            "executed_side": "buy",
            "execution_quantity": "0.5",
            "execution_price_usd": "100.25",
            "execution_gross_notional_usd": "50",
            "execution_fee_usd": "0.20",
            "execution_slippage_cost_usd": "0.075",
            "execution_at": datetime(
                2026, 10, 1, 10, 0, 2, tzinfo=timezone.utc
            ),
            "execution_realized_pnl_usd": "0",
        }
    ]


def test_episode_replay_keeps_actual_and_research_tp_separate() -> None:
    result = build_episode_replay(
        episode=_episode(),
        candles=_candles(),
        decisions=_decisions(),
        interval_minutes=1,
        fee_bps=Decimal("40"),
        slippage_bps=Decimal("5"),
    )

    assert result["mode"] == "replay"
    assert result["episode"]["entry_regime"] == "trend_up"
    assert (
        result["price_lines"]["actual_take_profit_usd"]
        == "104.00000000"
    )
    research = result["price_lines"]["research_take_profit"]
    assert research["variant_id"] == RESEARCH_TAKE_PROFIT_VARIANT
    assert research["research_only"] is True
    assert research["target_return_pct"] == "1.28045951"
    assert research["target_price_usd"] == "101.28045951"


def test_episode_replay_exposes_persisted_structure_levels() -> None:
    result = build_episode_replay(
        episode=_episode(),
        candles=_candles(),
        decisions=_decisions(),
        interval_minutes=1,
        fee_bps=Decimal("40"),
        slippage_bps=Decimal("5"),
    )

    levels = result["price_lines"]["structure_levels"]
    assert {
        (row["kind"], row["timeframe_minutes"])
        for row in levels
    } == {
        ("support", 15),
        ("resistance", 15),
        ("support", 60),
    }


def test_live_payload_uses_persisted_position_risk_lines() -> None:
    result = build_live_replay(
        symbol="BTC/USD",
        interval_minutes=1,
        candles=_candles(),
        decisions=_decisions(),
        positions=[
            {
                "agent_id": "22222222-2222-4222-8222-222222222222",
                "lineage": "momentum-day",
                "generation": 0,
                "symbol": "BTC/USD",
                "quantity": "0.01",
                "average_entry_price_usd": "100",
                "stop_loss_price_usd": "98",
                "take_profit_price_usd": "104",
                "opened_at": datetime(
                    2026, 10, 1, 10, 0, tzinfo=timezone.utc
                ),
                "max_exit_at": datetime(
                    2026, 10, 1, 12, 0, tzinfo=timezone.utc
                ),
            }
        ],
    )

    assert result["mode"] == "live"
    assert result["positions"][0]["stop_loss_price_usd"] == (
        "98.00000000"
    )
    assert result["positions"][0]["take_profit_price_usd"] == (
        "104.00000000"
    )


def test_decision_payload_exposes_actual_execution_link() -> None:
    result = build_live_replay(
        symbol="BTC/USD",
        interval_minutes=1,
        candles=_candles(),
        decisions=_decisions(),
        positions=[],
    )

    decision = result["decisions"][0]
    assert decision["risk_approved"] is True
    assert decision["executed_trade_id"] == (
        "55555555-5555-4555-8555-555555555555"
    )
    assert decision["executed_side"] == "buy"
    assert decision["market_bid_price_usd"] == "99.90000000"
    assert decision["market_ask_price_usd"] == "100.10000000"
    assert decision["execution_reference_side"] == "ask"
    assert decision["execution_reference_price_usd"] == "100.10000000"
    assert decision["execution_quantity"] == "0.50000000"
    assert decision["execution_price_usd"] == "100.25000000"
    assert decision["execution_gross_notional_usd"] == "50.00000000"
    assert decision["execution_fee_usd"] == "0.20000000"
    assert decision["execution_slippage_cost_usd"] == "0.07500000"
    assert decision["execution_at"] == "2026-10-01T10:00:02+00:00"


def test_replay_episode_exposes_exact_entry_exit_decision_ids() -> None:
    result = build_episode_replay(
        episode=_episode(),
        candles=_candles(),
        decisions=_decisions(),
        interval_minutes=1,
        fee_bps=Decimal("40"),
        slippage_bps=Decimal("5"),
    )

    assert result["episode"]["entry_decision_id"] == (
        "33333333-3333-4333-8333-333333333333"
    )
    assert result["episode"]["exit_decision_id"] == (
        "44444444-4444-4444-8444-444444444444"
    )


def test_decision_timeline_uses_standard_decision_payload() -> None:
    result = build_decision_timeline(decisions=_decisions())

    assert result["version"] == "agent-replay-chart-v1"
    assert len(result["decisions"]) == 1
    assert result["decisions"][0]["action"] == "buy"
    assert result["decisions"][0]["executed_trade_id"] == (
        "55555555-5555-4555-8555-555555555555"
    )


def test_legacy_fill_is_not_mislabeled_as_bid_ask_execution() -> None:
    decision = _decisions()[0]
    decision["execution_price_usd"] = "100.05"
    decision["execution_slippage_cost_usd"] = "0.025"

    result = build_decision_timeline(decisions=[decision])
    row = result["decisions"][0]

    assert row["execution_reference_price_usd"] == "100.00000000"
    assert row["execution_reference_side"] == "market"


def test_live_chart_contains_only_actual_fills() -> None:
    result = build_live_replay(
        symbol="BTC/USD",
        interval_minutes=15,
        candles=_candles(),
        decisions=[{
            **_decisions()[0],
            "action": "hold",
            "executed_trade_id": None,
        }],
        positions=[],
        executions=[
            {
                "id": "aaaaaaaa-aaaa-4aaa-8aaa-aaaaaaaaaaaa",
                "agent_id": "22222222-2222-4222-8222-222222222222",
                "lineage": "momentum-day",
                "generation": 0,
                "side": "sell",
                "opened_at": datetime(
                    2026, 10, 1, 11, 0, tzinfo=timezone.utc
                ),
                "average_price": "98.5",
                "quantity": "0.25",
                "exchange_fee_usd": "0.1",
                "slippage_cost_usd": "0.05",
                "realized_pnl_usd": "-0.3",
            },
            {
                "id": "bbbbbbbb-bbbb-4bbb-8bbb-bbbbbbbbbbbb",
                "agent_id": "22222222-2222-4222-8222-222222222222",
                "side": "hold",
            },
        ],
    )
    assert result["candles"][0]["open"] == "100.00000000"
    assert result["candles"][0]["high"] == "101.00000000"
    assert result["candles"][0]["low"] == "99.00000000"
    assert len(result["executions"]) == 1
    assert result["executions"][0]["side"] == "sell"
    assert result["executions"][0]["price_usd"] == "98.50000000"
    assert result["executions"][0]["realized_pnl_usd"] == "-0.30000000"
    assert len(result["decisions"]) == 1


def test_closed_trade_list_filters_exact_agent_id_without_affecting_default() -> None:
    import asyncio
    from contextlib import asynccontextmanager
    from uuid import UUID

    from app.services.agent_replay_repository import (
        PostgresAgentReplayRepository,
    )

    issued: list[tuple[str, tuple]] = []

    class Cursor:
        async def __aenter__(self):
            return self

        async def __aexit__(self, *_):
            return False

        async def execute(self, sql, params):
            issued.append((sql, params))

        async def fetchall(self):
            return []

    class Connection:
        def cursor(self):
            return Cursor()

    @asynccontextmanager
    async def connection():
        yield Connection()

    repo = PostgresAgentReplayRepository(
        database_url="postgresql://test.invalid/tradingcenter"
    )
    repo._connection = connection

    agent_id = UUID("22222222-2222-4222-8222-222222222222")
    assert asyncio.run(
        repo.list_closed_episodes(agent_id=agent_id, limit=25)
    ) == []
    query, params = issued[-1]
    assert "t.agent_id = %s" in query
    assert params == (agent_id, 25)

    assert asyncio.run(repo.list_closed_episodes(limit=25)) == []
    query, params = issued[-1]
    assert "t.agent_id = %s" not in query
    assert params == (25,)
