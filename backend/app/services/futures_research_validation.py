"""Futures LONG/SHORT candidate validation on OKX history (P8c2).

docs/multi-venue-inventory.md, "Futures-validering (P8c2)". Wires the P8c1
engine (``futures_backtest``) into the existing research validation pieces:

* signals come from the unchanged rule evaluation
  (``evaluate_registered_strategy`` over ``prepare_multitimeframe_backtest``
  snapshots, exit before entry) on OKX FUTURES trade candles; the side comes
  only from ``rule_spec.direction`` (``long`` or ``short``), never a mirror;
* stop-loss and take-profit come from the genome's ``research_entry_risk``
  plan, the maximum hold from ``research_max_hold_minutes`` (same style
  default as the SPOT replay); a ``research_exit_policy`` (trailing, ATR
  trail, partial exit) is refused until the engine supports it;
* windows come from ``build_walk_forward_windows`` with the research
  settings, the summary from ``summarize_walk_forward`` and the verdict from
  the unchanged ``challenger_eligibility``; benchmarks are buy-and-hold (or
  sell-and-hold for SHORT) and the SMA trend on the same side, through the
  same engine and costs;
* completed windows are checkpointed under a fingerprint whose
  ``history_source`` (P7) names OKX FUTURES, the side, the leverage, the
  period and the contract terms, so it never matches a Kraken checkpoint and
  changed terms never reuse a window.

Contract terms and tiers are read live from OKX by the caller and stored in
the result.

Kraken proxy (owner's decision 2026-10-25): Research Hub tests a SHORT
strategy on Kraken's long SPOT price history through the same engine, with
OKX FUTURES costs, mark = trade candles, a fixed proxy contract and funding
explicitly not modelled. Such a result is labelled ``KRAKEN_PROXY_MARKET``,
has its own checkpoint identity and is never OKX futures evidence; an OKX
validation on stored OKX history (above) confirms it before anything goes
further. The result is labelled ``okx:FUTURES`` and never mixed with
Kraken results; nothing here writes a candidate, Challenger or Champion
(P8a refuses a futures Champion anyway) and nothing touches PAPER, Risk
Guard, permissions or LIVE.

Funding gaps on OKX history (owner's decision 2026-10-28, option A): OKX
publishes funding only ~3 months back, while the perps' own trade and mark
candles start 2026-04-01. ``funding_gaps = "not_modelled"`` runs a window
that starts before the first stored funding rate without funding
(``funding_model = not_modelled`` on that window) instead of refusing it;
a window from the first stored rate on uses the published rates as always.
Such a result is exploratory: it names every window's funding model and
``funding_coverage``, is never stored (``futures_validation_record``
refuses it) and is never OKX futures evidence.
"""
from __future__ import annotations

import hashlib
import math
import json
from copy import deepcopy
from dataclasses import replace
from datetime import datetime, timedelta
from decimal import Decimal
from typing import Any, Mapping, Sequence
from uuid import UUID

from app.domain.models import TradeAction
from app.domain.trading import PositionSide
from app.services.backtest import prepare_multitimeframe_backtest
from app.services.backtest_analysis import build_research_entry_risk_plan
from app.services.feature_history import build_feature_history
from app.services.feature_history_contract import (
    history_requirement_manifest,
    history_requirement_manifest_fingerprint,
)
from app.services.futures_backtest import (
    ENGINE_VERSION,
    FUNDING_NOT_MODELLED,
    FUNDING_PUBLISHED,
    Bar,
    FuturesBacktestConfig,
    FuturesBacktestRefused,
    FuturesSignal,
    bars_from_rows,
    run_futures_backtest,
    side_check,
    window_metrics,
)
from app.services.market_data.okx_futures import FuturesInstrumentSpec, PositionTier
from app.services.research_feature_engine import history_requirements_for_genome
from app.services.research_feature_providers import (
    FeatureProviderInvalid,
    bear_rally_features,
    feature_provider_for_genome,
)
from app.services.research_test_profiles import RESEARCH_WINDOW_CAPITAL_USD
from app.services.research_validation import challenger_eligibility
from app.services.research_validation_checkpoint import (
    index_validation_checkpoints,
    validation_checkpoint_fingerprint,
)
from app.services.strategy_registry import (
    RESEARCH_ENTRY_RISK_STRUCTURE_V1,
    evaluate_registered_strategy,
    required_timeframes_for_genome,
    research_entry_risk_for_genome,
    research_evaluation_interval_for_genome,
    research_exit_policy_for_genome,
    research_history_candles_for_genome,
    research_max_hold_minutes_for_genome,
)
from app.services.walk_forward import (
    build_walk_forward_windows,
    classify_test_window_regime,
    summarize_walk_forward,
)

# v2 (2026-10-25): window rows carry per-trade PnL, fees and slippage, so
# the summary's profit factor, gross/net PnL and execution cost are filled;
# v1 checkpoints (empty there) are never reused.
FUTURES_VALIDATION_VERSION = "futures-validation-v2"
MARKET = "okx:FUTURES"
FUNDING_GAPS_REFUSE = "refuse"
FUNDING_GAPS_NOT_MODELLED = "not_modelled"
FUNDING_GAPS = (FUNDING_GAPS_REFUSE, FUNDING_GAPS_NOT_MODELLED)
KRAKEN_PROXY_MARKET = "kraken-price:okx-futures-costs"
KRAKEN_PROXY_VERSION = "kraken-proxy-v1"
# Funding is not modelled on Kraken history; the engine still needs a
# settlement grid, which every research timeframe divides.
KRAKEN_PROXY_FUNDING_INTERVAL_MINUTES = 480
BENCHMARK_SMA_LOOKBACK = 20
ZERO = Decimal("0")
HUNDRED = Decimal("100")


class FuturesValidationRefused(ValueError):
    def __init__(self, reason_code: str, detail: str = "") -> None:
        super().__init__(f"{reason_code}: {detail}" if detail else reason_code)
        self.reason_code = reason_code
        self.detail = detail


MIN_FUTURES_TEST_DAYS = 7
WALK_FORWARD_ANCHORS = ("train", "test_start")


def futures_walk_forward_settings(
    settings: Any, *, test_days: int | None = None, anchor: str | None = None
) -> Any:
    """Settings for one futures validation with shorter test windows.

    OKX futures history is short (funding is published ~3 months back), so
    the owner allowed (2026-10-25) shorter test windows and the
    ``test_start`` anchor for futures validation only. Only the test length
    and the anchor change: train, purge, embargo and the challenger gate
    (windows, trades, drawdown, returns) stay the research settings. The
    test length can only shorten, never lengthen; the values enter the
    checkpoint fingerprint through the settings.
    """
    updates: dict[str, Any] = {}
    if test_days is not None:
        if not MIN_FUTURES_TEST_DAYS <= int(test_days) <= int(
            settings.research_walk_forward_test_days
        ):
            raise FuturesValidationRefused(
                "test_days_out_of_range",
                f"{MIN_FUTURES_TEST_DAYS}..{settings.research_walk_forward_test_days}",
            )
        updates["research_walk_forward_test_days"] = int(test_days)
    if anchor is not None:
        if anchor not in WALK_FORWARD_ANCHORS:
            raise FuturesValidationRefused("anchor_invalid", anchor)
        updates["research_walk_forward_anchor"] = anchor
    return settings.model_copy(update=updates) if updates else settings


def walk_forward_settings_report(settings: Any) -> dict[str, Any]:
    return {
        "train_days": settings.research_walk_forward_train_days,
        "test_days": settings.research_walk_forward_test_days,
        "purge_minutes": settings.research_walk_forward_purge_minutes,
        "embargo_days": settings.research_walk_forward_embargo_days,
        "anchor": settings.research_walk_forward_anchor,
    }


def futures_windows(settings: Any, *, start: datetime, end: datetime) -> list:
    return build_walk_forward_windows(
        evaluation_start=start,
        evaluation_end=end,
        train_days=settings.research_walk_forward_train_days,
        test_days=settings.research_walk_forward_test_days,
        purge_minutes=settings.research_walk_forward_purge_minutes,
        embargo_minutes=settings.research_walk_forward_embargo_days * 24 * 60,
        anchor=settings.research_walk_forward_anchor,
    )


FUTURES_RISK_V1 = "futures-risk-v1"
_FUTURES_RISK_KEYS = {
    "policy_version", "stop", "take_profit_rr", "partial_exit", "lock_r", "trail",
    "risk_per_trade_pct", "exit_confirm_bars", "exit_signal_action",
}


def _bounded_decimal(value: Any, name: str, low: Decimal, high: Decimal,
                     *, low_open: bool = False) -> Decimal:
    try:
        number = Decimal(str(value))
    except (ArithmeticError, ValueError) as exc:
        raise FuturesValidationRefused("futures_risk_invalid", name) from exc
    if not number.is_finite() or number > high or number < low or (
        low_open and number == low
    ):
        raise FuturesValidationRefused("futures_risk_invalid", f"{name}={value}")
    return number


def futures_risk_for_genome(genome: Mapping[str, Any]) -> dict[str, Any] | None:
    """The futures-only risk and exit plan (``futures_risk``, policy
    ``futures-risk-v1``), validated; None when the genome has none.

    ``stop``: ``{"type": "atr", "atr_multiple"}`` or ``{"type": "swing",
    "lookback_bars", "buffer_atr", "min_atr", "max_atr"}`` (beyond the
    highest high for SHORT, the lowest low for LONG, of the last
    ``lookback_bars`` closed base candles, plus the buffer; a stop closer
    than ``min_atr`` ATR(14) refuses the entry, and one farther than
    ``max_atr`` refuses it too unless ``over_max = "cap"``, which places the
    stop at ``max_atr`` instead, the owner's choice of 2026-10-25 for
    Bearish Trend Short; likewise ``under_min = "floor"`` places a stop
    closer than ``min_atr`` at ``min_atr`` instead of refusing the entry,
    the owner's choice of 2026-10-26 for Bearish Pullback Short). Optional:
    ``take_profit_rr``, ``partial_exit`` {``at_r``, ``fraction``},
    ``lock_r`` (stop to entry + lock_r R after the partial), ``trail``
    {``atr_multiple``, ``activation_r``} (from the best mark since entry,
    distance fixed with the entry's ATR), ``risk_per_trade_pct``,
    ``exit_confirm_bars`` (the exit rules must hold on that many evaluated
    candles in a row) and ``exit_signal_action`` (``close`` or ``partial``)."""
    raw = genome.get("futures_risk")
    if raw is None:
        return None
    if not isinstance(raw, Mapping) or raw.get("policy_version") != FUTURES_RISK_V1:
        raise FuturesValidationRefused("futures_risk_invalid", "policy_version")
    unknown = set(raw) - _FUTURES_RISK_KEYS
    if unknown:
        raise FuturesValidationRefused("futures_risk_invalid", ",".join(sorted(unknown)))
    stop_raw = raw.get("stop")
    if not isinstance(stop_raw, Mapping):
        raise FuturesValidationRefused("futures_risk_invalid", "stop")
    if stop_raw.get("type") == "atr":
        stop = {"type": "atr", "atr_multiple": _bounded_decimal(
            stop_raw.get("atr_multiple"), "stop.atr_multiple", Decimal("0.2"), Decimal("10"))}
    elif stop_raw.get("type") == "swing":
        lookback = stop_raw.get("lookback_bars")
        if isinstance(lookback, bool) or not isinstance(lookback, int) or not 2 <= lookback <= 200:
            raise FuturesValidationRefused("futures_risk_invalid", "stop.lookback_bars")
        low = _bounded_decimal(stop_raw.get("min_atr"), "stop.min_atr", ZERO, Decimal("10"),
                               low_open=True)
        high = _bounded_decimal(stop_raw.get("max_atr"), "stop.max_atr", ZERO, Decimal("10"),
                                low_open=True)
        if low >= high:
            raise FuturesValidationRefused("futures_risk_invalid", "stop.min_atr >= max_atr")
        over_max = stop_raw.get("over_max", "reject")
        if over_max not in ("reject", "cap"):
            raise FuturesValidationRefused("futures_risk_invalid", "stop.over_max")
        under_min = stop_raw.get("under_min", "reject")
        if under_min not in ("reject", "floor"):
            raise FuturesValidationRefused("futures_risk_invalid", "stop.under_min")
        stop = {"type": "swing", "lookback_bars": lookback,
                "buffer_atr": _bounded_decimal(stop_raw.get("buffer_atr", 0),
                                               "stop.buffer_atr", ZERO, Decimal("5")),
                "min_atr": low, "max_atr": high, "over_max": over_max}
        if under_min == "floor":
            # Only when set, so every earlier genome validates to the same plan.
            stop["under_min"] = under_min
    else:
        raise FuturesValidationRefused("futures_risk_invalid", "stop.type")
    result: dict[str, Any] = {"policy_version": FUTURES_RISK_V1, "stop": stop}
    if raw.get("take_profit_rr") is not None:
        result["take_profit_rr"] = _bounded_decimal(
            raw["take_profit_rr"], "take_profit_rr", ZERO, Decimal("20"), low_open=True)
    partial_raw = raw.get("partial_exit")
    if partial_raw is not None:
        if not isinstance(partial_raw, Mapping):
            raise FuturesValidationRefused("futures_risk_invalid", "partial_exit")
        fraction = _bounded_decimal(partial_raw.get("fraction"), "partial_exit.fraction",
                                    ZERO, Decimal("1"), low_open=True)
        if fraction >= Decimal("1"):
            raise FuturesValidationRefused("futures_risk_invalid", "partial_exit.fraction")
        result["partial_exit"] = {
            "at_r": _bounded_decimal(partial_raw.get("at_r"), "partial_exit.at_r",
                                     ZERO, Decimal("20"), low_open=True),
            "fraction": fraction,
        }
    if raw.get("lock_r") is not None:
        if "partial_exit" not in result:
            raise FuturesValidationRefused("futures_risk_invalid", "lock_r needs partial_exit")
        result["lock_r"] = _bounded_decimal(raw["lock_r"], "lock_r", Decimal("-1"), Decimal("10"))
    trail_raw = raw.get("trail")
    if trail_raw is not None:
        if not isinstance(trail_raw, Mapping):
            raise FuturesValidationRefused("futures_risk_invalid", "trail")
        result["trail"] = {
            "atr_multiple": _bounded_decimal(trail_raw.get("atr_multiple"), "trail.atr_multiple",
                                             ZERO, Decimal("10"), low_open=True),
            "activation_r": _bounded_decimal(trail_raw.get("activation_r", 0),
                                             "trail.activation_r", ZERO, Decimal("20")),
        }
    if raw.get("risk_per_trade_pct") is not None:
        result["risk_per_trade_pct"] = _bounded_decimal(
            raw["risk_per_trade_pct"], "risk_per_trade_pct", ZERO, Decimal("5"), low_open=True)
    confirm = raw.get("exit_confirm_bars", 1)
    if isinstance(confirm, bool) or not isinstance(confirm, int) or not 1 <= confirm <= 10:
        raise FuturesValidationRefused("futures_risk_invalid", "exit_confirm_bars")
    result["exit_confirm_bars"] = confirm
    action = raw.get("exit_signal_action", "close")
    if action not in ("close", "partial") or (action == "partial" and "partial_exit" not in result):
        raise FuturesValidationRefused("futures_risk_invalid", "exit_signal_action")
    result["exit_signal_action"] = action
    return result


TWO_SIDED_VERSION = "two-sided-v1"


def _two_sided_plan(candidate: Mapping[str, Any], genome: Mapping[str, Any]) -> dict[str, Any]:
    for side_genome in (genome.get("two_sided") or {}).values():
        if isinstance(side_genome, Mapping) and side_genome.get("research_feature_provider"):
            raise FuturesValidationRefused("feature_provider_not_supported_two_sided")
    """Owner's decision 2026-10-25 ("alternativ 2"): one strategy with a full
    LONG genome and a full SHORT genome under ``two_sided``; each side keeps
    its own rules, stop, exits and maximum hold. Both sides must decide on
    the same base candles."""
    spec = genome.get("two_sided")
    if not isinstance(spec, dict) or spec.get("version") != TWO_SIDED_VERSION:
        raise FuturesValidationRefused("two_sided_invalid", "version")
    sides: dict[PositionSide, dict[str, Any]] = {}
    for side in (PositionSide.LONG, PositionSide.SHORT):
        sub = spec.get(side.value.lower())
        if not isinstance(sub, dict):
            raise FuturesValidationRefused("two_sided_invalid", f"{side.value} missing")
        plan = futures_strategy_plan({"id": candidate.get("id"),
                                      "strategy_type": "research_rule_spec_v1", "genome": sub})
        if plan["side"] is not side:
            raise FuturesValidationRefused("two_sided_invalid", f"{side.value} direction")
        sides[side] = plan
    long, short = sides[PositionSide.LONG], sides[PositionSide.SHORT]
    if (long["base_interval"], long["evaluation_interval"]) != (
        short["base_interval"], short["evaluation_interval"]
    ):
        raise FuturesValidationRefused("two_sided_invalid", "timeframe mismatch")
    return {
        "genome": genome,
        "side": None,
        "two_sided": True,
        "sides": sides,
        "entry_risk_plan": None,
        "futures_risk": None,
        "max_hold_minutes": None,
        "timeframes": sorted(set(long["timeframes"]) | set(short["timeframes"])),
        "base_interval": long["base_interval"],
        "evaluation_interval": long["evaluation_interval"],
        "history_candles": max(long["history_candles"], short["history_candles"]),
    }


def futures_strategy_plan(candidate: Mapping[str, Any]) -> dict[str, Any]:
    """What a futures validation of this candidate runs, or a refusal."""
    genome = candidate.get("genome") or {}
    if candidate.get("strategy_type") != "research_rule_spec_v1" or not isinstance(
        genome.get("rule_spec"), dict
    ):
        raise FuturesValidationRefused("strategy_type_not_supported")
    direction = str(genome["rule_spec"].get("direction") or "").strip().lower()
    if direction == "both" and "two_sided" in genome:
        return _two_sided_plan(candidate, genome)
    if direction not in {"long", "short"}:
        # Owner's decision: SHORT only when the strategy says so.
        raise FuturesValidationRefused("direction_not_explicit", direction or "missing")
    side = PositionSide.LONG if direction == "long" else PositionSide.SHORT
    futures_risk = futures_risk_for_genome(genome)
    try:
        exit_policy = research_exit_policy_for_genome(genome)
        entry_risk = None if futures_risk else research_entry_risk_for_genome(genome)
        style_hold = 4320 if str(genome.get("trading_style") or "day") == "swing" else 1080
        max_hold = research_max_hold_minutes_for_genome(genome, default=style_hold)
    except ValueError as exc:
        raise FuturesValidationRefused("invalid_genome", str(exc)) from exc
    if exit_policy is not None:
        raise FuturesValidationRefused("futures_exit_policy_not_supported")
    if entry_risk is None and futures_risk is None:
        # Every futures open needs a stop-loss (P5).
        raise FuturesValidationRefused("entry_risk_required")
    if entry_risk is not None and side is PositionSide.SHORT and (
        entry_risk.get("policy_version") == RESEARCH_ENTRY_RISK_STRUCTURE_V1
    ):
        # The structure stop is built from prior lows: long-only.
        raise FuturesValidationRefused("structure_entry_risk_not_supported_for_short")
    timeframes = sorted(required_timeframes_for_genome(genome))
    if not timeframes:
        raise FuturesValidationRefused("timeframes_missing")
    try:
        provider = feature_provider_for_genome(genome)
    except FeatureProviderInvalid as exc:
        raise FuturesValidationRefused("feature_provider_invalid", str(exc)) from exc
    if provider is not None and timeframes != [provider["timeframe_minutes"]]:
        # The provider's features go into the base snapshot only.
        raise FuturesValidationRefused("feature_provider_timeframe_mismatch")
    return {
        "genome": genome,
        "side": side,
        "feature_provider": provider,
        "entry_risk_plan": (
            None if entry_risk is None else build_research_entry_risk_plan(entry_risk)
        ),
        "futures_risk": futures_risk,
        "max_hold_minutes": max_hold,
        "timeframes": timeframes,
        "base_interval": timeframes[0],
        "evaluation_interval": research_evaluation_interval_for_genome(
            genome, default=timeframes[0]
        ),
        "history_candles": research_history_candles_for_genome(genome, default=120),
    }


def _feature_history(prepared: Any, genome: dict[str, Any], snapshots: dict) -> dict:
    # Same construction as backtest._replay_strategy_state_at_time.
    requirements = history_requirements_for_genome(genome)
    if not requirements:
        return {}
    manifest = history_requirement_manifest(genome)
    built = build_feature_history(
        requirement_manifest=manifest,
        requirement_fingerprint=history_requirement_manifest_fingerprint(manifest),
        candle_sets=prepared.ordered_sets,
        cutoff_open_times={
            interval: (snapshots.get(interval) or {}).get("source_candle_open_time")
            for interval in requirements
        },
    )
    return built["feature_history"] if built.get("ok") else {}


def futures_signals(
    *,
    plan: Mapping[str, Any],
    candle_sets: dict[int, list[dict[str, Any]]],
    symbol: str,
    start: datetime,
    end: datetime,
    min_candles: int,
    prepared: Any = None,
    market_candles: Sequence[Mapping[str, Any]] | None = None,
) -> tuple[dict[datetime, FuturesSignal], dict[str, int]]:
    """Open/close signals keyed by the base candle they are decided on.

    ``prepared``: the Quant snapshots of the same candles, base interval,
    evaluation interval and history (a two-sided strategy computes them once
    for both sides); None computes them here."""
    if plan.get("two_sided"):
        return _two_sided_signals(plan=plan, candle_sets=candle_sets, symbol=symbol,
                                  start=start, end=end, min_candles=min_candles)
    provider = plan.get("feature_provider")
    provided: dict[datetime, dict[str, Any]] = {}
    if provider:
        # Computed once from the same closed candles; merged into the base
        # snapshot of the candle they belong to (bear-rally-features-v1).
        provided = bear_rally_features(
            provider, rows=candle_sets.get(provider["timeframe_minutes"]) or [],
            market_rows=market_candles,
        )
    if prepared is None:
        prepared = _prepare(plan, candle_sets=candle_sets, symbol=symbol, start=start,
                            end=end, min_candles=min_candles)
    # Rule evaluation is side-agnostic; the SPOT guard refuses anything but
    # "long", so the rules are evaluated as written and the side is applied
    # by the engine (FuturesBacktestConfig.direction).
    rules = deepcopy(plan["genome"])
    rules["rule_spec"]["direction"] = "long"
    signals: dict[datetime, FuturesSignal] = {}
    counts = {"entries": 0, "exits": 0, "entry_risk_rejections": 0}
    futures_risk = plan.get("futures_risk")
    confirm = (futures_risk or {}).get("exit_confirm_bars", 1)
    exit_action = (futures_risk or {}).get("exit_signal_action", "close")
    base_bars = sorted(candle_sets.get(plan["base_interval"]) or [],
                       key=lambda row: row["open_time"])
    base_index = {row["open_time"]: index for index, row in enumerate(base_bars)}
    streak = 0
    for current, _now, snapshots in prepared.evaluation_points:
        price = Decimal(str(current["close"]))
        if provider:
            interval = provider["timeframe_minutes"]
            key = interval if interval in snapshots else str(interval)
            snapshots = {**snapshots, key: {**(snapshots.get(key) or {}),
                                            **provided.get(current["open_time"], {})}}
        signal = evaluate_registered_strategy(
            genome=rules,
            snapshots=snapshots,
            current_price=price,
            feature_history=_feature_history(prepared, rules, snapshots),
        )
        open_time = current["open_time"]
        selling = signal is not None and signal.action is TradeAction.SELL
        streak = streak + 1 if selling else 0
        if signal is None or signal.action is TradeAction.HOLD:
            continue
        if selling:
            if streak >= confirm:
                signals[open_time] = FuturesSignal(exit_action)
                counts["exits"] += 1
            continue
        if futures_risk is not None:
            opened = _futures_risk_signal(
                futures_risk, side=plan["side"], price=price,
                snapshot=_base_snapshot(snapshots, plan["base_interval"]),
                bars=base_bars, index=base_index.get(open_time),
            )
            if opened is None:
                counts["entry_risk_rejections"] += 1
                continue
            signals[open_time] = opened
            counts["entries"] += 1
            continue
        risk = plan["entry_risk_plan"]({"price": price, "snapshots": snapshots}) or {}
        if not risk.get("approved"):
            counts["entry_risk_rejections"] += 1
            continue
        stop_pct = Decimal(str(risk["stop_loss_pct"])) * HUNDRED
        take = risk.get("take_profit_price_usd")
        take_pct = None if take is None else abs(Decimal(str(take)) - price) / price * HUNDRED
        signals[open_time] = FuturesSignal("open", stop_loss_pct=stop_pct, take_profit_pct=take_pct)
        counts["entries"] += 1
    return signals, counts


def _prepare(plan: Mapping[str, Any], **kwargs: Any) -> Any:
    return prepare_multitimeframe_backtest(
        candle_sets=kwargs["candle_sets"],
        symbol=kwargs["symbol"],
        base_interval_minutes=plan["base_interval"],
        evaluation_interval_minutes=plan["evaluation_interval"],
        history_candles=plan["history_candles"],
        min_candles=kwargs["min_candles"],
        evaluation_start=kwargs["start"],
        evaluation_end=kwargs["end"],
    )


def _snapshot_key(plan: Mapping[str, Any]) -> tuple[Any, ...]:
    # Everything prepare_multitimeframe_backtest reads from a plan.
    return (plan["base_interval"], plan["evaluation_interval"], plan["history_candles"])


def _two_sided_signals(**kwargs: Any) -> tuple[dict[datetime, Any], dict[str, Any]]:
    """Each side's signals from its own genome, tagged with the side and its
    maximum hold; a candle with signals of both sides carries a tuple (the
    engine closes before it opens, never both on one candle). Sides with the
    same base interval, evaluation interval and history share one set of
    Quant snapshots (identical inputs, so identical snapshots); half the
    work of computing them per side."""
    plan = kwargs.pop("plan")
    merged: dict[datetime, list[FuturesSignal]] = {}
    counts: dict[str, Any] = {"entries": 0, "exits": 0, "entry_risk_rejections": 0,
                              "by_side": {}}
    shared: dict[tuple[Any, ...], Any] = {}
    for side, sub in plan["sides"].items():
        key = _snapshot_key(sub)
        if key not in shared:
            shared[key] = _prepare(sub, **kwargs)
        signals, side_counts = futures_signals(plan=sub, prepared=shared[key], **kwargs)
        counts["by_side"][side.value] = side_counts
        for key in ("entries", "exits", "entry_risk_rejections"):
            counts[key] += side_counts[key]
        for at, signal in signals.items():
            merged.setdefault(at, []).append(
                replace(signal, side=side, max_hold_minutes=sub["max_hold_minutes"])
            )
    return {at: items[0] if len(items) == 1 else tuple(items)
            for at, items in merged.items()}, counts


def _base_snapshot(snapshots: Mapping[Any, Any], interval: int) -> Mapping[str, Any]:
    return snapshots.get(interval) or snapshots.get(str(interval)) or {}


def _futures_risk_signal(
    risk: Mapping[str, Any],
    *,
    side: PositionSide,
    price: Decimal,
    snapshot: Mapping[str, Any],
    bars: Sequence[Mapping[str, Any]],
    index: int | None,
) -> FuturesSignal | None:
    """The open signal of a ``futures_risk`` plan, or None (refused entry:
    no ATR, too little history, or a swing stop outside its ATR bounds)."""
    try:
        atr = Decimal(str(snapshot.get("atr_14")))
    except (ArithmeticError, ValueError):
        return None
    if not atr.is_finite() or atr <= ZERO or price <= ZERO:
        return None
    stop = risk["stop"]
    if stop["type"] == "atr":
        distance = stop["atr_multiple"] * atr
    else:
        lookback = stop["lookback_bars"]
        if index is None or index + 1 < lookback:
            return None
        window = bars[index + 1 - lookback:index + 1]
        if side is PositionSide.SHORT:
            level = max(Decimal(str(row["high"])) for row in window) + stop["buffer_atr"] * atr
            distance = level - price
        else:
            level = min(Decimal(str(row["low"])) for row in window) - stop["buffer_atr"] * atr
            distance = price - level
        if distance > stop["max_atr"] * atr and stop.get("over_max") == "cap":
            distance = stop["max_atr"] * atr
        if distance < stop["min_atr"] * atr and stop.get("under_min") == "floor":
            distance = stop["min_atr"] * atr
        if distance <= ZERO or not stop["min_atr"] <= distance / atr <= stop["max_atr"]:
            return None
    stop_pct = distance / price * HUNDRED
    take = risk.get("take_profit_rr")
    partial = risk.get("partial_exit") or {}
    trail = risk.get("trail") or {}
    return FuturesSignal(
        "open",
        stop_loss_pct=stop_pct,
        take_profit_pct=None if take is None else take * stop_pct,
        risk_pct=risk.get("risk_per_trade_pct"),
        partial_at_r=partial.get("at_r"),
        partial_fraction=partial.get("fraction"),
        lock_r=risk.get("lock_r"),
        trail_activation_r=trail.get("activation_r") if trail else None,
        trail_distance_pct=(
            trail["atr_multiple"] * atr / price * HUNDRED if trail else None
        ),
    )


def benchmark_signals(
    bars: Sequence[Bar], *, side: PositionSide | None, start: datetime, lookback: int
) -> dict[str, dict[datetime, FuturesSignal]]:
    """Hold from the first test candle, and the SMA trend on the same side
    (prior closes only). A two-sided strategy (``side`` None) is compared
    with buy-and-hold and the two-sided SMA trend (LONG above, SHORT below)."""
    test = [bar for bar in bars if bar.open_time >= start]
    two_sided = side is None
    hold_side = PositionSide.LONG if two_sided else None
    hold = {test[0].open_time: FuturesSignal("open", side=hold_side)} if test else {}
    trend: dict[datetime, FuturesSignal] = {}
    closes = [bar.close for bar in bars]
    for index, bar in enumerate(bars):
        if bar.open_time < start or index < lookback:
            continue
        sma = sum(closes[index - lookback:index], ZERO) / Decimal(lookback)
        if two_sided:
            if bar.close != sma:
                trend[bar.open_time] = FuturesSignal(
                    "open", side=PositionSide.LONG if bar.close > sma else PositionSide.SHORT)
            continue
        wanted = bar.close > sma if side is PositionSide.LONG else bar.close < sma
        trend[bar.open_time] = FuturesSignal("open" if wanted else "close")
    return {"buy_and_hold": hold, "sma_trend": trend}


def contract_snapshot(spec: FuturesInstrumentSpec, tiers: Sequence[PositionTier]) -> dict:
    return {
        "instrument_id": spec.instrument_id,
        "contract_type": spec.contract_type,
        "contract_value": str(spec.contract_value),
        "contract_multiplier": str(spec.contract_multiplier),
        "settle_currency": spec.settle_currency,
        "price_currency": spec.price_currency,
        "lot_size": str(spec.lot_size),
        "min_size": str(spec.min_size),
        "max_leverage": None if spec.max_leverage is None else str(spec.max_leverage),
        "tiers": [
            [tier.tier, str(tier.min_size), str(tier.max_size),
             str(tier.maintenance_margin_rate),
             None if tier.max_leverage is None else str(tier.max_leverage)]
            for tier in sorted(tiers, key=lambda item: item.min_size)
        ],
    }


def futures_checkpoint_fingerprint(
    *,
    candidate: Mapping[str, Any],
    settings: Any,
    symbol: str,
    side: PositionSide | None,
    leverage: Decimal,
    start: datetime,
    end: datetime,
    contract: Mapping[str, Any],
    initial_capital: Decimal = RESEARCH_WINDOW_CAPITAL_USD,
    kraken_proxy: bool = False,
) -> str:
    terms = hashlib.sha256(
        json.dumps(contract, sort_keys=True).encode()
    ).hexdigest()[:16]
    version = (
        f"{FUTURES_VALIDATION_VERSION}|{ENGINE_VERSION}|{symbol}|"
        f"{'both' if side is None else side.value}|lev={leverage}|cap={initial_capital}|{start.isoformat()}|"
        f"{end.isoformat()}|terms={terms}"
    )
    return validation_checkpoint_fingerprint(
        candidate=dict(candidate),
        settings=settings,
        # The fee is OKX FUTURES's either way; a Kraken proxy run has its own
        # price kind and version, so it never matches an OKX checkpoint.
        history_source={
            "venue": "okx",
            "market_type": "FUTURES",
            "price_kind": "kraken_spot_trade_proxy" if kraken_proxy else "trade",
            "version": f"{KRAKEN_PROXY_VERSION}|{version}" if kraken_proxy else version,
        },
    )


def _funding_interval_minutes(funding: Mapping[datetime, Decimal]) -> int:
    """The stored settlement spacing; it must be uniform (no inference)."""
    times = sorted(funding)
    spacings = {later - earlier for earlier, later in zip(times, times[1:])}
    if len(times) < 2 or len(spacings) != 1:
        raise FuturesValidationRefused("funding_interval_inconsistent")
    return int(spacings.pop().total_seconds() // 60)


async def load_futures_history(
    *,
    repository: Any,
    symbol: str,
    plan: Mapping[str, Any],
    start: datetime,
    end: datetime,
    min_candles: int,
) -> dict[str, Any]:
    """Stored OKX history only: trade candles per timeframe (with warm-up),
    mark candles and funding. Nothing is synthesized, filled or converted."""
    if plan.get("feature_provider"):
        # A provider's market symbol is read from Kraken history only.
        raise FuturesValidationRefused("feature_provider_needs_kraken_history")
    candle_sets: dict[int, list[dict[str, Any]]] = {}
    for interval in plan["timeframes"]:
        warmup = timedelta(minutes=interval * (plan["history_candles"] + 2))
        rows = await repository.get_candles_between(
            internal_symbol=symbol, price_kind="trade", interval_minutes=interval,
            start=start - warmup, end=end,
        )
        if len(rows) < min_candles:
            raise FuturesValidationRefused("trade_history_missing", f"{interval}m")
        for row in rows:
            # Same estimate as the Kraken research loader (no stored VWAP).
            row["vwap"] = str(
                (Decimal(str(row["high"])) + Decimal(str(row["low"]))
                 + Decimal(str(row["close"]))) / Decimal("3")
            )
            row["_vwap_estimated"] = True
            row.setdefault("trade_count", 0)
        candle_sets[interval] = rows
    base = plan["base_interval"]
    mark_rows = await repository.get_candles_between(
        internal_symbol=symbol, price_kind="mark", interval_minutes=base,
        start=start, end=end,
    )
    funding_rows = await repository.get_funding_between(
        internal_symbol=symbol, start=start - timedelta(days=2), end=end + timedelta(days=2),
    )
    funding = {row["funding_time"]: Decimal(str(row["funding_rate"])) for row in funding_rows}
    return {
        "candle_sets": candle_sets,
        "trade_bars": bars_from_rows(candle_sets[base]),
        "mark_bars": bars_from_rows(mark_rows),
        "funding": funding,
        "funding_interval_minutes": _funding_interval_minutes(funding),
    }


def kraken_proxy_contract(symbol: str) -> tuple[FuturesInstrumentSpec, list[PositionTier]]:
    """A fixed linear contract for SHORT research on Kraken prices: fine lots
    so the research window capital (100 USD) can size, the 3x ceiling and one
    maintenance tier. Labelled in every result; never an OKX contract."""
    base, quote = symbol.split(":", 1)[0].split("/")
    spec = FuturesInstrumentSpec(
        internal_symbol=symbol, instrument_id=f"KRAKEN-PROXY-{base}-{quote}",
        instrument_family=f"{base}-{quote}", rule_type="normal", state="live",
        contract_type="linear", contract_value=Decimal("0.00001"),
        contract_value_currency=base, contract_multiplier=Decimal("1"),
        settle_currency=quote, tick_size=Decimal("0.01"), lot_size=Decimal("1"),
        min_size=Decimal("1"), max_leverage=Decimal("3"), listed_at=None,
        expires_at=None, raw={"source": KRAKEN_PROXY_VERSION},
    )
    tiers = [PositionTier(tier=1, min_size=Decimal("0"), max_size=Decimal("1000000000"),
                          maintenance_margin_rate=Decimal("0.005"),
                          initial_margin_rate=None, max_leverage=Decimal("3"))]
    return spec, tiers


async def load_kraken_proxy_history(
    *,
    repository: Any,
    exchange: str,
    symbol: str,
    plan: Mapping[str, Any],
    start: datetime,
    end: datetime,
    min_candles: int,
) -> dict[str, Any]:
    """Kraken SPOT candles from ``historical_candles`` through the research
    loader (same synthesis rules), mark = trade candles, no funding."""
    from app.services.research_timeframe_synthesis import (
        load_research_timeframe_candles,
    )

    candle_sets: dict[int, list[dict[str, Any]]] = {}
    for interval in plan["timeframes"]:
        warmup = timedelta(minutes=interval * (plan["history_candles"] + 2))
        loaded = await load_research_timeframe_candles(
            repository=repository, exchange=exchange, symbol=symbol,
            target_interval_minutes=interval, start=start - warmup, end=end,
        )
        rows = list(loaded["rows"])
        if len(rows) < min_candles:
            raise FuturesValidationRefused("trade_history_missing", f"{interval}m")
        candle_sets[interval] = rows
    trade = bars_from_rows(candle_sets[plan["base_interval"]])
    provider = plan.get("feature_provider")
    market_candles = None
    if provider:
        interval = provider["timeframe_minutes"]
        if provider["market_symbol"] == symbol:
            market_candles = candle_sets[interval]
        else:
            # The market symbol's closed candles of the same period, same loader.
            warmup = timedelta(minutes=interval * (plan["history_candles"] + 2))
            loaded = await load_research_timeframe_candles(
                repository=repository, exchange=exchange, symbol=provider["market_symbol"],
                target_interval_minutes=interval, start=start - warmup, end=end,
            )
            market_candles = list(loaded["rows"])
            if len(market_candles) < min_candles:
                raise FuturesValidationRefused("market_history_missing",
                                               provider["market_symbol"])
    return {
        "candle_sets": candle_sets,
        "market_candles": market_candles,
        "trade_bars": trade,
        "mark_bars": trade,
        "funding": {},
        # Funding is not modelled here, but the engine wants its interval on the
        # candle grid: 480 for 15m-4h as before, 1440 for daily candles.
        "funding_interval_minutes": math.lcm(KRAKEN_PROXY_FUNDING_INTERVAL_MINUTES,
                                             plan["base_interval"]),
        "funding_model": FUNDING_NOT_MODELLED,
        "kraken_proxy": True,
    }


def _window_slice(bars: Sequence[Bar], start: datetime, end: datetime, step: timedelta):
    return [bar for bar in bars if bar.open_time >= start and bar.open_time + step <= end]


async def validate_futures_candidate(
    *,
    candidate: Mapping[str, Any],
    settings: Any,
    symbol: str,
    spec: FuturesInstrumentSpec,
    tiers: Sequence[PositionTier],
    history: Mapping[str, Any],
    plan: Mapping[str, Any],
    start: datetime,
    end: datetime,
    leverage: Decimal = Decimal("1"),
    initial_capital: Decimal = RESEARCH_WINDOW_CAPITAL_USD,
    checkpoint_repository: Any | None = None,
    funding_gaps: str = FUNDING_GAPS_REFUSE,
) -> dict[str, Any]:
    side = plan["side"]
    base = plan["base_interval"]
    step = timedelta(minutes=base)
    proxy = bool(history.get("kraken_proxy"))
    if funding_gaps not in FUNDING_GAPS:
        raise FuturesValidationRefused("funding_gaps_invalid", str(funding_gaps))
    unfunded_gaps = funding_gaps == FUNDING_GAPS_NOT_MODELLED
    if unfunded_gaps and (proxy or checkpoint_repository is not None):
        # The proxy never models funding; an exploratory run is never kept.
        raise FuturesValidationRefused("funding_gaps_exploratory_only")
    first_funding = min(history["funding"]) if history["funding"] else None
    market = KRAKEN_PROXY_MARKET if proxy else MARKET
    two_sided = bool(plan.get("two_sided"))
    direction = "both" if two_sided else side.value
    config = FuturesBacktestConfig.from_settings(
        settings,
        # A two-sided run takes each position's side from its signal.
        direction=PositionSide.LONG if two_sided else side,
        initial_capital=initial_capital,
        interval_minutes=base,
        funding_interval_minutes=history["funding_interval_minutes"],
        leverage=leverage,
        max_hold_minutes=plan["max_hold_minutes"],
        funding_model=history.get("funding_model", FUNDING_PUBLISHED),
        history_gaps="carry" if proxy else "refuse",
    )
    if two_sided:
        config = replace(config, both_sides=True)
    benchmark_config = replace(config, require_stop_loss=False, max_hold_minutes=None)
    contract = contract_snapshot(spec, tiers)
    candidate_id = UUID(str(candidate["id"]))
    fingerprint = futures_checkpoint_fingerprint(
        candidate=candidate, settings=settings, symbol=symbol, side=side,
        leverage=leverage, start=start, end=end, contract=contract,
        initial_capital=initial_capital, kraken_proxy=proxy,
    )
    stored: dict = {}
    if checkpoint_repository is not None:
        stored = index_validation_checkpoints(
            await checkpoint_repository.get_validation_checkpoints(
                candidate_id=candidate_id, validation_fingerprint=fingerprint,
            )
        )
    windows = futures_windows(settings, start=start, end=end)
    if not windows:
        raise FuturesValidationRefused("no_walk_forward_windows")
    signals, signal_counts = futures_signals(
        plan=plan, candle_sets=history["candle_sets"], symbol=symbol,
        start=windows[0].test_start, end=end, min_candles=settings.quant_min_candles,
        market_candles=history.get("market_candles"),
    )
    lookback = BENCHMARK_SMA_LOOKBACK * max(1, 240 // base)
    results: list[dict[str, Any]] = []
    reused = saved = 0
    for window in windows:
        cached = stored.get((symbol, "walk_forward", window.index))
        if cached and cached.get("window") == window.as_dict():
            results.append(cached["result"])
            reused += 1
            continue
        trade = _window_slice(history["trade_bars"], window.test_start, window.test_end, step)
        mark = _window_slice(history["mark_bars"], window.test_start, window.test_end, step)
        if not trade:
            raise FuturesValidationRefused("trade_history_missing", window.test_start.isoformat())
        funding = {
            at: rate for at, rate in history["funding"].items()
            if window.test_start - step <= at <= window.test_end
        }
        times = {bar.open_time for bar in trade}
        unfunded = unfunded_gaps and (first_funding is None or window.test_start < first_funding)
        window_config, window_benchmark = (
            (replace(config, funding_model=FUNDING_NOT_MODELLED),
             replace(benchmark_config, funding_model=FUNDING_NOT_MODELLED))
            if unfunded else (config, benchmark_config)
        )

        def run(cfg, keyed):
            return run_futures_backtest(
                config=cfg, spec=spec, tiers=tiers, trade_bars=trade, mark_bars=mark,
                funding_rates={} if unfunded else {
                    at: rate for at, rate in funding.items()
                    if trade[0].open_time <= at <= trade[-1].open_time
                },
                signals={at: value for at, value in keyed.items() if at in times},
            )

        try:
            strategy = run(window_config, signals)
            history_bars = [bar for bar in history["trade_bars"]
                            if bar.open_time + step <= window.test_end]
            bench = benchmark_signals(history_bars, side=side, start=window.test_start,
                                      lookback=lookback)
            hold = run(window_benchmark, bench["buy_and_hold"])
            trend = run(window_benchmark, bench["sma_trend"])
        except FuturesBacktestRefused as exc:
            raise FuturesValidationRefused(exc.reason_code, exc.detail) from exc
        result = {
            "window": window.as_dict(),
            "market": market,
            "direction": direction,
            "strategy": window_metrics(strategy),
            "benchmarks": {
                "buy_and_hold": window_metrics(hold),
                "sma_trend": window_metrics(trend),
            },
            "regime": classify_test_window_regime(
                candles=[{"open_time": bar.open_time, "open": bar.open, "high": bar.high,
                          "low": bar.low, "close": bar.close} for bar in trade],
                interval_minutes=base, start=window.test_start, end=window.test_end,
            ),
            "rejections": strategy["rejections"][:10],
        }
        if unfunded_gaps:
            result["funding_model"] = window_config.funding_model
        results.append(result)
        if checkpoint_repository is not None:
            await checkpoint_repository.save_validation_checkpoint(
                candidate_id=candidate_id, validation_fingerprint=fingerprint,
                symbol=symbol, checkpoint_kind="walk_forward", window_index=window.index,
                payload={"window": window.as_dict(), "result": result},
            )
            saved += 1
    summary = summarize_walk_forward(results)
    return {
        "validation_version": FUTURES_VALIDATION_VERSION,
        "engine_version": ENGINE_VERSION,
        "candidate_id": str(candidate_id),
        "market": market,
        "symbol": symbol,
        "direction": direction,
        "leverage": str(leverage),
        # Window capital per test window; contracts are whole lots, so too
        # little capital shows as size_below_minimum rejections.
        "initial_capital": str(initial_capital),
        "period": {"start": start.isoformat(), "end": end.isoformat()},
        "walk_forward_settings": walk_forward_settings_report(settings),
        "contract": contract,
        "costs": {
            "fee_bps": str(config.fee_bps),
            "slippage_bps": str(config.slippage_bps),
            "liquidation_fee_rate": str(config.liquidation_fee_rate),
            "funding_interval_minutes": config.funding_interval_minutes,
            "funding_model": config.funding_model,
        },
        "price_source": "kraken:SPOT historical_candles" if proxy else "okx:FUTURES trade/mark",
        "accounting_currency": spec.price_currency,
        "settlement_fx": "not_applied",
        "signals": signal_counts,
        "walk_forward": summary,
        "challenger_eligibility": challenger_eligibility(
            per_symbol={symbol: {"walk_forward": summary}}, settings=settings,
        ),
        # Two-sided strategies: each side must be net positive on its own.
        "side_check": side_check(results) if two_sided else None,
        # P8a: a futures version never becomes Champion automatically.
        "promotion": "futures_champion_requires_owner_decision",
        "checkpoint_fingerprint": fingerprint,
        "windows_reused": reused,
        "windows_saved": saved,
        **({"funding_gaps": funding_gaps, "funding_coverage": {
            "first_published_funding": first_funding.isoformat() if first_funding else None,
            "published_windows": sum(
                1 for item in results if item["funding_model"] == FUNDING_PUBLISHED
            ),
            "not_modelled_windows": sum(
                1 for item in results if item["funding_model"] == FUNDING_NOT_MODELLED
            ),
            "evidence": "exploratory_never_okx_futures_evidence",
        }} if unfunded_gaps else {}),
    }


RECORD_SOURCES = ("validation_run", "json_import")


def _decimal_or_none(value: Any) -> Decimal | None:
    if value is None or value == "":
        return None
    try:
        number = Decimal(str(value))
    except ArithmeticError:
        return None
    return number if number.is_finite() else None


def futures_validation_record(
    result: Mapping[str, Any], *, source: str, source_file: str | None = None
) -> dict[str, Any]:
    """The ``futures_research_validations`` row (migration 113) for one
    ``validate_futures_candidate`` result. Fails closed: a result without its
    identity, period, version, fingerprint or gate verdict is refused rather
    than stored half-known. The full result is stored unchanged."""
    if source not in RECORD_SOURCES:
        raise FuturesValidationRefused("record_source_invalid", source)
    if (source == "json_import") != bool(source_file):
        raise FuturesValidationRefused("record_source_file_invalid", str(source_file))
    if result.get("market") != MARKET:
        raise FuturesValidationRefused("record_market_invalid", str(result.get("market")))
    if result.get("funding_gaps", FUNDING_GAPS_REFUSE) != FUNDING_GAPS_REFUSE:
        raise FuturesValidationRefused("record_funding_not_modelled")
    required = (
        "candidate_id", "symbol", "direction", "leverage", "initial_capital",
        "accounting_currency", "period", "validation_version", "engine_version",
        "checkpoint_fingerprint", "walk_forward", "challenger_eligibility",
    )
    missing = [key for key in required if result.get(key) in (None, "", {})]
    if missing:
        raise FuturesValidationRefused("record_incomplete", ",".join(missing))
    # The result carries the PositionSide value (LONG/SHORT); the row the
    # spec's own lowercase direction.
    direction = str(result["direction"]).strip().lower()
    if direction not in ("long", "short"):
        raise FuturesValidationRefused("record_direction_invalid", direction)
    eligibility = result["challenger_eligibility"]
    if not isinstance(eligibility.get("eligible"), bool):
        raise FuturesValidationRefused("record_gate_missing")
    period = result["period"]
    summary = result["walk_forward"]
    strategy = summary.get("strategy") or {}
    settings = result.get("walk_forward_settings") or {}
    return {
        "candidate_id": str(UUID(str(result["candidate_id"]))),
        "venue": "okx",
        "market_type": "FUTURES",
        "symbol": str(result["symbol"]),
        "direction": direction,
        "leverage": Decimal(str(result["leverage"])),
        "initial_capital": Decimal(str(result["initial_capital"])),
        "accounting_currency": str(result["accounting_currency"]),
        "period_start": datetime.fromisoformat(str(period["start"])),
        "period_end": datetime.fromisoformat(str(period["end"])),
        "test_days": settings.get("test_days"),
        "walk_forward_anchor": settings.get("anchor"),
        "window_count": int(summary.get("window_count") or 0),
        "trade_count": int(strategy.get("trade_count") or 0),
        "mean_return_pct": _decimal_or_none(strategy.get("mean_return_pct")),
        "profit_factor": _decimal_or_none(strategy.get("profit_factor")),
        "gate_eligible": eligibility["eligible"],
        "validation_version": str(result["validation_version"]),
        "engine_version": str(result["engine_version"]),
        "checkpoint_fingerprint": str(result["checkpoint_fingerprint"]),
        "result": dict(result),
        "source": source,
        "source_file": source_file,
    }
