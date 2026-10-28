"""Short trend-following test: daily trend, 4h structure, ATR stop, trailing.

The first candidate that uses the research-only exit and risk fields instead
of a fixed percent stop and target:

- entry: 1d close above EMA200 (EMA warm) and a bullish 4h structure, where
  "bullish structure" is market_structure_shift_bullish OR higher_low on 240m
  (one derived_expression feature, since the rule language has no OR between
  rules);
- stop: 2.0 x ATR(14) of the 1d snapshot at entry (research_entry_risk), no
  fixed target;
- exit: percent trailing (research_exit_policy, activation 2 %, trail 6 %),
  the ATR stop or the maximum hold: the swing default of 72 h in v1, which
  closed 41 of 52 trades, and 30 days in v2 (research_max_hold_minutes).
  v3 replaces the percent trail with research-exit-policy-v2's ATR trail
  (chandelier semantics), adds a rule exit on a daily close below EMA200
  and a 90-day hold. v4 (owner decision 2026-10-27) is v3 with SMA200 in
  place of EMA200 in every rule, as its own lineage
  (``trend-following-1d-sma200``); v1-v3 are unchanged.

This is a new hypothesis, not a seed-profile gate: no research profile in
agent_strategy_research describes it. Risk sizing comes from the macro-swing
seed (the swing lineage). Every subcommand reuses the step 5b implementation
in run_breakout_trend_candidates.py unchanged (validate with PostgreSQL
checkpoints, persist, diagnose, report); only the candidate spec differs.
There is no baseline subcommand.

Zero PAPER/LIVE authority.
"""

from __future__ import annotations

import argparse
import asyncio
import importlib.util
import json
from pathlib import Path
from typing import Any
from uuid import NAMESPACE_URL, uuid5

from app.services.knowledge_bank import canonical_fingerprint

_BREAKOUT_PATH = Path(__file__).with_name("run_breakout_trend_candidates.py")
_SPEC = importlib.util.spec_from_file_location(
    "run_breakout_trend_candidates", _BREAKOUT_PATH
)
step5b = importlib.util.module_from_spec(_SPEC)
_SPEC.loader.exec_module(step5b)

SPEC_VERSION = "trend-following-candidates-v3"
RISK_LINEAGE = "macro-swing"
STRATEGY_FAMILY = "trend_following"
TREND_INTERVAL = 1440
STRUCTURE_INTERVAL = 240
STRUCTURE_FEATURE = "bullish_structure_240"
# The seed's stop_loss_pct stays in the genome as the runtime fallback only;
# research replay sizes and stops on the ATR plan. The seed take_profit_rr is
# used by Risk Guard sizing in replay but no take-profit price is set.
_V1_EXITS: dict[str, Any] = {
    "research_entry_risk": {
        "policy_version": "atr-entry-risk-v1",
        "atr_timeframe_minutes": TREND_INTERVAL,
        "atr_multiple": 2.0,
        "take_profit_rr": None,
    },
    "research_exit_policy": {
        "policy_version": "profit-protection-trailing-v1",
        "activation_pct": 0.02,
        "trail_pct": 0.06,
    },
}
# v1 is frozen (candidate 4d455cb1, swing default max hold). v2 changes one
# thing: the maximum hold, so the trailing and ATR exits get to act. Both
# were rejected (TREND_FOLLOWING_NO_EDGE). v3 is the "daily trend +
# chandelier" candidate: entry on the daily trend alone, 3 x ATR entry stop,
# a chandelier-style trail instead of the percent trail, a rule exit when the
# daily close drops below EMA200, 90-day hold, and sizing driven by 1 % risk
# per trade (the cash and position caps are lifted so the risk budget binds).
#
# The chandelier is research-exit-policy-v2's atr_trail: highest price since
# entry minus k x ATR(14) of the given timeframe, ratcheted upward from the
# entry stop, no activation. With the ratchet a lookback window would be
# inert, so this is the classic Chandelier Exit (22, 3 x ATR) on daily data.
CHANDELIER_3_ATR_1D: dict[str, Any] = {
    "policy_version": "research-exit-policy-v2",
    "atr_trail": {"atr_multiple": 3.0, "atr_timeframe": TREND_INTERVAL},
}
SPEC_VERSIONS: dict[str, dict[str, Any]] = {
    "trend-following-candidates-v1": {**_V1_EXITS},
    "trend-following-candidates-v2": {
        **_V1_EXITS,
        "research_max_hold_minutes": 30 * 24 * 60,
    },
    "trend-following-candidates-v3": {
        "research_entry_risk": {
            "policy_version": "atr-entry-risk-v1",
            "atr_timeframe_minutes": TREND_INTERVAL,
            "atr_multiple": 3.0,
            "take_profit_rr": None,
        },
        "research_exit_policy": dict(CHANDELIER_3_ATR_1D),
        "research_max_hold_minutes": 90 * 24 * 60,
        "entry_rules": "daily_trend_only",
        "exit_rules": "daily_close_below_ema200",
        "risk_overrides": {
            "risk_per_trade_pct": 0.01,
            "entry_cash_pct": 0.5,
            "max_position_pct": 0.5,
        },
    },
}
# v4: v3 with the daily SMA200 instead of EMA200 (owner decision
# 2026-10-27). Specified after v3's holdout had been seen.
SPEC_VERSIONS["trend-following-candidates-v4"] = {
    **SPEC_VERSIONS["trend-following-candidates-v3"],
    "exit_rules": "daily_close_below_sma200",
    "trend_indicator": "sma_200",
}
# v5: v3 with one SMC entry filter (owner decision 2026-10-28: SMC only as
# a filter on the indicators we use): the daily close is not in the premium
# half of the latest daily dealing range. Specified after v3's holdout.
SPEC_VERSIONS["trend-following-candidates-v5"] = {
    **SPEC_VERSIONS["trend-following-candidates-v3"],
    "smc_filter": "daily_not_in_premium",
}
TREND_LINEAGES = {"ema_200": "trend-following-1d", "sma_200": "trend-following-1d-sma200"}
SMC_LINEAGES = {"daily_not_in_premium": "trend-following-1d-smc-discount"}


def structure_adapter() -> dict[str, Any]:
    """bullish_structure_240 = market_structure_shift_bullish OR higher_low."""
    return {
        "feature_key": STRUCTURE_FEATURE,
        "mode": "derived_expression",
        "value_type": "boolean",
        "expression": {
            "op": "or",
            "args": [
                {
                    "op": "eq",
                    "args": [
                        {"field": "market_structure_shift_bullish"},
                        {"const": True},
                    ],
                },
                {
                    "op": "eq",
                    "args": [{"field": "higher_low"}, {"const": True}],
                },
            ],
        },
        "primitive_features": [
            "market_structure_shift_bullish",
            "higher_low",
        ],
    }


def _rule(
    interval: int, feature: str, operator: str, value: Any
) -> dict[str, Any]:
    return {
        "timeframe_minutes": interval,
        "feature": feature,
        "operator": operator,
        "value": value,
    }


def entry_rules(
    variant: str = "daily_trend_and_4h_structure", indicator: str = "ema_200"
) -> list[dict[str, Any]]:
    rules = [
        _rule(TREND_INTERVAL, f"{indicator}_warmup_complete", "eq", True),
        _rule(TREND_INTERVAL, f"{indicator}_distance_pct", "gt", 0),
    ]
    if variant == "daily_trend_and_4h_structure":
        rules.append(_rule(STRUCTURE_INTERVAL, STRUCTURE_FEATURE, "eq", True))
    elif variant != "daily_trend_only":
        raise ValueError(f"unknown entry variant {variant}")
    return rules


def exit_rules(variant: str | None) -> list[dict[str, Any]]:
    if variant is None:
        return []
    if variant == "daily_close_below_ema200":
        return [_rule(TREND_INTERVAL, "ema_200_distance_pct", "lt", 0)]
    if variant == "daily_close_below_sma200":
        return [_rule(TREND_INTERVAL, "sma_200_distance_pct", "lt", 0)]
    raise ValueError(f"unknown exit variant {variant}")


def build_candidates(spec_version: str | None = None) -> list[dict[str, Any]]:
    spec_version = spec_version or SPEC_VERSION
    spec = SPEC_VERSIONS[spec_version]
    seed = step5b._seed_genome(RISK_LINEAGE)
    risk = {
        key: seed[key] for key in step5b.SEED_RISK_KEYS if key in seed
    }
    risk.update(spec.get("risk_overrides", {}))
    entry_variant = spec.get("entry_rules", "daily_trend_and_4h_structure")
    exit_variant = spec.get("exit_rules")
    v3_like = bool(
        spec.get("risk_overrides")
        or exit_variant
        or entry_variant != "daily_trend_and_4h_structure"
    )
    indicator = spec.get("trend_indicator", "ema_200")
    smc_filter = spec.get("smc_filter")
    lineage = SMC_LINEAGES[smc_filter] if smc_filter else TREND_LINEAGES[indicator]
    trend_label = indicator.replace("_", "").upper()
    genome = {
        "lineage": lineage,
        "strategy_type": "research_rule_spec_v1",
        "research_only": True,
        "trading_style": "swing",
        "research_history_candles": step5b.RESEARCH_HISTORY_CANDLES,
        "research_entry_risk": dict(spec["research_entry_risk"]),
        "research_exit_policy": dict(spec["research_exit_policy"]),
        **(
            {"research_max_hold_minutes": spec["research_max_hold_minutes"]}
            if "research_max_hold_minutes" in spec
            else {}
        ),
        **risk,
        "rule_spec": {
            "version": "research_rule_spec_v1",
            "direction": "long",
            "trading_style": "swing",
            "entry_logic": "all",
            "exit_logic": "any",
            "entry_rules": entry_rules(entry_variant, indicator) + (
                [_rule(TREND_INTERVAL, "in_premium", "eq", False)]
                if smc_filter == "daily_not_in_premium"
                else []
            ),
            "exit_rules": exit_rules(exit_variant),
            "risk_rules": {},
            "required_features": [],
            "unresolved_rules": {"entry_rules": [], "exit_rules": []},
            "feature_specs": [],
            "feature_adapters": (
                {STRUCTURE_FEATURE: structure_adapter()}
                if entry_variant == "daily_trend_and_4h_structure"
                else {}
            ),
        },
    }
    provenance = {
        "origin": "system_hypothesis",
        "spec_version": spec_version,
        "strategy_family": STRATEGY_FAMILY,
        "hypothesis_source": (
            "operator proposal 2026-10-20 after BREAKOUT_TREND_NO_EDGE, "
            "MEAN_REVERSION_NO_EDGE and LIQUIDITY_SWEEP_NO_TRADES: fewer, "
            "larger trades on the daily trend with the exits that the "
            "short tests lacked"
        ),
        "gate": None,
        "known_simplifications": {
            "stop_model": (
                "2.0 x ATR(14) on 1d at entry, fixed for the trade "
                "(research_entry_risk)"
            ),
            "target": (
                "none; chandelier via research-exit-policy-v2 atr_trail: "
                "high since entry - 3 x ATR(14) on 1d, level only moves up, "
                "starts at the entry stop, no activation"
                if spec["research_exit_policy"]["policy_version"]
                == "research-exit-policy-v2"
                else "none; trailing 2 % activation / 6 % trail on price"
            ),
            "trailing_distance": (
                "ATR-based (chandelier)"
                if spec["research_exit_policy"]["policy_version"]
                == "research-exit-policy-v2"
                else "percent of price, not ATR (chandelier not available)"
            ),
            **(
                {
                    "entry": (
                        "daily trend only; no 4h structure, no EMA50 "
                        "filter (no EMA50 primitive yet)"
                    ),
                    "rule_exit": exit_variant or "none",
                    "sizing": (
                        "risk_per_trade_pct / ATR stop distance; cash and "
                        "position caps lifted to 50 % (research only)"
                    ),
                }
                if v3_like
                else {}
            ),
            "direction": "long only (research_rule_spec_v1)",
            "max_hold": (
                f"{spec['research_max_hold_minutes']} minutes "
                "(research_max_hold_minutes)"
                if "research_max_hold_minutes" in spec
                else "4320 minutes (trading_style=swing) caps every trend trade"
            ),
            "base_interval": (
                "1d is the only rule timeframe, so stop and chandelier are "
                "checked on closed daily candles"
                if entry_variant == "daily_trend_only"
                else "240m is the smallest rule timeframe, so stop and "
                "trailing are checked on closed 4h candles"
            ),
        },
        "risk_source": f"seed genome {RISK_LINEAGE} (sizing only)",
        **(
            {
                "derived_from": {
                    "lineage": TREND_LINEAGES["ema_200"],
                    "spec_version": "trend-following-candidates-v3",
                    "change": "EMA200 -> SMA200 in every rule (owner decision 2026-10-27)",
                }
            }
            if indicator != "ema_200"
            else {}
        ),
        **(
            {
                "derived_from": {
                    "lineage": TREND_LINEAGES["ema_200"],
                    "spec_version": "trend-following-candidates-v3",
                    "change": (
                        "added SMC entry filter: daily close not in premium "
                        "(owner decision 2026-10-28, SMC only as a filter)"
                    ),
                },
                "smc_role": "filter_only",
            }
            if smc_filter
            else {}
        ),
        **(
            {"risk_overrides": dict(spec["risk_overrides"])}
            if "risk_overrides" in spec
            else {}
        ),
    }
    fingerprint = canonical_fingerprint(
        {
            "spec_version": spec_version,
            "genome": genome,
            "provenance": provenance,
        }
    )
    return [
        {
            "label": "A",
            "id": uuid5(
                NAMESPACE_URL,
                "tradingcenter:trend-following-candidate:" + fingerprint,
            ),
            "fingerprint": fingerprint,
            "title": (
                f"trend_following A: 1d close above {trend_label} with bullish 4h "
                "structure; 2 x ATR stop, 6 % trailing, no fixed target"
            ),
            "strategy_type": "research_rule_spec_v1",
            "lineage": lineage,
            "hypothesis": {
                "statement": (
                    "BTC returns come from a few long daily trends; buying "
                    f"only while the daily close is above {trend_label} and the 4h "
                    "structure is bullish, with an ATR stop and a trailing "
                    "exit, keeps the winners that fixed targets cut short "
                    "and makes the 0.30 % round trip small against the move"
                ),
                "direction": "long",
                "trading_style": "swing",
                "uncertainties": [
                    (
                        "72 h maximum hold cuts trend trades"
                        if "research_max_hold_minutes" not in spec
                        else f"{spec['research_max_hold_minutes'] // 1440}-day"
                        " maximum hold still caps long trends"
                    ),
                    (
                        "chandelier on daily candles; no partial exits"
                        if spec["research_exit_policy"]["policy_version"]
                        == "research-exit-policy-v2"
                        else "percent trailing instead of ATR trailing"
                    ),
                    "few trades per 90-day window",
                ],
            },
            "evidence": {
                "origin": "system_hypothesis",
                "provenance": provenance,
                "manual_design_fingerprint": fingerprint,
                "design_version": spec_version,
            },
            "genome": genome,
        }
    ]


COMMANDS = {
    name: step5b.COMMANDS[name]
    for name in ("plan", "create", "validate", "persist", "diagnose", "report")
}


def main() -> None:
    parser = argparse.ArgumentParser(
        description=(
            "Short trend-following test through the step 5b chain. "
            "Research-only; zero PAPER/LIVE authority."
        )
    )
    parser.add_argument("command", choices=sorted(COMMANDS))
    parser.add_argument("--only", help="Candidate labels (only A exists).")
    parser.add_argument("--candidate", help="diagnose: one candidate label.")
    parser.add_argument("--symbol", help="diagnose: one symbol, e.g. BTC/USD.")
    parser.add_argument("--previous-candidate-id")
    parser.add_argument("--apply", action="store_true")
    parser.add_argument("--force", action="store_true")
    parser.add_argument(
        "--output-dir", default="/var/lib/tradingcenter/trend-following"
    )
    parser.add_argument("--output", help="Write the command result as JSON.")
    parser.add_argument(
        "--diagnosis-file",
        help="persist: store this `diagnose --output` file in the summaries.",
    )
    parser.add_argument(
        "--days",
        type=int,
        default=30,
        help=(
            "diagnose: trailing days for per-rule pass rates (daily rules "
            "need more than the 3-day default of the 15m tests)."
        ),
    )
    parser.add_argument(
        "--spec",
        choices=sorted(name.rsplit("-", 1)[-1] for name in SPEC_VERSIONS),
        default=SPEC_VERSION.rsplit("-", 1)[-1],
        help="Frozen candidate spec version (default: latest).",
    )
    args = parser.parse_args()
    spec_version = f"trend-following-candidates-{args.spec}"

    # The reused commands read these module globals for run summaries and
    # experiment fingerprints.
    step5b.SPEC_VERSION = spec_version
    step5b.RUN_SUMMARY_KEY = "trend_following_run_v1"
    candidates = step5b._selected(
        build_candidates(spec_version), args.candidate or args.only
    )
    payload = asyncio.run(COMMANDS[args.command](args, candidates))
    text = json.dumps(payload, indent=2, sort_keys=True, default=str)
    if args.output:
        Path(args.output).write_text(text + "\n", encoding="utf-8")
        print(f"output={args.output}")
    if args.command in {"plan", "report"}:
        print(text)


if __name__ == "__main__":
    main()
