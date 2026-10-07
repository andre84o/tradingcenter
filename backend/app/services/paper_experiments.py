from __future__ import annotations

from decimal import Decimal, InvalidOperation
from hashlib import sha256
import json
from typing import Any
from uuid import UUID


PAPER_EXPERIMENT_POLICY_VERSION = "paper-experiment-assignment-v1"
PAPER_EXPERIMENT_ENROLLMENT_POLICY = "fixed_pre_start_v1"
PAPER_EXPERIMENT_TREATMENT_POLICY_VERSION = (
    "paper-experiment-entry-cash-v1"
)
PAPER_EXPERIMENT_TREATMENT_PARAMETER = "entry_cash_pct"
PAPER_EXPERIMENT_ENTRY_CASH_MIN = Decimal("0.05")
PAPER_EXPERIMENT_ENTRY_CASH_MAX = Decimal("0.10")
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



def treatment_event_authorized(
    details: dict[str, Any] | None,
) -> bool:
    payload = details or {}
    return (
        payload.get("operator_explicit") is True
        and payload.get("treatment_execution_authority") is True
        and str(
            payload.get("treatment_policy_version") or ""
        )
        == PAPER_EXPERIMENT_TREATMENT_POLICY_VERSION
    )


def apply_runtime_treatment_parameters(
    *,
    base_genome: dict[str, Any],
    parameters: dict[str, Any],
    experiment_id: UUID | str,
    assignment_id: UUID | str,
    variant_key: str,
) -> tuple[dict[str, Any], dict[str, Any]]:
    """Apply the v1 bounded PAPER treatment without mutating persistence."""

    unexpected = sorted(
        key
        for key in parameters
        if key != PAPER_EXPERIMENT_TREATMENT_PARAMETER
    )
    if unexpected:
        raise PaperExperimentError(
            "unsupported PAPER treatment parameters: "
            + ",".join(unexpected)
        )

    if PAPER_EXPERIMENT_TREATMENT_PARAMETER not in parameters:
        raise PaperExperimentError(
            "PAPER treatment v1 requires entry_cash_pct"
        )

    try:
        entry_cash_pct = Decimal(
            str(parameters[PAPER_EXPERIMENT_TREATMENT_PARAMETER])
        )
    except InvalidOperation as exc:
        raise PaperExperimentError(
            "invalid PAPER treatment entry_cash_pct"
        ) from exc

    if (
        not entry_cash_pct.is_finite()
        or entry_cash_pct < PAPER_EXPERIMENT_ENTRY_CASH_MIN
        or entry_cash_pct > PAPER_EXPERIMENT_ENTRY_CASH_MAX
    ):
        raise PaperExperimentError(
            "PAPER treatment entry_cash_pct must be between "
            "0.05 and 0.10"
        )

    effective_genome = dict(base_genome)
    previous = effective_genome.get(
        PAPER_EXPERIMENT_TREATMENT_PARAMETER
    )
    effective_genome[PAPER_EXPERIMENT_TREATMENT_PARAMETER] = float(
        entry_cash_pct
    )
    audit = {
        "policy_version": PAPER_EXPERIMENT_TREATMENT_POLICY_VERSION,
        "experiment_id": str(experiment_id),
        "assignment_id": str(assignment_id),
        "variant_key": str(variant_key),
        "parameter": PAPER_EXPERIMENT_TREATMENT_PARAMETER,
        "base_value": (
            str(previous) if previous is not None else None
        ),
        "effective_value": format(
            entry_cash_pct.normalize(),
            "f",
        ),
        "persisted_genome_mutated": False,
        "signal_effect": False,
        "risk_sizing_effect": True,
        "execution_authority": False,
        "live_execution_authority": False,
    }
    return effective_genome, audit
