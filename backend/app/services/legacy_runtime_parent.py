"""Versioned legacy runtime parent for faithful replay (phase 4).

A ``legacy_sizing_only`` agent stores a genome that lacks sizing keys the
seed carries (``entry_cash_pct`` and friends) and runs with Risk Guard's
fixed defaults instead. Validating a hypothesis for such an agent against
the *seed* genome would replay different sizing than the agent ever used,
so phase 3 blocked it. This module builds the parent the agent actually
runs: the seed genome with every missing key set to the documented runtime
default. That parent is

* **versioned**: derived only from the seed baseline, the legacy key list
  and ``legacy_genome.RISK_RUNTIME_DEFAULTS``/``SIGNAL_RUNTIME_DEFAULTS``
  (asserted in sync with ``risk.py``), under an explicit version string;
* **verifiable**: the isolated runner rebuilds it from those inputs and
  refuses the plan if the fingerprint differs, so no arbitrary genome can
  be smuggled in as a parent;
* **faithful**: ``backtest.evaluate_risk`` reads the explicit values, so
  parent and child replay with the sizing, stops and cooldown the agent
  runs with in PAPER.

The stored agent genome is never modified; the agent keeps its stored
fingerprint as identity. The parent is a research artefact only.
"""

from __future__ import annotations

from copy import deepcopy
from dataclasses import dataclass
from decimal import Decimal
from typing import Any

from app.services.knowledge_bank import canonical_fingerprint
from app.services.legacy_genome import (
    LEGACY_GENOME_VERSION,
    RELATION_EQUAL,
    RELATION_LEGACY_SIZING,
    RISK_RUNTIME_DEFAULTS,
    SIGNAL_RUNTIME_DEFAULTS,
    SIZING_KEYS,
    classify_parent_relation,
)
from app.services.strategy_baseline import StrategyBaseline, get_strategy_baseline


LEGACY_RUNTIME_PARENT_VERSION = "legacy-runtime-parent-v1"
PARENT_SOURCE_SEED = "seed"
PARENT_SOURCE_LEGACY_RUNTIME = "legacy_runtime"

_RUNTIME_DEFAULTS: dict[str, Any] = {**SIGNAL_RUNTIME_DEFAULTS, **RISK_RUNTIME_DEFAULTS}


@dataclass(frozen=True)
class ParentResolution:
    """The frozen parent a hypothesis for ``agent_genome`` validates against."""

    baseline: StrategyBaseline | None
    kind: str | None
    blockers: tuple[str, ...]
    relation: dict[str, Any] | None
    legacy: dict[str, Any] | None

    @property
    def ok(self) -> bool:
        return self.baseline is not None and not self.blockers

    def parent_block(self) -> dict[str, Any] | None:
        """Compact description carried on recommendations and candidates."""

        if self.baseline is None:
            return None
        block: dict[str, Any] = {
            "kind": self.kind,
            "lineage": self.baseline.lineage,
            "genome_fingerprint": canonical_fingerprint(self.baseline.genome),
        }
        if self.legacy:
            block.update(
                {
                    "version": self.legacy["version"],
                    "seed_genome_fingerprint": self.legacy["seed_genome_fingerprint"],
                    "stored_genome_fingerprint": self.legacy["stored_genome_fingerprint"],
                    "missing_keys": list(self.legacy["missing_keys"]),
                    "filled_runtime_defaults": dict(self.legacy["filled_runtime_defaults"]),
                    "legacy_genome_version": self.legacy["legacy_genome_version"],
                }
            )
        return block


def _coerce_like(seed_value: Any, default: Any) -> Any:
    """Give the runtime default the seed value's type so fingerprints are stable."""

    if isinstance(seed_value, bool):
        return bool(default)
    if isinstance(seed_value, int):
        return int(Decimal(str(default)))
    if isinstance(seed_value, float):
        return float(Decimal(str(default)))
    if isinstance(seed_value, Decimal):
        return Decimal(str(default))
    return default


def legacy_runtime_parent_genome(
    *,
    seed: StrategyBaseline,
    missing_keys: list[str],
) -> tuple[dict[str, Any], dict[str, Any]]:
    """Return (parent genome, filled defaults) for the given legacy key set."""

    genome = deepcopy(seed.genome)
    filled: dict[str, Any] = {}
    for key in sorted(missing_keys):
        if key not in seed.genome:
            raise ValueError(f"{key} is not a seed genome key")
        if key not in _RUNTIME_DEFAULTS:
            raise ValueError(f"{key} has no documented runtime default")
        value = _coerce_like(seed.genome[key], _RUNTIME_DEFAULTS[key])
        genome[key] = value
        filled[key] = value
    return genome, filled


def _legacy_block(
    *,
    seed: StrategyBaseline,
    missing_keys: list[str],
    filled: dict[str, Any],
    stored_fingerprint: str | None,
) -> dict[str, Any]:
    return {
        "version": LEGACY_RUNTIME_PARENT_VERSION,
        "kind": PARENT_SOURCE_LEGACY_RUNTIME,
        "seed_genome_fingerprint": canonical_fingerprint(seed.genome),
        "stored_genome_fingerprint": stored_fingerprint,
        "missing_keys": sorted(missing_keys),
        "filled_runtime_defaults": filled,
        "legacy_genome_version": LEGACY_GENOME_VERSION,
        "genome_mutation": False,
    }


def resolve_validation_parent(
    *,
    lineage: str,
    agent_genome: dict[str, Any] | None,
) -> ParentResolution:
    """Resolve the frozen parent for a hypothesis motivated by ``agent_genome``.

    * genome equal to the seed → the seed parent;
    * ``legacy_sizing_only`` → the versioned legacy runtime parent;
    * anything else (explicitly mutated, extra keys) → the seed parent with
      an ``agent_genome_differs_from_seed_parent`` blocker, as before.
    """

    normalized = str(lineage or "").strip()
    try:
        seed = get_strategy_baseline(normalized)
    except ValueError:
        return ParentResolution(None, None, ("ambiguous_lineage_baseline",), None, None)
    if seed is None:
        return ParentResolution(None, None, ("lineage_has_no_seed_baseline",), None, None)
    if seed.source != PARENT_SOURCE_SEED:
        return ParentResolution(seed, seed.source, ("parent_is_not_seed_baseline",), None, None)
    genome = agent_genome if isinstance(agent_genome, dict) else {}
    if not genome:
        return ParentResolution(seed, PARENT_SOURCE_SEED, ("agent_genome_missing",), None, None)
    relation = classify_parent_relation(agent_genome=genome, parent_genome=seed.genome)
    if relation["relation"] == RELATION_EQUAL:
        return ParentResolution(seed, PARENT_SOURCE_SEED, (), relation, None)
    if relation["relation"] == RELATION_LEGACY_SIZING:
        parent_genome, filled = legacy_runtime_parent_genome(
            seed=seed, missing_keys=list(relation["missing_keys"])
        )
        legacy = _legacy_block(
            seed=seed,
            missing_keys=list(relation["missing_keys"]),
            filled=filled,
            stored_fingerprint=relation.get("stored_genome_fingerprint"),
        )
        baseline = StrategyBaseline(
            lineage=seed.lineage,
            source=PARENT_SOURCE_LEGACY_RUNTIME,
            strategy_type=seed.strategy_type,
            genome=parent_genome,
        )
        return ParentResolution(baseline, PARENT_SOURCE_LEGACY_RUNTIME, (), relation, legacy)
    return ParentResolution(
        seed,
        PARENT_SOURCE_SEED,
        ("agent_genome_differs_from_seed_parent:" + ",".join(relation["differing_keys"]),),
        relation,
        None,
    )


def rebuild_parent_from_block(
    *,
    lineage: str,
    parent_block: dict[str, Any] | None,
) -> ParentResolution:
    """Rebuild a parent from its compact block and verify its fingerprint.

    Used where the agent genome is no longer at hand (queueing a
    recommendation, planning a run): a legacy parent is rebuilt from the
    seed and the recorded missing keys only, and must reproduce the recorded
    fingerprint. Any mismatch fails closed.
    """

    block = parent_block if isinstance(parent_block, dict) else {}
    kind = str(block.get("kind") or block.get("source") or PARENT_SOURCE_SEED)
    try:
        seed = get_strategy_baseline(str(lineage or "").strip())
    except ValueError:
        return ParentResolution(None, None, ("ambiguous_lineage_baseline",), None, None)
    if seed is None:
        return ParentResolution(None, None, ("lineage_has_no_seed_baseline",), None, None)
    if seed.source != PARENT_SOURCE_SEED:
        return ParentResolution(seed, seed.source, ("parent_is_not_seed_baseline",), None, None)
    if kind == PARENT_SOURCE_SEED:
        return ParentResolution(seed, PARENT_SOURCE_SEED, (), None, None)
    if kind != PARENT_SOURCE_LEGACY_RUNTIME:
        return ParentResolution(None, kind, (f"unsupported_parent_kind:{kind}",), None, None)

    legacy_block = block.get("legacy") if isinstance(block.get("legacy"), dict) else block
    reasons: list[str] = []
    if str(legacy_block.get("version") or "") != LEGACY_RUNTIME_PARENT_VERSION:
        reasons.append("legacy_parent_version_mismatch")
    if str(legacy_block.get("legacy_genome_version") or "") != LEGACY_GENOME_VERSION:
        reasons.append("legacy_genome_version_mismatch")
    missing_keys = [str(key) for key in legacy_block.get("missing_keys") or []]
    if not missing_keys:
        reasons.append("legacy_parent_without_missing_keys")
    elif (
        len(missing_keys) != len(set(missing_keys))
        or not set(missing_keys).issubset(SIZING_KEYS)
    ):
        # Only historically omitted sizing keys are eligible for this
        # exception.  Missing signal keys would change the strategy itself.
        reasons.append("legacy_parent_invalid_missing_keys")
    if str(legacy_block.get("seed_genome_fingerprint") or "") != canonical_fingerprint(seed.genome):
        reasons.append("seed_genome_drifted_from_legacy_parent")
    if reasons:
        return ParentResolution(None, kind, tuple(reasons), None, None)
    try:
        parent_genome, filled = legacy_runtime_parent_genome(seed=seed, missing_keys=missing_keys)
    except ValueError as exc:
        return ParentResolution(None, kind, (f"legacy_parent_invalid_key:{exc}",), None, None)
    fingerprint = canonical_fingerprint(parent_genome)
    recorded_defaults = legacy_block.get("filled_runtime_defaults")
    if (
        not isinstance(recorded_defaults, dict)
        or canonical_fingerprint(recorded_defaults) != canonical_fingerprint(filled)
    ):
        reasons.append("legacy_parent_runtime_defaults_mismatch")
    # Stored legacy agent genomes can omit the redundant lineage field.
    # In either representation, deleting the declared missing keys from
    # the frozen seed must reproduce the original agent identity.
    stored_genome = deepcopy(seed.genome)
    for key in missing_keys:
        stored_genome.pop(key, None)
    stored_fingerprints = {
        canonical_fingerprint(stored_genome),
        canonical_fingerprint({k: v for k, v in stored_genome.items() if k != "lineage"}),
    }
    if str(legacy_block.get("stored_genome_fingerprint") or "") not in stored_fingerprints:
        reasons.append("legacy_parent_stored_identity_mismatch")
    recorded = str(block.get("genome_fingerprint") or "")
    if not recorded:
        # Fail closed: a legacy parent without its frozen fingerprint cannot
        # be proven to be the one the hypothesis was formed against.
        reasons.append("legacy_parent_fingerprint_missing")
    elif recorded != fingerprint:
        reasons.append("legacy_parent_fingerprint_mismatch")
    recorded_genome = block.get("genome")
    if isinstance(recorded_genome, dict) and recorded_genome and canonical_fingerprint(recorded_genome) != fingerprint:
        reasons.append("legacy_parent_genome_mismatch")
    if reasons:
        return ParentResolution(None, kind, tuple(reasons), None, None)
    legacy = _legacy_block(
        seed=seed,
        missing_keys=missing_keys,
        filled=filled,
        stored_fingerprint=legacy_block.get("stored_genome_fingerprint"),
    )
    baseline = StrategyBaseline(
        lineage=seed.lineage,
        source=PARENT_SOURCE_LEGACY_RUNTIME,
        strategy_type=seed.strategy_type,
        genome=parent_genome,
    )
    return ParentResolution(baseline, PARENT_SOURCE_LEGACY_RUNTIME, (), None, legacy)


__all__ = [
    "LEGACY_RUNTIME_PARENT_VERSION",
    "PARENT_SOURCE_LEGACY_RUNTIME",
    "PARENT_SOURCE_SEED",
    "ParentResolution",
    "legacy_runtime_parent_genome",
    "rebuild_parent_from_block",
    "resolve_validation_parent",
]
