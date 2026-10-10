from datetime import datetime, timedelta, timezone
from decimal import Decimal
from uuid import uuid4

from app.services.knowledge_bank import canonical_fingerprint
from app.services.learning import (
    build_trade_learning_outcome,
    compute_forward_outcome,
    reconstruct_closed_trade_episodes,
)


def _candle(
    open_time: datetime,
    *,
    open_price: str = "100",
    high: str = "101",
    low: str = "99",
    close: str = "100",
) -> dict:
    return {
        "open_time": open_time.isoformat(),
        "open": open_price,
        "high": high,
        "low": low,
        "close": close,
    }


def test_forward_outcome_labels_future_path_and_barriers() -> None:
    start = datetime(
        2026,
        9,
        28,
        12,
        0,
        tzinfo=timezone.utc,
    )
    decision = {
        "id": uuid4(),
        "agent_id": uuid4(),
        "symbol": "BTC/USD",
        "action": "buy",
        "created_at": start,
        "market_snapshot": {
            "price_usd": "100",
            "source": "kraken",
        },
        "strategy_snapshot": {
            "deterministic_market_regime": {
                "primary_regime": "trend_up",
            }
        },
    }
    candles = [
        _candle(
            start + timedelta(minutes=index),
            high=(
                "102"
                if index == 5
                else "100.4"
            ),
            low=(
                "98.5"
                if index == 8
                else "99.8"
            ),
            close=(
                "101"
                if index == 14
                else "100"
            ),
        )
        for index in range(15)
    ]

    outcome = compute_forward_outcome(
        decision=decision,
        candles=candles,
        horizon_minutes=15,
    )

    assert outcome is not None
    assert outcome["forward_return_pct"] == "1.00000000"
    assert outcome["action_aligned_return_pct"] == "1.00000000"
    assert outcome["mfe_pct"] == "2.00000000"
    assert outcome["mae_pct"] == "1.50000000"
    assert outcome["future_direction"] == "up"
    assert outcome["candle_samples"] == 15
    assert outcome["barrier_outcomes"]["0.5"][
        "first_hit"
    ] == "up"
    assert outcome["market_regime"]["primary_regime"] == "trend_up"


def test_forward_outcome_marks_same_candle_barrier_as_ambiguous() -> None:
    start = datetime(
        2026,
        9,
        28,
        12,
        0,
        tzinfo=timezone.utc,
    )
    decision = {
        "id": uuid4(),
        "agent_id": uuid4(),
        "symbol": "BTC/USD",
        "action": "hold",
        "created_at": start,
        "market_snapshot": {"price_usd": "100"},
        "strategy_snapshot": {},
    }
    candles = [
        _candle(
            start,
            high="101",
            low="99",
            close="100",
        )
    ]

    outcome = compute_forward_outcome(
        decision=decision,
        candles=candles,
        horizon_minutes=1,
    )

    assert outcome is not None
    assert outcome["action_aligned_return_pct"] is None
    assert outcome["barrier_outcomes"]["0.5"][
        "first_hit"
    ] == "ambiguous_same_candle"


def test_forward_outcome_requires_near_horizon_data() -> None:
    start = datetime(
        2026,
        9,
        28,
        12,
        0,
        tzinfo=timezone.utc,
    )
    decision = {
        "id": uuid4(),
        "agent_id": uuid4(),
        "symbol": "BTC/USD",
        "action": "buy",
        "created_at": start,
        "market_snapshot": {"price_usd": "100"},
        "strategy_snapshot": {},
    }

    result = compute_forward_outcome(
        decision=decision,
        candles=[_candle(start)],
        horizon_minutes=15,
    )

    assert result is None


def test_reconstruct_closed_trade_episode_handles_scale_in() -> None:
    agent_id = str(uuid4())
    buy_one = str(uuid4())
    buy_two = str(uuid4())
    sell = str(uuid4())
    d1 = str(uuid4())
    d2 = str(uuid4())
    d3 = str(uuid4())
    start = datetime(
        2026,
        9,
        28,
        10,
        0,
        tzinfo=timezone.utc,
    )
    trades = [
        {
            "id": buy_one,
            "agent_id": agent_id,
            "decision_id": d1,
            "symbol": "BTC/USD",
            "side": "buy",
            "quantity": "1",
            "average_price": "100",
            "exchange_fee_usd": "0.40",
            "slippage_cost_usd": "0.05",
            "opened_at": start,
            "closed_at": None,
            "created_at": start,
        },
        {
            "id": buy_two,
            "agent_id": agent_id,
            "decision_id": d2,
            "symbol": "BTC/USD",
            "side": "buy",
            "quantity": "1",
            "average_price": "110",
            "exchange_fee_usd": "0.44",
            "slippage_cost_usd": "0.05",
            "opened_at": start + timedelta(minutes=30),
            "closed_at": None,
            "created_at": start + timedelta(minutes=30),
        },
        {
            "id": sell,
            "agent_id": agent_id,
            "decision_id": d3,
            "symbol": "BTC/USD",
            "side": "sell",
            "quantity": "2",
            "average_price": "120",
            "exchange_fee_usd": "0.96",
            "slippage_cost_usd": "0.10",
            "opened_at": start + timedelta(hours=1),
            "closed_at": start + timedelta(hours=1),
            "created_at": start + timedelta(hours=1),
        },
    ]

    episodes = reconstruct_closed_trade_episodes(trades)

    assert len(episodes) == 1
    episode = episodes[0]
    assert episode["closing_trade_id"] == sell
    assert episode["entry_decision_ids"] == [d1, d2]
    assert episode["exit_decision_ids"] == [d3]
    assert episode["average_entry_price_usd"] == "105.00000000"
    assert episode["average_exit_price_usd"] == "120.00000000"
    assert episode["entry_cash_out_usd"] == "210.84000000"
    assert episode["exit_cash_in_usd"] == "239.04000000"
    assert episode["net_trade_pnl_usd"] == "28.20000000"
    assert episode["exchange_fee_usd"] == "1.80000000"
    assert episode["slippage_cost_usd"] == "0.20000000"


def test_trade_learning_record_keeps_entry_context_and_ai_cost() -> None:
    agent_id = str(uuid4())
    entry_decision_id = str(uuid4())
    exit_decision_id = str(uuid4())
    start = datetime(
        2026,
        9,
        28,
        10,
        0,
        tzinfo=timezone.utc,
    )
    episode = {
        "agent_id": agent_id,
        "symbol": "BTC/USD",
        "closing_trade_id": str(uuid4()),
        "entry_trade_ids": [str(uuid4())],
        "exit_trade_ids": [str(uuid4())],
        "entry_decision_ids": [entry_decision_id],
        "exit_decision_ids": [exit_decision_id],
        "opened_at": start.isoformat(),
        "closed_at": (
            start + timedelta(hours=1)
        ).isoformat(),
        "holding_minutes": 60,
        "quantity_bought": "2",
        "quantity_sold": "2",
        "average_entry_price_usd": "105",
        "average_exit_price_usd": "120",
        "entry_cash_out_usd": "210.84",
        "exit_cash_in_usd": "239.04",
        "net_trade_pnl_usd": "28.20",
        "exchange_fee_usd": "1.80",
        "slippage_cost_usd": "0.20",
    }
    decisions = [
        {
            "id": entry_decision_id,
            "strategy_version_id": "11111111-1111-4111-8111-111111111111",
            "genome_fingerprint": canonical_fingerprint({
                "lineage": "momentum-day",
                "entry_threshold": 0.26,
            }),
            "strategy_snapshot": {
                "deterministic_market_regime": {
                    "primary_regime": "trend_up",
                },
                "agent_genome": {
                    "lineage": "momentum-day",
                    "entry_threshold": 0.26,
                },
            },
            "rationale_summary": "entry",
        },
        {
            "id": exit_decision_id,
            "strategy_snapshot": {},
            "risk_reason": "take_profit_exit",
            "rationale_summary": "exit",
        },
    ]
    path = [
        _candle(
            start + timedelta(minutes=10),
            high="125",
            low="100",
            close="115",
        ),
        _candle(
            start + timedelta(minutes=59),
            high="122",
            low="95",
            close="120",
        ),
    ]

    outcome = build_trade_learning_outcome(
        episode=episode,
        decisions=decisions,
        path_candles=path,
        entry_ai_cost_usd=Decimal("0.10"),
    )

    assert outcome["outcome"] == "win"
    assert outcome["path_data_available"] is True
    assert outcome["entry_market_regime"][
        "primary_regime"
    ] == "trend_up"
    assert outcome["entry_genome"]["lineage"] == "momentum-day"
    assert outcome["entry_strategy_version_id"] == "11111111-1111-4111-8111-111111111111"
    assert outcome["entry_genome_fingerprint"] == canonical_fingerprint({
        "lineage": "momentum-day",
        "entry_threshold": 0.26,
    })
    assert outcome["exit_reason"] == "take_profit_exit"
    assert outcome["entry_ai_cost_usd"] == "0.10000000"
    assert outcome[
        "economic_pnl_after_entry_ai_cost_usd"
    ] == "28.10000000"
    assert Decimal(outcome["mfe_pct"]) > Decimal("19")
    assert Decimal(outcome["mae_pct"]) > Decimal("9")
    assert outcome["raw_return_pct"] == "14.28571429"
    assert outcome["benchmark_return_pct"] == "4.34782609"
    assert outcome["excess_return_pct"] == "9.02724506"
    assert outcome["benchmark_start_price_usd"] == "115.00000000"
    assert outcome["benchmark_end_price_usd"] == "120.00000000"
    assert outcome["return_attribution_available"] is True
    assert outcome["return_attribution_version"] == (
        "trade-outcome-attribution-v1"
    )


def test_trade_learning_marks_benchmark_unavailable_without_two_points() -> None:
    start = datetime(
        2026,
        9,
        28,
        10,
        0,
        tzinfo=timezone.utc,
    )
    episode = {
        "agent_id": str(uuid4()),
        "symbol": "BTC/USD",
        "closing_trade_id": str(uuid4()),
        "entry_trade_ids": [str(uuid4())],
        "exit_trade_ids": [str(uuid4())],
        "entry_decision_ids": [],
        "exit_decision_ids": [],
        "opened_at": start.isoformat(),
        "closed_at": (start + timedelta(minutes=2)).isoformat(),
        "holding_minutes": 2,
        "quantity_bought": "1",
        "quantity_sold": "1",
        "average_entry_price_usd": "100",
        "average_exit_price_usd": "101",
        "entry_cash_out_usd": "100",
        "exit_cash_in_usd": "101",
        "net_trade_pnl_usd": "1",
        "exchange_fee_usd": "0",
        "slippage_cost_usd": "0",
    }

    outcome = build_trade_learning_outcome(
        episode=episode,
        decisions=[],
        path_candles=[
            _candle(
                start + timedelta(minutes=1),
                close="101",
            )
        ],
    )

    assert outcome["raw_return_pct"] == "1.00000000"
    assert outcome["benchmark_return_pct"] is None
    assert outcome["excess_return_pct"] is None
    assert outcome["return_attribution_available"] is False
    assert outcome["return_attribution_version"] == (
        "trade-outcome-attribution-v1"
    )


def test_trade_learning_rejects_mixed_entry_strategy_identity() -> None:
    start = datetime(
        2026,
        9,
        28,
        10,
        0,
        tzinfo=timezone.utc,
    )
    first = str(uuid4())
    second = str(uuid4())
    episode = {
        "agent_id": str(uuid4()),
        "symbol": "BTC/USD",
        "closing_trade_id": str(uuid4()),
        "entry_trade_ids": [str(uuid4()), str(uuid4())],
        "exit_trade_ids": [str(uuid4())],
        "entry_decision_ids": [first, second],
        "exit_decision_ids": [],
        "opened_at": start.isoformat(),
        "closed_at": (start + timedelta(minutes=30)).isoformat(),
        "holding_minutes": 30,
        "quantity_bought": "2",
        "quantity_sold": "2",
        "average_entry_price_usd": "100",
        "average_exit_price_usd": "99",
        "entry_cash_out_usd": "200",
        "exit_cash_in_usd": "198",
        "net_trade_pnl_usd": "-2",
        "exchange_fee_usd": "0",
        "slippage_cost_usd": "0",
    }
    decisions = [
        {
            "id": first,
            "strategy_version_id": (
                "11111111-1111-4111-8111-111111111111"
            ),
            "genome_fingerprint": "a" * 64,
            "strategy_snapshot": {
                "agent_genome": {"lineage": "momentum-day"}
            },
        },
        {
            "id": second,
            "strategy_version_id": (
                "22222222-2222-4222-8222-222222222222"
            ),
            "genome_fingerprint": "b" * 64,
            "strategy_snapshot": {
                "agent_genome": {"lineage": "momentum-day"}
            },
        },
    ]

    try:
        build_trade_learning_outcome(
            episode=episode,
            decisions=decisions,
            path_candles=[],
        )
    except ValueError as exc:
        assert "multiple Strategy Versions" in str(exc)
    else:
        raise AssertionError("mixed entry strategy identity must fail closed")

def test_incomplete_entry_provenance_cannot_become_learning_parent() -> None:
    start = datetime(2026, 10, 10, 12, tzinfo=timezone.utc)
    entry_id = str(uuid4())
    episode = {
        "agent_id": str(uuid4()),
        "symbol": "BTC/USD",
        "closing_trade_id": str(uuid4()),
        "entry_trade_ids": [str(uuid4())],
        "exit_trade_ids": [str(uuid4())],
        "entry_decision_ids": [entry_id, str(uuid4())],
        "exit_decision_ids": [],
        "opened_at": start.isoformat(),
        "closed_at": (start + timedelta(minutes=10)).isoformat(),
        "holding_minutes": 10,
        "quantity_bought": "2",
        "quantity_sold": "2",
        "average_entry_price_usd": "100",
        "average_exit_price_usd": "99",
        "entry_cash_out_usd": "200",
        "exit_cash_in_usd": "198",
        "net_trade_pnl_usd": "-2",
        "exchange_fee_usd": "0",
        "slippage_cost_usd": "0",
    }
    genome = {"lineage": "momentum-day"}
    observation = build_trade_learning_outcome(
        episode=episode,
        decisions=[{
            "id": entry_id,
            "strategy_snapshot": {"agent_genome": genome},
            "genome_fingerprint": canonical_fingerprint(genome),
        }],
        path_candles=[],
    )
    assert observation["entry_genome"] == {}
    assert observation["entry_genome_fingerprint"] is None
    assert observation["entry_strategy_version_id"] is None
