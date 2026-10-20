"""Allow-listed parameter changes for a research rerun (Research Hub).

An AI proposal may change exactly one of these parameters, within its
bounds, and only after the operator approved it in the Research Hub. The
frozen spec is never edited: the change is applied to a copy of the frozen
candidate, which gets its own fingerprint and id (a derived candidate), so
the original candidate, its checkpoints and its experiments stay as they
are. Research only; PAPER activation keeps refusing research genomes.
"""

from __future__ import annotations

import json
import os
from copy import deepcopy
from decimal import Decimal, InvalidOperation
from typing import Any
from uuid import NAMESPACE_URL, uuid5

from app.services.knowledge_bank import canonical_fingerprint

OVERRIDES_VERSION = "research-parameter-overrides-v1"
OVERRIDES_ENV = "RESEARCH_PARAMETER_OVERRIDES"

# name -> (description, lower bound, upper bound)
ALLOWED_PARAMETERS: dict[str, tuple[str, Decimal, Decimal]] = {
    "stop_min_distance_atr": (
        "strukturstoppets minsta avstånd till entry, i ATR", Decimal("0.3"), Decimal("3"),
    ),
    "stop_max_distance_atr": (
        "strukturstoppets största avstånd till entry, i ATR", Decimal("0.5"), Decimal("6"),
    ),
    "stop_buffer_atr": (
        "buffert under strukturnivån för stoppet, i ATR", Decimal("0"), Decimal("2"),
    ),
    "atr_stop_multiple": (
        "ATR-stoppets avstånd till entry, i ATR", Decimal("0.5"), Decimal("6"),
    ),
    "trail_atr_multiple": (
        "trailing-stoppets avstånd under högsta pris, i ATR", Decimal("0.5"), Decimal("8"),
    ),
    "trail_activation_r": (
        "vinst (i R) innan trailing-stoppet aktiveras", Decimal("0"), Decimal("5"),
    ),
    "max_hold_days": (
        "maximal hålltid i dagar", Decimal("1"), Decimal("120"),
    ),
    "volume_ratio_min": (
        "lägsta volume_ratio_20 för entry", Decimal("0.5"), Decimal("3"),
    ),
}


class ParameterOverrideError(ValueError):
    pass


def _decimal(value: Any, name: str) -> Decimal:
    if isinstance(value, bool):
        raise ParameterOverrideError(f"{name} must be a number")
    try:
        parsed = Decimal(str(value))
    except (InvalidOperation, TypeError, ValueError) as exc:
        raise ParameterOverrideError(f"{name} must be a number") from exc
    if not parsed.is_finite():
        raise ParameterOverrideError(f"{name} must be a number")
    return parsed


def _volume_rules(genome: dict[str, Any]) -> list[dict[str, Any]]:
    return [
        rule
        for rule in (genome.get("rule_spec") or {}).get("entry_rules") or []
        if isinstance(rule, dict)
        and rule.get("feature") == "volume_ratio_20"
        and rule.get("operator") in {"gte", "gt"}
    ]


def current_values(genome: dict[str, Any]) -> dict[str, Decimal]:
    """The allow-listed parameters this genome has, with their values."""
    values: dict[str, Decimal] = {}
    risk = genome.get("research_entry_risk") or {}
    if risk.get("policy_version") == "structure-20-atr-research-v1":
        for name, key in (
            ("stop_min_distance_atr", "min_distance_atr"),
            ("stop_max_distance_atr", "max_distance_atr"),
            ("stop_buffer_atr", "buffer_atr_multiple"),
        ):
            if risk.get(key) is not None:
                values[name] = _decimal(risk[key], name)
    elif risk.get("policy_version") == "atr-entry-risk-v1" and risk.get("atr_multiple") is not None:
        values["atr_stop_multiple"] = _decimal(risk["atr_multiple"], "atr_stop_multiple")
    trail = (genome.get("research_exit_policy") or {}).get("atr_trail")
    if isinstance(trail, dict):
        if trail.get("atr_multiple") is not None:
            values["trail_atr_multiple"] = _decimal(trail["atr_multiple"], "trail_atr_multiple")
        values["trail_activation_r"] = _decimal(trail.get("activation_r") or 0, "trail_activation_r")
    if genome.get("research_max_hold_minutes") is not None:
        values["max_hold_days"] = _decimal(genome["research_max_hold_minutes"], "max_hold_days") / 1440
    volume = _volume_rules(genome)
    if len(volume) == 1:
        values["volume_ratio_min"] = _decimal(volume[0].get("value"), "volume_ratio_min")
    return values


def normalize_overrides(overrides: Any) -> dict[str, str]:
    """Validate names and bounds; values are returned as strings."""
    if not isinstance(overrides, dict) or not overrides:
        raise ParameterOverrideError("parameter_overrides must be a non-empty object")
    normalized: dict[str, str] = {}
    for name, raw in overrides.items():
        if name not in ALLOWED_PARAMETERS:
            raise ParameterOverrideError(f"parameter {name!r} is not allowed")
        _, lower, upper = ALLOWED_PARAMETERS[name]
        value = _decimal(raw, name)
        if not lower <= value <= upper:
            raise ParameterOverrideError(f"{name} must be between {lower} and {upper}")
        normalized[name] = format(value.normalize(), "f")
    return normalized


def apply_overrides(genome: dict[str, Any], overrides: dict[str, Any]) -> dict[str, Any]:
    """A copy of the genome with the overrides; fails closed when a
    parameter does not exist on this genome or the result is inconsistent."""
    normalized = normalize_overrides(overrides)
    available = current_values(genome)
    missing = sorted(set(normalized) - set(available))
    if missing:
        raise ParameterOverrideError(
            "parameters not used by this strategy: " + ", ".join(missing)
        )
    result = deepcopy(genome)
    risk = result.get("research_entry_risk") or {}
    trail = (result.get("research_exit_policy") or {}).get("atr_trail") or {}
    for name, text in normalized.items():
        value = float(text)
        if name == "stop_min_distance_atr":
            risk["min_distance_atr"] = value
        elif name == "stop_max_distance_atr":
            risk["max_distance_atr"] = value
        elif name == "stop_buffer_atr":
            risk["buffer_atr_multiple"] = value
        elif name == "atr_stop_multiple":
            risk["atr_multiple"] = value
        elif name == "trail_atr_multiple":
            trail["atr_multiple"] = value
        elif name == "trail_activation_r":
            if value == 0:
                trail.pop("activation_r", None)
            else:
                trail["activation_r"] = value
        elif name == "max_hold_days":
            result["research_max_hold_minutes"] = int(Decimal(text) * 1440)
        elif name == "volume_ratio_min":
            _volume_rules(result)[0]["value"] = value
    if (
        risk.get("min_distance_atr") is not None
        and risk.get("max_distance_atr") is not None
        and float(risk["min_distance_atr"]) > float(risk["max_distance_atr"])
    ):
        raise ParameterOverrideError("stop_min_distance_atr is above stop_max_distance_atr")
    return result


def derive_candidate(candidate: dict[str, Any], overrides: dict[str, Any]) -> dict[str, Any]:
    """The frozen candidate with approved overrides, under its own id."""
    normalized = normalize_overrides(overrides)
    genome = apply_overrides(candidate["genome"], normalized)
    fingerprint = canonical_fingerprint(
        {
            "overrides_version": OVERRIDES_VERSION,
            "base_fingerprint": candidate["fingerprint"],
            "parameter_overrides": normalized,
        }
    )
    change = ", ".join(f"{k}={v}" for k, v in sorted(normalized.items()))
    evidence = deepcopy(candidate.get("evidence") or {})
    provenance = evidence.setdefault("provenance", {})
    provenance["parameter_overrides"] = {
        "version": OVERRIDES_VERSION,
        "base_candidate_id": str(candidate["id"]),
        "base_fingerprint": candidate["fingerprint"],
        "overrides": normalized,
        "approved_in": "research_hub",
    }
    evidence["manual_design_fingerprint"] = fingerprint
    return {
        **candidate,
        "id": uuid5(NAMESPACE_URL, "tradingcenter:research-override-candidate:" + fingerprint),
        "fingerprint": fingerprint,
        "title": f"{candidate['title']} [{change}]",
        "genome": genome,
        "evidence": evidence,
    }


def overrides_from_env() -> dict[str, str] | None:
    raw = os.environ.get(OVERRIDES_ENV)
    if not raw:
        return None
    try:
        return normalize_overrides(json.loads(raw))
    except ValueError as exc:
        raise ParameterOverrideError(f"{OVERRIDES_ENV} is invalid: {exc}") from exc
