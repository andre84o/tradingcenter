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


class HistoricalValidationPreflightStatus(StrEnum):
    NOT_READY = "NOT_READY"
    READY_WITH_WARNINGS = "READY_WITH_WARNINGS"
    READY = "READY"


class HistoricalValidationPreflightSeverity(StrEnum):
    BLOCKING = "blocking"
    WARNING = "warning"
    INFO = "info"


class HistoricalValidationPreflightCheck(BaseModel):
    code: str
    ok: bool
    severity: HistoricalValidationPreflightSeverity
    message: str


class HistoricalValidationPreflightIssue(BaseModel):
    code: str
    severity: HistoricalValidationPreflightSeverity
    message: str
    affects: str


class HistoricalValidationFeatureCoverage(BaseModel):
    name: str
    available: int
    missing: int
    total: int
    coverage_pct: float | None = None
    severity: HistoricalValidationPreflightSeverity
    affects: str


class HistoricalValidationPreflightMetrics(BaseModel):
    windows_read: int = 0
    trade_records_seen: int = 0
    trade_records_normalized: int = 0
    trade_records_skipped: int = 0
    winner_count: int = 0
    loser_count: int = 0
    flat_count: int = 0


class HistoricalValidationPreflightResponse(BaseModel):
    preflight_version: str
    status: HistoricalValidationPreflightStatus
    can_run: bool
    research_experiment_id: UUID | None = None
    research_experiment_status: str
    existing_run_id: UUID | None = None
    analyzer_version: str
    analysis_policy_version: str
    feature_registry_version: str
    metrics: HistoricalValidationPreflightMetrics
    core_checks: list[HistoricalValidationPreflightCheck]
    issues: list[HistoricalValidationPreflightIssue]
    feature_coverage: list[HistoricalValidationFeatureCoverage]
