"""Strategy Lab strategy specs: what an AI proposal may say, and how an
approved one becomes a runnable research strategy.

An AI (DeepSeek) proposal is untrusted text. This module is the only place
that turns it into something TradingCenter executes, and it never runs code
from the proposal:

- ``normalize_proposal`` checks the proposal against a strict schema: a
  curated indicator catalog (every feature is one the Quant snapshot already
  computes on closed candles), the research rule operators, allowed
  timeframes and symbols, long-only spot, typed and bounded parameters, and
  evidence references that must exist in the evidence pack the AI was shown.
  Anything else makes the proposal invalid; nothing is guessed or repaired.
- ``spec_fingerprint`` / ``logic_fingerprint`` identify a normalized spec
  (exact strategy, and the same idea on other symbols or timeframes) for the
  duplicate check; the strategy name never takes part.
- ``compile_candidates`` turns a normalized spec into one frozen
  ``research_rule_spec_v1`` candidate per timeframe: entry rules ALL, exit
  rules ANY, cross-indicator comparisons as verified ``derived_expression``
  feature adapters (an allow-listed expression tree, no code), ATR or percent
  stop, optional ATR trail, breakeven and partial exit through the existing
  research exit policy. Research validation, the walk-forward runner and the
  Research Hub then test it like every other research candidate.

Research only: a compiled genome carries ``research_only: true`` and PAPER
activation refuses research genomes; nothing here grants PAPER, Risk Guard,
promotion or LIVE authority.
"""

from __future__ import annotations

import json
import math
import re
from decimal import Decimal
from hashlib import sha256
from typing import Any
from uuid import NAMESPACE_URL, uuid5

from app.services.price_action import SMC_FEATURE_KEYS

SPEC_VERSION = "strategy-lab-spec-v1"
LINEAGE_PREFIX = "strategy-lab-"
DESIGN_VERSION_PREFIX = "strategy-lab-candidates"
CANDIDATE_ORIGIN = "strategy_lab_ai"

# Research timeframes a Strategy Lab strategy may use (minutes). 30 and 180
# are synthesized from 15 and 60 (research_timeframe_synthesis). 1m is tested
# only on its own short steps (research_test_profiles.TEST_STEPS_1M) and only
# where stored 1m candles cover them; nothing imports or invents 1m candles.
LAB_TIMEFRAMES = (1, 5, 15, 30, 60, 180, 240, 1440)
MAX_SYMBOLS = 4
MAX_TIMEFRAMES = 3
MAX_ENTRY_RULES = 8
MAX_EXIT_RULES = 5
MAX_NEW_CAPABILITIES = 3

# Closed-candle window per replay snapshot: enough for EMA200 to finish its
# warm-up (same value as the step 5b research runners).
RESEARCH_HISTORY_CANDLES = 240

# Fixed research sizing so lab strategies are compared on the same
# position model (the trend-following v3 research caps). The stop and
# target come from the spec.
RESEARCH_SIZING: dict[str, Any] = {
    "risk_per_trade_pct": 0.01,
    "entry_cash_pct": 0.5,
    "max_position_pct": 0.5,
    "max_drawdown_pct": 0.2,
}
DEFAULT_STOP_LOSS_PCT = 0.02
DEFAULT_TAKE_PROFIT_RR = 2.0

# feature -> (lower bound, upper bound, plain description). Every value is
# a percent, ratio or bounded score that means the same on every symbol.
NUMERIC_FEATURES: dict[str, tuple[float, float, str]] = {
    "rsi_14": (0, 100, "RSI(14), 0-100"),
    "rsi_7": (0, 100, "RSI(7), 0-100"),
    "rsi_9": (0, 100, "RSI(9), 0-100"),
    "rsi_10": (0, 100, "RSI(10), 0-100"),
    "rsi_12": (0, 100, "RSI(12), 0-100"),
    "plus_di_14": (0, 100, "Wilder +DI(14)"),
    "minus_di_14": (0, 100, "Wilder -DI(14)"),
    "adx_14": (0, 100, "ADX(14) trendstyrka, 0-100"),
    "ema_200_distance_pct": (-60, 60, "stängning mot EMA200 i procent"),
    "sma_200_distance_pct": (-60, 60, "stängning mot SMA200 i procent"),
    "ema_50_distance_pct": (-60, 60, "stängning mot EMA50 i procent"),
    "bollinger_bandwidth_pct": (0, 100, "Bollinger-bandens bredd i procent av mitten"),
    "volume_ratio_20": (0, 20, "volym mot snittet av de 20 föregående ljusen"),
    "momentum_10_pct": (-60, 60, "prisförändring över 10 ljus i procent"),
    "volatility_20_pct": (0, 30, "standardavvikelse av log-avkastning över 20 ljus, procent"),
    "atr_contraction_ratio": (0, 10, "ATR-kvot (kontraktion < 1, expansion > 1)"),
    "nearest_support_distance_pct": (0, 50, "avstånd till närmaste stöd i procent"),
    "nearest_support_strength": (0, 100, "styrka på närmaste stöd, 0-100"),
    "nearest_resistance_distance_pct": (0, 50, "avstånd till närmaste motstånd i procent"),
    "nearest_resistance_distance_atr": (0, 100, "avstånd till bekräftat motstånd i ATR-enheter"),
    "nearest_resistance_strength": (0, 100, "styrka på närmaste motstånd, 0-100"),
    "candle_body_pct": (0, 50, "ljusets kropp i procent av öppningspriset"),
    "candle_range_pct": (0, 50, "ljusets spann i procent av öppningspriset"),
    "body_to_range_ratio": (0, 1, "kropp delat med spann, 0-1"),
    "consecutive_direction_count": (0, 50, "antal ljus i rad åt samma håll"),
    # Smart Money Concepts (ägarbeslut 2026-10-27)
    "dealing_range_position_pct": (-100, 200, "stängning i senaste swing-range (0 = swing-low, 100 = swing-high, under 50 = discount, över 50 = premium)"),
    "bullish_fvg_age_bars": (0, 500, "ljus sedan senaste ofyllda bullish fair value gap"),
    "bearish_fvg_age_bars": (0, 500, "ljus sedan senaste ofyllda bearish fair value gap"),
    "bullish_order_block_age_bars": (0, 500, "ljus sedan senaste respekterade bullish order block"),
    "bearish_order_block_age_bars": (0, 500, "ljus sedan senaste respekterade bearish order block"),
}
# MACD is in price units, so only its sign is comparable across symbols.
SIGN_ONLY_FEATURES: dict[str, str] = {
    "macd_histogram": "MACD-histogram (12/26/9), bara tecknet (> 0 eller < 0)",
    "macd": "MACD-linjen (12/26), bara tecknet (> 0 eller < 0)",
}
BOOLEAN_FEATURES: dict[str, str] = {
    "ema_200_warmup_complete": "minst 200 stängda ljus finns (EMA200 är klar)",
    "sma_200_warmup_complete": "minst 200 stängda ljus finns (SMA200 är klar)",
    "bollinger_breakout_up": "stängning över övre Bollinger-bandet",
    "bollinger_breakout_down": "stängning under nedre Bollinger-bandet",
    "higher_high": "nytt högre swing-high",
    "higher_low": "nytt högre swing-low",
    "lower_high": "nytt lägre swing-high",
    "lower_low": "nytt lägre swing-low",
    "atr_contraction": "volatiliteten (ATR) drar ihop sig",
    "atr_expansion": "volatiliteten (ATR) ökar",
    "liquidity_sweep_reclaim": "pris tog ut ett tidigare low och stängde tillbaka över",
    "breakout_retest_confirmation": "utbrott som testats om och höll",
    "market_structure_shift_bullish": "marknadsstrukturen vände uppåt",
    "market_structure_shift_bearish": "marknadsstrukturen vände nedåt",
    # Smart Money Concepts
    "price_in_bullish_fvg": "stängning inne i senaste ofyllda bullish fair value gap",
    "price_in_bearish_fvg": "stängning inne i senaste ofyllda bearish fair value gap",
    "price_in_bullish_order_block": "stängning inne i senaste respekterade bullish order block",
    "price_in_bearish_order_block": "stängning inne i senaste respekterade bearish order block",
    "in_discount": "stängning under equilibrium i senaste swing-range (discount)",
    "in_premium": "stängning över equilibrium i senaste swing-range (premium)",
}
ENUM_FEATURES: dict[str, tuple[tuple[str, ...], str]] = {
    "trend_direction": (("uptrend", "downtrend", "range", "mixed"), "trendriktning från swingstruktur"),
    "candle_direction": (("bullish", "bearish", "neutral"), "senaste ljusets riktning"),
    "rsi_divergence": (("bullish", "bearish", "none"), "RSI-divergens"),
    "fair_value_gap": (("bullish", "bearish", "none"), "fair value gap"),
    "break_of_structure": (("bullish", "bearish", "none"), "break of structure: första stängning förbi senaste swing i strukturens riktning (SMC)"),
    "change_of_character": (("bullish", "bearish", "none"), "change of character: första stängning förbi senaste swing mot strukturens riktning (SMC)"),
}
# Price levels: only compared with each other (close above EMA200 ...),
# never with a number, because a price level means nothing across symbols.
LEVEL_FEATURES: dict[str, str] = {
    "close_price": "senaste stängningspris",
    "ema_200": "EMA200",
    "sma_200": "SMA200",
    "ema_20": "EMA20",
    "ema_50": "EMA50",
    "bollinger_upper_20": "övre Bollinger-bandet (20, 2)",
    "bollinger_middle_20": "Bollinger-mitten (SMA20)",
    "bollinger_lower_20": "nedre Bollinger-bandet (20, 2)",
    "vwap_20": "VWAP över 20 ljus",
    "support_20": "lägsta low över 20 ljus",
    "resistance_20": "högsta high över 20 ljus",
    # Smart Money Concepts
    "structure_break_level": "swingen som bröts vid break of structure / change of character",
    "bullish_fvg_low": "nedre kant på senaste ofyllda bullish fair value gap",
    "bullish_fvg_high": "övre kant på senaste ofyllda bullish fair value gap",
    "bearish_fvg_low": "nedre kant på senaste ofyllda bearish fair value gap",
    "bearish_fvg_high": "övre kant på senaste ofyllda bearish fair value gap",
    "bullish_order_block_low": "nedre kant på senaste respekterade bullish order block",
    "bullish_order_block_high": "övre kant på senaste respekterade bullish order block",
    "bearish_order_block_low": "nedre kant på senaste respekterade bearish order block",
    "bearish_order_block_high": "övre kant på senaste respekterade bearish order block",
    "dealing_range_low": "senaste bekräftade swing-low (dealing range)",
    "dealing_range_high": "senaste bekräftade swing-high (dealing range)",
    "equilibrium": "mitten av senaste swing-range (50 %)",
}
# Owner decision 2026-10-28: Smart Money Concepts are a filter or a
# confirmation on top of the indicators we already use, never the engine.
# A proposal needs at least one non-SMC entry condition, has no more SMC
# entry conditions than non-SMC ones, and its exits are never SMC alone.
SMC_FEATURES = frozenset(SMC_FEATURE_KEYS)
SMC_ROLE = "filter_only"
MACD_PAIR = ("macd", "macd_signal")
COMPARISON_OPERATORS = ("gt", "gte", "lt", "lte")
NUMERIC_OPERATORS = ("gt", "gte", "lt", "lte", "between")

# Closed candles a feature needs before it is meaningful (the genome's
# research_history_candles covers all of them; EMA200 also gets an explicit
# warm-up rule).
WARMUP_BARS: dict[str, int] = {
    "ema_200": 200, "ema_200_distance_pct": 200, "ema_200_warmup_complete": 200,
    "sma_200": 200, "sma_200_distance_pct": 200, "sma_200_warmup_complete": 200,
    "ema_20": 20, "ema_50": 50, "ema_50_distance_pct": 50,
    "macd": 35, "macd_signal": 35, "macd_histogram": 35,
    "adx_14": 28, "plus_di_14": 15, "minus_di_14": 15,
    "volume_ratio_20": 21, "volatility_20_pct": 21,
    "rsi_14": 15, "rsi_7": 8, "rsi_9": 10,
    "rsi_10": 11, "rsi_12": 13, "momentum_10_pct": 11,
    # Smart Money Concepts: two confirmed swings (pivot radius 2) for the
    # structure and dealing-range features, three candles for a gap.
    "break_of_structure": 12, "change_of_character": 12, "structure_break_level": 12,
    "dealing_range_low": 12, "dealing_range_high": 12, "equilibrium": 12,
    "dealing_range_position_pct": 12, "in_discount": 12, "in_premium": 12,
    "bullish_fvg_low": 3, "bullish_fvg_high": 3, "bullish_fvg_age_bars": 3, "price_in_bullish_fvg": 3,
    "bearish_fvg_low": 3, "bearish_fvg_high": 3, "bearish_fvg_age_bars": 3, "price_in_bearish_fvg": 3,
    "bullish_order_block_low": 12, "bullish_order_block_high": 12,
    "bullish_order_block_age_bars": 12, "price_in_bullish_order_block": 12,
    "bearish_order_block_low": 12, "bearish_order_block_high": 12,
    "bearish_order_block_age_bars": 12, "price_in_bearish_order_block": 12,
}
DEFAULT_WARMUP_BARS = 40

COMPLEXITY = ("low", "medium", "high")
_NAME = re.compile(r"^[^\x00-\x1f<>{}]{3,80}$")
_SYMBOL = re.compile(r"^[A-Z0-9]{2,10}/[A-Z0-9]{2,10}$")
_CAPABILITY = re.compile(r"^[a-z][a-z0-9_]{2,47}$")
_EVIDENCE_REF = re.compile(r"^[A-Z]{1,3}[0-9]{1,4}$")
_PERCENT_CLAIM = re.compile(r"(-?\d+(?:[.,]\d+)?)\s?%")
_FORBIDDEN_KEYS = {"short", "leverage", "margin", "code", "python", "script"}


class StrategySpecError(ValueError):
    """The proposal is not a valid Strategy Lab spec (``code`` says why)."""

    def __init__(self, code: str, detail: str) -> None:
        super().__init__(f"{code}: {detail}")
        self.code = code
        self.detail = detail


def catalog() -> dict[str, Any]:
    """The indicator catalog and limits as the AI and the dashboard see them."""
    return {
        "spec_version": SPEC_VERSION,
        "direction": "long only (spot, no leverage, no short)",
        "timeframes_minutes": list(LAB_TIMEFRAMES),
        "numeric_features": {
            k: {"min": lo, "max": hi, "beskrivning": d}
            for k, (lo, hi, d) in NUMERIC_FEATURES.items()
        },
        "sign_only_features": dict(SIGN_ONLY_FEATURES),
        "boolean_features": dict(BOOLEAN_FEATURES),
        "enum_features": {k: {"values": list(v), "beskrivning": d} for k, (v, d) in ENUM_FEATURES.items()},
        "level_features_compare_only": dict(LEVEL_FEATURES),
        "comparison_pairs": "level vs level, or macd vs macd_signal",
        "smc_features": {
            "features": sorted(SMC_FEATURES),
            "role": SMC_ROLE,
            "regel": (
                "SMC är bara filter/bekräftelse: minst ett vanligt "
                "indikatorvillkor i entry_rules, aldrig fler SMC-villkor än "
                "vanliga, och exit_rules aldrig bara SMC"
            ),
        },
        "operators": {
            "numeric": list(NUMERIC_OPERATORS),
            "sign_only": ["gt", "lt"],
            "boolean": ["eq"],
            "enum": ["eq"],
            "comparison": list(COMPARISON_OPERATORS),
        },
        "risk": {
            "stop": "atr (atr_multiple 0.5-6 on the signal timeframe) or percent (0.3-15)",
            "take_profit_rr": "0.5-10 or null (null needs an atr stop)",
            "trailing_stop": "null or {atr_multiple 0.5-8, activation_r 0-5 or null}",
            "breakeven": "null or {trigger_r 0.2-5, offset_r 0 to below trigger_r}",
            "partial_exit": "null or {trigger_r 0.2-5, fraction 0.1-0.9}",
            "max_hold_hours": "1-2160",
        },
    }


def indicator_names() -> set[str]:
    return (
        set(NUMERIC_FEATURES) | set(SIGN_ONLY_FEATURES) | set(BOOLEAN_FEATURES)
        | set(ENUM_FEATURES) | set(LEVEL_FEATURES) | {"macd_signal"}
    )


def canonical_json(value: Any) -> str:
    return json.dumps(value, sort_keys=True, separators=(",", ":"), ensure_ascii=False, default=str)


def _sha(value: Any) -> str:
    return sha256(canonical_json(value).encode("utf-8")).hexdigest()


def _text(value: Any, field: str, *, max_len: int, required: bool = True) -> str | None:
    if value is None or (isinstance(value, str) and not value.strip()):
        if required:
            raise StrategySpecError("missing_field", field)
        return None
    if not isinstance(value, str):
        raise StrategySpecError("invalid_field", f"{field} must be text")
    text = " ".join(value.split())
    if len(text) > max_len:
        raise StrategySpecError("field_too_long", f"{field} is longer than {max_len}")
    return text


def _text_list(value: Any, field: str, *, max_items: int = 6, max_len: int = 200) -> list[str]:
    if value is None:
        return []
    if not isinstance(value, list):
        raise StrategySpecError("invalid_field", f"{field} must be a list")
    out = [_text(v, field, max_len=max_len) for v in value[:max_items]]
    return [v for v in out if v]


def _number(value: Any, field: str, lo: float, hi: float) -> float:
    if isinstance(value, bool) or not isinstance(value, (int, float, str)):
        raise StrategySpecError("invalid_number", f"{field} must be a number")
    try:
        number = float(str(value).replace(",", "."))
    except ValueError as exc:
        raise StrategySpecError("invalid_number", f"{field} must be a number") from exc
    if not math.isfinite(number) or not lo <= number <= hi:
        raise StrategySpecError("out_of_range", f"{field} must be between {lo} and {hi}")
    # Fixed precision keeps fingerprints stable (0.30000000000000004).
    return float(Decimal(str(number)).quantize(Decimal("0.0001")).normalize())


def _rule_timeframe(value: Any, field: str) -> str | int:
    if value in (None, "signal"):
        return "signal"
    if isinstance(value, bool):
        raise StrategySpecError("invalid_timeframe", field)
    try:
        minutes = int(value)
    except (TypeError, ValueError) as exc:
        raise StrategySpecError("invalid_timeframe", f"{field}: {value!r}") from exc
    if minutes not in LAB_TIMEFRAMES:
        raise StrategySpecError("invalid_timeframe", f"{field}: {minutes} is not a research timeframe")
    return minutes


def normalize_rule(raw: Any, field: str, *, declared: set[str]) -> dict[str, Any]:
    """One condition: a feature with an operator and a value, or two
    features compared (``compare_to``). ``declared`` are new capabilities
    the proposal asks for; a rule on one of them is kept as unresolved."""
    if not isinstance(raw, dict):
        raise StrategySpecError("invalid_rule", f"{field} must be an object")
    feature = str(raw.get("feature") or "").strip().lower()
    operator = str(raw.get("operator") or "").strip().lower()
    timeframe = _rule_timeframe(raw.get("timeframe"), f"{field}.timeframe")
    compare_to = raw.get("compare_to")
    if compare_to is not None:
        other = str(compare_to).strip().lower()
        pair_ok = (
            feature in LEVEL_FEATURES and other in LEVEL_FEATURES and feature != other
        ) or {feature, other} == set(MACD_PAIR)
        if not pair_ok:
            raise StrategySpecError(
                "invalid_comparison", f"{field}: {feature} vs {other} is not an allowed pair"
            )
        if operator not in COMPARISON_OPERATORS:
            raise StrategySpecError("invalid_operator", f"{field}: {operator} for a comparison")
        return {"feature": feature, "operator": operator, "compare_to": other, "timeframe": timeframe}
    value = raw.get("value")
    if feature in NUMERIC_FEATURES:
        lo, hi, _ = NUMERIC_FEATURES[feature]
        if operator not in NUMERIC_OPERATORS:
            raise StrategySpecError("invalid_operator", f"{field}: {operator} for {feature}")
        if operator == "between":
            if not isinstance(value, list) or len(value) != 2:
                raise StrategySpecError("invalid_value", f"{field}: between needs [low, high]")
            low, high = sorted(_number(v, f"{field}.value", lo, hi) for v in value)
            if low == high:
                raise StrategySpecError("invalid_value", f"{field}: between needs low < high")
            normalized: Any = [low, high]
        else:
            normalized = _number(value, f"{field}.value", lo, hi)
    elif feature in SIGN_ONLY_FEATURES:
        if operator not in ("gt", "lt") or _number(value, f"{field}.value", -1e9, 1e9) != 0:
            raise StrategySpecError("invalid_value", f"{field}: {feature} only supports > 0 or < 0")
        normalized = 0
    elif feature in BOOLEAN_FEATURES:
        if operator != "eq" or not isinstance(value, bool):
            raise StrategySpecError("invalid_value", f"{field}: {feature} needs eq true/false")
        normalized = value
    elif feature in ENUM_FEATURES:
        values = ENUM_FEATURES[feature][0]
        if operator != "eq" or str(value).lower() not in values:
            raise StrategySpecError("invalid_value", f"{field}: {feature} needs eq one of {', '.join(values)}")
        normalized = str(value).lower()
    elif feature in LEVEL_FEATURES or feature == "macd_signal":
        raise StrategySpecError(
            "invalid_rule", f"{field}: {feature} is a price level; compare it with compare_to"
        )
    elif feature in declared:
        # A capability the system does not have yet: kept as written, the
        # build stops at the Capability Center instead of running it.
        if operator not in NUMERIC_OPERATORS + ("eq",):
            raise StrategySpecError("invalid_operator", f"{field}: {operator}")
        if isinstance(value, (dict, list)) and operator != "between":
            raise StrategySpecError("invalid_value", f"{field}: value")
        return {
            "feature": feature, "operator": operator, "value": value,
            "timeframe": timeframe, "unresolved": True,
        }
    else:
        raise StrategySpecError(
            "unknown_feature",
            f"{field}: {feature or 'missing'} is neither in the catalog nor a declared new capability",
        )
    return {"feature": feature, "operator": operator, "value": normalized, "timeframe": timeframe}


def normalize_risk(raw: Any) -> dict[str, Any]:
    if not isinstance(raw, dict):
        raise StrategySpecError("missing_field", "risk")
    stop = raw.get("stop")
    if not isinstance(stop, dict):
        raise StrategySpecError("missing_field", "risk.stop")
    kind = str(stop.get("type") or "").lower()
    if kind == "atr":
        norm_stop: dict[str, Any] = {"type": "atr", "atr_multiple": _number(stop.get("atr_multiple"), "risk.stop.atr_multiple", 0.5, 6)}
    elif kind == "percent":
        norm_stop = {"type": "percent", "percent": _number(stop.get("percent"), "risk.stop.percent", 0.3, 15)}
    else:
        raise StrategySpecError("invalid_stop", "risk.stop.type must be atr or percent")
    rr_raw = raw.get("take_profit_rr")
    take_profit_rr = None if rr_raw is None else _number(rr_raw, "risk.take_profit_rr", 0.5, 10)
    if take_profit_rr is None and kind == "percent":
        raise StrategySpecError("invalid_stop", "a percent stop needs take_profit_rr")
    out: dict[str, Any] = {
        "stop": norm_stop,
        "take_profit_rr": take_profit_rr,
        "max_hold_hours": int(_number(raw.get("max_hold_hours"), "risk.max_hold_hours", 1, 2160)),
        "trailing_stop": None,
        "breakeven": None,
        "partial_exit": None,
    }
    trail = raw.get("trailing_stop")
    if trail is not None:
        if not isinstance(trail, dict):
            raise StrategySpecError("invalid_field", "risk.trailing_stop")
        activation = trail.get("activation_r")
        out["trailing_stop"] = {
            "atr_multiple": _number(trail.get("atr_multiple"), "risk.trailing_stop.atr_multiple", 0.5, 8),
            "activation_r": None if activation in (None, 0) else _number(activation, "risk.trailing_stop.activation_r", 0.1, 5),
        }
    breakeven = raw.get("breakeven")
    if breakeven is not None:
        if not isinstance(breakeven, dict):
            raise StrategySpecError("invalid_field", "risk.breakeven")
        trigger = _number(breakeven.get("trigger_r"), "risk.breakeven.trigger_r", 0.2, 5)
        offset = _number(breakeven.get("offset_r") or 0, "risk.breakeven.offset_r", 0, 5)
        if offset >= trigger:
            raise StrategySpecError("out_of_range", "risk.breakeven.offset_r must be below trigger_r")
        out["breakeven"] = {"trigger_r": trigger, "offset_r": offset}
    partial = raw.get("partial_exit")
    if partial is not None:
        if not isinstance(partial, dict):
            raise StrategySpecError("invalid_field", "risk.partial_exit")
        out["partial_exit"] = {
            "trigger_r": _number(partial.get("trigger_r"), "risk.partial_exit.trigger_r", 0.2, 5),
            "fraction": _number(partial.get("fraction"), "risk.partial_exit.fraction", 0.1, 0.9),
        }
    return out


def _evidence_refs(raw: Any, field: str, known: set[str]) -> list[dict[str, str]]:
    if raw is None:
        return []
    if not isinstance(raw, list):
        raise StrategySpecError("invalid_field", f"{field} must be a list")
    refs = []
    for item in raw[:8]:
        if not isinstance(item, dict):
            continue
        ref = str(item.get("ref") or "").strip().upper()
        note = _text(item.get("note"), f"{field}.note", max_len=300, required=False)
        # A reference the AI was not shown is dropped, never trusted.
        if _EVIDENCE_REF.match(ref) and ref in known:
            refs.append({"ref": ref, "note": note or ""})
    return refs


def _numbers_in(text: str) -> list[float]:
    found = []
    for raw in re.findall(r"-?\d+(?:[.,]\d+)?", text):
        try:
            found.append(float(raw.replace(",", ".")))
        except ValueError:
            continue
    return found


def unsupported_percent_claims(texts: list[str], evidence_numbers: list[float]) -> list[str]:
    """Percent figures in the AI's prose that are not in the evidence it was
    given (an invented backtest or return figure makes the proposal
    invalid)."""
    bad = []
    for text in texts:
        for match in _PERCENT_CLAIM.finditer(text or ""):
            value = abs(float(match.group(1).replace(",", ".")))
            if not any(
                abs(value - abs(n)) <= max(0.051, abs(n) * 0.01) for n in evidence_numbers
            ):
                bad.append(match.group(0))
    return bad


def _forbidden(raw: dict[str, Any]) -> str | None:
    direction = str(raw.get("direction") or "long").strip().lower()
    if direction != "long":
        return f"direction {direction}"
    for key in raw:
        if str(key).lower() in _FORBIDDEN_KEYS:
            return f"field {key}"
    return None


def normalize_proposal(
    raw: Any,
    *,
    universe: dict[str, list[int]],
    evidence_refs: set[str],
    evidence_numbers: list[float] | None = None,
    thesis_context: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """A validated, normalized proposal or StrategySpecError.

    ``universe`` maps each testable symbol to its testable timeframes (the
    discovery data check); a proposal may only use those combinations, and
    a timeframe must be testable on at least one of its symbols.

    With ``thesis_context`` (what discovery retrieved: ``refs``, ``focuses``,
    ``contradictions``, ``numbers``) the proposal must carry a valid trading
    thesis and every cited id must exist (``strategy_lab_thesis``); the
    result then also has ``thesis``, ``focus`` and ``knowledge_refs``.
    Without it (proposals stored before the thesis) the old rules apply.
    """
    if not isinstance(raw, dict):
        raise StrategySpecError("invalid_proposal", "a proposal must be an object")
    if thesis_context is not None:
        from app.services.strategy_lab_thesis import check_cited_refs

        # Fabricated or unknown references reject the whole proposal.
        check_cited_refs(raw, thesis_context["refs"])
    forbidden = _forbidden(raw)
    if forbidden:
        raise StrategySpecError(
            "outside_trading_model",
            f"{forbidden}: research strategies are long-only spot without leverage",
        )
    name = _text(raw.get("name"), "name", max_len=80)
    if not _NAME.match(name):
        raise StrategySpecError("invalid_field", "name")
    symbols_raw = raw.get("symbols")
    if not isinstance(symbols_raw, list) or not symbols_raw:
        raise StrategySpecError("missing_field", "symbols")
    symbols = sorted({str(s).strip().upper() for s in symbols_raw})
    if len(symbols) > MAX_SYMBOLS or not all(_SYMBOL.match(s) for s in symbols):
        raise StrategySpecError("invalid_symbols", ", ".join(symbols))
    outside = [s for s in symbols if s not in universe]
    if outside:
        raise StrategySpecError("untestable_symbol", ", ".join(outside))
    tf_raw = raw.get("timeframes")
    if not isinstance(tf_raw, list) or not tf_raw:
        raise StrategySpecError("missing_field", "timeframes")
    try:
        timeframes = sorted({int(t) for t in tf_raw if not isinstance(t, bool)})
    except (TypeError, ValueError) as exc:
        raise StrategySpecError("invalid_timeframe", str(tf_raw)) from exc
    if not timeframes or len(timeframes) > MAX_TIMEFRAMES or any(t not in LAB_TIMEFRAMES for t in timeframes):
        raise StrategySpecError("invalid_timeframe", str(tf_raw))
    for tf in timeframes:
        if not any(tf in universe[s] for s in symbols):
            raise StrategySpecError("untestable_timeframe", f"{tf}m has no testable data for {', '.join(symbols)}")

    capabilities = []
    for item in (raw.get("new_capabilities") or [])[:MAX_NEW_CAPABILITIES]:
        if not isinstance(item, dict):
            continue
        key = str(item.get("name") or "").strip().lower()
        if not _CAPABILITY.match(key) or key in indicator_names():
            raise StrategySpecError("invalid_capability", key or "missing name")
        capabilities.append({
            "name": key,
            "description": _text(item.get("description"), "new_capabilities.description", max_len=400),
            "why": _text(item.get("why"), "new_capabilities.why", max_len=400, required=False) or "",
        })
    declared = {c["name"] for c in capabilities}

    entry_raw = raw.get("entry_rules")
    if not isinstance(entry_raw, list) or not 1 <= len(entry_raw) <= MAX_ENTRY_RULES:
        raise StrategySpecError("invalid_rules", f"entry_rules needs 1-{MAX_ENTRY_RULES} conditions")
    exit_raw = raw.get("exit_rules") or []
    if not isinstance(exit_raw, list) or len(exit_raw) > MAX_EXIT_RULES:
        raise StrategySpecError("invalid_rules", f"exit_rules takes at most {MAX_EXIT_RULES} conditions")
    entry = [normalize_rule(r, f"entry_rules[{i}]", declared=declared) for i, r in enumerate(entry_raw)]
    exits = [normalize_rule(r, f"exit_rules[{i}]", declared=declared) for i, r in enumerate(exit_raw)]
    for rule in entry + exits:
        tf = rule["timeframe"]
        # A number equal to a one-timeframe strategy's own timeframe is that
        # timeframe ("signal"), so the same rule has the same fingerprint.
        if tf != "signal" and timeframes == [tf]:
            rule["timeframe"] = "signal"
            continue
        # A confirmation timeframe must be higher than every strategy
        # timeframe, so one rule never means two things.
        if tf != "signal" and tf <= max(timeframes):
            raise StrategySpecError(
                "invalid_timeframe",
                f"{rule['feature']} on {tf}m is not above the strategy timeframes "
                "(use \"signal\" for the strategy's own timeframe)",
            )
    if len({canonical_json(r) for r in entry}) != len(entry):
        raise StrategySpecError("invalid_rules", "duplicate entry condition")
    smc_role_error = smc_filter_violation(entry, exits)
    if smc_role_error:
        raise StrategySpecError("smc_not_a_filter", smc_role_error)
    used = {r["feature"] for r in entry + exits} | {r["compare_to"] for r in entry + exits if r.get("compare_to")}
    unused = declared - used
    if unused:
        raise StrategySpecError("invalid_capability", f"declared but unused: {', '.join(sorted(unused))}")

    risk = normalize_risk(raw.get("risk"))
    conditions = raw.get("market_conditions") if isinstance(raw.get("market_conditions"), dict) else {}
    supporting = _evidence_refs(raw.get("supporting_evidence"), "supporting_evidence", evidence_refs)
    if not supporting:
        raise StrategySpecError(
            "no_supporting_evidence",
            "a proposal must cite at least one item of the evidence it was given",
        )
    summary = _text(raw.get("summary"), "summary", max_len=700)
    why = _text(raw.get("why"), "why", max_len=1400)
    risk_text = _text(raw.get("risk_management"), "risk_management", max_len=500, required=False)
    revisit = None
    if isinstance(raw.get("revisit"), dict):
        revisit = {
            "ref": str(raw["revisit"].get("ref") or "").strip(),
            "what_changed": _text(raw["revisit"].get("what_changed"), "revisit.what_changed", max_len=600, required=False) or "",
        }
    if evidence_numbers is not None:
        claims = unsupported_percent_claims(
            [summary, why, risk_text or "", (revisit or {}).get("what_changed", "")]
            + [e["note"] for e in supporting],
            evidence_numbers,
        )
        if claims:
            raise StrategySpecError(
                "unsupported_numeric_claim",
                "figures not in the evidence: " + ", ".join(claims[:4]),
            )
    complexity = str(raw.get("complexity") or "low").strip().lower()
    if complexity not in COMPLEXITY:
        complexity = "medium"
    spec = {
        "version": SPEC_VERSION,
        "direction": "long",
        "symbols": symbols,
        "timeframes": timeframes,
        "entry_rules": entry,
        "exit_rules": exits,
        "risk": risk,
        "new_capabilities": capabilities,
    }
    out = {
        "name": name,
        "summary": summary,
        "why": why,
        "risk_management": risk_text,
        "market_conditions": {
            "intended": _text_list(conditions.get("intended"), "market_conditions.intended"),
            "risky": _text_list(conditions.get("risky"), "market_conditions.risky"),
        },
        "supporting_evidence": supporting,
        "contradicting_evidence": _evidence_refs(raw.get("contradicting_evidence"), "contradicting_evidence", evidence_refs),
        "revisit": revisit,
        "complexity": complexity,
        "spec": spec,
        "indicators": indicators_of(spec),
        "spec_fingerprint": spec_fingerprint(spec),
        "logic_fingerprint": logic_fingerprint(spec),
        "thesis": None,
        "focus": None,
        "knowledge_refs": [],
    }
    if thesis_context is not None:
        from app.services.strategy_lab_thesis import normalize_thesis

        out.update(normalize_thesis(raw, normalized=out, context=thesis_context))
    return out


def is_smc_rule(rule: dict[str, Any]) -> bool:
    return rule.get("feature") in SMC_FEATURES or rule.get("compare_to") in SMC_FEATURES


def smc_filter_violation(
    entry: list[dict[str, Any]], exits: list[dict[str, Any]]
) -> str | None:
    """Why SMC is used as more than a filter (owner decision 2026-10-28),
    or None."""
    smc_entry = sum(1 for rule in entry if is_smc_rule(rule))
    base_entry = len(entry) - smc_entry
    if smc_entry and base_entry == 0:
        return "entry_rules need at least one non-SMC indicator condition; SMC only filters it"
    if smc_entry > base_entry:
        return f"{smc_entry} SMC entry conditions but only {base_entry} non-SMC ones"
    if exits and all(is_smc_rule(rule) for rule in exits):
        return "exit_rules may not consist of SMC conditions alone"
    return None


def indicators_of(spec: dict[str, Any]) -> list[str]:
    names: set[str] = set()
    for rule in spec.get("entry_rules", []) + spec.get("exit_rules", []):
        names.add(rule["feature"])
        if rule.get("compare_to"):
            names.add(rule["compare_to"])
    stop = (spec.get("risk") or {}).get("stop") or {}
    if stop.get("type") == "atr" or (spec.get("risk") or {}).get("trailing_stop"):
        names.add("atr_14")
    return sorted(names)


def _rule_key(rule: dict[str, Any]) -> dict[str, Any]:
    return {k: rule[k] for k in sorted(rule) if k != "unresolved"}


def spec_fingerprint(spec: dict[str, Any]) -> str:
    """The exact strategy: rules, risk, symbols and timeframes."""
    return _sha({
        "version": spec["version"],
        "symbols": spec["symbols"],
        "timeframes": spec["timeframes"],
        "entry": sorted(canonical_json(_rule_key(r)) for r in spec["entry_rules"]),
        "exit": sorted(canonical_json(_rule_key(r)) for r in spec["exit_rules"]),
        "risk": spec["risk"],
    })


def logic_fingerprint(spec: dict[str, Any]) -> str:
    """The idea: the same rules and risk on any symbols or timeframes."""
    return _sha({
        "entry": sorted(canonical_json(_rule_key(r)) for r in spec["entry_rules"]),
        "exit": sorted(canonical_json(_rule_key(r)) for r in spec["exit_rules"]),
        "risk": spec["risk"],
    })


def rule_signature(rules: list[dict[str, Any]]) -> set[str]:
    """Feature/operator pairs, for the near-duplicate (similarity) check.
    Works on lab specs and on compiled research_rule_spec_v1 rules."""
    out = set()
    for rule in rules or []:
        if not isinstance(rule, dict):
            continue
        feature = str(rule.get("feature") or "")
        other = rule.get("compare_to")
        out.add(f"{feature}:{rule.get('operator')}" + (f":{other}" if other else ""))
    return out


def similarity(a: set[str], b: set[str]) -> float:
    if not a or not b:
        return 0.0
    return len(a & b) / len(a | b)


def timeframe_label(minutes: int) -> str:
    if minutes % 1440 == 0:
        return f"{minutes // 1440}d"
    if minutes % 60 == 0:
        return f"{minutes // 60}h"
    return f"{minutes}m"


def lineage_for(proposal_id: str) -> str:
    return LINEAGE_PREFIX + str(proposal_id).replace("-", "")[:12]


def spec_version_for(version: int, timeframe: int) -> str:
    return f"v{int(version)}-{timeframe_label(timeframe)}"


def _comparison_key(rule: dict[str, Any]) -> str:
    return f"lab_{rule['feature']}_{rule['operator']}_{rule['compare_to']}"


def _comparison_adapter(rule: dict[str, Any]) -> dict[str, Any]:
    key = _comparison_key(rule)
    return {
        "feature_key": key,
        "mode": "derived_expression",
        "value_type": "boolean",
        "expression": {
            "op": rule["operator"],
            "args": [{"field": rule["feature"]}, {"field": rule["compare_to"]}],
        },
        "primitive_features": [rule["feature"], rule["compare_to"]],
    }


def _compile_rule(rule: dict[str, Any], signal: int, adapters: dict[str, Any]) -> dict[str, Any]:
    tf = signal if rule["timeframe"] == "signal" else int(rule["timeframe"])
    if rule.get("compare_to"):
        adapters[_comparison_key(rule)] = _comparison_adapter(rule)
        return {"timeframe_minutes": tf, "feature": _comparison_key(rule), "operator": "eq", "value": True}
    return {"timeframe_minutes": tf, "feature": rule["feature"], "operator": rule["operator"], "value": rule["value"]}


def compile_genome(spec: dict[str, Any], *, timeframe: int, lineage: str) -> dict[str, Any]:
    """The frozen research_rule_spec_v1 genome for one timeframe."""
    if timeframe not in spec["timeframes"]:
        raise StrategySpecError("invalid_timeframe", f"{timeframe} is not a timeframe of this spec")
    adapters: dict[str, Any] = {}
    entry = [_compile_rule(r, timeframe, adapters) for r in spec["entry_rules"] if not r.get("unresolved")]
    exits = [_compile_rule(r, timeframe, adapters) for r in spec["exit_rules"] if not r.get("unresolved")]
    unresolved = [r["feature"] for r in spec["entry_rules"] + spec["exit_rules"] if r.get("unresolved")]
    # EMA200 and SMA200 only mean something after 200 closed candles:
    # require the warm-up on every timeframe a rule reads either from.
    for prefix in ("ema_200", "sma_200"):
        frames = sorted({
            r["timeframe_minutes"] for r in entry + exits
            if r["feature"].startswith(prefix)
            or any(f.startswith(prefix) for f in (adapters.get(r["feature"]) or {}).get("primitive_features", []))
        })
        for tf in frames:
            warm = {"timeframe_minutes": tf, "feature": f"{prefix}_warmup_complete", "operator": "eq", "value": True}
            if warm not in entry:
                entry.append(warm)
    risk = spec["risk"]
    stop = risk["stop"]
    genome: dict[str, Any] = {
        "lineage": lineage,
        "strategy_type": "research_rule_spec_v1",
        "research_only": True,
        "trading_style": "swing",
        "research_history_candles": RESEARCH_HISTORY_CANDLES,
        "research_max_hold_minutes": int(risk["max_hold_hours"]) * 60,
        **RESEARCH_SIZING,
        "cooldown_minutes": int(timeframe),
        "stop_loss_pct": (
            round(stop["percent"] / 100, 6) if stop["type"] == "percent" else DEFAULT_STOP_LOSS_PCT
        ),
        "take_profit_rr": (
            risk["take_profit_rr"] if risk["take_profit_rr"] is not None else DEFAULT_TAKE_PROFIT_RR
        ),
    }
    if timeframe < 15:
        # Decide on every closed signal candle (the runtime poll is 15 min).
        genome["research_evaluation_interval_minutes"] = int(timeframe)
    if stop["type"] == "atr":
        genome["research_entry_risk"] = {
            "policy_version": "atr-entry-risk-v1",
            "atr_timeframe_minutes": int(timeframe),
            "atr_multiple": stop["atr_multiple"],
            "take_profit_rr": risk["take_profit_rr"],
        }
    exit_policy: dict[str, Any] = {"policy_version": "research-exit-policy-v2"}
    if risk.get("trailing_stop"):
        trail = {"atr_multiple": risk["trailing_stop"]["atr_multiple"], "atr_timeframe": int(timeframe)}
        if risk["trailing_stop"].get("activation_r"):
            trail["activation_r"] = risk["trailing_stop"]["activation_r"]
        exit_policy["atr_trail"] = trail
    if risk.get("breakeven"):
        exit_policy["breakeven"] = dict(risk["breakeven"])
    if risk.get("partial_exit"):
        exit_policy["partial_exit"] = dict(risk["partial_exit"])
    if len(exit_policy) > 1:
        genome["research_exit_policy"] = exit_policy
    genome["rule_spec"] = {
        "version": "research_rule_spec_v1",
        "direction": "long",
        "trading_style": "swing",
        "entry_logic": "all",
        "exit_logic": "any",
        "entry_rules": entry,
        "exit_rules": exits,
        "risk_rules": {},
        "required_features": sorted(set(unresolved)),
        "unresolved_rules": {"entry_rules": [], "exit_rules": []},
        "feature_specs": [
            {"feature_key": c["name"], "description": c["description"]}
            for c in spec.get("new_capabilities") or []
        ],
        "feature_adapters": adapters,
    }
    return genome


def check_genome(genome: dict[str, Any]) -> list[str]:
    """The deterministic blockers candidate validation would hit, run before
    a strategy is called built ([] when it can run)."""
    from app.services.research_rules import entry_rule_contradictions
    from app.services.research_feature_builder import verify_feature_spec
    from app.services.strategy_registry import (
        normalize_research_entry_risk,
        normalize_research_exit_policy,
        required_timeframes_for_genome,
        research_history_candles_for_genome,
        research_max_hold_minutes_for_genome,
    )

    problems: list[str] = []
    rule_spec = genome.get("rule_spec") or {}
    if rule_spec.get("required_features"):
        problems.append("missing_capability:" + ",".join(rule_spec["required_features"]))
    if entry_rule_contradictions(rule_spec.get("entry_rules") or []):
        problems.append("contradictory_entry_rules")
    for key, adapter in (rule_spec.get("feature_adapters") or {}).items():
        verification = verify_feature_spec(adapter).get("verification") or {}
        if not verification.get("auto_implementable"):
            problems.append(f"feature_adapter_not_verified:{key}")
    def entry_risk() -> None:
        if genome.get("research_entry_risk") is not None:
            normalize_research_entry_risk(genome["research_entry_risk"])

    def exit_policy() -> None:
        if genome.get("research_exit_policy") is not None:
            normalize_research_exit_policy(genome["research_exit_policy"])

    def timeframes() -> None:
        if not required_timeframes_for_genome(genome):
            raise ValueError("no rule timeframe")

    checks = (
        ("research_entry_risk", entry_risk),
        ("research_exit_policy", exit_policy),
        ("research_history_candles", lambda: research_history_candles_for_genome(genome, default=120)),
        ("research_max_hold_minutes", lambda: research_max_hold_minutes_for_genome(genome, default=4320)),
        ("required_timeframes", timeframes),
    )
    for name, check in checks:
        try:
            check()
        except (ValueError, TypeError) as exc:
            problems.append(f"invalid_{name}:{exc}"[:200])
    return problems


def compile_candidates(
    proposal: dict[str, Any],
    *,
    version: int = 1,
) -> list[dict[str, Any]]:
    """One frozen research candidate per timeframe, in the shape the step 5b
    runners use (``label``, ``id``, ``fingerprint``, ``genome`` ...). The id
    and fingerprint are deterministic: building the same approved proposal
    again yields the same candidates (idempotent)."""
    spec = proposal["spec"]
    proposal_id = str(proposal["id"])
    lineage = lineage_for(proposal_id)
    out = []
    for timeframe in spec["timeframes"]:
        genome = compile_genome(spec, timeframe=timeframe, lineage=lineage)
        spec_version = spec_version_for(version, timeframe)
        design_version = f"{DESIGN_VERSION_PREFIX}-{spec_version}"
        provenance = {
            "origin": CANDIDATE_ORIGIN,
            "created_by": "strategy-lab-builder-v1",
            "spec_version": design_version,
            "strategy_lab_spec_version": SPEC_VERSION,
            "strategy_lab_proposal_id": proposal_id,
            "spec_fingerprint": proposal["spec_fingerprint"],
            "discovery_run_id": str(proposal.get("discovery_run_id") or "") or None,
            "hypothesis_source": "strategy_lab_ai_discovery",
            "ai_provider": proposal.get("provider"),
            "ai_model": proposal.get("model"),
            "known_simplifications": {
                "direction": "long only (research_rule_spec_v1)",
                "sizing": "fixed Strategy Lab research sizing (strategy_lab_spec.RESEARCH_SIZING)",
                "fills": "entries and rule exits fill at the decision candle's close plus slippage",
            },
        }
        fingerprint = _sha({"spec_version": design_version, "genome": genome, "provenance": provenance})
        out.append({
            "label": "A",
            "timeframe_minutes": timeframe,
            "spec_version": spec_version,
            "design_version": design_version,
            "id": uuid5(NAMESPACE_URL, "tradingcenter:strategy-lab-candidate:" + fingerprint),
            "fingerprint": fingerprint,
            "title": f"{proposal['name']} ({timeframe_label(timeframe)})",
            "strategy_type": "research_rule_spec_v1",
            "lineage": lineage,
            "hypothesis": {
                "statement": proposal.get("summary") or proposal["name"],
                "direction": "long",
                "trading_style": "swing",
                "status": "untested_hypothesis",
                "uncertainties": list((proposal.get("market_conditions") or {}).get("risky") or []),
            },
            "evidence": {
                "origin": CANDIDATE_ORIGIN,
                "provenance": provenance,
                "manual_design_fingerprint": fingerprint,
                "design_version": design_version,
                "supporting_evidence": proposal.get("supporting_evidence") or [],
                "contradicting_evidence": proposal.get("contradicting_evidence") or [],
            },
            "genome": genome,
        })
    return out


__all__ = [
    "CANDIDATE_ORIGIN",
    "DESIGN_VERSION_PREFIX",
    "LAB_TIMEFRAMES",
    "LINEAGE_PREFIX",
    "SPEC_VERSION",
    "StrategySpecError",
    "catalog",
    "check_genome",
    "compile_candidates",
    "compile_genome",
    "indicators_of",
    "lineage_for",
    "logic_fingerprint",
    "normalize_proposal",
    "rule_signature",
    "similarity",
    "spec_fingerprint",
    "spec_version_for",
    "timeframe_label",
    "unsupported_percent_claims",
]
