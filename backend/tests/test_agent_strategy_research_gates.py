from app.services.agent_strategy_research_gates import (
    build_agent_strategy_research_entry_gate,
)


def _base_snapshot() -> dict:
    return {
        "ema_200_warmup_complete": True,
        "ema_200_distance_pct": "1",
        "macd_histogram": "0.1",
        "momentum_10_pct": "1",
        "volume_ratio_20": "1.2",
        "rsi_14": "55",
        "close_price": "99",
        "vwap_20": "100",
        "nearest_support_strength": "80",
        "nearest_support_distance_pct": "0.5",
    }


def test_momentum_gate_requires_breakout_retest_confirmation() -> None:
    snapshot = _base_snapshot()
    snapshot["breakout_retest_confirmation"] = True
    gate = build_agent_strategy_research_entry_gate(
        "momentum-day"
    )

    assert gate({"snapshots": {15: snapshot}}) is True
    snapshot["breakout_retest_confirmation"] = False
    assert gate({"snapshots": {15: snapshot}}) is False




def test_momentum_gate_accepts_bollinger_breakout() -> None:
    snapshot = _base_snapshot()
    snapshot["bollinger_breakout_up"] = True
    snapshot["breakout_retest_confirmation"] = False
    gate = build_agent_strategy_research_entry_gate(
        "momentum-day"
    )

    assert gate({"snapshots": {5: snapshot}}) is True

def test_balanced_gate_requires_bullish_rsi_divergence_near_support() -> None:
    snapshot = _base_snapshot()
    snapshot["rsi_divergence"] = "bullish"
    gate = build_agent_strategy_research_entry_gate(
        "balanced-day"
    )

    assert gate({"snapshots": {15: snapshot}}) is True
    snapshot["rsi_divergence"] = "none"
    assert gate({"snapshots": {15: snapshot}}) is False


def test_news_gate_fails_closed_without_event_context() -> None:
    snapshot = _base_snapshot()
    snapshot.update(
        {
            "atr_expansion": True,
            "fair_value_gap": "bullish",
            "close_price": "101",
        }
    )
    gate = build_agent_strategy_research_entry_gate(
        "news-reactive-day"
    )

    assert gate({"snapshots": {5: snapshot}}) is False
    assert gate(
        {
            "snapshots": {5: snapshot},
            "event_context": {"active": True},
        }
    ) is True


def test_conservative_gate_requires_liquidity_sweep_reclaim() -> None:
    snapshot = _base_snapshot()
    snapshot["liquidity_sweep_reclaim"] = True
    gate = build_agent_strategy_research_entry_gate(
        "conservative-day"
    )

    assert gate({"snapshots": {15: snapshot}}) is True
    snapshot["liquidity_sweep_reclaim"] = False
    assert gate({"snapshots": {15: snapshot}}) is False


def test_macro_gate_requires_validated_market_structure_shift() -> None:
    snapshot = _base_snapshot()
    snapshot["market_structure_shift_bullish"] = True
    gate = build_agent_strategy_research_entry_gate(
        "macro-swing"
    )

    assert gate({"snapshots": {240: snapshot}}) is True
    snapshot["market_structure_shift_bullish"] = False
    assert gate({"snapshots": {240: snapshot}}) is False


def test_unknown_lineage_is_rejected() -> None:
    try:
        build_agent_strategy_research_entry_gate("unknown")
    except ValueError as exc:
        assert "Unknown seed-agent research lineage" in str(exc)
    else:
        raise AssertionError("Expected unknown lineage to fail")
