from __future__ import annotations

from copy import deepcopy
import re
from typing import Any

from app.services.hypothesis_test_plan import (
    TEST_PLAN_POLICY_VERSION,
    TEST_PLAN_VERSION,
)
from app.services.knowledge_bank import (
    canonical_fingerprint,
    to_json_compatible,
)
from app.services.strategy_registry import required_timeframes_for_genome


PARENT_SELECTION_VERSION = "parent-strategy-selection-v1"
PARENT_SELECTION_POLICY_VERSION = (
    "explicit-version-then-lineage-champion-v1"
)

_TIMEFRAME_RE = re.compile(
    r"^(?P<value>\\d+)(?P<unit>m|h|d)?$",
    re.IGNORECASE,
)

_PLAN_CORE_KEYS = (
    "test_plan_version",
    "test_plan_policy_version",
    "hypothesis",
    "mutation_contract",
    "baseline_contract",
    "historical_test",
    "criteria",
    "cost_assumptions",
    "provenance",
)


class ParentStrategySelectionError(RuntimeError):
    pass


def _authority_clear(payload: dict[str, Any]) -> bool:
    authority = payload.get("authority")
    if not isinstance(authority, dict):
        return True
    return not any(bool(value) for value in authority.values())


def _plan_core(plan: dict[str, Any]) -> dict[str, Any]:
    return {
        key: deepcopy(plan.get(key))
        for key in _PLAN_CORE_KEYS
    }


def _string_list(value: Any) -> list[str]:
    if value is None:
        return []
    if isinstance(value, str):
        stripped = value.strip()
        return [stripped] if stripped else []
    if isinstance(value, (list, tuple, set)):
        return sorted(
            {
                str(item).strip()
                for item in value
                if str(item or "").strip()
            }
        )
    return []


def _timeframe_minutes(value: Any) -> int:
    if isinstance(value, int) and value > 0:
        return value

    token = str(value or "").strip().lower()
    match = _TIMEFRAME_RE.fullmatch(token)
    if match is None:
        raise ParentStrategySelectionError(
            f"Unsupported timeframe scope value: {value!r}"
        )

    amount = int(match.group("value"))
    unit = (match.group("unit") or "m").lower()
    if amount <= 0:
        raise ParentStrategySelectionError(
            f"Timeframe must be positive: {value!r}"
        )
    if unit == "m":
        return amount
    if unit == "h":
        return amount * 60
    if unit == "d":
        return amount * 1440
    raise ParentStrategySelectionError(
        f"Unsupported timeframe unit: {value!r}"
    )


def _scope(plan: dict[str, Any]) -> dict[str, Any]:
    historical = plan.get("historical_test")
    historical = (
        historical if isinstance(historical, dict) else {}
    )
    raw = historical.get("scope")
    raw = raw if isinstance(raw, dict) else {}

    lineage = str(raw.get("lineage") or "").strip() or None
    strategy_version = (
        str(raw.get("strategy_version") or "").strip() or None
    )

    return {
        "symbols": _string_list(raw.get("symbols")),
        "timeframes": _string_list(raw.get("timeframes")),
        "regimes": _string_list(raw.get("regimes")),
        "lineage": lineage,
        "strategy_version": strategy_version,
    }


def _validate_plan(plan: dict[str, Any]) -> dict[str, Any]:
    if str(plan.get("test_plan_version") or "") != TEST_PLAN_VERSION:
        raise ParentStrategySelectionError(
            "E1 requires the current D4 test plan version"
        )
    if (
        str(plan.get("test_plan_policy_version") or "")
        != TEST_PLAN_POLICY_VERSION
    ):
        raise ParentStrategySelectionError(
            "E1 requires the current D4 test plan policy"
        )
    if str(plan.get("status") or "") != "READY_FOR_PARENT_SELECTION":
        raise ParentStrategySelectionError(
            "D4 plan is not ready for parent selection"
        )
    if str(plan.get("next_stage") or "") != "parent_strategy_selection":
        raise ParentStrategySelectionError(
            "D4 next_stage must be parent_strategy_selection"
        )
    if plan.get("execution_ready") is not False:
        raise ParentStrategySelectionError(
            "D4 plan must remain non-executable before E2"
        )
    if not _authority_clear(plan):
        raise ParentStrategySelectionError(
            "D4 plan unexpectedly grants downstream authority"
        )

    supplied_fingerprint = str(
        plan.get("plan_fingerprint") or ""
    ).strip()
    if not supplied_fingerprint:
        raise ParentStrategySelectionError(
            "D4 plan is missing plan_fingerprint"
        )
    expected_fingerprint = canonical_fingerprint(_plan_core(plan))
    if supplied_fingerprint != expected_fingerprint:
        raise ParentStrategySelectionError(
            "D4 plan fingerprint does not match frozen plan contents"
        )

    mutation = plan.get("mutation_contract")
    mutation = mutation if isinstance(mutation, dict) else {}
    if int(mutation.get("simultaneous_rule_changes") or 0) != 1:
        raise ParentStrategySelectionError(
            "E1 requires exactly one D4 rule change"
        )
    if mutation.get("risk_guard_mutation_allowed") is not False:
        raise ParentStrategySelectionError(
            "E1 cannot bind a plan that permits Risk Guard mutation"
        )
    if mutation.get("exit_logic_must_remain_unchanged") is not True:
        raise ParentStrategySelectionError(
            "E1 requires unchanged exit logic"
        )

    baseline = plan.get("baseline_contract")
    baseline = baseline if isinstance(baseline, dict) else {}
    required_true = (
        "parent_strategy_required",
        "immutable_parent_strategy_version_required",
        "immutable_parent_genome_fingerprint_required",
        "same_parent_for_baseline_and_variant",
        "same_validation_protocol_required",
        "same_execution_protocol_required",
        "exit_logic_unchanged",
    )
    for key in required_true:
        if baseline.get(key) is not True:
            raise ParentStrategySelectionError(
                f"D4 baseline contract is missing required invariant: {key}"
            )

    scope = _scope(plan)
    if not scope["symbols"]:
        raise ParentStrategySelectionError(
            "E1 requires explicit D4 symbol scope"
        )
    if not scope["timeframes"]:
        raise ParentStrategySelectionError(
            "E1 requires explicit D4 timeframe scope"
        )
    for value in scope["timeframes"]:
        _timeframe_minutes(value)

    return scope


def _parent_declared_scope(
    genome: dict[str, Any],
    *,
    plural_key: str,
    fallback_keys: tuple[str, ...],
) -> list[str]:
    raw_scope = genome.get("scope")
    raw_scope = raw_scope if isinstance(raw_scope, dict) else {}

    values = _string_list(raw_scope.get(plural_key))
    if values:
        return values

    for key in fallback_keys:
        values = _string_list(genome.get(key))
        if values:
            return values
    return []


def _validate_scope_compatibility(
    *,
    scope: dict[str, Any],
    genome: dict[str, Any],
) -> dict[str, Any]:
    parent_symbols = _parent_declared_scope(
        genome,
        plural_key="symbols",
        fallback_keys=("symbol_scope", "symbols"),
    )
    if parent_symbols and not set(scope["symbols"]).issubset(
        set(parent_symbols)
    ):
        raise ParentStrategySelectionError(
            "D4 symbol scope is outside the parent strategy scope"
        )

    parent_timeframes = _parent_declared_scope(
        genome,
        plural_key="timeframes",
        fallback_keys=("timeframe_scope", "timeframes"),
    )
    parent_timeframe_minutes = sorted(
        {
            _timeframe_minutes(value)
            for value in parent_timeframes
        }
    )
    requested_timeframe_minutes = sorted(
        {
            _timeframe_minutes(value)
            for value in scope["timeframes"]
        }
    )
    if (
        parent_timeframe_minutes
        and not set(requested_timeframe_minutes).issubset(
            set(parent_timeframe_minutes)
        )
    ):
        raise ParentStrategySelectionError(
            "D4 timeframe scope is outside the parent strategy scope"
        )

    parent_regimes = _parent_declared_scope(
        genome,
        plural_key="regimes",
        fallback_keys=("regime_scope", "regimes"),
    )
    if (
        parent_regimes
        and scope["regimes"]
        and not set(scope["regimes"]).issubset(set(parent_regimes))
    ):
        raise ParentStrategySelectionError(
            "D4 regime scope is outside the parent strategy scope"
        )

    return {
        "requested_symbols": scope["symbols"],
        "requested_timeframes": scope["timeframes"],
        "requested_regimes": scope["regimes"],
        "parent_declared_symbols": parent_symbols,
        "parent_declared_timeframes": parent_timeframes,
        "parent_declared_regimes": parent_regimes,
    }


def _validate_strategy_row(
    *,
    row: dict[str, Any],
    scope: dict[str, Any],
) -> tuple[dict[str, Any], dict[str, Any]]:
    strategy_version_id = str(row.get("id") or "").strip()
    lineage = str(row.get("lineage") or "").strip()
    version = str(row.get("version") or "").strip()
    strategy_type = str(row.get("strategy_type") or "").strip()
    genome = row.get("config_snapshot")
    genome = deepcopy(genome) if isinstance(genome, dict) else {}

    if not strategy_version_id:
        raise ParentStrategySelectionError(
            "Parent strategy version is missing id"
        )
    if not lineage:
        raise ParentStrategySelectionError(
            "Parent strategy version is missing lineage"
        )
    if not version:
        raise ParentStrategySelectionError(
            "Parent strategy version is missing version"
        )
    if not strategy_type:
        raise ParentStrategySelectionError(
            "Parent strategy version is missing strategy_type"
        )
    if not genome:
        raise ParentStrategySelectionError(
            "Parent strategy version is missing immutable config_snapshot"
        )

    if scope.get("lineage") and lineage != scope["lineage"]:
        raise ParentStrategySelectionError(
            "Parent lineage does not match D4 lineage scope"
        )
    if (
        scope.get("strategy_version")
        and version != scope["strategy_version"]
    ):
        raise ParentStrategySelectionError(
            "Parent version does not match D4 strategy-version scope"
        )

    genome_lineage = str(genome.get("lineage") or "").strip()
    if genome_lineage and genome_lineage != lineage:
        raise ParentStrategySelectionError(
            "Parent genome lineage does not match strategy_versions lineage"
        )

    genome_strategy_type = str(
        genome.get("strategy_type") or ""
    ).strip()
    if genome_strategy_type and genome_strategy_type != strategy_type:
        raise ParentStrategySelectionError(
            "Parent genome strategy_type does not match strategy_versions"
        )

    try:
        required_timeframes = list(
            required_timeframes_for_genome(genome)
        )
    except Exception as exc:
        raise ParentStrategySelectionError(
            f"Parent strategy genome is not registry-valid: {exc}"
        ) from exc

    compatibility = _validate_scope_compatibility(
        scope=scope,
        genome=genome,
    )
    compatibility["parent_required_timeframes_minutes"] = (
        required_timeframes
    )

    return genome, compatibility


def _event_sort_key(event: dict[str, Any]) -> tuple[str, int, str]:
    created_at = str(
        to_json_compatible(event.get("created_at")) or ""
    )
    raw_id = str(event.get("id") or "").strip()
    try:
        numeric_id = int(raw_id)
    except ValueError:
        numeric_id = -1
    return created_at, numeric_id, raw_id


def _latest_champion_event(
    *,
    champion_history: list[dict[str, Any]],
    allowed_strategy_version_ids: set[str],
) -> dict[str, Any] | None:
    matches = [
        dict(event)
        for event in champion_history
        if isinstance(event, dict)
        and str(event.get("strategy_version_id") or "").strip()
        in allowed_strategy_version_ids
        and str(event.get("action") or "").strip()
        in {"seeded", "promoted", "rollback"}
    ]
    if not matches:
        return None
    return max(matches, key=_event_sort_key)


def _immutable_strategy_row_snapshot(
    row: dict[str, Any],
) -> dict[str, Any]:
    return to_json_compatible(
        {
            "id": row.get("id"),
            "lineage": row.get("lineage"),
            "version": row.get("version"),
            "strategy_type": row.get("strategy_type"),
            "parent_version_id": row.get("parent_version_id"),
            "source_candidate_id": row.get("source_candidate_id"),
            "source_learning_analysis_run_id": row.get(
                "source_learning_analysis_run_id"
            ),
            "config_snapshot": row.get("config_snapshot"),
            "provenance": row.get("provenance") or {},
            "created_at": row.get("created_at"),
        }
    )


def select_parent_strategy(
    *,
    test_plan: dict[str, Any],
    strategy_versions: list[dict[str, Any]],
    champion_history: list[dict[str, Any]] | None = None,
) -> dict[str, Any]:
    plan = deepcopy(
        test_plan if isinstance(test_plan, dict) else {}
    )
    scope = _validate_plan(plan)

    versions = [
        dict(row)
        for row in strategy_versions
        if isinstance(row, dict)
    ]
    if not versions:
        raise ParentStrategySelectionError(
            "E1 requires at least one immutable strategy version snapshot"
        )

    ids = [
        str(row.get("id") or "").strip()
        for row in versions
    ]
    if any(not value for value in ids):
        raise ParentStrategySelectionError(
            "Every strategy version snapshot must have an id"
        )
    if len(ids) != len(set(ids)):
        raise ParentStrategySelectionError(
            "Duplicate strategy version ids make parent selection ambiguous"
        )

    lineage_scope = scope.get("lineage")
    version_scope = scope.get("strategy_version")
    selected_event: dict[str, Any] | None = None

    if version_scope:
        candidates = [
            row
            for row in versions
            if str(row.get("version") or "").strip()
            == version_scope
            and (
                not lineage_scope
                or str(row.get("lineage") or "").strip()
                == lineage_scope
            )
        ]
        if len(candidates) != 1:
            raise ParentStrategySelectionError(
                "Explicit D4 strategy-version scope must resolve to exactly "
                "one immutable parent"
            )
        selected = candidates[0]
        selection_basis = "explicit_strategy_version_scope"
        selected_event = _latest_champion_event(
            champion_history=champion_history or [],
            allowed_strategy_version_ids={
                str(selected.get("id") or "").strip()
            },
        )
    else:
        if not lineage_scope:
            raise ParentStrategySelectionError(
                "E1 requires D4 lineage or strategy-version scope"
            )
        lineage_candidates = [
            row
            for row in versions
            if str(row.get("lineage") or "").strip()
            == lineage_scope
        ]
        if not lineage_candidates:
            raise ParentStrategySelectionError(
                "No immutable strategy version matches D4 lineage scope"
            )

        by_id = {
            str(row.get("id") or "").strip(): row
            for row in lineage_candidates
        }
        selected_event = _latest_champion_event(
            champion_history=champion_history or [],
            allowed_strategy_version_ids=set(by_id),
        )
        if selected_event is None:
            raise ParentStrategySelectionError(
                "No Champion history entry can bind the D4 lineage"
            )
        selected_id = str(
            selected_event.get("strategy_version_id") or ""
        ).strip()
        selected = by_id[selected_id]
        selection_basis = "latest_champion_for_lineage"

    genome, compatibility = _validate_strategy_row(
        row=selected,
        scope=scope,
    )
    immutable_row = _immutable_strategy_row_snapshot(selected)
    genome_fingerprint = canonical_fingerprint(genome)
    row_fingerprint = canonical_fingerprint(immutable_row)

    parent = {
        "strategy_version_id": str(selected["id"]),
        "strategy_version": str(selected["version"]),
        "lineage": str(selected["lineage"]),
        "strategy_type": str(selected["strategy_type"]),
        "parent_version_id": (
            str(selected["parent_version_id"])
            if selected.get("parent_version_id") is not None
            else None
        ),
        "immutable_parent_genome": genome,
        "parent_genome_fingerprint": genome_fingerprint,
        "strategy_version_row_fingerprint": row_fingerprint,
        "created_at": to_json_compatible(selected.get("created_at")),
    }

    baseline_provenance = {
        "selection_basis": selection_basis,
        "source_plan_fingerprint": plan["plan_fingerprint"],
        "strategy_version_id": parent["strategy_version_id"],
        "strategy_version_row_fingerprint": row_fingerprint,
        "strategy_version_provenance": deepcopy(
            selected.get("provenance")
            if isinstance(selected.get("provenance"), dict)
            else {}
        ),
        "source_candidate_id": (
            str(selected["source_candidate_id"])
            if selected.get("source_candidate_id") is not None
            else None
        ),
        "source_learning_analysis_run_id": (
            str(selected["source_learning_analysis_run_id"])
            if selected.get("source_learning_analysis_run_id") is not None
            else None
        ),
        "champion_history_id": (
            to_json_compatible(selected_event.get("id"))
            if selected_event is not None
            else None
        ),
        "champion_history_action": (
            str(selected_event.get("action") or "")
            if selected_event is not None
            else None
        ),
    }

    binding_core = {
        "parent_selection_version": PARENT_SELECTION_VERSION,
        "parent_selection_policy_version": (
            PARENT_SELECTION_POLICY_VERSION
        ),
        "plan_fingerprint": plan["plan_fingerprint"],
        "selection_basis": selection_basis,
        "parent": parent,
        "scope_compatibility": compatibility,
        "baseline_provenance": baseline_provenance,
    }

    return {
        **binding_core,
        "parent_binding_fingerprint": canonical_fingerprint(
            binding_core
        ),
        "status": "PARENT_BOUND",
        "execution_ready": False,
        "next_stage": "immutable_child_candidate",
        "authority": {
            "child_candidate_creation": False,
            "automatic_test_start": False,
            "historical_test_start": False,
            "paper_mutation": False,
            "risk_guard_mutation": False,
            "promotion": False,
            "live_execution": False,
        },
        "warnings": [
            (
                "E1 binds an immutable baseline only. It does not choose "
                "the mutation parameter or create the child strategy."
            ),
            (
                "Historical execution remains blocked until E2 binds the "
                "exact single-rule mutation to this parent and D4 plan."
            ),
        ],
    }
