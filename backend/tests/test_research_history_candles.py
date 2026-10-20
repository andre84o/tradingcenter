import asyncio
from datetime import datetime, timedelta, timezone
from decimal import Decimal

import pytest

from app.config import Settings
from app.domain.models import BacktestMode
from app.services.research_validation import (
    _load_candle_sets,
    validate_strategy_candidate,
)
from app.services.research_validation_checkpoint import (
    validation_checkpoint_fingerprint,
)
from app.services.strategy_registry import (
    RESEARCH_HISTORY_CANDLES_MAX,
    research_history_candles_for_genome,
)
from app.services.walk_forward import (
    build_walk_forward_windows,
    evaluate_walk_forward_window,
)
from app.services.walk_forward_runner import (
    build_walk_forward_execution_protocol,
    execute_walk_forward,
)

WINDOW_START = datetime(2026, 1, 8, tzinfo=timezone.utc)


def _genome(research_history_candles=None) -> dict:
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
                    "timeframe_minutes": 15,
                    "feature": "ema_200_warmup_complete",
                    "operator": "eq",
                    "value": True,
                }
            ],
            "exit_rules": [],
        },
    }
    if research_history_candles is not None:
        genome["research_history_candles"] = research_history_candles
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


def _evaluate_with_protocol(genome: dict) -> dict:
    protocol = build_walk_forward_execution_protocol(
        Settings(), genome=genome
    )
    history_candles = protocol["history_candles"]
    window = build_walk_forward_windows(
        evaluation_start=WINDOW_START,
        evaluation_end=WINDOW_START + timedelta(days=3),
        train_days=1,
        test_days=1,
    )[0]
    # Same warm-up span the walk-forward runner loads before a test window.
    candle_sets = {
        interval: _candles(
            interval,
            window.test_start
            - timedelta(minutes=interval * (history_candles + 2)),
            window.test_end,
        )
        for interval in (15, 240)
    }
    return evaluate_walk_forward_window(
        window=window,
        candle_sets=candle_sets,
        genome=genome,
        symbol="BTC/USD",
        base_interval_minutes=15,
        initial_capital_usd=Decimal("100"),
        fee_bps=Decimal("0"),
        slippage_bps=Decimal("0"),
        mode=BacktestMode.RESEARCH,
        evaluation_interval_minutes=15,
        history_candles=history_candles,
        min_candles=protocol["min_candles"],
    )["strategy"]


def test_default_protocol_history_is_the_runtime_setting():
    settings = Settings()

    assert (
        build_walk_forward_execution_protocol(settings)["history_candles"]
        == settings.quant_history_candles
        == 120
    )
    assert (
        build_walk_forward_execution_protocol(
            settings, genome=_genome()
        )["history_candles"]
        == 120
    )


def test_genome_override_freezes_240_candles_in_protocol():
    protocol = build_walk_forward_execution_protocol(
        Settings(), genome=_genome(240)
    )

    assert protocol["history_candles"] == 240


@pytest.mark.parametrize(
    "value",
    [119, RESEARCH_HISTORY_CANDLES_MAX + 1, True, "240", 240.0],
)
def test_invalid_history_override_fails_closed(value):
    with pytest.raises(ValueError, match="research_history_candles"):
        research_history_candles_for_genome(
            {"research_history_candles": value}, default=120
        )


def test_ema200_warmup_is_never_complete_with_default_protocol():
    strategy = _evaluate_with_protocol(_genome())

    assert strategy["evaluated_steps"] > 0
    assert strategy["score_diagnostics"]["entry_signal_count"] == 0
    assert strategy["trade_count"] == 0


def test_ema200_gets_full_warmup_at_every_step_with_240_candles():
    strategy = _evaluate_with_protocol(_genome(240))

    # The only entry rule is ema_200_warmup_complete == true, so every
    # evaluated step is an entry signal only if EMA200 is warm at each one.
    assert strategy["evaluated_steps"] > 0
    assert (
        strategy["score_diagnostics"]["entry_signal_count"]
        == strategy["evaluated_steps"]
    )
    assert strategy["trade_count"] > 0


def test_candidate_validation_loads_override_warmup():
    starts = []

    class Repository:
        async def get_historical_candles_between(
            self, *, interval_minutes, start, end, **kwargs
        ):
            starts.append(start)
            return _candles(interval_minutes, start, end)

    start = datetime(2025, 1, 1, tzinfo=timezone.utc)
    asyncio.run(
        _load_candle_sets(
            repository=Repository(),
            exchange="kraken",
            symbol="BTC/USD",
            timeframes={15},
            start=start,
            end=start + timedelta(days=1),
            settings=Settings(),
            history_candles=240,
        )
    )

    assert starts == [start - timedelta(minutes=15 * 242)]


def test_protocol_must_match_genome_override():
    with pytest.raises(ValueError, match="research_history_candles"):
        asyncio.run(
            execute_walk_forward(
                settings=Settings(),
                symbol="BTC/USD",
                lineage="history-override-test",
                genome=_genome(240),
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


def test_checkpoint_identity_uses_effective_history():
    settings = Settings()
    candidate = {
        "id": "44444444-4444-4444-4444-444444444444",
        "lineage": "history-override-test",
        "strategy_type": "research_rule_spec_v1",
        "genome": _genome(),
    }
    baseline = validation_checkpoint_fingerprint(
        candidate=candidate, settings=settings
    )

    assert validation_checkpoint_fingerprint(
        candidate=candidate,
        settings=settings.model_copy(update={"quant_history_candles": 121}),
    ) != baseline
    assert validation_checkpoint_fingerprint(
        candidate={**candidate, "genome": _genome(240)},
        settings=settings,
    ) != baseline


def test_candidate_validation_rejects_invalid_override():
    class NoDataRepository:
        pass

    status, summary = asyncio.run(
        validate_strategy_candidate(
            candidate={
                "id": "55555555-5555-5555-5555-555555555555",
                "lineage": "history-override-test",
                "strategy_type": "research_rule_spec_v1",
                "genome": _genome(60),
            },
            settings=Settings(),
            backtest_repository=NoDataRepository(),
        )
    )

    assert status == "rejected"
    assert summary["rejection_reason"] == (
        "invalid_research_history_candles"
    )
