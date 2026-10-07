from __future__ import annotations

from decimal import Decimal, InvalidOperation
from hashlib import sha256
import json
from typing import Any
from uuid import UUID


PAPER_EXPERIMENT_POLICY_VERSION = "paper-experiment-assignment-v1"
PAPER_EXPERIMENT_ENROLLMENT_POLICY = "fixed_pre_start_v1"
PAPER_EXPERIMENT_RUNTIME_POLICY_VERSION = (
    "paper-experiment-runtime-sizing-v1"
)
PAPER_EXPERIMENT_RUNTIME_PARAMETER_BOUNDS = {
    "entry_cash_pct": (
        Decimal("0.05"),
        Decimal("0.10"),
    ),
}
TERMINAL_EVENTS = {"completed", "stopped", "failed"}
EVENT_TO_STATUS = {
    "created": "DRAFT",
    "started": "RUNNING",
    "completed": "COMPLETED",
    "stopped": "STOPPED",
    "failed": "FAILED",
}


class PaperExperimentError(ValueError):
    pass


def _canonical_json(value: Any) -> str:
    return json.dumps(
        value,
        sort_keys=True,
        separators=(",", ":"),
        ensure_ascii=True,
    )


def canonical_fingerprint(value: Any) -> str:
    return sha256(_canonical_json(value).encode("utf-8")).hexdigest()


def authority_contract() -> dict[str, bool]:
    return {
        "execution_authority": False,
        "paper_mutation_authority": False,
        "risk_guard_mutation_authority": False,
        "promotion_authority": False,
        "live_execution_authority": False,
    }


def normalize_variants(
    variants: list[dict[str, Any]],
) -> list[dict[str, Any]]:
    if len(variants) < 2:
        raise PaperExperimentError(
            "paper experiments require at least two variants"
        )

    normalized: list[dict[str, Any]] = []
    seen: set[str] = set()
    for raw in variants:
        key = str(raw.get("key") or "").strip().lower()
        if not key:
            raise PaperExperimentError("variant key is required")
        if key in seen:
            raise PaperExperimentError(
                f"duplicate variant key={key}"
            )
        seen.add(key)
        try:
            weight = Decimal(str(raw.get("weight", "1")))
        except InvalidOperation as exc:
            raise PaperExperimentError(
                f"invalid variant weight for {key}"
            ) from exc
        if not weight.is_finite() or weight <= 0:
            raise PaperExperimentError(
                f"variant weight must be positive for {key}"
            )
        parameters = raw.get("parameters", {})
        if not isinstance(parameters, dict):
            raise PaperExperimentError(
                f"variant parameters must be an object for {key}"
            )
        normalized.append(
            {
                "key": key,
                "weight": format(weight.normalize(), "f"),
                "parameters": parameters,
            }
        )

    normalized.sort(key=lambda item: item["key"])
    return normalized




def _normalize_runtime_parameter(
    *,
    name: str,
    value: Any,
) -> str:
    bounds = PAPER_EXPERIMENT_RUNTIME_PARAMETER_BOUNDS.get(name)
    if bounds is None:
        raise PaperExperimentError(
            f"unsupported PAPER experiment runtime parameter={name}"
        )
    try:
        parsed = Decimal(str(value))
    except (InvalidOperation, ValueError, TypeError) as exc:
        raise PaperExperimentError(
            f"invalid PAPER experiment runtime parameter {name}"
        ) from exc
    if not parsed.is_finite():
        raise PaperExperimentError(
            f"invalid PAPER experiment runtime parameter {name}"
        )
    minimum, maximum = bounds
    if parsed < minimum or parsed > maximum:
        raise PaperExperimentError(
            "PAPER experiment runtime parameter "
            f"{name} must be between {minimum} and {maximum}"
        )
    return format(parsed.normalize(), "f")


def normalize_runtime_variants(
    variants: list[dict[str, Any]],
) -> list[dict[str, Any]]:
    normalized = normalize_variants(variants)
    parameter_keys: set[str] | None = None
    fingerprints: set[str] = set()
    result: list[dict[str, Any]] = []

    for variant in normalized:
        raw_parameters = variant.get("parameters") or {}
        if not raw_parameters:
            raise PaperExperimentError(
                "PAPER experiment runtime variants require explicit "
                "parameters for every variant"
            )

        keys = set(raw_parameters)
        if parameter_keys is None:
            parameter_keys = keys
        elif keys != parameter_keys:
            raise PaperExperimentError(
                "PAPER experiment runtime variants must define the same "
                "parameter keys"
            )

        parameters = {
            name: _normalize_runtime_parameter(
                name=name,
                value=raw_parameters[name],
            )
            for name in sorted(raw_parameters)
        }
        fingerprints.add(canonical_fingerprint(parameters))
        result.append(
            {
                **variant,
                "parameters": parameters,
            }
        )

    if len(fingerprints) < 2:
        raise PaperExperimentError(
            "PAPER experiment variants must produce different runtime "
            "parameter values"
        )
    return result


def build_runtime_sizing_overlay(
    *,
    base_genome: dict[str, Any],
    assignments: list[dict[str, Any]],
    execution_role: str = "evolution",
) -> dict[str, Any]:
    base = dict(base_genome or {})
    if not assignments:
        return {
            "policy_version": PAPER_EXPERIMENT_RUNTIME_POLICY_VERSION,
            "status": "none",
            "scope": "risk_sizing_only",
            "effective_genome": base,
            "applied_assignments": [],
            "blocked_assignments": [],
        }

    if execution_role.strip().lower() != "evolution":
        return {
            "policy_version": PAPER_EXPERIMENT_RUNTIME_POLICY_VERSION,
            "status": "blocked",
            "scope": "risk_sizing_only",
            "effective_genome": base,
            "applied_assignments": [],
            "blocked_assignments": [
                {
                    "assignment_id": str(
                        row.get("assignment_id") or ""
                    ),
                    "experiment_id": str(
                        row.get("experiment_id") or ""
                    ),
                    "variant_key": str(
                        row.get("variant_key") or ""
                    ),
                    "reason": "champion_strategy_immutable",
                }
                for row in assignments
            ],
        }

    parsed: list[dict[str, Any]] = []
    blocked: list[dict[str, Any]] = []
    for row in assignments:
        assignment_id = str(row.get("assignment_id") or "")
        experiment_id = str(row.get("experiment_id") or "")
        variant_key = str(row.get("variant_key") or "")
        variants = list(row.get("variants") or [])
        try:
            normalized_variants = normalize_runtime_variants(variants)
            selected = next(
                item
                for item in normalized_variants
                if item["key"] == variant_key
            )
        except (PaperExperimentError, StopIteration) as exc:
            blocked.append(
                {
                    "assignment_id": assignment_id,
                    "experiment_id": experiment_id,
                    "variant_key": variant_key,
                    "reason": (
                        str(exc)
                        if not isinstance(exc, StopIteration)
                        else "assigned_variant_not_found"
                    ),
                }
            )
            continue

        parsed.append(
            {
                "assignment_id": assignment_id,
                "experiment_id": experiment_id,
                "variant_key": variant_key,
                "definition_fingerprint": str(
                    row.get("definition_fingerprint") or ""
                ),
                "parameters": dict(selected["parameters"]),
            }
        )

    parameter_owners: dict[str, list[int]] = {}
    for index, effect in enumerate(parsed):
        for name in effect["parameters"]:
            parameter_owners.setdefault(name, []).append(index)

    conflicted_indexes = {
        index
        for indexes in parameter_owners.values()
        if len(indexes) > 1
        for index in indexes
    }

    effective = dict(base)
    applied: list[dict[str, Any]] = []
    for index, effect in enumerate(parsed):
        if index in conflicted_indexes:
            blocked.append(
                {
                    "assignment_id": effect["assignment_id"],
                    "experiment_id": effect["experiment_id"],
                    "variant_key": effect["variant_key"],
                    "reason": "overlapping_runtime_parameter",
                }
            )
            continue

        base_values = {
            name: (
                str(base.get(name))
                if base.get(name) is not None
                else None
            )
            for name in effect["parameters"]
        }
        effective.update(effect["parameters"])
        applied.append(
            {
                **effect,
                "base_values": base_values,
                "effective_values": dict(effect["parameters"]),
            }
        )

    if applied and blocked:
        status = "partial"
    elif applied:
        status = "applied"
    elif blocked:
        status = "blocked"
    else:
        status = "none"

    return {
        "policy_version": PAPER_EXPERIMENT_RUNTIME_POLICY_VERSION,
        "status": status,
        "scope": "risk_sizing_only",
        "effective_genome": effective,
        "applied_assignments": applied,
        "blocked_assignments": blocked,
    }

def build_experiment_definition(
    *,
    experiment_key: str,
    name: str,
    hypothesis: str,
    assignment_salt: str,
    variants: list[dict[str, Any]],
    metrics_contract: dict[str, Any] | None = None,
) -> dict[str, Any]:
    key = experiment_key.strip()
    label = name.strip()
    claim = hypothesis.strip()
    salt = assignment_salt.strip()
    if not key or not label or not claim or not salt:
        raise PaperExperimentError(
            "experiment_key, name, hypothesis and assignment_salt are required"
        )

    normalized_variants = normalize_variants(variants)
    normalized_metrics = dict(metrics_contract or {})
    definition = {
        "policy_version": PAPER_EXPERIMENT_POLICY_VERSION,
        "experiment_key": key,
        "name": label,
        "hypothesis": claim,
        "assignment_salt": salt,
        "variants": normalized_variants,
        "metrics_contract": normalized_metrics,
        "enrollment_policy": PAPER_EXPERIMENT_ENROLLMENT_POLICY,
        "authority": authority_contract(),
    }
    return {
        **definition,
        "definition_fingerprint": canonical_fingerprint(definition),
    }


def event_status(event_type: str | None) -> str:
    normalized = str(event_type or "created").strip().lower()
    if normalized not in EVENT_TO_STATUS:
        raise PaperExperimentError(
            f"unsupported paper experiment event={normalized}"
        )
    return EVENT_TO_STATUS[normalized]


def validate_event_transition(
    *,
    current_event: str | None,
    next_event: str,
) -> None:
    current = str(current_event or "created").strip().lower()
    target = next_event.strip().lower()
    if target not in EVENT_TO_STATUS:
        raise PaperExperimentError(
            f"unsupported paper experiment event={target}"
        )
    if current == target:
        return
    if current in TERMINAL_EVENTS:
        raise PaperExperimentError(
            f"paper experiment is terminal at event={current}"
        )
    allowed = {
        "created": {"started", "stopped", "failed"},
        "started": {"completed", "stopped", "failed"},
    }
    if target not in allowed.get(current, set()):
        raise PaperExperimentError(
            f"invalid paper experiment transition {current}->{target}"
        )


def choose_variant(
    *,
    experiment_id: UUID | str,
    definition_fingerprint: str,
    assignment_salt: str,
    agent_id: UUID | str,
    variants: list[dict[str, Any]],
) -> tuple[str, str]:
    normalized = normalize_variants(variants)
    seed = {
        "policy_version": PAPER_EXPERIMENT_POLICY_VERSION,
        "experiment_id": str(experiment_id),
        "definition_fingerprint": definition_fingerprint,
        "assignment_salt": assignment_salt,
        "agent_id": str(agent_id),
    }
    digest = sha256(_canonical_json(seed).encode("utf-8")).digest()
    bucket = Decimal(int.from_bytes(digest, "big")) / Decimal(2**256)
    total = sum(
        (Decimal(item["weight"]) for item in normalized),
        Decimal("0"),
    )
    cursor = Decimal("0")
    selected = normalized[-1]["key"]
    for item in normalized:
        cursor += Decimal(item["weight"]) / total
        if bucket < cursor:
            selected = item["key"]
            break

    assignment_fingerprint = canonical_fingerprint(
        {
            **seed,
            "variant_key": selected,
        }
    )
    return selected, assignment_fingerprint
