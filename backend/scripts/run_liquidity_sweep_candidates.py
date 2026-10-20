"""Short liquidity_sweep test: the conservative-day research profile as candidates.

The conservative-day entry gate (agent_strategy_research_gates._conservative_gate)
has two branches, one per timeframe (15m or 60m). research_rule_spec_v1 cannot
express OR across timeframes (RESEARCH_RULE_LANGUAGE_CANNOT_EXPRESS_OR), so each
branch becomes one candidate: A (15m) and B (60m). Every condition compares a
feature with a constant, so no feature adapters are needed. Every subcommand
reuses the step 5b implementation in run_breakout_trend_candidates.py unchanged
(validate with PostgreSQL checkpoints, persist, diagnose, report); only the
candidate spec differs. There is no baseline subcommand, as for mean_reversion.
Spec v1 equals the gate exactly and produced no trades; v2 relaxes three
thresholds (support strength, support distance, volume) and therefore no
longer equals the gate. v1 stays reproducible with --spec v1.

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

SPEC_VERSION = "liquidity-sweep-candidates-v2"
PROFILE_LINEAGE = "conservative-day"
PROFILE_FAMILY = "liquidity_sweep_reversal"
EVALUATION_INTERVAL = 15
# Label -> gate branch timeframe.
BRANCHES = {"A": 15, "B": 60}
# The seed's stop 1.5% / take_profit_rr 2.4 are replaced by the short-test
# settings shared with breakout-trend and mean_reversion (target +3.0%).
RISK_OVERRIDES = {"stop_loss_pct": 0.02, "take_profit_rr": 1.5}
# The gate's thresholds (v1).
GATE_THRESHOLDS = {
    "volume_ratio_20": 1,
    "nearest_support_strength": 70,
    "nearest_support_distance_pct": 1,
}
# v1 is the gate; v2 relaxes three thresholds after v1 produced no trades.
# liquidity_sweep_reclaim, macd_histogram > 0 and EMA200 readiness stay.
SPEC_VERSIONS: dict[str, dict[str, Any]] = {
    "liquidity-sweep-candidates-v1": {"threshold_overrides": {}},
    "liquidity-sweep-candidates-v2": {
        "threshold_overrides": {
            "volume_ratio_20": 0.8,
            "nearest_support_strength": 50,
            "nearest_support_distance_pct": 2,
        },
    },
}


def conservative_gate_rules(
    interval: int,
    thresholds: dict[str, Any] | None = None,
) -> list[dict[str, Any]]:
    """One branch of agent_strategy_research_gates._conservative_gate.

    ``thresholds`` overrides the gate's volume and support thresholds.
    """
    limits = {**GATE_THRESHOLDS, **(thresholds or {})}

    def rule(feature: str, operator: str, value: Any) -> dict[str, Any]:
        return {
            "timeframe_minutes": interval,
            "feature": feature,
            "operator": operator,
            "value": value,
        }

    return [
        rule("liquidity_sweep_reclaim", "eq", True),
        rule("volume_ratio_20", "gte", limits["volume_ratio_20"]),
        rule("macd_histogram", "gt", 0),
        rule(
            "nearest_support_strength",
            "gte",
            limits["nearest_support_strength"],
        ),
        rule(
            "nearest_support_distance_pct",
            "lte",
            limits["nearest_support_distance_pct"],
        ),
        rule("ema_200_warmup_complete", "eq", True),
    ]


def build_candidates(spec_version: str | None = None) -> list[dict[str, Any]]:
    spec_version = spec_version or SPEC_VERSION
    risk_overrides = dict(RISK_OVERRIDES)
    threshold_overrides = SPEC_VERSIONS[spec_version]["threshold_overrides"]
    profile = get_agent_strategy_research_profile(PROFILE_LINEAGE)
    if profile.get("strategy_family") != PROFILE_FAMILY:
        raise SystemExit("conservative-day profile is not liquidity_sweep")
    if profile.get("entry_runtime_status") != "research_testable":
        raise SystemExit("liquidity_sweep entry is not research_testable")
    if profile.get("required_new_features"):
        raise SystemExit("liquidity_sweep still declares new features")

    seed = step5b._seed_genome(PROFILE_LINEAGE)
    risk = {
        key: seed[key] for key in step5b.SEED_RISK_KEYS if key in seed
    }
    risk.update(risk_overrides)
    candidates = []
    for label, interval in BRANCHES.items():
        lineage = f"liquidity-sweep-{interval}m"
        genome = {
            "lineage": lineage,
            "strategy_type": "research_rule_spec_v1",
            "research_only": True,
            "trading_style": "swing",
            "research_history_candles": step5b.RESEARCH_HISTORY_CANDLES,
            "research_evaluation_interval_minutes": EVALUATION_INTERVAL,
            **risk,
            "rule_spec": {
                "version": "research_rule_spec_v1",
                "direction": "long",
                "trading_style": "swing",
                "entry_logic": "all",
                "exit_logic": "any",
                "entry_rules": conservative_gate_rules(
                    interval, threshold_overrides
                ),
                "exit_rules": [],
                "risk_rules": {},
                "required_features": [],
                "unresolved_rules": {"entry_rules": [], "exit_rules": []},
                "feature_specs": [],
                "feature_adapters": {},
            },
        }
        provenance = {
            "origin": "system_hypothesis",
            "spec_version": spec_version,
            "profile_module": "app.services.agent_strategy_research",
            "profile_lineage": PROFILE_LINEAGE,
            "strategy_family": PROFILE_FAMILY,
            "profile_fingerprint": canonical_fingerprint(profile),
            "gate": (
                "app.services.agent_strategy_research_gates"
                "._conservative_gate"
            ),
            "gate_branch": f"{interval}m",
            "known_simplifications": {
                "stop_model": (
                    "stop_loss_pct instead of below_liquidity_sweep_low "
                    "with ATR buffer (MISSING_ATR_STOP_IN_GENOME)"
                ),
                "direction": "long only (research_rule_spec_v1)",
                "branches": (
                    "one candidate per gate branch "
                    "(RESEARCH_RULE_LANGUAGE_CANNOT_EXPRESS_OR)"
                ),
                "exit": "stop_loss_pct/take_profit_rr only",
                "max_hold": "4320 minutes (trading_style=swing)",
            },
            "risk_source": f"seed genome {PROFILE_LINEAGE}",
            "risk_overrides": dict(risk_overrides),
        }
        if threshold_overrides:
            # Absent in v1 so its fingerprint and candidate ids stay frozen.
            provenance["threshold_overrides"] = dict(threshold_overrides)
            provenance["gate_thresholds"] = dict(GATE_THRESHOLDS)
        fingerprint = canonical_fingerprint(
            {
                "spec_version": spec_version,
                "genome": genome,
                "provenance": provenance,
            }
        )
        candidates.append(
            {
                "label": label,
                "id": uuid5(
                    NAMESPACE_URL,
                    "tradingcenter:liquidity-sweep-candidate:" + fingerprint,
                ),
                "fingerprint": fingerprint,
                "title": (
                    f"liquidity_sweep {label}: {interval}m sweep below the "
                    "last swing low and close back above it, with volume, "
                    "MACD and strong support (conservative-day profile)"
                ),
                "strategy_type": "research_rule_spec_v1",
                "lineage": lineage,
                "hypothesis": {
                    "statement": profile["entry_hypothesis"],
                    "direction": "long",
                    "trading_style": "swing",
                    "uncertainties": [
                        "MISSING_ATR_STOP_IN_GENOME",
                        "fixed stop and take-profit",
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
        )
    return candidates


COMMANDS = {
    name: step5b.COMMANDS[name]
    for name in ("plan", "create", "validate", "persist", "diagnose", "report")
}


def main() -> None:
    parser = argparse.ArgumentParser(
        description=(
            "Short liquidity_sweep test: the conservative-day profile as "
            "research_rule_spec_v1 candidates through the step 5b chain. "
            "Research-only; zero PAPER/LIVE authority."
        )
    )
    parser.add_argument("command", choices=sorted(COMMANDS))
    parser.add_argument("--only", help="Candidate labels, e.g. A or A,B.")
    parser.add_argument("--candidate", help="diagnose: one candidate label.")
    parser.add_argument("--symbol", help="diagnose: one symbol, e.g. BTC/USD.")
    parser.add_argument("--previous-candidate-id")
    parser.add_argument("--apply", action="store_true")
    parser.add_argument("--force", action="store_true")
    parser.add_argument(
        "--output-dir", default="/var/lib/tradingcenter/liquidity-sweep"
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
    spec_version = f"liquidity-sweep-candidates-{args.spec}"

    # The reused commands read these module globals for run summaries and
    # experiment fingerprints.
    step5b.SPEC_VERSION = spec_version
    step5b.RUN_SUMMARY_KEY = "liquidity_sweep_run_v1"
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
