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
SPEC_VERSIONS = {
    SPEC_VERSION: {"frozen": True},
    FOUR_HOUR_SPEC_VERSION: {"frozen": True},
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


COMMANDS = {
    name: step5b.COMMANDS[name]
    for name in ("plan", "create", "validate", "persist", "diagnose", "report")
}


def main() -> None:
    parser = argparse.ArgumentParser(description="Multi-factor A/B/C (1h) and A (4h); no PAPER/LIVE rights")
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
    parser.add_argument("--spec", choices=("v1", "v2"), default="v1")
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
