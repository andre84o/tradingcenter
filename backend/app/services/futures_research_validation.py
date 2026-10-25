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
the result. The result is labelled ``okx:FUTURES`` and never mixed with
Kraken results; nothing here writes a candidate, Challenger or Champion
(P8a refuses a futures Champion anyway) and nothing touches PAPER, Risk
Guard, permissions or LIVE.
"""
from __future__ import annotations

import hashlib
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
    Bar,
    FuturesBacktestConfig,
    FuturesBacktestRefused,
    FuturesSignal,
    bars_from_rows,
    run_futures_backtest,
    window_metrics,
)
from app.services.market_data.okx_futures import FuturesInstrumentSpec, PositionTier
from app.services.research_feature_engine import history_requirements_for_genome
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


def futures_strategy_plan(candidate: Mapping[str, Any]) -> dict[str, Any]:
    """What a futures validation of this candidate runs, or a refusal."""
    genome = candidate.get("genome") or {}
    if candidate.get("strategy_type") != "research_rule_spec_v1" or not isinstance(
        genome.get("rule_spec"), dict
    ):
        raise FuturesValidationRefused("strategy_type_not_supported")
    direction = str(genome["rule_spec"].get("direction") or "").strip().lower()
    if direction not in {"long", "short"}:
        # Owner's decision: SHORT only when the strategy says so.
        raise FuturesValidationRefused("direction_not_explicit", direction or "missing")
    side = PositionSide.LONG if direction == "long" else PositionSide.SHORT
    try:
        exit_policy = research_exit_policy_for_genome(genome)
        entry_risk = research_entry_risk_for_genome(genome)
        style_hold = 4320 if str(genome.get("trading_style") or "day") == "swing" else 1080
        max_hold = research_max_hold_minutes_for_genome(genome, default=style_hold)
    except ValueError as exc:
        raise FuturesValidationRefused("invalid_genome", str(exc)) from exc
    if exit_policy is not None:
        raise FuturesValidationRefused("futures_exit_policy_not_supported")
    if entry_risk is None:
        # Every futures open needs a stop-loss (P5).
        raise FuturesValidationRefused("entry_risk_required")
    if side is PositionSide.SHORT and (
        entry_risk.get("policy_version") == RESEARCH_ENTRY_RISK_STRUCTURE_V1
    ):
        # The structure stop is built from prior lows: long-only.
        raise FuturesValidationRefused("structure_entry_risk_not_supported_for_short")
    timeframes = sorted(required_timeframes_for_genome(genome))
    if not timeframes:
        raise FuturesValidationRefused("timeframes_missing")
    return {
        "genome": genome,
        "side": side,
        "entry_risk_plan": build_research_entry_risk_plan(entry_risk),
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
) -> tuple[dict[datetime, FuturesSignal], dict[str, int]]:
    """Open/close signals keyed by the base candle they are decided on."""
    prepared = prepare_multitimeframe_backtest(
        candle_sets=candle_sets,
        symbol=symbol,
        base_interval_minutes=plan["base_interval"],
        evaluation_interval_minutes=plan["evaluation_interval"],
        history_candles=plan["history_candles"],
        min_candles=min_candles,
        evaluation_start=start,
        evaluation_end=end,
    )
    # Rule evaluation is side-agnostic; the SPOT guard refuses anything but
    # "long", so the rules are evaluated as written and the side is applied
    # by the engine (FuturesBacktestConfig.direction).
    rules = deepcopy(plan["genome"])
    rules["rule_spec"]["direction"] = "long"
    signals: dict[datetime, FuturesSignal] = {}
    counts = {"entries": 0, "exits": 0, "entry_risk_rejections": 0}
    for current, _now, snapshots in prepared.evaluation_points:
        price = Decimal(str(current["close"]))
        signal = evaluate_registered_strategy(
            genome=rules,
            snapshots=snapshots,
            current_price=price,
            feature_history=_feature_history(prepared, rules, snapshots),
        )
        open_time = current["open_time"]
        if signal is None or signal.action is TradeAction.HOLD:
            continue
        if signal.action is TradeAction.SELL:
            signals[open_time] = FuturesSignal("close")
            counts["exits"] += 1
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


def benchmark_signals(
    bars: Sequence[Bar], *, side: PositionSide, start: datetime, lookback: int
) -> dict[str, dict[datetime, FuturesSignal]]:
    """Hold from the first test candle, and the SMA trend on the same side
    (prior closes only)."""
    test = [bar for bar in bars if bar.open_time >= start]
    hold = {test[0].open_time: FuturesSignal("open")} if test else {}
    trend: dict[datetime, FuturesSignal] = {}
    closes = [bar.close for bar in bars]
    for index, bar in enumerate(bars):
        if bar.open_time < start or index < lookback:
            continue
        sma = sum(closes[index - lookback:index], ZERO) / Decimal(lookback)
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
    side: PositionSide,
    leverage: Decimal,
    start: datetime,
    end: datetime,
    contract: Mapping[str, Any],
    initial_capital: Decimal = RESEARCH_WINDOW_CAPITAL_USD,
) -> str:
    terms = hashlib.sha256(
        json.dumps(contract, sort_keys=True).encode()
    ).hexdigest()[:16]
    return validation_checkpoint_fingerprint(
        candidate=dict(candidate),
        settings=settings,
        history_source={
            "venue": "okx",
            "market_type": "FUTURES",
            "price_kind": "trade",
            "version": (
                f"{FUTURES_VALIDATION_VERSION}|{ENGINE_VERSION}|{symbol}|"
                f"{side.value}|lev={leverage}|cap={initial_capital}|{start.isoformat()}|"
                f"{end.isoformat()}|terms={terms}"
            ),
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
) -> dict[str, Any]:
    side = plan["side"]
    base = plan["base_interval"]
    step = timedelta(minutes=base)
    config = FuturesBacktestConfig.from_settings(
        settings,
        direction=side,
        initial_capital=initial_capital,
        interval_minutes=base,
        funding_interval_minutes=history["funding_interval_minutes"],
        leverage=leverage,
        max_hold_minutes=plan["max_hold_minutes"],
    )
    benchmark_config = replace(config, require_stop_loss=False, max_hold_minutes=None)
    contract = contract_snapshot(spec, tiers)
    candidate_id = UUID(str(candidate["id"]))
    fingerprint = futures_checkpoint_fingerprint(
        candidate=candidate, settings=settings, symbol=symbol, side=side,
        leverage=leverage, start=start, end=end, contract=contract,
        initial_capital=initial_capital,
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

        def run(cfg, keyed):
            return run_futures_backtest(
                config=cfg, spec=spec, tiers=tiers, trade_bars=trade, mark_bars=mark,
                funding_rates={at: rate for at, rate in funding.items()
                               if trade[0].open_time <= at <= trade[-1].open_time},
                signals={at: value for at, value in keyed.items() if at in times},
            )

        try:
            strategy = run(config, signals)
            history_bars = [bar for bar in history["trade_bars"]
                            if bar.open_time + step <= window.test_end]
            bench = benchmark_signals(history_bars, side=side, start=window.test_start,
                                      lookback=lookback)
            hold = run(benchmark_config, bench["buy_and_hold"])
            trend = run(benchmark_config, bench["sma_trend"])
        except FuturesBacktestRefused as exc:
            raise FuturesValidationRefused(exc.reason_code, exc.detail) from exc
        result = {
            "window": window.as_dict(),
            "market": MARKET,
            "direction": side.value,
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
        "market": MARKET,
        "symbol": symbol,
        "direction": side.value,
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
        },
        "accounting_currency": spec.price_currency,
        "settlement_fx": "not_applied",
        "signals": signal_counts,
        "walk_forward": summary,
        "challenger_eligibility": challenger_eligibility(
            per_symbol={symbol: {"walk_forward": summary}}, settings=settings,
        ),
        # P8a: a futures version never becomes Champion automatically.
        "promotion": "futures_champion_requires_owner_decision",
        "checkpoint_fingerprint": fingerprint,
        "windows_reused": reused,
        "windows_saved": saved,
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
