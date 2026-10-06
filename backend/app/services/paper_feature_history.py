from __future__ import annotations

from datetime import datetime, timezone
from decimal import Decimal, InvalidOperation
from hashlib import sha256
import json
import time
from typing import Any

from app.services.feature_history import build_feature_history
from app.services.feature_history_contract import (
    FEATURE_HISTORY_SCHEMA_VERSION,
    PAPER_FEATURE_HISTORY_RUNTIME_CONTRACT_VERSION,
    history_requirement_fingerprint,
    history_requirement_manifest,
)
from app.services.research_feature_engine import (
    FEATURE_ENGINE_VERSION,
    history_requirements_for_genome,
)

FINALIZED_CANDLE_SOURCE_VERSION = (
    "finalized-feature-history-candle-v1"
)
FINALIZED_CANDLE_SOURCE = (
    "public.finalized_feature_history_candles"
)


def _utc_text(value: Any) -> str:
    if isinstance(value, datetime):
        parsed = value
    else:
        parsed = datetime.fromisoformat(
            str(value).replace("Z", "+00:00")
        )
    if parsed.tzinfo is None:
        parsed = parsed.replace(tzinfo=timezone.utc)
    return parsed.astimezone(timezone.utc).isoformat()


def _decimal_text(value: Any) -> str:
    try:
        number = Decimal(str(value))
    except (InvalidOperation, TypeError, ValueError) as exc:
        raise ValueError("invalid finalized candle numeric value") from exc
    if not number.is_finite():
        raise ValueError("finalized candle numeric value must be finite")
    text = format(number, "f")
    if "." in text:
        text = text.rstrip("0").rstrip(".")
    return "0" if text in {"", "-0"} else text


def _fingerprint(value: Any) -> str:
    encoded = json.dumps(
        value,
        sort_keys=True,
        separators=(",", ":"),
        ensure_ascii=True,
    ).encode("utf-8")
    return sha256(encoded).hexdigest()


def finalized_candle_fingerprint(
    *,
    exchange: str,
    symbol: str,
    interval_minutes: int,
    candle: dict[str, Any],
) -> str:
    return _fingerprint(
        {
            "source_version": FINALIZED_CANDLE_SOURCE_VERSION,
            "exchange": exchange.strip().lower(),
            "symbol": symbol.strip().upper(),
            "interval_minutes": int(interval_minutes),
            "open_time": _utc_text(candle["open_time"]),
            "open": _decimal_text(candle["open"]),
            "high": _decimal_text(candle["high"]),
            "low": _decimal_text(candle["low"]),
            "close": _decimal_text(candle["close"]),
            "volume_base": _decimal_text(
                candle.get("volume_base", "0")
            ),
            "trade_count": int(candle.get("trade_count") or 0),
            "source_kind": str(candle.get("source_kind") or ""),
        }
    )


def _failure(
    reason: str,
    *,
    required: bool,
    strategy_version_id: Any = None,
    activation_id: Any = None,
) -> dict[str, Any]:
    return {
        "ok": False,
        "required": required,
        "reason": reason,
        "feature_history": {},
        "audit": {
            "status": "blocked",
            "reason": reason,
            "strategy_version_id": (
                str(strategy_version_id)
                if strategy_version_id is not None
                else None
            ),
            "activation_id": activation_id,
        },
    }


def _snapshot_for_interval(
    intelligence_run: dict[str, Any],
    *,
    symbol: str,
    interval: int,
) -> dict[str, Any]:
    quant_context = intelligence_run.get("quant_context") or {}
    symbol_context = (
        quant_context.get(symbol)
        if isinstance(quant_context, dict)
        else None
    ) or {}
    if not isinstance(symbol_context, dict):
        return {}
    value = symbol_context.get(str(interval))
    if not isinstance(value, dict):
        value = symbol_context.get(interval)
    return value if isinstance(value, dict) else {}


def _authority_failure_reason(
    agent: dict[str, Any],
) -> str | None:
    strategy_version_id = agent.get("strategy_version_id")
    activation_strategy_version_id = agent.get(
        "paper_activation_strategy_version_id"
    )
    if (
        strategy_version_id is None
        or activation_strategy_version_id is None
        or str(strategy_version_id)
        != str(activation_strategy_version_id)
    ):
        return "strategy_version_mismatch"

    if (
        str(agent.get("execution_role") or "") != "champion"
        or str(agent.get("execution_mode") or "") != "paper"
        or str(agent.get("status") or "") != "active"
        or str(agent.get("paper_activation_status") or "").upper()
        != "ACTIVE"
        or agent.get("paper_activation_is_current_champion") is not True
        or agent.get("paper_activation_id") is None
    ):
        return "paper_feature_history_unavailable"

    return None


async def build_paper_feature_history(
    *,
    repository: Any,
    agent: dict[str, Any],
    symbol: str,
    exchange: str,
    intelligence_run: dict[str, Any],
) -> dict[str, Any]:
    started_ns = time.perf_counter_ns()
    genome = agent.get("genome") or {}
    requirements = history_requirements_for_genome(genome)
    if not requirements:
        return {
            "ok": True,
            "required": False,
            "reason": None,
            "feature_history": {},
            "audit": None,
        }

    authority_reason = _authority_failure_reason(agent)
    if authority_reason is not None:
        return _failure(
            authority_reason,
            required=True,
            strategy_version_id=agent.get("strategy_version_id"),
            activation_id=agent.get("paper_activation_id"),
        )

    try:
        manifest = history_requirement_manifest(genome)
        requirement_fingerprint = history_requirement_fingerprint(genome)
    except Exception:
        return _failure(
            "invalid_history_requirement",
            required=True,
            strategy_version_id=agent.get("strategy_version_id"),
            activation_id=agent.get("paper_activation_id"),
        )

    cutoff_open_times: dict[int, Any] = {}
    source_records: list[dict[str, Any]] = []
    interval_fingerprints: dict[int, list[str]] = {}

    try:
        for interval, required_bars in sorted(requirements.items()):
            snapshot = _snapshot_for_interval(
                intelligence_run,
                symbol=symbol,
                interval=interval,
            )
            cutoff = snapshot.get("source_candle_open_time")
            if cutoff is None:
                return _failure(
                    "missing_quant_source_candle_open_time",
                    required=True,
                    strategy_version_id=agent.get("strategy_version_id"),
                    activation_id=agent.get("paper_activation_id"),
                )
            cutoff_open_times[interval] = cutoff

            rows = await repository.get_feature_history_source_candles(
                exchange=exchange,
                symbol=symbol,
                interval_minutes=interval,
                cutoff_open_time=cutoff,
                limit=required_bars,
            )
            if len(rows) < required_bars:
                return _failure(
                    "insufficient_feature_history",
                    required=True,
                    strategy_version_id=agent.get("strategy_version_id"),
                    activation_id=agent.get("paper_activation_id"),
                )

            fingerprints: list[str] = []
            for row in rows:
                fingerprint = finalized_candle_fingerprint(
                    exchange=exchange,
                    symbol=symbol,
                    interval_minutes=interval,
                    candle=row,
                )
                fingerprints.append(fingerprint)
                source_records.append(
                    {
                        "candle_fingerprint": fingerprint,
                        "exchange": exchange.strip().lower(),
                        "symbol": symbol.strip().upper(),
                        "interval_minutes": interval,
                        "open_time": row["open_time"],
                        "open": row["open"],
                        "high": row["high"],
                        "low": row["low"],
                        "close": row["close"],
                        "volume_base": row.get("volume_base", 0),
                        "trade_count": int(row.get("trade_count") or 0),
                        "source_kind": str(row.get("source_kind") or ""),
                        "source_version": FINALIZED_CANDLE_SOURCE_VERSION,
                    }
                )
            interval_fingerprints[interval] = fingerprints

        await repository.finalize_feature_history_candles(
            candles=source_records
        )
        persisted = await repository.get_finalized_feature_history_candles(
            candle_fingerprints=[
                item["candle_fingerprint"]
                for item in source_records
            ]
        )
    except Exception:
        return _failure(
            "feature_history_source_not_reproducible",
            required=True,
            strategy_version_id=agent.get("strategy_version_id"),
            activation_id=agent.get("paper_activation_id"),
        )

    persisted_by_fingerprint = {
        str(row.get("candle_fingerprint") or ""): row
        for row in persisted
        if isinstance(row, dict)
    }
    if len(persisted_by_fingerprint) != len(
        {item["candle_fingerprint"] for item in source_records}
    ):
        return _failure(
            "feature_history_source_not_reproducible",
            required=True,
            strategy_version_id=agent.get("strategy_version_id"),
            activation_id=agent.get("paper_activation_id"),
        )

    finalized_sets: dict[int, list[dict[str, Any]]] = {}
    for interval, fingerprints in sorted(interval_fingerprints.items()):
        rows: list[dict[str, Any]] = []
        for fingerprint in fingerprints:
            row = persisted_by_fingerprint.get(fingerprint)
            if row is None:
                return _failure(
                    "feature_history_source_not_reproducible",
                    required=True,
                    strategy_version_id=agent.get("strategy_version_id"),
                    activation_id=agent.get("paper_activation_id"),
                )
            observed = finalized_candle_fingerprint(
                exchange=exchange,
                symbol=symbol,
                interval_minutes=interval,
                candle=row,
            )
            if observed != fingerprint:
                return _failure(
                    "feature_history_fingerprint_mismatch",
                    required=True,
                    strategy_version_id=agent.get("strategy_version_id"),
                    activation_id=agent.get("paper_activation_id"),
                )
            rows.append(
                {
                    "open_time": row["open_time"],
                    "open": row["open"],
                    "high": row["high"],
                    "low": row["low"],
                    "close": row["close"],
                    "volume_base": row.get("volume_base", 0),
                    "trade_count": int(row.get("trade_count") or 0),
                    "_provenance": {
                        "candle_fingerprint": fingerprint,
                        "source_kind": str(row["source_kind"]),
                        "source_version": str(row["source_version"]),
                    },
                }
            )
        finalized_sets[interval] = rows

    built = build_feature_history(
        requirement_manifest=manifest,
        requirement_fingerprint=requirement_fingerprint,
        candle_sets=finalized_sets,
        cutoff_open_times=cutoff_open_times,
        history_identity={
            "exchange": exchange.strip().lower(),
            "symbol": symbol.strip().upper(),
            "source": FINALIZED_CANDLE_SOURCE,
            "source_version": FINALIZED_CANDLE_SOURCE_VERSION,
        },
    )
    if not built["ok"]:
        return _failure(
            str(built["reason"]),
            required=True,
            strategy_version_id=agent.get("strategy_version_id"),
            activation_id=agent.get("paper_activation_id"),
        )

    audit_timeframes: dict[str, Any] = {}
    for interval_text, metadata in built["timeframes"].items():
        interval = int(interval_text)
        audit_timeframes[str(interval)] = {
            **metadata,
            "quant_snapshot_anchor": _utc_text(
                cutoff_open_times[interval]
            ),
            "finalized_candle_fingerprints": list(
                interval_fingerprints[interval]
            ),
        }

    duration_ms = Decimal(
        time.perf_counter_ns() - started_ns
    ) / Decimal("1000000")
    audit = {
        "status": "ready",
        "strategy_version_id": str(agent["strategy_version_id"]),
        "activation_id": int(agent["paper_activation_id"]),
        "runtime_contract_version": (
            PAPER_FEATURE_HISTORY_RUNTIME_CONTRACT_VERSION
        ),
        "feature_engine_version": FEATURE_ENGINE_VERSION,
        "feature_history_schema_version": FEATURE_HISTORY_SCHEMA_VERSION,
        "history_requirement_fingerprint": requirement_fingerprint,
        "feature_history_fingerprint": built[
            "feature_history_fingerprint"
        ],
        "feature_history_source": FINALIZED_CANDLE_SOURCE,
        "feature_history_build_duration_ms": str(
            duration_ms.quantize(Decimal("0.000001"))
        ),
        "timeframes": audit_timeframes,
    }
    return {
        "ok": True,
        "required": True,
        "reason": None,
        "feature_history": built["feature_history"],
        "audit": audit,
    }
