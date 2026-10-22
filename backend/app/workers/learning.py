from __future__ import annotations

import argparse
import asyncio
from datetime import datetime, timedelta, timezone

from app.ai.providers import AIProviderClient
from app.config import get_settings
from app.services.learning import (
    build_trade_learning_outcome,
    compute_ai_shadow_outcome,
    compute_forward_outcome,
    reconstruct_closed_trade_episodes,
)
from app.services.learning_repository import (
    LearningRepositoryError,
    PostgresLearningRepository,
)
from app.services.learning_analysis_repository import (
    PostgresLearningAnalysisRepository,
)
from app.services.confidence_calibration import (
    CONFIDENCE_CALIBRATION_VERSION,
    build_confidence_calibration_observation,
    summarize_confidence_calibration,
)
from app.services.confidence_calibration_repository import (
    PostgresConfidenceCalibrationRepository,
)
from app.services.knowledge_forward_repository import (
    PostgresKnowledgeForwardRepository,
)
from app.services.knowledge_paper_trade_projection import (
    project_paper_trade_snapshot_knowledge,
)
from app.services.knowledge_paper_trades import (
    PROJECTOR_VERSION as PAPER_TRADE_PROJECTOR_VERSION,
)
from app.services.knowledge_repository import (
    PostgresKnowledgeRepository,
)
from app.services.lifecycle_metrics import (
    compute_lifecycle_r_evidence,
)
from app.services.okx_adapter import (
    OKXAdapter,
    simulate_closed_long_episode,
)
from app.services.paper_learning_analysis import (
    run_auto_paper_learning_analyses,
)
from app.services.autonomous_strategy_evolution import (
    process_analysis_for_strategy_evolution,
)
from app.services.closed_learning_evolution_repository import (
    PostgresClosedLearningEvolutionRepository,
)
from app.services.strategy_candidate_repository import (
    PostgresStrategyCandidateRepository,
)
from app.services.agent_advisor_auto_synthesis import (
    run_advisor_auto_synthesis_once,
)
from app.services.agent_advisor_autonomy import (
    run_advisor_autonomous_learning_once,
)
from app.services.agent_advisor_issue_sync import run_advisor_issue_sync_once
from app.services.agent_advisor_followup import (
    run_advisor_followup_once,
)
from app.services.agent_advisor_repository import (
    PostgresAgentAdvisorRepository,
)
from app.services.historical_auto_candidate_precommit import (
    run_auto_historical_candidate_precommit_once,
)
from app.services.historical_candidate_precommit import (
    PostgresHistoricalCandidatePrecommitRepository,
)
from app.services.historical_research_discovery import (
    build_default_historical_research_discovery,
    run_historical_research_discovery_once,
)
from app.services.historical_independent_validation import (
    build_default_independent_preflight,
    run_independent_validation_preflight_once,
)
from app.services.historical_prospective_candle_capture import (
    PostgresProspectiveCandleCaptureRepository,
    capture_independent_candles_once,
)


def _decision_candle_exchange(
    *, market_snapshot: dict, fallback_exchange: str
) -> str:
    """Resolve candle exchange separately from price-observation provenance.

    Kraken websocket v2 identifies a realtime price observation, not the
    exchange key used for Kraken's 1m historical candles.
    Unknown sources stay unchanged rather than being silently remapped.
    """
    source = str(
        market_snapshot.get("source") or fallback_exchange
    ).strip().lower()
    if source == "kraken_ws_v2":
        return "kraken"
    if source in {"okx_ws_v5_tickers", "okx_ws_v5_bbo_books5"}:
        return "okx"
    return source


def _auto_strategy_evolution_enabled(settings: object) -> bool:
    return bool(
        getattr(settings, "learning_auto_paper_analysis_enabled", False)
        and getattr(
            settings,
            "learning_auto_strategy_evolution_enabled",
            False,
        )
    )


def _build_strategy_evolution_hook(settings: object):
    candidate_repository = PostgresStrategyCandidateRepository(
        database_url=settings.database_url
    )
    evolution_repository = PostgresClosedLearningEvolutionRepository(
        database_url=settings.database_url
    )

    async def hook(**kwargs):
        return await process_analysis_for_strategy_evolution(
            candidate_repository=candidate_repository,
            evolution_repository=evolution_repository,
            loss_only_enabled=bool(
                getattr(settings, "learning_auto_loss_research_enabled", False)
            ),
            **kwargs,
        )

    return hook


async def run_learning_cycle() -> dict[str, int]:
    settings = get_settings()
    if not settings.learning_enabled:
        return {
            "forward_labels": 0,
            "ai_shadow_outcomes": 0,
            "trade_outcomes": 0,
            "confidence_calibration_observations": 0,
            "confidence_calibration_runs": 0,
            "confidence_calibration_errors": 0,
            "lifecycle_r_outcomes": 0,
            "paper_venue_shadow_outcomes": 0,
            "paper_venue_shadow_errors": 0,
            "paper_knowledge_projections": 0,
            "paper_knowledge_reused": 0,
            "paper_knowledge_errors": 0,
            "paper_knowledge_closed_loop_errors": 0,
            "paper_learning_analysis_runs": 0,
            "paper_learning_analysis_reused": 0,
            "paper_learning_analysis_skipped": 0,
            "paper_learning_analysis_errors": 0,
            "auto_strategy_evolution_queued": 0,
            "auto_strategy_evolution_skipped": 0,
            "auto_strategy_evolution_errors": 0,
            "historical_research_hypotheses_created": 0,
            "historical_research_discovery_errors": 0,
            "historical_auto_precommits_created": 0,
            "historical_auto_precommit_errors": 0,
            "advisor_followup_rows": 0,
            "advisor_followup_errors": 0,
            "advisor_auto_hypotheses_queued": 0,
            "advisor_auto_hypotheses_blocked": 0,
            "advisor_auto_errors": 0,
            "advisor_auto_synthesis_calls": 0,
            "advisor_auto_synthesis_errors": 0,
            "advisor_issue_sync_errors": 0,
        }

    auto_strategy_evolution = _auto_strategy_evolution_enabled(settings)
    repository = PostgresLearningRepository(
        database_url=settings.database_url
    )
    now = datetime.now(timezone.utc)
    forward_labels = 0
    ai_shadow_outcomes = 0

    for horizon in settings.learning_horizon_list:
        pending = await repository.get_pending_decisions(
            horizon_minutes=horizon,
            now=now,
            limit=settings.learning_decision_batch_size,
        )
        for decision in pending:
            decision_at = decision["created_at"]
            horizon_at = decision_at + timedelta(
                minutes=horizon
            )
            market_snapshot = (
                decision.get("market_snapshot") or {}
            )
            exchange = _decision_candle_exchange(
                market_snapshot=market_snapshot,
                fallback_exchange=settings.market_data_provider,
            )

            candles = await repository.get_market_candles(
                exchange=exchange,
                symbol=str(decision["symbol"]),
                start=decision_at,
                end=horizon_at,
                interval_minutes=1,
            )
            outcome = compute_forward_outcome(
                decision=decision,
                candles=candles,
                horizon_minutes=horizon,
            )
            if outcome is None:
                continue
            await repository.save_forward_outcome(
                outcome
            )
            forward_labels += 1

        ai_outputs = await repository.get_pending_ai_outputs(
            horizon_minutes=horizon,
            now=now,
            limit=settings.learning_decision_batch_size,
        )
        for output_row in ai_outputs:
            prediction_at = output_row["run_started_at"]
            horizon_at = prediction_at + timedelta(
                minutes=horizon
            )
            for symbol in output_row.get("symbols") or []:
                candles = await repository.get_market_candles(
                    exchange=str(
                        output_row.get("exchange")
                        or settings.market_data_provider
                    ).lower(),
                    symbol=str(symbol),
                    start=prediction_at,
                    end=horizon_at,
                    interval_minutes=1,
                )
                shadow_outcome = compute_ai_shadow_outcome(
                    output_row=output_row,
                    symbol=str(symbol),
                    candles=candles,
                    horizon_minutes=horizon,
                )
                if shadow_outcome is None:
                    continue
                await repository.save_ai_shadow_outcome(
                    shadow_outcome
                )
                ai_shadow_outcomes += 1

    trades = await repository.get_all_paper_trades()
    episodes = reconstruct_closed_trade_episodes(
        trades
    )
    existing = (
        await repository.get_existing_closing_trade_ids()
    )
    trade_outcomes = 0

    for episode in episodes:
        if episode["closing_trade_id"] in existing:
            continue

        decision_ids = list(
            dict.fromkeys(
                [
                    *episode["entry_decision_ids"],
                    *episode["exit_decision_ids"],
                ]
            )
        )
        decisions = await repository.get_decisions(
            decision_ids
        )
        path_candles = (
            await repository.get_market_candles(
                exchange=settings.market_data_provider,
                symbol=episode["symbol"],
                start=datetime.fromisoformat(
                    episode["opened_at"]
                ),
                end=datetime.fromisoformat(
                    episode["closed_at"]
                )
                + timedelta(minutes=1),
                interval_minutes=1,
            )
        )
        entry_ai_cost = (
            await repository.get_entry_ai_cost(
                agent_id=episode["agent_id"],
                entry_decision_ids=episode[
                    "entry_decision_ids"
                ],
            )
        )
        outcome = build_trade_learning_outcome(
            episode=episode,
            decisions=decisions,
            path_candles=path_candles,
            entry_ai_cost_usd=entry_ai_cost,
        )
        await repository.save_trade_learning_outcome(
            outcome
        )
        trade_outcomes += 1

    paper_learning_analysis_runs = 0
    paper_learning_analysis_reused = 0
    paper_learning_analysis_skipped = 0
    paper_learning_analysis_errors = 0
    auto_strategy_evolution_queued = 0
    auto_strategy_evolution_skipped = 0
    auto_strategy_evolution_errors = 0
    if getattr(
        settings,
        "learning_auto_paper_analysis_enabled",
        False,
    ):
        try:
            analysis_repository = PostgresLearningAnalysisRepository(
                database_url=settings.database_url
            )
            analysis_kwargs = {"repository": analysis_repository}
            if auto_strategy_evolution:
                analysis_kwargs["strategy_evolution"] = (
                    _build_strategy_evolution_hook(settings)
                )
                analysis_kwargs["backfill_reused_enabled"] = bool(
                    getattr(settings, "learning_auto_loss_research_enabled", False)
                )
            analysis_result = await run_auto_paper_learning_analyses(
                **analysis_kwargs
            )
            paper_learning_analysis_runs = analysis_result["created"]
            paper_learning_analysis_reused = analysis_result["reused"]
            paper_learning_analysis_skipped = analysis_result["skipped"]
            paper_learning_analysis_errors = analysis_result["errors"]
            auto_strategy_evolution_queued = int(
                analysis_result.get("evolution_queued") or 0
            )
            auto_strategy_evolution_skipped = int(
                analysis_result.get("evolution_skipped") or 0
            )
            auto_strategy_evolution_errors = int(
                analysis_result.get("evolution_errors") or 0
            )
        except Exception as exc:
            paper_learning_analysis_errors += 1
            print(
                "[learning] auto_paper_analysis_cycle_error="
                f"{type(exc).__name__}: {exc}",
                flush=True,
            )

    # Independent historical RESEARCH hypothesis discovery is opt-in and
    # isolated from the PAPER outcome / genome evolution tracks. This step
    # only persists unvalidated questions; no runner is queued or activated.
    historical_research_hypotheses_created = 0
    historical_research_discovery_errors = 0
    if getattr(settings, "learning_auto_historical_research_enabled", False):
        try:
            research_repo, research_ledger = (
                build_default_historical_research_discovery(
                    database_url=settings.database_url,
                )
            )
            discovery = await run_historical_research_discovery_once(
                research_repository=research_repo,
                ledger=research_ledger,
            )
            historical_research_hypotheses_created = int(
                discovery["created"]
            )
            print(
                "[learning] historical_research_discovery "
                f"created={discovery['created']} "
                f"existing={discovery['existing']} "
                f"quota_blocked={discovery['quota_blocked']} "
                f"ineligible={discovery['ineligible']} "
                "execution_authority=false paper_authority=false "
                "automatic_test_start=false",
                flush=True,
            )
        except Exception as exc:
            historical_research_discovery_errors += 1
            print(
                "[learning] historical_research_discovery_error="
                f"{type(exc).__name__}: {exc} "
                "execution_authority=false",
                flush=True,
            )

    # Deliberate secondary opt-in: deterministic research suggestions become
    # immutable prospective precommits, never active Strategy Candidates.
    # Reuse migration 084, with migration 085 adding audit origin/selection.
    historical_auto_precommits_created = 0
    historical_auto_precommit_errors = 0
    if (
        getattr(settings, "learning_auto_historical_research_enabled", False)
        and getattr(
            settings, "learning_auto_historical_candidate_precommit_enabled",
            False,
        )
    ):
        try:
            auto_hypothesis_repo, _ = build_default_independent_preflight(
                database_url=settings.database_url,
            )
            auto_candidate_repo = PostgresHistoricalCandidatePrecommitRepository(
                database_url=settings.database_url,
            )
            auto_result = await run_auto_historical_candidate_precommit_once(
                hypotheses_repository=auto_hypothesis_repo,
                candidate_repository=auto_candidate_repo,
                enabled=True,
            )
            historical_auto_precommits_created = int(auto_result["created"])
            historical_auto_precommit_errors = int(auto_result["errors"])
            print(
                "[learning] historical_auto_candidate_precommit "
                f"created={auto_result['created']} "
                f"existing={auto_result['existing']} "
                f"ineligible={auto_result['ineligible']} "
                f"quota_blocked={auto_result['quota_blocked']} "
                f"errors={auto_result['errors']} "
                "queued=0 jobs_started=0 execution_authority=false "
                "paper_authority=false live_authority=false",
                flush=True,
            )
        except Exception as exc:
            historical_auto_precommit_errors += 1
            print(
                "[learning] historical_auto_candidate_precommit_error="
                f"{type(exc).__name__}: {exc} "
                "queued=0 execution_authority=false",
                flush=True,
            )

    prospective_capture = {
        "symbols": 0, "seen": 0, "inserted": 0, "existing": 0,
        "errors": 0, "jobs_started": 0,
    }

    # Follow the completed-discovery rows into an independent, strictly
    # prospective admission preflight. This only reads indexed candle maxima
    # and saves no candidate or validation job. The existing runner has no
    # source-specific date binding, so enqueueing is expressly forbidden.
    if getattr(settings, "learning_auto_historical_research_enabled", False):
        try:
            hypotheses_repo, independent_research_repo = (
                build_default_independent_preflight(
                    database_url=settings.database_url,
                )
            )
            admission = await run_independent_validation_preflight_once(
                settings=settings,
                hypotheses_repository=hypotheses_repo,
                research_repository=independent_research_repo,
            )
            if getattr(
                settings, "learning_prospective_candle_capture_enabled", False,
            ):
                prospective_capture = await capture_independent_candles_once(
                    enabled=True,
                    protocols=admission["protocols"],
                    repository=PostgresProspectiveCandleCaptureRepository(
                        database_url=settings.database_url,
                    ),
                    now=datetime.now(timezone.utc),
                )
                print(
                    "[learning] prospective_candle_capture "
                    f"symbols={prospective_capture['symbols']} "
                    f"seen={prospective_capture['seen']} "
                    f"inserted={prospective_capture['inserted']} "
                    f"existing={prospective_capture['existing']} "
                    f"errors={prospective_capture['errors']} "
                    "jobs_started=0 execution_authority=false "
                    "paper_authority=false live_authority=false",
                    flush=True,
                )
            print(
                "[learning] historical_independent_preflight "
                f"reviewed={admission['reviewed']} "
                f"waiting_for_history={admission['waiting_for_history']} "
                f"blocked={admission['blocked']} "
                "queued=0 jobs_started=0 "
                "source_period_reuse=false execution_authority=false",
                flush=True,
            )
        except Exception as exc:
            print(
                "[learning] historical_independent_preflight_error="
                f"{type(exc).__name__}: {exc} "
                "queued=0 execution_authority=false",
                flush=True,
            )

    confidence_calibration_observations = 0
    confidence_calibration_runs = 0
    confidence_calibration_errors = 0
    try:
        calibration_repository = (
            PostgresConfidenceCalibrationRepository(
                database_url=settings.database_url
            )
        )
        pending_calibration = (
            await calibration_repository.get_pending_sources(
                calibration_version=(
                    CONFIDENCE_CALIBRATION_VERSION
                ),
                limit=getattr(
                    settings,
                    "learning_decision_batch_size",
                    100,
                ),
            )
        )
        for source in pending_calibration:
            try:
                observation = (
                    build_confidence_calibration_observation(
                        source
                    )
                )
                inserted = (
                    await calibration_repository.save_observation(
                        observation
                    )
                )
                if inserted:
                    confidence_calibration_observations += 1
            except Exception as exc:
                confidence_calibration_errors += 1
                print(
                    "[learning] confidence_calibration_observation_error="
                    f"{type(exc).__name__}: {exc} "
                    "trade_learning_outcome_id="
                    f"{source.get('id')}",
                    flush=True,
                )

        all_calibration_observations = (
            await calibration_repository.list_observations(
                calibration_version=(
                    CONFIDENCE_CALIBRATION_VERSION
                )
            )
        )
        if all_calibration_observations:
            calibration_summary = (
                summarize_confidence_calibration(
                    all_calibration_observations
                )
            )
            if await calibration_repository.save_run(
                calibration_summary
            ):
                confidence_calibration_runs += 1
    except Exception as exc:
        confidence_calibration_errors += 1
        print(
            "[learning] confidence_calibration_error="
            f"{type(exc).__name__}: {exc}",
            flush=True,
        )

    lifecycle_r_outcomes = 0
    pending_lifecycle = (
        await repository.get_pending_lifecycle_evidence()
    )
    for lifecycle_outcome in pending_lifecycle:
        tranches = await repository.get_lifecycle_entry_tranches(
            list(lifecycle_outcome.get("entry_trade_ids") or [])
        )
        evidence = compute_lifecycle_r_evidence(
            outcome=lifecycle_outcome,
            entry_tranches=tranches,
        )
        await repository.save_lifecycle_r_evidence(
            outcome_id=lifecycle_outcome["id"],
            evidence=evidence,
        )
        lifecycle_r_outcomes += 1

    paper_venue_shadow_outcomes = 0
    paper_venue_shadow_errors = 0

    if getattr(settings, "paper_venue_shadow_enabled", False):
        adapter = OKXAdapter(
            maker_fee_bps=settings.okx_shadow_maker_fee_bps,
            taker_fee_bps=settings.okx_shadow_taker_fee_bps,
            slippage_bps=settings.okx_shadow_slippage_bps,
            profile_version=settings.okx_shadow_profile_version,
        )
        profile = adapter.profile(
            liquidity_mode=(
                settings.paper_venue_shadow_liquidity_mode
            )
        )
        pending_venue_shadows = (
            await repository.get_pending_paper_venue_shadow_outcomes(
                venue=profile.venue,
                profile_version=profile.profile_version,
                liquidity_mode=profile.liquidity_mode,
                limit=settings.learning_decision_batch_size,
            )
        )
        for source in pending_venue_shadows:
            try:
                if (
                    source.get("market_entry_price_usd") is None
                    or source.get("market_exit_price_usd") is None
                ):
                    raise ValueError(
                        "missing reconstructed market prices"
                    )
                shadow = simulate_closed_long_episode(
                    trade_learning_outcome_id=str(
                        source["trade_learning_outcome_id"]
                    ),
                    symbol=str(source["symbol"]),
                    source_market_exchange=str(
                        source.get("source_market_exchange")
                        or "unknown"
                    ),
                    market_entry_price_usd=source[
                        "market_entry_price_usd"
                    ],
                    market_exit_price_usd=source[
                        "market_exit_price_usd"
                    ],
                    entry_notional_usd=source[
                        "entry_notional_usd"
                    ],
                    entry_ai_cost_usd=source[
                        "entry_ai_cost_usd"
                    ],
                    actual_entry_cash_out_usd=source[
                        "actual_entry_cash_out_usd"
                    ],
                    actual_economic_pnl_usd=source[
                        "actual_economic_pnl_usd"
                    ],
                    profile=profile,
                )
                await repository.save_paper_venue_shadow_outcome(
                    shadow
                )
                paper_venue_shadow_outcomes += 1
            except Exception as exc:
                paper_venue_shadow_errors += 1
                print(
                    "[learning] paper_venue_shadow_error="
                    f"{type(exc).__name__}: {exc} "
                    "trade_learning_outcome_id="
                    f"{source.get('trade_learning_outcome_id')}",
                    flush=True,
                )

    paper_knowledge_projections = 0
    paper_knowledge_reused = 0
    paper_knowledge_errors = 0
    paper_knowledge_closed_loop_errors = 0

    try:
        forward_knowledge_repository = (
            PostgresKnowledgeForwardRepository(
                database_url=settings.database_url
            )
        )
        knowledge_repository = PostgresKnowledgeRepository(
            database_url=settings.database_url
        )
        pending_snapshots = await (
            forward_knowledge_repository
            .get_pending_paper_trade_projection_keys(
                projector_version=PAPER_TRADE_PROJECTOR_VERSION,
                limit=100,
            )
        )
        for pending_snapshot in pending_snapshots:
            lineage = str(
                pending_snapshot.get("lineage") or ""
            ).strip()
            symbol = str(
                pending_snapshot.get("symbol") or ""
            ).strip()
            if not lineage or not symbol:
                paper_knowledge_errors += 1
                print(
                    "[learning] paper_knowledge_error="
                    "missing_lineage_or_symbol "
                    f"snapshot={pending_snapshot!r}",
                    flush=True,
                )
                continue

            try:
                projection = (
                    await project_paper_trade_snapshot_knowledge(
                        forward_repository=(
                            forward_knowledge_repository
                        ),
                        knowledge_repository=knowledge_repository,
                        lineage=lineage,
                        symbol=symbol,
                        # Rule/knowledge evolution: new C4 triggers queue the
                        # existing D4 -> E1-E4 chain only when Autonomous
                        # Strategy Evolution is explicitly enabled.
                        queue_evolution=auto_strategy_evolution,
                    )
                )
                paper_knowledge_projections += 1
                if projection.get("reused"):
                    paper_knowledge_reused += 1
                if projection.get("closed_learning_loop_error"):
                    paper_knowledge_closed_loop_errors += 1
                    print(
                        "[learning] paper_knowledge_closed_loop_error="
                        f"{projection['closed_learning_loop_error']} "
                        f"lineage={lineage} symbol={symbol}",
                        flush=True,
                    )
            except Exception as exc:
                paper_knowledge_errors += 1
                print(
                    "[learning] paper_knowledge_error="
                    f"{type(exc).__name__}: {exc} "
                    f"lineage={lineage} symbol={symbol} "
                    "repair_path=backfill_knowledge_paper_trades",
                    flush=True,
                )
    except Exception as exc:
        paper_knowledge_errors += 1
        print(
            "[learning] paper_knowledge_pending_lookup_error="
            f"{type(exc).__name__}: {exc} "
            "repair_path=backfill_knowledge_paper_trades",
            flush=True,
        )

    advisor_followup_rows = 0
    advisor_followup_errors = 0
    advisor_auto_hypotheses_queued = 0
    advisor_auto_hypotheses_blocked = 0
    advisor_auto_errors = 0
    advisor_auto_synthesis_calls = 0
    advisor_auto_synthesis_errors = 0
    advisor_issue_sync_errors = 0
    # Strategy Advisor phase 3. Both jobs are default off. Follow-up only
    # derives the hypothesis outcome ledger from persisted chain state; the
    # autonomous hand-off queues at most the configured daily limit through
    # the same operator queue path and never calls an AI provider.
    if (
        getattr(settings, "advisor_followup_enabled", False)
        or getattr(settings, "advisor_auto_hypothesis_enabled", False)
        or getattr(settings, "advisor_ai_auto_synthesis_enabled", False)
    ):
        try:
            advisor_repository = PostgresAgentAdvisorRepository(
                settings=settings
            )
            if getattr(settings, "advisor_followup_enabled", False):
                followup = await run_advisor_followup_once(
                    repository=advisor_repository,
                    now=datetime.now(timezone.utc),
                )
                advisor_followup_rows = int(followup.get("updated") or 0)
                advisor_followup_errors = int(followup.get("errors") or 0)
            if getattr(settings, "advisor_auto_hypothesis_enabled", False):
                autonomy = await run_advisor_autonomous_learning_once(
                    settings=settings,
                    advisor_repository=advisor_repository,
                    candidate_repository=PostgresStrategyCandidateRepository(
                        database_url=settings.database_url
                    ),
                    evolution_repository=(
                        PostgresClosedLearningEvolutionRepository(
                            database_url=settings.database_url
                        )
                    ),
                    now=datetime.now(timezone.utc),
                )
                advisor_auto_hypotheses_queued = int(
                    autonomy.get("hypotheses_queued") or 0
                )
                advisor_auto_hypotheses_blocked = int(
                    autonomy.get("hypotheses_blocked") or 0
                )
                # The autonomy job persists and logs its own heartbeat for
                # every cycle status (ran, blocked, failed).
                advisor_auto_errors = int(autonomy.get("errors") or 0)
            if getattr(settings, "advisor_ai_auto_synthesis_enabled", False):
                # Daily AI explanation of the deterministic report. One
                # advisor-role call per interval at most, only when the
                # report diagnosis changed; same cache the dashboard reads.
                synthesis = await run_advisor_auto_synthesis_once(
                    settings=settings,
                    advisor_repository=advisor_repository,
                    providers_factory=lambda: AIProviderClient(settings),
                    now=datetime.now(timezone.utc),
                )
                advisor_auto_synthesis_calls = int(synthesis.get("calls") or 0)
                advisor_auto_synthesis_errors = int(synthesis.get("errors") or 0)
                if synthesis.get("status") not in {"skipped_interval", "disabled"}:
                    print(
                        "[learning] advisor_auto_synthesis "
                        f"status={synthesis.get('status')} "
                        f"calls={advisor_auto_synthesis_calls} "
                        f"cost_usd={synthesis.get('estimated_cost_usd')} "
                        f"fingerprint={synthesis.get('semantic_fingerprint')} "
                        f"error={synthesis.get('error')}",
                        flush=True,
                    )
        except Exception as exc:
            advisor_auto_errors += 1
            print(
                "[learning] advisor_phase3_error="
                f"{type(exc).__name__}: {exc}",
                flush=True,
            )

    # Strategy Advisor issue ledger: observe the default report once per
    # interval and follow linked fix pull requests (read-only). Default off.
    if getattr(settings, "advisor_issue_sync_enabled", False):
        try:
            from app.services.agent_advisor_issue_repository import (
                PostgresAgentAdvisorIssueRepository,
            )
            from app.services.capability_repair import running_release_sha
            from app.services.capability_repair_github import CapabilityRepairGithub

            def _github():
                return CapabilityRepairGithub(
                    token=settings.capability_repair_github_token,
                    repo=settings.capability_repair_github_repo,
                    workflow=settings.capability_repair_workflow,
                )

            issue_sync = await run_advisor_issue_sync_once(
                settings=settings,
                advisor_repository=PostgresAgentAdvisorRepository(settings=settings),
                issue_repository=PostgresAgentAdvisorIssueRepository(
                    database_url=settings.database_url
                ),
                github_factory=(
                    _github
                    if str(settings.capability_repair_github_token or "").strip()
                    else None
                ),
                release_sha=running_release_sha(),
                now=datetime.now(timezone.utc),
            )
            advisor_issue_sync_errors = int(issue_sync.get("errors") or 0)
            if issue_sync.get("status") == "ran":
                print(
                    "[learning] advisor_issue_sync "
                    f"observed={issue_sync.get('observed')} "
                    f"created={issue_sync.get('created')} "
                    f"resolved={issue_sync.get('resolved')} "
                    f"reopened={issue_sync.get('reopened')} "
                    f"pull_requests_checked={issue_sync.get('pull_requests_checked')} "
                    f"errors={advisor_issue_sync_errors}",
                    flush=True,
                )
        except Exception as exc:
            advisor_issue_sync_errors += 1
            print(
                "[learning] advisor_issue_sync_error="
                f"{type(exc).__name__}: {exc}",
                flush=True,
            )

    # Agent #1 autonomous trader (docs/agent1-autonomous-trader.md). Default
    # off. Only her own memory and research queue are written; no backtest,
    # no AI call, no activation.
    agent1_autonomous_queued = 0
    agent1_autonomous_errors = 0
    if getattr(settings, "agent1_autonomous_learning_enabled", False):
        try:
            from app.services.autonomous_trader_learning import (
                run_autonomous_trader_learning_once,
            )
            from app.services.autonomous_trader_repository import (
                PostgresAutonomousTraderRepository,
            )
            from app.services.knowledge_strategy_recommendations import (
                PostgresKnowledgeRecommendationReader,
            )

            autonomous = await run_autonomous_trader_learning_once(
                settings=settings,
                repository=PostgresAutonomousTraderRepository(
                    database_url=settings.database_url
                ),
                knowledge_reader=PostgresKnowledgeRecommendationReader(
                    database_url=settings.database_url
                ),
            )
            agent1_autonomous_queued = int(autonomous.get("queued") or 0)
            print(
                "[learning] agent1_autonomous "
                f"status={autonomous.get('status')} "
                f"queued={agent1_autonomous_queued} "
                f"hypothesis={autonomous.get('hypothesis')} "
                f"memory_written={autonomous.get('memory_written')}",
                flush=True,
            )
        except Exception as exc:
            agent1_autonomous_errors += 1
            print(
                "[learning] agent1_autonomous_error="
                f"{type(exc).__name__}: {exc}",
                flush=True,
            )

    return {
        "agent1_autonomous_queued": agent1_autonomous_queued,
        "agent1_autonomous_errors": agent1_autonomous_errors,
        "forward_labels": forward_labels,
        "ai_shadow_outcomes": ai_shadow_outcomes,
        "trade_outcomes": trade_outcomes,
        "confidence_calibration_observations": (
            confidence_calibration_observations
        ),
        "confidence_calibration_runs": confidence_calibration_runs,
        "confidence_calibration_errors": (
            confidence_calibration_errors
        ),
        "lifecycle_r_outcomes": lifecycle_r_outcomes,
        "paper_venue_shadow_outcomes": (
            paper_venue_shadow_outcomes
        ),
        "paper_venue_shadow_errors": paper_venue_shadow_errors,
        "paper_learning_analysis_runs": (
            paper_learning_analysis_runs
        ),
        "paper_learning_analysis_reused": (
            paper_learning_analysis_reused
        ),
        "paper_learning_analysis_skipped": (
            paper_learning_analysis_skipped
        ),
        "paper_learning_analysis_errors": (
            paper_learning_analysis_errors
        ),
        "auto_strategy_evolution_queued": auto_strategy_evolution_queued,
        "auto_strategy_evolution_skipped": (
            auto_strategy_evolution_skipped
        ),
        "auto_strategy_evolution_errors": auto_strategy_evolution_errors,
        "historical_research_hypotheses_created": (
            historical_research_hypotheses_created
        ),
        "historical_research_discovery_errors": (
            historical_research_discovery_errors
        ),
        "historical_auto_precommits_created": historical_auto_precommits_created,
        "historical_auto_precommit_errors": historical_auto_precommit_errors,
        "prospective_candle_capture_inserted": prospective_capture["inserted"],
        "prospective_candle_capture_errors": prospective_capture["errors"],
        "paper_knowledge_projections": paper_knowledge_projections,
        "paper_knowledge_reused": paper_knowledge_reused,
        "paper_knowledge_errors": paper_knowledge_errors,
        "paper_knowledge_closed_loop_errors": (
            paper_knowledge_closed_loop_errors
        ),
        "advisor_followup_rows": advisor_followup_rows,
        "advisor_followup_errors": advisor_followup_errors,
        "advisor_auto_hypotheses_queued": advisor_auto_hypotheses_queued,
        "advisor_auto_hypotheses_blocked": advisor_auto_hypotheses_blocked,
        "advisor_auto_errors": advisor_auto_errors,
        "advisor_auto_synthesis_calls": advisor_auto_synthesis_calls,
        "advisor_auto_synthesis_errors": advisor_auto_synthesis_errors,
        "advisor_issue_sync_errors": advisor_issue_sync_errors,
    }


async def run_forever() -> None:
    settings = get_settings()
    print(
        "[learning] started "
        f"enabled={settings.learning_enabled} "
        "auto_paper_analysis="
        f"{settings.learning_auto_paper_analysis_enabled} "
        "auto_strategy_evolution="
        f"{_auto_strategy_evolution_enabled(settings)} "
        "auto_loss_research="
        f"{getattr(settings, 'learning_auto_loss_research_enabled', False)} "
        "historical_research_discovery="
        f"{getattr(settings, 'learning_auto_historical_research_enabled', False)} "
        "historical_auto_precommit="
        f"{getattr(settings, 'learning_auto_historical_candidate_precommit_enabled', False)} "
        "prospective_candle_capture="
        f"{getattr(settings, 'learning_prospective_candle_capture_enabled', False)} "
        "advisor_followup="
        f"{getattr(settings, 'advisor_followup_enabled', False)} "
        "advisor_auto_hypothesis="
        f"{getattr(settings, 'advisor_auto_hypothesis_enabled', False)} "
        "advisor_ai_auto_synthesis="
        f"{getattr(settings, 'advisor_ai_auto_synthesis_enabled', False)} "
        f"horizons={settings.learning_horizon_list} "
        f"poll_seconds={settings.learning_poll_seconds}",
        flush=True,
    )

    while True:
        try:
            result = await run_learning_cycle()
            if settings.learning_enabled:
                print(
                    "[learning] cycle "
                    f"forward_labels={result['forward_labels']} "
                    "ai_shadow_outcomes="
                    f"{result['ai_shadow_outcomes']} "
                    f"trade_outcomes={result['trade_outcomes']} "
                    "confidence_calibration_observations="
                    f"{result['confidence_calibration_observations']} "
                    "confidence_calibration_runs="
                    f"{result['confidence_calibration_runs']} "
                    "confidence_calibration_errors="
                    f"{result['confidence_calibration_errors']} "
                    "lifecycle_r_outcomes="
                    f"{result['lifecycle_r_outcomes']} "
                    "paper_venue_shadow_outcomes="
                    f"{result['paper_venue_shadow_outcomes']} "
                    "paper_venue_shadow_errors="
                    f"{result['paper_venue_shadow_errors']} "
                    "paper_learning_analysis_runs="
                    f"{result['paper_learning_analysis_runs']} "
                    "paper_learning_analysis_reused="
                    f"{result['paper_learning_analysis_reused']} "
                    "paper_learning_analysis_skipped="
                    f"{result['paper_learning_analysis_skipped']} "
                    "paper_learning_analysis_errors="
                    f"{result['paper_learning_analysis_errors']} "
                    "auto_strategy_evolution_queued="
                    f"{result['auto_strategy_evolution_queued']} "
                    "auto_strategy_evolution_skipped="
                    f"{result['auto_strategy_evolution_skipped']} "
                    "auto_strategy_evolution_errors="
                    f"{result['auto_strategy_evolution_errors']} "
                    "historical_research_hypotheses_created="
                    f"{result['historical_research_hypotheses_created']} "
                    "historical_research_discovery_errors="
                    f"{result['historical_research_discovery_errors']} "
                    "historical_auto_precommits_created="
                    f"{result['historical_auto_precommits_created']} "
                    "historical_auto_precommit_errors="
                    f"{result['historical_auto_precommit_errors']} "
                    "prospective_candle_capture_inserted="
                    f"{result['prospective_candle_capture_inserted']} "
                    "prospective_candle_capture_errors="
                    f"{result['prospective_candle_capture_errors']} "
                    "paper_knowledge_projections="
                    f"{result['paper_knowledge_projections']} "
                    "paper_knowledge_reused="
                    f"{result['paper_knowledge_reused']} "
                    "paper_knowledge_errors="
                    f"{result['paper_knowledge_errors']} "
                    "paper_knowledge_closed_loop_errors="
                    f"{result['paper_knowledge_closed_loop_errors']} "
                    "advisor_followup_rows="
                    f"{result['advisor_followup_rows']} "
                    "advisor_followup_errors="
                    f"{result['advisor_followup_errors']} "
                    "advisor_auto_hypotheses_queued="
                    f"{result['advisor_auto_hypotheses_queued']} "
                    "advisor_auto_hypotheses_blocked="
                    f"{result['advisor_auto_hypotheses_blocked']} "
                    "advisor_auto_errors="
                    f"{result['advisor_auto_errors']} "
                    "advisor_auto_synthesis_calls="
                    f"{result.get('advisor_auto_synthesis_calls', 0)} "
                    "advisor_auto_synthesis_errors="
                    f"{result.get('advisor_auto_synthesis_errors', 0)}",
                    flush=True,
                )
        except LearningRepositoryError as exc:
            print(
                f"[learning] repository_error={exc}",
                flush=True,
            )
        except Exception as exc:
            print(
                f"[learning] unexpected_error={exc}",
                flush=True,
            )

        await asyncio.sleep(
            settings.learning_poll_seconds
        )


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument(
        "--once",
        action="store_true",
        help="Run one learning cycle and exit",
    )
    args = parser.parse_args()

    if args.once:
        result = asyncio.run(run_learning_cycle())
        print(
            "[learning] once "
            f"forward_labels={result['forward_labels']} "
            "ai_shadow_outcomes="
            f"{result['ai_shadow_outcomes']} "
            f"trade_outcomes={result['trade_outcomes']} "
            "confidence_calibration_observations="
            f"{result['confidence_calibration_observations']} "
            "confidence_calibration_runs="
            f"{result['confidence_calibration_runs']} "
            "confidence_calibration_errors="
            f"{result['confidence_calibration_errors']} "
            "lifecycle_r_outcomes="
            f"{result['lifecycle_r_outcomes']} "
            "paper_venue_shadow_outcomes="
            f"{result['paper_venue_shadow_outcomes']} "
            "paper_venue_shadow_errors="
            f"{result['paper_venue_shadow_errors']} "
            "paper_learning_analysis_runs="
            f"{result['paper_learning_analysis_runs']} "
            "paper_learning_analysis_reused="
            f"{result['paper_learning_analysis_reused']} "
            "paper_learning_analysis_skipped="
            f"{result['paper_learning_analysis_skipped']} "
            "paper_learning_analysis_errors="
            f"{result['paper_learning_analysis_errors']} "
            "auto_strategy_evolution_queued="
            f"{result['auto_strategy_evolution_queued']} "
            "auto_strategy_evolution_skipped="
            f"{result['auto_strategy_evolution_skipped']} "
            "auto_strategy_evolution_errors="
            f"{result['auto_strategy_evolution_errors']} "
            "paper_knowledge_projections="
            f"{result['paper_knowledge_projections']} "
            "paper_knowledge_reused="
            f"{result['paper_knowledge_reused']} "
            "paper_knowledge_errors="
            f"{result['paper_knowledge_errors']} "
            "paper_knowledge_closed_loop_errors="
            f"{result['paper_knowledge_closed_loop_errors']} "
            "advisor_followup_rows="
            f"{result['advisor_followup_rows']} "
            "advisor_auto_hypotheses_queued="
            f"{result['advisor_auto_hypotheses_queued']}",
            flush=True,
        )
        return

    asyncio.run(run_forever())


if __name__ == "__main__":
    main()
