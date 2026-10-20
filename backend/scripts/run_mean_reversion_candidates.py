"""Short mean_reversion test: the balanced-day research profile as one candidate.

The balanced-day entry gate (agent_strategy_research_gates._balanced_gate) has
a single branch, so one research_rule_spec_v1 candidate expresses it exactly.
Its one cross-feature comparison (close <= vwap_20) is a verified
derived_expression feature adapter. Every subcommand reuses the step 5b
implementation in run_breakout_trend_candidates.py unchanged (validate with
PostgreSQL checkpoints, persist, diagnose, report); only the candidate spec
differs. Spec v2 adds a VWAP exit and lowers the take-profit; v1 stays
reproducible with --spec v1. There is no baseline subcommand: the balanced-day
seed requires Macro, which has no point-in-time history, so its FAITHFUL replay
cannot BUY.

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

from app.services.agent_strategy_research import (
    get_agent_strategy_research_profile,
)
from app.services.knowledge_bank import canonical_fingerprint

_BREAKOUT_PATH = Path(__file__).with_name("run_breakout_trend_candidates.py")
_SPEC = importlib.util.spec_from_file_location(
    "run_breakout_trend_candidates", _BREAKOUT_PATH
)
step5b = importlib.util.module_from_spec(_SPEC)
_SPEC.loader.exec_module(step5b)

SPEC_VERSION = "mean-reversion-candidates-v6"
PROFILE_LINEAGE = "balanced-day"
PROFILE_FAMILY = "mean_reversion"
INTERVAL = 15
VWAP_FEATURE = "close_at_or_below_vwap_20"
VWAP_EXIT_FEATURE = "close_above_vwap_20"
# Seed stop is already 2.0%; the seed's take_profit_rr 2.1 is lowered for the
# short tests. v1: target +3.0%, stop/target/max hold only. v2: target +2.4%
# and a VWAP exit. v3: target +2.0% (RR 1.0), stop/target/max hold only like
# v1. v4: v1 entries and stop with research-exit-policy-v2 (scale-out,
# breakeven, ATR trail) and an unreachable target. v5: v4 with the ATR
# trail activated at +1R. v6: v1's design on 1h signals (stop 3 %, RR 1.5,
# 168 h hold, still evaluated every 15 min). Frozen: v1 must keep
# producing candidate 28df8de0; v1-v3 ids must not change.
SPEC_VERSIONS: dict[str, dict[str, Any]] = {
    "mean-reversion-candidates-v1": {
        "risk_overrides": {"take_profit_rr": 1.5},
        "vwap_exit": False,
    },
    "mean-reversion-candidates-v2": {
        "risk_overrides": {"take_profit_rr": 1.2},
        "vwap_exit": True,
    },
    "mean-reversion-candidates-v3": {
        "risk_overrides": {"take_profit_rr": 1.0},
        "vwap_exit": False,
    },
    # The genome's take_profit_rr feeds Risk Guard in replay and cannot be
    # null with a percent stop, so RR 10 (+20 % within the 72 h hold) stands
    # in for "no fixed target". The ATR trail uses 60m because 2 x ATR(15m)
    # is well under the 2 % stop and would replace it from the first candle.
    "mean-reversion-candidates-v4": {
        "risk_overrides": {"take_profit_rr": 10.0},
        "vwap_exit": False,
        "exit_policy": {
            "policy_version": "research-exit-policy-v2",
            "partial_exit": {"trigger_r": 1.0, "fraction": 0.5},
            "breakeven": {"trigger_r": 1.5, "offset_r": 0.1},
            "atr_trail": {"atr_multiple": 2.0, "atr_timeframe": 60},
        },
    },
    # v4 showed the trail sat above the 2 % stop right after entry and
    # closed 248 of 256 trades before +1R. v5 changes only that: the trail
    # starts once the high is +1R above the entry, i.e. with the scale-out.
    "mean-reversion-candidates-v5": {
        "risk_overrides": {"take_profit_rr": 10.0},
        "vwap_exit": False,
        "exit_policy": {
            "policy_version": "research-exit-policy-v2",
            "partial_exit": {"trigger_r": 1.0, "fraction": 0.5},
            "breakeven": {"trigger_r": 1.5, "offset_r": 0.1},
            "atr_trail": {
                "atr_multiple": 2.0,
                "atr_timeframe": 60,
                "activation_r": 1.0,
            },
        },
    },
    # v6: every rule on the closed 1h candle instead of 15m; stop 3 % and
    # target RR 1.5 (+4.5 %); 168 h research max hold; no VWAP exit, no
    # scale-out or trailing. Decisions stay every 15 minutes.
    "mean-reversion-candidates-v6": {
        "risk_overrides": {"stop_loss_pct": 0.03, "take_profit_rr": 1.5},
        "vwap_exit": False,
        "signal_interval": 60,
        "research_max_hold_minutes": 10080,
    },
}


def balanced_gate_rules(interval: int = INTERVAL) -> list[dict[str, Any]]:
    """The single branch of agent_strategy_research_gates._balanced_gate."""

    def rule(feature: str, operator: str, value: Any) -> dict[str, Any]:
        return {
            "timeframe_minutes": interval,
            "feature": feature,
            "operator": operator,
            "value": value,
        }

    return [
        rule("rsi_divergence", "eq", "bullish"),
        rule(VWAP_FEATURE, "eq", True),
        rule("nearest_support_strength", "gte", 70),
        rule("nearest_support_distance_pct", "lte", 1),
        rule("ema_200_warmup_complete", "eq", True),
    ]


def vwap_adapter() -> dict[str, Any]:
    return _vwap_comparison(VWAP_FEATURE, "lte")


def vwap_exit_adapter() -> dict[str, Any]:
    # Strictly above, not >=: an exit signal outranks entry in
    # research_rule_spec_v1, so >= would also veto entries at close == vwap_20
    # and change the entry rules.
    return _vwap_comparison(VWAP_EXIT_FEATURE, "gt")


def vwap_exit_rules(interval: int = INTERVAL) -> list[dict[str, Any]]:
    return [
        {
            "timeframe_minutes": interval,
            "feature": VWAP_EXIT_FEATURE,
            "operator": "eq",
            "value": True,
        }
    ]


def _vwap_comparison(feature_key: str, operator: str) -> dict[str, Any]:
    return {
        "feature_key": feature_key,
        "mode": "derived_expression",
        "value_type": "boolean",
        "expression": {
            "op": operator,
            "args": [{"field": "close_price"}, {"field": "vwap_20"}],
        },
        "primitive_features": ["close_price", "vwap_20"],
    }


def build_candidates(spec_version: str | None = None) -> list[dict[str, Any]]:
    spec_version = spec_version or SPEC_VERSION
    spec = SPEC_VERSIONS[spec_version]
    risk_overrides = spec["risk_overrides"]
    vwap_exit = spec["vwap_exit"]
    profile = get_agent_strategy_research_profile(PROFILE_LINEAGE)
    if profile.get("strategy_family") != PROFILE_FAMILY:
        raise SystemExit("balanced-day profile is not mean_reversion")
    if profile.get("entry_runtime_status") != "research_testable":
        raise SystemExit("mean_reversion entry is not research_testable")
    if profile.get("required_new_features"):
        raise SystemExit("mean_reversion still declares new features")

    seed = step5b._seed_genome(PROFILE_LINEAGE)
    risk = {
        key: seed[key] for key in step5b.SEED_RISK_KEYS if key in seed
    }
    risk.update(risk_overrides)
    exit_policy = spec.get("exit_policy")
    signal_interval = int(spec.get("signal_interval", INTERVAL))
    lineage = f"mean-reversion-{signal_interval}m"
    entry_rules = balanced_gate_rules(signal_interval)
    feature_adapters = {VWAP_FEATURE: vwap_adapter()}
    if vwap_exit:
        feature_adapters[VWAP_EXIT_FEATURE] = vwap_exit_adapter()
    genome = {
        "lineage": lineage,
        "strategy_type": "research_rule_spec_v1",
        "research_only": True,
        "trading_style": "swing",
        "research_history_candles": step5b.RESEARCH_HISTORY_CANDLES,
        "research_evaluation_interval_minutes": INTERVAL,
        **risk,
        "rule_spec": {
            "version": "research_rule_spec_v1",
            "direction": "long",
            "trading_style": "swing",
            "entry_logic": "all",
            "exit_logic": "any",
            "entry_rules": entry_rules,
            "exit_rules": (
                vwap_exit_rules(signal_interval) if vwap_exit else []
            ),
            "risk_rules": {},
            "required_features": [],
            "unresolved_rules": {"entry_rules": [], "exit_rules": []},
            "feature_specs": [],
            "feature_adapters": feature_adapters,
        },
    }
    if exit_policy is not None:
        # Only v4+ carry the field, so v1-v3 genomes and ids are unchanged.
        genome["research_exit_policy"] = dict(exit_policy)
    if spec.get("research_max_hold_minutes") is not None:
        # Only v6+: the replay otherwise caps swing trades at 72 h.
        genome["research_max_hold_minutes"] = int(
            spec["research_max_hold_minutes"]
        )
    provenance = {
        "origin": "system_hypothesis",
        "spec_version": spec_version,
        "profile_module": "app.services.agent_strategy_research",
        "profile_lineage": PROFILE_LINEAGE,
        "strategy_family": PROFILE_FAMILY,
        "profile_fingerprint": canonical_fingerprint(profile),
        "gate": (
            "app.services.agent_strategy_research_gates._balanced_gate"
        ),
        "known_simplifications": {
            "stop_model": (
                "stop_loss_pct instead of support invalidation "
                "(MISSING_ATR_STOP_IN_GENOME)"
            ),
            "direction": "long only (research_rule_spec_v1)",
            "exit": (
                "stop_loss_pct/take_profit_rr, or close > vwap_20"
                if vwap_exit
                else "stop_loss_pct/take_profit_rr only; no VWAP exit"
            ),
            "max_hold": "4320 minutes (trading_style=swing)",
        },
        "risk_source": f"seed genome {PROFILE_LINEAGE}",
        "risk_overrides": dict(risk_overrides),
    }
    if exit_policy is not None:
        activation = exit_policy.get("atr_trail", {}).get("activation_r")
        provenance["known_simplifications"]["exit"] = (
            "stop_loss_pct 2 %, research-exit-policy-v2: sell 50 % at +1R, "
            "stop to +0.1R at +1.5R, trail 2 x ATR(60m) from the high"
            + (f" once the high is +{activation}R" if activation else "")
            + "; take_profit_rr 10 stands in for no fixed target"
        )
    if signal_interval != INTERVAL:
        provenance["known_simplifications"]["signal_timeframe"] = (
            f"all rules on the closed {signal_interval}m candle, decisions "
            f"every {INTERVAL} minutes"
        )
        provenance["known_simplifications"]["max_hold"] = (
            f"{genome.get('research_max_hold_minutes')} minutes "
            "(research_max_hold_minutes)"
        )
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
                "tradingcenter:mean-reversion-candidate:" + fingerprint,
            ),
            "fingerprint": fingerprint,
            "title": (
                f"mean_reversion A: {signal_interval}m bullish RSI divergence "
                "below VWAP near strong support (balanced-day profile)"
            ),
            "strategy_type": "research_rule_spec_v1",
            "lineage": lineage,
            "hypothesis": {
                "statement": profile["entry_hypothesis"],
                "direction": "long",
                "trading_style": "swing",
                "uncertainties": [
                    "MISSING_ATR_STOP_IN_GENOME",
                    (
                        "VWAP exit on 15m closes"
                        if vwap_exit
                        else "no VWAP exit; fixed take-profit"
                    ),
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
            "Short mean_reversion test: the balanced-day profile as one "
            "research_rule_spec_v1 candidate through the step 5b chain. "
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
        "--output-dir", default="/var/lib/tradingcenter/mean-reversion"
    )
    parser.add_argument("--output", help="Write the command result as JSON.")
    parser.add_argument(
        "--diagnosis-file",
        help="persist: store this `diagnose --output` file in the summaries.",
    )
    parser.add_argument(
        "--days",
        type=int,
        default=3,
        help="diagnose: trailing days for per-rule pass rates.",
    )
    parser.add_argument(
        "--spec",
        choices=sorted(name.rsplit("-", 1)[-1] for name in SPEC_VERSIONS),
        default=SPEC_VERSION.rsplit("-", 1)[-1],
        help="Frozen candidate spec version (default: latest).",
    )
    args = parser.parse_args()
    spec_version = f"mean-reversion-candidates-{args.spec}"

    # The reused commands read these module globals for run summaries and
    # experiment fingerprints.
    step5b.SPEC_VERSION = spec_version
    step5b.RUN_SUMMARY_KEY = "mean_reversion_run_v1"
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
