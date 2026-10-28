"""Three frozen 1h trend candidates plus a separate A-only 4h port.

A: RSI(14) 20/80 guard + EMA20/50 + distance to pivot resistance.
B: RSI + EMA20/50 + ADX/+DI/-DI + relative volume.
C: combination of A and B plus a closed-4h EMA200 regime gate.

All original 1h candidates share the SAME 1h ATR entry stop, trailing exit, risk sizing,
cost model and validation path. This is a controlled entry-filter comparison,
not evidence of a profitable strategy. The 4h A version preserves all
thresholds, sizing and exit multiples on 4h candles. No PAPER/LIVE authority.
"""

from __future__ import annotations

import argparse
import asyncio
import importlib.util
import json
from copy import deepcopy
from pathlib import Path
from typing import Any
from uuid import NAMESPACE_URL, uuid5

from app.services.knowledge_bank import canonical_fingerprint

_STEP5B_PATH = Path(__file__).with_name("run_breakout_trend_candidates.py")
_spec = importlib.util.spec_from_file_location("run_breakout_trend_candidates", _STEP5B_PATH)
step5b = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(step5b)

SPEC_VERSION = "multi-factor-trend-candidates-v1"
FOUR_HOUR_SPEC_VERSION = "multi-factor-trend-candidates-v2"
ISOLATED_SPEC_VERSION = "multi-factor-trend-candidates-v3"
V1_1_SPEC_VERSION = "multi-factor-trend-candidates-v4"
V1_2_SPEC_VERSION = "multi-factor-trend-candidates-v5"
SMC_FILTER_SPEC_VERSION = "multi-factor-trend-candidates-v6"
SPEC_VERSIONS = {
    SPEC_VERSION: {"frozen": True},
    FOUR_HOUR_SPEC_VERSION: {"frozen": True},
    ISOLATED_SPEC_VERSION: {"frozen": True},
    V1_1_SPEC_VERSION: {"frozen": True},
    V1_2_SPEC_VERSION: {"frozen": True},
    SMC_FILTER_SPEC_VERSION: {"frozen": True},
}
RISK_LINEAGE = "macro-swing"
SIGNAL_INTERVAL = 60
REGIME_INTERVAL = 240
RSI_OVERBOUGHT = 80
RSI_OVERSOLD = 20
VARIANTS = ("A", "B", "C")
RISK_OVERRIDES = {
    "risk_per_trade_pct": 0.01,
    "entry_cash_pct": 0.5,
    "max_position_pct": 0.5,
}
ENTRY_RISK = {
    "policy_version": "atr-entry-risk-v1",
    "atr_timeframe_minutes": SIGNAL_INTERVAL,
    "atr_multiple": 2.5,
    "take_profit_rr": None,
}
EXIT_POLICY = {
    "policy_version": "research-exit-policy-v2",
    "atr_trail": {
        "atr_multiple": 3.0,
        "atr_timeframe": SIGNAL_INTERVAL,
        "activation_r": 1.0,
    },
}
MAX_HOLD_MINUTES = 30 * 24 * 60


def _rule(frame: int, feature: str, op: str, value: Any) -> dict[str, Any]:
    return {
        "timeframe_minutes": frame,
        "feature": feature,
        "operator": op,
        "value": value,
    }


def _field(key: str) -> dict[str, str]:
    return {"field": key}


def _op(name: str, *args: dict[str, Any]) -> dict[str, Any]:
    return {"op": name, "args": list(args)}


def _derived(key: str, expression: dict[str, Any], primitives: list[str]) -> dict[str, Any]:
    return {
        "feature_key": key,
        "mode": "derived_expression",
        "value_type": "boolean",
        "expression": expression,
        "primitive_features": primitives,
    }


def adapters() -> dict[str, Any]:
    # Two cross-indicator comparisons. No numeric constants in derived DSL:
    # resistance distance / ATR comes straight from Quant snapshots.
    return {
        "mft_ema_bullish_60": _derived(
            "mft_ema_bullish_60",
            _op(
                "and",
                _op("gt", _field("ema_20"), _field("ema_50")),
                _op("gt", _field("close_price"), _field("ema_20")),
            ),
            ["ema_20", "ema_50", "close_price"],
        ),
        "mft_plus_di_dominant_60": _derived(
            "mft_plus_di_dominant_60",
            _op("gt", _field("plus_di_14"), _field("minus_di_14")),
            ["plus_di_14", "minus_di_14"],
        ),
    }

def entry_rules(label: str) -> list[dict[str, Any]]:
    if label not in VARIANTS:
        raise ValueError(f"unknown multi-factor variant {label}")
    rules = [
        # First rule determines signal timeframe in the existing Test-Robot.
        _rule(SIGNAL_INTERVAL, "rsi_14", "gt", RSI_OVERSOLD),
        _rule(SIGNAL_INTERVAL, "rsi_14", "lt", RSI_OVERBOUGHT),
        _rule(SIGNAL_INTERVAL, "mft_ema_bullish_60", "eq", True),
    ]
    if label == "A":
        rules.append(_rule(SIGNAL_INTERVAL, "nearest_resistance_distance_atr", "gte", 2.0))
    if label in {"B", "C"}:
        rules.extend([
            _rule(SIGNAL_INTERVAL, "adx_14", "gt", 22),
            _rule(SIGNAL_INTERVAL, "mft_plus_di_dominant_60", "eq", True),
            _rule(SIGNAL_INTERVAL, "volume_ratio_20", "gte", 1.4),
        ])
    if label == "C":
        rules.extend([
            _rule(SIGNAL_INTERVAL, "nearest_resistance_distance_atr", "gte", 2.5),
            _rule(REGIME_INTERVAL, "ema_200_warmup_complete", "eq", True),
            _rule(REGIME_INTERVAL, "ema_200_distance_pct", "gt", 0),
        ])
    return rules


def build_candidates(spec_version: str | None = None) -> list[dict[str, Any]]:
    spec_version = spec_version or SPEC_VERSION
    if spec_version not in SPEC_VERSIONS:
        raise ValueError(f"unknown frozen spec version {spec_version}")
    if spec_version == FOUR_HOUR_SPEC_VERSION:
        return [_build_a_4h_candidate()]
    if spec_version == ISOLATED_SPEC_VERSION:
        return _build_a_4h_isolated_candidates()
    if spec_version == V1_1_SPEC_VERSION:
        return [_build_v1_1_4h_candidate()]
    if spec_version == V1_2_SPEC_VERSION:
        return [_build_v1_2_4h_candidate()]
    if spec_version == SMC_FILTER_SPEC_VERSION:
        return _build_a_4h_trail_smc_candidates()
    seed = step5b._seed_genome(RISK_LINEAGE)
    risk = {key: seed[key] for key in step5b.SEED_RISK_KEYS if key in seed}
    risk.update(RISK_OVERRIDES)
    out = []
    for label in VARIANTS:
        lineage = f"multi-factor-trend-{label.lower()}-1h"
        genome = {
            "lineage": lineage,
            "strategy_type": "research_rule_spec_v1",
            "research_only": True,
            "trading_style": "swing",
            "research_history_candles": 240,
            **risk,
            "research_entry_risk": deepcopy(ENTRY_RISK),
            "research_exit_policy": deepcopy(EXIT_POLICY),
            "research_max_hold_minutes": MAX_HOLD_MINUTES,
            "rule_spec": {
                "version": "research_rule_spec_v1",
                "direction": "long",
                "trading_style": "swing",
                "entry_logic": "all",
                "exit_logic": "any",
                "entry_rules": entry_rules(label),
                "exit_rules": [],
                "risk_rules": {},
                "required_features": [],
                "unresolved_rules": {"entry_rules": [], "exit_rules": []},
                "feature_specs": [],
                "feature_adapters": adapters(),
            },
        }
        provenance = {
            "origin": "system_hypothesis",
            "spec_version": spec_version,
            "strategy_family": "multi_factor_trend",
            "hypothesis_id": "multi-factor-trend-operator-2026-10-22",
            "hypothesis_source": "Operator-requested controlled research variants; not prior empirical evidence",
            "variant": label,
            "execution_authority": False,
            "known_simplifications": {
                "market": "Kraken spot LONG only; BTC/USD and ETH/USD",
                "indicator_timeframes": "1h RSI(14), EMA20/50, ADX(14), DI(14); 4h EMA200 for C",
                "resistance": "point-in-time confirmed nearest pivot; missing level rejects",
                "score": "not an execution gate; compare raw pass/blocked candidates",
                "exit": "shared 2.5 ATR initial stop / 3 ATR trail after +1R / 30d maximum",
            },
        }
        fingerprint = canonical_fingerprint(
            {"spec_version": spec_version, "genome": genome, "provenance": provenance}
        )
        out.append({
            "label": label,
            "id": uuid5(NAMESPACE_URL, "tradingcenter:multi-factor-trend:" + fingerprint),
            "fingerprint": fingerprint,
            "title": {
                "A": "Multi-factor A: RSI + EMA + confirmed resistance room (1h)",
                "B": "Multi-factor B: RSI + EMA + ADX/DI + relative volume (1h)",
                "C": "Multi-factor C: all factors + 4h EMA200 regime (1h)",
            }[label],
            "strategy_type": "research_rule_spec_v1",
            "lineage": lineage,
            "hypothesis": {
                "statement": "These complementary trend/entry filters may improve cost-adjusted outcomes over an identical ATR stop and trailing exit",
                "direction": "long",
                "trading_style": "swing",
                "uncertainties": [
                    "Never validated out-of-sample",
                    "EMA/ADX/DI are correlated filters",
                    "Missing confirmed resistance can reduce entries",
                    "BTC and ETH are not independent markets",
                ],
            },
            "evidence": {
                "origin": "system_hypothesis",
                "provenance": provenance,
                "manual_design_fingerprint": fingerprint,
                "design_version": spec_version,
            },
            "genome": genome,
        })
    return out



def _build_a_4h_candidate() -> dict[str, Any]:
    """Exact v1 Multi-factor A rules on closed 4h candles, isolated as v2.

    Numeric thresholds, sizing, risk and exit multiples, and max hold are
    unchanged. Only the signal/ATR timeframes and candidate identity differ.
    The v1 A/B/C candidates and their fingerprints remain untouched.
    """
    candidate = deepcopy(build_candidates(SPEC_VERSION)[0])
    genome = candidate["genome"]
    candidate["label"] = "A4H"
    candidate["lineage"] = "multi-factor-trend-a-4h"
    candidate["title"] = (
        "Multi-factor A: RSI + EMA + confirmed resistance room (4h)"
    )
    genome["lineage"] = candidate["lineage"]

    for rule in genome["rule_spec"]["entry_rules"]:
        if rule["timeframe_minutes"] != SIGNAL_INTERVAL:
            raise ValueError("unexpected 1h A entry-rule timeframe")
        rule["timeframe_minutes"] = REGIME_INTERVAL
        if rule["feature"] == "mft_ema_bullish_60":
            rule["feature"] = "mft_ema_bullish_240"

    adapters_4h = genome["rule_spec"]["feature_adapters"]
    ema_adapter = adapters_4h.pop("mft_ema_bullish_60")
    ema_adapter["feature_key"] = "mft_ema_bullish_240"
    adapters_4h["mft_ema_bullish_240"] = ema_adapter

    genome["research_entry_risk"]["atr_timeframe_minutes"] = REGIME_INTERVAL
    genome["research_exit_policy"]["atr_trail"]["atr_timeframe"] = REGIME_INTERVAL

    provenance = candidate["evidence"]["provenance"]
    provenance["spec_version"] = FOUR_HOUR_SPEC_VERSION
    provenance["hypothesis_id"] = "multi-factor-trend-a-4h-operator-2026-10-22"
    provenance["hypothesis_source"] = (
        "Operator-requested timeframe-only port of frozen 1h Multi-factor A"
    )
    provenance["variant"] = "A4H"
    provenance["known_simplifications"]["indicator_timeframes"] = (
        "4h RSI(14), EMA20/50 and confirmed pivot resistance; no 4h regime gate"
    )
    provenance["known_simplifications"]["exit"] = (
        "2.5 x 4h ATR initial stop / 3 x 4h ATR trail after +1R / 30d maximum"
    )
    candidate["hypothesis"]["statement"] = (
        "The frozen Multi-factor A entry and exit rules, evaluated on closed "
        "4h rather than 1h candles, may produce different research outcomes"
    )
    fingerprint = canonical_fingerprint({
        "spec_version": FOUR_HOUR_SPEC_VERSION,
        "genome": genome,
        "provenance": provenance,
    })
    candidate["fingerprint"] = fingerprint
    candidate["id"] = uuid5(
        NAMESPACE_URL, "tradingcenter:multi-factor-trend:" + fingerprint
    )
    candidate["evidence"]["manual_design_fingerprint"] = fingerprint
    candidate["evidence"]["design_version"] = FOUR_HOUR_SPEC_VERSION
    return candidate



# Exactly one intentional change from frozen v2 per candidate. Do not
# select a winner using the previously viewed 2025-26 holdout.
ISOLATED_VARIANTS = {
    "ADX": ("rising ADX(14) > 25 on 4h", "adx"),
    "PART": ("50% scale-out at +1.5R", "partial"),
    "TRAIL": ("1.9 x 4h ATR trail", "trail"),
    "TIME": ("maximum hold of 24 closed 4h bars (96h)", "time"),
    "ROOM": ("confirmed resistance >= 3.0 x 4h ATR", "room"),
    "STOP": ("fixed initial stop of 2.2 x 4h ATR", "stop"),
    "HEALTH": ("exit on two 4h closes below EMA20", "health"),
}


def _history_gate(
    feature_key: str,
    expression: dict[str, Any],
    primitives: list[str],
    rationale: str,
) -> dict[str, Any]:
    return {
        "feature_key": feature_key,
        "mode": "contextual_boundary",
        "value_type": "boolean",
        "primitive_features": primitives,
        "history_spec": {
            "lookback_bars": 120,
            "research_only": True,
            "parameter_provenance": {
                "source": "system_hypothesis",
                "hypothesis_id": "mft-a-4h-isolated-2026-10-23",
                "rationale": rationale,
                "execution_authority": False,
            },
            "expression": expression,
        },
    }


def _build_a_4h_isolated_candidates() -> list[dict[str, Any]]:
    """One-factor-at-a-time experiments copied from the unchanged 4h A.

    These are separate fixed families and fingerprints. The 1h v1 and 4h
    v2 strategies are never edited and no position execution is authorized.
    """
    result = []
    for label, (description, change) in ISOLATED_VARIANTS.items():
        candidate = deepcopy(_build_a_4h_candidate())
        genome = candidate["genome"]
        rules = genome["rule_spec"]
        candidate["label"] = label
        candidate["lineage"] = f"multi-factor-trend-a-4h-{change}"
        candidate["title"] = f"Multi-factor A 4h: {description}"
        genome["lineage"] = candidate["lineage"]

        if label == "ADX":
            key = "mft_adx_14_rising_240"
            rules["feature_adapters"][key] = _history_gate(
                key,
                {
                    "op": "gt",
                    "args": [
                        {"feature": "adx_14"},
                        {"lag": {"feature": "adx_14", "bars": 1}},
                    ],
                },
                ["adx_14"],
                "4h ADX(14) must rise versus the preceding closed 4h bar",
            )
            rules["entry_rules"].extend([
                _rule(240, "adx_14", "gt", 25),
                _rule(240, key, "eq", True),
            ])
        elif label == "PART":
            genome["research_exit_policy"]["partial_exit"] = {
                "trigger_r": 1.5,
                "fraction": 0.5,
            }
        elif label == "TRAIL":
            genome["research_exit_policy"]["atr_trail"]["atr_multiple"] = 1.9
        elif label == "TIME":
            genome["research_max_hold_minutes"] = 24 * 240
        elif label == "ROOM":
            resistance = [
                rule for rule in rules["entry_rules"]
                if rule["feature"] == "nearest_resistance_distance_atr"
            ]
            if len(resistance) != 1:
                raise ValueError("expected one frozen 4h resistance rule")
            resistance[0]["value"] = 3.0
        elif label == "STOP":
            # A fixed 2.5 ATR stop paired with an entry cap of 2.2 ATR
            # would reject EVERY trade. This explicitly tests a *shorter*
            # stop, not the proposed rejection rule.
            genome["research_entry_risk"]["atr_multiple"] = 2.2
        elif label == "HEALTH":
            key = "mft_two_closes_below_ema20_240"
            rules["feature_adapters"][key] = _history_gate(
                key,
                {
                    "op": "and",
                    "args": [
                        {
                            "op": "lt",
                            "args": [{"field": "close"}, {"feature": "ema_20"}],
                        },
                        {
                            "op": "lt",
                            "args": [
                                {"lag": {"field": "close", "bars": 1}},
                                {"lag": {"feature": "ema_20", "bars": 1}},
                            ],
                        },
                    ],
                },
                ["candle_close", "ema_20"],
                "Exit on two consecutive CLOSED 4h closes below each bar's EMA20",
            )
            rules["exit_rules"].append(_rule(240, key, "eq", True))
        else:
            raise ValueError(f"unsupported isolated variant {label}")

        provenance = candidate["evidence"]["provenance"]
        provenance["spec_version"] = ISOLATED_SPEC_VERSION
        provenance["hypothesis_id"] = "mft-a-4h-isolated-2026-10-23"
        provenance["hypothesis_source"] = (
            "Operator-directed post-holdout research: one isolated change "
            "relative to the frozen v2 4h version; exploratory only"
        )
        provenance["variant"] = label
        provenance["isolated_change"] = change
        provenance["known_simplifications"]["isolated_change"] = description
        candidate["hypothesis"]["statement"] = (
            f"Changing only {description} versus the unchanged Multi-factor "
            "A 4h baseline may improve cost-adjusted research outcomes"
        )
        candidate["hypothesis"]["uncertainties"].append(
            "Historical 2025-26 holdout was already viewed; development blocks only"
        )
        fingerprint = canonical_fingerprint({
            "spec_version": ISOLATED_SPEC_VERSION,
            "genome": genome,
            "provenance": provenance,
        })
        candidate["fingerprint"] = fingerprint
        candidate["id"] = uuid5(
            NAMESPACE_URL, "tradingcenter:multi-factor-trend:" + fingerprint
        )
        candidate["evidence"]["manual_design_fingerprint"] = fingerprint
        candidate["evidence"]["design_version"] = ISOLATED_SPEC_VERSION
        result.append(candidate)
    return result


# multi_factor_trend_v1.1_4h: a separately frozen, operator-specified
# successor of the 4h A (v2) aimed at more trades. Unlike v3 it changes
# several mechanisms at once, so it is compared with v2 as a whole
# strategy, never as evidence about any single change.
V1_1_STRATEGY = "multi_factor_trend_v1.1_4h"
V1_1_HYPOTHESIS_ID = "multi-factor-trend-v1-1-4h-operator-2026-10-24"


def _v1_1_history_gate(
    feature_key: str,
    expression: dict[str, Any],
    primitives: list[str],
    rationale: str,
) -> dict[str, Any]:
    gate = _history_gate(feature_key, expression, primitives, rationale)
    gate["history_spec"]["parameter_provenance"]["hypothesis_id"] = V1_1_HYPOTHESIS_ID
    return gate


def _close_not_below_ema50(bars: int) -> dict[str, Any]:
    def side(lag: int) -> dict[str, Any]:
        if lag == 0:
            return {"op": "gte", "args": [{"field": "close"}, {"feature": "ema_50"}]}
        return {
            "op": "gte",
            "args": [
                {"lag": {"field": "close", "bars": lag}},
                {"lag": {"feature": "ema_50", "bars": lag}},
            ],
        }

    return {"op": "and", "args": [side(lag) for lag in range(bars)]}


def _build_v1_1_4h_candidate() -> dict[str, Any]:
    """multi_factor_trend_v1.1_4h, built on a copy of the unchanged 4h A.

    Risk sizing, cost model, markets and LONG-only research authority come
    from v2 unchanged; entry gates, the stop and every exit are this
    version's own. The research quality score (0-100) is not an execution
    gate: every hard rule decides, and replay records each rejection.
    """
    candidate = deepcopy(_build_a_4h_candidate())
    genome = candidate["genome"]
    rules = genome["rule_spec"]
    candidate["label"] = "V11"
    candidate["lineage"] = "multi-factor-trend-v1-1-4h"
    candidate["title"] = "Multi-factor trend v1.1: trend / ADX / volume / regime (4h)"
    genome["lineage"] = candidate["lineage"]

    adapters_4h = rules["feature_adapters"]
    di = adapters()["mft_plus_di_dominant_60"]
    di["feature_key"] = "mft_plus_di_dominant_240"
    adapters_4h["mft_plus_di_dominant_240"] = di
    adx_key = "mft_adx_14_rising_2_240"
    adapters_4h[adx_key] = _v1_1_history_gate(
        adx_key,
        {
            "op": "gt",
            "args": [
                {"feature": "adx_14"},
                {"lag": {"feature": "adx_14", "bars": 2}},
            ],
        },
        ["adx_14"],
        "4h ADX(14) must be higher than two closed 4h bars earlier",
    )
    ema50_key = "mft_close_not_below_ema50_3_240"
    adapters_4h[ema50_key] = _v1_1_history_gate(
        ema50_key,
        _close_not_below_ema50(3),
        ["candle_close", "ema_50"],
        "No close below its bar's EMA50 on the last three closed 4h bars",
    )
    health_key = "mft_two_closes_below_ema20_240"
    adapters_4h[health_key] = _v1_1_history_gate(
        health_key,
        {
            "op": "and",
            "args": [
                {"op": "lt", "args": [{"field": "close"}, {"feature": "ema_20"}]},
                {
                    "op": "lt",
                    "args": [
                        {"lag": {"field": "close", "bars": 1}},
                        {"lag": {"feature": "ema_20", "bars": 1}},
                    ],
                },
            ],
        },
        ["candle_close", "ema_20"],
        "Exit on two consecutive CLOSED 4h closes below each bar's EMA20",
    )
    rules["entry_rules"] = [
        # First rule determines the signal timeframe in the Test-Robot.
        _rule(REGIME_INTERVAL, "rsi_14", "gt", 40),
        _rule(REGIME_INTERVAL, "rsi_14", "lt", 70),
        _rule(REGIME_INTERVAL, "mft_ema_bullish_240", "eq", True),
        _rule(REGIME_INTERVAL, "adx_14", "gt", 18),
        _rule(REGIME_INTERVAL, "mft_plus_di_dominant_240", "eq", True),
        _rule(REGIME_INTERVAL, adx_key, "eq", True),
        _rule(REGIME_INTERVAL, "volume_ratio_20", "gte", 1.25),
        _rule(REGIME_INTERVAL, "nearest_resistance_distance_atr", "gte", 2.2),
        _rule(REGIME_INTERVAL, "choppiness_14", "lt", 61.8),
        _rule(REGIME_INTERVAL, ema50_key, "eq", True),
    ]
    rules["exit_rules"] = [_rule(REGIME_INTERVAL, health_key, "eq", True)]

    # Initial stop: the 20-bar closed low minus 0.35 ATR, tightened to
    # entry - 2.30 ATR when farther away; closer than 1.10 ATR rejects.
    genome["research_entry_risk"] = {
        "policy_version": "structure-20-atr-research-v1",
        "atr_timeframe_minutes": REGIME_INTERVAL,
        "reference": "low_20",
        "buffer_atr_multiple": 0.35,
        "min_distance_atr": 1.10,
        "max_distance_atr": 2.30,
        "cap_distance_atr": 2.30,
        "take_profit_rr": None,
    }
    # 45% out at +1.4R, rest's stop to +0.2R, then a 2.0 ATR trail from the
    # highest high, active from the same +1.4R as the scale-out.
    genome["research_exit_policy"] = {
        "policy_version": "research-exit-policy-v2",
        "partial_exit": {"trigger_r": 1.4, "fraction": 0.45},
        "breakeven": {"trigger_r": 1.4, "offset_r": 0.2},
        "atr_trail": {
            "atr_multiple": 2.0,
            "atr_timeframe": REGIME_INTERVAL,
            "activation_r": 1.4,
        },
    }
    genome["research_max_hold_minutes"] = 30 * REGIME_INTERVAL

    provenance = candidate["evidence"]["provenance"]
    provenance["spec_version"] = V1_1_SPEC_VERSION
    provenance["strategy"] = V1_1_STRATEGY
    provenance["hypothesis_id"] = V1_1_HYPOTHESIS_ID
    provenance["hypothesis_source"] = (
        "Operator-specified successor of the 4h Multi-factor A, written after "
        "its 2020-2026 results (including the holdout) were seen; exploratory"
    )
    provenance["variant"] = "V11"
    provenance["derived_from"] = {
        "lineage": "multi-factor-trend-a-4h",
        "spec_version": FOUR_HOUR_SPEC_VERSION,
    }
    provenance["known_simplifications"] = {
        "market": "Kraken spot LONG only; BTC/USD and ETH/USD",
        "indicator_timeframes": (
            "4h RSI(14), EMA20/50, ADX(14), DI(14), volume/SMA20, "
            "Choppiness(14), confirmed pivot resistance"
        ),
        "resistance": "point-in-time confirmed nearest pivot; missing level rejects",
        "swing_low": "lowest low of the last 20 closed 4h candles (low_20)",
        "score": "research quality score not implemented; not an execution gate",
        "exit": (
            "structure stop capped at 2.3 x 4h ATR (min 1.1) / 45% at +1.4R, "
            "stop +0.2R / 2.0 x 4h ATR trail from +1.4R / 2 closes < EMA20 / 30 bars"
        ),
    }
    candidate["hypothesis"]["statement"] = (
        "Looser 4h trend gates with ADX, volume, choppiness and EMA50 regime "
        "filters, a capped structure stop and a scale-out exit may give more "
        "trades than the 4h Multi-factor A without a large drawdown"
    )
    candidate["hypothesis"]["uncertainties"].extend([
        "Historical 2025-26 holdout was already viewed; development blocks only",
        "Several mechanisms change at once; no single change is identified",
    ])
    fingerprint = canonical_fingerprint({
        "spec_version": V1_1_SPEC_VERSION,
        "genome": genome,
        "provenance": provenance,
    })
    candidate["fingerprint"] = fingerprint
    candidate["id"] = uuid5(
        NAMESPACE_URL, "tradingcenter:multi-factor-trend:" + fingerprint
    )
    candidate["evidence"]["manual_design_fingerprint"] = fingerprint
    candidate["evidence"]["design_version"] = V1_1_SPEC_VERSION
    return candidate


# multi_factor_trend_v1.2_4h: a separately frozen loosening of v1.1,
# aimed at more 4h trades (purpose 15-35 over blocks 1-4) for a manual
# comparison with the 4h A (v2). Provenance records only the v1.1 parent.
# v1, v2, v3 and v4 are not edited.
V1_2_STRATEGY = "multi_factor_trend_v1.2_4h"
V1_2_HYPOTHESIS_ID = "multi-factor-trend-v1-2-4h-operator-2026-10-24"


def _build_v1_2_4h_candidate() -> dict[str, Any]:
    """multi_factor_trend_v1.2_4h, built on a copy of the unchanged 4h A.

    Risk sizing, cost model, markets and LONG-only research authority come
    from v2 unchanged. Entry gates are v1.1 without the rising-ADX,
    Choppiness and three-bar EMA50 rules, and with volume >= 1.0 and
    resistance room >= 1.5 ATR. The stop and the scale-out/trail/time exit
    match v1.1. v1.1's two-closes-below-EMA20 exit is omitted: the owner's
    rule list does not include it. The research quality score is not an
    execution gate.
    """
    candidate = deepcopy(_build_a_4h_candidate())
    genome = candidate["genome"]
    rules = genome["rule_spec"]
    candidate["label"] = "V12"
    candidate["lineage"] = "multi-factor-trend-v1-2-4h"
    candidate["title"] = "Multi-factor trend v1.2: trend / ADX / volume / room (4h)"
    genome["lineage"] = candidate["lineage"]

    adapters_4h = rules["feature_adapters"]
    di = adapters()["mft_plus_di_dominant_60"]
    di["feature_key"] = "mft_plus_di_dominant_240"
    adapters_4h["mft_plus_di_dominant_240"] = di
    rules["entry_rules"] = [
        # First rule determines the signal timeframe in the Test-Robot.
        _rule(REGIME_INTERVAL, "rsi_14", "gt", 40),
        _rule(REGIME_INTERVAL, "rsi_14", "lt", 70),
        _rule(REGIME_INTERVAL, "mft_ema_bullish_240", "eq", True),
        _rule(REGIME_INTERVAL, "adx_14", "gt", 18),
        _rule(REGIME_INTERVAL, "mft_plus_di_dominant_240", "eq", True),
        _rule(REGIME_INTERVAL, "volume_ratio_20", "gte", 1.0),
        _rule(REGIME_INTERVAL, "nearest_resistance_distance_atr", "gte", 1.5),
    ]
    # No rule exit. v1.1's two closes below EMA20 is an open question, not
    # part of this spec. Stop, scale-out, trail and maximum hold still apply.
    rules["exit_rules"] = []

    # Same structure stop as v1.1. cap_distance_atr tightens a stop farther
    # than 2.3 ATR to entry - 2.3 ATR; only a stop closer than 1.1 ATR
    # rejects. Removing the cap would reject the far stop instead.
    genome["research_entry_risk"] = {
        "policy_version": "structure-20-atr-research-v1",
        "atr_timeframe_minutes": REGIME_INTERVAL,
        "reference": "low_20",
        "buffer_atr_multiple": 0.35,
        "min_distance_atr": 1.10,
        "max_distance_atr": 2.30,
        "cap_distance_atr": 2.30,
        "take_profit_rr": None,
    }
    genome["research_exit_policy"] = {
        "policy_version": "research-exit-policy-v2",
        "partial_exit": {"trigger_r": 1.4, "fraction": 0.45},
        "breakeven": {"trigger_r": 1.4, "offset_r": 0.2},
        "atr_trail": {
            "atr_multiple": 2.0,
            "atr_timeframe": REGIME_INTERVAL,
            "activation_r": 1.4,
        },
    }
    genome["research_max_hold_minutes"] = 30 * REGIME_INTERVAL

    provenance = candidate["evidence"]["provenance"]
    provenance["spec_version"] = V1_2_SPEC_VERSION
    provenance["strategy"] = V1_2_STRATEGY
    provenance["hypothesis_id"] = V1_2_HYPOTHESIS_ID
    provenance["hypothesis_source"] = (
        "Operator-specified loosening of multi_factor_trend_v1.1_4h, written after "
        "v1.1 and the 4h Multi-factor A (including its holdout) were seen; exploratory"
    )
    provenance["variant"] = "V12"
    provenance["derived_from"] = {
        "lineage": "multi-factor-trend-v1-1-4h",
        "spec_version": V1_1_SPEC_VERSION,
    }
    provenance["known_simplifications"] = {
        "market": "Kraken spot LONG only; BTC/USD and ETH/USD",
        "indicator_timeframes": (
            "4h RSI(14), EMA20/50, ADX(14), DI(14), volume/SMA20, "
            "confirmed pivot resistance"
        ),
        "resistance": "point-in-time confirmed nearest pivot; missing level rejects",
        "swing_low": "lowest low of the last 20 closed 4h candles (low_20)",
        "score": "research quality score not implemented; not an execution gate",
        "exit": (
            "structure stop capped at 2.3 x 4h ATR (min 1.1) / 45% at +1.4R, "
            "stop +0.2R / 2.0 x 4h ATR trail from +1.4R / 30 bars"
        ),
    }
    candidate["hypothesis"]["statement"] = (
        "Dropping v1.1's rising-ADX, choppiness and EMA50-regime gates and "
        "loosening volume (>=1.0) and resistance room (>=1.5 ATR) may give "
        "enough 4h trades (purpose 15-35 over blocks 1-4) to compare with "
        "the 4h Multi-factor A, with the same capped structure stop and "
        "scale-out exit as v1.1 and without v1.1's two-closes-below-EMA20 exit"
    )
    candidate["hypothesis"]["uncertainties"].extend([
        "Historical 2025-26 holdout was already viewed; development blocks only",
        "Several mechanisms change at once; no single change is identified",
        "Thresholds were loosened to seek more trades than v1.1 on the same blocks",
        "15-35 trades over blocks 1-4 is a research purpose, not an execution gate",
        "Open: a stop beyond 2.3 ATR is capped to 2.3, as in v1.1, not rejected",
        "Open: v1.1's two consecutive closes below EMA20 are not an exit rule",
    ])
    fingerprint = canonical_fingerprint({
        "spec_version": V1_2_SPEC_VERSION,
        "genome": genome,
        "provenance": provenance,
    })
    candidate["fingerprint"] = fingerprint
    candidate["id"] = uuid5(
        NAMESPACE_URL, "tradingcenter:multi-factor-trend:" + fingerprint
    )
    candidate["evidence"]["manual_design_fingerprint"] = fingerprint
    candidate["evidence"]["design_version"] = V1_2_SPEC_VERSION
    return candidate


# Owner decision 2026-10-28: Smart Money Concepts only as a filter or a
# confirmation on top of the indicators we already use, never the engine.
# Each candidate is the unchanged 4h A trail (Challenger #371's strategy)
# with exactly one SMC entry filter added; development blocks only.
SMC_FILTERS = {
    "TRAIL-DISC": (
        "not in premium of the 4h dealing range (buy the trend in discount "
        "or at equilibrium)",
        "trail-smc-discount",
        lambda: _rule(REGIME_INTERVAL, "in_premium", "eq", False),
    ),
    "TRAIL-OB": (
        "a respected bullish 4h order block at most 30 closed bars old "
        "(recent demand)",
        "trail-smc-orderblock",
        lambda: _rule(REGIME_INTERVAL, "bullish_order_block_age_bars", "lte", 30),
    ),
}


def _build_a_4h_trail_smc_candidates() -> list[dict[str, Any]]:
    """The 4h A trail with one SMC filter each (owner decision 2026-10-28)."""
    base = next(
        candidate
        for candidate in _build_a_4h_isolated_candidates()
        if candidate["label"] == "TRAIL"
    )
    result = []
    for label, (description, change, rule) in SMC_FILTERS.items():
        candidate = deepcopy(base)
        genome = candidate["genome"]
        candidate["label"] = label
        candidate["lineage"] = f"multi-factor-trend-a-4h-{change}"
        candidate["title"] = f"Multi-factor A 4h trail + SMC filter: {description}"
        genome["lineage"] = candidate["lineage"]
        genome["rule_spec"]["entry_rules"].append(rule())

        provenance = candidate["evidence"]["provenance"]
        provenance["spec_version"] = SMC_FILTER_SPEC_VERSION
        provenance["hypothesis_id"] = "mft-a-4h-trail-smc-filter-2026-10-28"
        provenance["hypothesis_source"] = (
            "Owner decision 2026-10-28: SMC only as a filter on the existing "
            "indicators; one SMC entry filter on the unchanged 4h A trail"
        )
        provenance["variant"] = label
        provenance["smc_role"] = "filter_only"
        provenance["derived_from"] = {
            "lineage": "multi-factor-trend-a-4h-trail",
            "spec_version": ISOLATED_SPEC_VERSION,
            "change": f"added SMC entry filter: {description}",
        }
        provenance["known_simplifications"]["smc_filter"] = description
        candidate["hypothesis"]["statement"] = (
            f"Adding only the SMC filter '{description}' to the unchanged "
            "Multi-factor A 4h trail may remove weak entries without losing "
            "the trend edge"
        )
        candidate["hypothesis"]["uncertainties"].append(
            "Specified after the 4h A holdout had been seen; development blocks only"
        )
        fingerprint = canonical_fingerprint({
            "spec_version": SMC_FILTER_SPEC_VERSION,
            "genome": genome,
            "provenance": provenance,
        })
        candidate["fingerprint"] = fingerprint
        candidate["id"] = uuid5(
            NAMESPACE_URL, "tradingcenter:multi-factor-trend:" + fingerprint
        )
        candidate["evidence"]["manual_design_fingerprint"] = fingerprint
        candidate["evidence"]["design_version"] = SMC_FILTER_SPEC_VERSION
        result.append(candidate)
    return result


COMMANDS = {
    name: step5b.COMMANDS[name]
    for name in ("plan", "create", "validate", "persist", "diagnose", "report")
}


def spec_choices() -> list[str]:
    """Every frozen spec's short name (``v1`` ...), so a new spec version is
    accepted by ``--spec`` without a second list to keep in step."""
    return sorted(
        (name.rsplit("-", 1)[-1] for name in SPEC_VERSIONS),
        key=lambda short: int(short.lstrip("v")),
    )


def main() -> None:
    parser = argparse.ArgumentParser(description="Multi-factor A/B/C (1h), A (4h), isolated 4h tests, v1.1 and v1.2 (4h); no PAPER/LIVE rights")
    parser.add_argument("command", choices=sorted(COMMANDS))
    parser.add_argument("--only", help="Candidate label A, B or C")
    parser.add_argument("--candidate", help="Diagnostic candidate label")
    parser.add_argument("--symbol", help="Diagnostic symbol")
    parser.add_argument("--previous-candidate-id")
    parser.add_argument("--apply", action="store_true")
    parser.add_argument("--force", action="store_true")
    parser.add_argument("--output-dir", default="/var/lib/tradingcenter/multi-factor-trend")
    parser.add_argument("--output")
    parser.add_argument("--diagnosis-file")
    parser.add_argument("--days", type=int, default=30)
    parser.add_argument("--spec", choices=spec_choices(), default="v1")
    args = parser.parse_args()

    spec_version = f"multi-factor-trend-candidates-{args.spec}"
    step5b.SPEC_VERSION = spec_version
    step5b.RUN_SUMMARY_KEY = f"multi_factor_trend_run_{args.spec}"
    candidates = step5b._selected(build_candidates(spec_version), args.candidate or args.only)
    payload = asyncio.run(COMMANDS[args.command](args, candidates))
    serialized = json.dumps(payload, indent=2, sort_keys=True, default=str)
    if args.output:
        Path(args.output).write_text(serialized + "\n", encoding="utf-8")
        print(f"output={args.output}")
    if args.command in {"plan", "report"}:
        print(serialized)


if __name__ == "__main__":
    main()
