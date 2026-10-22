"""Monte Carlo Stress Testing v1: how fragile a historically tested result
is when the order and size of its trade outcomes vary.

Research only. A simulation re-orders and re-weights the closed trades the
validation already stored (``research_trade_sample``); it creates no new
evidence. A simulated path is never a new trade, an independent test or an
extra out-of-sample window, it never feeds a Promotion Gate, Challenger,
Champion, Risk Guard, PAPER or LIVE decision and nothing optimizes a
strategy from it.

Method (``METHOD``): circular moving-block bootstrap of the chronological
sequence of trade returns. A trade return is the trade's net PnL after fees
and slippage divided by its window's equity before the entry, so a
resampled trade keeps the sizing it had relative to the account. Blocks of
``block_length = max(1, round(n ** (1/3)))`` consecutive trades keep the
serial dependence between neighbouring trades (streaks, clustered regimes).
The resampled sequence is cut into the original walk-forward windows: every
window keeps its own trade count, its own fresh starting capital and its own
period, exactly as the validation ran it (no compounding across windows
inside a window, no window gets trades of more time than it had). Per
simulated path the test's net PnL is the sum of its windows (the Research
Hub convention), its return the windows compounded, and its drawdown the
worst window.

Business outcome versus mark-to-market. The simulated drawdown is the
realized-equity drawdown between closed trades. The stored trades do not
carry an equity curve, so the intra-trade (mark-to-market) drawdown is only
estimated from the stored adverse excursion (``path_metrics.mae_pct``): from
the realized equity peak to the equity before the entry minus the entry
costs and the worst adverse move of the full position
(``intra_trade_estimate``; a partial exit is ignored, which overstates the
move, and a peak inside a trade is not stored, which can understate the
drawdown against the validation's mark-to-market curve). The validation's
own mark-to-market drawdown per window is reported as observed history,
never resampled. Without MAE on every trade no estimate is reported.

Scenarios apply to every stored trade before resampling, with the same
random draws for every scenario (common random numbers), so their
differences come from the assumption only:

- ``baseline``: the stored outcomes;
- ``cost_x2``: fees and slippage paid twice;
- ``cost_plus_10bps``: 10 extra basis points of cost per side on the entry
  and exit notional;
- ``degraded_market``: winning returns x 0.75, losing returns and the
  adverse excursion x 1.25;
- ``combined``: ``cost_x2`` and ``degraded_market`` together.

A return can never fall below -100 % (long-only spot, no leverage). AI
platform cost is not trading PnL and is not part of any figure.

Fail closed. Fewer than ``MIN_TRADES`` trades, a sample that does not
reconcile with its stored windows (``research_trade_sample``) or a sample
over the resource limits gives ``INSUFFICIENT_DATA`` (or
``LIMIT_EXCEEDED``) and no risk figure.

BTC/ETH together (``build_joint_stress``): only when both symbols were
tested on identical walk-forward windows. Weeks of the common test time are
resampled jointly (the same calendar block for both symbols), which keeps
the real cross-symbol dependence of their trade outcomes. Concurrent real
exposure comes from the trade audits (both positions open at once) and the
correlation of the two symbols during that exposure from
``correlated_exposure.build_correlated_exposure_context``; without
synchronized prices or concurrent exposure that part says so instead of
assuming a correlation.
"""

from __future__ import annotations

import bisect
import math
from datetime import datetime, timedelta
from decimal import Decimal
from typing import Any

import numpy as np

from app.services.correlated_exposure import build_correlated_exposure_context
from app.services.research_trade_sample import (
    TRADE_SAMPLE_VERSION,
    SampleTrade,
    TradeSample,
    parse_time,
)
from app.services.volatility_intelligence import fingerprint, trade_digest

MONTE_CARLO_VERSION = "monte-carlo-stress-v1"
METHOD = "circular_moving_block_bootstrap_of_trade_returns_per_walk_forward_window"
JOINT_METHOD = "synchronized_calendar_block_bootstrap_of_trade_pnl"
DEFAULT_SEED = 20261022
DEFAULT_SIMULATIONS = 2000
MIN_SIMULATIONS = 100
MAX_SIMULATIONS = 10_000
MIN_TRADES = 30
MAX_TRADES = 100_000
# Resampled values held in memory at once (per array) bound RAM to tens of
# MB whatever the sample size.
MAX_CHUNK_CELLS = 2_000_000
PERCENTILES = (1, 5, 25, 50, 75, 95, 99)
DRAWDOWN_THRESHOLDS_PCT = (10, 20, 30)

JOINT_SYMBOLS = ("BTC/USD", "ETH/USD")
JOINT_BLOCK_DAYS = 7
MIN_JOINT_BLOCKS_WITH_TRADES = 8
JOINT_SHOCKS_PCT = (5, 10, 20)

SCENARIOS: dict[str, dict[str, float]] = {
    "baseline": {"cost_multiplier": 1.0, "extra_cost_bps_per_side": 0.0, "win_scale": 1.0, "loss_scale": 1.0},
    "cost_x2": {"cost_multiplier": 2.0, "extra_cost_bps_per_side": 0.0, "win_scale": 1.0, "loss_scale": 1.0},
    "cost_plus_10bps": {"cost_multiplier": 1.0, "extra_cost_bps_per_side": 10.0, "win_scale": 1.0, "loss_scale": 1.0},
    "degraded_market": {"cost_multiplier": 1.0, "extra_cost_bps_per_side": 0.0, "win_scale": 0.75, "loss_scale": 1.25},
    "combined": {"cost_multiplier": 2.0, "extra_cost_bps_per_side": 0.0, "win_scale": 0.75, "loss_scale": 1.25},
}

AUTHORITY = {
    "research_only": True,
    "simulated_observations_are_evidence": False,
    "counts_as_trades": False,
    "counts_as_out_of_sample_windows": False,
    "promotion_effect": False,
    "optimization_effect": False,
    "risk_guard_effect": False,
    "paper_mutation": False,
    "live_execution": False,
}


class MonteCarloError(ValueError):
    pass


def block_length(n: int) -> int:
    return max(1, round(n ** (1.0 / 3.0)))


def _scenario_arrays(trades: list[SampleTrade], scenario: dict[str, float]) -> tuple[np.ndarray, np.ndarray | None]:
    """Per stored trade: the scenario's return fraction and its intra-trade
    trough as a fraction of the equity before the entry (None without MAE)."""
    equity = np.array([t.equity_before_usd for t in trades], dtype=float)
    net = np.array([t.net_pnl_usd for t in trades], dtype=float)
    costs = np.array([t.costs_usd for t in trades], dtype=float)
    entry_notional = np.array([t.entry_notional_usd for t in trades], dtype=float)
    notional = entry_notional + np.array([t.exit_notional_usd for t in trades], dtype=float)
    adjusted = (
        net
        - (scenario["cost_multiplier"] - 1.0) * costs
        - scenario["extra_cost_bps_per_side"] / 10_000.0 * notional
    )
    adjusted = np.where(adjusted > 0, adjusted * scenario["win_scale"], adjusted * scenario["loss_scale"])
    returns = np.maximum(adjusted / equity, -1.0)
    if any(t.mae_pct is None for t in trades):
        return returns, None
    mae = np.array([t.mae_pct for t in trades], dtype=float) / 100.0 * entry_notional * scenario["loss_scale"]
    # Fees are charged per side in proportion to notional: the entry share
    # of the trade's fees and slippage was paid before the adverse move.
    entry_costs = costs * scenario["cost_multiplier"] * np.divide(
        entry_notional, notional, out=np.zeros_like(notional), where=notional > 0
    ) + scenario["extra_cost_bps_per_side"] / 10_000.0 * entry_notional
    trough = np.minimum((mae + entry_costs) / equity, 1.0)
    return returns, trough


def _longest_true_run(matrix: np.ndarray) -> np.ndarray:
    if matrix.shape[1] == 0:
        return np.zeros(matrix.shape[0], dtype=int)
    counts = np.cumsum(matrix, axis=1)
    resets = np.maximum.accumulate(np.where(~matrix, counts, 0), axis=1)
    return (counts - resets).max(axis=1)


def _evaluate_paths(
    returns: np.ndarray,
    trough: np.ndarray | None,
    window_sizes: list[int],
    capitals: list[float],
) -> dict[str, np.ndarray]:
    """Window-by-window equity of resampled paths (rows): net PnL, compound
    return, worst-window realized and intra-trade drawdown, losing streak."""
    paths = returns.shape[0]
    total_pnl = np.zeros(paths)
    growth = np.ones(paths)
    worst_dd = np.zeros(paths)
    worst_intra = np.zeros(paths) if trough is not None else None
    start = 0
    for size, capital in zip(window_sizes, capitals):
        if size == 0:
            continue
        block = returns[:, start:start + size]
        equity = capital * np.cumprod(1.0 + block, axis=1)
        before = np.concatenate([np.full((paths, 1), capital), equity[:, :-1]], axis=1)
        peak = np.maximum.accumulate(np.maximum(before, capital), axis=1)
        dd = np.where(peak > 0, (peak - equity) / peak, 0.0).max(axis=1)
        worst_dd = np.maximum(worst_dd, dd)
        if trough is not None and worst_intra is not None:
            low = before * (1.0 - trough[:, start:start + size])
            intra = np.where(peak > 0, (peak - np.minimum(low, equity)) / peak, 0.0).max(axis=1)
            worst_intra = np.maximum(worst_intra, intra)
        total_pnl += equity[:, -1] - capital
        growth *= equity[:, -1] / capital
        start += size
    out = {
        "net_pnl_usd": total_pnl,
        "compound_return_pct": (growth - 1.0) * 100.0,
        "max_window_drawdown_pct": worst_dd * 100.0,
        "max_losing_streak": _longest_true_run(returns <= 0).astype(float),
    }
    if worst_intra is not None:
        out["max_window_intra_trade_drawdown_estimate_pct"] = worst_intra * 100.0
    return out


def _distribution(values: np.ndarray) -> dict[str, Any]:
    ordered = np.sort(values)
    tail = ordered[: max(1, int(math.ceil(len(ordered) * 0.05)))]
    return {
        "mean": round(float(ordered.mean()), 6),
        "min": round(float(ordered[0]), 6),
        "max": round(float(ordered[-1]), 6),
        "percentiles": {
            f"p{p}": round(float(np.percentile(ordered, p, method="linear")), 6) for p in PERCENTILES
        },
        "expected_shortfall_5pct": round(float(tail.mean()), 6),
    }


def _observed(trades: list[SampleTrade], sample: TradeSample, scenario: dict[str, float]) -> dict[str, Any]:
    returns, trough = _scenario_arrays(trades, scenario)
    sizes = [len(w.trades) for w in sample.windows]
    capitals = [w.capital_usd or 0.0 for w in sample.windows]
    paths = _evaluate_paths(returns[None, :], None if trough is None else trough[None, :], sizes, capitals)
    return {key: round(float(value[0]), 6) for key, value in paths.items()}


def _usable_sample_reasons(sample: TradeSample, *, min_trades: int) -> list[str]:
    if not sample.usable:
        return [issue["code"] for issue in sample.fatal] or ["no_windows"]
    if len(sample.trades) < min_trades:
        return ["too_few_trades"]
    return []


def build_stress_report(
    *,
    experiment: dict[str, Any],
    sample: TradeSample,
    seed: int = DEFAULT_SEED,
    simulations: int = DEFAULT_SIMULATIONS,
    min_trades: int = MIN_TRADES,
) -> dict[str, Any]:
    """The Monte Carlo stress report of one stored experiment (one symbol)."""
    if not MIN_SIMULATIONS <= simulations <= MAX_SIMULATIONS:
        raise MonteCarloError(f"simulations must be between {MIN_SIMULATIONS} and {MAX_SIMULATIONS}")
    if isinstance(seed, bool) or not isinstance(seed, int) or seed < 0:
        raise MonteCarloError("seed must be a non-negative integer")
    trades = [t for w in sample.windows for t in w.trades]
    windows = sample.windows
    stored_mtm = [w.stored_max_drawdown_pct for w in windows if w.stored_max_drawdown_pct is not None]
    base: dict[str, Any] = {
        "version": MONTE_CARLO_VERSION,
        "trade_sample_version": TRADE_SAMPLE_VERSION,
        "source": "research_experiment_windows.result.strategy.trade_audit",
        "experiment_id": str(experiment.get("id")),
        "symbol": experiment.get("symbol"),
        "method": METHOD,
        "seed": seed,
        "simulations": simulations,
        "sample_size": len(trades),
        "window_count": len(windows),
        "window_trade_counts": [len(w.trades) for w in windows],
        "window_capital_usd": sorted({w.capital_usd for w in windows if w.capital_usd is not None}),
        "assumptions": {
            "scenarios": {name: dict(values) for name, values in SCENARIOS.items()},
            "trade_return": "net_pnl_after_fees_and_slippage / window_equity_before_entry",
            "windows": "each window keeps its own trade count, starting capital and period",
            "net_pnl": "sum of windows",
            "return": "windows compounded",
            "drawdown": "worst window, realized equity between closed trades",
            "intra_trade_estimate": (
                "from the realized equity peak to the equity before entry minus entry costs and the "
                "stored MAE of the full position; peaks inside a trade are not stored"
            ),
            "ai_platform_cost_in_trading_pnl": False,
            "min_return_fraction": -1.0,
        },
        "sample_issues": sample.issues,
        "authority": dict(AUTHORITY),
        "input_fingerprint": fingerprint({
            "version": MONTE_CARLO_VERSION,
            "experiment_id": str(experiment.get("id")),
            "trades": trade_digest(sample),
            "seed": seed,
            "simulations": simulations,
            "min_trades": min_trades,
            "scenarios": SCENARIOS,
        }),
    }
    reasons = _usable_sample_reasons(sample, min_trades=min_trades)
    if reasons:
        return {**base, "status": "INSUFFICIENT_DATA", "reasons": reasons}
    if len(trades) > MAX_TRADES:
        return {**base, "status": "LIMIT_EXCEEDED", "reasons": [f"more_than_{MAX_TRADES}_trades"]}

    n = len(trades)
    length = block_length(n)
    blocks = -(-n // length)
    sizes = [len(w.trades) for w in windows]
    capitals = [w.capital_usd or 0.0 for w in windows]
    arrays = {name: _scenario_arrays(trades, values) for name, values in SCENARIOS.items()}
    collected: dict[str, dict[str, list[np.ndarray]]] = {name: {} for name in SCENARIOS}
    rng = np.random.Generator(np.random.PCG64(seed))
    chunk = max(1, min(500, MAX_CHUNK_CELLS // n))
    offsets = np.arange(length)
    done = 0
    while done < simulations:
        rows = min(chunk, simulations - done)
        starts = rng.integers(0, n, size=(rows, blocks))
        index = ((starts[:, :, None] + offsets) % n).reshape(rows, blocks * length)[:, :n]
        for name, (returns, trough) in arrays.items():
            result = _evaluate_paths(
                returns[index], None if trough is None else trough[index], sizes, capitals
            )
            for key, values in result.items():
                collected[name].setdefault(key, []).append(values)
        done += rows

    scenarios: dict[str, Any] = {}
    for name in SCENARIOS:
        metrics = {key: np.concatenate(parts) for key, parts in collected[name].items()}
        pnl = metrics["net_pnl_usd"]
        dd = metrics["max_window_drawdown_pct"]
        scenarios[name] = {
            "observed": _observed(trades, sample, SCENARIOS[name]),
            "probability_negative_net_pnl": round(float((pnl < 0).mean()), 6),
            "probability_window_drawdown_at_least_pct": {
                str(t): round(float((dd >= t).mean()), 6) for t in DRAWDOWN_THRESHOLDS_PCT
            },
            "distributions": {key: _distribution(values) for key, values in metrics.items()},
        }
    return {
        **base,
        "status": "READY",
        "reasons": [],
        "block_length": length,
        "intra_trade_estimate_available": arrays["baseline"][1] is not None,
        "observed_mark_to_market": {
            "source": "strategy.max_drawdown_pct per stored window (validation equity curve)",
            "worst_window_drawdown_pct": round(max(stored_mtm), 6) if stored_mtm else None,
            "resampled": False,
        },
        "scenarios": scenarios,
    }


# ---- BTC/ETH together ----------------------------------------------------


def _window_key(sample: TradeSample) -> list[tuple[str, str]]:
    return [
        (w.test_start.isoformat() if w.test_start else "", w.test_end.isoformat() if w.test_end else "")
        for w in sample.windows
    ]


def _calendar_blocks(windows: list[Any], days: int) -> list[tuple[datetime, datetime]]:
    blocks = []
    step = timedelta(days=days)
    for window in windows:
        start = window.test_start
        while start < window.test_end:
            blocks.append((start, min(start + step, window.test_end)))
            start += step
    return blocks


def _exposure_intervals(sample: TradeSample) -> list[tuple[datetime, datetime, float]]:
    return [(t.entry_time, t.exit_time, t.entry_notional_usd) for t in sample.trades]


def concurrent_exposure(
    left: list[tuple[datetime, datetime, float]],
    right: list[tuple[datetime, datetime, float]],
) -> dict[str, Any]:
    """Time both symbols held a position at once (real trade audits) and the
    exposures at the largest such overlap."""
    minutes = 0.0
    pairs = 0
    peak: tuple[float, float, float] | None = None
    overlaps: list[tuple[datetime, datetime]] = []
    j = 0
    for start, end, notional in left:
        while j < len(right) and right[j][1] <= start:
            j += 1
        k = j
        while k < len(right) and right[k][0] < end:
            lo, hi = max(start, right[k][0]), min(end, right[k][1])
            if hi > lo:
                pairs += 1
                minutes += (hi - lo).total_seconds() / 60.0
                overlaps.append((lo, hi))
                total = notional + right[k][2]
                if peak is None or total > peak[0]:
                    peak = (total, notional, right[k][2])
            k += 1
    return {
        "overlapping_trade_pairs": pairs,
        "concurrent_exposure_minutes": round(minutes, 2),
        "peak": peak,
        "intervals": overlaps,
    }


def _series_within(rows: list[dict[str, Any]], intervals: list[tuple[datetime, datetime]]) -> list[dict[str, Any]]:
    starts = [lo for lo, _ in intervals]
    out = []
    for row in rows:
        when = parse_time(row.get("open_time"))
        if when is None:
            continue
        index = bisect.bisect_right(starts, when) - 1
        if index >= 0 and intervals[index][0] <= when < intervals[index][1]:
            out.append(row)
    return out


def build_joint_stress(
    *,
    experiments: dict[str, dict[str, Any]],
    samples: dict[str, TradeSample],
    price_series: dict[str, list[dict[str, Any]]] | None,
    seed: int = DEFAULT_SEED,
    simulations: int = DEFAULT_SIMULATIONS,
    min_trades: int = MIN_TRADES,
) -> dict[str, Any]:
    """BTC/USD and ETH/USD stressed together, or why that is not possible."""
    if not MIN_SIMULATIONS <= simulations <= MAX_SIMULATIONS:
        raise MonteCarloError(f"simulations must be between {MIN_SIMULATIONS} and {MAX_SIMULATIONS}")
    base: dict[str, Any] = {
        "version": MONTE_CARLO_VERSION,
        "kind": "joint_btc_eth",
        "method": JOINT_METHOD,
        "symbols": list(JOINT_SYMBOLS),
        "experiment_ids": {s: str((experiments.get(s) or {}).get("id")) for s in JOINT_SYMBOLS},
        "seed": seed,
        "simulations": simulations,
        "block_days": JOINT_BLOCK_DAYS,
        "assumptions": {
            "accounts": "each symbol keeps its own walk-forward windows and capital; PnL is added in USD",
            "dependence": "both symbols take the same resampled calendar block",
            "block_membership": "trade exit time",
            "mark_to_market_shock": "simultaneous price drop of both concurrently held positions",
            "ai_platform_cost_in_trading_pnl": False,
        },
        "authority": dict(AUTHORITY),
    }
    missing = [s for s in JOINT_SYMBOLS if s not in samples or s not in experiments]
    reasons: list[str] = [f"missing_symbol:{s}" for s in missing]
    if not missing:
        for symbol in JOINT_SYMBOLS:
            reasons += [f"{symbol}:{r}" for r in _usable_sample_reasons(samples[symbol], min_trades=1)]
        if not reasons and _window_key(samples[JOINT_SYMBOLS[0]]) != _window_key(samples[JOINT_SYMBOLS[1]]):
            reasons.append("windows_not_synchronized")
    base["input_fingerprint"] = fingerprint({
        "version": MONTE_CARLO_VERSION,
        "kind": "joint_btc_eth",
        "experiments": base["experiment_ids"],
        "trades": {s: trade_digest(samples[s]) for s in JOINT_SYMBOLS if s in samples},
        "prices": {
            s: [len(rows), str(rows[0].get("open_time")) if rows else None, str(rows[-1].get("open_time")) if rows else None]
            for s, rows in (price_series or {}).items()
        },
        "seed": seed,
        "simulations": simulations,
        "min_trades": min_trades,
    })
    if reasons:
        return {**base, "status": "INSUFFICIENT_DATA", "reasons": reasons}

    left, right = samples[JOINT_SYMBOLS[0]], samples[JOINT_SYMBOLS[1]]
    trades = {JOINT_SYMBOLS[0]: left.trades, JOINT_SYMBOLS[1]: right.trades}
    total_trades = sum(len(v) for v in trades.values())
    windows = [w for w in left.windows if w.test_start and w.test_end]
    blocks = _calendar_blocks(windows, JOINT_BLOCK_DAYS)
    block_pnl = np.zeros((len(blocks), 2))
    starts = [b[0] for b in blocks]
    for column, symbol in enumerate(JOINT_SYMBOLS):
        for trade in trades[symbol]:
            # A verified trade exits inside its window, so the block that
            # starts last at or before the exit holds it.
            index = bisect.bisect_right(starts, trade.exit_time) - 1
            block_pnl[max(index, 0), column] += trade.net_pnl_usd
    with_trades = int((block_pnl != 0).any(axis=1).sum())
    capital = sum(w.capital_usd or 0.0 for w in windows) / max(len(windows), 1) * 2

    exposure = concurrent_exposure(_exposure_intervals(left), _exposure_intervals(right))
    correlated = None
    shocks = None
    if exposure["peak"] is None:
        correlated = {"status": "NO_CONCURRENT_EXPOSURE"}
    elif not price_series or any(not price_series.get(s) for s in JOINT_SYMBOLS):
        correlated = {"status": "INSUFFICIENT_DATA", "reason": "no synchronized price series"}
    else:
        peak_total, left_notional, right_notional = exposure["peak"]
        correlated = build_correlated_exposure_context(
            exposures_by_symbol={
                JOINT_SYMBOLS[0]: Decimal(str(left_notional)),
                JOINT_SYMBOLS[1]: Decimal(str(right_notional)),
            },
            price_series_by_symbol={
                s: _series_within(price_series[s], exposure["intervals"]) for s in JOINT_SYMBOLS
            },
        )
        shocks = {
            str(shock): {
                "loss_usd": round(peak_total * shock / 100.0, 8),
                "loss_pct_of_combined_window_capital": round(peak_total * shock / capital, 6) if capital else None,
            }
            for shock in JOINT_SHOCKS_PCT
        }

    common = {
        **base,
        "sample_size": {s: len(v) for s, v in trades.items()},
        "window_count": len(windows),
        "calendar_blocks": len(blocks),
        "calendar_blocks_with_trades": with_trades,
        "combined_window_capital_usd": round(capital, 8),
        "concurrent_exposure": {
            "overlapping_trade_pairs": exposure["overlapping_trade_pairs"],
            "concurrent_exposure_minutes": exposure["concurrent_exposure_minutes"],
            "peak_exposure_usd": (
                {JOINT_SYMBOLS[0]: round(exposure["peak"][1], 8), JOINT_SYMBOLS[1]: round(exposure["peak"][2], 8)}
                if exposure["peak"] else None
            ),
        },
        "correlated_exposure": correlated,
        "mark_to_market_shocks": shocks,
    }
    if total_trades < min_trades or with_trades < MIN_JOINT_BLOCKS_WITH_TRADES:
        return {**common, "status": "INSUFFICIENT_DATA", "reasons": [
            "too_few_trades" if total_trades < min_trades else "too_few_calendar_blocks_with_trades"
        ]}

    rng = np.random.Generator(np.random.PCG64(seed))
    count = len(blocks)
    length = block_length(count)
    draws = -(-count // length)
    index = ((rng.integers(0, count, size=(simulations, draws))[:, :, None] + np.arange(length)) % count)
    index = index.reshape(simulations, draws * length)[:, :count]
    paths = block_pnl[index]  # (simulations, blocks, 2)
    combined = paths.sum(axis=2)
    cumulative = np.cumsum(combined, axis=1)
    peak = np.maximum.accumulate(np.maximum(cumulative, 0.0), axis=1)
    drawdown = (peak - cumulative).max(axis=1)
    totals = combined.sum(axis=1)
    per_symbol = paths.sum(axis=1)
    observed_combined = block_pnl.sum(axis=1)
    observed_cum = np.cumsum(observed_combined)
    left_blocks, right_blocks = block_pnl[:, 0], block_pnl[:, 1]
    active = (left_blocks != 0) & (right_blocks != 0)
    block_correlation = None
    if active.sum() >= 3 and left_blocks[active].std() > 0 and right_blocks[active].std() > 0:
        block_correlation = round(float(np.corrcoef(left_blocks[active], right_blocks[active])[0, 1]), 6)
    return {
        **common,
        "status": "READY",
        "reasons": [],
        "block_length_blocks": length,
        "observed": {
            "combined_net_pnl_usd": round(float(observed_combined.sum()), 8),
            "combined_realized_drawdown_usd": round(
                float((np.maximum.accumulate(np.maximum(observed_cum, 0.0)) - observed_cum).max()), 8
            ),
            "blocks_both_negative": int(((left_blocks < 0) & (right_blocks < 0)).sum()),
            "block_pnl_correlation_when_both_traded": block_correlation,
        },
        "probability_negative_combined_net_pnl": round(float((totals < 0).mean()), 6),
        "probability_both_symbols_negative": round(float(((per_symbol[:, 0] < 0) & (per_symbol[:, 1] < 0)).mean()), 6),
        "distributions": {
            "combined_net_pnl_usd": _distribution(totals),
            "combined_realized_drawdown_usd": _distribution(drawdown),
            "combined_realized_drawdown_pct_of_capital": _distribution(drawdown / capital * 100.0) if capital else None,
        },
    }


__all__ = [
    "AUTHORITY",
    "DEFAULT_SEED",
    "DEFAULT_SIMULATIONS",
    "JOINT_SYMBOLS",
    "MAX_SIMULATIONS",
    "MIN_TRADES",
    "MONTE_CARLO_VERSION",
    "SCENARIOS",
    "MonteCarloError",
    "block_length",
    "build_joint_stress",
    "build_stress_report",
    "concurrent_exposure",
]
