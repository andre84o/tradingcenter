import asyncio
from datetime import datetime, timedelta, timezone
from decimal import Decimal

import pytest

from app.config import Settings
from app.domain.models import BacktestMode
from app.services.research_validation import validate_strategy_candidate
from app.services.research_validation_checkpoint import (
    validation_checkpoint_fingerprint,
)
from app.services.strategy_registry import (
    research_evaluation_interval_for_genome,
)
from app.services.walk_forward import (
    build_walk_forward_windows,
    evaluate_walk_forward_window,
)
from app.services.walk_forward_runner import (
    build_walk_forward_execution_protocol,
    execute_walk_forward,
)
from app.services.agent_strategy import SEED_AGENT_GENOMES

WINDOW_START = datetime(2026, 1, 8, tzinfo=timezone.utc)


def _genome(evaluation_interval=None) -> dict:
    genome = {
        "strategy_type": "research_rule_spec_v1",
        "research_only": True,
        "trading_style": "day",
        "rule_spec": {
            "version": "research_rule_spec_v1",
            "direction": "long",
            "entry_logic": "all",
            "exit_logic": "any",
            "entry_rules": [
                {
                    "timeframe_minutes": 5,
                    "feature": "macd_histogram",
                    "operator": "gt",
                    "value": -1_000_000,
                }
            ],
            "exit_rules": [],
        },
    }
    if evaluation_interval is not None:
        genome["research_evaluation_interval_minutes"] = evaluation_interval
    return genome


def _candles(interval: int, start: datetime, end: datetime) -> list[dict]:
    rows = []
    opened = start
    index = 0
    while opened < end:
        price = Decimal("100") + Decimal(index % 40) * Decimal("0.25")
        rows.append(
            {
                "open_time": opened.isoformat(),
                "open": str(price),
                "high": str(price + 1),
                "low": str(price - 1),
                "close": str(price + Decimal("0.2")),
                "vwap": str(price),
                "volume_base": "100",
                "trade_count": 100,
            }
        )
        opened += timedelta(minutes=interval)
        index += 1
    return rows


def _evaluated_steps(genome: dict) -> int:
    protocol = build_walk_forward_execution_protocol(
        Settings(), genome=genome
    )
    window = build_walk_forward_windows(
        evaluation_start=WINDOW_START,
        evaluation_end=WINDOW_START + timedelta(days=3),
        train_days=1,
        test_days=1,
    )[0]
    history = protocol["history_candles"]
    candle_sets = {
        interval: _candles(
            interval,
            window.test_start - timedelta(minutes=interval * (history + 2)),
            window.test_end,
        )
        for interval in (5, 240)
    }
    return evaluate_walk_forward_window(
        window=window,
        candle_sets=candle_sets,
        genome=genome,
        symbol="BTC/USD",
        base_interval_minutes=5,
        initial_capital_usd=Decimal("100"),
        fee_bps=Decimal("0"),
        slippage_bps=Decimal("0"),
        mode=BacktestMode.RESEARCH,
        evaluation_interval_minutes=protocol["evaluation_interval_minutes"],
        history_candles=history,
        min_candles=protocol["min_candles"],
    )["strategy"]["evaluated_steps"]


def test_default_protocol_uses_runtime_poll_interval():
    settings = Settings()
    default = max(1, settings.intelligence_poll_seconds // 60)

    assert build_walk_forward_execution_protocol(settings)[
        "evaluation_interval_minutes"
    ] == default == 15
    assert build_walk_forward_execution_protocol(
        settings, genome=_genome()
    )["evaluation_interval_minutes"] == 15


def test_genome_override_freezes_5_minutes_in_protocol():
    protocol = build_walk_forward_execution_protocol(
        Settings(), genome=_genome(5)
    )

    assert protocol["evaluation_interval_minutes"] == 5


@pytest.mark.parametrize("value", [0, 16, True, "5", 5.0])
def test_invalid_interval_override_fails_closed(value):
    with pytest.raises(
        ValueError, match="research_evaluation_interval_minutes"
    ):
        research_evaluation_interval_for_genome(
            {"research_evaluation_interval_minutes": value}, default=15
        )


def test_5_minute_override_evaluates_every_closed_5m_candle():
    default_steps = _evaluated_steps(_genome())
    override_steps = _evaluated_steps(_genome(5))

    # One test day: 96 decisions at 15 minutes, 288 at 5 minutes.
    assert default_steps == 96
    assert override_steps == 288


def test_weighted_seed_protocols_are_unchanged():
    settings = Settings()
    default = build_walk_forward_execution_protocol(settings)

    for genome in SEED_AGENT_GENOMES:
        assert build_walk_forward_execution_protocol(
            settings, genome=genome
        ) == default


def test_protocol_must_match_genome_override():
    with pytest.raises(
        ValueError, match="research_evaluation_interval_minutes"
    ):
        asyncio.run(
            execute_walk_forward(
                settings=Settings(),
                symbol="BTC/USD",
                lineage="evaluation-interval-test",
                genome=_genome(5),
                evaluation_start=WINDOW_START,
                evaluation_end=WINDOW_START + timedelta(days=3),
                train_days=1,
                test_days=1,
                purge_minutes=0,
                embargo_days=0,
                benchmark_interval_minutes=240,
                benchmark_sma_lookback=20,
                structure_cache_mode="off",
                execution_protocol=build_walk_forward_execution_protocol(
                    Settings()
                ),
                project_knowledge_on_completion=False,
            )
        )


def test_checkpoint_identity_uses_effective_interval():
    settings = Settings()
    candidate = {
        "id": "66666666-6666-6666-6666-666666666666",
        "lineage": "evaluation-interval-test",
        "strategy_type": "research_rule_spec_v1",
        "genome": _genome(),
    }
    baseline = validation_checkpoint_fingerprint(
        candidate=candidate, settings=settings
    )

    assert validation_checkpoint_fingerprint(
        candidate={**candidate, "genome": _genome(5)},
        settings=settings,
    ) != baseline


def test_candidate_validation_rejects_invalid_override():
    class NoDataRepository:
        pass

    status, summary = asyncio.run(
        validate_strategy_candidate(
            candidate={
                "id": "77777777-7777-7777-7777-777777777777",
                "lineage": "evaluation-interval-test",
                "strategy_type": "research_rule_spec_v1",
                "genome": _genome(60),
            },
            settings=Settings(),
            backtest_repository=NoDataRepository(),
        )
    )

    assert status == "rejected"
    assert summary["rejection_reason"] == (
        "invalid_research_evaluation_interval"
    )
