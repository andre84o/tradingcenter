"""Representative research data for the robustness tests: walk-forward
windows from the real backtest engine (fees, slippage, fresh capital per
window), shaped like stored ``research_experiment_windows`` rows."""

from __future__ import annotations

import functools
import math
import random
from datetime import datetime, timedelta, timezone
from decimal import Decimal

from app.domain.models import BacktestMode
from app.services.walk_forward import WalkForwardWindow, evaluate_walk_forward_window, summarize_walk_forward

START = datetime(2024, 1, 1, tzinfo=timezone.utc)


def candles(seed, count, interval=60):
    rnd = random.Random(seed)
    price, rows = 100.0, []
    for i in range(count):
        sigma = 0.012 if (i // 300) % 3 == 0 else 0.004
        open_price = price
        price *= math.exp(rnd.gauss(0.0001, sigma))
        high = max(open_price, price) * (1 + abs(rnd.gauss(0, sigma / 2)))
        low = min(open_price, price) * (1 - abs(rnd.gauss(0, sigma / 2)))
        rows.append({"open_time": (START + timedelta(minutes=interval * i)).isoformat(), "open": str(open_price),
                     "high": str(high), "low": str(low), "close": str(price), "vwap": str((high + low + price) / 3),
                     "volume_base": "1000000", "trade_count": 10})
    return rows


GENOME = {
    "lineage": "test-robustness", "strategy_type": "weighted_signal_v1", "trading_style": "day",
    "timeframe_weights": {"60": 1.0}, "weights": {"quant": 1.0, "news": 0.0, "macro": 0.0, "chief": 0.0},
    "entry_threshold": 0.05, "exit_threshold": 0.05, "min_confidence": 0.05, "risk_per_trade_pct": 0.01,
    "max_position_pct": 0.25, "stop_loss_pct": 0.02, "take_profit_rr": 2.0, "max_drawdown_pct": 0.5,
    "cooldown_minutes": 0,
}


@functools.lru_cache(maxsize=None)
def walk_forward(symbol, seed, windows=4):
    """Stored-like window rows from the real backtest engine (built once
    per test session; callers must not mutate them)."""
    rows = candles(seed, 24 * 165)
    results = []
    for k in range(windows):
        test_start = START + timedelta(days=100 + 15 * k)
        w = WalkForwardWindow(index=k + 1, train_start=test_start - timedelta(days=60), train_end=test_start,
                              purge_end=test_start, test_start=test_start, test_end=test_start + timedelta(days=14),
                              embargo_end=test_start + timedelta(days=14))
        results.append(evaluate_walk_forward_window(
            window=w, candle_sets={60: rows}, genome=GENOME, symbol=symbol, base_interval_minutes=60,
            initial_capital_usd=Decimal("100"), fee_bps=Decimal("40"), slippage_bps=Decimal("5"),
            mode=BacktestMode.RESEARCH, evaluation_interval_minutes=60, history_candles=120, min_candles=40,
            benchmark_interval_minutes=60,
        ))
    summary = summarize_walk_forward(results)
    stored = [{"window_index": item["window"]["index"], "test_start": item["window"]["test_start"],
               "test_end": item["window"]["test_end"], "result": item} for item in summary["windows"]]
    return stored, rows
