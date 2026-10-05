from __future__ import annotations

from collections import Counter, defaultdict
from decimal import Decimal, InvalidOperation
from statistics import median
from typing import Any, Iterable

from app.services.entry_counterfactual_research import (
    RULE_CANNOT_BE_RELIABLY_EVALUATED,
    RULE_TESTED_BENEFICIAL,
    _evaluate_variant,
)
from app.services.research_candidate_entry_counterfactual import (
    ANALYZER_VERSION as SOURCE_ANALYZER_VERSION,
)


ANALYZER_VERSION = "research-candidate-counterfactual-review-v1"
POLICY_VERSION = "frozen-0.10-cross-symbol-window-review-v1"
RULE_FAMILY = "resistance_room_gate"
SOURCE_FAILURE_FAMILY = "POOR_RESISTANCE_ROOM"
REVIEW_THRESHOLD = Decimal("0.10")
REVIEW_VARIANT_ID = "distance_only:X=0.10"
EXPECTED_SYMBOLS = ("BTC/USD", "ETH/USD")

REVIEW_READY_FOR_RULE_DECISION = "REVIEW_READY_FOR_RULE_DECISION"
REVIEW_INSUFFICIENT = "REVIEW_INSUFFICIENT"

ZERO = Decimal("0")


class ResearchCandidateCounterfactualReviewError(RuntimeError):
    pass


def _d(value: Any) -> Decimal | None:
    if value is None or isinstance(value, bool):
        return None
    try:
        parsed = Decimal(str(value))
    except (InvalidOperation, TypeError, ValueError):
        return None
    return parsed if parsed.is_finite() else None


def _metric(value: Decimal | None) -> str | None:
    if value is None:
        return None
    return str(value.quantize(Decimal("0.00000001")))


def _rate(
    numerator: int,
    denominator: int,
) -> str | None:
    if denominator <= 0:
        return None
    return _metric(
        Decimal(numerator) / Decimal(denominator)
    )


def _review_definition() -> dict[str, Any]:
    return {
        "variant_id": REVIEW_VARIANT_ID,
        "family": "distance_only",
        "distance_threshold_pct": _metric(
            REVIEW_THRESHOLD
        ),
        "strength_threshold": None,
    }


def _blocked_by_review_rule(
    entry: dict[str, Any],
) -> bool:
    if not bool(entry.get("context_available")):
        return False
    if not bool(entry.get("resistance_present")):
        return False
    room = _d(entry.get("resistance_room_pct"))
    return (
        room is not None
        and room < REVIEW_THRESHOLD
    )


def _sum_returns(
    entries: Iterable[dict[str, Any]],
) -> Decimal | None:
    values = [
        value
        for row in entries
        if (
            value := _d(
                row.get("actual_net_return_pct")
            )
        )
        is not None
    ]
    if not values:
        return None
    return sum(values, ZERO)


def _with_additive_impact(
    *,
    result: dict[str, Any],
    entries: list[dict[str, Any]],
) -> dict[str, Any]:
    blocked = [
        row
        for row in entries
        if _blocked_by_review_rule(row)
    ]
    accepted = [
        row
        for row in entries
        if (
            bool(row.get("context_available"))
            and not _blocked_by_review_rule(row)
        )
    ]
    baseline_sum = _sum_returns(
        row
        for row in entries
        if bool(row.get("context_available"))
    )
    blocked_sum = _sum_returns(blocked)
    accepted_sum = _sum_returns(accepted)
    counterfactual_delta = (
        -blocked_sum
        if blocked_sum is not None
        else None
    )

    loss_rate = _d(
        result.get("loss_avoidance_rate")
    )
    false_rate = _d(
        result.get("false_positive_block_rate")
    )
    tradeoff_edge = (
        loss_rate - false_rate
        if (
            loss_rate is not None
            and false_rate is not None
        )
        else None
    )
    mean_evaluable = _d(
        result.get("mean_net_return_evaluable")
    )
    mean_accepted = _d(
        result.get("mean_net_return_accepted")
    )
    mean_delta = (
        mean_accepted - mean_evaluable
        if (
            mean_evaluable is not None
            and mean_accepted is not None
        )
        else None
    )

    return {
        **result,
        "tradeoff_edge": _metric(tradeoff_edge),
        "accepted_mean_delta_pct": _metric(mean_delta),
        "baseline_sum_net_return_pct_points": _metric(
            baseline_sum
        ),
        "blocked_sum_net_return_pct_points": _metric(
            blocked_sum
        ),
        "accepted_sum_net_return_pct_points": _metric(
            accepted_sum
        ),
        "counterfactual_delta_sum_pct_points": _metric(
            counterfactual_delta
        ),
    }


def _evaluate_entries(
    entries: list[dict[str, Any]],
) -> dict[str, Any]:
    context_count = sum(
        1
        for row in entries
        if bool(row.get("context_available"))
    )
    raw = _evaluate_variant(
        definition=_review_definition(),
        entries=entries,
        eligible_entry_universe=len(entries),
        excluded_missing_context=(
            len(entries) - context_count
        ),
    )
    return _with_additive_impact(
        result=raw,
        entries=entries,
    )


def _validate_source(
    source_result: dict[str, Any],
) -> dict[str, Any]:
    if (
        str(source_result.get("analyzer_version") or "")
        != SOURCE_ANALYZER_VERSION
    ):
        raise ResearchCandidateCounterfactualReviewError(
            "Review requires Research Candidate Entry "
            "Counterfactual v1"
        )
    if (
        str(source_result.get("rule_family") or "")
        != RULE_FAMILY
    ):
        raise ResearchCandidateCounterfactualReviewError(
            "Review requires resistance_room_gate"
        )
    if (
        str(
            source_result.get(
                "selected_failure_family"
            )
            or ""
        )
        != SOURCE_FAILURE_FAMILY
    ):
        raise ResearchCandidateCounterfactualReviewError(
            "Review requires POOR_RESISTANCE_ROOM"
        )

    authority = (
        source_result.get("authority")
        if isinstance(
            source_result.get("authority"),
            dict,
        )
        else {}
    )
    forbidden = (
        "execution_authority",
        "paper_mutation_allowed",
        "candidate_creation_allowed",
        "production_threshold_selection_allowed",
        "automatic_experiment_start_allowed",
        "promotion_allowed",
        "live_execution_allowed",
    )
    if any(bool(authority.get(key)) for key in forbidden):
        raise ResearchCandidateCounterfactualReviewError(
            "Source counterfactual has unexpected authority"
        )

    aggregate = next(
        (
            row
            for row in source_result.get("variants") or []
            if (
                isinstance(row, dict)
                and str(row.get("variant_id") or "")
                == REVIEW_VARIANT_ID
            )
        ),
        None,
    )
    if aggregate is None:
        raise ResearchCandidateCounterfactualReviewError(
            "Frozen 0.10% variant is missing"
        )
    if (
        str(aggregate.get("rule_evidence_status") or "")
        != RULE_TESTED_BENEFICIAL
    ):
        raise ResearchCandidateCounterfactualReviewError(
            "0.10% must be the beneficial aggregate "
            "variant before robustness review"
        )

    entries = source_result.get("entries")
    if not isinstance(entries, list) or not entries:
        raise ResearchCandidateCounterfactualReviewError(
            "Counterfactual entries are missing"
        )
    return aggregate


def _symbol_review(
    entries: list[dict[str, Any]],
) -> list[dict[str, Any]]:
    grouped: dict[str, list[dict[str, Any]]] = defaultdict(list)
    for row in entries:
        grouped[str(row.get("symbol") or "unknown")].append(
            row
        )

    outputs: list[dict[str, Any]] = []
    for symbol in sorted(grouped):
        result = _evaluate_entries(grouped[symbol])
        outputs.append(
            {
                "symbol": symbol,
                **result,
            }
        )
    return outputs


def _window_review(
    entries: list[dict[str, Any]],
) -> list[dict[str, Any]]:
    grouped: dict[
        tuple[str, int],
        list[dict[str, Any]],
    ] = defaultdict(list)
    for row in entries:
        grouped[
            (
                str(row.get("symbol") or "unknown"),
                int(row.get("window_index") or 0),
            )
        ].append(row)

    outputs: list[dict[str, Any]] = []
    for (symbol, window_index), rows in sorted(
        grouped.items()
    ):
        result = _evaluate_entries(rows)
        outputs.append(
            {
                "symbol": symbol,
                "window_index": window_index,
                **result,
            }
        )
    return outputs


def _cross_symbol_summary(
    rows: list[dict[str, Any]],
) -> dict[str, Any]:
    by_symbol = {
        str(row["symbol"]): row
        for row in rows
    }
    missing = [
        symbol
        for symbol in EXPECTED_SYMBOLS
        if symbol not in by_symbol
    ]
    required = [
        by_symbol[symbol]
        for symbol in EXPECTED_SYMBOLS
        if symbol in by_symbol
    ]
    cannot = [
        row
        for row in required
        if (
            row["rule_evidence_status"]
            == RULE_CANNOT_BE_RELIABLY_EVALUATED
        )
    ]
    beneficial = [
        row
        for row in required
        if (
            row["rule_evidence_status"]
            == RULE_TESTED_BENEFICIAL
        )
    ]

    if missing or cannot:
        status = "CROSS_SYMBOL_INSUFFICIENT"
    elif len(beneficial) == len(EXPECTED_SYMBOLS):
        status = "CROSS_SYMBOL_REPLICATED_BENEFICIAL"
    else:
        status = "CROSS_SYMBOL_NOT_REPLICATED"

    return {
        "status": status,
        "expected_symbols": list(EXPECTED_SYMBOLS),
        "missing_symbols": missing,
        "beneficial_symbols": [
            str(row["symbol"])
            for row in beneficial
        ],
        "not_beneficial_symbols": [
            str(row["symbol"])
            for row in required
            if (
                row["rule_evidence_status"]
                not in {
                    RULE_TESTED_BENEFICIAL,
                    RULE_CANNOT_BE_RELIABLY_EVALUATED,
                }
            )
        ],
        "insufficient_symbols": [
            str(row["symbol"])
            for row in cannot
        ],
    }


def _window_summary(
    rows: list[dict[str, Any]],
) -> dict[str, Any]:
    beneficial = [
        row
        for row in rows
        if (
            row["rule_evidence_status"]
            == RULE_TESTED_BENEFICIAL
        )
    ]
    insufficient = [
        row
        for row in rows
        if (
            row["rule_evidence_status"]
            == RULE_CANNOT_BE_RELIABLY_EVALUATED
        )
    ]
    not_beneficial = [
        row
        for row in rows
        if (
            row["rule_evidence_status"]
            not in {
                RULE_TESTED_BENEFICIAL,
                RULE_CANNOT_BE_RELIABLY_EVALUATED,
            }
        )
    ]
    evaluable = beneficial + not_beneficial

    if not evaluable:
        status = "WINDOW_EVIDENCE_INSUFFICIENT"
    elif beneficial and not_beneficial:
        status = "WINDOW_RESULTS_MIXED"
    elif beneficial:
        status = "ALL_EVALUABLE_WINDOWS_BENEFICIAL"
    else:
        status = "NO_EVALUABLE_WINDOWS_BENEFICIAL"

    edges = [
        value
        for row in evaluable
        if (
            value := _d(row.get("tradeoff_edge"))
        )
        is not None
    ]
    deltas = [
        value
        for row in rows
        if (
            value := _d(
                row.get(
                    "counterfactual_delta_sum_pct_points"
                )
            )
        )
        is not None
    ]
    positive_deltas = sorted(
        (
            value
            for value in deltas
            if value > ZERO
        ),
        reverse=True,
    )
    positive_total = sum(
        positive_deltas,
        ZERO,
    )

    top_1_share = (
        positive_deltas[0] / positive_total
        if positive_deltas and positive_total > ZERO
        else None
    )
    top_3_share = (
        sum(
            positive_deltas[:3],
            ZERO,
        )
        / positive_total
        if positive_deltas and positive_total > ZERO
        else None
    )

    return {
        "status": status,
        "window_groups": len(rows),
        "evaluable_windows": len(evaluable),
        "beneficial_windows": len(beneficial),
        "not_beneficial_windows": len(not_beneficial),
        "insufficient_windows": len(insufficient),
        "beneficial_window_rate_among_evaluable": _rate(
            len(beneficial),
            len(evaluable),
        ),
        "median_tradeoff_edge": (
            _metric(Decimal(str(median(edges))))
            if edges
            else None
        ),
        "positive_delta_windows": sum(
            1
            for value in deltas
            if value > ZERO
        ),
        "negative_delta_windows": sum(
            1
            for value in deltas
            if value < ZERO
        ),
        "zero_delta_windows": sum(
            1
            for value in deltas
            if value == ZERO
        ),
        "top_1_positive_window_share": _metric(
            top_1_share
        ),
        "top_3_positive_window_share": _metric(
            top_3_share
        ),
    }


def _integrity_checks(
    *,
    aggregate: dict[str, Any],
    symbols: list[dict[str, Any]],
    windows: list[dict[str, Any]],
) -> dict[str, Any]:
    checks = {
        "symbol_trade_count_matches": (
            sum(
                int(row["evaluated_entries"])
                for row in symbols
            )
            == int(aggregate["evaluated_entries"])
        ),
        "window_trade_count_matches": (
            sum(
                int(row["evaluated_entries"])
                for row in windows
            )
            == int(aggregate["evaluated_entries"])
        ),
        "symbol_blocked_count_matches": (
            sum(
                int(row["blocked_entries"])
                for row in symbols
            )
            == int(aggregate["blocked_entries"])
        ),
        "window_blocked_count_matches": (
            sum(
                int(row["blocked_entries"])
                for row in windows
            )
            == int(aggregate["blocked_entries"])
        ),
        "window_blocked_loser_count_matches": (
            sum(
                int(row["blocked_losers"])
                for row in windows
            )
            == int(aggregate["blocked_losers"])
        ),
        "window_blocked_winner_count_matches": (
            sum(
                int(row["blocked_winners"])
                for row in windows
            )
            == int(aggregate["blocked_winners"])
        ),
    }
    failed = [
        name
        for name, passed in checks.items()
        if not passed
    ]
    if failed:
        raise ResearchCandidateCounterfactualReviewError(
            "Counterfactual review integrity failed: "
            + ", ".join(failed)
        )
    return {
        "status": "passed",
        "checks_performed": len(checks),
        "failed_checks": 0,
        "checks": checks,
    }


def build_counterfactual_result_review(
    *,
    source_result: dict[str, Any],
) -> dict[str, Any]:
    aggregate_source = _validate_source(
        source_result
    )
    entries = [
        dict(row)
        for row in source_result["entries"]
        if isinstance(row, dict)
    ]
    aggregate = _evaluate_entries(entries)
    if (
        aggregate["blocked_entries"]
        != aggregate_source["blocked_entries"]
        or aggregate["blocked_losers"]
        != aggregate_source["blocked_losers"]
        or aggregate["blocked_winners"]
        != aggregate_source["blocked_winners"]
    ):
        raise ResearchCandidateCounterfactualReviewError(
            "Recomputed 0.10% aggregate does not match "
            "source counterfactual"
        )

    symbols = _symbol_review(entries)
    windows = _window_review(entries)
    cross_symbol = _cross_symbol_summary(symbols)
    window_summary = _window_summary(windows)
    integrity = _integrity_checks(
        aggregate=aggregate,
        symbols=symbols,
        windows=windows,
    )

    expected_present = all(
        symbol in {
            str(row["symbol"])
            for row in symbols
        }
        for symbol in EXPECTED_SYMBOLS
    )
    review_status = (
        REVIEW_READY_FOR_RULE_DECISION
        if (
            expected_present
            and bool(windows)
            and aggregate[
                "rule_evidence_status"
            ]
            == RULE_TESTED_BENEFICIAL
        )
        else REVIEW_INSUFFICIENT
    )

    return {
        "analyzer_version": ANALYZER_VERSION,
        "policy_version": POLICY_VERSION,
        "candidate_id": str(
            source_result.get("candidate_id") or ""
        ),
        "source_analyzer_version": (
            SOURCE_ANALYZER_VERSION
        ),
        "source_input_fingerprint": str(
            source_result.get("input_fingerprint")
            or ""
        ),
        "ranking_run_id": str(
            source_result.get("ranking_run_id") or ""
        ),
        "selected_failure_family": (
            SOURCE_FAILURE_FAMILY
        ),
        "rule_family": RULE_FAMILY,
        "review_threshold_pct": _metric(
            REVIEW_THRESHOLD
        ),
        "review_variant_id": REVIEW_VARIANT_ID,
        "review_status": review_status,
        "aggregate": aggregate,
        "per_symbol": symbols,
        "cross_symbol_summary": cross_symbol,
        "per_window": windows,
        "window_summary": window_summary,
        "integrity_checks": integrity,
        "authority": {
            "execution_authority": False,
            "paper_mutation_allowed": False,
            "candidate_creation_allowed": False,
            "production_threshold_selection_allowed": False,
            "automatic_experiment_start_allowed": False,
            "promotion_allowed": False,
            "live_execution_allowed": False,
        },
        "next_stage": (
            "counterfactual_rule_decision"
            if (
                review_status
                == REVIEW_READY_FOR_RULE_DECISION
            )
            else "counterfactual_review_insufficient"
        ),
        "warnings": [
            (
                "This review is frozen to the already-observed "
                "0.10% research variant; it does not search for "
                "a new threshold."
            ),
            (
                "Cross-symbol status requires separate BTC/USD "
                "and ETH/USD evaluation using the same rule."
            ),
            (
                "Window results are reported per symbol/window; "
                "no arbitrary minimum beneficial-window rate is "
                "invented in v1."
            ),
            (
                "Additive return deltas are sums of historical "
                "trade return percentages, not compounded equity "
                "PnL."
            ),
            (
                "The review reports robustness only. It cannot "
                "create a candidate, mutate PAPER/Risk Guard, "
                "promote a strategy or grant LIVE authority."
            ),
        ],
    }
