"""Trade direction of research candidates and the short-side parking rule.

The research backtest adapter and the PAPER ledger are long-only spot today.
A research candidate carries ONE set of entry/exit rules and one direction:

* ``long``  - goes to candidate validation unchanged;
* ``short`` - parked: ``status = 'needs_feature'`` with
  ``validation_summary.feature_gap.feature = 'short_side_execution'``;
* anything else (the model returned ``both``, nothing or an unknown value) -
  parked the same way and marked ``direction_ambiguous``. A two-sided
  candidate is never split or converted into a long candidate without the
  source saying so.

Parked candidates are not rejected: they stay re-testable once short
execution and a short-capable backtest adapter exist. Nothing here enables
short trading, changes PAPER/LIVE or Risk Guard. The capability gap is
recorded as one ``research_feature_gaps`` row (``normalized_feature_key =
'short_side_execution'``, ``gap_domain = 'external_gap'``, ``gap_code =
'SHORT_SIDE_EXECUTION_MISSING'``, resolver ``short-side-park-v1``) so the
Capability Center shows it as a known external capability gap. The Feature
Builder, schema re-extraction, the capability backfill/B1 inputs and the AI
repair never act on it (see ``PostgresResearchRepository``).
"""

from __future__ import annotations

import re
from hashlib import sha256
from typing import Any

EXECUTABLE_DIRECTION = "long"
SPLIT_DIRECTIONS = {"long", "short"}
AMBIGUOUS_DIRECTION_VALUES = {"both", "unspecified"}

SHORT_SIDE_FEATURE = "short_side_execution"
SHORT_SIDE_GAP_CODE = "SHORT_SIDE_EXECUTION_MISSING"
SHORT_SIDE_GAP_DOMAIN = "external_gap"
SHORT_SIDE_GAP_STATUS = "blocked"
SHORT_SIDE_GAP_RESOLVER_VERSION = "short-side-park-v1"
SHORT_SIDE_PARK_STAGE = "direction_parked"

REASON_SHORT_SIDE = "short_side_execution_not_supported"
REASON_AMBIGUOUS = "direction_ambiguous"

# SQL predicate (no placeholders) for a candidate parked by this module.
# ``{alias}`` is a table alias with its dot, or an empty string.
PARKED_SHORT_SIDE_SQL = (
    "coalesce({alias}validation_summary #>> '{{feature_gap,feature}}', '')"
    " = 'short_side_execution'"
)


def parked_short_side_sql(alias: str = "") -> str:
    prefix = f"{alias}." if alias else ""
    return PARKED_SHORT_SIDE_SQL.format(alias=prefix)


def normalize_direction(value: Any) -> tuple[str, bool]:
    """``(direction, ambiguous)``. Only ``long``/``short`` are unambiguous;
    ``both`` stays ``both`` and a missing/unknown value becomes
    ``unspecified``. Neither is ever turned into a side."""
    text = str(value or "").strip().lower()
    if text in SPLIT_DIRECTIONS:
        return text, False
    if text == "both":
        return "both", True
    return "unspecified", True


def normalize_pair_key(value: Any) -> str | None:
    """The model's free-form ``pair_id`` as a stable slug, or None."""
    text = re.sub(r"[^a-z0-9]+", "-", str(value or "").strip().lower())
    text = text.strip("-")[:64].strip("-")
    return text or None


def pair_id_for(source_id: Any, pair_key: str | None) -> str | None:
    """Deterministic pair id within one research source."""
    if not pair_key:
        return None
    digest = sha256(
        f"tradingcenter:research-direction-pair:{source_id}:{pair_key}".encode(
            "utf-8"
        )
    ).hexdigest()
    return "pair-" + digest[:16]


def is_parked_direction(direction: Any) -> bool:
    return str(direction or "").strip().lower() != EXECUTABLE_DIRECTION


def short_side_feature_gap(
    *,
    direction: Any,
    ambiguous: bool | None = None,
) -> dict[str, Any]:
    observed = str(direction or "").strip().lower() or "unspecified"
    is_ambiguous = (
        bool(ambiguous)
        if ambiguous is not None
        else observed not in SPLIT_DIRECTIONS
    )
    reason = REASON_AMBIGUOUS if is_ambiguous else REASON_SHORT_SIDE
    return {
        "feature": SHORT_SIDE_FEATURE,
        "reason": reason,
        "required_features": [],
        "concept_evidence": [],
        "next_action": (
            "resolve_direction_from_source_evidence"
            if is_ambiguous
            else "await_short_side_execution_support"
        ),
        "resume_policy": (
            "revalidate_after_short_execution_and_short_backtest_adapter"
        ),
        "resolutions": [],
        "field": "direction",
        "observed_value": observed,
        "allowed_values": [EXECUTABLE_DIRECTION],
        "direction_ambiguous": is_ambiguous,
        "execution_authority": False,
    }


def short_side_park_summary(
    *,
    candidate: dict[str, Any] | None = None,
    direction: Any,
    ambiguous: bool | None = None,
    base: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """The ``validation_summary`` of a parked candidate (same shape as the
    existing ``needs_feature`` summaries of ``validate_strategy_candidate``)."""
    gap = short_side_feature_gap(direction=direction, ambiguous=ambiguous)
    summary: dict[str, Any] = {
        "validation_version": "research-validation-v1",
        **({"candidate_id": str(candidate.get("id"))} if candidate and candidate.get("id") else {}),
        **(base or {}),
        "stage": SHORT_SIDE_PARK_STAGE,
        "provider_calls": 0,
        "paper_promotion_allowed": False,
        "final_status": "needs_feature",
        "feature_gap": gap,
        "challenger_eligibility": {
            "eligible": False,
            "paper_promotion_allowed": False,
            "reason": gap["reason"],
        },
    }
    return summary


def short_side_gap_resolution(*, direction: Any, ambiguous: bool | None = None) -> dict[str, Any]:
    gap = short_side_feature_gap(direction=direction, ambiguous=ambiguous)
    return {
        "feature_key": SHORT_SIDE_FEATURE,
        "status": SHORT_SIDE_GAP_STATUS,
        "reason": gap["reason"],
        "observed_direction": gap["observed_value"],
        "direction_ambiguous": gap["direction_ambiguous"],
        "requires": [
            "short_side_execution",
            "short_capable_backtest_adapter",
        ],
        "auto_repair": False,
        "execution_authority": False,
    }


def short_side_capability_ir(*, direction: Any, ambiguous: bool | None = None) -> dict[str, Any]:
    gap = short_side_feature_gap(direction=direction, ambiguous=ambiguous)
    return {
        "target": {
            "key": "execution.short_side",
            "mode": "execution_capability",
            "builder_status": SHORT_SIDE_GAP_STATUS,
            "builder_reason": gap["reason"],
        },
        "missing_requirements": [
            {
                "requirement_key": "execution.short_side",
                "requirement_type": "capability",
                "role": "target",
                "resolution": {"reason": gap["reason"]},
            },
            {
                "requirement_key": "analysis.backtest.short_side_adapter",
                "requirement_type": "capability",
                "role": "dependency",
                "resolution": {"reason": "long_only_spot_adapter"},
            },
        ],
        "policy": SHORT_SIDE_GAP_RESOLVER_VERSION,
    }
