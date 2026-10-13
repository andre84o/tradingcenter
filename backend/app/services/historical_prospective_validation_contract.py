"""Frozen, source-pinned *non-executable* historical validation contract.

This produces the exact two prospective Research evaluation periods and the
existing faithful walk-forward protocol for each configured market. It never
uses global 2019-2026 validation dates, never creates an executable candidate,
and has NO hand-off to the global-range parameter-genome runner. It is a
design for future admission once full integrity/economic gates exist.
"""
from __future__ import annotations

from datetime import datetime, timedelta, timezone
from typing import Any

from app.services.experiment_validation_protocol import (
    build_historical_validation_protocol,
)
from app.services.knowledge_bank import canonical_fingerprint


CONTRACT_VERSION = "source-pinned-prospective-validation-contract-v1"
ACCEPTED_PREFLIGHT_BLOCKERS = frozenset({
    "waiting_for_new_independent_history",
    "fresh_timestamps_not_continuity_or_candidate_proof",
})


def _utc(value: Any) -> datetime | None:
    try:
        parsed = (
            value if isinstance(value, datetime)
            else datetime.fromisoformat(str(value).replace("Z", "+00:00"))
        )
    except (ValueError, TypeError):
        return None
    if parsed.tzinfo is None:
        return None
    return parsed.astimezone(timezone.utc)


def _denied(reason: str) -> dict[str, Any]:
    return {
        "version": CONTRACT_VERSION,
        "status": "blocked",
        "reason": reason,
        "can_queue": False,
        "jobs_started": 0,
        "automatic_backtest": False,
        "paper_authority": False,
        "live_authority": False,
        "execution_authority": False,
    }


def build_source_pinned_validation_contract(
    *, preflight: dict[str, Any], precommit: dict[str, Any], settings: Any,
) -> dict[str, Any]:
    """Construct deterministic periods only from verified precommit/preflight."""
    if (
        not isinstance(preflight, dict) or not isinstance(precommit, dict)
        or preflight.get("status") != "blocked"
        or preflight.get("reason") not in ACCEPTED_PREFLIGHT_BLOCKERS
        or preflight.get("eligible_for_validation_queue") is not False
        or preflight.get("source_window_reuse_forbidden") is not True
        or preflight.get("new_candle_integrity_proof_required") is not True
        or preflight.get("runner_range_override_required") is not True
        or precommit.get("candidate_authority") is not False
        or str(precommit.get("id") or "") != preflight.get("candidate_precommit_id")
        or str(precommit.get("identity_fingerprint") or "")
        != preflight.get("candidate_precommit_fingerprint")
        or str(precommit.get("parent_genome_fingerprint") or "")
        != preflight.get("candidate_parent_fingerprint")
        or str(precommit.get("child_genome_fingerprint") or "")
        != preflight.get("candidate_child_fingerprint")
        or str(precommit.get("parameter") or "")
        != preflight.get("candidate_parameter")
        or str(precommit.get("direction") or "")
        != preflight.get("candidate_direction")
    ):
        return _denied("unverified_frozen_preflight")

    start = _utc(preflight.get("independent_start"))
    discovery_end = _utc(preflight.get("discovery_end"))
    holdout_end = _utc(preflight.get("holdout_end"))
    cutoff = _utc(preflight.get("source_cutoff"))
    committed = _utc(precommit.get("committed_at"))
    recorded_commit = _utc(preflight.get("candidate_committed_at"))
    if any(value is None for value in (
        start, discovery_end, holdout_end, cutoff, committed, recorded_commit,
    )):
        return _denied("invalid_source_pinned_timestamps")
    if committed != recorded_commit or cutoff < committed:
        return _denied("candidate_precommit_temporal_mismatch")
    if (
        start != datetime.combine(
            cutoff.date() + timedelta(days=1),
            datetime.min.time(), tzinfo=timezone.utc,
        )
        or not (cutoff < start < discovery_end < holdout_end)
    ):
        return _denied("source_cutoff_or_prospective_period_overlap")

    floors = (
        ("research_walk_forward_train_days", "required_train_days"),
        ("research_walk_forward_test_days", "required_test_days"),
        ("research_challenger_min_windows", "required_windows_per_half"),
        ("research_walk_forward_embargo_days", "required_embargo_days"),
    )
    try:
        for setting, field in floors:
            if (
                type(preflight.get(field)) is not int
                or preflight[field] != int(getattr(settings, setting))
            ):
                return _denied("frozen_validation_floors_changed")
        train = preflight["required_train_days"]
        test = preflight["required_test_days"]
        minimum_windows = preflight["required_windows_per_half"]
        embargo = preflight["required_embargo_days"]
        if min(train, test, minimum_windows) < 1 or embargo < 0:
            return _denied("invalid_walk_forward_floors")
        half = timedelta(days=train + (test + embargo) * minimum_windows)
        if discovery_end - start != half or holdout_end - discovery_end != half:
            return _denied("future_window_evidence_floor_not_met")
        symbols = list(dict.fromkeys(settings.market_data_symbol_list))
    except (ValueError, TypeError, AttributeError, KeyError):
        return _denied("unverifiable_validation_settings")
    source_symbol = str(preflight.get("symbol") or "")
    if source_symbol not in symbols or len(symbols) < 2:
        return _denied("cross_symbol_frozen_protocol_required")

    def protocols(left: datetime, right: datetime) -> dict[str, Any]:
        return {
            symbol: build_historical_validation_protocol(
                settings=settings,
                symbol=symbol,
                evaluation_start=left.isoformat(timespec="seconds"),
                evaluation_end=right.isoformat(timespec="seconds"),
            )
            for symbol in symbols
        }

    periods = {
        "discovery": {
            "start": start.isoformat(),
            "end": discovery_end.isoformat(),
            "protocols": protocols(start, discovery_end),
        },
        "holdout": {
            "start": discovery_end.isoformat(),
            "end": holdout_end.isoformat(),
            "protocols": protocols(discovery_end, holdout_end),
        },
    }
    identity = {
        "version": CONTRACT_VERSION,
        "source_experiment_id": preflight.get("source_experiment_id"),
        "source_hypothesis_fingerprint": preflight.get("hypothesis_fingerprint"),
        "preflight_fingerprint": preflight.get("protocol_fingerprint"),
        "precommit_fingerprint": precommit["identity_fingerprint"],
        "committed_at": committed.isoformat(),
        "parent_genome_fingerprint": precommit["parent_genome_fingerprint"],
        "child_genome_fingerprint": precommit["child_genome_fingerprint"],
        "selection_trial_count": 1,
        "symbols": symbols,
        "periods": periods,
    }
    return {
        **_denied("full_continuity_and_faithful_runner_evidence_pending"),
        "status": "prospective_contract_frozen_not_admitted",
        "contract_fingerprint": canonical_fingerprint(identity),
        "identity": identity,
        "full_period_data_quality_proven": False,
        "point_in_time_features_proven": False,
        "cost_aware_cross_symbol_proven": False,
        "existing_global_2019_2026_period_reuse": False,
        "needs_isolated_runner_explicit_range_binding": True,
        "requires_evidence_policy_and_regime_safety": True,
    }
