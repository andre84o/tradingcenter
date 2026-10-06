from copy import deepcopy
from importlib import import_module

import pytest

from app.config import Settings
from app.services.capability_registry import (
    CapabilityRegistryConflictError,
    build_capability_registry,
)


def _coverage() -> list[dict]:
    return [
        {
            "exchange": "kraken",
            "symbol": "BTC/USD",
            "interval_minutes": 15,
            "start_at": "2020-01-01T00:00:00+00:00",
            "end_at": "2026-07-01T00:00:00+00:00",
            "candle_count": 1000,
            "sources": ["kraken_ohlcvt_csv"],
        },
        {
            "exchange": "kraken",
            "symbol": "ETH/USD",
            "interval_minutes": 15,
            "start_at": "2020-01-01T00:00:00+00:00",
            "end_at": "2026-07-01T00:00:00+00:00",
            "candle_count": 900,
            "sources": ["kraken_ohlcvt_csv"],
        },
    ]


def _by_key(snapshot: dict) -> dict[str, dict]:
    return {
        item["capability_key"]: item
        for item in snapshot["capabilities"]
    }


def test_registry_exposes_native_tools_without_execution_authority() -> None:
    snapshot = build_capability_registry(
        settings=Settings(),
        historical_coverage=_coverage(),
    )
    capabilities = _by_key(snapshot)

    rsi = capabilities["feature.rsi_14"]
    assert rsi["definition"]["feature_family"] == "indicator"
    assert rsi["lifecycle"] == "verified"

    higher_low = capabilities["feature.higher_low"]
    assert (
        higher_low["definition"]["feature_family"]
        == "market_structure"
    )

    assert snapshot["authority"] == {
        "mode": "descriptive_only",
        "grants_paper_authority": False,
        "grants_live_authority": False,
    }
    assert "paper_available" not in str(snapshot)
    assert "live_available" not in str(snapshot)


def test_timeframes_distinguish_runtime_native_and_synthetic() -> None:
    snapshot = build_capability_registry(
        settings=Settings(),
        historical_coverage=_coverage(),
    )
    capabilities = _by_key(snapshot)

    fifteen = capabilities["timeframe.15m"]
    assert fifteen["availability"]["runtime_contexts"] == ["quant"]
    assert fifteen["availability"]["historical"]["mode"] == "native"

    thirty = capabilities["timeframe.30m"]
    assert thirty["availability"]["runtime_contexts"] == []
    assert thirty["definition"][
        "synthetic_source_interval_minutes"
    ] == 15
    assert thirty["availability"]["historical"]["mode"] == "synthetic"
    assert len(
        thirty["availability"]["historical"][
            "synthetic_source_coverage"
        ]
    ) == 2

    coverage_with_60m = [
        *_coverage(),
        {
            "exchange": "kraken",
            "symbol": "BTC/USD",
            "interval_minutes": 60,
            "start_at": "2020-01-01T00:00:00+00:00",
            "end_at": "2026-07-01T00:00:00+00:00",
            "candle_count": 500,
            "sources": ["kraken_ohlcvt_csv"],
        },
    ]
    with_three_hour = build_capability_registry(
        settings=Settings(),
        historical_coverage=coverage_with_60m,
    )
    three_hour = _by_key(with_three_hour)["timeframe.180m"]
    assert three_hour["definition"][
        "synthetic_source_interval_minutes"
    ] == 60
    assert three_hour["definition"]["synthesis"][
        "required_source_candles"
    ] == 3
    assert three_hour["availability"]["historical"]["mode"] == (
        "synthetic"
    )
    assert three_hour["availability"]["runtime_contexts"] == []
    assert three_hour["verification"][
        "synthetic_shared_runner_semantics"
    ] is True
    assert three_hour["verification"]["execution_authority"] is False

    four_hour = capabilities["timeframe.240m"]
    assert four_hour["availability"]["runtime_contexts"] == [
        "market_structure"
    ]


def test_disabled_external_source_is_described_not_enabled() -> None:
    snapshot = build_capability_registry(
        settings=Settings(
            market_event_feeds_enabled=False,
            alpha_vantage_api_key="",
        ),
        historical_coverage=[],
    )
    alpha = _by_key(snapshot)["data_source.alpha_vantage"]

    assert alpha["lifecycle"] == "implemented"
    assert alpha["availability"]["runtime_enabled"] is False
    assert alpha["availability"]["configured"] is False


def test_alpha_vantage_news_key_can_be_configured_while_runtime_disabled() -> None:
    snapshot = build_capability_registry(
        settings=Settings(
            market_event_feeds_enabled=True,
            alpha_vantage_api_key="configured-key",
            alpha_vantage_news_enabled=False,
        ),
        historical_coverage=[],
    )
    alpha = _by_key(snapshot)["data_source.alpha_vantage"]

    assert alpha["availability"]["configured"] is True
    assert alpha["availability"]["runtime_enabled"] is False


def test_gdelt_runtime_can_be_disabled_independently() -> None:
    snapshot = build_capability_registry(
        settings=Settings(
            market_event_feeds_enabled=True,
            gdelt_news_enabled=False,
        ),
        historical_coverage=[],
    )
    gdelt = _by_key(snapshot)["data_source.gdelt"]

    assert gdelt["availability"]["configured"] is True
    assert gdelt["availability"]["runtime_enabled"] is False


def test_verified_derived_feature_registry_entry_is_reused() -> None:
    row = {
        "feature_key": "close_above_previous_swing_high",
        "feature_version": "research-feature-registry-v1",
        "feature_kind": "derived",
        "status": "verified",
        "spec": {
            "mode": "derived_expression",
        },
        "verification": {
            "structural_valid": True,
            "auto_implementable": True,
        },
        "fingerprint": "feature-registry-fingerprint",
    }
    snapshot = build_capability_registry(
        settings=Settings(),
        feature_registry_entries=[row],
        historical_coverage=_coverage(),
    )
    capability = _by_key(snapshot)[
        "feature.close_above_previous_swing_high"
    ]

    assert capability["lifecycle"] == "verified"
    assert capability["definition"]["feature_kind"] == "derived"
    assert capability["availability"]["research_available"] is True
    assert capability["provenance"]["table"] == (
        "public.research_feature_registry"
    )


def test_non_native_collision_fails_closed() -> None:
    row = {
        "feature_key": "rsi_14",
        "feature_version": "research-feature-registry-v1",
        "feature_kind": "derived",
        "status": "verified",
        "spec": {},
        "verification": {},
        "fingerprint": "collision",
    }

    with pytest.raises(
        CapabilityRegistryConflictError,
        match="Feature registry collision",
    ):
        build_capability_registry(
            settings=Settings(),
            feature_registry_entries=[row],
            historical_coverage=_coverage(),
        )


def test_per_capability_fingerprint_limits_change_scope() -> None:
    original = build_capability_registry(
        settings=Settings(),
        historical_coverage=_coverage(),
    )
    changed_coverage = deepcopy(_coverage())
    changed_coverage[0]["candle_count"] = 1001

    changed = build_capability_registry(
        settings=Settings(),
        historical_coverage=changed_coverage,
    )

    original_fp = original["capability_fingerprints"]
    changed_fp = changed["capability_fingerprints"]

    assert (
        original_fp["timeframe.15m"]["fingerprint"]
        != changed_fp["timeframe.15m"]["fingerprint"]
    )
    assert (
        original_fp["feature.rsi_14"]["fingerprint"]
        == changed_fp["feature.rsi_14"]["fingerprint"]
    )
    assert (
        original["registry_fingerprint"]
        != changed["registry_fingerprint"]
    )


def test_native_feature_registry_row_enriches_instead_of_duplicates() -> None:
    row = {
        "feature_key": "rsi_14",
        "feature_version": "research-feature-registry-v1",
        "feature_kind": "native",
        "status": "verified",
        "spec": {
            "mode": "native_snapshot",
        },
        "verification": {
            "structural_valid": True,
        },
        "fingerprint": "native-registry-fingerprint",
    }
    snapshot = build_capability_registry(
        settings=Settings(),
        feature_registry_entries=[row],
        historical_coverage=_coverage(),
    )
    rsi = _by_key(snapshot)["feature.rsi_14"]

    assert rsi["provenance"]["feature_registry"][
        "fingerprint"
    ] == "native-registry-fingerprint"
    assert sum(
        item["capability_key"] == "feature.rsi_14"
        for item in snapshot["capabilities"]
    ) == 1


def test_declared_implementation_references_resolve() -> None:
    snapshot = build_capability_registry(
        settings=Settings(),
        historical_coverage=_coverage(),
    )

    checked = 0
    for capability in snapshot["capabilities"]:
        implementation = (
            capability.get("provenance", {}).get("implementation")
        )
        if not isinstance(implementation, dict):
            continue
        module_name = str(implementation.get("module") or "")
        symbol_path = str(implementation.get("symbol") or "")
        if not module_name or not symbol_path:
            continue

        target = import_module(module_name)
        for segment in symbol_path.split("."):
            target = getattr(target, segment)
        assert target is not None
        checked += 1

    assert checked > 10


def test_runtime_vwap_is_not_misreported_as_historical_archive_field() -> None:
    snapshot = build_capability_registry(
        settings=Settings(),
        historical_coverage=_coverage(),
    )
    vwap = _by_key(snapshot)["data_field.candle.vwap"]

    assert vwap["availability"]["runtime_market_candles"] is True
    assert vwap["availability"]["historical_archive"] is False
