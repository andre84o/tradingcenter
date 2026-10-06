from __future__ import annotations

from copy import deepcopy
from decimal import Decimal
from typing import Any

from app.services.hypothesis_combination_policy import (
    COMBINATION_POLICY_VERSION,
)
from app.services.hypothesis_complexity_budget import (
    COMPLEXITY_BUDGET_VERSION,
)
from app.services.knowledge_bank import canonical_fingerprint


RANKING_VERSION = "hypothesis-ranking-v1"
RANKING_POLICY_VERSION = (
    "evidence-novelty-information-cost-lexicographic-v1"
)

QUALITY_WEIGHTS = {
    "weak": Decimal("0.35"),
    "medium": Decimal("0.65"),
    "strong": Decimal("1.00"),
}
EVIDENCE_UNCERTAINTY = {
    "ASSOCIATION_ONLY": Decimal("1.00"),
    "OBSERVED": Decimal("0.75"),
    "TESTED_SUPPORTED": Decimal("0.20"),
}
TEST_COST_UTILITY = {
    "low": Decimal("1.00"),
    "medium": Decimal("0.60"),
    "high": Decimal("0.30"),
}


def _metric(value: Decimal) -> str:
    return format(
        value.quantize(Decimal("0.00000001")),
        "f",
    )


def _authority_clear(payload: dict[str, Any]) -> bool:
    authority = payload.get("authority")
    if not isinstance(authority, dict):
        return True
    return not any(bool(value) for value in authority.values())


def _components(
    combination: dict[str, Any],
) -> list[dict[str, Any]]:
    raw = combination.get("components")
    if not isinstance(raw, list):
        return []
    return [
        dict(row)
        for row in raw
        if isinstance(row, dict)
    ]


def _quality_score(
    components: list[dict[str, Any]],
) -> Decimal | None:
    weights: list[Decimal] = []
    for component in components:
        quality = str(
            component.get("evidence_quality") or ""
        ).strip().lower()
        weight = QUALITY_WEIGHTS.get(quality)
        if weight is None:
            return None
        weights.append(weight)
    if not weights:
        return None
    return sum(weights, Decimal("0")) / Decimal(len(weights))


def _uncertainty_score(
    components: list[dict[str, Any]],
) -> Decimal | None:
    weights: list[Decimal] = []
    for component in components:
        state = str(
            component.get("evidence_state") or ""
        ).strip().upper()
        weight = EVIDENCE_UNCERTAINTY.get(state)
        if weight is None:
            return None
        weights.append(weight)
    if not weights:
        return None
    return sum(weights, Decimal("0")) / Decimal(len(weights))


def _source_diversity(
    components: list[dict[str, Any]],
) -> Decimal:
    if not components:
        return Decimal("0")
    sources = {
        str(component.get("source_id") or "").strip()
        for component in components
        if str(component.get("source_id") or "").strip()
    }
    return min(
        Decimal("1"),
        Decimal(len(sources)) / Decimal(len(components)),
    )


def _scope_list(
    combination: dict[str, Any],
    key: str,
) -> list[str]:
    scope = combination.get("combined_scope")
    if not isinstance(scope, dict):
        return []
    value = scope.get(key)
    if not isinstance(value, list):
        return []
    return sorted(
        {
            str(item).strip()
            for item in value
            if str(item or "").strip()
        }
    )


def estimate_test_cost(
    *,
    combination: dict[str, Any],
) -> dict[str, Any]:
    symbols = _scope_list(combination, "symbols")
    timeframes = _scope_list(combination, "timeframes")
    regimes = _scope_list(combination, "regimes")

    if not symbols or not timeframes:
        return {
            "level": "high",
            "utility_score": _metric(TEST_COST_UTILITY["high"]),
            "basis": "scope_breadth_proxy_v1",
            "reason": "symbol_or_timeframe_scope_unspecified",
            "work_units": None,
            "symbols": symbols,
            "timeframes": timeframes,
            "regimes": regimes,
        }

    work_units = (
        len(symbols)
        * len(timeframes)
        * max(len(regimes), 1)
    )
    if work_units <= 2:
        level = "low"
    elif work_units <= 6:
        level = "medium"
    else:
        level = "high"

    return {
        "level": level,
        "utility_score": _metric(TEST_COST_UTILITY[level]),
        "basis": "scope_breadth_proxy_v1",
        "reason": "explicit_scope_work_units",
        "work_units": work_units,
        "symbols": symbols,
        "timeframes": timeframes,
        "regimes": regimes,
    }


def _hypothesis_seed(
    *,
    combination: dict[str, Any],
    complexity: dict[str, Any],
) -> dict[str, Any]:
    units = complexity.get("rule_change_units")
    units = (
        [dict(row) for row in units if isinstance(row, dict)]
        if isinstance(units, list)
        else []
    )
    if len(units) != 1:
        return {}

    unit = units[0]
    scope = combination.get("combined_scope")
    scope = dict(scope) if isinstance(scope, dict) else {}
    seed = {
        "rule_subject_key": str(
            unit.get("rule_subject_key") or ""
        ).strip(),
        "effect_directions": sorted(
            {
                str(value).strip()
                for value in (
                    unit.get("effect_directions") or []
                )
                if str(value or "").strip()
            }
        ),
        "combined_scope": scope,
        "rule_knowledge_item_ids": sorted(
            {
                str(value).strip()
                for value in (
                    unit.get("knowledge_item_ids") or []
                )
                if str(value or "").strip()
            }
        ),
        "context_knowledge_item_ids": sorted(
            {
                str(value).strip()
                for value in (
                    complexity.get(
                        "context_knowledge_item_ids"
                    )
                    or []
                )
                if str(value or "").strip()
            }
        ),
    }
    seed["hypothesis_identity_fingerprint"] = canonical_fingerprint(
        {
            "rule_subject_key": seed["rule_subject_key"],
            "effect_directions": seed["effect_directions"],
            "combined_scope": seed["combined_scope"],
            "complexity_policy": (
                complexity.get("complexity_budget_version")
            ),
        }
    )
    return seed


def _novelty_score(
    *,
    seed: dict[str, Any],
    prior_hypotheses: list[dict[str, Any]],
) -> tuple[Decimal, str, int]:
    identity = str(
        seed.get("hypothesis_identity_fingerprint") or ""
    ).strip()
    subject = str(
        seed.get("rule_subject_key") or ""
    ).strip()

    exact_matches = 0
    subject_matches = 0
    for prior in prior_hypotheses:
        if not isinstance(prior, dict):
            continue
        prior_identity = str(
            prior.get("hypothesis_identity_fingerprint") or ""
        ).strip()
        prior_subject = str(
            prior.get("rule_subject_key") or ""
        ).strip()
        if identity and prior_identity == identity:
            exact_matches += 1
        if subject and prior_subject == subject:
            subject_matches += 1

    if exact_matches > 0:
        return Decimal("0"), "exact_hypothesis_seen", exact_matches
    if subject_matches > 0:
        return Decimal("0.50"), "rule_subject_seen", subject_matches
    return Decimal("1.00"), "new_rule_subject", 0


def _candidate_row(
    *,
    candidate: dict[str, Any],
    prior_hypotheses: list[dict[str, Any]],
) -> dict[str, Any]:
    combination = candidate.get("combination")
    combination = (
        deepcopy(combination)
        if isinstance(combination, dict)
        else {}
    )
    complexity = candidate.get("complexity")
    complexity = (
        deepcopy(complexity)
        if isinstance(complexity, dict)
        else {}
    )

    blocks: list[dict[str, str]] = []

    def block(code: str, message: str) -> None:
        blocks.append(
            {
                "code": code,
                "message": message,
            }
        )

    if (
        str(combination.get("policy_version") or "")
        != COMBINATION_POLICY_VERSION
    ):
        block(
            "D1_POLICY_VERSION_MISMATCH",
            "Ranking requires the current D1 Combination Policy.",
        )
    if combination.get("eligible") is not True:
        block(
            "D1_COMBINATION_NOT_ELIGIBLE",
            "D1 combination is not eligible.",
        )
    if not _authority_clear(combination):
        block(
            "D1_AUTHORITY_VIOLATION",
            "D1 output unexpectedly grants downstream authority.",
        )

    if (
        str(complexity.get("complexity_budget_version") or "")
        != COMPLEXITY_BUDGET_VERSION
    ):
        block(
            "D2_POLICY_VERSION_MISMATCH",
            "Ranking requires the current D2 Complexity Budget.",
        )
    if complexity.get("eligible") is not True:
        block(
            "D2_COMPLEXITY_NOT_ELIGIBLE",
            "D2 complexity decision is not eligible for ranking.",
        )
    if str(complexity.get("decision") or "") != (
        "ELIGIBLE_FOR_HYPOTHESIS_RANKING"
    ):
        block(
            "D2_DECISION_NOT_ELIGIBLE",
            (
                "D2 decision must be "
                "ELIGIBLE_FOR_HYPOTHESIS_RANKING."
            ),
        )
    if str(complexity.get("next_stage") or "") != (
        "hypothesis_ranking"
    ):
        block(
            "D2_STAGE_MISMATCH",
            "D2 next_stage must be hypothesis_ranking.",
        )
    if not _authority_clear(complexity):
        block(
            "D2_AUTHORITY_VIOLATION",
            "D2 output unexpectedly grants downstream authority.",
        )

    source_combination_fingerprint = str(
        complexity.get("source_combination_fingerprint") or ""
    ).strip()
    combination_fingerprint = str(
        combination.get("combination_fingerprint") or ""
    ).strip()
    if (
        not source_combination_fingerprint
        or source_combination_fingerprint
        != combination_fingerprint
    ):
        block(
            "D1_D2_FINGERPRINT_MISMATCH",
            "D2 does not reference the supplied D1 combination.",
        )

    seed = _hypothesis_seed(
        combination=combination,
        complexity=complexity,
    )
    if not seed.get("rule_subject_key"):
        block(
            "HYPOTHESIS_RULE_SUBJECT_MISSING",
            "Rankable hypothesis requires exactly one rule subject.",
        )

    components = _components(combination)
    quality = _quality_score(components)
    uncertainty = _uncertainty_score(components)
    if quality is None:
        block(
            "EVIDENCE_QUALITY_UNAVAILABLE",
            "Evidence quality cannot be scored deterministically.",
        )
        quality = Decimal("0")
    if uncertainty is None:
        block(
            "EVIDENCE_UNCERTAINTY_UNAVAILABLE",
            "Evidence maturity cannot be scored deterministically.",
        )
        uncertainty = Decimal("0")

    diversity = _source_diversity(components)
    information_gain = (
        uncertainty
        * (
            Decimal("0.50")
            + Decimal("0.50") * diversity
        )
    )

    novelty, novelty_reason, novelty_matches = _novelty_score(
        seed=seed,
        prior_hypotheses=prior_hypotheses,
    )
    cost = estimate_test_cost(combination=combination)
    cost_utility = TEST_COST_UTILITY[cost["level"]]

    candidate_identity = str(
        candidate.get("candidate_key") or ""
    ).strip()
    if not candidate_identity:
        candidate_identity = seed.get(
            "hypothesis_identity_fingerprint"
        ) or canonical_fingerprint(
            {
                "combination": combination_fingerprint,
                "complexity": complexity.get(
                    "complexity_fingerprint"
                ),
            }
        )

    row = {
        "candidate_key": candidate_identity,
        "eligible": not blocks,
        "rank": None,
        "hypothesis_seed": seed,
        "upstream": {
            "combination_policy_version": str(
                combination.get("policy_version") or ""
            ),
            "combination_fingerprint": combination_fingerprint,
            "complexity_budget_version": str(
                complexity.get("complexity_budget_version") or ""
            ),
            "complexity_fingerprint": str(
                complexity.get("complexity_fingerprint") or ""
            ),
        },
        "evidence_quality_score": _metric(quality),
        "novelty": {
            "score": _metric(novelty),
            "reason": novelty_reason,
            "prior_match_count": novelty_matches,
        },
        "expected_information_gain": {
            "score": _metric(information_gain),
            "evidence_uncertainty_score": _metric(uncertainty),
            "source_diversity_score": _metric(diversity),
            "basis": (
                "evidence_uncertainty_x_source_diversity_v1"
            ),
        },
        "test_cost": cost,
        "independent_source_count": len(
            {
                str(row.get("source_id") or "").strip()
                for row in components
                if str(row.get("source_id") or "").strip()
            }
        ),
        "component_count": len(components),
        "blocks": sorted(
            blocks,
            key=lambda item: (item["code"], item["message"]),
        ),
        "warnings": [],
    }
    if novelty == Decimal("0"):
        row["warnings"].append(
            "Exact hypothesis identity has prior history; novelty is zero."
        )
    if cost["reason"] == "symbol_or_timeframe_scope_unspecified":
        row["warnings"].append(
            "Test cost is conservatively high because scope is incomplete."
        )

    row["ranking_fingerprint"] = canonical_fingerprint(
        {
            "ranking_version": RANKING_VERSION,
            "ranking_policy_version": RANKING_POLICY_VERSION,
            "hypothesis_seed": seed,
            "upstream": row["upstream"],
            "evidence_quality_score": row[
                "evidence_quality_score"
            ],
            "novelty": row["novelty"],
            "expected_information_gain": row[
                "expected_information_gain"
            ],
            "test_cost": row["test_cost"],
            "blocks": row["blocks"],
        }
    )
    return row


def _ranking_key(row: dict[str, Any]) -> tuple[Any, ...]:
    return (
        -Decimal(str(row["evidence_quality_score"])),
        -Decimal(str(row["novelty"]["score"])),
        -Decimal(
            str(row["expected_information_gain"]["score"])
        ),
        -Decimal(str(row["test_cost"]["utility_score"])),
        -int(row["independent_source_count"]),
        str(row["hypothesis_seed"].get(
            "hypothesis_identity_fingerprint"
        ) or ""),
        str(row["candidate_key"]),
    )


def rank_hypotheses(
    *,
    candidates: list[dict[str, Any]],
    prior_hypotheses: list[dict[str, Any]],
) -> dict[str, Any]:
    prior = [
        dict(row)
        for row in prior_hypotheses
        if isinstance(row, dict)
    ]
    rows = [
        _candidate_row(
            candidate=dict(candidate),
            prior_hypotheses=prior,
        )
        for candidate in candidates
        if isinstance(candidate, dict)
    ]

    eligible = [
        row
        for row in rows
        if row["eligible"]
    ]
    eligible.sort(key=_ranking_key)
    for index, row in enumerate(eligible, start=1):
        row["rank"] = index

    ineligible = sorted(
        [
            row
            for row in rows
            if not row["eligible"]
        ],
        key=lambda row: (
            str(row["candidate_key"]),
            str(row["ranking_fingerprint"]),
        ),
    )
    ordered = eligible + ineligible
    selected = eligible[0] if eligible else None

    result = {
        "ranking_version": RANKING_VERSION,
        "ranking_policy_version": RANKING_POLICY_VERSION,
        "candidate_count": len(rows),
        "eligible_count": len(eligible),
        "rank_basis": [
            "evidence_quality_desc",
            "novelty_desc",
            "expected_information_gain_desc",
            "test_cost_utility_desc",
            "independent_source_count_desc",
            "hypothesis_identity_fingerprint_asc",
            "candidate_key_asc",
        ],
        "rows": ordered,
        "selected_candidate_key": (
            selected["candidate_key"]
            if selected
            else None
        ),
        "selected_hypothesis_identity_fingerprint": (
            selected["hypothesis_seed"][
                "hypothesis_identity_fingerprint"
            ]
            if selected
            else None
        ),
        "next_stage": (
            "test_plan_generation"
            if selected
            else "stop"
        ),
        "authority": {
            "candidate_creation": False,
            "automatic_test_start": False,
            "paper_mutation": False,
            "promotion": False,
            "live_execution": False,
        },
        "warnings": [
            (
                "Ranking prioritizes research questions only; it does not "
                "claim that a hypothesis is beneficial."
            ),
            (
                "Expected information gain is a deterministic proxy, not "
                "a causal or Bayesian posterior estimate."
            ),
            (
                "Test cost is a scope-breadth proxy until D4 generates "
                "an explicit historical test plan."
            ),
        ],
    }
    result["result_fingerprint"] = canonical_fingerprint(
        {
            "ranking_version": RANKING_VERSION,
            "ranking_policy_version": RANKING_POLICY_VERSION,
            "prior_hypotheses": sorted(
                [
                    {
                        "hypothesis_identity_fingerprint": str(
                            row.get(
                                "hypothesis_identity_fingerprint"
                            )
                            or ""
                        ),
                        "rule_subject_key": str(
                            row.get("rule_subject_key") or ""
                        ),
                    }
                    for row in prior
                ],
                key=lambda row: (
                    row["hypothesis_identity_fingerprint"],
                    row["rule_subject_key"],
                ),
            ),
            "rows": [
                {
                    "candidate_key": row["candidate_key"],
                    "rank": row["rank"],
                    "ranking_fingerprint": row[
                        "ranking_fingerprint"
                    ],
                }
                for row in ordered
            ],
        }
    )
    return result
