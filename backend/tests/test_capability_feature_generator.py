import asyncio
import os
import pytest

from app.services.capability_approval import (
    build_capability_approval_request,
)
from app.services.capability_feature_generator import (
    CAPABILITY_FEATURE_GENERATOR_VERSION,
    CapabilityFeatureGeneratorError,
    build_capability_feature_generation,
)
from app.services.capability_operationalization import (
    CAPABILITY_OPERATIONALIZATION_POLICY_VERSION,
)
from app.services.research_feature_builder import (
    FEATURE_REGISTRY_VERSION,
    verify_feature_spec,
)
from app.services.research_repository import PostgresResearchRepository


DATABASE_URL = os.getenv("TEST_DATABASE_URL")


CANDIDATE_ID = "11111111-1111-4111-8111-111111111111"
SOURCE_ID = "22222222-2222-4222-8222-222222222222"
SOURCE_REGISTRY_FINGERPRINT = "a" * 64


def _raw_spec() -> dict:
    return {
        "feature_key": "close_above_vwap",
        "mode": "derived_expression",
        "value_type": "boolean",
        "primitive_features": [
            "candle_close",
            "vwap_20",
        ],
        "expression": {
            "op": "gt",
            "args": [
                {"field": "candle_close"},
                {"field": "vwap_20"},
            ],
        },
        "required_context": [],
        "rationale": "Deterministic close-vs-VWAP relation.",
        "limitations": [],
    }


def _auto_build_decision() -> dict:
    verified = verify_feature_spec(_raw_spec())
    return {
        "decision_fingerprint": "d" * 64,
        "decision_version": (
            "capability-operationalization-decision-v1"
        ),
        "policy_version": (
            CAPABILITY_OPERATIONALIZATION_POLICY_VERSION
        ),
        "candidate_id": CANDIDATE_ID,
        "source_id": SOURCE_ID,
        "feature_key": "close_above_vwap",
        "normalized_feature_key": "close_above_vwap",
        "gap_domain": "external_gap",
        "gap_code": "CAPABILITY_MISSING",
        "build_disposition": "AUTO_BUILDABLE",
        "next_action": "GENERATE_RESEARCH_FEATURE",
        "dependency_class": "EXISTING_PRIMITIVES",
        "approval_class": "AUTO_ELIGIBLE",
        "auto_build_eligible": True,
        "operator_required": False,
        "observation_fingerprint": "o" * 64,
        "registry_fingerprint": "r" * 64,
        "capability_ir": {
            "missing_requirements": [
                {
                    "role": "target",
                    "requirement_key": "feature.close_above_vwap",
                    "resolution": {
                        "capability": {
                            "capability_key": (
                                "feature.close_above_vwap"
                            ),
                            "capability_version": FEATURE_REGISTRY_VERSION,
                            "capability_type": "feature",
                            "lifecycle": "proposed",
                            "definition": {
                                "feature_key": "close_above_vwap",
                                "feature_family": "research_feature",
                                "feature_kind": "proposed",
                                "feature_spec": verified,
                                "research_rule_compatible": True,
                            },
                            "availability": {
                                "research_available": False,
                            },
                            "provenance": {
                                "provider": (
                                    "research_feature_registry_provider"
                                ),
                                "source_fingerprint": (
                                    SOURCE_REGISTRY_FINGERPRINT
                                ),
                            },
                            "verification": {
                                **verified["verification"],
                                "registry_status": "proposed",
                                "registry_grants_execution_authority": False,
                            },
                        }
                    },
                }
            ]
        },
        "authority": {
            "policy_decision_generation": True,
            "proposal_generation": False,
            "capability_building": False,
            "strategy_mutation": False,
            "risk_guard_mutation": False,
            "paper": False,
            "live": False,
        },
    }


def _auto_approved_request() -> dict:
    return build_capability_approval_request(
        _auto_build_decision()
    )


def test_b3_generates_verified_research_only_registry_entry() -> None:
    generation = build_capability_feature_generation(
        _auto_approved_request()
    )

    assert generation["status"] == "GENERATED_VERIFIED"
    assert generation["generator_version"] == (
        CAPABILITY_FEATURE_GENERATOR_VERSION
    )
    assert generation["feature_key"] == "close_above_vwap"
    assert generation["registry_entry"]["status"] == "verified"
    assert generation["registry_entry"]["feature_kind"] == "derived"
    assert generation["verification"]["auto_implementable"] is True
    assert generation["authority"]["candidate_mutation"] is False
    assert generation["authority"]["automatic_validation"] is False
    assert generation["authority"]["paper"] is False
    assert generation["authority"]["live"] is False


def test_b3_rejects_operator_approved_non_generator_request() -> None:
    request = _auto_approved_request()
    request["status"] = "OPERATOR_APPROVED"
    request["approval_mode"] = "OPERATOR"
    request["generator_eligible"] = False

    with pytest.raises(
        CapabilityFeatureGeneratorError,
        match="AUTO_APPROVED",
    ):
        build_capability_feature_generation(request)


def test_b3_reverifies_spec_instead_of_trusting_stored_flags() -> None:
    request = _auto_approved_request()
    target = request["decision_snapshot"]["capability_ir"][
        "missing_requirements"
    ][0]["resolution"]["capability"]
    target["definition"]["feature_spec"]["primitive_features"] = [
        "candle_close",
        "invented_field",
    ]

    with pytest.raises(
        CapabilityFeatureGeneratorError,
        match="Current Feature Engine",
    ):
        build_capability_feature_generation(request)


def test_b3_rejects_unresolved_required_context() -> None:
    request = _auto_approved_request()
    target = request["decision_snapshot"]["capability_ir"][
        "missing_requirements"
    ][0]["resolution"]["capability"]
    target["definition"]["feature_spec"]["required_context"] = [
        "operator interpretation"
    ]

    with pytest.raises(
        CapabilityFeatureGeneratorError,
        match="required context",
    ):
        build_capability_feature_generation(request)


def test_b3_rejects_feature_identity_mismatch() -> None:
    request = _auto_approved_request()
    request["normalized_feature_key"] = "different_feature"

    with pytest.raises(
        CapabilityFeatureGeneratorError,
        match="Feature key mismatch",
    ):
        build_capability_feature_generation(request)


@pytest.mark.skipif(
    not DATABASE_URL,
    reason="TEST_DATABASE_URL is not configured",
)
def test_b3_postgres_generation_is_atomic_and_idempotent() -> None:
    asyncio.run(_exercise_postgres_generation())


async def _exercise_postgres_generation() -> None:
    assert DATABASE_URL is not None
    repository = PostgresResearchRepository(
        database_url=DATABASE_URL
    )
    request = _auto_approved_request()

    verified = verify_feature_spec(_raw_spec())
    await repository.sync_feature_registry(
        entries=[
            {
                "feature_key": "close_above_vwap",
                "feature_version": FEATURE_REGISTRY_VERSION,
                "feature_kind": "proposed",
                "status": "proposed",
                "spec": verified,
                "verification": verified["verification"],
                "fingerprint": SOURCE_REGISTRY_FINGERPRINT,
            }
        ]
    )
    await repository.save_capability_approval_requests(
        requests=[request]
    )

    generation = build_capability_feature_generation(
        request
    )
    await repository.save_generated_research_features(
        generations=[generation]
    )
    await repository.save_generated_research_features(
        generations=[generation]
    )

    persisted = await repository.get_capability_feature_generation(
        generation_fingerprint=(
            generation["generation_fingerprint"]
        )
    )
    assert persisted is not None
    assert persisted["feature_key"] == "close_above_vwap"
    assert persisted["status"] == "GENERATED_VERIFIED"
    assert persisted["research_only"] is True
    assert persisted["execution_authority"] is False

    registry = await repository.list_feature_registry()
    row = next(
        item
        for item in registry
        if item["feature_key"] == "close_above_vwap"
        and item["feature_version"] == FEATURE_REGISTRY_VERSION
    )
    assert row["status"] == "verified"
    assert row["feature_kind"] == "derived"
    assert row["fingerprint"] == (
        generation["generated_registry_fingerprint"]
    )


@pytest.mark.skipif(
    not DATABASE_URL,
    reason="TEST_DATABASE_URL is not configured",
)
def test_b3_postgres_rejects_stale_registry_source() -> None:
    asyncio.run(_exercise_stale_registry_source())


async def _exercise_stale_registry_source() -> None:
    assert DATABASE_URL is not None
    repository = PostgresResearchRepository(
        database_url=DATABASE_URL
    )
    decision = _auto_build_decision()
    decision["decision_fingerprint"] = "f" * 64
    decision["candidate_id"] = (
        "33333333-3333-4333-8333-333333333333"
    )
    decision["feature_key"] = "close_above_vwap_stale"
    decision["normalized_feature_key"] = "close_above_vwap_stale"
    target = decision["capability_ir"][
        "missing_requirements"
    ][0]["resolution"]["capability"]
    target["definition"]["feature_key"] = "close_above_vwap_stale"
    target["definition"]["feature_spec"]["feature_key"] = (
        "close_above_vwap_stale"
    )
    target["capability_key"] = "feature.close_above_vwap_stale"
    request = build_capability_approval_request(decision)

    verified = verify_feature_spec(
        {
            **_raw_spec(),
            "feature_key": "close_above_vwap_stale",
        }
    )
    await repository.sync_feature_registry(
        entries=[
            {
                "feature_key": "close_above_vwap_stale",
                "feature_version": FEATURE_REGISTRY_VERSION,
                "feature_kind": "proposed",
                "status": "proposed",
                "spec": {
                    **verified,
                    "feature_key": "close_above_vwap_stale",
                },
                "verification": verified["verification"],
                "fingerprint": "b" * 64,
            }
        ]
    )

    await repository.save_capability_approval_requests(
        requests=[request]
    )
    generation = build_capability_feature_generation(request)

    with pytest.raises(
        Exception,
        match="stale",
    ):
        await repository.save_generated_research_features(
            generations=[generation]
        )



def test_b3_rejects_tampered_b2_request_fingerprint() -> None:
    request = _auto_approved_request()
    request["request_fingerprint"] = "0" * 64

    with pytest.raises(
        CapabilityFeatureGeneratorError,
        match="request fingerprint",
    ):
        build_capability_feature_generation(request)
