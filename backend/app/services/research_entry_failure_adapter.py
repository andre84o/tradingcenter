from __future__ import annotations

from collections import Counter
from decimal import Decimal, InvalidOperation
from typing import Any

from app.services.entry_failure_analyzer import (
    ANALYZER_VERSION,
    FAILURE_FAMILIES,
    classify_entry_failure_families,
)


ADAPTER_VERSION = "research-entry-failure-adapter-v1"

ZERO = Decimal("0")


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
    return format(
        value.quantize(Decimal("0.00000001")),
        "f",
    )


def _rate(numerator: int, denominator: int) -> str:
    if denominator <= 0:
        return "0.00000000"
    return _metric(
        Decimal(numerator) / Decimal(denominator)
    ) or "0.00000000"


def _normalize_regime(value: Any) -> str:
    raw = str(value or "unknown").strip().lower()
    return {
        "trending_up": "trend_up",
        "trending_down": "trend_down",
        "ranging": "range",
        "mixed": "transition",
    }.get(raw, raw)


def _legacy_family_flags(
    trade: dict[str, Any],
) -> tuple[dict[str, bool | None], list[dict[str, str]]]:
    regime = (
        trade.get("entry_regime")
        if isinstance(trade.get("entry_regime"), dict)
        else {}
    )
    primary = _normalize_regime(
        regime.get("primary_regime")
        or regime.get("regime")
    )
    volatility = str(
        regime.get("volatility_state") or "unknown"
    ).strip().lower()

    flags: dict[str, bool | None] = {
        family: None
        for family in FAILURE_FAMILIES
    }
    missing = [
        {
            "feature": "entry_structure_context",
            "reason": "not_persisted_in_legacy_research_trade_audit",
        },
        {
            "feature": "pre_entry_runup_and_1m_momentum",
            "reason": "not_persisted_in_legacy_research_trade_audit",
        },
        {
            "feature": "weighted_timeframe_confirmation",
            "reason": "not_compatible_or_not_persisted",
        },
        {
            "feature": "signal_change_history",
            "reason": "not_persisted_in_legacy_research_trade_audit",
        },
    ]

    if primary != "unknown":
        flags["ADVERSE_REGIME"] = (
            primary == "trend_down"
        )
    else:
        missing.append(
            {
                "feature": "entry_primary_regime",
                "reason": "not_recorded_at_entry",
            }
        )

    if volatility != "unknown":
        flags["HIGH_VOLATILITY_ENTRY"] = (
            volatility == "expanded"
        )
    else:
        missing.append(
            {
                "feature": "entry_volatility_state",
                "reason": "not_recorded_at_entry",
            }
        )

    return flags, missing


def _stored_context(
    trade: dict[str, Any],
) -> tuple[
    dict[str, bool | None],
    list[dict[str, str]],
    str,
]:
    context = trade.get("entry_failure_context")
    if not isinstance(context, dict):
        flags, missing = _legacy_family_flags(trade)
        return flags, missing, "legacy_compact_trade_audit"

    raw_flags = context.get("family_flags")
    if not isinstance(raw_flags, dict):
        classification = context.get("classification")
        raw_flags = (
            classification.get("family_flags")
            if isinstance(classification, dict)
            else None
        )
    if not isinstance(raw_flags, dict):
        flags, missing = _legacy_family_flags(trade)
        return flags, missing, "legacy_compact_trade_audit"

    flags: dict[str, bool | None] = {}
    for family in FAILURE_FAMILIES:
        value = raw_flags.get(family)
        flags[family] = (
            value
            if isinstance(value, bool) or value is None
            else None
        )

    raw_missing = context.get("missing_features")
    missing = [
        dict(item)
        for item in raw_missing
        if isinstance(item, dict)
    ] if isinstance(raw_missing, list) else []

    return flags, missing, "entry_failure_context"


def _source_failure(
    trade: dict[str, Any],
) -> dict[str, Any]:
    if trade.get("outcome") != "loser":
        return {
            "classification": "WINNER",
            "entry_failure_eligible": False,
            "mfe_hurdle_pct": None,
            "hurdle_source": None,
        }

    if str(trade.get("exit_reason") or "") == "stop_loss_exit":
        return {
            "classification": "STOP_LOSS_FAILURE",
            "entry_failure_eligible": False,
            "mfe_hurdle_pct": None,
            "hurdle_source": None,
        }

    mfe = _d(trade.get("mfe_pct"))
    context = trade.get("entry_failure_context")
    stored_break_even = (
        _d(context.get("break_even_mfe_pct"))
        if isinstance(context, dict)
        else None
    )
    realized_cost = _d(trade.get("total_cost_pct"))
    hurdle = (
        stored_break_even
        if stored_break_even is not None
        else realized_cost
    )
    source = (
        "stored_break_even_mfe_pct"
        if stored_break_even is not None
        else (
            "realized_roundtrip_cost_proxy"
            if realized_cost is not None
            else None
        )
    )

    if mfe is None or hurdle is None:
        return {
            "classification": "ENTRY_EVIDENCE_UNAVAILABLE",
            "entry_failure_eligible": False,
            "mfe_hurdle_pct": _metric(hurdle),
            "hurdle_source": source,
        }

    if mfe > hurdle:
        return {
            "classification": "PROFIT_GIVEBACK_LOSS",
            "entry_failure_eligible": False,
            "mfe_hurdle_pct": _metric(hurdle),
            "hurdle_source": source,
        }

    return {
        "classification": "NO_OPPORTUNITY_LOSS",
        "entry_failure_eligible": True,
        "mfe_hurdle_pct": _metric(hurdle),
        "hurdle_source": source,
    }


def classify_research_source_failure(
    trade: dict[str, Any],
) -> dict[str, Any]:
    """Public fail-closed source-loss classifier for Research backfills."""

    return _source_failure(trade)


def analyze_research_entry_failures(
    trades: list[dict[str, Any]],
) -> dict[str, Any]:
    source_failure_counts: Counter[str] = Counter()
    primary_counts: Counter[str] = Counter()
    tag_counts: Counter[str] = Counter()
    context_source_counts: Counter[str] = Counter()
    missing_feature_counts: Counter[str] = Counter()
    family_rows = {
        family: {
            "family": family,
            "testable_trades": 0,
            "tagged_trades": 0,
        }
        for family in FAILURE_FAMILIES
    }

    eligible = 0
    for trade in trades:
        source = _source_failure(trade)
        source_failure_counts[
            source["classification"]
        ] += 1
        if not source["entry_failure_eligible"]:
            continue

        eligible += 1
        flags, missing, context_source = _stored_context(
            trade
        )
        context_source_counts[context_source] += 1
        for item in missing:
            feature = str(item.get("feature") or "")
            reason = str(item.get("reason") or "")
            key = (
                f"{feature}:{reason}"
                if reason
                else feature
            )
            if key:
                missing_feature_counts[key] += 1

        classification = classify_entry_failure_families(
            family_flags=flags
        )
        primary_counts[
            classification["primary_entry_failure"]
        ] += 1
        for tag in classification["diagnostic_tags"]:
            tag_counts[str(tag)] += 1

        for family in FAILURE_FAMILIES:
            value = flags.get(family)
            if value is None:
                continue
            family_rows[family]["testable_trades"] += 1
            if value:
                family_rows[family]["tagged_trades"] += 1

    families = []
    for family in FAILURE_FAMILIES:
        row = family_rows[family]
        testable = int(row["testable_trades"])
        tagged = int(row["tagged_trades"])
        families.append(
            {
                **row,
                "testable_coverage": _rate(
                    testable,
                    eligible,
                ),
                "tag_rate_within_testable": _rate(
                    tagged,
                    testable,
                ),
            }
        )

    complete_context = int(
        context_source_counts.get(
            "entry_failure_context",
            0,
        )
    )

    return {
        "adapter_version": ADAPTER_VERSION,
        "entry_failure_analyzer_version": ANALYZER_VERSION,
        "trade_count": len(trades),
        "loser_count": sum(
            count
            for key, count in source_failure_counts.items()
            if key != "WINNER"
        ),
        "source_failure_counts": dict(
            sorted(source_failure_counts.items())
        ),
        "entry_failure_eligible_no_opportunity_losses": (
            eligible
        ),
        "entry_failure_context_coverage": _rate(
            complete_context,
            eligible,
        ),
        "context_source_counts": dict(
            sorted(context_source_counts.items())
        ),
        "primary_entry_failure_counts": dict(
            sorted(primary_counts.items())
        ),
        "diagnostic_tag_counts": dict(
            sorted(tag_counts.items())
        ),
        "failure_family_coverage": families,
        "missing_feature_counts": [
            {
                "feature_reason": key,
                "count": value,
            }
            for key, value in missing_feature_counts.most_common()
        ],
        "authority": {
            "execution_authority": False,
            "paper_mutation_allowed": False,
            "candidate_creation_allowed": False,
            "automatic_counterfactual_start_allowed": False,
            "promotion_allowed": False,
        },
        "interpretation": (
            "Only NO_OPPORTUNITY_LOSS-like historical research trades "
            "are passed into the shared Entry Failure Analyzer family "
            "classifier. Legacy checkpoints are deliberately partial: "
            "missing entry structure, pre-entry runup and signal history "
            "remain untestable instead of being treated as false."
        ),
    }
