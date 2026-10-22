"""The closed trades of one stored walk-forward experiment, checked.

Volatility Intelligence and Monte Carlo Stress Testing both read the trades
the validation already stored in ``research_experiment_windows.result``
(``strategy.trade_audit``). This module turns those rows into one verified
sample and refuses what it cannot verify:

- every window keeps its own starting capital (``strategy.initial_capital_usd``,
  ``RESEARCH_WINDOW_CAPITAL_USD`` in candidate validation) and its own test
  period; the equity before a trade is that capital plus the realized net PnL
  of the window's earlier trades;
- net PnL is the backtest's own figure after fees and slippage (cash after
  the exit minus cash before the entry). AI platform cost is never part of
  it (``equity_metric_version`` ``trading-excluding-ai-v2``);
- a window whose trade count, trade times or PnL do not reconcile with its
  stored totals is an issue, never repaired or guessed.

Research only: nothing here changes a stored result, a strategy, PAPER, Risk
Guard or LIVE.
"""

from __future__ import annotations

import math
from dataclasses import dataclass, field
from datetime import datetime, timezone
from typing import Any

TRADE_SAMPLE_VERSION = "research-trade-sample-v1"

# Ending equity is rounded to 8 decimals per trade; allow that, never more
# than one cent per 100 USD of window capital.
RECONCILIATION_TOLERANCE_FRACTION = 1e-4

# Issues that make the sample unusable for any risk figure.
FATAL_ISSUES = frozenset({
    "no_windows",
    "missing_window_capital",
    "missing_trade_audit",
    "trade_count_mismatch",
    "invalid_trade_fields",
    "trade_outside_window",
    "overlapping_trades",
    "non_positive_equity",
    "pnl_reconciliation_mismatch",
})


def _float(value: Any) -> float | None:
    if value is None or isinstance(value, bool):
        return None
    try:
        number = float(value)
    except (TypeError, ValueError):
        return None
    return number if math.isfinite(number) else None


def parse_time(value: Any) -> datetime | None:
    if isinstance(value, datetime):
        parsed = value
    else:
        try:
            parsed = datetime.fromisoformat(str(value).replace("Z", "+00:00"))
        except (TypeError, ValueError):
            return None
    if parsed.tzinfo is None:
        return parsed.replace(tzinfo=timezone.utc)
    return parsed.astimezone(timezone.utc)


@dataclass(frozen=True)
class SampleTrade:
    window_index: int
    sequence: int
    entry_time: datetime
    exit_time: datetime
    net_pnl_usd: float
    gross_pnl_usd: float
    fees_usd: float
    slippage_usd: float
    equity_before_usd: float
    entry_notional_usd: float
    exit_notional_usd: float
    mae_pct: float | None
    exit_reason: str
    entry_market_regime: dict[str, Any] | None

    @property
    def costs_usd(self) -> float:
        return self.fees_usd + self.slippage_usd

    @property
    def return_fraction(self) -> float:
        """Net PnL as a fraction of the window equity before the entry."""
        return self.net_pnl_usd / self.equity_before_usd


@dataclass
class WindowSample:
    index: int
    test_start: datetime | None
    test_end: datetime | None
    capital_usd: float | None
    stored_return_pct: float | None
    stored_max_drawdown_pct: float | None
    trades: list[SampleTrade] = field(default_factory=list)


@dataclass
class TradeSample:
    windows: list[WindowSample]
    issues: list[dict[str, Any]]

    @property
    def trades(self) -> list[SampleTrade]:
        return [trade for window in self.windows for trade in window.trades]

    @property
    def fatal(self) -> list[dict[str, Any]]:
        return [issue for issue in self.issues if issue["code"] in FATAL_ISSUES]

    @property
    def usable(self) -> bool:
        return bool(self.windows) and not self.fatal


def _window_rows(rows: list[dict[str, Any]]) -> list[dict[str, Any]]:
    def index(row: dict[str, Any]) -> int:
        raw = row.get("window_index")
        if raw is None:
            raw = ((row.get("result") or {}).get("window") or {}).get("index")
        try:
            return int(raw)
        except (TypeError, ValueError):
            return 0

    return sorted(rows, key=index)


def extract_trade_sample(rows: list[dict[str, Any]]) -> TradeSample:
    """The verified closed trades of an experiment's stored window rows.

    ``rows`` are ``research_experiment_windows`` rows (``window_index``,
    ``test_start``, ``test_end`` and the ``result`` JSON) or the window
    results themselves (``{"window": ..., "strategy": ...}``).
    """
    issues: list[dict[str, Any]] = []
    windows: list[WindowSample] = []
    if not rows:
        return TradeSample(windows=[], issues=[{"code": "no_windows"}])

    for row in _window_rows(rows):
        result = row.get("result") if isinstance(row.get("result"), dict) else row
        window_meta = result.get("window") or {}
        strategy = result.get("strategy") or {}
        index = int(row.get("window_index") or window_meta.get("index") or 0)
        window = WindowSample(
            index=index,
            test_start=parse_time(row.get("test_start") or window_meta.get("test_start")),
            test_end=parse_time(row.get("test_end") or window_meta.get("test_end")),
            capital_usd=_float(strategy.get("initial_capital_usd")),
            stored_return_pct=_float(strategy.get("return_pct")),
            stored_max_drawdown_pct=_float(strategy.get("max_drawdown_pct")),
        )
        windows.append(window)
        if window.capital_usd is None or window.capital_usd <= 0:
            issues.append({"code": "missing_window_capital", "window_index": index})
            continue
        audit = strategy.get("trade_audit")
        trade_count = int(_float(strategy.get("trade_count")) or 0)
        if not isinstance(audit, list):
            if trade_count:
                issues.append({"code": "missing_trade_audit", "window_index": index})
            continue
        if len(audit) != trade_count:
            issues.append({
                "code": "trade_count_mismatch", "window_index": index,
                "trade_count": trade_count, "audit_rows": len(audit),
            })
            continue

        equity = window.capital_usd
        previous_exit: datetime | None = None
        parsed: list[SampleTrade] = []
        broken = False
        for sequence, raw in enumerate(audit):
            if not isinstance(raw, dict):
                issues.append({"code": "invalid_trade_fields", "window_index": index, "trade": sequence})
                broken = True
                break
            entry_time = parse_time(raw.get("entry_time"))
            exit_time = parse_time(raw.get("exit_time"))
            net = _float(raw.get("net_pnl_usd"))
            gross = _float(raw.get("gross_pnl_usd"))
            fees = _float(raw.get("exchange_fee_usd"))
            slippage = _float(raw.get("slippage_cost_usd"))
            quantity = _float(raw.get("quantity"))
            entry_fill = _float(raw.get("entry_fill_price_usd"))
            exit_fill = _float(raw.get("exit_fill_price_usd"))
            if (
                entry_time is None or exit_time is None or exit_time < entry_time
                or None in (net, gross, fees, slippage, quantity, entry_fill, exit_fill)
                or quantity <= 0 or entry_fill <= 0 or exit_fill <= 0
                or fees < 0 or slippage < 0
            ):
                issues.append({"code": "invalid_trade_fields", "window_index": index, "trade": sequence})
                broken = True
                break
            if (
                (window.test_start is not None and entry_time < window.test_start)
                or (window.test_end is not None and exit_time > window.test_end)
            ):
                issues.append({"code": "trade_outside_window", "window_index": index, "trade": sequence})
                broken = True
                break
            if previous_exit is not None and entry_time < previous_exit:
                issues.append({"code": "overlapping_trades", "window_index": index, "trade": sequence})
                broken = True
                break
            if equity <= 0:
                issues.append({"code": "non_positive_equity", "window_index": index, "trade": sequence})
                broken = True
                break
            path = raw.get("path_metrics") if isinstance(raw.get("path_metrics"), dict) else {}
            mae = _float(path.get("mae_pct"))
            regime = raw.get("entry_market_regime")
            parsed.append(
                SampleTrade(
                    window_index=index,
                    sequence=sequence,
                    entry_time=entry_time,
                    exit_time=exit_time,
                    net_pnl_usd=net,
                    gross_pnl_usd=gross,
                    fees_usd=fees,
                    slippage_usd=slippage,
                    equity_before_usd=equity,
                    entry_notional_usd=quantity * entry_fill,
                    exit_notional_usd=quantity * exit_fill,
                    mae_pct=mae if mae is not None and mae >= 0 else None,
                    exit_reason=str(raw.get("exit_reason") or "unknown"),
                    entry_market_regime=regime if isinstance(regime, dict) else None,
                )
            )
            equity += net
            previous_exit = exit_time
        if broken:
            continue
        if window.stored_return_pct is not None:
            expected = window.capital_usd * window.stored_return_pct / 100.0
            realized = sum(trade.net_pnl_usd for trade in parsed)
            tolerance = max(window.capital_usd * RECONCILIATION_TOLERANCE_FRACTION, 1e-6)
            if abs(realized - expected) > tolerance:
                issues.append({
                    "code": "pnl_reconciliation_mismatch", "window_index": index,
                    "trade_net_pnl_usd": round(realized, 8),
                    "stored_return_usd": round(expected, 8),
                })
                continue
        window.trades = parsed

    if any(trade.mae_pct is None for window in windows for trade in window.trades):
        issues.append({"code": "mae_missing"})
    return TradeSample(windows=windows, issues=issues)


__all__ = [
    "FATAL_ISSUES",
    "SampleTrade",
    "TRADE_SAMPLE_VERSION",
    "TradeSample",
    "WindowSample",
    "extract_trade_sample",
    "parse_time",
]
