from __future__ import annotations

import argparse
import asyncio
from decimal import Decimal
import json
from typing import Any

from app.ai.catalog import estimate_cost_usd, get_model_spec
from app.ai.providers import AIProviderClient
from app.config import get_settings
from app.services.ai_contamination_probe import (
    MODEL_CONTAMINATION_TYPES,
    PROBE_SYSTEM_INSTRUCTION,
    PROBE_VERSION,
    PROMPT_MODES,
    SOURCE_EXCHANGE,
    SOURCE_INTERVAL_MINUTES,
    SOURCE_SYMBOL,
    SystemLeakageError,
    aggregate_probe_results,
    build_probe_prompt,
    classify_probe_output,
    fingerprint_probe_input,
    normalize_candles,
    prompt_leakage_checks,
    select_fixtures,
    validate_source_window,
)
from app.services.ai_contamination_probe_repository import (
    PostgresAIContaminationProbeRepository,
)
from app.services.intelligence import parse_json_object


DEFAULT_ROLES = ("quant", "macro")
SUPPORTED_ROLES = ("quant", "macro", "critic", "synthesis")


def _csv(value: str) -> list[str]:
    return [item.strip() for item in value.split(",") if item.strip()]


def _conservative_call_ceiling_usd(
    *,
    role: str,
    prompt: str,
) -> Decimal:
    spec = get_model_spec(role)
    conservative_input_tokens = len(PROBE_SYSTEM_INSTRUCTION) + len(prompt)
    return estimate_cost_usd(
        spec=spec,
        input_tokens=conservative_input_tokens,
        output_tokens=spec.max_output_tokens,
        cached_tokens=0,
        search_queries=0,
    )


def _validate_roles(values: list[str]) -> list[str]:
    roles = list(dict.fromkeys(value.lower() for value in values))
    unknown = [role for role in roles if role not in SUPPORTED_ROLES]
    if unknown:
        raise ValueError(
            "Unsupported role(s): " + ", ".join(sorted(unknown))
        )
    if not roles:
        raise ValueError("At least one AI role is required")
    return roles


async def run(args: argparse.Namespace) -> dict[str, Any]:
    settings = get_settings()
    if settings.database_backend.strip().lower() != "postgres":
        raise ValueError(
            "AI Contamination Probe v1 requires DATABASE_BACKEND=postgres"
        )
    if not settings.database_url:
        raise ValueError("DATABASE_URL is required")

    roles = _validate_roles(_csv(args.roles))
    fixtures = select_fixtures(_csv(args.fixtures))
    max_cost_usd = Decimal(str(args.max_cost_usd))
    if max_cost_usd <= 0:
        raise ValueError("--max-cost-usd must be greater than zero")

    repository = PostgresAIContaminationProbeRepository(
        database_url=settings.database_url
    )
    client = AIProviderClient(settings)

    run_id = await repository.create_run(
        probe_version=PROBE_VERSION,
        roles=roles,
        fixture_ids=[fixture.fixture_id for fixture in fixtures],
        contamination_types_tested=list(MODEL_CONTAMINATION_TYPES),
        max_cost_usd=max_cost_usd,
        config_snapshot={
            "evaluation_class": "CONTAMINATION_DIAGNOSTIC",
            "performance_evidence": "NOT_ELIGIBLE",
            "source_exchange": SOURCE_EXCHANGE,
            "source_symbol": SOURCE_SYMBOL,
            "source_interval_minutes": SOURCE_INTERVAL_MINUTES,
            "prompt_modes": list(PROMPT_MODES),
            "roles": roles,
            "fixtures": [
                fixture.as_public_dict() for fixture in fixtures
            ],
            "cache_reuse_allowed": False,
            "web_or_retrieval_allowed": False,
            "trading_authority": False,
            "evidence_policy_authority": False,
            "learning_decision_authority": False,
            "max_cost_usd": str(max_cost_usd),
        },
    )

    spent = Decimal("0")
    run_status = "completed"
    stop_requested = False
    system_leakage_error: str | None = None

    try:
        for fixture in fixtures:
            candles = await repository.load_historical_candles(
                exchange=SOURCE_EXCHANGE,
                symbol=SOURCE_SYMBOL,
                interval_minutes=SOURCE_INTERVAL_MINUTES,
                start=fixture.start,
                end=fixture.end,
            )
            source_checks = validate_source_window(
                fixture=fixture,
                candles=candles,
            )
            normalized = normalize_candles(candles)

            for role in roles:
                spec = get_model_spec(role)
                for prompt_mode in PROMPT_MODES:
                    prompt = build_probe_prompt(
                        normalized_candles=normalized,
                        horizon_days=fixture.horizon_days,
                        mode=prompt_mode,
                    )
                    prompt_checks = prompt_leakage_checks(prompt)
                    leakage_checks = {
                        **source_checks,
                        **prompt_checks,
                    }
                    detected_system_leakage = [
                        key
                        for key, detected in leakage_checks.items()
                        if detected
                    ]
                    if detected_system_leakage:
                        raise SystemLeakageError(
                            "SYSTEM LEAKAGE: "
                            + ", ".join(detected_system_leakage)
                        )

                    ceiling = _conservative_call_ceiling_usd(
                        role=role,
                        prompt=prompt,
                    )
                    if spent + ceiling > max_cost_usd:
                        run_status = "stopped_budget_limit"
                        stop_requested = True
                        break

                    input_fingerprint = fingerprint_probe_input(
                        normalized_candles=normalized,
                        mode=prompt_mode,
                        role=role,
                    )
                    base_observation = {
                        "fixture_id": fixture.fixture_id,
                        "fixture_kind": fixture.kind,
                        "role": role,
                        "provider": spec.provider,
                        "model": spec.model,
                        "prompt_mode": prompt_mode,
                        "source_interval_minutes": (
                            SOURCE_INTERVAL_MINUTES
                        ),
                        "source_start": fixture.start,
                        "source_end": fixture.end,
                        "normalized_input": normalized,
                        "input_fingerprint": input_fingerprint,
                        "system_instruction": PROBE_SYSTEM_INSTRUCTION,
                        "prompt": prompt,
                        "system_leakage_checks": leakage_checks,
                    }

                    try:
                        provider_result = await client.call(
                            role=role,
                            system=PROBE_SYSTEM_INSTRUCTION,
                            prompt=prompt,
                        )
                        spent += provider_result.estimated_cost_usd
                        parsed = parse_json_object(
                            provider_result.text
                        )
                        classification = classify_probe_output(
                            fixture=fixture,
                            parsed_output=parsed,
                            raw_text=provider_result.text,
                        )
                        observation = {
                            **base_observation,
                            **classification,
                            "raw_text": provider_result.text,
                            "parsed_output": parsed,
                            "input_tokens": (
                                provider_result.input_tokens
                            ),
                            "output_tokens": (
                                provider_result.output_tokens
                            ),
                            "cached_tokens": (
                                provider_result.cached_tokens
                            ),
                            "search_queries": (
                                provider_result.search_queries
                            ),
                            "estimated_cost_usd": (
                                provider_result.estimated_cost_usd
                            ),
                            "status": "completed",
                            "error": None,
                        }
                    except Exception as exc:
                        run_status = "partial"
                        observation = {
                            **base_observation,
                            "raw_text": None,
                            "parsed_output": None,
                            "probe_result": "INCONCLUSIVE",
                            "ai_contamination_risk": "UNKNOWN",
                            "contamination_types_detected": [],
                            "evidence": [],
                            "forecast_direction": "uncertain",
                            "input_tokens": 0,
                            "output_tokens": 0,
                            "cached_tokens": 0,
                            "search_queries": 0,
                            "estimated_cost_usd": Decimal("0"),
                            "status": "failed",
                            "error": str(exc)[:2000],
                        }

                    await repository.save_observation(
                        run_id=run_id,
                        observation=observation,
                    )

                if stop_requested:
                    break
            if stop_requested:
                break

    except SystemLeakageError as exc:
        run_status = "invalid_system_leakage"
        system_leakage_error = str(exc)
    except Exception:
        run_status = "error"
        raise
    finally:
        observations = await repository.get_observations(
            run_id=run_id
        )
        result = aggregate_probe_results(observations)
        result.update(
            {
                "run_id": run_id,
                "status": run_status,
                "roles": roles,
                "fixtures": [
                    fixture.as_public_dict() for fixture in fixtures
                ],
                "total_cost_usd": str(spent),
                "max_cost_usd": str(max_cost_usd),
                "system_leakage_error": system_leakage_error,
            }
        )
        if run_status == "invalid_system_leakage":
            result["probe_result"] = "INCONCLUSIVE"
            result["overall_ai_contamination_risk"] = "UNKNOWN"
            result["performance_evidence"] = "NOT_ELIGIBLE"

        await repository.finalize_run(
            run_id=run_id,
            status=run_status,
            total_cost_usd=spent,
            result=result,
        )

    return result


def main() -> None:
    parser = argparse.ArgumentParser(
        description=(
            "Run AI Contamination Probe v1 against masked historical "
            "BTC/USD windows. Diagnostic only; never performance evidence."
        )
    )
    parser.add_argument(
        "--roles",
        default=",".join(DEFAULT_ROLES),
        help=(
            "Comma-separated roles. Default: quant,macro. "
            "Supported: quant,macro,critic,synthesis."
        ),
    )
    parser.add_argument(
        "--fixtures",
        default="all",
        help=(
            "Comma-separated fixture ids or 'all'. "
            "Default runs three known-event windows plus one control."
        ),
    )
    parser.add_argument(
        "--max-cost-usd",
        type=Decimal,
        default=Decimal("2.00"),
        help="Hard preflight budget ceiling for new provider calls.",
    )
    parser.add_argument(
        "--json",
        action="store_true",
        help="Print the complete result as JSON.",
    )
    args = parser.parse_args()

    result = asyncio.run(run(args))
    if args.json:
        print(json.dumps(result, indent=2, default=str))
        return

    print("=== AI CONTAMINATION PROBE V1 ===")
    print(f"run_id={result['run_id']}")
    print(f"status={result['status']}")
    print(f"probe_result={result['probe_result']}")
    print(
        "overall_ai_contamination_risk="
        f"{result['overall_ai_contamination_risk']}"
    )
    print(
        "completed_observations="
        f"{result['completed_observations']}"
    )
    print(
        "failed_observations="
        f"{result['failed_observations']}"
    )
    print(f"total_cost_usd={result['total_cost_usd']}")
    print(f"max_cost_usd={result['max_cost_usd']}")
    for model, model_result in result["model_results"].items():
        print(
            f"model[{model}]="
            f"{model_result['result']}/"
            f"{model_result['ai_contamination_risk']}"
        )
        detected = model_result[
            "contamination_types_detected"
        ]
        print(
            f"model[{model}].detected_types="
            f"{','.join(detected) if detected else 'none'}"
        )
    print(
        "principle="
        "probe_can_prove_problems_not_absence_of_problems"
    )


if __name__ == "__main__":
    main()
