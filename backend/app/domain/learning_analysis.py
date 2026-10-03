from __future__ import annotations

from datetime import datetime
from decimal import Decimal
from enum import StrEnum
from typing import Any
from uuid import UUID

from pydantic import BaseModel, Field


class LearningAnalysisDataSource(StrEnum):
    HISTORICAL_DISCOVERY = "historical_discovery"
    HISTORICAL_VALIDATION = "historical_validation"
    PAPER = "paper"


class LearningEvidenceQuality(StrEnum):
    INSUFFICIENT = "insufficient"
    WEAK = "weak"
    MEDIUM = "medium"
    STRONG = "strong"


class LearningAnalysisListItem(BaseModel):
    id: UUID
    created_at: datetime
    analyzer_version: str
    analysis_policy_version: str
    feature_registry_version: str
    strategy_version: str
    data_source: LearningAnalysisDataSource
    lineage: str | None = None
    symbol: str | None = None
    observation_start: datetime | None = None
    observation_end: datetime | None = None
    sample_size: int
    features_tested: int
    comparisons_performed: int
    multiple_comparisons_method: str
    evidence_quality: LearningEvidenceQuality
    research_experiment_id: UUID | None = None
    research_experiment_name: str | None = None
    research_experiment_status: str | None = None
    winner_count: int = 0
    loser_count: int = 0
    flat_count: int = 0
    windows_observed: int = 0


class LearningAnalysisListResponse(BaseModel):
    analyses: list[LearningAnalysisListItem]


class LearningAnalysisDetail(LearningAnalysisListItem):
    config_snapshot: dict[str, Any] = Field(default_factory=dict)
    result_json: dict[str, Any] = Field(default_factory=dict)


class LearningAnalysisFinding(BaseModel):
    id: int
    run_id: UUID
    feature_name: str
    status: str
    winner_samples: int
    loser_samples: int
    winner_mean: Decimal | None = None
    loser_mean: Decimal | None = None
    effect_size: Decimal | None = None
    direction: str | None = None
    direction_consistency: Decimal | None = None
    partitions_observed: int
    result_json: dict[str, Any] = Field(default_factory=dict)


class LearningAnalysisFindingsResponse(BaseModel):
    run_id: UUID
    findings: list[LearningAnalysisFinding]
