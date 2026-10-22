"""Request bodies for the Strategy Advisor issue endpoints."""

from __future__ import annotations

from pydantic import BaseModel, Field


class AdvisorIssueDecisionRequest(BaseModel):
    """Approve or reject exactly one action plan of one issue.

    Both fingerprints must equal the issue's current evidence and current
    plan, or the decision is refused as stale.
    """

    action_fingerprint: str = Field(min_length=16, max_length=128)
    evidence_fingerprint: str = Field(min_length=16, max_length=128)
    reason: str = Field(default="", max_length=500)


class AdvisorIssueLinkPullRequest(BaseModel):
    pr_number: int = Field(gt=0, lt=10_000_000)


class AdvisorIssueReopenRequest(BaseModel):
    reason: str = Field(default="", max_length=500)
