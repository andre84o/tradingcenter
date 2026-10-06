from __future__ import annotations

from bisect import bisect_right
from datetime import datetime, timedelta, timezone
from decimal import Decimal, InvalidOperation
from hashlib import sha256
import json
from typing import Any

from app.services.feature_history_contract import (
    FEATURE_HISTORY_SCHEMA_VERSION,
    PAPER_FEATURE_HISTORY_RUNTIME_CONTRACT_VERSION,
    history_requirement_manifest_fingerprint,
)

FEATURE_HISTORY_FINGERPRINT_VERSION = "feature-history-fingerprint-v1"

_CANDLE_VALUE_FIELDS = ("open", "high", "low", "close")


def _utc_time(value: Any) -> datetime:
    if isinstance(value, datetime):
        parsed = value
    else:
        parsed = datetime.fromisoformat(
            str(value).replace("Z", "+00:00")
        )
    if parsed.tzinfo is None:
        parsed = parsed.replace(tzinfo=timezone.utc)
    return parsed.astimezone(timezone.utc)


def _decimal_text(value: Any) -> str:
    try:
        number = Decimal(str(value))
    except (InvalidOperation, TypeError, ValueError) as exc:
        raise ValueError("invalid candle numeric value") from exc
    if not number.is_finite():
        raise ValueError("candle numeric value must be finite")
    text = format(number, "f")
    if "." in text:
        text = text.rstrip("0").rstrip(".")
    return "0" if text in {"", "-0"} else text


def _canonical_candle(candle: dict[str, Any]) -> dict[str, Any]:
    if not isinstance(candle, dict):
        raise ValueError("candle must be an object")
    if candle.get("open_time") is None:
        raise ValueError("candle open_time is required")
    canonical: dict[str, Any] = {
        "open_time": _utc_time(
            candle["open_time"]
        ).isoformat(),
    }
    for field in _CANDLE_VALUE_FIELDS:
        if candle.get(field) is None:
            raise ValueError(
                f"candle {field} is required"
            )
        canonical[field] = _decimal_text(
            candle[field]
        )

    provenance = candle.get("_provenance")
    if isinstance(provenance, dict):
        canonical["provenance"] = {
            "candle_fingerprint": str(
                provenance.get("candle_fingerprint") or ""
            ),
            "source_kind": str(
                provenance.get("source_kind") or ""
            ),
            "source_version": str(
                provenance.get("source_version") or ""
            ),
        }
    return canonical


def _fingerprint(value: Any) -> str:
    encoded = json.dumps(
        value,
        sort_keys=True,
        separators=(",", ":"),
        ensure_ascii=True,
    ).encode("utf-8")
    return sha256(encoded).hexdigest()


def _failure(
    reason: str,
    *,
    requirement_fingerprint: str,
) -> dict[str, Any]:
    return {
        "ok": False,
        "reason": reason,
        "feature_history": {},
        "feature_history_fingerprint": None,
        "feature_history_schema_version": (
            FEATURE_HISTORY_SCHEMA_VERSION
        ),
        "history_requirement_fingerprint": (
            requirement_fingerprint
        ),
        "timeframes": {},
    }


def _requirements(
    manifest: dict[str, Any],
) -> dict[int, int] | None:
    if (
        manifest.get("runtime_contract_version")
        != PAPER_FEATURE_HISTORY_RUNTIME_CONTRACT_VERSION
    ):
        return None
    if (
        manifest.get("feature_history_schema_version")
        != FEATURE_HISTORY_SCHEMA_VERSION
    ):
        return None
    rows = manifest.get("requirements")
    if not isinstance(rows, list):
        return None

    result: dict[int, int] = {}
    for row in rows:
        if not isinstance(row, dict):
            return None
        try:
            interval = int(row["timeframe_minutes"])
            required_bars = int(row["required_bars"])
        except (KeyError, TypeError, ValueError):
            return None
        if (
            interval <= 0
            or required_bars <= 0
            or interval in result
        ):
            return None
        result[interval] = required_bars
    return result


def feature_history_fingerprint(
    *,
    requirement_fingerprint: str,
    cutoff_open_times: dict[int, Any],
    feature_history: dict[int, list[dict[str, Any]]],
    history_identity: dict[str, Any] | None = None,
) -> str:
    canonical_timeframes: list[dict[str, Any]] = []
    for interval in sorted(feature_history):
        rows = feature_history[interval]
        cutoff = cutoff_open_times.get(interval)
        if cutoff is None:
            cutoff = cutoff_open_times.get(str(interval))
        if cutoff is None:
            raise ValueError(
                "feature history cutoff is required"
            )
        canonical_timeframes.append(
            {
                "timeframe_minutes": int(interval),
                "cutoff_open_time": (
                    _utc_time(cutoff).isoformat()
                ),
                "candles": [
                    _canonical_candle(candle)
                    for candle in rows
                ],
            }
        )

    return _fingerprint(
        {
            "fingerprint_version": (
                FEATURE_HISTORY_FINGERPRINT_VERSION
            ),
            "feature_history_schema_version": (
                FEATURE_HISTORY_SCHEMA_VERSION
            ),
            "history_requirement_fingerprint": (
                requirement_fingerprint
            ),
            "history_identity": (
                {
                    str(key): str(value)
                    for key, value in sorted(
                        (history_identity or {}).items()
                    )
                }
                if history_identity
                else None
            ),
            "timeframes": canonical_timeframes,
        }
    )


def build_feature_history(
    *,
    requirement_manifest: dict[str, Any],
    requirement_fingerprint: str,
    candle_sets: dict[int, list[dict[str, Any]]],
    cutoff_open_times: dict[int, Any],
    candle_open_times: dict[int, list[datetime]] | None = None,
    history_identity: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """
    Build the exact closed-candle history required by one Strategy Version.

    Cutoffs must be the per-timeframe Quant snapshot
    source_candle_open_time values. The function never consults wall-clock
    time and never sorts or repairs input history; malformed windows fail
    closed.
    """

    if not isinstance(requirement_manifest, dict):
        return _failure(
            "invalid_history_requirement",
            requirement_fingerprint=requirement_fingerprint,
        )

    if (
        requirement_manifest.get(
            "feature_history_schema_version"
        )
        != FEATURE_HISTORY_SCHEMA_VERSION
    ):
        return _failure(
            "feature_history_schema_mismatch",
            requirement_fingerprint=requirement_fingerprint,
        )

    expected_requirement_fingerprint = (
        history_requirement_manifest_fingerprint(
            requirement_manifest
        )
    )
    if (
        requirement_fingerprint
        != expected_requirement_fingerprint
    ):
        return _failure(
            "history_requirement_fingerprint_mismatch",
            requirement_fingerprint=requirement_fingerprint,
        )

    requirements = _requirements(
        requirement_manifest
    )
    if requirements is None:
        return _failure(
            "invalid_history_requirement",
            requirement_fingerprint=requirement_fingerprint,
        )

    history: dict[int, list[dict[str, Any]]] = {}
    normalized_cutoffs: dict[int, datetime] = {}
    timeframe_audit: dict[str, Any] = {}

    for interval, required_bars in sorted(
        requirements.items()
    ):
        raw_cutoff = cutoff_open_times.get(interval)
        if raw_cutoff is None:
            raw_cutoff = cutoff_open_times.get(
                str(interval)
            )
        if raw_cutoff is None:
            return _failure(
                "missing_quant_source_candle_open_time",
                requirement_fingerprint=(
                    requirement_fingerprint
                ),
            )
        try:
            cutoff = _utc_time(raw_cutoff)
        except (TypeError, ValueError):
            return _failure(
                "missing_quant_source_candle_open_time",
                requirement_fingerprint=(
                    requirement_fingerprint
                ),
            )
        normalized_cutoffs[interval] = cutoff

        candles = candle_sets.get(interval)
        if candles is None:
            candles = candle_sets.get(str(interval))
        if not isinstance(candles, list):
            return _failure(
                "insufficient_feature_history",
                requirement_fingerprint=(
                    requirement_fingerprint
                ),
            )

        provided_opens = None
        if candle_open_times is not None:
            provided_opens = candle_open_times.get(
                interval
            )
            if provided_opens is None:
                provided_opens = candle_open_times.get(
                    str(interval)
                )

        try:
            if provided_opens is None:
                opens = [
                    _utc_time(candle["open_time"])
                    for candle in candles
                ]
            else:
                if len(provided_opens) != len(candles):
                    return _failure(
                        "feature_history_source_not_reproducible",
                        requirement_fingerprint=(
                            requirement_fingerprint
                        ),
                    )
                opens = provided_opens
        except (
            KeyError,
            TypeError,
            ValueError,
        ):
            return _failure(
                "feature_history_source_not_reproducible",
                requirement_fingerprint=(
                    requirement_fingerprint
                ),
            )

        history_end = bisect_right(
            opens,
            cutoff,
        )
        if history_end < required_bars:
            return _failure(
                "insufficient_feature_history",
                requirement_fingerprint=(
                    requirement_fingerprint
                ),
            )

        history_start = (
            history_end - required_bars
        )
        selected = candles[
            history_start:history_end
        ]
        selected_opens = opens[
            history_start:history_end
        ]

        try:
            actual_opens = [
                _utc_time(candle["open_time"])
                for candle in selected
            ]
        except (
            KeyError,
            TypeError,
            ValueError,
        ):
            return _failure(
                "feature_history_source_not_reproducible",
                requirement_fingerprint=(
                    requirement_fingerprint
                ),
            )

        if actual_opens != selected_opens:
            return _failure(
                "feature_history_source_not_reproducible",
                requirement_fingerprint=(
                    requirement_fingerprint
                ),
            )

        if any(
            current <= previous
            for previous, current in zip(
                selected_opens,
                selected_opens[1:],
            )
        ):
            return _failure(
                "feature_history_not_strictly_ordered",
                requirement_fingerprint=(
                    requirement_fingerprint
                ),
            )

        expected_step = timedelta(
            minutes=interval
        )
        if (
            selected_opens
            and selected_opens[-1] != cutoff
        ):
            return _failure(
                "feature_history_gap",
                requirement_fingerprint=(
                    requirement_fingerprint
                ),
            )
        if any(
            current - previous != expected_step
            for previous, current in zip(
                selected_opens,
                selected_opens[1:],
            )
        ):
            return _failure(
                "feature_history_gap",
                requirement_fingerprint=(
                    requirement_fingerprint
                ),
            )
        if any(
            opened > cutoff
            for opened in selected_opens
        ):
            return _failure(
                "feature_history_outside_snapshot_cutoff",
                requirement_fingerprint=(
                    requirement_fingerprint
                ),
            )

        try:
            for candle in selected:
                _canonical_candle(candle)
        except ValueError:
            return _failure(
                "feature_history_source_not_reproducible",
                requirement_fingerprint=(
                    requirement_fingerprint
                ),
            )

        history[interval] = [
            dict(candle)
            for candle in selected
        ]
        timeframe_audit[str(interval)] = {
            "timeframe_minutes": interval,
            "required_bars": required_bars,
            "candle_count": len(selected),
            "cutoff_open_time": (
                cutoff.isoformat()
            ),
            "start_open_time": (
                selected_opens[0].isoformat()
                if selected_opens
                else None
            ),
            "end_open_time": (
                selected_opens[-1].isoformat()
                if selected_opens
                else None
            ),
        }

    try:
        history_fingerprint = (
            feature_history_fingerprint(
                requirement_fingerprint=(
                    requirement_fingerprint
                ),
                cutoff_open_times=(
                    normalized_cutoffs
                ),
                feature_history=history,
                history_identity=history_identity,
            )
        )
    except (TypeError, ValueError):
        return _failure(
            "feature_history_source_not_reproducible",
            requirement_fingerprint=(
                requirement_fingerprint
            ),
        )

    return {
        "ok": True,
        "reason": None,
        "feature_history": history,
        "feature_history_fingerprint": (
            history_fingerprint
        ),
        "feature_history_schema_version": (
            FEATURE_HISTORY_SCHEMA_VERSION
        ),
        "history_requirement_fingerprint": (
            requirement_fingerprint
        ),
        "timeframes": timeframe_audit,
    }
