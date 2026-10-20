"""Short mean_reversion test: the balanced-day research profile as one candidate.

The balanced-day entry gate (agent_strategy_research_gates._balanced_gate) has
a single branch, so one research_rule_spec_v1 candidate expresses it exactly.
Its one cross-feature comparison (close <= vwap_20) is a verified
derived_expression feature adapter. Every subcommand reuses the step 5b
implementation in run_breakout_trend_candidates.py unchanged (validate with
PostgreSQL checkpoints, persist, diagnose, report); only the candidate spec
differs. There is no baseline subcommand: the balanced-day seed requires Macro,
which has no point-in-time history, so its FAITHFUL replay cannot BUY.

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

SPEC_VERSION = "mean-reversion-candidates-v1"
PROFILE_LINEAGE = "balanced-day"
PROFILE_FAMILY = "mean_reversion"
INTERVAL = 15
VWAP_FEATURE = "close_at_or_below_vwap_20"
# Seed stop is already 2.0%; the seed's take_profit_rr 2.1 is lowered to 1.5
# (target +3.0%) for the short test.
RISK_OVERRIDES = {"take_profit_rr": 1.5}


def balanced_gate_rules() -> list[dict[str, Any]]:
    """The single branch of agent_strategy_research_gates._balanced_gate."""

    def rule(feature: str, operator: str, value: Any) -> dict[str, Any]:
        return {
            "timeframe_minutes": INTERVAL,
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
    return {
        "feature_key": VWAP_FEATURE,
        "mode": "derived_expression",
        "value_type": "boolean",
        "expression": {
            "op": "lte",
            "args": [{"field": "close_price"}, {"field": "vwap_20"}],
        },
        "primitive_features": ["close_price", "vwap_20"],
    }


def build_candidates() -> list[dict[str, Any]]:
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
    risk.update(RISK_OVERRIDES)
    lineage = f"mean-reversion-{INTERVAL}m"
    entry_rules = balanced_gate_rules()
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
            "exit_rules": [],
            "risk_rules": {},
            "required_features": [],
            "unresolved_rules": {"entry_rules": [], "exit_rules": []},
            "feature_specs": [],
            "feature_adapters": {VWAP_FEATURE: vwap_adapter()},
        },
    }
    provenance = {
        "origin": "system_hypothesis",
        "spec_version": SPEC_VERSION,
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
            "exit": "stop_loss_pct/take_profit_rr only; no VWAP exit",
            "max_hold": "4320 minutes (trading_style=swing)",
        },
        "risk_source": f"seed genome {PROFILE_LINEAGE}",
        "risk_overrides": dict(RISK_OVERRIDES),
    }
    fingerprint = canonical_fingerprint(
        {
            "spec_version": SPEC_VERSION,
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
                f"mean_reversion A: {INTERVAL}m bullish RSI divergence "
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
                    "no VWAP exit; fixed take-profit",
                ],
            },
            "evidence": {
                "origin": "system_hypothesis",
                "provenance": provenance,
                "manual_design_fingerprint": fingerprint,
                "design_version": SPEC_VERSION,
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
        "--days",
        type=int,
        default=3,
        help="diagnose: trailing days for per-rule pass rates.",
    )
    args = parser.parse_args()

    # The reused commands read these module globals for run summaries and
    # experiment fingerprints.
    step5b.SPEC_VERSION = SPEC_VERSION
    step5b.RUN_SUMMARY_KEY = "mean_reversion_run_v1"
    candidates = step5b._selected(
        build_candidates(), args.candidate or args.only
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
