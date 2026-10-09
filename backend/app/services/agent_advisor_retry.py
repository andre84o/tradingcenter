"""Bounded, evidence-backed retry identities for inconclusive Advisor validation.

Only an inconclusive historical validation may be retried. The learning
worker must first confirm >=90 days of *new* complete Kraken 4h candles for
every configured symbol. Historical runs and their original identities are
never modified. A retry carries a frozen extended evaluation end date so
the isolated runner actually evaluates the new data rather than repeating
the same fixed settings window.
"""
from __future__ import annotations

from copy import deepcopy
from datetime import date, datetime, timedelta, timezone
from typing import Any
from uuid import UUID

from app.services.knowledge_bank import canonical_fingerprint, to_json_compatible

RETRY_VERSION = "advisor-inconclusive-retry-v1"
MIN_NEW_DAYS = 90
MAX_EXTENSION_DAYS = 180
MAX_RETRIES = 2
CANDLE_INTERVAL_MINUTES = 240
CANDLES_PER_DAY = 6
MIN_CANDLE_COVERAGE = 0.95


def _day(value: Any) -> date:
    if isinstance(value, datetime):
        return value.astimezone(timezone.utc).date()
    if isinstance(value, date):
        return value
    return date.fromisoformat(str(value)[:10])


def original_hypothesis_identity(
    *, lineage: str, parent_fingerprint: str, mutation_kind: str,
    parameter: str, direction: str,
) -> str:
    # Import on demand to avoid a dependency cycle with candidate assembly.
    from app.services.autonomous_strategy_evolution import hypothesis_identity
    return hypothesis_identity(
        lineage=lineage, parent_genome_fingerprint=parent_fingerprint,
        mutation_kind=mutation_kind, parameter=parameter, direction=direction,
    )


def retry_identity(
    *, base_identity: str, previous_run_id: str,
    previous_end: str, new_end: str, attempt: int,
) -> str:
    return canonical_fingerprint({
        "version": RETRY_VERSION,
        "base_identity": base_identity,
        "previous_run_id": previous_run_id,
        "previous_end": previous_end,
        "new_end": new_end,
        "attempt": attempt,
    })


def build_retry_candidate(
    *, candidate: dict[str, Any], previous_run_id: str,
    previous_end: date, new_end: date, attempt: int,
) -> dict[str, Any]:
    if not 1 <= attempt <= MAX_RETRIES:
        raise ValueError("advisor_retry_limit")
    if not MIN_NEW_DAYS <= (new_end - previous_end).days <= MAX_EXTENSION_DAYS:
        raise ValueError("advisor_retry_requires_new_historical_window")
    UUID(str(previous_run_id))
    result = deepcopy(candidate)
    block = result["hypothesis"]["autonomous_evolution"]
    base_identity = str(block["hypothesis_identity_fingerprint"])
    identity = retry_identity(
        base_identity=base_identity, previous_run_id=str(previous_run_id),
        previous_end=previous_end.isoformat(), new_end=new_end.isoformat(),
        attempt=attempt,
    )
    retry = {
        "version": RETRY_VERSION,
        "base_identity": base_identity,
        "previous_run_id": str(previous_run_id),
        "previous_end": previous_end.isoformat(),
        "new_end": new_end.isoformat(),
        "attempt": attempt,
    }
    block["retry"] = retry
    block["hypothesis_identity_fingerprint"] = identity
    result["hypothesis_identity_fingerprint"] = identity
    result["evidence"]["autonomous_evolution"] = deepcopy(block)
    result["trigger_fingerprint"] = canonical_fingerprint({
        "version": RETRY_VERSION, "hypothesis_identity_fingerprint": identity,
    })
    result["synthesis_fingerprint"] = canonical_fingerprint(result["hypothesis"])
    result["title"] += f" (evidence retry {attempt})"
    return result


def settings_for_retry_plan(
    *, block: dict[str, Any], settings: Any,
    lineage: str, parent_fingerprint: str,
) -> Any:
    """Verify the immutable retry envelope before changing plan dates.

    The envelope cannot introduce a different parent or strategy parameter.
    It is always a research-only override of the historical end date.
    """
    retry = block.get("retry")
    if retry is None:
        return settings
    if not isinstance(retry, dict) or retry.get("version") != RETRY_VERSION:
        raise ValueError("unsupported_advisor_retry_version")
    attempt = retry.get("attempt")
    if type(attempt) is not int or not 1 <= attempt <= MAX_RETRIES:
        raise ValueError("invalid_advisor_retry_attempt")
    base = original_hypothesis_identity(
        lineage=lineage, parent_fingerprint=parent_fingerprint,
        mutation_kind=str(block.get("mutation_kind") or ""),
        parameter=str(block.get("parameter") or ""),
        direction=str(block.get("direction") or ""),
    )
    if str(retry.get("base_identity") or "") != base:
        raise ValueError("advisor_retry_base_identity_mismatch")
    UUID(str(retry.get("previous_run_id") or ""))
    previous_end = _day(retry.get("previous_end"))
    new_end = _day(retry.get("new_end"))
    if not MIN_NEW_DAYS <= (new_end - previous_end).days <= MAX_EXTENSION_DAYS:
        raise ValueError("advisor_retry_window_not_extended")
    if previous_end < _day(settings.research_validation_end_date):
        raise ValueError("advisor_retry_previous_window_older_than_config")
    # Never plan future candles. All independently verified historical
    # coverage happens before enqueueing, in the Advisor repository.
    if new_end > datetime.now(timezone.utc).date():
        raise ValueError("advisor_retry_future_window")
    identity = retry_identity(
        base_identity=base, previous_run_id=str(retry["previous_run_id"]),
        previous_end=previous_end.isoformat(), new_end=new_end.isoformat(),
        attempt=attempt,
    )
    if str(block.get("hypothesis_identity_fingerprint") or "") != identity:
        raise ValueError("advisor_retry_identity_mismatch")
    return settings.model_copy(update={"research_validation_end_date": new_end.isoformat()})


def next_retry_window(
    *, prior_plan: dict[str, Any], coverage: dict[str, Any],
    symbols: list[str],
) -> tuple[date, date] | None:
    """Accept a complete 4h extension, not just a newer PAPER fingerprint."""
    try:
        previous_end = _day(prior_plan["periods"]["holdout"]["evaluation_end"])
    except (KeyError, TypeError, ValueError):
        return None
    if set(prior_plan.get("symbols") or []) != set(symbols):
        return None  # Changed validation scope needs separate approval.
    latest = coverage.get("latest") or {}
    try:
        # 4h open_time + four hours is the last completed candle's end.
        available_end = min(
            _day(latest[symbol] + timedelta(hours=4))
            for symbol in symbols
        )
    except (KeyError, TypeError, ValueError, OverflowError):
        return None
    end = min(available_end, previous_end + timedelta(days=MAX_EXTENSION_DAYS))
    days = (end - previous_end).days
    if days < MIN_NEW_DAYS:
        return None
    counts = coverage.get("counts") or {}
    expected = CANDLES_PER_DAY * days
    if any(int(counts.get(symbol) or 0) < expected * MIN_CANDLE_COVERAGE for symbol in symbols):
        return None
    if end > datetime.now(timezone.utc).date():
        return None
    return previous_end, end


__all__ = [
    "MAX_RETRIES", "MIN_NEW_DAYS", "RETRY_VERSION",
    "build_retry_candidate", "next_retry_window",
    "retry_identity", "settings_for_retry_plan",
]
