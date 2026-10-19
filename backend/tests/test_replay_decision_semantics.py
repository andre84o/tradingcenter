import logging
from datetime import datetime, timedelta, timezone
from decimal import Decimal

import pytest

from app.config import Settings
from app.domain.models import BacktestMode
from app.services import research_validation_checkpoint
from app.services.agent_strategy import (
    SCORE_FORMULA_VERSION,
    SCORE_NORMALIZATION_LEGACY_V1,
    SEED_AGENT_GENOMES,
)
from app.services.backtest import (
    REPLAY_CRITIC_VETO,
    REPLAY_SEMANTICS_LEGACY,
    REPLAY_SEMANTICS_LIVE_ALIGNED,
    replay_strategy_timeframes,
    run_multitimeframe_backtest,
)
from app.services.paper_agent_diagnostics import (
    compare_score_normalization,
    score_under_policy,
)
from app.services.research_validation_checkpoint import (
    validation_checkpoint_fingerprint,
)
from app.services.strategy_registry import required_timeframes_for_genome
from app.services.walk_forward_runner import (
    build_walk_forward_execution_protocol,
    replay_semantics_for_protocol,
)

END = datetime(2026, 1, 10, tzinfo=timezone.utc)


def _candles(count: int, interval_minutes: int) -> list[dict]:
    start = END - timedelta(minutes=interval_minutes * count)
    rows = []
    for index in range(count):
        price = Decimal("100") + Decimal(index) * Decimal("0.5")
        rows.append(
            {
                "open_time": (
                    start + timedelta(minutes=interval_minutes * index)
                ).isoformat(),
                "open": str(price),
                "high": str(price + Decimal("0.8")),
                "low": str(price - Decimal("0.4")),
                "close": str(price + Decimal("0.4")),
                "vwap": str(price + Decimal("0.2")),
                "volume_base": str(100 + index),
                "trade_count": 100 + index,
            }
        )
    return rows


def _candle_sets() -> dict[int, list[dict]]:
    return {
        interval: _candles(180, interval)
        for interval in (1, 5, 15, 60, 240)
    }


def _genome(**overrides) -> dict:
    genome = {
        "trading_style": "day",
        "entry_threshold": 0.10,
        "exit_threshold": 0.10,
        "min_confidence": 0.10,
        "risk_per_trade_pct": 0.01,
        "max_position_pct": 0.25,
        "stop_loss_pct": 0.02,
        "take_profit_rr": 4.0,
        "max_drawdown_pct": 0.50,
        "cooldown_minutes": 5,
        "weights": {"quant": 1, "news": 0, "macro": 0, "chief": 0},
        "timeframe_weights": {"1": 0.4, "5": 0.3, "15": 0.2, "60": 0.1},
    }
    genome.update(overrides)
    return genome


def _run(genome: dict, **kwargs) -> dict:
    return run_multitimeframe_backtest(
        candle_sets=_candle_sets(),
        genome=genome,
        symbol="BTC/USD",
        base_interval_minutes=1,
        initial_capital_usd=Decimal("100"),
        fee_bps=Decimal("0"),
        slippage_bps=Decimal("0"),
        **kwargs,
    )


BEARISH_ONLY_FILTER = {
    "version": "higher-timeframe-entry-filter-v1",
    "rules": [{"timeframe_minutes": 240, "allowed_biases": ["bearish"]}],
}


def test_replay_applies_live_higher_timeframe_filter():
    genome = _genome(higher_timeframe_entry_filter=BEARISH_ONLY_FILTER)

    aligned = _run(genome)
    legacy = _run(genome, replay_semantics=REPLAY_SEMANTICS_LEGACY)

    semantics = aligned["replay_decision_semantics"]
    assert semantics["version"] == REPLAY_SEMANTICS_LIVE_ALIGNED
    assert semantics["higher_timeframe_vetoes"] > 0
    assert aligned["score_diagnostics"]["entry_signal_count"] == 0
    assert 240 in aligned["context_timeframes"]
    # Legacy replay never read the filter and keeps its old context.
    assert legacy["score_diagnostics"]["entry_signal_count"] > 0
    assert 240 not in legacy["context_timeframes"]


def test_replay_enforces_seed_required_component_contract():
    # balanced-day requires Macro, which has no point-in-time history.
    genome = _genome(lineage="balanced-day")

    aligned = _run(genome)

    semantics = aligned["replay_decision_semantics"]
    assert semantics["required_component_vetoes"] > 0
    assert aligned["score_diagnostics"]["entry_signal_count"] == 0
    assert semantics["critic_veto"] == REPLAY_CRITIC_VETO


def test_research_raw_quant_requires_research_mode():
    with pytest.raises(ValueError, match="research mode"):
        _run(
            _genome(),
            mode=BacktestMode.FAITHFUL,
            research_raw_quant_score=True,
        )


def test_research_raw_quant_skips_agent_vetoes_and_is_labelled():
    genome = _genome(
        lineage="balanced-day",
        higher_timeframe_entry_filter=BEARISH_ONLY_FILTER,
    )

    raw = _run(
        genome,
        mode=BacktestMode.RESEARCH,
        research_raw_quant_score=True,
    )

    assert raw["score_diagnostics"]["entry_signal_count"] > 0
    assert raw["replay_decision_semantics"]["research_raw_quant_score"]
    assert raw["signal_source"] == "historical_multitimeframe_quant_research"


def test_unknown_replay_semantics_fail_closed():
    with pytest.raises(ValueError, match="replay decision semantics"):
        _run(_genome(), replay_semantics="replay-decision-semantics-v9")


def test_higher_timeframe_filter_timeframes_are_required_but_not_legacy():
    genome = next(
        item
        for item in SEED_AGENT_GENOMES
        if item["lineage"] == "macro-swing"
    )

    assert required_timeframes_for_genome(genome) == (15, 60, 240, 1440)
    assert replay_strategy_timeframes(
        genome, REPLAY_SEMANTICS_LIVE_ALIGNED
    ) == (15, 60, 240, 1440)
    assert replay_strategy_timeframes(
        genome, REPLAY_SEMANTICS_LEGACY
    ) == (15, 60)


def test_new_protocols_freeze_live_aligned_replay_and_old_ones_stay_legacy():
    protocol = build_walk_forward_execution_protocol(Settings())

    assert protocol["replay_decision_semantics"] == (
        REPLAY_SEMANTICS_LIVE_ALIGNED
    )
    old_protocol = {
        key: value
        for key, value in protocol.items()
        if key != "replay_decision_semantics"
    }
    assert replay_semantics_for_protocol(old_protocol) == (
        REPLAY_SEMANTICS_LEGACY
    )
    with pytest.raises(ValueError):
        replay_semantics_for_protocol(
            {**protocol, "replay_decision_semantics": "unknown"}
        )


def _weighted_candidate() -> dict:
    return {
        "id": "22222222-2222-2222-2222-222222222222",
        "lineage": "momentum-day",
        "strategy_type": "weighted_signal_v1",
        "genome": dict(SEED_AGENT_GENOMES[0]),
    }


def _rule_candidate() -> dict:
    return {
        "id": "33333333-3333-3333-3333-333333333333",
        "lineage": "research-checkpoint-test",
        "strategy_type": "research_rule_spec_v1",
        "genome": {
            "strategy_type": "research_rule_spec_v1",
            "research_only": True,
            "rule_spec": {
                "version": "research_rule_spec_v1",
                "direction": "long",
                "entry_rules": [
                    {
                        "timeframe_minutes": 15,
                        "feature": "macd_histogram",
                        "operator": "gt",
                        "value": 0,
                    }
                ],
                "exit_rules": [],
            },
        },
    }


def test_checkpoint_identity_changes_only_for_weighted_genomes(monkeypatch):
    settings = Settings()
    weighted = validation_checkpoint_fingerprint(
        candidate=_weighted_candidate(), settings=settings
    )
    rule = validation_checkpoint_fingerprint(
        candidate=_rule_candidate(), settings=settings
    )

    monkeypatch.setattr(
        research_validation_checkpoint,
        "REPLAY_SEMANTICS_LIVE_ALIGNED",
        "replay-decision-semantics-test",
    )

    assert validation_checkpoint_fingerprint(
        candidate=_weighted_candidate(), settings=settings
    ) != weighted
    assert validation_checkpoint_fingerprint(
        candidate=_rule_candidate(), settings=settings
    ) == rule


def test_diagnostics_choose_legacy_denominator_by_formula_version():
    weights = SEED_AGENT_GENOMES[3]["weights"]  # conservative-day
    inputs = {
        "components": {"quant": 1, "news": 0, "macro": 0},
        "weights": weights,
        "contribution_available": {
            "quant": True,
            "news": True,
            "macro": True,
        },
        "policy": SCORE_NORMALIZATION_LEGACY_V1,
    }

    pre_fix, pre_fix_denominator = score_under_policy(**inputs)
    current, current_denominator = score_under_policy(
        **inputs,
        score_formula_version=SCORE_FORMULA_VERSION,
    )

    assert pre_fix_denominator == Decimal("3.4")
    assert pre_fix == Decimal("1") / Decimal("3.4")
    assert current_denominator == Decimal("2.0")
    assert current == Decimal("0.5")


def test_diagnostics_warn_about_decisions_without_formula_version(caplog):
    genome = SEED_AGENT_GENOMES[0]
    row = {
        "lineage": genome["lineage"],
        "genome": genome,
        "components": {"quant": 0.5, "news": 0, "macro": 0},
        "contribution_available": {
            "quant": True,
            "news": True,
            "macro": True,
        },
        "python_chief": True,
    }

    with caplog.at_level(logging.WARNING):
        report = compare_score_normalization(
            [
                row,
                {**row, "score_formula_version": SCORE_FORMULA_VERSION},
            ]
        )

    assert report["legacy_formula_decisions"] == 1
    assert "score_formula_version" in caplog.text
