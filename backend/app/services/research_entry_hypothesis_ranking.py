from __future__ import annotations

from collections import defaultdict
from decimal import Decimal, InvalidOperation
from hashlib import sha256
import json
from typing import Any


RANKING_VERSION = "entry-failure-hypothesis-ranking-v1.1"
POLICY_VERSION = "coverage-gated-replication-stability-ranking-v1.1"

ZERO = Decimal("0")


class EntryFailureHypothesisRankingError(RuntimeError):
    pass


def _d(value: Any) -> Decimal:
    if value is None or isinstance(value, bool):
        return ZERO
    try:
        parsed = Decimal(str(value))
    except (InvalidOperation, TypeError, ValueError):
        return ZERO
    return parsed if parsed.is_finite() else ZERO


def _metric(value: Decimal) -> str:
    return format(
        value.quantize(Decimal("0.00000001")),
        "f",
    )


def _rate(numerator: int, denominator: int) -> Decimal:
    if denominator <= 0:
        return ZERO
    return Decimal(numerator) / Decimal(denominator)


def _fingerprint(value: Any) -> str:
    encoded = json.dumps(
        value,
        sort_keys=True,
        separators=(",", ":"),
        default=str,
    ).encode("utf-8")
    return sha256(encoded).hexdigest()


def _median(values: list[Decimal]) -> Decimal | None:
    if not values:
        return None
    ordered = sorted(values)
    midpoint = len(ordered) // 2
    if len(ordered) % 2:
        return ordered[midpoint]
    return (
        ordered[midpoint - 1] + ordered[midpoint]
    ) / Decimal("2")


def _rate_distribution(
    rows: list[dict[str, Any]],
    *,
    rate_key: str,
) -> dict[str, Any]:
    values = [
        _d(row.get(rate_key))
        for row in rows
        if int(row.get("covered") or 0) > 0
    ]
    covered = [
        int(row.get("covered") or 0)
        for row in rows
        if int(row.get("covered") or 0) > 0
    ]
    if not values:
        return {
            "comparison_status": "insufficient_slices",
            "slice_count": 0,
            "minimum_covered_trades": 0,
            "maximum_covered_trades": 0,
            "median": None,
            "min": None,
            "max": None,
            "spread": None,
        }

    minimum = min(values)
    maximum = max(values)
    median = _median(values)
    return {
        "comparison_status": (
            "available"
            if len(values) >= 2
            else "insufficient_slices"
        ),
        "slice_count": len(values),
        "minimum_covered_trades": min(covered),
        "maximum_covered_trades": max(covered),
        "median": (
            _metric(median)
            if median is not None
            else None
        ),
        "min": _metric(minimum),
        "max": _metric(maximum),
        "spread": (
            _metric(maximum - minimum)
            if len(values) >= 2
            else None
        ),
    }


def _btc_eth_rate_difference(
    symbol_rows: list[dict[str, Any]],
) -> dict[str, Any]:
    by_symbol = {
        str(row.get("symbol")): row
        for row in symbol_rows
        if int(row.get("covered") or 0) > 0
    }
    btc = by_symbol.get("BTC/USD")
    eth = by_symbol.get("ETH/USD")
    if btc is None or eth is None:
        return {
            "comparison_status": "insufficient_symbol_slices",
            "symbols": ["BTC/USD", "ETH/USD"],
            "btc_covered_trades": (
                int(btc.get("covered") or 0)
                if btc is not None
                else 0
            ),
            "eth_covered_trades": (
                int(eth.get("covered") or 0)
                if eth is not None
                else 0
            ),
            "tag_rate_abs_difference": None,
            "primary_rate_abs_difference": None,
        }

    return {
        "comparison_status": "available",
        "symbols": ["BTC/USD", "ETH/USD"],
        "btc_covered_trades": int(
            btc.get("covered") or 0
        ),
        "eth_covered_trades": int(
            eth.get("covered") or 0
        ),
        "tag_rate_abs_difference": _metric(
            abs(
                _d(btc.get("tag_rate"))
                - _d(eth.get("tag_rate"))
            )
        ),
        "primary_rate_abs_difference": _metric(
            abs(
                _d(btc.get("primary_rate"))
                - _d(eth.get("primary_rate"))
            )
        ),
    }


def _stability_diagnostics(
    *,
    symbol_rows: list[dict[str, Any]],
    window_rows: list[dict[str, Any]],
) -> dict[str, Any]:
    return {
        "diagnostic_only": True,
        "thresholds_applied": False,
        "btc_eth_rate_difference": (
            _btc_eth_rate_difference(symbol_rows)
        ),
        "symbol_tag_rate": _rate_distribution(
            symbol_rows,
            rate_key="tag_rate",
        ),
        "symbol_primary_rate": _rate_distribution(
            symbol_rows,
            rate_key="primary_rate",
        ),
        "window_tag_rate": _rate_distribution(
            window_rows,
            rate_key="tag_rate",
        ),
        "window_primary_rate": _rate_distribution(
            window_rows,
            rate_key="primary_rate",
        ),
    }


def _hypothesis(
    family: str,
) -> tuple[str, dict[str, Any]]:
    if family == "POOR_RESISTANCE_ROOM":
        return (
            "Insufficient resistance room at entry is associated with a "
            "large share of reconstructed NO_OPPORTUNITY_LOSS trades.",
            {
                "test_design": "single_rule_counterfactual",
                "rule_family": "resistance_room_gate",
                "threshold_selection": "frozen_grid_required",
                "parameter_selected": False,
                "causal_evidence_strength": "not_tested",
            },
        )

    labels = {
        "MOMENTUM_EXHAUSTION": "pre-entry momentum exhaustion",
        "ADVERSE_REGIME": "adverse entry regime",
        "HIGH_VOLATILITY_ENTRY": "high entry volatility",
        "WEAK_SUPPORT_CONTEXT": "weak support context",
        "WEAK_MULTI_TIMEFRAME_CONFIRMATION": (
            "weak multi-timeframe confirmation"
        ),
        "LATE_ENTRY": "late entry timing",
    }
    concept = labels.get(
        family,
        family.lower().replace("_", " "),
    )
    return (
        f"{concept.capitalize()} is associated with reconstructed "
        "NO_OPPORTUNITY_LOSS trades.",
        {
            "test_design": "single_rule_counterfactual",
            "rule_family": family.lower(),
            "threshold_selection": (
                "separate_frozen_design_required"
            ),
            "parameter_selected": False,
            "causal_evidence_strength": "not_tested",
        },
    )


def _replication(
    contexts: list[dict[str, Any]],
    family: str,
) -> dict[str, Any]:
    symbols: dict[str, dict[str, int]] = defaultdict(
        lambda: {
            "covered": 0,
            "tagged": 0,
            "primary": 0,
        }
    )
    windows: dict[
        tuple[str, int],
        dict[str, int],
    ] = defaultdict(
        lambda: {
            "covered": 0,
            "tagged": 0,
            "primary": 0,
        }
    )

    for row in contexts:
        payload = row.get("context")
        if not isinstance(payload, dict):
            continue
        flags = payload.get("family_flags")
        if not isinstance(flags, dict):
            continue
        flag = flags.get(family)
        if not isinstance(flag, bool):
            continue

        symbol = str(row.get("symbol") or "unknown")
        window_index = int(row.get("window_index") or 0)
        classification = payload.get("classification")
        if not isinstance(classification, dict):
            classification = {}
        primary = (
            str(
                classification.get(
                    "primary_entry_failure"
                )
                or ""
            )
            == family
        )

        for bucket in (
            symbols[symbol],
            windows[(symbol, window_index)],
        ):
            bucket["covered"] += 1
            bucket["tagged"] += int(flag)
            bucket["primary"] += int(primary)

    symbol_rows: list[dict[str, Any]] = []
    for symbol, stats in sorted(symbols.items()):
        symbol_rows.append(
            {
                "symbol": symbol,
                **stats,
                "tag_rate": _metric(
                    _rate(
                        stats["tagged"],
                        stats["covered"],
                    )
                ),
                "primary_rate": _metric(
                    _rate(
                        stats["primary"],
                        stats["covered"],
                    )
                ),
            }
        )

    window_rows: list[dict[str, Any]] = []
    for (
        symbol,
        window_index,
    ), stats in sorted(windows.items()):
        window_rows.append(
            {
                "symbol": symbol,
                "window_index": window_index,
                **stats,
                "tag_rate": _metric(
                    _rate(
                        stats["tagged"],
                        stats["covered"],
                    )
                ),
                "primary_rate": _metric(
                    _rate(
                        stats["primary"],
                        stats["covered"],
                    )
                ),
            }
        )

    covered_symbols = sum(
        1
        for row in symbol_rows
        if row["covered"] > 0
    )
    tagged_symbols = sum(
        1
        for row in symbol_rows
        if row["tagged"] > 0
    )
    covered_windows = sum(
        1
        for row in window_rows
        if row["covered"] > 0
    )
    tagged_windows = sum(
        1
        for row in window_rows
        if row["tagged"] > 0
    )

    return {
        "symbols": symbol_rows,
        "windows": window_rows,
        "stability": _stability_diagnostics(
            symbol_rows=symbol_rows,
            window_rows=window_rows,
        ),
        "covered_symbols": covered_symbols,
        "tagged_symbols": tagged_symbols,
        "symbol_replication_rate": _metric(
            _rate(
                tagged_symbols,
                covered_symbols,
            )
        ),
        "cross_symbol_replicated": (
            covered_symbols >= 2
            and tagged_symbols == covered_symbols
        ),
        "covered_windows": covered_windows,
        "tagged_windows": tagged_windows,
        "window_replication_rate": _metric(
            _rate(
                tagged_windows,
                covered_windows,
            )
        ),
    }


def _ranking_key(
    row: dict[str, Any],
) -> tuple[Any, ...]:
    return (
        _d(row["tag_rate"]),
        _d(row["primary_rate"]),
        int(bool(row["cross_symbol_replicated"])),
        _d(row["symbol_replication_rate"]),
        _d(row["window_replication_rate"]),
        _d(row["coverage_rate"]),
        int(row["tagged_trades"]),
    )


def build_entry_failure_hypothesis_ranking(
    *,
    backfill: dict[str, Any],
) -> dict[str, Any]:
    backfill_run_id = str(backfill.get("id") or "")
    candidate_id = str(backfill.get("candidate_id") or "")
    source_input_fingerprint = str(
        backfill.get("input_fingerprint") or ""
    )
    if (
        not backfill_run_id
        or not candidate_id
        or not source_input_fingerprint
    ):
        raise EntryFailureHypothesisRankingError(
            "Backfill run id, candidate id and input fingerprint "
            "are required"
        )

    coverage = backfill.get(
        "failure_family_coverage"
    ) or []
    contexts = backfill.get("trade_contexts") or []
    if not coverage:
        raise EntryFailureHypothesisRankingError(
            "Backfill has no failure-family coverage"
        )
    if not contexts:
        raise EntryFailureHypothesisRankingError(
            "Backfill has no reconstructed trade contexts"
        )

    rows: list[dict[str, Any]] = []
    for raw in coverage:
        family = str(raw.get("failure_family") or "")
        covered = int(raw.get("covered_trades") or 0)
        tagged = int(raw.get("tagged_trades") or 0)
        eligible_trades = int(
            raw.get("eligible_trades") or 0
        )
        coverage_rate = _d(
            raw.get("coverage_rate")
        )
        replication = _replication(
            contexts,
            family,
        )
        primary_count = sum(
            int(item["primary"])
            for item in replication["symbols"]
        )
        hypothesis, proposed_test = _hypothesis(
            family
        )
        hypothesis_eligible = bool(
            raw.get("coverage_gate_passed")
            and raw.get("hypothesis_eligible")
            and tagged > 0
        )
        rows.append(
            {
                "failure_family": family,
                "hypothesis_eligible": (
                    hypothesis_eligible
                ),
                "coverage_gate_passed": bool(
                    raw.get("coverage_gate_passed")
                ),
                "eligible_trades": eligible_trades,
                "covered_trades": covered,
                "tagged_trades": tagged,
                "primary_trades": primary_count,
                "coverage_rate": _metric(
                    coverage_rate
                ),
                "tag_rate": _metric(
                    _rate(tagged, covered)
                ),
                "primary_rate": _metric(
                    _rate(
                        primary_count,
                        covered,
                    )
                ),
                "symbol_replication_rate": (
                    replication[
                        "symbol_replication_rate"
                    ]
                ),
                "window_replication_rate": (
                    replication[
                        "window_replication_rate"
                    ]
                ),
                "cross_symbol_replicated": (
                    replication[
                        "cross_symbol_replicated"
                    ]
                ),
                "replication": replication,
                "hypothesis": hypothesis,
                "proposed_test": proposed_test,
                "rank": None,
            }
        )

    eligible_rows = [
        row
        for row in rows
        if row["hypothesis_eligible"]
    ]
    eligible_rows.sort(
        key=lambda row: (
            _ranking_key(row),
            row["failure_family"],
        ),
        reverse=True,
    )
    for rank, row in enumerate(
        eligible_rows,
        start=1,
    ):
        row["rank"] = rank

    by_family = {
        row["failure_family"]: row
        for row in rows
    }
    ordered = sorted(
        rows,
        key=lambda row: (
            row["rank"] is None,
            row["rank"] or 10**9,
            row["failure_family"],
        ),
    )
    selected = (
        eligible_rows[0]
        if eligible_rows
        else None
    )

    result_fingerprint = _fingerprint(
        {
            "ranking_version": RANKING_VERSION,
            "policy_version": POLICY_VERSION,
            "source_input_fingerprint": (
                source_input_fingerprint
            ),
            "rankings": ordered,
        }
    )

    authority = {
        "execution_authority": False,
        "paper_mutation_allowed": False,
        "candidate_creation_allowed": False,
        "automatic_counterfactual_start_allowed": False,
        "production_threshold_selection_allowed": False,
        "promotion_allowed": False,
        "live_execution_allowed": False,
    }
    summary = {
        "ranking_version": RANKING_VERSION,
        "policy_version": POLICY_VERSION,
        "candidate_id": candidate_id,
        "backfill_run_id": backfill_run_id,
        "source_input_fingerprint": (
            source_input_fingerprint
        ),
        "failure_family_count": len(rows),
        "hypothesis_eligible_count": len(
            eligible_rows
        ),
        "selected_failure_family": (
            selected["failure_family"]
            if selected
            else None
        ),
        "selected_rank": (
            selected["rank"]
            if selected
            else None
        ),
        "rank_basis": [
            "coverage_gate_required",
            "hypothesis_eligible_required",
            "tag_rate_desc",
            "primary_rate_desc",
            "cross_symbol_replicated_desc",
            "symbol_replication_rate_desc",
            "window_replication_rate_desc",
            "coverage_rate_desc",
            "tagged_trades_desc",
        ],
        "authority": authority,
        "next_stage": (
            "single_rule_counterfactual_design"
            if selected
            else "insufficient_family_evidence"
        ),
        "warnings": [
            (
                "Ranking is diagnostic prevalence within reconstructed "
                "NO_OPPORTUNITY_LOSS trades, not causal evidence."
            ),
            (
                "Cross-symbol/window replication means the failure family "
                "appears across those slices; it does not prove that "
                "blocking the entry improves strategy performance."
            ),
            (
                "Stability metrics are descriptive only. They do not add "
                "pass/fail thresholds, causal evidence or research "
                "authority."
            ),
            (
                "The next counterfactual must include winners and other "
                "eligible trades so false-positive blocking is measured."
            ),
            (
                "No threshold, candidate, PAPER rule, strategy version, "
                "promotion or LIVE behavior is selected automatically."
            ),
        ],
    }

    return {
        "run": {
            "candidate_id": candidate_id,
            "backfill_run_id": backfill_run_id,
            "source_input_fingerprint": (
                source_input_fingerprint
            ),
            "ranking_version": RANKING_VERSION,
            "policy_version": POLICY_VERSION,
            "result_fingerprint": (
                result_fingerprint
            ),
            "selected_failure_family": (
                selected["failure_family"]
                if selected
                else None
            ),
        },
        "summary": summary,
        "rankings": ordered,
        "selected_hypothesis": (
            {
                "failure_family": (
                    selected["failure_family"]
                ),
                "rank": selected["rank"],
                "hypothesis": (
                    selected["hypothesis"]
                ),
                "proposed_test": (
                    selected["proposed_test"]
                ),
            }
            if selected
            else None
        ),
        "authority": authority,
        "family_index": by_family,
    }
