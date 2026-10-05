from __future__ import annotations

from datetime import datetime
from enum import StrEnum
from typing import Any
from uuid import UUID

from pydantic import BaseModel, Field


class ChallengerStatus(StrEnum):
    DRAFT = "draft"
    VALIDATING = "validating"
    VALIDATED = "validated"
    ELIGIBLE = "eligible"
    SHADOW = "shadow"
    SHADOW_COMPLETED = "shadow_completed"
    DEFERRED = "deferred"
    INVALIDATED = "invalidated"
    REJECTED = "rejected"
    PROMOTED = "promoted"
    ARCHIVED = "archived"


class ChallengerListItem(BaseModel):
    id: UUID
    created_at: datetime
    source_kind: str
    lineage: str
    strategy_version: str
    strategy_type: str
    parent_champion_version: str | None = None
    current_status: ChallengerStatus
    latest_event_at: datetime | None = None
    linked_experiment_count: int = 0
    shadow_run_count: int = 0


class ChallengerListResponse(BaseModel):
    challengers: list[ChallengerListItem]


class ChallengerEvent(BaseModel):
    id: int
    challenger_id: UUID
    event_type: str
    reason_code: str | None = None
    reason_details: dict[str, Any] = Field(default_factory=dict)
    source: str
    source_ref: dict[str, Any] = Field(default_factory=dict)
    created_at: datetime


class ChallengerExperimentLink(BaseModel):
    research_experiment_id: UUID
    name: str
    experiment_type: str
    status: str
    symbol: str
    lineage: str
    strategy_version: str | None = None
    purpose: str
    provenance: dict[str, Any] = Field(default_factory=dict)
    created_at: datetime


class PaperShadowResult(BaseModel):
    id: int
    evaluator_version: str
    observation_start: datetime | None = None
    observation_end: datetime | None = None
    champion_metrics: dict[str, Any] = Field(default_factory=dict)
    challenger_metrics: dict[str, Any] = Field(default_factory=dict)
    comparison_metrics: dict[str, Any] = Field(default_factory=dict)
    provenance: dict[str, Any] = Field(default_factory=dict)
    created_at: datetime


class PaperShadowRun(BaseModel):
    id: UUID
    challenger_id: UUID
    created_at: datetime
    execution_authority: bool
    champion_strategy_version: str
    challenger_strategy_version: str
    current_status: str
    latest_event_at: datetime | None = None
    observation_count: int = 0
    config_snapshot: dict[str, Any] = Field(default_factory=dict)
    provenance: dict[str, Any] = Field(default_factory=dict)
    latest_result: PaperShadowResult | None = None


class PromotionGateDecision(BaseModel):
    id: int
    paper_shadow_run_id: UUID
    shadow_result_id: int
    challenger_id: UUID
    champion_strategy_version_id: UUID
    challenger_strategy_version_id: UUID
    promotion_evidence_snapshot_id: int | None = None
    evaluation_sequence_number: int = 1
    previous_evaluation_id: int | None = None
    policy_version: str
    policy_fingerprint: str
    evidence_fingerprint: str
    decision: str
    reason_code: str
    primary_reason_code: str | None = None
    reason_codes: list[str] = Field(default_factory=list)
    reason_details: dict[str, Any] = Field(default_factory=dict)
    next_evaluation_condition: dict[str, Any] = Field(
        default_factory=dict
    )
    execution_authority: bool
    policy_snapshot: dict[str, Any] = Field(default_factory=dict)
    metrics_snapshot: dict[str, Any] = Field(default_factory=dict)
    provenance: dict[str, Any] = Field(default_factory=dict)
    created_at: datetime


class ChallengerDetail(ChallengerListItem):
    strategy_version_id: UUID
    parent_champion_version_id: UUID | None = None
    source_candidate_id: UUID | None = None
    source_learning_analysis_run_id: UUID | None = None
    config_snapshot: dict[str, Any] = Field(default_factory=dict)
    hypothesis: dict[str, Any] = Field(default_factory=dict)
    provenance: dict[str, Any] = Field(default_factory=dict)
    events: list[ChallengerEvent] = Field(default_factory=list)
    research_experiments: list[ChallengerExperimentLink] = Field(
        default_factory=list
    )
    paper_shadow_runs: list[PaperShadowRun] = Field(default_factory=list)
    promotion_gate_decisions: list[PromotionGateDecision] = Field(
        default_factory=list
    )


class ChampionHistoryItem(BaseModel):
    id: int
    action: str
    strategy_version_id: UUID
    strategy_version: str
    lineage: str
    previous_champion_version_id: UUID | None = None
    previous_champion_version: str | None = None
    challenger_id: UUID | None = None
    reason_code: str | None = None
    reason_details: dict[str, Any] = Field(default_factory=dict)
    provenance: dict[str, Any] = Field(default_factory=dict)
    created_at: datetime


class ChampionHistoryResponse(BaseModel):
    history: list[ChampionHistoryItem]
