from __future__ import annotations

from datetime import datetime
from decimal import Decimal
from enum import StrEnum
from typing import Any
from uuid import UUID

from pydantic import BaseModel, Field


class ResearchExperimentStatus(StrEnum):
    RUNNING = "running"
    COMPLETED = "completed"
    FAILED = "failed"
    INTERRUPTED = "interrupted"


class ResearchExperimentType(StrEnum):
    WALK_FORWARD = "walk_forward"
    HISTORICAL_BACKTEST = "historical_backtest"
    STRATEGY_EXPERIMENT = "strategy_experiment"


class ResearchExperimentListItem(BaseModel):
    id: UUID
    candidate_id: UUID | None = None
    name: str
    experiment_type: ResearchExperimentType
    status: ResearchExperimentStatus
    symbol: str
    lineage: str
    strategy_type: str
    mode: str
    evaluation_start: datetime
    evaluation_end: datetime
    strategy_version: str | None = None
    window_count: int = 0
    summary: dict[str, Any] = Field(default_factory=dict)
    created_at: datetime
    completed_at: datetime | None = None
    # Human name of the candidate (strategy_candidates.full_name), set on
    # listings only; presentation metadata, lineage stays the identity.
    strategy_full_name: str | None = None
    strategy_last_name: str | None = None
    # Run numbers shown in Strategy Lab (migration 091); id stays the
    # technical identity. strategy_number is set on listings only.
    experiment_number: int | None = None
    strategy_number: int | None = None


class ResearchExperimentListResponse(BaseModel):
    experiments: list[ResearchExperimentListItem]


class ResearchExperimentDetail(ResearchExperimentListItem):
    train_days: int | None = None
    test_days: int | None = None
    purge_minutes: int | None = None
    embargo_days: int | None = None
    benchmark_interval_minutes: int | None = None
    benchmark_sma_lookback: int | None = None
    structure_cache_mode: str | None = None
    config_snapshot: dict[str, Any] = Field(default_factory=dict)
    error_metadata: dict[str, Any] = Field(default_factory=dict)
    started_at: datetime
    updated_at: datetime


class ResearchExperimentWindow(BaseModel):
    id: int
    experiment_id: UUID
    window_index: int
    train_start: datetime
    train_end: datetime
    test_start: datetime
    test_end: datetime
    embargo_end: datetime
    strategy_return_pct: Decimal | None = None
    max_drawdown_pct: Decimal | None = None
    trade_count: int
    wins: int
    losses: int
    win_rate_pct: Decimal | None = None
    profit_factor: Decimal | None = None
    buy_hold_return_pct: Decimal | None = None
    buy_hold_max_drawdown_pct: Decimal | None = None
    sma_return_pct: Decimal | None = None
    sma_max_drawdown_pct: Decimal | None = None
    strategy_minus_buy_hold_pct: Decimal | None = None
    strategy_minus_sma_pct: Decimal | None = None
    trend_regime: str | None = None
    volatility_regime: str | None = None
    realized_bar_volatility_pct: Decimal | None = None
    historical_structure_cache: dict[str, Any] = Field(default_factory=dict)
    regime_metadata: dict[str, Any] = Field(default_factory=dict)
    result: dict[str, Any] = Field(default_factory=dict)
    created_at: datetime
    updated_at: datetime


class ResearchExperimentWindowsResponse(BaseModel):
    experiment_id: UUID
    windows: list[ResearchExperimentWindow]


class ResearchExplainRequest(BaseModel):
    """Research Hub: explain one persisted experiment, or a given summary."""

    experiment_id: UUID | None = None
    summary: dict[str, Any] | None = None


class ResearchQueueAddRequest(BaseModel):
    """Research Hub "Starta test": a profile, nothing else.

    The profile owns timeframe, period (step 0) and cadence; the backend
    tests BTC/USD and ETH/USD together (``add_profile_tests``). ``symbol``
    is kept for older clients and queues that one symbol only.
    """

    profile: str = Field(min_length=1, max_length=64)
    symbol: str | None = Field(default=None, min_length=3, max_length=20)


class ResearchQueueVariantSymbolRequest(BaseModel):
    """Research Hub "Testa på <symbol>": queue an approved variant's batch
    on another standard symbol (``add_variant_symbol_test``)."""

    symbol: str = Field(min_length=3, max_length=20)


class ResearchHubCardRequest(BaseModel):
    """Research Hub: add one existing research experiment as a card."""

    experiment_id: UUID


class StrategyLabRejectRequest(BaseModel):
    """Strategy Lab "Reject": an optional reason for the audit trail."""

    reason: str | None = Field(default=None, max_length=500)


class CapabilityRepairApprovalRequest(BaseModel):
    """Capability Center "Godkänn AI-fix": approves exactly one plan.

    The three values must match the issue's current evidence and its
    current analysis plan, or the approval is refused as stale.
    """

    analysis_id: UUID
    plan_fingerprint: str
    evidence_fingerprint: str


class CapabilityPlanRejectRequest(BaseModel):
    analysis_id: UUID
    reason: str = ""


class CapabilityRepairRevokeRequest(BaseModel):
    reason: str = Field(default="", max_length=500)


class CapabilityRepairRunAuthorizeRequest(BaseModel):
    """The capability-repair workflow asks whether its run may start
    (``start``) or open its pull request (``publish``). Run id and attempt
    come from the verified GitHub OIDC token, not from this body."""

    job_id: UUID
    manifest_sha256: str = Field(pattern=r"^[0-9a-f]{64}$")
    phase: str = Field(pattern=r"^(start|publish)$")


class ChallengerPromotionRequest(BaseModel):
    """Strategy Lab "Befordra till Challenger": the operator's motivation and
    the evidence fingerprint of the preview they approved."""

    motivation: str = Field(min_length=10, max_length=2000)
    evidence_fingerprint: str = Field(min_length=64, max_length=64)
