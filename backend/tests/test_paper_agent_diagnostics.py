from datetime import datetime, timedelta, timezone
from decimal import Decimal

import pytest

from app.services.agent_strategy import (
    SCORE_NORMALIZATION_ACTIVE_V2,
    SCORE_NORMALIZATION_LEGACY_V1,
    SEED_AGENT_GENOMES,
    evaluate_agent_signal,
)
from app.services.paper_agent_diagnostics import (
    EXIT_POLICY_PROFIT_PROTECTION,
    EXIT_POLICY_PROTECTIVE_ONLY,
    EXIT_POLICY_RUNTIME,
    EXIT_POLICY_SCORE_ONLY,
    SCORE_NORMALIZATION_CONFIGURED_COMPONENTS,
    Candle,
    DecisionInput,
    Friction,
    ScorePoint,
    aggregate_attributions,
    attribute_paper_episode,
    compare_score_normalization,
    quant_score_for_variant,
    replay_weighted_genome,
    score_under_policy,
    simulate_long_exit,
    trade_metrics,
)

T0 = datetime(2026, 10, 1, tzinfo=timezone.utc)
FRICTION = Friction(fee_bps=Decimal("40"), slippage_bps=Decimal("5"))


def _genome(lineage: str) -> dict:
    return next(g for g in SEED_AGENT_GENOMES if g["lineage"] == lineage)


def _candles(prices: list[tuple[str, str, str, str]]) -> list[Candle]:
    return [
        Candle(
            open_time=T0 + timedelta(minutes=index + 1),
            open=Decimal(o),
            high=Decimal(h),
            low=Decimal(low),
            close=Decimal(c),
        )
        for index, (o, h, low, c) in enumerate(prices)
    ]


def _simulate(policy: str, candles, scores=()) -> dict:
    return simulate_long_exit(
        policy=policy,
        entry_at=T0,
        entry_reference_price=Decimal("100"),
        candles=candles,
        score_path=list(scores),
        stop_loss_pct=Decimal("0.02"),
        take_profit_rr=Decimal("2"),
        max_hold_minutes=60,
        exit_threshold=Decimal("0.22"),
        friction=FRICTION,
    )


def test_score_recomputation_matches_runtime_signal() -> None:
    genome = _genome("balanced-day")
    run = {
        "quant_context": {
            "BTC/USD": {
                "1": {"score": 0.4},
                "5": {"score": 0.5},
                "15": {"score": 0.6},
                "60": {"score": 0.2},
            }
        },
        "outputs": [
            {"role": "news", "output": {"events": []}},
            {"role": "macro", "output": {"macro_regime": "risk_on"}},
        ],
        "final_decisions": {"decision_engine": "python_agent_strategy_v2"},
    }
    # Since score-agent-availability-v2 the runtime legacy formula drops the
    # Python-Chief reserve, which is the diagnostic configured-components
    # variant; the diagnostic legacy variant keeps the pre-fix formula used
    # by persisted decisions.
    for policy, recompute_policy in (
        (
            SCORE_NORMALIZATION_LEGACY_V1,
            SCORE_NORMALIZATION_CONFIGURED_COMPONENTS,
        ),
        (SCORE_NORMALIZATION_ACTIVE_V2, SCORE_NORMALIZATION_ACTIVE_V2),
    ):
        signal = evaluate_agent_signal(
            genome={**genome, "score_normalization_policy": policy},
            symbol="BTC/USD",
            intelligence_run=run,
        )
        score, denominator = score_under_policy(
            components=signal.snapshot["components"],
            weights=genome["weights"],
            contribution_available=signal.snapshot[
                "score_contribution_available"
            ],
            policy=recompute_policy,
        )
        assert score == signal.score
        assert float(denominator) == signal.snapshot["score_denominator"]


def test_configured_components_policy_only_drops_chief_reserve() -> None:
    genome = _genome("conservative-day")
    score, denominator = score_under_policy(
        components={"quant": 1, "news": 0, "macro": 0},
        weights=genome["weights"],
        contribution_available={"quant": True, "news": False, "macro": True},
        policy=SCORE_NORMALIZATION_CONFIGURED_COMPONENTS,
    )

    assert denominator == Decimal("2.0")
    assert score == Decimal("0.5")


def test_normalization_comparison_separates_gate_from_normalization() -> None:
    genome = _genome("balanced-day")
    rows = [
        {
            "lineage": "balanced-day",
            "genome": genome,
            "components": {"quant": 0.8, "news": 0.0, "macro": 0.0},
            "contribution_available": {
                "quant": True,
                "news": True,
                "macro": False,
            },
            "higher_timeframe_passed": True,
            "critic_block_entry": False,
        },
        {
            "lineage": "balanced-day",
            "genome": genome,
            "components": {"quant": 0.2, "news": 0.0, "macro": 1.0},
            "contribution_available": {
                "quant": True,
                "news": True,
                "macro": True,
            },
            "higher_timeframe_passed": False,
            "critic_block_entry": False,
        },
    ]

    report = compare_score_normalization(rows)["lineages"]["balanced-day"]

    # Row 1: v2 reaches 0.8/1.9 = 0.42 >= 0.34 but Macro is required and
    # unavailable -> false newly-reachable, blocked by the gate.
    assert report["newly_reachable_v2_vs_legacy"] == 2
    assert report["false_newly_reachable_v2_blocked_by_required_gate"] == 1
    assert report["buy_crossings"][SCORE_NORMALIZATION_ACTIVE_V2] == 2
    assert report["buy_crossings_after_required_gate"][
        SCORE_NORMALIZATION_ACTIVE_V2
    ] == 1
    # Row 2 passes the gate but the 4h filter blocks it.
    assert report["buy_crossings_after_all_entry_filters"][
        SCORE_NORMALIZATION_ACTIVE_V2
    ] == 0
    assert report["buy_crossings"][SCORE_NORMALIZATION_LEGACY_V1] == 0
    assert report["unavailable_component_sets"] == {"macro": 1, "none": 1}
    assert report["evidence_strength"] == "anecdotal_n_lt_10"


def test_stop_loss_exit_and_conservative_intrabar_ambiguity() -> None:
    candles = _candles([("100", "105", "97", "101")])
    trade = _simulate(EXIT_POLICY_PROTECTIVE_ONLY, candles)

    assert trade["exit_reason"] == "stop_loss_exit"
    assert trade["intrabar_ambiguous"] is True
    assert trade["exit_reference_price"] == pytest.approx(98.0)
    assert trade["net_return_pct"] < trade["gross_market_return_pct"]
    assert trade["fee_drag_pct"] > 0
    assert trade["slippage_drag_pct"] > 0


def test_take_profit_and_net_return_follow_paper_fill_semantics() -> None:
    candles = _candles([("100", "101", "99.5", "100.5"), ("100.5", "104.5", "100", "104")])
    trade = _simulate(EXIT_POLICY_RUNTIME, candles)

    entry_fill = Decimal("100") * Decimal("1.0005")
    exit_fill = Decimal("104") * Decimal("0.9995")
    expected = (
        exit_fill * Decimal("0.996") / (entry_fill * Decimal("1.004")) - 1
    ) * 100
    assert trade["exit_reason"] == "take_profit_exit"
    assert trade["net_return_pct"] == pytest.approx(float(expected))
    assert trade["mfe_pct"] >= 0
    assert trade["mae_pct"] >= 0


def test_score_exit_only_applies_to_score_policies() -> None:
    candles = _candles([("100", "100.5", "99.5", "100")] * 5)
    scores = [ScorePoint(at=T0 + timedelta(minutes=2, seconds=5), price=Decimal("99.8"), score=Decimal("-0.3"))]

    runtime = _simulate(EXIT_POLICY_RUNTIME, candles, scores)
    score_only = _simulate(EXIT_POLICY_SCORE_ONLY, candles, scores)
    protective = _simulate(EXIT_POLICY_PROTECTIVE_ONLY, candles, scores)

    assert runtime["exit_reason"] == "score_exit"
    assert score_only["exit_reason"] == "score_exit"
    assert protective["exit_reason"] == "data_end"
    assert protective["complete"] is False


def test_profit_protection_trails_after_activation() -> None:
    candles = _candles(
        [
            ("100", "102", "100", "101.8"),
            ("101.8", "101.9", "101.2", "101.3"),
        ]
    )
    trade = _simulate(EXIT_POLICY_PROFIT_PROTECTION, candles)

    assert trade["exit_reason"] == "profit_protection_trailing_exit"
    assert trade["exit_reference_price"] == pytest.approx(102 * 0.995)


def test_max_hold_exit() -> None:
    candles = _candles([("100", "100.2", "99.9", "100")] * 70)
    trade = _simulate(EXIT_POLICY_PROTECTIVE_ONLY, candles)

    assert trade["exit_reason"] == "maximum_holding_time_exit"
    assert trade["holding_minutes"] == pytest.approx(60)


def test_quant_variant_excludes_order_book_exactly() -> None:
    # score = mean(rsi, macd, mom, vwap, obi) = (0.5*4 + 1.0)/5 = 0.6
    without = quant_score_for_variant(
        timeframe_scores={"1": 0.6},
        timeframe_weights={"1": 1},
        order_book_imbalance_by_timeframe={"1": 1.0},
        exclude_order_book=True,
    )
    assert without == Decimal("0.5")
    assert (
        quant_score_for_variant(
            timeframe_scores={"1": 0.6},
            timeframe_weights={"1": 1},
            exclude_order_book=True,
        )
        is None
    )


def test_replay_respects_cooldown_open_position_and_entry_gate() -> None:
    genome = _genome("momentum-day")
    decisions = [
        DecisionInput(
            at=T0 + timedelta(minutes=minute),
            symbol="BTC/USD",
            price=Decimal("100"),
            timeframe_scores={"1": 1.0, "5": 1.0, "15": 1.0, "60": 1.0},
            components={"news": 0.0, "macro": 0.0},
            regime="bull",
        )
        for minute in range(0, 40)
    ]
    candles = {"BTC/USD": _candles([("100", "100.1", "99.9", "100")] * 1200)}

    replay = replay_weighted_genome(
        decisions=decisions,
        genome=genome,
        timeframe_weights=genome["timeframe_weights"],
        candles_by_symbol=candles,
        friction=FRICTION,
        max_hold_minutes=30,
    )
    # Entry at 0, held to max hold 30, cooldown 20 already elapsed -> 2nd entry.
    assert replay["buy_signal_count"] == 40
    assert replay["metrics"]["sample_size"] == 2

    gated = replay_weighted_genome(
        decisions=decisions,
        genome=genome,
        timeframe_weights=genome["timeframe_weights"],
        candles_by_symbol=candles,
        friction=FRICTION,
        max_hold_minutes=30,
        entry_gate=lambda item: {"passed": False},
    )
    assert gated["metrics"]["sample_size"] == 0
    assert gated["economic_gate_blocked"] == 40


def test_trade_metrics_profit_factor_and_drawdown() -> None:
    trades = [
        {
            "entry_at": f"2026-10-01T00:0{i}:00+00:00",
            "net_return_pct": value,
            "gross_market_return_pct": value + 0.9,
            "mfe_pct": 1.0,
            "mae_pct": 0.5,
            "fee_drag_pct": 0.8,
            "slippage_drag_pct": 0.1,
            "exit_reason": "stop_loss_exit",
            "holding_minutes": 10,
        }
        for i, value in enumerate([1.0, -2.0, -1.0])
    ]

    metrics = trade_metrics(trades)

    assert metrics["profit_factor"] == pytest.approx(1 / 3)
    assert metrics["max_drawdown_sum_of_net_returns_pct"] == pytest.approx(-3.0)
    assert metrics["win_rate"] == pytest.approx(1 / 3)


def test_episode_attribution_labels_failure_modes() -> None:
    episode = {
        "lineage": "momentum-day",
        "symbol": "BTC/USD",
        "average_entry_price_usd": "100.05",
        "average_exit_price_usd": "100.2",
        "entry_cash_out_usd": "100",
        "exchange_fee_usd": "0.8",
        "slippage_cost_usd": "0.1",
        "net_trade_pnl_usd": "-0.6",
        "net_return_pct": "-0.6",
        "mfe_pct": "0.4",
        "mae_pct": "0.3",
        "exit_reason": "approved_exit",
        "requested_notional_usd": "100",
        "approved_notional_usd": "50",
        "entry_raw_quant": {
            "1": {
                "rsi_14": "74",
                "close_price": "100",
                "vwap_20": "99",
                "atr_14": "0.5",
            }
        },
        "entry_strategy_snapshot": {
            "components": {"quant": 0.7, "news": 0, "macro": 0},
            "deterministic_market_regime": {
                "directional_state": "bearish",
                "primary_regime": "bear_trend",
            },
        },
    }

    row = attribute_paper_episode(episode, friction=FRICTION)
    modes = set(row["failure_modes"])

    assert {
        "no_opportunity_mfe_below_break_even",
        "friction_turned_market_winner_into_loss",
        "score_reversal_exit_loss",
        "late_entry_extended_price",
        "regime_mismatch_long_in_bearish_context",
        "risk_sizing_capped",
    } <= modes
    assert row["gross_market_return_pct"] > 0

    aggregate = aggregate_attributions([row])
    lineage = aggregate["lineages"]["momentum-day"]
    assert lineage["overall"]["friction_share_of_net_loss"] == pytest.approx(
        0.9 / 0.6
    )
    assert "approved_exit" in lineage["by_exit_reason"]
