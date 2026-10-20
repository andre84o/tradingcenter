"""Operator verdicts on tested strategy families for the Knowledge Bank.

A verdict turns a set of completed, rejected research candidates into one
``TESTED_NOT_SUPPORTED`` knowledge item. It is built only from the stored
validation summaries of those candidates and fails closed when a candidate
is missing, still running or not rejected. Research-only: it grants no
PAPER, Risk Guard, promotion or LIVE authority.
"""

from __future__ import annotations

from datetime import datetime
from decimal import Decimal, InvalidOperation
from typing import Any

from app.services.knowledge_bank import (
    TESTED_NOT_SUPPORTED,
    canonical_fingerprint,
)

PROJECTOR_NAME = "operator-verdict"
PROJECTOR_VERSION = "v1"
SOURCE_KIND = "operator_verdict"
KNOWLEDGE_TYPE = "STRATEGY_FAMILY_VERDICT"

VERDICTS: dict[str, dict[str, Any]] = {
    "MEAN_REVERSION_NO_EDGE": {
        "strategy_family": "mean_reversion",
        "statement": (
            "mean_reversion (balanced-day) shows no edge after 10 bps fee "
            "+ 5 bps slippage per side on BTC/USD: 15m v1-v5 and 1h v6 "
            "were all rejected by walk-forward validation."
        ),
        "recorded_on": "2026-10-20",
        "documentation": "docs/architecture.md#mean_reversion_no_edge",
        "candidates": [
            {"version": "v1", "timeframe": "15m",
             "id": "28df8de0-19d7-5b75-a3ca-1817c7d1c207"},
            {"version": "v2", "timeframe": "15m",
             "id": "bc5a1f10-97f9-575e-a82d-d0c3e0a15644"},
            {"version": "v3", "timeframe": "15m",
             "id": "744aa050-335b-5a8f-b60a-9fffad1b9ffc"},
            {"version": "v4", "timeframe": "15m",
             "id": "1a865b81-2238-57b6-8fe9-8def79d5ae95"},
            {"version": "v5", "timeframe": "15m",
             "id": "79dd0add-a094-5954-b697-acb2305e1075"},
            {"version": "v6", "timeframe": "60m",
             "id": "e23aa3ba-d6a9-557d-9e57-2dac10ba8fdf"},
        ],
    },
}


class VerdictEvidenceError(ValueError):
    """Required candidate evidence is missing or contradicts the verdict."""


def _decimal(value: Any) -> Decimal | None:
    if value is None:
        return None
    try:
        return Decimal(str(value))
    except (InvalidOperation, ValueError):
        return None


def _timestamp(value: str) -> datetime:
    return datetime.fromisoformat(str(value).replace("Z", "+00:00"))


def _candidate_evidence(
    spec: dict[str, Any],
    candidate: dict[str, Any] | None,
) -> dict[str, Any]:
    if candidate is None:
        raise VerdictEvidenceError(f"candidate {spec['id']} is missing")
    status = str(candidate.get("status") or "")
    if status != "rejected":
        raise VerdictEvidenceError(
            f"candidate {spec['id']} ({spec['version']}) has status "
            f"{status!r}, expected 'rejected'"
        )
    summary = candidate.get("validation_summary") or {}
    per_symbol = summary.get("per_symbol")
    if not isinstance(per_symbol, dict) or not per_symbol:
        raise VerdictEvidenceError(
            f"candidate {spec['id']} ({spec['version']}) has no completed "
            "walk-forward result"
        )
    symbols: dict[str, Any] = {}
    starts: list[str] = []
    ends: list[str] = []
    for symbol, value in sorted(per_symbol.items()):
        walk_forward = (value or {}).get("walk_forward") or {}
        strategy = walk_forward.get("strategy") or {}
        for window in walk_forward.get("windows") or []:
            bounds = (window or {}).get("window") or {}
            if bounds.get("test_start"):
                starts.append(str(bounds["test_start"]))
            if bounds.get("test_end"):
                ends.append(str(bounds["test_end"]))
        symbols[symbol] = {
            "window_count": int(walk_forward.get("window_count") or 0),
            "trade_count": int(strategy.get("trade_count") or 0),
            "mean_return_pct": strategy.get("mean_return_pct"),
            "worst_max_drawdown_pct": strategy.get("worst_max_drawdown_pct"),
        }
    eligibility = summary.get("challenger_eligibility") or {}
    return {
        "version": spec["version"],
        "timeframe": spec["timeframe"],
        "candidate_id": spec["id"],
        "status": status,
        "rejection_reason": summary.get("rejection_reason"),
        "eligibility_reason": eligibility.get("reason"),
        "checkpoint_fingerprint": (
            (summary.get("checkpointing") or {}).get("fingerprint")
        ),
        "symbols": symbols,
        "period_start": min(starts) if starts else None,
        "period_end": max(ends) if ends else None,
    }


def build_verdict_item(
    *,
    verdict_code: str,
    candidates: dict[str, dict[str, Any] | None],
) -> dict[str, Any]:
    """One TESTED_NOT_SUPPORTED item from the verdict's candidates.

    ``candidates`` maps candidate id to the stored strategy_candidates row.
    """
    verdict = VERDICTS[verdict_code]
    evidence = [
        _candidate_evidence(spec, candidates.get(spec["id"]))
        for spec in verdict["candidates"]
    ]
    source_fingerprint = canonical_fingerprint(
        {
            "verdict_code": verdict_code,
            "candidates": [
                {
                    "candidate_id": row["candidate_id"],
                    "status": row["status"],
                    "checkpoint_fingerprint": row["checkpoint_fingerprint"],
                }
                for row in evidence
            ],
        }
    )
    return _verdict_item(
        verdict_code=verdict_code,
        verdict=verdict,
        evidence=evidence,
        source_fingerprint=source_fingerprint,
    )


def _verdict_item(
    *,
    verdict_code: str,
    verdict: dict[str, Any],
    evidence: list[dict[str, Any]],
    source_fingerprint: str,
) -> dict[str, Any]:
    symbols = sorted(
        {symbol for row in evidence for symbol in row["symbols"]}
    )
    timeframes = sorted(
        {row["timeframe"] for row in evidence},
        key=lambda value: int(value.rstrip("m")),
    )
    trade_count = sum(
        item["trade_count"]
        for row in evidence
        for item in row["symbols"].values()
    )
    window_count = sum(
        item["window_count"]
        for row in evidence
        for item in row["symbols"].values()
    )
    means = [
        value
        for row in evidence
        for item in row["symbols"].values()
        if (value := _decimal(item["mean_return_pct"])) is not None
    ]
    family = verdict["strategy_family"]
    subject = {
        "kind": "strategy_family",
        "strategy_family": family,
        "verdict_code": verdict_code,
    }
    claim = {
        "predicate": "strategy_family_has_edge_after_costs",
        "supported": False,
        "statement": verdict["statement"],
        "tested_versions": [row["version"] for row in evidence],
    }
    scope = {
        "symbols": symbols,
        "timeframes": timeframes,
        "regimes": [],
        "costs": verdict.get("costs")
        or {"fee_bps_per_side": 10, "slippage_bps_per_side": 5},
    }
    source_id = f"{family}:{verdict_code}"
    starts = [
        _timestamp(row["period_start"]) for row in evidence
        if row["period_start"]
    ]
    ends = [
        _timestamp(row["period_end"]) for row in evidence if row["period_end"]
    ]
    return {
        "knowledge_type": KNOWLEDGE_TYPE,
        "subject_key": f"strategy_family:{family}",
        "subject": subject,
        "claim": claim,
        "scope": scope,
        "symbol_scope": symbols,
        "timeframe_scope": timeframes,
        "regime_scope": [],
        "lineage": None,
        "strategy_version": None,
        "strategy_version_id": None,
        "evidence_state": TESTED_NOT_SUPPORTED,
        "evidence_type": "historical_validation",
        "effect_direction": "negative",
        "evidence_quality": "medium",
        "sample_size": trade_count,
        "metrics": {
            "candidate_count": len(evidence),
            "trade_count": trade_count,
            "window_count": window_count,
            "best_symbol_mean_return_pct": (
                str(max(means)) if means else None
            ),
            "worst_symbol_mean_return_pct": (
                str(min(means)) if means else None
            ),
            "versions": evidence,
        },
        "evidence_period_start": min(starts) if starts else None,
        "evidence_period_end": max(ends) if ends else None,
        "source_kind": SOURCE_KIND,
        "source_id": source_id,
        "source_fingerprint": source_fingerprint,
        "claim_fingerprint": canonical_fingerprint(
            {"subject": subject, "claim": claim, "scope": scope}
        ),
        "projector_name": PROJECTOR_NAME,
        "projector_version": PROJECTOR_VERSION,
        "provenance": {
            "verdict_code": verdict_code,
            "recorded_on": verdict["recorded_on"],
            "documentation": verdict["documentation"],
            "candidate_ids": [row["candidate_id"] for row in evidence],
            **dict(verdict.get("provenance") or {}),
            "decided_by": "operator",
            "paper_mutation_allowed": False,
            "risk_guard_mutation_allowed": False,
            "promotion_allowed": False,
            "live_execution_allowed": False,
        },
    }


def build_experiment_verdict_item(
    *,
    verdict_code: str,
    verdict: dict[str, Any],
    candidate_id: str,
    version: str,
    timeframe: str,
    experiments: list[dict[str, Any] | None],
) -> dict[str, Any]:
    """One TESTED_NOT_SUPPORTED item from one candidate's persisted runs.

    Used for a verdict the research orchestrator proposed and an operator
    approved. The evidence is the stored ``research_experiments`` rows (one
    per symbol, immutable per test period), not the candidate's latest
    validation summary, which a later run on another period replaces. Fails
    closed unless every experiment exists, is completed, belongs to the
    candidate and carries the step 5b evidence level ``REJECTED``.
    ``verdict`` has the shape of a ``VERDICTS`` entry without
    ``candidates``.
    """
    if not experiments:
        raise VerdictEvidenceError("no research experiments given")
    symbols: dict[str, Any] = {}
    starts: list[str] = []
    ends: list[str] = []
    fingerprints: list[dict[str, Any]] = []
    for experiment in experiments:
        if experiment is None:
            raise VerdictEvidenceError("a research experiment is missing")
        experiment_id = str(experiment.get("id"))
        if str(experiment.get("candidate_id")) != str(candidate_id):
            raise VerdictEvidenceError(
                f"experiment {experiment_id} does not belong to candidate "
                f"{candidate_id}"
            )
        if str(experiment.get("status") or "") != "completed":
            raise VerdictEvidenceError(
                f"experiment {experiment_id} is not completed"
            )
        summary = experiment.get("summary") or {}
        if summary.get("evidence_level") != "REJECTED":
            raise VerdictEvidenceError(
                f"experiment {experiment_id} has evidence level "
                f"{summary.get('evidence_level')!r}, expected 'REJECTED'"
            )
        symbol = str(experiment.get("symbol"))
        if symbol in symbols:
            raise VerdictEvidenceError(
                f"two experiments for {symbol} in one verdict"
            )
        strategy = summary.get("strategy") or {}
        symbols[symbol] = {
            "window_count": int(summary.get("window_count") or 0),
            "trade_count": int(strategy.get("trade_count") or 0),
            "mean_return_pct": strategy.get("mean_return_pct"),
            "worst_max_drawdown_pct": strategy.get("worst_max_drawdown_pct"),
        }
        for key, values in (
            ("evaluation_start", starts),
            ("evaluation_end", ends),
        ):
            value = experiment.get(key)
            if value is not None:
                values.append(
                    value.isoformat()
                    if isinstance(value, datetime)
                    else str(value)
                )
        config = experiment.get("config_snapshot") or {}
        fingerprints.append(
            {
                "experiment_id": experiment_id,
                "experiment_fingerprint": config.get(
                    "experiment_fingerprint"
                ),
                "validation_fingerprint": config.get(
                    "validation_fingerprint"
                ),
            }
        )
    fingerprints.sort(key=lambda row: row["experiment_id"])
    evidence = [
        {
            "version": version,
            "timeframe": timeframe,
            "candidate_id": str(candidate_id),
            "status": "rejected",
            "evidence_level": "REJECTED",
            "experiment_ids": [row["experiment_id"] for row in fingerprints],
            "symbols": dict(sorted(symbols.items())),
            "period_start": min(starts) if starts else None,
            "period_end": max(ends) if ends else None,
        }
    ]
    source_fingerprint = canonical_fingerprint(
        {
            "verdict_code": verdict_code,
            "candidate_id": str(candidate_id),
            "experiments": fingerprints,
        }
    )
    return _verdict_item(
        verdict_code=verdict_code,
        verdict=verdict,
        evidence=evidence,
        source_fingerprint=source_fingerprint,
    )


def projection_run_key(item: dict[str, Any]) -> str:
    return canonical_fingerprint(
        {
            "projector_name": PROJECTOR_NAME,
            "projector_version": PROJECTOR_VERSION,
            "source_kind": SOURCE_KIND,
            "source_id": item["source_id"],
            "source_fingerprint": item["source_fingerprint"],
        }
    )
