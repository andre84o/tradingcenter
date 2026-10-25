from __future__ import annotations

from datetime import datetime, timezone
from decimal import Decimal, InvalidOperation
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
    "finalized-candle-provenance-v1"
)
FINALIZED_CANDLE_SOURCE = (
    "public.finalized_candle_versions"
)


def _utc(value: Any) -> datetime:
    if isinstance(value, datetime):
        parsed = value
    else:
        parsed = datetime.fromisoformat(
            str(value).replace("Z", "+00:00")
        )
    if parsed.tzinfo is None:
        parsed = parsed.replace(tzinfo=timezone.utc)
    return parsed.astimezone(timezone.utc)


def _utc_text(value: Any) -> str:
    return _utc(value).isoformat()


def _decimal(value: Any) -> Decimal:
    try:
        number = Decimal(str(value))
    except (InvalidOperation, TypeError, ValueError) as exc:
        raise ValueError("invalid candle numeric value") from exc
    if not number.is_finite():
        raise ValueError("candle numeric value must be finite")
    return number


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
    quant_context = intelligence_run.get(
        "quant_context"
    ) or {}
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
    strategy_version_id = agent.get(
        "strategy_version_id"
    )
    if str(agent.get("execution_role") or "") == "operator":
        # An operator-assigned strategy (migration 114): the colony only
        # builds history once operator_paper_authorized held; re-checked
        # here against the assignment on the row (fail closed).
        from app.config import get_settings
        from app.services.operator_strategy import operator_paper_authorized

        enabled = bool(getattr(get_settings(), "paper_operator_strategy_execution_enabled", False))
        if not operator_paper_authorized(agent, enabled=enabled):
            return "paper_feature_history_unavailable"
        return None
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
        or str(
            agent.get("paper_activation_status") or ""
        ).upper()
        != "ACTIVE"
        or agent.get(
            "paper_activation_is_current_champion"
        )
        is not True
        or agent.get("paper_activation_id") is None
    ):
        return "paper_feature_history_unavailable"

    return None


def _finalized_row_matches_source(
    *,
    source: dict[str, Any],
    finalized: dict[str, Any],
    exchange: str,
    symbol: str,
    interval: int,
) -> bool:
    try:
        if (
            str(finalized.get("provenance_schema_version") or "")
            != FINALIZED_CANDLE_SOURCE_VERSION
        ):
            return False
        if str(finalized.get("source_table") or "") != str(
            source.get("source_kind") or ""
        ):
            return False
        if str(finalized.get("exchange") or "").lower() != (
            exchange.strip().lower()
        ):
            return False
        if str(finalized.get("symbol") or "").upper() != (
            symbol.strip().upper()
        ):
            return False
        if int(finalized.get("interval_minutes")) != int(interval):
            return False
        if _utc(finalized.get("open_time")) != _utc(
            source.get("open_time")
        ):
            return False
        for field in ("open", "high", "low", "close"):
            if _decimal(finalized.get(field)) != _decimal(
                source.get(field)
            ):
                return False
        if _decimal(
            finalized.get("volume_base", 0)
        ) != _decimal(source.get("volume_base", 0)):
            return False
        if int(
            finalized.get("trade_count") or 0
        ) != int(source.get("trade_count") or 0):
            return False
        fingerprint = str(
            finalized.get("content_fingerprint") or ""
        )
        return len(fingerprint) == 64
    except (
        InvalidOperation,
        TypeError,
        ValueError,
    ):
        return False


async def build_point_in_time_feature_history(
    *,
    repository: Any,
    genome: dict[str, Any],
    symbol: str,
    exchange: str,
    intelligence_run: dict[str, Any],
    audit_context: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """Build deterministic history anchored to the Quant snapshot time."""

    started_ns = time.perf_counter_ns()
    context = dict(audit_context or {})
    requirements = history_requirements_for_genome(genome)
    if not requirements:
        return {
            "ok": True,
            "required": False,
            "reason": None,
            "feature_history": {},
            "audit": None,
        }

    def fail(reason: str) -> dict[str, Any]:
        result = _failure(
            reason,
            required=True,
            strategy_version_id=context.get(
                "strategy_version_id"
            ),
            activation_id=context.get("activation_id"),
        )
        if isinstance(result.get("audit"), dict):
            result["audit"].update(context)
        return result

    try:
        manifest = history_requirement_manifest(genome)
        requirement_fingerprint = (
            history_requirement_fingerprint(genome)
        )
    except Exception:
        return fail("invalid_history_requirement")

    cutoff_open_times: dict[int, Any] = {}
    finalized_sets: dict[
        int,
        list[dict[str, Any]],
    ] = {}
    finalized_ids: dict[int, list[int]] = {}
    finalized_fingerprints: dict[
        int,
        list[str],
    ] = {}

    for interval, required_bars in sorted(
        requirements.items()
    ):
        snapshot = _snapshot_for_interval(
            intelligence_run,
            symbol=symbol,
            interval=interval,
        )
        cutoff = snapshot.get("source_candle_open_time")
        if cutoff is None:
            return fail(
                "missing_quant_source_candle_open_time"
            )
        cutoff_open_times[interval] = cutoff

        try:
            source_rows = (
                await repository.get_feature_history_source_candles(
                    exchange=exchange,
                    symbol=symbol,
                    interval_minutes=interval,
                    cutoff_open_time=cutoff,
                    limit=required_bars,
                )
            )
        except Exception:
            return fail(
                "feature_history_source_not_reproducible"
            )

        if len(source_rows) < required_bars:
            return fail("insufficient_feature_history")

        records = [
            {
                **row,
                "exchange": exchange,
                "symbol": symbol,
                "interval_minutes": interval,
            }
            for row in source_rows
        ]
        try:
            finalized_rows = (
                await repository.finalize_feature_history_candles(
                    candles=records
                )
            )
        except Exception:
            return fail(
                "feature_history_source_not_reproducible"
            )

        if len(finalized_rows) != len(source_rows):
            return fail(
                "feature_history_source_not_reproducible"
            )

        normalized_rows: list[
            dict[str, Any]
        ] = []
        ids: list[int] = []
        fingerprints: list[str] = []
        for source, finalized in zip(
            source_rows,
            finalized_rows,
        ):
            if not _finalized_row_matches_source(
                source=source,
                finalized=finalized,
                exchange=exchange,
                symbol=symbol,
                interval=interval,
            ):
                return fail(
                    "feature_history_fingerprint_mismatch"
                )

            version_id = finalized.get("id")
            if version_id is None:
                return fail(
                    "feature_history_source_not_reproducible"
                )
            fingerprint = str(
                finalized["content_fingerprint"]
            )
            ids.append(int(version_id))
            fingerprints.append(fingerprint)
            normalized_rows.append(
                {
                    "open_time": finalized["open_time"],
                    "open": finalized["open"],
                    "high": finalized["high"],
                    "low": finalized["low"],
                    "close": finalized["close"],
                    "volume_base": finalized.get(
                        "volume_base",
                        0,
                    ),
                    "trade_count": int(
                        finalized.get("trade_count") or 0
                    ),
                    "_provenance": {
                        "finalized_candle_version_id": (
                            int(version_id)
                        ),
                        "candle_fingerprint": fingerprint,
                        "source_kind": str(
                            finalized["source_table"]
                        ),
                        "source_version": str(
                            finalized[
                                "provenance_schema_version"
                            ]
                        ),
                    },
                }
            )

        finalized_sets[interval] = normalized_rows
        finalized_ids[interval] = ids
        finalized_fingerprints[interval] = fingerprints

    built = build_feature_history(
        requirement_manifest=manifest,
        requirement_fingerprint=(
            requirement_fingerprint
        ),
        candle_sets=finalized_sets,
        cutoff_open_times=cutoff_open_times,
    )
    if not built["ok"]:
        return fail(str(built["reason"]))

    audit_timeframes: dict[str, Any] = {}
    for interval_text, metadata in (
        built["timeframes"].items()
    ):
        interval = int(interval_text)
        audit_timeframes[str(interval)] = {
            **metadata,
            "quant_snapshot_anchor": _utc_text(
                cutoff_open_times[interval]
            ),
            "finalized_candle_version_ids": (
                finalized_ids[interval]
            ),
            "finalized_candle_fingerprints": (
                finalized_fingerprints[interval]
            ),
        }

    duration_ms = Decimal(
        time.perf_counter_ns() - started_ns
    ) / Decimal("1000000")
    audit = {
        "status": "ready",
        **context,
        "runtime_contract_version": (
            PAPER_FEATURE_HISTORY_RUNTIME_CONTRACT_VERSION
        ),
        "feature_engine_version": FEATURE_ENGINE_VERSION,
        "feature_history_schema_version": (
            FEATURE_HISTORY_SCHEMA_VERSION
        ),
        "history_requirement_fingerprint": (
            requirement_fingerprint
        ),
        "feature_history_fingerprint": (
            built["feature_history_fingerprint"]
        ),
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


async def build_paper_feature_history(
    *,
    repository: Any,
    agent: dict[str, Any],
    symbol: str,
    exchange: str,
    intelligence_run: dict[str, Any],
) -> dict[str, Any]:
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
            strategy_version_id=agent.get(
                "strategy_version_id"
            ),
            activation_id=agent.get(
                "paper_activation_id"
            ),
        )

    return await build_point_in_time_feature_history(
        repository=repository,
        genome=genome,
        symbol=symbol,
        exchange=exchange,
        intelligence_run=intelligence_run,
        audit_context={
            "strategy_version_id": str(
                agent["strategy_version_id"]
            ),
            "activation_id": int(
                agent["paper_activation_id"]
            ),
            "runtime_context": "champion_paper",
        },
    )
