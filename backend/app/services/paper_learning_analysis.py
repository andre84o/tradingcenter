from __future__ import annotations

from datetime import date, datetime
from decimal import Decimal
from hashlib import sha256
import json
from typing import Any, Awaitable, Callable
from uuid import UUID

from app.services.learning_analyzer import (
    ANALYSIS_POLICY_VERSION,
    ANALYZER_VERSION,
    FEATURE_REGISTRY_VERSION,
    analyze_learning_observations,
)
from app.services.paper_parent_cohort_recovery import (
    plan_paper_parent_cohort_recovery,
)
from app.services.paper_entry_parent_provenance import (
    hydrate_missing_entry_genomes,
    recover_entry_genome_from_decisions,
)
from app.services.knowledge_bank import canonical_fingerprint


AUTO_PAPER_ANALYSIS_VERSION = "paper-auto-analysis-v1"

StrategyEvolutionHook = Callable[..., Awaitable[dict[str, Any]]]

# Bounded per-worker backfill guard. A previously descriptive-only analysis
# is offered to evolution once when the flag is enabled. Persistence-level
# deduplication remains in the existing candidate and evolution repositories.
_REUSED_EVOLUTION_ATTEMPTS: set[tuple[str, str, str]] = set()
_REUSED_EVOLUTION_CACHE_LIMIT = 1024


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



async def _plan_prospective_parent_recovery(
    *, repository: Any, lineage: str, symbol: str,
    observations: list[dict[str, Any]],
) -> tuple[dict[str, Any], dict[str, Any]]:
    """Research-only. Enrol from a DB-frozen timestamp, never from PnL."""
    def blocked(reason: str) -> dict[str, Any]:
        return {
            "status": "blocked", "reason": reason,
            "selected_observations": [], "cohorts": [],
            "missing_genomes": 0,
        }

    if not all(hasattr(repository, method) for method in (
        "get_or_create_paper_parent_epoch",
        "get_paper_parent_epoch_coverage",
        "get_paper_entry_decision_provenance",
    )):
        return blocked("prospective_epoch_repository_unavailable"), {}

    epoch = await repository.get_or_create_paper_parent_epoch(
        lineage=lineage, symbol=symbol,
    )
    if not isinstance(epoch, datetime) or epoch.tzinfo is None:
        return blocked("prospective_epoch_timestamp_unavailable"), {}

    prospective: list[dict[str, Any]] = []
    for row in observations:
        started = row.get("opened_at")
        if isinstance(started, str):
            try:
                started = datetime.fromisoformat(started)
            except ValueError:
                started = None
        if (
            isinstance(started, datetime)
            and started.tzinfo is not None
            and started >= epoch
        ):
            prospective.append(row)

    coverage = await repository.get_paper_parent_epoch_coverage(
        lineage=lineage, symbol=symbol, started_at=epoch,
    )
    audit = {
        "epoch_started_at": epoch.isoformat(),
        "prospective_outcomes": len(prospective),
        "older_outcomes_retained": len(observations) - len(prospective),
        **coverage,
    }
    if coverage.get("missing_outcomes") or coverage.get("mismatched_outcomes"):
        return blocked("prospective_episode_coverage_incomplete"), audit
    if coverage.get("unlinked_fills"):
        return blocked("prospective_execution_provenance_incomplete"), audit
    if int(coverage.get("closed_episodes") or 0) != len(prospective):
        return blocked("prospective_episode_count_mismatch"), audit
    if coverage.get("buy_missing_provenance"):
        # The only automatic renewal trigger is independently persisted
        # missing BUY identity. Its new boundary is the *current* DB time,
        # not the date of any selected PnL/outcome or old successful trade.
        if hasattr(repository, "advance_paper_parent_epoch_after_missing_buy"):
            rotated_at, created = (
                await repository.advance_paper_parent_epoch_after_missing_buy(
                    lineage=lineage, symbol=symbol, expected_started_at=epoch,
                )
            )
            audit["epoch_rotated_at"] = rotated_at.isoformat()
            audit["epoch_rotation_created"] = created
            return blocked("prospective_epoch_renewed_after_provenance_gap"), audit
        return blocked("prospective_execution_provenance_incomplete"), audit
    if not prospective:
        return blocked("waiting_for_prospective_trades"), audit

    linked = await repository.get_paper_entry_decision_provenance(
        outcome_ids=[row["id"] for row in prospective],
    )
    for row in prospective:
        original_decisions = linked.get(str(row["id"]), [])
        for decision in original_decisions:
            snapshot = decision.get("decision_strategy_snapshot") or {}
            overlay = (
                snapshot.get("paper_experiment_runtime")
                if isinstance(snapshot, dict)
                else None
            )
            if isinstance(overlay, dict) and (
                overlay.get("applied_assignments")
                or (
                    overlay.get("base_genome_fingerprint")
                    and overlay.get("effective_risk_genome_fingerprint")
                    and overlay["base_genome_fingerprint"]
                        != overlay["effective_risk_genome_fingerprint"]
                )
            ):
                return blocked("prospective_risk_overlay_not_replay_faithful"), audit
        genome = row.get("entry_genome")
        if not isinstance(genome, dict) or not genome:
            return blocked("prospective_entry_genome_missing"), audit
        probe = {**row, "entry_genome": {}}
        verdict = recover_entry_genome_from_decisions(
            observation=probe,
            decision_rows=linked.get(str(row["id"]), []),
        )
        if (
            verdict["status"] != "verified"
            or verdict["fingerprint"] != canonical_fingerprint(genome)
        ):
            return blocked("prospective_original_decision_mismatch"), audit
        expected_version = str(row.get("entry_strategy_version_id") or "")
        source_versions = {
            str(decision.get("decision_strategy_version_id") or "")
            for decision in linked.get(str(row["id"]), [])
        }
        if source_versions != {expected_version}:
            return blocked("prospective_strategy_version_mismatch"), audit

    plan = plan_paper_parent_cohort_recovery(
        lineage=lineage,
        observations=prospective,
        allow_fully_verified_rehydration=True,
    )
    return plan, audit


async def _auto_recover_parent_mismatch(
    *,
    repository: Any,
    strategy_evolution: StrategyEvolutionHook,
    lineage: str,
    symbol: str,
    observations: list[dict[str, Any]],
    parent_analysis_run_id: str,
    parent_dataset_fingerprint: str,
) -> dict[str, Any]:
    """Recover only one provenance-faithful cohort; never filter by outcome."""
    recovered_observations, provenance = await hydrate_missing_entry_genomes(
        repository=repository,
        observations=observations,
    )
    plan = plan_paper_parent_cohort_recovery(
        lineage=lineage,
        observations=recovered_observations,
        allow_fully_verified_rehydration=provenance["verified"] > 0,
    )
    prospective_audit: dict[str, Any] = {}
    if (
        plan["status"] != "recoverable"
        and plan["reason"] in {
            "missing_trade_parent_provenance",
            "no_faithful_cohort_with_required_samples",
            "multiple_faithful_cohorts_require_separate_validation",
        }
    ):
        prospective_plan, prospective_audit = (
            await _plan_prospective_parent_recovery(
                repository=repository,
                lineage=lineage,
                symbol=symbol,
                observations=recovered_observations,
            )
        )
        print(
            "[learning] prospective_parent_epoch "
            f"lineage={lineage} symbol={symbol} "
            f"status={prospective_plan['status']} "
            f"reason={prospective_plan['reason']} "
            f"audit={json.dumps(prospective_audit, sort_keys=True)} "
            "execution_authority=false",
            flush=True,
        )
        if prospective_plan["status"] == "recoverable":
            plan = prospective_plan

    # Inventory missing historical parents without selecting by returns.
    gap_ledger = provenance["unattributable_outcomes"]
    gap_head = sorted(item["outcome_id"] for item in gap_ledger)[:20]
    cohort_summary = [
        {
            "fingerprint": str(cohort["genome_fingerprint"])[:12],
            "count": cohort["count"],
            "status": cohort["status"],
            "relation": cohort["relation"],
            "different_keys": cohort["differing_keys"],
        }
        for cohort in plan["cohorts"]
    ]
    if plan["status"] != "recoverable":
        print(
            "[learning] parent_cohort_recovery "
            f"lineage={lineage} symbol={symbol} status=blocked "
            f"reason={plan['reason']} missing={plan['missing_genomes']} "f"verified_from_decisions={provenance['verified']} "
            f"unattributable_total={len(gap_ledger)} "
            f"unattributable_ids_first20={json.dumps(gap_head)} "
            f"provenance_blockers={json.dumps(provenance['blocked_reasons'], sort_keys=True)} "
            f"cohorts={json.dumps(cohort_summary, sort_keys=True)} "
            "execution_authority=false",
            flush=True,
        )
        return {"status": "blocked", "reason": plan["reason"]}

    cohort = plan["selected_observations"]
    fingerprint = paper_analysis_dataset_fingerprint(cohort)
    recovered_analysis_run_id = (
        await repository.get_paper_analysis_run_by_dataset(
            lineage=lineage,
            symbol=symbol,
            analyzer_version=ANALYZER_VERSION,
            analysis_policy_version=ANALYSIS_POLICY_VERSION,
            feature_registry_version=FEATURE_REGISTRY_VERSION,
            dataset_fingerprint=fingerprint,
        )
    )
    if recovered_analysis_run_id is None:
        child_analysis = analyze_learning_observations(
            cohort, data_source="paper", lineage=lineage, symbol=symbol,
        )
        child_analysis["runtime_automation"] = {
            "version": AUTO_PAPER_ANALYSIS_VERSION,
            "trigger": "parent_cohort_self_recovery",
            "parent_analysis_run_id": str(parent_analysis_run_id),
            "parent_dataset_fingerprint": parent_dataset_fingerprint,
            "cohort_fingerprint": plan["selected_fingerprint"],
            "full_cohort_retained": True,
            "prospective_parent_epoch": prospective_audit,
            "selection_by_outcome": False,
            "execution_authority": False,
            "live_authority": False,
        }
        recovered_analysis_run_id, _ = await repository.save_analysis_run_with_status(
            result=child_analysis,
            dataset_fingerprint=fingerprint,
            config_snapshot={
                "trigger": "parent_cohort_self_recovery",
                "parent_analysis_run_id": str(parent_analysis_run_id),
                "parent_dataset_fingerprint": parent_dataset_fingerprint,
                "cohort_fingerprint": plan["selected_fingerprint"],
                "cohort_count": len(cohort),
                "input_observations": plan["input_observations"],
                "prospective_parent_epoch": prospective_audit,
                "other_cohorts": cohort_summary,
                "historical_parent_gap_ledger": {
                    "version": provenance["version"],
                    "unattributable_count": len(gap_ledger),
                    "blocked_reasons": provenance["blocked_reasons"],
                    "unattributable_outcomes": gap_ledger,
                    "source": "original_paper_entry_decisions",
                    "selection_by_outcome": False,
                    "database_mutation": False,
                },
                "paper_mutation_allowed": False,
                "live_authority": False,
            },
        )
    else:
        child_analysis = analyze_learning_observations(
            cohort, data_source="paper", lineage=lineage, symbol=symbol,
        )

    recovery = await strategy_evolution(
        analysis=child_analysis,
        analysis_run_id=UUID(str(recovered_analysis_run_id)),
        observations=cohort,
        dataset_fingerprint=fingerprint,
    )
    print(
        "[learning] parent_cohort_recovery "
        f"lineage={lineage} symbol={symbol} status={recovery.get('status')} "
        f"reason={recovery.get('reason') or '-'} "
        f"cohort_trades={len(cohort)} original_trades={len(observations)} "f"verified_from_decisions={provenance['verified']} "
        f"provenance_blockers={json.dumps(provenance['blocked_reasons'], sort_keys=True)} "
        f"cohort_fingerprint={str(plan['selected_fingerprint'])[:12]} "
        f"cohorts={json.dumps(cohort_summary, sort_keys=True)} "
        "execution_authority=false live_authority=false",
        flush=True,
    )
    return recovery


async def run_auto_paper_learning_analyses(
    *,
    repository: Any,
    strategy_evolution: StrategyEvolutionHook | None = None,
    backfill_reused_enabled: bool = False,
) -> dict[str, int]:
    """Persist descriptive PAPER analyses and hand eligible evidence onward.

    Previously descriptive analyses are offered once per worker lifetime
    ONLY when explicit reused backfill is enabled; immutable run IDs are
    reused, not replaced. Candidate/evolution repositories enforce dedup.
    No PAPER, Risk Guard or LIVE execution authority is granted.
    """

    created = 0
    reused = 0
    skipped = 0
    errors = 0
    evolution_queued = 0
    evolution_skipped = 0
    evolution_errors = 0
    evolution_enabled = strategy_evolution is not None

    if strategy_evolution is not None and all(
        hasattr(repository, name) for name in (
            "get_paper_parent_epoch_targets",
            "get_or_create_paper_parent_epoch",
        )
    ):
        # Register even lineages with zero closed trades, based only on
        # recent PAPER activity. The first future loss cannot set the clock.
        try:
            prospective_targets = await repository.get_paper_parent_epoch_targets()
            for prospect in prospective_targets:
                prospect_lineage = str(prospect.get("lineage") or "").strip()
                prospect_symbol = str(prospect.get("symbol") or "").strip()
                if prospect_lineage and prospect_symbol:
                    await repository.get_or_create_paper_parent_epoch(
                        lineage=prospect_lineage,
                        symbol=prospect_symbol,
                    )
        except Exception as exc:
            errors += 1
            print(
                "[learning] prospective_parent_enrollment_error="
                f"{type(exc).__name__}: {exc} "
                "execution_authority=false",
                flush=True,
            )

    targets = await repository.get_paper_analysis_targets()
    for target in targets:
        lineage = str(target.get("lineage") or "").strip()
        symbol = str(target.get("symbol") or "").strip()
        if not lineage or not symbol:
            skipped += 1
            continue

        try:
            # Register entry-time eligibility prospectively, before reading
            # outcomes or attempting a parent recovery. The DB timestamp is
            # immutable and may never be moved to fit historical returns.
            if strategy_evolution is not None and hasattr(
                repository, "get_or_create_paper_parent_epoch"
            ):
                await repository.get_or_create_paper_parent_epoch(
                    lineage=lineage, symbol=symbol,
                )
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
                if strategy_evolution is None or not backfill_reused_enabled:
                    continue
                key = (lineage, symbol, dataset_fingerprint)
                if key in _REUSED_EVOLUTION_ATTEMPTS:
                    continue
                if len(_REUSED_EVOLUTION_ATTEMPTS) >= _REUSED_EVOLUTION_CACHE_LIMIT:
                    _REUSED_EVOLUTION_ATTEMPTS.clear()
                _REUSED_EVOLUTION_ATTEMPTS.add(key)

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
                "candidate_creation_allowed": evolution_enabled,
                "historical_validation_allowed": evolution_enabled,
                "candidate_creation_path": (
                    "autonomous_strategy_evolution_v1"
                    if evolution_enabled
                    else "disabled"
                ),
                "paper_mutation_allowed": False,
                "risk_guard_mutation_allowed": False,
                "live_authority": False,
            }

            if existing_run_id is not None:
                run_id = existing_run_id
            else:
                run_id, was_created = await repository.save_analysis_run_with_status(
                    result=result,
                    dataset_fingerprint=dataset_fingerprint,
                    config_snapshot={
                        "automation_version": AUTO_PAPER_ANALYSIS_VERSION,
                        "trigger": "learning_worker",
                        "dataset_fingerprint": dataset_fingerprint,
                        "candidate_creation": (
                            "autonomous_strategy_evolution_v1"
                            if evolution_enabled
                            else "disabled"
                        ),
                        "historical_validation": (
                            "isolated_research_runner_queue"
                            if evolution_enabled
                            else "disabled"
                        ),
                        "execution_authority": "none",
                    },
                )
                if was_created:
                    created += 1
                else:
                    reused += 1
                    if strategy_evolution is None:
                        continue
                    key = (lineage, symbol, dataset_fingerprint)
                    _REUSED_EVOLUTION_ATTEMPTS.add(key)

            if strategy_evolution is not None:
                try:
                    evolution = await strategy_evolution(
                        analysis=result,
                        analysis_run_id=UUID(str(run_id)),
                        observations=observations,
                        dataset_fingerprint=dataset_fingerprint,
                    )
                    if evolution.get("status") in {"queued", "existing"}:
                        evolution_queued += 1
                    else:
                        evolution_skipped += 1
                        if evolution.get("status") == "quota_blocked":
                            # Temporary capacity limit: retry admission.
                            _REUSED_EVOLUTION_ATTEMPTS.discard(
                                (lineage, symbol, dataset_fingerprint)
                            )
                        # A parent-identity blocker may originate from
                        # numeric, normalization OR loss-only research.
                        # Use the same read-only fail-closed recovery for all.
                        parent_reasons = {
                            str(reason)
                            for category in (
                                "numeric_reasons",
                                "normalization_reasons",
                                "loss_only_reasons",
                            )
                            for reason in (evolution.get(category) or [])
                        }
                        if (
                            evolution.get("status") == "skipped"
                            and "paper_genome_parent_mismatch" in parent_reasons
                        ):
                            try:
                                recovery = await _auto_recover_parent_mismatch(
                                    repository=repository,
                                    strategy_evolution=strategy_evolution,
                                    lineage=lineage,
                                    symbol=symbol,
                                    observations=observations,
                                    parent_analysis_run_id=str(run_id),
                                    parent_dataset_fingerprint=dataset_fingerprint,
                                )
                                if recovery.get("status") in {"queued", "existing"}:
                                    evolution_queued += 1
                                elif recovery.get("status") == "quota_blocked":
                                    _REUSED_EVOLUTION_ATTEMPTS.discard(
                                        (lineage, symbol, dataset_fingerprint)
                                    )
                            except Exception as recovery_error:
                                evolution_errors += 1
                                print(
                                    "[learning] parent_cohort_recovery_error="
                                    f"{type(recovery_error).__name__}: {recovery_error} "
                                    f"lineage={lineage} symbol={symbol}",
                                    flush=True,
                                )
                    print(
                        "[learning] auto_strategy_evolution "
                        f"status={evolution.get('status')} "
                        f"lineage={lineage} symbol={symbol} "
                        f"analysis_run_id={run_id} "
                        f"parameter={evolution.get('parameter')} "
                        f"direction={evolution.get('direction')} "
                        f"loss_only_reasons={','.join(evolution.get('loss_only_reasons') or []) or '-'} "
                        f"quota_reason={evolution.get('reason') if evolution.get('status') == 'quota_blocked' else '-'} "
                        "live_authority=false execution_authority=false",
                        flush=True,
                    )
                except Exception as exc:
                    evolution_errors += 1
                    print(
                        "[learning] auto_strategy_evolution_error="
                        f"{type(exc).__name__}: {exc} "
                        f"lineage={lineage} symbol={symbol}",
                        flush=True,
                    )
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
        "evolution_queued": evolution_queued,
        "evolution_skipped": evolution_skipped,
        "evolution_errors": evolution_errors,
    }
