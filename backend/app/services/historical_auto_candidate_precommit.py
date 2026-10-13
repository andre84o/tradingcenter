"""Deterministic, research-only auto precommit for retrospective hypotheses.

Selection is PRECOMMITTED, not optimized on the known failed regime:
always try one stricter entry threshold using the pre-existing canonical
registry step. This is one falsifiable *question*, not an assertion of profit.
Old discovery windows may never confirm it, and no experiment is queued.
"""
from __future__ import annotations

from decimal import Decimal, InvalidOperation
from typing import Any

from app.services.historical_candidate_precommit import (
    HistoricalCandidatePrecommitBlocked,
    build_historical_candidate_precommit,
    verify_persisted_precommit,
)
from app.services.historical_research_discovery import DISCOVERY_VERSION
from app.services.strategy_baseline import get_strategy_baseline
from app.services.strategy_parameter_registry import autonomous_sweep_policy


AUTO_SELECTION_POLICY_VERSION = "conservative-entry-threshold-v1"
MAX_AUTO_PRECOMMITS_PER_24H = 2
MAX_HYPOTHESES_PER_CYCLE = 10
PARAMETER = "entry_threshold"
DIRECTION = "increase"


def propose_bounded_auto_candidate(*, hypothesis: dict[str, Any]) -> dict[str, Any]:
    """One predetermined seed parameter, independent of old regime returns.

    This policy intentionally uses no historical regime to select a child
    value or optimize a threshold. The direction is a prospective conjecture:
    stricter entry *might* reduce losing trades but may also remove winners.
    """
    evidence = hypothesis.get("evidence")
    proposal = hypothesis.get("proposal")
    if (
        not isinstance(evidence, dict)
        or not isinstance(proposal, dict)
        or evidence.get("version") != DISCOVERY_VERSION
        or evidence.get("source_reuse_as_holdout_prohibited") is not True
        or evidence.get("retrospective_regime_labels_only") is not True
        or proposal.get("status") != "unvalidated_research_hypothesis"
        or proposal.get("no_hindsight_regime_filter") is not True
        or proposal.get("no_automatic_backtest") is not True
        or proposal.get("precommitted_signal_required") is not True
        or proposal.get("execution_authority") is not False
        or proposal.get("paper_authority") is not False
        or proposal.get("live_authority") is not False
        or hypothesis.get("strategy_type") != "weighted_signal_v1"
        or hypothesis.get("hypothesis_kind") != "retrospective_regime_underperformance"
    ):
        raise HistoricalCandidatePrecommitBlocked("auto_hypothesis_not_policy_qualified")

    regime = evidence.get("selected_regime")
    if (
        not isinstance(regime, dict)
        or regime.get("trend") not in {"bull", "bear", "range"}
        or regime.get("volatility") not in {"high", "normal"}
        or type(regime.get("windows")) is not int
        or regime["windows"] < 2
        or type(regime.get("trade_count")) is not int
        or regime["trade_count"] < 5
        or regime.get("profitable_windows") != 0
        or type(evidence.get("source_window_count")) is not int
        or evidence["source_window_count"] < 20
    ):
        raise HistoricalCandidatePrecommitBlocked("auto_source_regime_evidence_insufficient")

    try:
        mean_return = Decimal(str(regime.get("mean_return_pct")))
    except (InvalidOperation, ValueError, TypeError) as exc:
        raise HistoricalCandidatePrecommitBlocked("auto_regime_return_invalid") from exc
    if not mean_return.is_finite() or mean_return >= 0:
        raise HistoricalCandidatePrecommitBlocked("auto_regime_not_negative")

    baseline = get_strategy_baseline(str(hypothesis.get("lineage") or ""))
    if (
        baseline is None
        or baseline.source != "seed"
        or baseline.strategy_type != hypothesis["strategy_type"]
    ):
        raise HistoricalCandidatePrecommitBlocked("auto_no_reconstructable_seed_parent")
    policy = autonomous_sweep_policy(PARAMETER)
    if policy is None or "step_fraction" not in policy:
        raise HistoricalCandidatePrecommitBlocked("auto_registry_step_not_supported")

    parent = Decimal(str(baseline.genome[PARAMETER]))
    step = Decimal(str(policy["step_fraction"]))
    # One relative canonical step only. No optimum search, no variants,
    # and no clipping to an artificial optimum at the parameter boundary.
    child = parent * (Decimal("1") + step)
    if (
        not child.is_finite()
        or child <= parent
        or child > Decimal(str(policy["hard_max"]))
        or child < Decimal(str(policy["hard_min"]))
    ):
        raise HistoricalCandidatePrecommitBlocked("auto_entry_step_out_of_bounds")

    frozen = build_historical_candidate_precommit(
        hypothesis=hypothesis,
        parameter=PARAMETER,
        direction=DIRECTION,
        child_value=child,
    )
    return {
        "version": AUTO_SELECTION_POLICY_VERSION,
        "selection_basis": "predeclared_single_stricter_entry_step_not_regime_optimization",
        "hypothesis_id": int(hypothesis["id"]),
        "source_hypothesis_fingerprint": frozen["source_hypothesis_fingerprint"],
        "parameter": PARAMETER,
        "direction": DIRECTION,
        "child_value": frozen["child_value"],
        "identity_fingerprint": frozen["identity_fingerprint"],
        "selection_trial_count": 1,
        "expected_profit": None,
        "historical_selection_is_independent_evidence": False,
        "requires_future_unseen_validation": True,
        "queue_authority": False,
        "execution_authority": False,
        "paper_authority": False,
        "live_authority": False,
    }


async def run_auto_historical_candidate_precommit_once(
    *,
    hypotheses_repository: Any,
    candidate_repository: Any,
    enabled: bool,
    max_per_24h: int = MAX_AUTO_PRECOMMITS_PER_24H,
) -> dict[str, int]:
    """Fail-closed, bounded admission. Does not touch evolution/test runner."""
    result = {
        "created": 0, "existing": 0, "ineligible": 0,
        "quota_blocked": 0, "errors": 0, "queued": 0,
        "jobs_started": 0,
    }
    if not enabled:
        return result
    for hypothesis in await hypotheses_repository.recent_hypotheses(
        limit=MAX_HYPOTHESES_PER_CYCLE
    ):
        try:
            existing = await candidate_repository.get_for_hypothesis(
                hypothesis_id=int(hypothesis["id"])
            )
            if existing is not None:
                if not verify_persisted_precommit(
                    hypothesis=hypothesis, record=existing,
                ):
                    result["errors"] += 1
                else:
                    result["existing"] += 1
                continue

            suggestion = propose_bounded_auto_candidate(hypothesis=hypothesis)
            outcome = await candidate_repository.create_auto_bounded(
                hypothesis_id=int(hypothesis["id"]),
                expected_hypothesis_fingerprint=suggestion[
                    "source_hypothesis_fingerprint"
                ],
                expected_candidate_fingerprint=suggestion[
                    "identity_fingerprint"
                ],
                max_per_24h=max_per_24h,
            )
            if outcome not in ("created", "existing", "quota_blocked"):
                raise RuntimeError("unrecognized_auto_precommit_admission")
            result[outcome] += 1
            if outcome == "quota_blocked":
                break
        except HistoricalCandidatePrecommitBlocked:
            result["ineligible"] += 1
        except Exception:
            result["errors"] += 1
    return result
