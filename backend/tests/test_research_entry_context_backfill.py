import asyncio
from datetime import datetime, timedelta, timezone
from decimal import Decimal

import pytest

from app.services.research_entry_context_backfill import (
    BACKFILL_VERSION,
    build_research_entry_context_backfill,
)


ENTRY_AT = datetime(
    2026, 6, 1, 12, 0, tzinfo=timezone.utc
)


def _candles(
    *,
    interval: int,
    count: int = 140,
) -> list[dict]:
    rows = []
    start = ENTRY_AT - timedelta(
        minutes=interval * (count + 1)
    )
    for index in range(count):
        open_time = start + timedelta(
            minutes=interval * index
        )
        base = Decimal("100") + Decimal(index) / Decimal("20")
        wobble = Decimal(index % 7) / Decimal("20")
        close = base + wobble
        rows.append(
            {
                "open_time": open_time.isoformat(),
                "open": str(base),
                "high": str(close + Decimal("0.8")),
                "low": str(base - Decimal("0.8")),
                "close": str(close),
                "vwap": str(close),
                "volume_base": str(
                    Decimal("10") + Decimal(index % 5)
                ),
                "trade_count": 10,
                "source": "test",
            }
        )
    return rows


class FakeBacktestRepository:
    def __init__(self) -> None:
        self.rows = {
            interval: _candles(interval=interval)
            for interval in (1, 5, 15, 60, 240, 1440)
        }

    async def get_historical_candles_between(
        self,
        *,
        exchange: str,
        symbol: str,
        interval_minutes: int,
        start: datetime,
        end: datetime,
    ) -> list[dict]:
        del exchange, symbol
        outputs = []
        for row in self.rows.get(interval_minutes, []):
            open_time = datetime.fromisoformat(
                row["open_time"]
            )
            if start <= open_time < end:
                outputs.append(dict(row))
        return outputs


def _candidate() -> dict:
    return {
        "id": "5fcc47bf-e505-5b6b-be39-49e151f67853",
        "status": "rejected",
        "genome": {
            "timeframe_weights": {
                "1": 0.25,
                "5": 0.25,
                "15": 0.25,
                "60": 0.25,
            },
        },
        "validation_summary": {
            "checkpointing": {
                "fingerprint": "validation-fingerprint",
            }
        },
    }


def _checkpoint() -> dict:
    return {
        "symbol": "BTC/USD",
        "checkpoint_kind": "walk_forward",
        "window_index": 1,
        "payload": {
            "result": {
                "strategy": {
                    "symbol": "BTC/USD",
                    "trade_audit": [
                        {
                            "entry_time": ENTRY_AT.isoformat(),
                            "exit_time": (
                                ENTRY_AT
                                + timedelta(minutes=60)
                            ).isoformat(),
                            "entry_fill_price_usd": "100",
                            "quantity": "1",
                            "net_pnl_usd": "-1",
                            "exchange_fee_usd": "0.20",
                            "slippage_cost_usd": "0.10",
                            "exit_reason": "signal_exit",
                            "entry_strategy_snapshot": {
                                "timeframe_scores": {
                                    "1": "0.2",
                                    "5": "0.2",
                                    "15": "0.2",
                                    "60": "0.2",
                                }
                            },
                            "path_metrics": {
                                "mfe_pct": "0.10",
                                "mae_pct": "0.50",
                            },
                        }
                    ],
                }
            }
        },
    }


def test_backfill_is_point_in_time_and_late_entry_fails_closed() -> None:
    asyncio.run(_exercise_backfill_point_in_time())


async def _exercise_backfill_point_in_time() -> None:
    result = await build_research_entry_context_backfill(
        candidate=_candidate(),
        checkpoint_rows=[_checkpoint()],
        backtest_repository=FakeBacktestRepository(),
        exchange="kraken",
        history_candles=120,
        min_candles=40,
        fee_bps=Decimal("40"),
        slippage_bps=Decimal("5"),
        minimum_family_coverage=Decimal("0.80"),
    )

    assert result["run"]["backfill_version"] == BACKFILL_VERSION
    assert result["summary"][
        "eligible_no_opportunity_losses"
    ] == 1
    context = result["trade_contexts"][0]
    assert context["point_in_time_verified"] is True
    assert context["lookahead_check_passed"] is True
    assert context["reconstruction_status"] == "reconstructed"
    assert context["context"]["family_flags"]["LATE_ENTRY"] is None
    assert context["context"]["late_entry"]["status"] == (
        "unsupported_in_backfill_v1"
    )

    late = next(
        row
        for row in result["failure_family_coverage"]
        if row["failure_family"] == "LATE_ENTRY"
    )
    assert late["covered_trades"] == 0
    assert late["coverage_gate_passed"] is False


def test_backfill_fingerprint_is_stable_and_changes_with_input() -> None:
    asyncio.run(_exercise_backfill_fingerprint())


async def _exercise_backfill_fingerprint() -> None:
    repository = FakeBacktestRepository()
    kwargs = {
        "candidate": _candidate(),
        "checkpoint_rows": [_checkpoint()],
        "backtest_repository": repository,
        "exchange": "kraken",
        "history_candles": 120,
        "min_candles": 40,
        "fee_bps": Decimal("40"),
        "slippage_bps": Decimal("5"),
        "minimum_family_coverage": Decimal("0.80"),
    }
    first = await build_research_entry_context_backfill(
        **kwargs
    )
    second = await build_research_entry_context_backfill(
        **kwargs
    )
    assert first["run"]["input_fingerprint"] == second["run"][
        "input_fingerprint"
    ]

    repository.rows[15][-2]["close"] = "777"
    third = await build_research_entry_context_backfill(
        **kwargs
    )
    assert first["run"]["input_fingerprint"] != third["run"][
        "input_fingerprint"
    ]


def test_coverage_gate_has_no_execution_authority() -> None:
    asyncio.run(_exercise_coverage_gate())


async def _exercise_coverage_gate() -> None:
    result = await build_research_entry_context_backfill(
        candidate=_candidate(),
        checkpoint_rows=[_checkpoint()],
        backtest_repository=FakeBacktestRepository(),
        exchange="kraken",
        history_candles=120,
        min_candles=40,
        fee_bps=Decimal("40"),
        slippage_bps=Decimal("5"),
        minimum_family_coverage=Decimal("0.80"),
    )

    summary = result["summary"]
    assert summary["minimum_family_coverage"] == "0.80000000"
    assert summary["authority"] == {
        "execution_authority": False,
        "paper_mutation_allowed": False,
        "candidate_creation_allowed": False,
        "automatic_counterfactual_start_allowed": False,
        "promotion_allowed": False,
    }
