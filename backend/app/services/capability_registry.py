from __future__ import annotations

from hashlib import sha256
import json
from typing import Any

from app.services.market_regime import MARKET_REGIME_VERSION
from app.services.market_structure import MARKET_STRUCTURE_VERSION
from app.services.research_rules import (
    RULE_FEATURE_SCHEMA_VERSION,
    SUPPORTED_FEATURES,
    SUPPORTED_TIMEFRAMES,
)
from app.services.research_validation import (
    _SYNTHETIC_TIMEFRAME_SOURCES,
)


CAPABILITY_REGISTRY_VERSION = "capability-registry-v1"
CAPABILITY_SCHEMA_VERSION = "capability-spec-v1"

INDICATOR_FEATURES = {
    "close_price",
    "rsi_14",
    "macd",
    "macd_signal",
    "macd_histogram",
    "atr_14",
    "vwap_20",
    "momentum_10_pct",
    "volatility_20_pct",
    "support_20",
    "resistance_20",
    "order_book_imbalance",
    "score",
    "bias",
}

MARKET_STRUCTURE_LEVEL_FEATURES = {
    "nearest_support",
    "nearest_support_strength",
    "nearest_support_distance_pct",
    "nearest_resistance",
    "nearest_resistance_strength",
    "nearest_resistance_distance_pct",
}

PRICE_ACTION_STRUCTURE_FEATURES = {
    "swing_high",
    "previous_swing_high",
    "swing_low",
    "previous_swing_low",
    "higher_high",
    "higher_low",
    "lower_high",
    "lower_low",
    "equal_highs",
    "equal_lows",
    "structure_direction",
    "trend_direction",
    "market_structure",
}

QUANT_COMPOSED_STRUCTURE_FEATURES = {
    "range_high",
    "range_low",
    "support_resistance",
}

MARKET_STRUCTURE_FEATURES = (
    MARKET_STRUCTURE_LEVEL_FEATURES
    | PRICE_ACTION_STRUCTURE_FEATURES
    | QUANT_COMPOSED_STRUCTURE_FEATURES
)

PRICE_ACTION_FEATURES = {
    "candle_open",
    "candle_high",
    "candle_low",
    "candle_close",
    "candle_body_size",
    "candle_body_pct",
    "candle_range",
    "candle_range_pct",
    "body_to_range_ratio",
    "doji_ratio",
    "candle_color",
    "candle_direction",
    "consecutive_color_count",
    "consecutive_direction_count",
    "consecutive_candle_size",
    "atr_contraction",
    "atr_expansion",
    "atr_contraction_ratio",
}

HISTORICAL_CANDLE_FIELDS = {
    "open",
    "high",
    "low",
    "close",
    "volume_base",
    "trade_count",
}

RUNTIME_CANDLE_FIELDS = {
    *HISTORICAL_CANDLE_FIELDS,
    "vwap",
}

EXECUTION_CAPABILITIES = {
    "execution.stop_loss": {
        "module": "app.services.paper_protective_execution",
        "symbol": "execute_paper_protective_exit",
    },
    "execution.take_profit": {
        "module": "app.services.paper_protective_execution",
        "symbol": "execute_paper_protective_exit",
    },
    "execution.max_hold": {
        "module": "app.services.paper_protective_execution",
        "symbol": "execute_paper_protective_exit",
    },
    "execution.risk_guard": {
        "module": "app.services.risk",
        "symbol": "evaluate_risk",
    },
    "execution.feature_history": {
        "module": "app.services.feature_history",
        "symbol": "build_feature_history",
    },
}


class CapabilityRegistryConflictError(RuntimeError):
    pass


def _fingerprint(value: Any) -> str:
    encoded = json.dumps(
        value,
        sort_keys=True,
        separators=(",", ":"),
        ensure_ascii=True,
        default=str,
    ).encode("utf-8")
    return sha256(encoded).hexdigest()


def _feature_family(feature: str) -> str:
    if feature in INDICATOR_FEATURES:
        return "indicator"
    if feature in MARKET_STRUCTURE_FEATURES:
        return "market_structure"
    if feature in PRICE_ACTION_FEATURES:
        return "price_action"
    return "research_feature"


def _feature_version(feature: str) -> str:
    if feature in MARKET_STRUCTURE_LEVEL_FEATURES:
        return MARKET_STRUCTURE_VERSION
    if (
        feature in PRICE_ACTION_FEATURES
        or feature in PRICE_ACTION_STRUCTURE_FEATURES
    ):
        return RULE_FEATURE_SCHEMA_VERSION
    if (
        feature in INDICATOR_FEATURES
        or feature in QUANT_COMPOSED_STRUCTURE_FEATURES
    ):
        return "quant-capability-v1"
    return CAPABILITY_REGISTRY_VERSION


def _capability(
    *,
    capability_key: str,
    capability_version: str,
    capability_type: str,
    lifecycle: str,
    definition: dict[str, Any],
    availability: dict[str, Any],
    provenance: dict[str, Any],
    verification: dict[str, Any],
) -> dict[str, Any]:
    definition_payload = {
        "capability_key": capability_key,
        "capability_version": capability_version,
        "capability_type": capability_type,
        "lifecycle": lifecycle,
        "definition": definition,
        "provenance": provenance,
        "verification": verification,
    }
    definition_fingerprint = _fingerprint(definition_payload)
    availability_fingerprint = _fingerprint(availability)
    fingerprint = _fingerprint(
        {
            "definition_fingerprint": definition_fingerprint,
            "availability_fingerprint": availability_fingerprint,
        }
    )
    return {
        "capability_key": capability_key,
        "capability_version": capability_version,
        "capability_type": capability_type,
        "lifecycle": lifecycle,
        "definition": definition,
        "availability": availability,
        "provenance": provenance,
        "verification": verification,
        "definition_fingerprint": definition_fingerprint,
        "availability_fingerprint": availability_fingerprint,
        "fingerprint": fingerprint,
    }


def _coverage_index(
    rows: list[dict[str, Any]] | None,
) -> dict[int, list[dict[str, Any]]]:
    output: dict[int, list[dict[str, Any]]] = {}
    for row in rows or []:
        try:
            interval = int(row.get("interval_minutes"))
        except (TypeError, ValueError):
            continue
        if interval <= 0:
            continue
        sources = row.get("sources") or []
        if not isinstance(sources, list):
            sources = [str(sources)]
        item = {
            "exchange": str(row.get("exchange") or "").lower(),
            "symbol": str(row.get("symbol") or "").upper(),
            "interval_minutes": interval,
            "start_at": (
                str(row.get("start_at"))
                if row.get("start_at") is not None
                else None
            ),
            "end_at": (
                str(row.get("end_at"))
                if row.get("end_at") is not None
                else None
            ),
            "candle_count": int(row.get("candle_count") or 0),
            "sources": sorted(
                str(value)
                for value in sources
                if str(value).strip()
            ),
        }
        output.setdefault(interval, []).append(item)

    for interval in output:
        output[interval].sort(
            key=lambda item: (
                item["exchange"],
                item["symbol"],
                item["start_at"] or "",
            )
        )
    return output


def _native_feature_capabilities() -> list[dict[str, Any]]:
    capabilities: list[dict[str, Any]] = []
    for feature in sorted(SUPPORTED_FEATURES):
        family = _feature_family(feature)
        if feature in MARKET_STRUCTURE_LEVEL_FEATURES:
            module = "app.services.market_structure"
            implementation_version = MARKET_STRUCTURE_VERSION
            symbol = "compute_market_structure"
        elif (
            feature in PRICE_ACTION_FEATURES
            or feature in PRICE_ACTION_STRUCTURE_FEATURES
        ):
            module = "app.services.price_action"
            implementation_version = RULE_FEATURE_SCHEMA_VERSION
            symbol = "compute_price_action_features"
        else:
            module = "app.services.quant"
            implementation_version = "quant-capability-v1"
            symbol = "compute_quant_snapshot"

        capabilities.append(
            _capability(
                capability_key=f"feature.{feature}",
                capability_version=_feature_version(feature),
                capability_type="feature",
                lifecycle="verified",
                definition={
                    "feature_key": feature,
                    "feature_family": family,
                    "research_rule_compatible": True,
                    "historical_mode": "coverage_dependent",
                },
                availability={
                    "research_available": True,
                    "runtime_contexts": ["quant_snapshot"],
                    "historical": {
                        "mode": "depends_on_timeframe_coverage",
                    },
                },
                provenance={
                    "provider": "native_feature_provider",
                    "implementation": {
                        "module": module,
                        "symbol": symbol,
                        "version": implementation_version,
                    },
                    "schema_source": (
                        "app.services.research_rules.SUPPORTED_FEATURES"
                    ),
                },
                verification={
                    "status": "verified",
                    "deterministic": True,
                    "no_lookahead_required": True,
                    "arbitrary_code_allowed": False,
                },
            )
        )
    return capabilities


def _timeframe_capabilities(
    *,
    settings: Any,
    coverage: dict[int, list[dict[str, Any]]],
) -> list[dict[str, Any]]:
    quant = set(settings.quant_timeframe_list)
    macro = set(settings.macro_structure_timeframe_list)
    synthetic = {
        int(target): int(source)
        for target, source in _SYNTHETIC_TIMEFRAME_SOURCES.items()
    }
    intervals = sorted(
        set(SUPPORTED_TIMEFRAMES)
        | quant
        | macro
        | set(coverage)
        | set(synthetic)
    )

    capabilities: list[dict[str, Any]] = []
    for interval in intervals:
        native_coverage = coverage.get(interval, [])
        source_interval = synthetic.get(interval)
        source_coverage = (
            coverage.get(source_interval, [])
            if source_interval is not None
            else []
        )
        historical_mode = (
            "native"
            if native_coverage
            else (
                "synthetic"
                if source_interval is not None and source_coverage
                else "unavailable"
            )
        )
        runtime_contexts: list[str] = []
        if interval in quant:
            runtime_contexts.append("quant")
        if interval in macro:
            runtime_contexts.append("market_structure")

        capabilities.append(
            _capability(
                capability_key=f"timeframe.{interval}m",
                capability_version=CAPABILITY_REGISTRY_VERSION,
                capability_type="timeframe",
                lifecycle="verified",
                definition={
                    "interval_minutes": interval,
                    "research_rule_schema_supported": (
                        interval in SUPPORTED_TIMEFRAMES
                    ),
                    "synthetic_source_interval_minutes": source_interval,
                },
                availability={
                    "runtime_contexts": runtime_contexts,
                    "historical": {
                        "mode": historical_mode,
                        "coverage": native_coverage,
                        "synthetic_source_coverage": source_coverage,
                    },
                },
                provenance={
                    "provider": "timeframe_provider",
                    "research_schema": (
                        "app.services.research_rules.SUPPORTED_TIMEFRAMES"
                    ),
                    "runtime_config": {
                        "quant": "Settings.quant_timeframe_list",
                        "market_structure": (
                            "Settings.macro_structure_timeframe_list"
                        ),
                    },
                    "synthetic_mapping": (
                        "app.services.research_validation."
                        "_SYNTHETIC_TIMEFRAME_SOURCES"
                    ),
                },
                verification={
                    "status": "verified",
                    "deterministic": True,
                    "synthetic_no_incomplete_bucket": (
                        source_interval is not None
                    ),
                    "execution_authority": False,
                },
            )
        )
    return capabilities


def _data_field_capabilities() -> list[dict[str, Any]]:
    capabilities: list[dict[str, Any]] = []
    for field in sorted(RUNTIME_CANDLE_FIELDS):
        capabilities.append(
            _capability(
                capability_key=f"data_field.candle.{field}",
                capability_version=CAPABILITY_REGISTRY_VERSION,
                capability_type="data_field",
                lifecycle="verified",
                definition={
                    "field": field,
                    "dataset": "candle",
                },
                availability={
                    "runtime_market_candles": True,
                    "historical_archive": field in HISTORICAL_CANDLE_FIELDS,
                },
                provenance={
                    "provider": "data_field_provider",
                    "runtime_table": "public.market_candles",
                    "historical_table": "public.historical_candles",
                },
                verification={
                    "status": "verified",
                    "deterministic": True,
                },
            )
        )

    capabilities.append(
        _capability(
            capability_key="data_field.order_book.imbalance",
            capability_version=CAPABILITY_REGISTRY_VERSION,
            capability_type="data_field",
            lifecycle="verified",
            definition={
                "field": "imbalance",
                "dataset": "order_book",
            },
            availability={
                "runtime_order_book": True,
                "historical_archive": False,
            },
            provenance={
                "provider": "data_field_provider",
                "runtime_table": "public.market_order_book_snapshots",
            },
            verification={
                "status": "verified",
                "deterministic": True,
            },
        )
    )
    return capabilities


def _data_source_capabilities(
    *,
    settings: Any,
    has_historical_coverage: bool,
) -> list[dict[str, Any]]:
    market_events = bool(settings.market_event_feeds_enabled)
    sources = [
        (
            "kraken_rest",
            "app.services.market_data.kraken",
            "KrakenMarketDataClient",
            str(settings.market_data_provider).lower() == "kraken",
            False,
            True,
        ),
        (
            "kraken_websocket",
            "app.workers.realtime_execution",
            "RealtimePaperExecutionWorker",
            bool(settings.realtime_execution_enabled),
            False,
            True,
        ),
        (
            "kraken_historical_ohlcvt",
            "app.services.historical_data",
            "iter_kraken_ohlcvt_file",
            has_historical_coverage,
            False,
            True,
        ),
        (
            "alpha_vantage",
            "app.services.market_events",
            "MarketEventFeedClient._fetch_alpha_vantage",
            market_events and bool(settings.alpha_vantage_api_key),
            True,
            bool(settings.alpha_vantage_api_key),
        ),
        (
            "gdelt",
            "app.services.market_events",
            "MarketEventFeedClient._fetch_gdelt",
            market_events,
            True,
            True,
        ),
        (
            "federal_reserve",
            "app.services.market_events",
            "MarketEventFeedClient._fetch_federal_reserve",
            market_events,
            True,
            True,
        ),
        (
            "sec",
            "app.services.market_events",
            "MarketEventFeedClient._fetch_sec",
            market_events and bool(settings.sec_user_agent),
            True,
            bool(settings.sec_user_agent),
        ),
        (
            "bls",
            "app.services.market_events",
            "MarketEventFeedClient._fetch_bls",
            market_events and bool(settings.bls_api_key),
            True,
            bool(settings.bls_api_key),
        ),
        (
            "bea",
            "app.services.market_events",
            "MarketEventFeedClient._fetch_bea",
            market_events and bool(settings.bea_api_key),
            True,
            bool(settings.bea_api_key),
        ),
    ]
    return [
        _capability(
            capability_key=f"data_source.{key}",
            capability_version=CAPABILITY_REGISTRY_VERSION,
            capability_type="data_source",
            lifecycle="implemented",
            definition={
                "source_key": key,
                "external": external,
            },
            availability={
                "runtime_enabled": enabled,
                "configured": configured,
            },
            provenance={
                "provider": "data_source_provider",
                "implementation": {
                    "module": module,
                    "symbol": symbol,
                },
            },
            verification={
                "status": "implemented",
                "execution_authority": False,
            },
        )
        for (
            key,
            module,
            symbol,
            enabled,
            external,
            configured,
        ) in sources
    ]


def _execution_capabilities() -> list[dict[str, Any]]:
    return [
        _capability(
            capability_key=key,
            capability_version=CAPABILITY_REGISTRY_VERSION,
            capability_type="execution",
            lifecycle="verified",
            definition={
                "descriptive_only": True,
            },
            availability={
                "implemented": True,
            },
            provenance={
                "provider": "execution_capability_provider",
                "implementation": implementation,
            },
            verification={
                "status": "verified",
                "registry_grants_execution_authority": False,
            },
        )
        for key, implementation in sorted(
            EXECUTION_CAPABILITIES.items()
        )
    ]


def _analysis_capabilities() -> list[dict[str, Any]]:
    return [
        _capability(
            capability_key="analysis.market_regime",
            capability_version=MARKET_REGIME_VERSION,
            capability_type="analysis",
            lifecycle="verified",
            definition={
                "outputs": [
                    "primary_regime",
                    "directional_state",
                    "volatility_state",
                    "trend_agreement",
                ],
                "research_rule_compatible": False,
            },
            availability={
                "runtime_contexts": ["learning", "research_metadata"],
            },
            provenance={
                "provider": "analysis_capability_provider",
                "implementation": {
                    "module": "app.services.market_regime",
                    "symbol": "classify_point_in_time_regime",
                    "version": MARKET_REGIME_VERSION,
                },
            },
            verification={
                "status": "verified",
                "deterministic": True,
                "point_in_time_only": True,
                "execution_authority": False,
            },
        )
    ]


def _feature_registry_capability(
    row: dict[str, Any],
) -> dict[str, Any] | None:
    feature_key = str(row.get("feature_key") or "").strip().lower()
    if not feature_key:
        return None
    kind = str(row.get("feature_kind") or "").strip().lower()
    status = str(row.get("status") or "").strip().lower()
    spec = row.get("spec") if isinstance(row.get("spec"), dict) else {}
    verification = (
        row.get("verification")
        if isinstance(row.get("verification"), dict)
        else {}
    )
    lifecycle = "verified" if status == "verified" else "proposed"
    return _capability(
        capability_key=f"feature.{feature_key}",
        capability_version=str(
            row.get("feature_version") or CAPABILITY_REGISTRY_VERSION
        ),
        capability_type="feature",
        lifecycle=lifecycle,
        definition={
            "feature_key": feature_key,
            "feature_family": "research_feature",
            "feature_kind": kind or "unknown",
            "feature_spec": spec,
            "research_rule_compatible": status == "verified",
        },
        availability={
            "research_available": status == "verified",
            "historical": {
                "mode": "feature_spec_dependent",
            },
        },
        provenance={
            "provider": "research_feature_registry_provider",
            "table": "public.research_feature_registry",
            "source_fingerprint": str(row.get("fingerprint") or ""),
        },
        verification={
            **verification,
            "registry_status": status,
            "registry_grants_execution_authority": False,
        },
    )


def build_capability_registry(
    *,
    settings: Any,
    feature_registry_entries: list[dict[str, Any]] | None = None,
    historical_coverage: list[dict[str, Any]] | None = None,
) -> dict[str, Any]:
    coverage = _coverage_index(historical_coverage)
    capabilities = [
        *_native_feature_capabilities(),
        *_timeframe_capabilities(
            settings=settings,
            coverage=coverage,
        ),
        *_data_field_capabilities(),
        *_data_source_capabilities(
            settings=settings,
            has_historical_coverage=bool(coverage),
        ),
        *_execution_capabilities(),
        *_analysis_capabilities(),
    ]

    by_key = {
        item["capability_key"]: item
        for item in capabilities
    }
    if len(by_key) != len(capabilities):
        raise CapabilityRegistryConflictError(
            "Duplicate built-in capability key"
        )

    for row in feature_registry_entries or []:
        entry = _feature_registry_capability(row)
        if entry is None:
            continue
        key = entry["capability_key"]
        existing = by_key.get(key)
        kind = str(row.get("feature_kind") or "").strip().lower()
        if existing is not None:
            if kind != "native":
                raise CapabilityRegistryConflictError(
                    f"Feature registry collision for {key}"
                )
            existing["provenance"] = {
                **existing["provenance"],
                "feature_registry": {
                    "feature_version": row.get("feature_version"),
                    "fingerprint": row.get("fingerprint"),
                    "status": row.get("status"),
                },
            }
            existing["definition_fingerprint"] = _fingerprint(
                {
                    "capability_key": existing["capability_key"],
                    "capability_version": existing["capability_version"],
                    "capability_type": existing["capability_type"],
                    "lifecycle": existing["lifecycle"],
                    "definition": existing["definition"],
                    "provenance": existing["provenance"],
                    "verification": existing["verification"],
                }
            )
            existing["fingerprint"] = _fingerprint(
                {
                    "definition_fingerprint": (
                        existing["definition_fingerprint"]
                    ),
                    "availability_fingerprint": (
                        existing["availability_fingerprint"]
                    ),
                }
            )
            continue
        by_key[key] = entry
        capabilities.append(entry)

    capabilities.sort(
        key=lambda item: (
            item["capability_key"],
            item["capability_version"],
        )
    )
    capability_fingerprints = {
        item["capability_key"]: {
            "capability_version": item["capability_version"],
            "definition_fingerprint": item["definition_fingerprint"],
            "availability_fingerprint": item["availability_fingerprint"],
            "fingerprint": item["fingerprint"],
        }
        for item in capabilities
    }
    registry_fingerprint = _fingerprint(
        {
            "registry_version": CAPABILITY_REGISTRY_VERSION,
            "schema_version": CAPABILITY_SCHEMA_VERSION,
            "capabilities": capability_fingerprints,
        }
    )

    return {
        "registry_version": CAPABILITY_REGISTRY_VERSION,
        "schema_version": CAPABILITY_SCHEMA_VERSION,
        "registry_fingerprint": registry_fingerprint,
        "capability_count": len(capabilities),
        "capability_fingerprints": capability_fingerprints,
        "capabilities": capabilities,
        "authority": {
            "mode": "descriptive_only",
            "grants_paper_authority": False,
            "grants_live_authority": False,
        },
        "freshness": {
            "policy": (
                "research_worker_start_and_feature_registry_mutation"
            ),
        },
    }
