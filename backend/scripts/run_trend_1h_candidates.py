"""trend-following-1h: a 1h long trend strategy in a 4h uptrend.

Owner's specification 2026-10-25, a replacement for Breakout Trend v2 (1h),
which gave too little profit. One frozen candidate, BTC/USD and ETH/USD in
the Research Hub (profile ``trend-following-1h``), long only:

Entry, all on closed candles:
- 1h: close > EMA20 and EMA20 > EMA50;
- 1h: ADX(14) > 18 and +DI(14) > -DI(14);
- 1h: RSI(14) between 45 and 75;
- 1h: ``volume_ratio_20 >= 1.1``;
- 4h: close above EMA200 (``ema_200_distance_pct > 0``) with the EMA200
  warm-up complete.

Stop: ``structure-20-atr-research-v1`` with reference ``low_20`` (the
lowest low of the 20 closed 1h candles, Quant's ``support_20``) minus
0.3 x ATR(14) on 1h; a stop farther than 2.2 ATR is placed at exactly
2.2 ATR (``cap_distance_atr``), only a stop closer than 1.0 ATR skips the
entry.

Exit: ``research-exit-policy-v2`` ATR trail, 3 x ATR(14) on 1h from the
highest price, active from +1R. No fixed target, no partial exit, no rule
exit, at most 7 days. 0.9 % risk per trade; cash and position caps 50 %
(research sizing, as trend-following v3).

The comparisons are boolean ``derived_expression`` adapters on snapshot
fields (no history mode), so PAPER can evaluate the rules; the structure
stop is research-only today (PAPER runs only the ATR entry stop), so the
strategy is labelled "Behöver i PAPER" until PAPER learns it, if it passes.

Every subcommand is the step 5b implementation in
run_breakout_trend_candidates.py unchanged. Zero PAPER/LIVE authority.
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
_SPEC = importlib.util.spec_from_file_location("run_breakout_trend_candidates", _STEP5B_PATH)
step5b = importlib.util.module_from_spec(_SPEC)
_SPEC.loader.exec_module(step5b)

SPEC_VERSIONS: dict[str, dict[str, Any]] = {"trend-1h-candidates-v1": {}}
SPEC_VERSION = "trend-1h-candidates-v1"
LINEAGE = "trend-following-1h"
RISK_LINEAGE = "macro-swing"
SIGNAL_INTERVAL = 60
TREND_INTERVAL = 240
MAX_HOLD_MINUTES = 7 * 24 * 60
ENTRY_RISK: dict[str, Any] = {
    "policy_version": "structure-20-atr-research-v1",
    "atr_timeframe_minutes": SIGNAL_INTERVAL,
    "reference": "low_20",
    "buffer_atr_multiple": 0.3,
    "min_distance_atr": 1.0,
    "max_distance_atr": 2.2,
    "cap_distance_atr": 2.2,
    "take_profit_rr": None,
}
EXIT_POLICY: dict[str, Any] = {
    "policy_version": "research-exit-policy-v2",
    "atr_trail": {"atr_multiple": 3.0, "atr_timeframe": SIGNAL_INTERVAL, "activation_r": 1.0},
}
RISK_OVERRIDES = {"risk_per_trade_pct": 0.009, "entry_cash_pct": 0.5, "max_position_pct": 0.5}


def _compare(key: str, op: str, left: str, right: str) -> dict[str, Any]:
    return {
        "feature_key": key,
        "mode": "derived_expression",
        "value_type": "boolean",
        "expression": {"op": op, "args": [{"field": left}, {"field": right}]},
        "primitive_features": [left, right],
    }


FEATURE_ADAPTERS = {
    "trend1h_close_above_ema20": _compare("trend1h_close_above_ema20", "gt", "close_price", "ema_20"),
    "trend1h_ema20_above_ema50": _compare("trend1h_ema20_above_ema50", "gt", "ema_20", "ema_50"),
    "trend1h_plus_di_above_minus_di": _compare("trend1h_plus_di_above_minus_di", "gt", "plus_di_14", "minus_di_14"),
}


def _rule(interval: int, feature: str, operator: str, value: Any) -> dict[str, Any]:
    return {"timeframe_minutes": interval, "feature": feature, "operator": operator, "value": value}


def entry_rules() -> list[dict[str, Any]]:
    # The signal timeframe comes first: the step 5b trade diagnosis and the
    # Test-Robot read the first rule's timeframe as the candidate's interval.
    return [
        _rule(SIGNAL_INTERVAL, "trend1h_close_above_ema20", "eq", True),
        _rule(SIGNAL_INTERVAL, "trend1h_ema20_above_ema50", "eq", True),
        _rule(SIGNAL_INTERVAL, "adx_14", "gt", 18),
        _rule(SIGNAL_INTERVAL, "trend1h_plus_di_above_minus_di", "eq", True),
        _rule(SIGNAL_INTERVAL, "rsi_14", "between", [45, 75]),
        _rule(SIGNAL_INTERVAL, "volume_ratio_20", "gte", 1.1),
        _rule(TREND_INTERVAL, "ema_200_warmup_complete", "eq", True),
        _rule(TREND_INTERVAL, "ema_200_distance_pct", "gt", 0),
    ]


def build_candidates(spec_version: str | None = None) -> list[dict[str, Any]]:
    spec_version = spec_version or SPEC_VERSION
    if spec_version not in SPEC_VERSIONS:
        return []
    seed = step5b._seed_genome(RISK_LINEAGE)
    risk = {key: seed[key] for key in step5b.SEED_RISK_KEYS if key in seed}
    risk.update(RISK_OVERRIDES)
    genome = {
        "lineage": LINEAGE,
        "strategy_type": "research_rule_spec_v1",
        "research_only": True,
        "trading_style": "swing",
        "research_history_candles": step5b.RESEARCH_HISTORY_CANDLES,
        # No research_evaluation_interval_minutes: it may only lower the
        # 15-minute runtime cadence; decisions run every 15 minutes on the
        # latest closed 1h and 4h candles (as breakout-trend-v2).
        "research_entry_risk": deepcopy(ENTRY_RISK),
        "research_exit_policy": deepcopy(EXIT_POLICY),
        "research_max_hold_minutes": MAX_HOLD_MINUTES,
        **risk,
        "rule_spec": {
            "version": "research_rule_spec_v1",
            "direction": "long",
            "trading_style": "swing",
            "entry_logic": "all",
            "exit_logic": "any",
            "entry_rules": entry_rules(),
            "exit_rules": [],
            "risk_rules": {},
            "required_features": [],
            "unresolved_rules": {"entry_rules": [], "exit_rules": []},
            "feature_specs": [],
            "feature_adapters": deepcopy(FEATURE_ADAPTERS),
        },
    }
    provenance = {
        "origin": "manual",
        "spec_version": spec_version,
        "strategy_family": "trend_following",
        "hypothesis_source": "owner specification 2026-10-25, replacing breakout-trend-v2 (1h)",
        "known_simplifications": {
            "stop_model": "lowest low of 20 closed 1h candles - 0.3 x ATR(14) on 1h; farther than 2.2 ATR "
                          "is placed at 2.2 ATR; closer than 1.0 ATR skips the entry",
            "trailing": "3 x ATR(14) on 1h from the highest price, active from +1R",
            "target": "none",
            "partial_exit": "none",
            "max_hold": f"{MAX_HOLD_MINUTES} minutes (7 days)",
            "direction": "long only (research_rule_spec_v1)",
            "sizing": "0.9 % risk per trade on the structure stop; cash and position caps 50 % (research)",
            "paper": "structure stop not yet run by PAPER (ATR entry stop only)",
        },
        "risk_source": f"seed genome {RISK_LINEAGE} (sizing only)",
        "risk_overrides": dict(RISK_OVERRIDES),
    }
    fingerprint = canonical_fingerprint({"spec_version": spec_version, "genome": genome, "provenance": provenance})
    return [{
        "label": "A",
        "id": uuid5(NAMESPACE_URL, "tradingcenter:trend-1h-candidate:" + fingerprint),
        "fingerprint": fingerprint,
        "title": "Trend following 1h: EMA20/50 + ADX/DI + RSI 45-75 + volume in a 4h EMA200 uptrend; "
                 "structure stop (cap 2.2 ATR), 3 x ATR trail from +1R, 7 d",
        "strategy_type": "research_rule_spec_v1",
        "lineage": LINEAGE,
        "hypothesis": {
            "statement": (
                "On 1h, a close above a rising EMA20/EMA50 stack with ADX > 18, +DI above -DI, RSI 45-75 "
                "and above-average volume inside a 4h EMA200 uptrend continues often enough that a stop "
                "under the 20-bar low and an ATR trail without a fixed target leave a positive result "
                "after costs"
            ),
            "direction": "long",
            "trading_style": "swing",
            "uncertainties": [
                "1h trades pay the round-trip costs often; earlier 1h strategies lost",
                "eight entry conditions may leave few trades",
                "BTC and ETH are strongly correlated",
            ],
        },
        "evidence": {
            "origin": "manual",
            "provenance": provenance,
            "manual_design_fingerprint": fingerprint,
            "design_version": spec_version,
        },
        "genome": genome,
    }]


COMMANDS = {
    name: step5b.COMMANDS[name]
    for name in ("plan", "create", "validate", "persist", "report", "diagnose")
}


def main() -> None:
    parser = argparse.ArgumentParser(
        description="trend-following-1h through the step 5b chain. Research-only; zero PAPER/LIVE authority."
    )
    parser.add_argument("command", choices=sorted(COMMANDS))
    parser.add_argument("--only", help="Candidate label: A.")
    parser.add_argument("--candidate", help="diagnose: the candidate label.")
    parser.add_argument("--symbol", help="diagnose: one symbol, e.g. BTC/USD.")
    parser.add_argument("--previous-candidate-id")
    parser.add_argument("--apply", action="store_true")
    parser.add_argument("--force", action="store_true")
    parser.add_argument("--output-dir", default="/var/lib/tradingcenter/trend-following-1h")
    parser.add_argument("--output", help="Write the command result as JSON.")
    parser.add_argument("--diagnosis-file", help="persist: store this `diagnose --output` file in the summaries.")
    parser.add_argument("--days", type=int, default=60, help="diagnose: trailing days for per-rule pass rates.")
    parser.add_argument("--spec", choices=sorted(name.rsplit("-", 1)[-1] for name in SPEC_VERSIONS),
                        default=SPEC_VERSION.rsplit("-", 1)[-1])
    args = parser.parse_args()
    spec_version = f"trend-1h-candidates-{args.spec}"
    step5b.SPEC_VERSION = spec_version
    step5b.RUN_SUMMARY_KEY = "trend_1h_run_v1"
    candidates = step5b._selected(build_candidates(spec_version), args.candidate or args.only)
    payload = asyncio.run(COMMANDS[args.command](args, candidates))
    text = json.dumps(payload, indent=2, sort_keys=True, default=str)
    if args.output:
        Path(args.output).write_text(text + "\n", encoding="utf-8")
        print(f"output={args.output}")
    if args.command in {"plan", "report"}:
        print(text)


if __name__ == "__main__":
    main()
