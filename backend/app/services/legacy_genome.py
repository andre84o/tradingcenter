"""Legacy genome comparability for the Strategy Advisor (phase 3).

Older PAPER agents carry genomes that predate keys such as ``entry_cash_pct``.
The runtime deliberately keeps those keys absent (the seed sync preserves
absence) and applies fixed defaults at evaluation time, so a stored genome is
not the behaviour the agent actually runs with. This module makes that gap
explicit without ever touching the stored genome:

* the stored genome and its fingerprint remain the agent's identity, exactly
  as decisions, outcomes and Strategy Versions record it;
* the *effective* genome is the stored genome plus the documented runtime
  defaults, with a separate descriptive fingerprint;
* keys are classified as signal keys (read by the deterministic signal path,
  never by sizing) or sizing keys (read only by Risk Guard), so a hypothesis
  can be judged against the frozen seed parent on the evidence that actually
  depends on it.

A parameter hypothesis is replay-faithful for a legacy agent only when every
key the hypothesis depends on equals the seed parent. Sizing hypotheses from
a legacy agent are therefore blocked, matching the autonomous track's
``paper_genome_parent_mismatch`` rule, while signal hypotheses may proceed
when the signal keys match.
"""

from __future__ import annotations

from copy import deepcopy
from decimal import Decimal, InvalidOperation
from typing import Any

from app.services.agent_strategy import SCORE_NORMALIZATION_LEGACY_V1
from app.services.knowledge_bank import canonical_fingerprint
from app.services.risk import DEFAULT_MAX_EVENT_RISK


LEGACY_GENOME_VERSION = "legacy-genome-comparability-v1"

# Runtime defaults applied when a key is absent. Values mirror
# evaluate_risk (risk.py) and evaluate_agent_signal (agent_strategy.py);
# tests/test_legacy_genome.py asserts they stay in sync with the source.
RISK_RUNTIME_DEFAULTS: dict[str, str] = {
    "max_event_risk": str(DEFAULT_MAX_EVENT_RISK),
    "min_confidence": "0.35",
    "max_drawdown_pct": "0.20",
    "cooldown_minutes": "30",
    "stop_loss_pct": "0.02",
    "risk_per_trade_pct": "0.01",
    "max_position_pct": "0.20",
    "entry_cash_pct": "1.0",
    "take_profit_rr": "2.0",
    "min_notional_usd": "5",
}
SIGNAL_RUNTIME_DEFAULTS: dict[str, Any] = {
    "entry_threshold": "0.35",
    "exit_threshold": "0.30",
    "score_normalization_policy": SCORE_NORMALIZATION_LEGACY_V1,
}

# Keys the deterministic signal path reads (agent_strategy.evaluate_agent_signal
# and the registered strategy evaluators). Changing them changes BUY/SELL/HOLD.
SIGNAL_KEYS: frozenset[str] = frozenset(
    {
        "weights",
        "timeframe_weights",
        "entry_threshold",
        "exit_threshold",
        "higher_timeframe_entry_filter",
        "score_normalization_policy",
        "required_components",
        "required_component_gate_policy",
        "strategy_type",
        "trading_style",
    }
)
# Keys only Risk Guard reads. They change sizing, stops, cooldown and the
# realised outcome of a trade, never whether a signal fires.
SIZING_KEYS: frozenset[str] = frozenset(
    {
        "min_confidence",
        "max_event_risk",
        "max_drawdown_pct",
        "cooldown_minutes",
        "stop_loss_pct",
        "risk_per_trade_pct",
        "max_position_pct",
        "entry_cash_pct",
        "take_profit_rr",
        "min_notional_usd",
    }
)

RELATION_EQUAL = "equal"
RELATION_LEGACY_SIZING = "legacy_sizing_only"
RELATION_MUTATED = "mutated"

# min_confidence is read by Risk Guard but it gates the same BUY the signal
# produced (confidence = |score|); a hypothesis on it depends on signal keys.
_PARAMETER_DEPENDENCY_OVERRIDES: dict[str, frozenset[str]] = {
    "min_confidence": SIGNAL_KEYS | {"min_confidence"},
    "score_normalization_policy": SIGNAL_KEYS,
}


def _d(value: Any) -> Decimal | None:
    if value is None or isinstance(value, bool):
        return None
    try:
        parsed = Decimal(str(value))
    except (InvalidOperation, ValueError):
        return None
    return parsed if parsed.is_finite() else None


def values_equal(left: Any, right: Any) -> bool:
    left_d, right_d = _d(left), _d(right)
    if left_d is not None and right_d is not None:
        return left_d == right_d
    return left == right


def effective_runtime_genome(genome: dict[str, Any]) -> tuple[dict[str, Any], dict[str, Any]]:
    """Return (effective genome, filled defaults) without mutating ``genome``."""

    effective = deepcopy(genome)
    filled: dict[str, Any] = {}
    for key, default in {**SIGNAL_RUNTIME_DEFAULTS, **RISK_RUNTIME_DEFAULTS}.items():
        if key not in effective or effective.get(key) is None:
            effective[key] = default
            filled[key] = default
    return effective, filled


def parameter_dependencies(parameter: str) -> frozenset[str]:
    """Keys whose equality with the parent decides replay faithfulness."""

    root = str(parameter or "").split(".", 1)[0]
    if root in _PARAMETER_DEPENDENCY_OVERRIDES:
        return _PARAMETER_DEPENDENCY_OVERRIDES[root]
    if root in SIGNAL_KEYS:
        return SIGNAL_KEYS
    if root in SIZING_KEYS:
        # Outcome economics depend on every key: signals decide when, sizing
        # decides how much, stops decide how the trade ends.
        return SIGNAL_KEYS | SIZING_KEYS
    return SIGNAL_KEYS | SIZING_KEYS


def classify_parent_relation(
    *,
    agent_genome: dict[str, Any],
    parent_genome: dict[str, Any],
) -> dict[str, Any]:
    """Compare a stored agent genome with its frozen seed parent."""

    stored = dict(agent_genome or {})
    parent = {key: value for key, value in (parent_genome or {}).items() if key != "lineage"}
    effective, filled = effective_runtime_genome(stored)
    missing_keys = sorted(key for key in parent if key not in stored or stored.get(key) is None)
    differing = sorted(
        key
        for key, value in parent.items()
        if not values_equal(stored.get(key), value)
    )
    differing_signal = [key for key in differing if key in SIGNAL_KEYS]
    differing_sizing = [key for key in differing if key in SIZING_KEYS]
    # A legacy agent runs the runtime default for the missing key, which
    # differs from the seed value; report both so the difference is explicit.
    effective_vs_parent = {
        key: {
            "stored": stored.get(key),
            "runtime_effective": effective.get(key),
            "seed_parent": parent.get(key),
        }
        for key in differing
    }
    if not differing:
        relation = RELATION_EQUAL
    elif not differing_signal and set(differing) == set(missing_keys) and set(differing) <= SIZING_KEYS:
        relation = RELATION_LEGACY_SIZING
    else:
        relation = RELATION_MUTATED
    return {
        "version": LEGACY_GENOME_VERSION,
        "relation": relation,
        "legacy": bool(missing_keys),
        "missing_keys": missing_keys,
        "filled_runtime_defaults": {key: filled[key] for key in missing_keys if key in filled},
        "differing_keys": differing,
        "differing_signal_keys": differing_signal,
        "differing_sizing_keys": differing_sizing,
        "signal_equivalent_to_parent": not differing_signal,
        "sizing_equivalent_to_parent": not differing_sizing,
        "effective_vs_parent": effective_vs_parent,
        "stored_genome_fingerprint": canonical_fingerprint(stored) if stored else None,
        "effective_genome_fingerprint": canonical_fingerprint(effective) if stored else None,
        "parent_genome_fingerprint": canonical_fingerprint(parent_genome) if parent_genome else None,
        "identity_basis": "stored_genome_fingerprint",
        "genome_mutation": False,
    }


def replay_faithfulness_blockers(
    *,
    relation: dict[str, Any],
    parameter: str,
) -> list[str]:
    """Blockers for validating ``parameter`` against the seed parent.

    Empty when every key the hypothesis depends on equals the parent. An
    explicitly mutated genome blocks every hypothesis (it is a different
    strategy). A legacy sizing-only difference (keys absent, runtime
    defaults applied) never blocks a signal-key hypothesis, because the
    signal path provably does not read sizing keys; it always blocks a
    sizing-key hypothesis, because realised outcomes depend on it.
    """

    differing = sorted(relation.get("differing_keys") or [])
    if not differing:
        return []
    if relation.get("relation") != RELATION_LEGACY_SIZING:
        # An explicitly mutated genome is a different strategy, whatever the
        # parameter: its PAPER evidence does not motivate a seed-parent child.
        return ["agent_genome_differs_from_seed_parent:" + ",".join(differing)]
    dependencies = parameter_dependencies(parameter)
    violated = [key for key in differing if key in dependencies]
    if not violated:
        return []
    return ["legacy_genome_sizing_not_replay_faithful:" + ",".join(violated)]


__all__ = [
    "LEGACY_GENOME_VERSION",
    "RELATION_EQUAL",
    "RELATION_LEGACY_SIZING",
    "RELATION_MUTATED",
    "RISK_RUNTIME_DEFAULTS",
    "SIGNAL_KEYS",
    "SIGNAL_RUNTIME_DEFAULTS",
    "SIZING_KEYS",
    "classify_parent_relation",
    "effective_runtime_genome",
    "parameter_dependencies",
    "replay_faithfulness_blockers",
    "values_equal",
]
