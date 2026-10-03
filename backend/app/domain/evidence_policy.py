from __future__ import annotations

from datetime import datetime
from enum import StrEnum
from typing import Any
from uuid import UUID

from pydantic import BaseModel, Field


class EvidencePolicyStatus(StrEnum):
    NOT_ENOUGH_EVIDENCE = "NOT_ENOUGH_EVIDENCE"
    EVIDENCE_SUPPORTED = "EVIDENCE_SUPPORTED"
    DATA_QUALITY_BLOCKED = "DATA_QUALITY_BLOCKED"


class EvidencePolicyEvaluation(BaseModel):
    id: UUID
    created_at: datetime
    learning_analysis_run_id: UUID
    evidence_policy_version: str
    evidence_set_fingerprint: str
    status: EvidencePolicyStatus
    lineage: str | None = None
    strategy_version: str | None = None
    primary_symbol: str | None = None
    analysis_run_ids: list[UUID] = Field(default_factory=list)
    policy_snapshot: dict[str, Any] = Field(default_factory=dict)
    result_json: dict[str, Any] = Field(default_factory=dict)
