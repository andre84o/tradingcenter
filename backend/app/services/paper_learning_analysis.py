from __future__ import annotations

from datetime import date, datetime
from decimal import Decimal
from hashlib import sha256
import json
from typing import Any
from uuid import UUID

from app.services.learning_analyzer import (
    ANALYSIS_POLICY_VERSION,
    ANALYZER_VERSION,
    FEATURE_REGISTRY_VERSION,
    analyze_learning_observations,
)


AUTO_PAPER_ANALYSIS_VERSION = "paper-auto-analysis-v1"


def _json_default(value: Any) -> str:
    if isinstance(value, (datetime, date)):
        return value.isoformat()
    if isinstance(value, (Decimal, UUID)):
        return str(value)
    raise TypeError(
        f"Unsupported paper analysis fingerprint value: {type(value)!r}"
    )


def paper_analysis_dataset_fingerprint(
    observations: list[dict[str, Any]],
) -> str:
    rows = [dict(item) for item in observations]
    rows.sort(
        key=lambda item: (
            str(item.get("closed_at") or ""),
            str(item.get("id") or ""),
        )
    )
    payload = json.dumps(
        rows,
        sort_keys=True,
        separators=(",", ":"),
        default=_json_default,
    )
    return sha256(payload.encode("utf-8")).hexdigest()


async def run_auto_paper_learning_analyses(
    *,
    repository: Any,
) -> dict[str, int]:
    created = 0
    reused = 0
    skipped = 0
    errors = 0

    targets = await repository.get_paper_analysis_targets()
    for target in targets:
        lineage = str(target.get("lineage") or "").strip()
        symbol = str(target.get("symbol") or "").strip()
        if not lineage or not symbol:
            skipped += 1
            continue

        try:
            observations = await repository.get_paper_observations(
                lineage=lineage,
                symbol=symbol,
            )
            if not observations:
                skipped += 1
                continue

            dataset_fingerprint = paper_analysis_dataset_fingerprint(
                observations
            )
            existing_run_id = (
                await repository.get_paper_analysis_run_by_dataset(
                    lineage=lineage,
                    symbol=symbol,
                    analyzer_version=ANALYZER_VERSION,
                    analysis_policy_version=ANALYSIS_POLICY_VERSION,
                    feature_registry_version=FEATURE_REGISTRY_VERSION,
                    dataset_fingerprint=dataset_fingerprint,
                )
            )
            if existing_run_id is not None:
                reused += 1
                continue

            result = analyze_learning_observations(
                observations,
                data_source="paper",
                lineage=lineage,
                symbol=symbol,
            )
            result["runtime_automation"] = {
                "version": AUTO_PAPER_ANALYSIS_VERSION,
                "trigger": "learning_worker",
                "dataset_fingerprint": dataset_fingerprint,
                "candidate_creation_allowed": False,
                "historical_validation_allowed": False,
                "paper_mutation_allowed": False,
                "risk_guard_mutation_allowed": False,
                "live_authority": False,
            }

            _, was_created = await repository.save_analysis_run_with_status(
                result=result,
                dataset_fingerprint=dataset_fingerprint,
                config_snapshot={
                    "automation_version": AUTO_PAPER_ANALYSIS_VERSION,
                    "trigger": "learning_worker",
                    "dataset_fingerprint": dataset_fingerprint,
                    "candidate_creation": "disabled",
                    "historical_validation": "disabled",
                    "execution_authority": "none",
                },
            )
            if was_created:
                created += 1
            else:
                reused += 1
        except Exception as exc:
            errors += 1
            print(
                "[learning] auto_paper_analysis_error="
                f"{type(exc).__name__}: {exc} "
                f"lineage={lineage} symbol={symbol}",
                flush=True,
            )

    return {
        "created": created,
        "reused": reused,
        "skipped": skipped,
        "errors": errors,
    }
