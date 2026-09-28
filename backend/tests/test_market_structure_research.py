from app.services.backtest_analysis import (
    build_market_structure_entry_gate,
    build_support_entry_confirmation_gate,
    summarize_market_structure_experiments,
)


def _snapshot(
    *,
    support_strength: str = "80",
    support_distance: str = "0.5",
    resistance_strength: str = "60",
    resistance_distance: str = "1.5",
) -> dict:
    return {
        "nearest_support_strength": support_strength,
        "nearest_support_distance_pct": support_distance,
        "nearest_resistance_strength": resistance_strength,
        "nearest_resistance_distance_pct": resistance_distance,
    }


def _context(
    snapshot_15: dict,
    snapshot_60: dict,
) -> dict:
    return {
        "snapshots": {
            15: snapshot_15,
            60: snapshot_60,
        }
    }


def test_strong_support_near_gate_uses_15m_or_60m() -> None:
    gate = build_market_structure_entry_gate(
        mode="strong_support_near",
        timeframes=(15, 60),
    )

    context = _context(
        _snapshot(
            support_strength="82",
            support_distance="0.6",
        ),
        _snapshot(
            support_strength="55",
            support_distance="0.4",
        ),
    )

    assert gate(context) is True


def test_no_near_strong_resistance_blocks_close_ceiling() -> None:
    gate = build_market_structure_entry_gate(
        mode="no_near_strong_resistance",
        timeframes=(15, 60),
    )

    context = _context(
        _snapshot(
            resistance_strength="88",
            resistance_distance="0.4",
        ),
        _snapshot(),
    )

    assert gate(context) is False


def test_support_advantage_requires_stronger_support() -> None:
    gate = build_market_structure_entry_gate(
        mode="support_stronger_than_resistance",
        timeframes=(15, 60),
    )

    assert gate(
        _context(
            _snapshot(
                support_strength="85",
                resistance_strength="70",
            ),
            _snapshot(
                support_strength="75",
                resistance_strength="65",
            ),
        )
    ) is True

    assert gate(
        _context(
            _snapshot(
                support_strength="65",
                resistance_strength="85",
            ),
            _snapshot(
                support_strength="60",
                resistance_strength="75",
            ),
        )
    ) is False


def test_support_confirmation_requires_both_timeframes() -> None:
    gate = build_market_structure_entry_gate(
        mode="support_confirmed_timeframes",
        timeframes=(15, 60),
    )

    assert gate(
        _context(
            _snapshot(
                support_strength="80",
                support_distance="0.5",
            ),
            _snapshot(
                support_strength="72",
                support_distance="0.9",
            ),
        )
    ) is True

    assert gate(
        _context(
            _snapshot(
                support_strength="80",
                support_distance="0.5",
            ),
            _snapshot(
                support_strength="68",
                support_distance="0.9",
            ),
        )
    ) is False


def test_market_structure_summary_reports_trade_quality() -> None:
    summary = summarize_market_structure_experiments(
        [
            {
                "variant": "A_runup_baseline",
                "return_pct": "-2",
                "max_drawdown_pct": "3",
                "trade_count": 4,
                "wins": 1,
                "losses": 3,
                "net_trade_pnl_usd": "-2",
                "entry_gate_rejections": 10,
            },
            {
                "variant": "A_runup_baseline",
                "return_pct": "1",
                "max_drawdown_pct": "1",
                "trade_count": 2,
                "wins": 1,
                "losses": 1,
                "net_trade_pnl_usd": "1",
                "entry_gate_rejections": 5,
            },
        ]
    )

    assert len(summary) == 1
    row = summary[0]
    assert row["total_trades"] == 6
    assert row["wins"] == 2
    assert row["losses"] == 4
    assert row["win_rate_pct"] == "33.33333333"
    assert row["mean_return_pct"] == "-0.50000000"
    assert row["mean_drawdown_pct"] == "2.00000000"
    assert row["total_net_trade_pnl_usd"] == "-1.00000000"
    assert row["mean_net_pnl_per_trade_usd"] == "-0.16666667"
    assert row["entry_gate_rejections"] == 15



def _confirmation_context(
    *,
    one_momentum: str = "0.20",
    five_momentum: str = "0.15",
    fifteen_score: str = "0.10",
    one_close: str = "101",
    one_vwap: str = "100",
    fifteen_macd_hist: str = "0.5",
) -> dict:
    return {
        "snapshots": {
            1: {
                "momentum_10_pct": one_momentum,
                "close_price": one_close,
                "vwap_20": one_vwap,
            },
            5: {
                "momentum_10_pct": five_momentum,
            },
            15: {
                "score": fifteen_score,
                "macd_histogram": fifteen_macd_hist,
            },
        }
    }


def test_support_confirmation_gate_keeps_base_gate() -> None:
    gate = build_support_entry_confirmation_gate(
        mode="1m_momentum_positive",
        base_gate=lambda context: False,
    )

    assert gate(_confirmation_context()) is False


def test_support_confirmation_1m_momentum_requires_positive() -> None:
    gate = build_support_entry_confirmation_gate(
        mode="1m_momentum_positive",
        base_gate=lambda context: True,
    )

    assert gate(_confirmation_context()) is True
    assert gate(
        _confirmation_context(one_momentum="-0.01")
    ) is False


def test_support_confirmation_above_vwap_requires_reclaim() -> None:
    gate = build_support_entry_confirmation_gate(
        mode="1m_above_vwap",
        base_gate=lambda context: True,
    )

    assert gate(_confirmation_context()) is True
    assert gate(
        _confirmation_context(
            one_close="99",
            one_vwap="100",
        )
    ) is False


def test_support_confirmation_15m_macd_requires_positive() -> None:
    gate = build_support_entry_confirmation_gate(
        mode="15m_macd_hist_positive",
        base_gate=lambda context: True,
    )

    assert gate(_confirmation_context()) is True
    assert gate(
        _confirmation_context(
            fifteen_macd_hist="-0.001",
        )
    ) is False


def test_support_confirmation_fast_bounce_needs_both_signals() -> None:
    gate = build_support_entry_confirmation_gate(
        mode="fast_bounce_confirmation",
        base_gate=lambda context: True,
    )

    assert gate(_confirmation_context()) is True
    assert gate(
        _confirmation_context(one_momentum="-0.01")
    ) is False
    assert gate(
        _confirmation_context(
            one_close="99",
            one_vwap="100",
        )
    ) is False


def test_support_confirmation_multi_tf_needs_1m_and_5m_momentum() -> None:
    gate = build_support_entry_confirmation_gate(
        mode="multi_tf_momentum_confirmation",
        base_gate=lambda context: True,
    )

    assert gate(_confirmation_context()) is True
    assert gate(
        _confirmation_context(five_momentum="-0.01")
    ) is False
