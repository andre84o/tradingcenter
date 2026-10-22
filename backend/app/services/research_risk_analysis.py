"""Research risk analyses of a finished strategy test: CVaR / Expected
Shortfall, liquidity stress and decision-time regime performance.

All three are computed deterministically from results that already exist:
the full walk-forward window results the validation checkpointed
(``research_validation_checkpoints``: every trade with its fills, fees,
slippage and the point-in-time market regime of its entry decision) and the
historical candles of the tested period. Nothing here runs a backtest, calls
an AI, changes a strategy or touches PAPER, Risk Guard, Champion or LIVE
state. The Test-Robot's ``diagnose`` step calls ``analyze_block`` once per
block (``scripts/run_breakout_trend_candidates._trade_diagnosis_for``); the
batch summary combines the development blocks with ``combine_blocks``. The
holdout block is never combined.

**CVaR / Expected Shortfall.** The observation is the daily mark-to-market
return of the strategy's equity after fees and slippage: each walk-forward
window starts with its fresh capital, every UTC day ends with the open
position marked at the last closed candle, a closed trade counts with its
recorded net P&L. That is time-based portfolio risk; trade results are a
different distribution and are not mixed in. Historical VaR and CVaR at 95 %
(``historical_var_cvar``) need enough observations, enough tail
observations, enough days with exposure and enough effective observations
after the lag-1 autocorrelation of the daily returns (multi-day holds make
consecutive days dependent); otherwise the result is
``insufficient_evidence`` with the reasons and no risk figure. A moving-block
bootstrap (fixed seed, deterministic) gives a 90 % interval for CVaR. A
favourable CVaR never classifies a strategy as safe.

**Liquidity stress.** Every trade is re-priced with the costs the test
actually used (the trade's own fills, fees and slippage) and the stress
assumptions of a scenario: wider spread, higher slippage, higher fees and a
thinner market (the backtest's own candle-volume participation model,
``historical_liquidity.limit_fill_to_candle_liquidity``, on a reduced
volume) that partially fills or skips an entry and leaves an exit remainder
to a penalty price. The trade's quantity is kept (first-order stress: later
position sizes are not re-derived), so the baseline is reproduced exactly
and only the stress delta is simulated. Historical inputs (candle volumes,
recorded fills and costs) and simulated assumptions are reported apart.

**Regime performance.** Each trade belongs to the market regime of its
entry decision (``entry_market_regime.primary_regime``, computed by
``market_regime.classify_point_in_time_regime`` from snapshots of candles
closed at the decision time: no lookahead). A regime label without the
``point_in_time_only`` marker is excluded from the evidence. Per regime:
net result after costs, drawdown, trades, the mean trade return with its
t-statistic and the stability across windows and across the earlier and
later blocks. Too few trades or windows is ``insufficient_evidence`` and
can never become a positive recommendation.
"""

from __future__ import annotations

import json
import math
from bisect import bisect_right
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from decimal import Decimal
from functools import lru_cache
from hashlib import sha256
from typing import Any, Iterable, Sequence

RISK_ANALYSIS_VERSION = "research-risk-analysis-v2"

CONFIDENCE = 0.95
PPM = 1_000_000
DAY = timedelta(days=1)

# CVaR evidence floors (daily observations).
MIN_OBSERVATIONS = 250
MIN_TAIL_OBSERVATIONS = 10
MIN_ACTIVE_DAYS = 60
MIN_EFFECTIVE_OBSERVATIONS = 200
BOOTSTRAP_RESAMPLES = 500
BOOTSTRAP_SEED = 20261022
HISTOGRAM_BINS = 12

# Regime evidence floors.
REGIME_MIN_TRADES = 20
REGIME_MIN_WINDOWS = 2
REGIME_MIN_HALF_TRADES = 5
REGIME_T_THRESHOLD = 1.645  # one-sided 95 %
REGIME_MIN_POSITIVE_WINDOW_SHARE = 0.5
# Labels that carry no point-in-time regime: never evidence.
UNKNOWN_REGIME = "unknown"
UNVERIFIED_REGIME = "unverified"
NON_EVIDENCE_REGIMES = frozenset({UNKNOWN_REGIME, UNVERIFIED_REGIME})

# Data gaps: open-position day marks without the candle that closes at the
# day end (stale: the last close is older, or no close at all) may make up
# at most this share of the days with a position. Beyond it the CVaR is
# insufficient evidence; a gap is never filled with an invented price.
MAX_MARK_GAP_SHARE = 0.01

# Liquidity stress: minimum trades for a stress result to describe the
# strategy (same floor as the challenger gate's default).
STRESS_MIN_TRADES = 10

OK = "ok"
INSUFFICIENT_EVIDENCE = "insufficient_evidence"
UNAVAILABLE = "unavailable"

POSITIVE_EVIDENCE = "positive_evidence"
NEGATIVE_EVIDENCE = "negative_evidence"
NO_CLEAR_EDGE = "no_clear_edge"

DEVELOPMENT_KIND = "development"
VALIDATION_KIND = "validation"
HOLDOUT_KIND = "holdout"


class ResearchRiskAnalysisError(ValueError):
    pass


# --- helpers -----------------------------------------------------------------


def _f(value: Any) -> float | None:
    if value is None or isinstance(value, bool) or value == "":
        return None
    try:
        number = float(value)
    except (TypeError, ValueError):
        return None
    return number if math.isfinite(number) else None


def _r(value: float | None, places: int = 6) -> float | None:
    return None if value is None else round(value, places)


def _time(value: Any) -> datetime:
    parsed = datetime.fromisoformat(str(value).replace("Z", "+00:00"))
    return parsed.replace(tzinfo=timezone.utc) if parsed.tzinfo is None else parsed.astimezone(timezone.utc)


# --- stress scenarios ----------------------------------------------------------


@dataclass(frozen=True)
class StressScenario:
    """One liquidity stress scenario. Every field is a simulated assumption
    applied on top of the test's own (historical-model) costs."""

    name: str
    extra_spread_bps: float = 0.0  # full spread added; half per side
    slippage_multiplier: float = 1.0
    fee_multiplier: float = 1.0
    volume_factor: float = 1.0  # share of the historical candle volume available
    min_fill_fraction: float = 0.0  # an entry filled below this is not taken
    unfilled_exit_penalty_bps: float = 0.0  # price penalty on an exit remainder

    def as_dict(self) -> dict[str, Any]:
        return {
            "extra_spread_bps": self.extra_spread_bps,
            "slippage_multiplier": self.slippage_multiplier,
            "fee_multiplier": self.fee_multiplier,
            "volume_factor": self.volume_factor,
            "min_fill_fraction": self.min_fill_fraction,
            "unfilled_exit_penalty_bps": self.unfilled_exit_penalty_bps,
        }


DEFAULT_STRESS_SCENARIOS: tuple[StressScenario, ...] = (
    StressScenario("wider_spread", extra_spread_bps=10.0),
    StressScenario("higher_slippage", slippage_multiplier=3.0),
    StressScenario("higher_fees", fee_multiplier=2.0),
    StressScenario("thin_order_book", volume_factor=0.25, unfilled_exit_penalty_bps=25.0),
    StressScenario(
        "partial_fills", volume_factor=0.05, min_fill_fraction=0.25, unfilled_exit_penalty_bps=50.0,
    ),
    StressScenario(
        "combined_severe", extra_spread_bps=20.0, slippage_multiplier=2.0, fee_multiplier=1.5,
        volume_factor=0.25, unfilled_exit_penalty_bps=50.0,
    ),
)

_SCENARIO_BOUNDS: dict[str, tuple[float, float]] = {
    "extra_spread_bps": (0.0, 500.0),
    "slippage_multiplier": (1.0, 20.0),
    "fee_multiplier": (1.0, 10.0),
    "volume_factor": (0.001, 1.0),
    "min_fill_fraction": (0.0, 1.0),
    "unfilled_exit_penalty_bps": (0.0, 1000.0),
}


def parse_stress_scenarios(raw: str | None) -> tuple[StressScenario, ...]:
    """``RESEARCH_LIQUIDITY_STRESS_SCENARIOS``: empty for the defaults, else
    a JSON list of ``{"name": ..., <field>: <number>}``. Unknown fields,
    duplicate names and values outside the bounds are refused: a wrong
    configuration never silently falls back to other assumptions."""
    if raw is None or not str(raw).strip():
        return DEFAULT_STRESS_SCENARIOS
    try:
        items = json.loads(raw)
    except ValueError as exc:
        raise ResearchRiskAnalysisError(f"stress scenarios are not JSON: {exc}") from exc
    if not isinstance(items, list) or not items:
        raise ResearchRiskAnalysisError("stress scenarios must be a non-empty JSON list")
    out: list[StressScenario] = []
    names: set[str] = set()
    for item in items:
        if not isinstance(item, dict):
            raise ResearchRiskAnalysisError("every stress scenario must be an object")
        name = str(item.get("name") or "").strip()
        if not name or not name.replace("_", "").isalnum() or name in names or name == "baseline":
            raise ResearchRiskAnalysisError(f"invalid or duplicate scenario name {name!r}")
        names.add(name)
        values: dict[str, float] = {}
        for key, value in item.items():
            if key == "name":
                continue
            if key not in _SCENARIO_BOUNDS:
                raise ResearchRiskAnalysisError(f"{name}: unknown field {key!r}")
            number = _f(value)
            low, high = _SCENARIO_BOUNDS[key]
            if number is None or not low <= number <= high:
                raise ResearchRiskAnalysisError(f"{name}: {key} must be between {low} and {high}")
            values[key] = number
        out.append(StressScenario(name=name, **values))
    return tuple(out)


# --- trades and candles ----------------------------------------------------------


@dataclass(frozen=True)
class _Trade:
    entry_time: datetime
    exit_time: datetime
    quantity: float
    entry_market: float
    entry_fill: float
    exit_market: float
    exit_fill: float
    fee_usd: float
    slippage_usd: float
    net_pnl_usd: float
    gross_pnl_usd: float
    regime: str
    protective_exit: bool
    partial_exits: bool

    @property
    def entry_notional(self) -> float:
        return self.quantity * self.entry_fill

    @property
    def entry_fee_usd(self) -> float:
        total = self.quantity * (self.entry_fill + self.exit_fill)
        return self.fee_usd * (self.quantity * self.entry_fill / total) if total > 0 else 0.0

    @property
    def return_pct(self) -> float:
        notional = self.entry_notional
        return self.net_pnl_usd / notional * 100 if notional > 0 else 0.0


def _regime_of(trade: dict[str, Any]) -> str:
    regime = trade.get("entry_market_regime")
    if not isinstance(regime, dict) or not regime.get("primary_regime"):
        return UNKNOWN_REGIME
    # Only the decision-time classifier is evidence; anything else (a
    # retrospective window label, a hand-made value) is not.
    if regime.get("point_in_time_only") is not True:
        return UNVERIFIED_REGIME
    return str(regime["primary_regime"])


def _parse_trade(trade: dict[str, Any]) -> _Trade | None:
    try:
        entry_time = _time(trade["entry_time"])
        exit_time = _time(trade["exit_time"])
    except (KeyError, TypeError, ValueError):
        return None
    values = {
        key: _f(trade.get(field))
        for key, field in (
            ("quantity", "quantity"),
            ("entry_market", "entry_market_price_usd"),
            ("entry_fill", "entry_fill_price_usd"),
            ("exit_market", "exit_market_price_usd"),
            ("exit_fill", "exit_fill_price_usd"),
            ("net", "net_pnl_usd"),
        )
    }
    if any(v is None for v in values.values()) or values["quantity"] <= 0 or values["entry_fill"] <= 0:
        return None
    return _Trade(
        entry_time=entry_time,
        exit_time=max(exit_time, entry_time),
        quantity=values["quantity"],
        entry_market=values["entry_market"],
        entry_fill=values["entry_fill"],
        exit_market=values["exit_market"],
        exit_fill=values["exit_fill"],
        fee_usd=_f(trade.get("exchange_fee_usd")) or 0.0,
        slippage_usd=_f(trade.get("slippage_cost_usd")) or 0.0,
        net_pnl_usd=values["net"],
        gross_pnl_usd=_f(trade.get("gross_pnl_usd")) or 0.0,
        regime=_regime_of(trade),
        protective_exit=bool(trade.get("exit_intrabar")),
        partial_exits=any(
            isinstance(e, dict) and "partial" in str(e.get("event") or "")
            for e in trade.get("research_exit_events") or []
        ),
    )


class _Candles:
    """Closed candles of one interval: close price at a time, and the
    volume of the candle a fill happened on."""

    def __init__(self, candles: Iterable[dict[str, Any]], interval_minutes: int) -> None:
        step = timedelta(minutes=max(1, int(interval_minutes)))
        rows = []
        for row in candles:
            try:
                close_time = _time(row["open_time"]) + step
            except (KeyError, TypeError, ValueError):
                continue
            close = _f(row.get("close"))
            if close is None or close <= 0:
                continue
            volume = _f(row.get("volume_base", row.get("volume")))
            rows.append((close_time, close, volume))
        rows.sort(key=lambda item: item[0])
        unique: dict[datetime, tuple[datetime, float, float | None]] = {r[0]: r for r in rows}
        self.rows = [unique[k] for k in sorted(unique)]
        self.times = [r[0] for r in self.rows]
        self.step = step

    def close_at(self, moment: datetime) -> float | None:
        index = bisect_right(self.times, moment) - 1
        return self.rows[index][1] if index >= 0 else None

    def mark_at(self, moment: datetime) -> tuple[float | None, bool]:
        """The last close at ``moment`` and whether it is stale: no candle
        closed in the last interval before ``moment`` (a data gap)."""
        index = bisect_right(self.times, moment) - 1
        if index < 0:
            return None, True
        return self.rows[index][1], moment - self.times[index] >= self.step

    def missing_closes(self, start: datetime, end: datetime) -> list[datetime]:
        """Expected candle closes in ``(start, end]`` on the UTC interval grid
        that have no candle."""
        step_s = int(self.step.total_seconds())
        epoch = datetime(1970, 1, 1, tzinfo=timezone.utc)
        first = int((start - epoch).total_seconds()) // step_s + 1
        last = int((end - epoch).total_seconds()) // step_s
        present = set(self.times)
        return [
            moment for moment in (epoch + timedelta(seconds=k * step_s) for k in range(first, last + 1))
            if moment not in present
        ]

    def volume_at(self, moment: datetime) -> float | None:
        """Volume of the candle that closes at ``moment``: the backtest fills
        on that candle. Without it (a data gap, or a time off the candle
        grid) there is no volume; another candle's is never borrowed."""
        index = bisect_right(self.times, moment) - 1
        if index >= 0 and self.times[index] == moment:
            return self.rows[index][2]
        return None


# --- daily mark-to-market equity --------------------------------------------------


@dataclass(frozen=True)
class _Variant:
    """A trade as one scenario prices it."""

    trade: _Trade
    fraction: float  # filled share of the baseline quantity (0: not taken)
    entry_fill: float
    entry_fee_usd: float
    net_pnl_usd: float


def _day_ends(start: datetime, end: datetime) -> list[datetime]:
    out = []
    moment = start + DAY
    while moment < end:
        out.append(moment)
        moment += DAY
    if end > start:
        out.append(end)
    return out


def _daily_equity(
    *,
    start: datetime,
    end: datetime,
    capital: float,
    variants: Sequence[_Variant],
    candles: _Candles,
) -> tuple[list[float], int, int, int]:
    """Equity at each UTC day end of a window (index 0: the start), the
    days with exposure, the open-position day marks without any close
    (marked at the entry fill) and those with a stale close (a data gap)."""
    equity = [capital]
    active = unmarked = stale = 0
    previous = start
    taken = [v for v in variants if v.fraction > 0]
    for day_end in _day_ends(start, end):
        value = capital
        exposed = False
        for v in taken:
            t = v.trade
            if t.exit_time <= day_end:
                value += v.net_pnl_usd
                if t.exit_time > previous:
                    exposed = True
            elif t.entry_time <= day_end:
                exposed = True
                close, gap = candles.mark_at(day_end)
                if close is None:
                    unmarked += 1
                    close = v.entry_fill
                elif gap:
                    stale += 1
                value += v.fraction * t.quantity * (close - v.entry_fill) - v.entry_fee_usd
        if exposed:
            active += 1
        equity.append(value)
        previous = day_end
    return equity, active, unmarked, stale


def _returns_ppm(equity: list[float]) -> list[int]:
    out = []
    for before, after in zip(equity, equity[1:]):
        if before <= 0:
            break
        out.append(int(round((after / before - 1) * PPM)))
    return out


def _max_drawdown_pct(equity: Iterable[float]) -> float:
    peak = None
    worst = 0.0
    for value in equity:
        peak = value if peak is None or value > peak else peak
        if peak and peak > 0:
            worst = max(worst, (peak - value) / peak * 100)
    return worst


# --- VaR / CVaR ---------------------------------------------------------------------


def _lag1_autocorrelation(values: list[float]) -> float | None:
    if len(values) < 3:
        return None
    mean = sum(values) / len(values)
    denominator = sum((v - mean) ** 2 for v in values)
    if denominator <= 0:
        return None
    numerator = sum((a - mean) * (b - mean) for a, b in zip(values, values[1:]))
    return numerator / denominator


def _tail_size(n: int, confidence: float) -> int:
    # Rounded first: 400 * (1 - 0.95) is 20.000000000000018 in floats.
    return max(1, math.ceil(round(n * (1 - confidence), 9)))


def _tail(values: Sequence[float], confidence: float) -> tuple[list[float], int]:
    k = _tail_size(len(values), confidence)
    return sorted(values)[:k], k


def _histogram(values: list[float]) -> list[dict[str, Any]]:
    if not values:
        return []
    low, high = min(values), max(values)
    if high <= low:
        return [{"from_pct": _r(low * 100, 4), "to_pct": _r(high * 100, 4), "count": len(values)}]
    width = (high - low) / HISTOGRAM_BINS
    counts = [0] * HISTOGRAM_BINS
    for v in values:
        counts[min(HISTOGRAM_BINS - 1, int((v - low) / width))] += 1
    return [
        {"from_pct": _r((low + i * width) * 100, 4), "to_pct": _r((low + (i + 1) * width) * 100, 4), "count": c}
        for i, c in enumerate(counts)
    ]


@lru_cache(maxsize=256)
def _bootstrap_cvar(key: str, values: tuple[float, ...], block_length: int, confidence: float) -> tuple[float, float] | None:
    """90 % moving-block bootstrap interval of CVaR (fixed seed). ``key`` is
    the values' digest so repeated summaries of the same batch are cached."""
    import numpy as np

    n = len(values)
    if n < 30 or block_length < 1:
        return None
    data = np.asarray(values, dtype=float)
    rng = np.random.default_rng(BOOTSTRAP_SEED)
    blocks = math.ceil(n / block_length)
    starts = rng.integers(0, n - block_length + 1, size=(BOOTSTRAP_RESAMPLES, blocks))
    index = (starts[:, :, None] + np.arange(block_length)[None, None, :]).reshape(BOOTSTRAP_RESAMPLES, -1)[:, :n]
    samples = np.sort(data[index], axis=1)
    k = _tail_size(n, confidence)
    cvars = -samples[:, :k].mean(axis=1)
    low, high = np.quantile(cvars, [0.05, 0.95])
    return float(low), float(high)


def historical_var_cvar(
    returns_ppm: Sequence[int],
    *,
    confidence: float = CONFIDENCE,
    holding_days: float | None = None,
    complete: bool = True,
    distribution: bool = True,
    mark_gaps: int = 0,
    exposed_days: int | None = None,
) -> dict[str, Any]:
    """Historical VaR and CVaR (Expected Shortfall) of daily returns, as
    positive loss percentages. ``insufficient_evidence`` (risk figures set
    to None) when the sample cannot support a 95 % tail estimate."""
    values = [int(v) / PPM for v in returns_ppm]
    n = len(values)
    tail, k = _tail(values, confidence) if values else ([], 0)
    active = sum(1 for v in values if v != 0)
    rho = _lag1_autocorrelation(values)
    effective = n * (1 - rho) / (1 + rho) if rho is not None and rho > 0 else float(n)
    reasons: list[str] = []
    if not complete:
        reasons.append("blocks_missing")
    if n < MIN_OBSERVATIONS:
        reasons.append(f"observations_below_{MIN_OBSERVATIONS}")
    if k < MIN_TAIL_OBSERVATIONS:
        reasons.append(f"tail_observations_below_{MIN_TAIL_OBSERVATIONS}")
    if active < MIN_ACTIVE_DAYS:
        reasons.append(f"active_days_below_{MIN_ACTIVE_DAYS}")
    if effective < MIN_EFFECTIVE_OBSERVATIONS:
        reasons.append(f"effective_observations_below_{MIN_EFFECTIVE_OBSERVATIONS}")
    if tail and sum(1 for v in tail if v < 0) < min(k, MIN_TAIL_OBSERVATIONS):
        # A tail of flat days says nothing about losses.
        reasons.append("tail_mostly_flat_days")
    exposed = active if exposed_days is None else exposed_days
    if mark_gaps > MAX_MARK_GAP_SHARE * max(exposed, 0):
        # Too many position days were marked without their own candle.
        reasons.append("mark_to_market_data_gaps")
    status = INSUFFICIENT_EVIDENCE if reasons else OK
    block_length = max(math.ceil(n ** (1 / 3)) if n else 1, math.ceil(holding_days or 1))
    block_length = max(1, min(block_length, max(1, n // 4)))
    interval = None
    if status == OK:
        digest = sha256(",".join(str(v) for v in returns_ppm).encode()).hexdigest()
        interval = _bootstrap_cvar(digest, tuple(values), block_length, confidence)
    var = -tail[-1] if tail else None
    cvar = -sum(tail) / len(tail) if tail else None
    return {
        "status": status,
        "reasons": reasons,
        "method": "historical_simulation",
        "observation": "daily_mark_to_market_return_after_costs",
        "confidence": confidence,
        "observations": n,
        "tail_observations": k,
        "active_days": active,
        "lag1_autocorrelation": _r(rho, 4),
        "effective_observations": _r(effective, 1),
        "var_95_pct": _r(var * 100, 4) if status == OK and var is not None else None,
        "cvar_95_pct": _r(cvar * 100, 4) if status == OK and cvar is not None else None,
        "cvar_95_ci_90_pct": [_r(interval[0] * 100, 4), _r(interval[1] * 100, 4)] if interval else None,
        "bootstrap": (
            {"method": "moving_block", "block_length_days": block_length,
             "resamples": BOOTSTRAP_RESAMPLES, "seed": BOOTSTRAP_SEED}
            if interval else None
        ),
        "mark_gaps": int(mark_gaps),
        "worst_day_pct": _r(min(values) * 100, 4) if values else None,
        "mean_daily_return_pct": _r(sum(values) / n * 100, 5) if n else None,
        "distribution": _histogram(values) if distribution else None,
        # A favourable tail figure is never a safety rating.
        "is_safety_rating": False,
    }


# --- per block ------------------------------------------------------------------------


def _fill_fraction(value: float) -> float:
    # A full fill can come back as 0.9999999999999999 after the Decimal
    # round trip; that is not a partial fill.
    return 1.0 if value >= 1.0 - 1e-9 else max(0.0, value)


def _price_variant(
    trade: _Trade,
    scenario: StressScenario | None,
    *,
    candles: _Candles | None,
    participation: float,
) -> tuple[_Variant, dict[str, Any]]:
    """One trade under a scenario (None: the baseline as recorded)."""
    if scenario is None:
        return _Variant(trade, 1.0, trade.entry_fill, trade.entry_fee_usd, trade.net_pnl_usd), {
            "fill": "full", "capacity_known": True,
            "fees": trade.fee_usd, "slippage_spread": trade.slippage_usd,
        }
    q = trade.quantity
    # The test's own costs: slippage per side from the recorded fills, the
    # fee rate from the recorded fees on the recorded notional.
    slip_entry = max(0.0, trade.entry_fill / trade.entry_market - 1) if trade.entry_market > 0 else 0.0
    slip_exit = max(0.0, 1 - trade.exit_fill / trade.exit_market) if trade.exit_market > 0 else 0.0
    notional = q * (trade.entry_fill + trade.exit_fill)
    fee_rate = trade.fee_usd / notional if notional > 0 else 0.0
    half_spread = scenario.extra_spread_bps / 2 / 10_000

    fraction = 1.0
    capacity_known = True
    exit_fraction = 1.0
    if scenario.volume_factor < 1.0:
        if candles is None:
            capacity_known = False
        else:
            from app.domain.models import TradeAction
            from app.services.historical_liquidity import limit_fill_to_candle_liquidity

            volume = candles.volume_at(trade.entry_time)
            if volume is None:
                capacity_known = False
            else:
                fill = limit_fill_to_candle_liquidity(
                    action=TradeAction.BUY,
                    quantity_price_usd=Decimal(str(trade.entry_fill)),
                    requested_notional_usd=Decimal(str(q * trade.entry_fill)),
                    position_quantity=Decimal("0"),
                    candle_volume_base=Decimal(str(volume * scenario.volume_factor)),
                    max_volume_participation_pct=Decimal(str(participation)),
                )
                fraction = _fill_fraction(float(fill.filled_quantity) / q)
                if not trade.protective_exit:
                    exit_volume = candles.volume_at(trade.exit_time)
                    if exit_volume is not None and fraction > 0:
                        exit_capacity = exit_volume * scenario.volume_factor * participation
                        exit_fraction = _fill_fraction(exit_capacity / (q * fraction))
    if fraction <= 0 or fraction < scenario.min_fill_fraction:
        return _Variant(trade, 0.0, trade.entry_fill, 0.0, 0.0), {
            "fill": "skipped", "capacity_known": capacity_known, "fees": 0.0, "slippage_spread": 0.0,
        }
    qs = q * fraction
    entry_rate = slip_entry * scenario.slippage_multiplier + half_spread
    exit_rate = (
        slip_exit * scenario.slippage_multiplier + half_spread
        + (1 - exit_fraction) * scenario.unfilled_exit_penalty_bps / 10_000
    )
    entry_fill = trade.entry_market * (1 + entry_rate)
    exit_fill = trade.exit_market * (1 - exit_rate)
    fees = fee_rate * scenario.fee_multiplier * qs * (entry_fill + exit_fill)
    stressed = qs * (exit_fill - entry_fill) - fees
    # The same formula on the recorded fills; the stress is the difference,
    # so the recorded net result stays the exact baseline.
    formula = q * (trade.exit_fill - trade.entry_fill) - trade.fee_usd
    net = trade.net_pnl_usd * fraction + (stressed - formula * fraction)
    entry_notional = qs * entry_fill
    entry_fee = fees * entry_notional / (qs * (entry_fill + exit_fill)) if entry_fill + exit_fill > 0 else 0.0
    slippage_spread = qs * (trade.entry_market * entry_rate + trade.exit_market * exit_rate)
    return _Variant(trade, fraction, entry_fill, entry_fee, net), {
        "fill": "full" if fraction >= 1.0 else "partial",
        "capacity_known": capacity_known,
        "fees": fees,
        "slippage_spread": slippage_spread,
    }


def _empty_regime() -> dict[str, Any]:
    return {
        "trades": 0, "wins": 0, "losses": 0, "net_pnl_usd": 0.0, "gross_pnl_usd": 0.0,
        "costs_usd": 0.0, "sum_return_pct": 0.0, "sum_sq_return_pct": 0.0,
        "windows_with_trades": 0, "positive_windows": 0, "max_drawdown_pct": 0.0,
    }


def _regime_window(trades: list[_Trade], capital: float) -> dict[str, Any]:
    row = _empty_regime()
    equity = [capital]
    for t in sorted(trades, key=lambda x: (x.exit_time, x.entry_time)):
        row["trades"] += 1
        row["wins" if t.net_pnl_usd > 0 else "losses"] += 1
        row["net_pnl_usd"] += t.net_pnl_usd
        row["gross_pnl_usd"] += t.gross_pnl_usd
        row["costs_usd"] += t.fee_usd + t.slippage_usd
        row["sum_return_pct"] += t.return_pct
        row["sum_sq_return_pct"] += t.return_pct ** 2
        equity.append(equity[-1] + t.net_pnl_usd)
    if trades:
        row["windows_with_trades"] = 1
        row["positive_windows"] = int(row["net_pnl_usd"] > 0)
        row["max_drawdown_pct"] = _max_drawdown_pct(equity)
    return row


def _add_regime(target: dict[str, Any], row: dict[str, Any]) -> None:
    for key in ("trades", "wins", "losses", "windows_with_trades", "positive_windows"):
        target[key] += int(row.get(key) or 0)
    for key in ("net_pnl_usd", "gross_pnl_usd", "costs_usd", "sum_return_pct", "sum_sq_return_pct"):
        target[key] += float(row.get(key) or 0.0)
    target["max_drawdown_pct"] = max(float(target["max_drawdown_pct"]), float(row.get("max_drawdown_pct") or 0.0))


def _round_regime(row: dict[str, Any]) -> dict[str, Any]:
    return {k: (_r(v, 8) if isinstance(v, float) else v) for k, v in row.items()}


def analyze_block(
    results: Sequence[dict[str, Any]],
    *,
    candles: Iterable[dict[str, Any]] | None,
    interval_minutes: int,
    scenarios: Sequence[StressScenario] | None = None,
) -> dict[str, Any]:
    """The three analyses of one test (one symbol): daily returns and their
    VaR/CVaR, the stress scenarios and the per-regime aggregates, in a
    shape ``combine_blocks`` can add up across blocks."""
    scenarios = tuple(DEFAULT_STRESS_SCENARIOS if scenarios is None else scenarios)
    candle_index = _Candles(candles, interval_minutes) if candles is not None else None
    marks = candle_index or _Candles([], interval_minutes)
    ordered = sorted(
        (r for r in results if isinstance(r, dict) and isinstance(r.get("window"), dict)),
        key=lambda r: str(r["window"].get("test_start") or ""),
    )
    daily: list[int] = []
    window_days: list[int] = []
    active_days = unmarked_days = stale_marks = partial_exit_trades = trade_total = 0
    missing_candles: list[dict[str, Any]] = []
    fill_candles_missing = 0
    holding_days: list[float] = []
    participation_seen: set[str] = set()
    stress_rows: dict[str, dict[str, Any]] = {
        name: {
            "trades": {"requested": 0, "full": 0, "partial": 0, "skipped": 0, "capacity_unknown": 0},
            "net_pnl_usd": 0.0, "fees_usd": 0.0, "slippage_spread_usd": 0.0,
            "window_returns_pct": [], "max_drawdown_pct": 0.0,
        }
        for name in ["baseline", *(s.name for s in scenarios)]
    }
    regimes: dict[str, dict[str, Any]] = {}
    for result in ordered:
        window = result["window"]
        strategy = result.get("strategy") or {}
        try:
            start, end = _time(window["test_start"]), _time(window["test_end"])
        except (KeyError, TypeError, ValueError):
            continue
        capital = _f(strategy.get("initial_capital_usd")) or 100.0
        participation = _f((strategy.get("liquidity_model") or {}).get("max_volume_participation_pct")) or 0.10
        participation_seen.add(str(participation))
        trades = [t for t in (_parse_trade(x) for x in strategy.get("trade_audit") or [] if isinstance(x, dict)) if t]
        trade_total += len(trades)
        partial_exit_trades += sum(1 for t in trades if t.partial_exits)
        holding_days += [(t.exit_time - t.entry_time).total_seconds() / 86400 for t in trades]
        if candle_index is not None:
            gaps = candle_index.missing_closes(start, end)
            if gaps:
                missing_candles.append({
                    "window_start": start.isoformat(), "missing": len(gaps),
                    "first": [g.isoformat() for g in gaps[:5]],
                })
            fill_candles_missing += sum(
                1 for t in trades
                for moment in ((t.entry_time,) if t.protective_exit else (t.entry_time, t.exit_time))
                if candle_index.volume_at(moment) is None
            )
        for name, scenario in [("baseline", None), *((s.name, s) for s in scenarios)]:
            row = stress_rows[name]
            variants = []
            for t in trades:
                variant, detail = _price_variant(t, scenario, candles=candle_index, participation=participation)
                variants.append(variant)
                row["trades"]["requested"] += 1
                row["trades"][detail["fill"]] += 1
                row["trades"]["capacity_unknown"] += int(not detail["capacity_known"])
                row["fees_usd"] += detail["fees"]
                row["slippage_spread_usd"] += detail["slippage_spread"]
                row["net_pnl_usd"] += variant.net_pnl_usd
            equity, active, unmarked, stale = _daily_equity(
                start=start, end=end, capital=capital, variants=variants, candles=marks,
            )
            row["window_returns_pct"].append(_r(sum(v.net_pnl_usd for v in variants) / capital * 100, 6))
            row["max_drawdown_pct"] = max(row["max_drawdown_pct"], _max_drawdown_pct(equity))
            if scenario is None:
                returns = _returns_ppm(equity)
                daily += returns
                window_days.append(len(returns))
                active_days += active
                unmarked_days += unmarked
                stale_marks += stale
        by_regime: dict[str, list[_Trade]] = {}
        for t in trades:
            by_regime.setdefault(t.regime, []).append(t)
        for name, group in by_regime.items():
            _add_regime(regimes.setdefault(name, _empty_regime()), _regime_window(group, capital))
    mean_hold = sum(holding_days) / len(holding_days) if holding_days else None
    # The block's own figures (a batch recomputes them over all its blocks).
    risk = historical_var_cvar(
        daily, holding_days=mean_hold, distribution=False,
        mark_gaps=unmarked_days + stale_marks, exposed_days=active_days,
    )
    return {
        "version": RISK_ANALYSIS_VERSION,
        "inputs": {
            "windows": len(ordered),
            "trades": trade_total,
            "candle_interval_minutes": int(interval_minutes),
            "candles": len(candle_index.rows) if candle_index else 0,
            "mean_holding_days": _r(mean_hold, 4),
            "regime_source": "entry_market_regime.primary_regime (decision time, closed candles only)",
        },
        "daily": {
            "unit": "ppm",
            "returns": daily,
            "window_days": window_days,
            "active_days": active_days,
            "unmarked_open_days": unmarked_days,
            "stale_mark_days": stale_marks,
            "partial_exit_trades": partial_exit_trades,
        },
        # Gaps in the candles the analysis needs, reported, never filled.
        "data_quality": {
            "candles_available": candle_index is not None,
            "missing_candles": sum(w["missing"] for w in missing_candles),
            "missing_candles_by_window": missing_candles,
            "unmarked_open_days": unmarked_days,
            "stale_mark_days": stale_marks,
            "fill_candles_missing": fill_candles_missing,
        },
        "risk": risk,
        "liquidity_stress": {
            "model": "first_order_trade_reprice_v1",
            "historical_inputs": {
                "source": "recorded fills, fees and slippage of the test; historical candle volumes",
                "volume_participation_pct": sorted(participation_seen),
                "historical_order_book_available": False,
            },
            "scenarios": {
                name: {
                    **({"assumptions": next(s.as_dict() for s in scenarios if s.name == name)}
                       if name != "baseline" else {}),
                    **row,
                    "net_pnl_usd": _r(row["net_pnl_usd"], 8),
                    "fees_usd": _r(row["fees_usd"], 8),
                    "slippage_spread_usd": _r(row["slippage_spread_usd"], 8),
                    "max_drawdown_pct": _r(row["max_drawdown_pct"], 6),
                }
                for name, row in stress_rows.items()
            },
        },
        "regimes": {name: _round_regime(row) for name, row in sorted(regimes.items())},
    }


# --- across blocks ---------------------------------------------------------------------


def _regime_evidence(name: str, row: dict[str, Any], halves: dict[str, dict[str, Any]]) -> dict[str, Any]:
    n = int(row["trades"])
    mean = row["sum_return_pct"] / n if n else None
    variance = (
        (row["sum_sq_return_pct"] - n * mean * mean) / (n - 1) if n > 1 and mean is not None else None
    )
    sd = math.sqrt(variance) if variance is not None and variance > 0 else None
    t_stat = mean / (sd / math.sqrt(n)) if sd and mean is not None else None
    windows = int(row["windows_with_trades"])
    share = row["positive_windows"] / windows if windows else None
    half_net = {
        kind: (float(h.get("net_pnl_usd") or 0.0) if int(h.get("trades") or 0) >= REGIME_MIN_HALF_TRADES else None)
        for kind, h in halves.items()
    }
    consistent = None
    if len(half_net) == 2 and all(v is not None for v in half_net.values()):
        signs = {v > 0 for v in half_net.values()}
        consistent = len(signs) == 1
    reasons: list[str] = []
    if name in NON_EVIDENCE_REGIMES:
        evidence = INSUFFICIENT_EVIDENCE
        reasons.append("no_point_in_time_regime_label")
    elif n < REGIME_MIN_TRADES or windows < REGIME_MIN_WINDOWS:
        evidence = INSUFFICIENT_EVIDENCE
        if n < REGIME_MIN_TRADES:
            reasons.append(f"trades_below_{REGIME_MIN_TRADES}")
        if windows < REGIME_MIN_WINDOWS:
            reasons.append(f"windows_below_{REGIME_MIN_WINDOWS}")
    elif (
        t_stat is not None and t_stat >= REGIME_T_THRESHOLD and row["net_pnl_usd"] > 0
        and share is not None and share >= REGIME_MIN_POSITIVE_WINDOW_SHARE and consistent is True
    ):
        evidence = POSITIVE_EVIDENCE
        reasons += ["mean_trade_return_significantly_positive", "net_positive_after_costs",
                    "positive_in_most_windows", "consistent_earlier_and_later_blocks"]
    elif t_stat is not None and t_stat <= -REGIME_T_THRESHOLD and row["net_pnl_usd"] < 0:
        evidence = NEGATIVE_EVIDENCE
        reasons += ["mean_trade_return_significantly_negative", "net_negative_after_costs"]
        if consistent is True:
            reasons.append("consistent_earlier_and_later_blocks")
    else:
        evidence = NO_CLEAR_EDGE
        if t_stat is None or abs(t_stat) < REGIME_T_THRESHOLD:
            reasons.append("mean_trade_return_not_significant")
        if share is not None and share < REGIME_MIN_POSITIVE_WINDOW_SHARE and row["net_pnl_usd"] > 0:
            reasons.append("positive_in_few_windows")
        if consistent is False:
            reasons.append("earlier_and_later_blocks_disagree")
        if consistent is None:
            reasons.append("earlier_or_later_blocks_too_few_trades")
    gross = row["gross_pnl_usd"]
    return {
        "evidence": evidence,
        "reasons": reasons,
        "trades": n,
        "wins": int(row["wins"]),
        "losses": int(row["losses"]),
        "net_pnl_usd": _r(row["net_pnl_usd"], 6),
        "costs_usd": _r(row["costs_usd"], 6),
        "costs_share_of_gross": _r(row["costs_usd"] / gross, 4) if gross > 0 else None,
        "mean_trade_return_pct": _r(mean, 4),
        "trade_return_sd_pct": _r(sd, 4),
        "t_stat": _r(t_stat, 3),
        "win_rate_pct": _r(row["wins"] / n * 100, 2) if n else None,
        "windows_with_trades": windows,
        "positive_window_share": _r(share, 4),
        "max_drawdown_pct": _r(row["max_drawdown_pct"], 4),
        "earlier_blocks_net_pnl_usd": _r(half_net.get(DEVELOPMENT_KIND), 6),
        "later_blocks_net_pnl_usd": _r(half_net.get(VALIDATION_KIND), 6),
        "consistent_across_blocks": consistent,
    }


def _stress_summary(rows: dict[str, dict[str, Any]], trades: int) -> dict[str, Any]:
    base = rows.get("baseline") or {}
    base_net = float(base.get("net_pnl_usd") or 0.0)
    base_cost = float(base.get("fees_usd") or 0.0) + float(base.get("slippage_spread_usd") or 0.0)
    out = {}
    for name, row in rows.items():
        returns = [float(v) for v in row.get("window_returns_pct") or [] if v is not None]
        net = float(row.get("net_pnl_usd") or 0.0)
        cost = float(row.get("fees_usd") or 0.0) + float(row.get("slippage_spread_usd") or 0.0)
        counts = row.get("trades") or {}
        requested = int(counts.get("requested") or 0)
        out[name] = {
            **({"assumptions": row["assumptions"]} if row.get("assumptions") else {}),
            "trades": counts,
            "executable_share": _r((requested - int(counts.get("skipped") or 0)) / requested, 4) if requested else None,
            "net_pnl_usd": _r(net, 6),
            "net_pnl_delta_usd": _r(net - base_net, 6),
            "net_pnl_change_pct_of_baseline": _r((net - base_net) / abs(base_net) * 100, 2) if base_net else None,
            "execution_cost_usd": _r(cost, 6),
            "execution_cost_delta_usd": _r(cost - base_cost, 6),
            "mean_window_return_pct": _r(sum(returns) / len(returns), 6) if returns else None,
            "max_drawdown_pct": _r(float(row.get("max_drawdown_pct") or 0.0), 4),
            "max_drawdown_delta_pct": _r(
                float(row.get("max_drawdown_pct") or 0.0) - float(base.get("max_drawdown_pct") or 0.0), 4
            ),
            "edge_survives": (net > 0) if base_net > 0 else None,
        }
        # A fill on a candle without volume cannot be stressed: the scenario
        # is insufficient instead of assuming the order filled.
        unknown = int(counts.get("capacity_unknown") or 0)
        out[name]["status"] = INSUFFICIENT_EVIDENCE if unknown else OK
        out[name]["reasons"] = [f"fill_volume_missing_for_{unknown}_trades"] if unknown else []
        if unknown:
            out[name]["edge_survives"] = None
    status = OK if trades >= STRESS_MIN_TRADES else INSUFFICIENT_EVIDENCE
    worst = min(
        (n for n in out if n != "baseline" and out[n]["status"] == OK),
        key=lambda n: out[n]["net_pnl_usd"] if out[n]["net_pnl_usd"] is not None else 0.0,
        default=None,
    )
    survives = [out[n]["edge_survives"] for n in out if n != "baseline" and out[n]["edge_survives"] is not None]
    return {
        "status": status,
        "reasons": [] if status == OK else [f"trades_below_{STRESS_MIN_TRADES}"],
        "model": "first_order_trade_reprice_v1",
        "baseline_source": "historical_backtest",
        "scenario_source": "simulated_assumptions",
        "worst_scenario": worst,
        "edge_survives_all": (all(survives) if survives else None),
        "scenarios": out,
    }


def is_block_analysis(value: Any) -> bool:
    """A stored ``analyze_block`` result (a recorded failure is not one)."""
    return (
        isinstance(value, dict)
        and str(value.get("version") or "").startswith("research-risk-analysis-")
        and isinstance(value.get("daily"), dict)
    )


def combine_blocks(blocks: Sequence[tuple[int, str, dict[str, Any] | None]]) -> dict[str, Any]:
    """The analyses of several blocks of one batch as one: CVaR over every
    daily return (block order), the stress scenarios and the regimes added
    up. ``blocks`` is ``(block number, block kind, block analysis)``; a
    holdout block is refused, so it can never reach an AI, a learning or a
    ranking through this function."""
    if any(kind == HOLDOUT_KIND for _, kind, _ in blocks):
        raise ResearchRiskAnalysisError("the holdout block is never combined")
    ordered = sorted(blocks, key=lambda b: b[0])
    missing = [number for number, _, analysis in ordered if not is_block_analysis(analysis)]
    present = [(n, k, a) for n, k, a in ordered if is_block_analysis(a)]
    if not present:
        return {
            "version": RISK_ANALYSIS_VERSION,
            "status": UNAVAILABLE,
            "reasons": ["no_block_analysis"],
            "blocks": [n for n, _, _ in ordered],
            "missing_blocks": missing,
        }
    daily: list[int] = []
    trades = 0
    holds: list[tuple[float, int]] = []
    stress: dict[str, dict[str, Any]] = {}
    regimes: dict[str, dict[str, Any]] = {}
    halves: dict[str, dict[str, dict[str, Any]]] = {}
    quality = {"missing_candles": 0, "unmarked_open_days": 0, "stale_mark_days": 0,
               "fill_candles_missing": 0, "unknown_blocks": []}
    exposed_days = mark_gaps = 0
    for number, kind, analysis in present:
        daily_row = analysis.get("daily") or {}
        daily += [int(v) for v in daily_row.get("returns") or []]
        exposed_days += int(daily_row.get("active_days") or 0)
        mark_gaps += int(daily_row.get("unmarked_open_days") or 0) + int(daily_row.get("stale_mark_days") or 0)
        block_quality = analysis.get("data_quality")
        if isinstance(block_quality, dict):
            for key in ("missing_candles", "unmarked_open_days", "stale_mark_days", "fill_candles_missing"):
                quality[key] += int(block_quality.get(key) or 0)
        else:
            # Computed before v2: the gaps were not recorded.
            quality["unknown_blocks"].append(number)
        inputs = analysis.get("inputs") or {}
        trades += int(inputs.get("trades") or 0)
        if inputs.get("mean_holding_days") is not None:
            holds.append((float(inputs["mean_holding_days"]), int(inputs.get("trades") or 0)))
        for name, row in ((analysis.get("liquidity_stress") or {}).get("scenarios") or {}).items():
            target = stress.setdefault(name, {
                "trades": {"requested": 0, "full": 0, "partial": 0, "skipped": 0, "capacity_unknown": 0},
                "net_pnl_usd": 0.0, "fees_usd": 0.0, "slippage_spread_usd": 0.0,
                "window_returns_pct": [], "max_drawdown_pct": 0.0,
            })
            if row.get("assumptions"):
                target["assumptions"] = row["assumptions"]
            for key in target["trades"]:
                target["trades"][key] += int((row.get("trades") or {}).get(key) or 0)
            for key in ("net_pnl_usd", "fees_usd", "slippage_spread_usd"):
                target[key] += float(row.get(key) or 0.0)
            target["window_returns_pct"] += list(row.get("window_returns_pct") or [])
            target["max_drawdown_pct"] = max(target["max_drawdown_pct"], float(row.get("max_drawdown_pct") or 0.0))
        for name, row in (analysis.get("regimes") or {}).items():
            _add_regime(regimes.setdefault(name, _empty_regime()), row)
            half = halves.setdefault(name, {})
            _add_regime(half.setdefault(kind, _empty_regime()), row)
    weight = sum(n for _, n in holds)
    mean_hold = sum(h * n for h, n in holds) / weight if weight else None
    risk = historical_var_cvar(
        daily, holding_days=mean_hold, complete=not missing,
        mark_gaps=mark_gaps, exposed_days=exposed_days,
    )
    regime_rows = {}
    for name, row in sorted(regimes.items()):
        split = {k: halves[name].get(k, _empty_regime()) for k in (DEVELOPMENT_KIND, VALIDATION_KIND)}
        regime_rows[name] = _regime_evidence(name, row, split)
    ranked = [
        n for n, r in sorted(regime_rows.items(), key=lambda kv: -(kv[1]["t_stat"] or 0))
        if r["evidence"] == POSITIVE_EVIDENCE
    ]
    worst = [
        n for n, r in sorted(regime_rows.items(), key=lambda kv: (kv[1]["t_stat"] or 0))
        if r["evidence"] == NEGATIVE_EVIDENCE
    ]
    stress_summary = _stress_summary(stress, trades)
    if missing:
        stress_summary["status"] = INSUFFICIENT_EVIDENCE
        stress_summary["reasons"] = ["blocks_missing", *stress_summary["reasons"]]
    return {
        "version": RISK_ANALYSIS_VERSION,
        "status": OK if not missing else INSUFFICIENT_EVIDENCE,
        "reasons": [f"block_{n}_analysis_missing" for n in missing],
        "blocks": [n for n, _, _ in ordered],
        "missing_blocks": missing,
        "trades": trades,
        "data_quality": quality,
        "risk": risk,
        "liquidity_stress": stress_summary,
        "regimes": {
            "source": "decision_time_point_in_time_regime",
            "best": ranked,
            "worst": worst,
            "insufficient": [n for n, r in regime_rows.items() if r["evidence"] == INSUFFICIENT_EVIDENCE],
            "by_regime": regime_rows,
        },
        # Blocks 1-4 were seen by the strategy chain (discovery, AI
        # proposals): historical evidence, never independent validation.
        "independent_validation": False,
        "holdout_included": False,
    }


def compare_analyses(child: dict[str, Any] | None, parent: dict[str, Any] | None) -> dict[str, Any] | None:
    """A generation's analyses against its parent's (same blocks)."""
    if not isinstance(child, dict) or not isinstance(parent, dict):
        return None
    if child.get("blocks") != parent.get("blocks"):
        return {"comparable": False, "reasons": ["different_blocks"]}
    a, b = child.get("risk") or {}, parent.get("risk") or {}
    cvar = None
    if a.get("status") == OK and b.get("status") == OK:
        cvar = {"child": a.get("cvar_95_pct"), "parent": b.get("cvar_95_pct"),
                "delta": _r((a["cvar_95_pct"] or 0) - (b["cvar_95_pct"] or 0), 4)}
    sa = ((child.get("liquidity_stress") or {}).get("scenarios") or {})
    sb = ((parent.get("liquidity_stress") or {}).get("scenarios") or {})
    stress = {
        name: {"child": sa[name].get("net_pnl_usd"), "parent": sb[name].get("net_pnl_usd"),
               "delta": _r((sa[name].get("net_pnl_usd") or 0) - (sb[name].get("net_pnl_usd") or 0), 6)}
        for name in sorted(set(sa) & set(sb))
    }
    ra = ((child.get("regimes") or {}).get("by_regime") or {})
    rb = ((parent.get("regimes") or {}).get("by_regime") or {})
    regimes = {
        name: {"child": ra[name].get("evidence"), "parent": rb[name].get("evidence"),
               "net_pnl_delta_usd": _r((ra[name].get("net_pnl_usd") or 0) - (rb[name].get("net_pnl_usd") or 0), 6)}
        for name in sorted(set(ra) & set(rb))
    }
    return {
        "comparable": True,
        "cvar_95_pct": cvar,
        "cvar_reason": None if cvar else "insufficient_evidence_in_child_or_parent",
        "stress_net_pnl_usd": stress,
        "regimes": regimes,
        "needs_verification": True,
    }


def ai_summary(combined: dict[str, Any] | None) -> dict[str, Any]:
    """The compact form the batch AI analysis reads: statuses, figures and
    evidence classes, no raw observations."""
    if not isinstance(combined, dict) or combined.get("status") == UNAVAILABLE:
        return {"status": UNAVAILABLE, "reasons": list((combined or {}).get("reasons") or ["not_computed"])}
    risk = combined.get("risk") or {}
    stress = combined.get("liquidity_stress") or {}
    regimes = combined.get("regimes") or {}
    return {
        "status": combined.get("status"),
        "risk": {k: risk.get(k) for k in (
            "status", "reasons", "observations", "active_days", "effective_observations",
            "var_95_pct", "cvar_95_pct", "cvar_95_ci_90_pct", "worst_day_pct", "mark_gaps",
        )},
        "data_quality": combined.get("data_quality"),
        "liquidity_stress": {
            "status": stress.get("status"),
            "worst_scenario": stress.get("worst_scenario"),
            "edge_survives_all": stress.get("edge_survives_all"),
            "scenarios": {
                name: {k: row.get(k) for k in (
                    "status", "net_pnl_usd", "net_pnl_change_pct_of_baseline", "executable_share",
                    "max_drawdown_pct", "edge_survives",
                )}
                for name, row in (stress.get("scenarios") or {}).items()
            },
        },
        "regimes": {
            name: {k: row.get(k) for k in (
                "evidence", "trades", "net_pnl_usd", "mean_trade_return_pct", "t_stat",
                "positive_window_share", "max_drawdown_pct", "consistent_across_blocks",
            )}
            for name, row in (regimes.get("by_regime") or {}).items()
        },
        "regimes_best": regimes.get("best") or [],
        "regimes_worst": regimes.get("worst") or [],
        "independent_validation": False,
    }


def usable_analyses(summary: dict[str, Any] | None) -> set[str]:
    """The analyses with enough evidence to back an AI proposal or risk:
    ``risk`` and ``liquidity_stress`` with status ok, ``regime`` when at
    least one regime has positive or negative evidence."""
    summary = summary or {}
    out = set()
    if (summary.get("risk") or {}).get("status") == OK:
        out.add("risk")
    if (summary.get("liquidity_stress") or {}).get("status") == OK:
        out.add("liquidity_stress")
    if any(
        (row or {}).get("evidence") in (POSITIVE_EVIDENCE, NEGATIVE_EVIDENCE)
        for row in (summary.get("regimes") or {}).values()
    ):
        out.add("regime")
    return out


def analysis_basis(summary: dict[str, Any] | None) -> dict[str, str]:
    """Status of each analysis when the AI read it (stored with its answer)."""
    summary = summary or {}
    regimes = summary.get("regimes") or {}
    return {
        "risk": str((summary.get("risk") or {}).get("status") or UNAVAILABLE),
        "liquidity_stress": str((summary.get("liquidity_stress") or {}).get("status") or UNAVAILABLE),
        "regime": (
            OK if "regime" in usable_analyses(summary)
            else INSUFFICIENT_EVIDENCE if regimes else UNAVAILABLE
        ),
    }


__all__ = [
    "CONFIDENCE",
    "DEFAULT_STRESS_SCENARIOS",
    "INSUFFICIENT_EVIDENCE",
    "NEGATIVE_EVIDENCE",
    "NO_CLEAR_EDGE",
    "POSITIVE_EVIDENCE",
    "RISK_ANALYSIS_VERSION",
    "ResearchRiskAnalysisError",
    "StressScenario",
    "ai_summary",
    "analysis_basis",
    "analyze_block",
    "combine_blocks",
    "compare_analyses",
    "historical_var_cvar",
    "is_block_analysis",
    "parse_stress_scenarios",
    "usable_analyses",
]
