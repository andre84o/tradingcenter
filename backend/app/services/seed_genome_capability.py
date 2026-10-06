from __future__ import annotations

from typing import Any

CONTRACT_VERSION = "seed-genome-capability-contract-v1"

READY = "READY"
CURRENTLY_UNREACHABLE = "CURRENTLY_UNREACHABLE"
INCOMPATIBLE_WITH_RUNTIME = "INCOMPATIBLE_WITH_RUNTIME"

SEED_GENOME_CAPABILITY_CONTRACTS: dict[str, dict[str, list[str]]] = {
    "momentum-day": {
        "required": ["quant"],
        "optional": ["macro", "news"],
    },
    "balanced-day": {
        "required": ["quant", "macro"],
        "optional": ["news"],
    },
    "news-reactive-day": {
        "required": ["quant", "news"],
        "optional": ["macro"],
    },
    "conservative-day": {
        "required": ["quant", "macro", "news"],
        "optional": [],
    },
    "macro-swing": {
        "required": ["quant", "macro"],
        "optional": ["news"],
    },
}


def _title(value: str) -> str:
    return value.replace("_", " ").strip().title()


def _status_reason(
    *,
    status: str,
    missing_required: list[str],
    reachability: dict[str, Any],
) -> tuple[str, str]:
    if missing_required:
        names = ", ".join(_title(item) for item in missing_required)
        return (
            "required_component_unavailable",
            f"Required component unavailable: {names}",
        )

    if not bool(reachability.get("buy_reachable")):
        return (
            "buy_threshold_structurally_unreachable",
            "BUY threshold is unreachable with current runtime capabilities.",
        )

    if status == READY:
        return (
            "runtime_can_reach_buy_threshold",
            "Current runtime can reach the BUY threshold.",
        )

    macro_state = str(
        reachability.get("required_macro_state") or ""
    ).strip()
    if macro_state == "bullish_or_risk_on":
        return (
            "macro_state_insufficient",
            "Macro must be bullish / risk_on for BUY to become reachable.",
        )
    if macro_state == "insufficient_even_bullish":
        return (
            "buy_threshold_structurally_unreachable",
            "BUY remains unreachable even with bullish Macro.",
        )

    return (
        "current_state_insufficient",
        "Current component state cannot reach the BUY threshold.",
    )


def build_seed_genome_capability_statuses(
    reachability_audit: dict[str, Any] | None,
) -> list[dict[str, Any]]:
    if not isinstance(reachability_audit, dict):
        return []

    components = reachability_audit.get("components") or {}
    genomes = reachability_audit.get("genomes") or []
    if not isinstance(components, dict) or not isinstance(genomes, list):
        return []

    statuses: list[dict[str, Any]] = []
    for row in genomes:
        if not isinstance(row, dict):
            continue

        lineage = str(row.get("lineage") or "").strip()
        contract = SEED_GENOME_CAPABILITY_CONTRACTS.get(lineage)
        if contract is None:
            continue

        required = list(contract["required"])
        optional = list(contract["optional"])
        missing_required = [
            role
            for role in required
            if not bool(
                (components.get(role) or {}).get(
                    "contribution_available"
                )
            )
        ]

        if missing_required or not bool(row.get("buy_reachable")):
            status = INCOMPATIBLE_WITH_RUNTIME
        elif row.get("reachability_status") == "CURRENTLY_REACHABLE":
            status = READY
        else:
            status = CURRENTLY_UNREACHABLE

        reason_code, reason = _status_reason(
            status=status,
            missing_required=missing_required,
            reachability=row,
        )

        statuses.append(
            {
                "lineage": lineage,
                "status": status,
                "reason_code": reason_code,
                "reason": reason,
                "contract_version": CONTRACT_VERSION,
                "required_components": required,
                "optional_components": optional,
                "missing_required_components": missing_required,
                "blocking_components": list(
                    row.get("blocking_components") or []
                ),
                "entry_threshold": row.get("entry_threshold"),
                "max_reachable_buy_score": row.get(
                    "max_reachable_buy_score"
                ),
                "current_state_max_score": row.get(
                    "current_state_max_score"
                ),
                "required_quant_score": row.get(
                    "required_quant_score"
                ),
                "required_macro_state": row.get(
                    "required_macro_state"
                ),
                "authority": {
                    "trade_decision": False,
                    "paper": False,
                    "live": False,
                },
            }
        )

    return statuses
