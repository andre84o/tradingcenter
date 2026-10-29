from decimal import Decimal
from functools import lru_cache
from uuid import UUID

from pydantic import SecretStr, model_validator
from pydantic_settings import BaseSettings, SettingsConfigDict

from app.domain.models import ExecutionMode

# Candle intervals (minutes) the runtime market-data feed can fetch and
# store; QUANT_TIMEFRAMES, MACRO_STRUCTURE_TIMEFRAMES and the candle
# interval must be one of them. There is no 3h interval.
MARKET_DATA_CANDLE_INTERVALS = frozenset({1, 5, 15, 30, 60, 240, 1440, 10080, 21600})


# S2b (docs/self-improving-system-plan.md, "Stäng sidodörrarna"): the
# research gate thresholds are code. A setting (environment or constructor)
# may only tighten them; a looser value refuses to load, so a single .env
# line can no longer lower the bar a strategy has to clear. The floors equal
# the defaults and the VPS values verified on 2026-10-27. Window lengths,
# purge and embargo are not floored here: research profiles (the 1m
# profile) set them per run on purpose.
EVIDENCE_FLOORS_VERSION = "evidence-floors-v1"
EVIDENCE_MINIMUMS: dict[str, Decimal] = {
    "research_challenger_min_windows": Decimal("4"),
    "research_challenger_min_trades": Decimal("10"),
    "research_challenger_min_sharpe": Decimal("0.5"),
    "research_challenger_symbol_min_windows": Decimal("20"),
    "research_challenger_symbol_min_trades": Decimal("50"),
}
EVIDENCE_MAXIMUMS: dict[str, Decimal] = {
    "research_challenger_max_drawdown_pct": Decimal("20"),
    "research_max_volume_participation_pct": Decimal("0.10"),
}


def evidence_floor_violations(values: dict[str, object]) -> list[str]:
    """Settings that loosen a research gate below its code floor."""
    violations = []
    for name, floor in EVIDENCE_MINIMUMS.items():
        if name in values and Decimal(str(values[name])) < floor:
            violations.append(f"{name.upper()}={values[name]} is below the floor {floor}")
    for name, ceiling in EVIDENCE_MAXIMUMS.items():
        if name in values and Decimal(str(values[name])) > ceiling:
            violations.append(f"{name.upper()}={values[name]} is above the ceiling {ceiling}")
    return violations


class Settings(BaseSettings):
    model_config = SettingsConfigDict(
        env_file=".env",
        case_sensitive=False,
        extra="ignore",
    )

    app_env: str = "development"

    supabase_url: str = ""
    supabase_secret_key: str = ""
    database_backend: str = "supabase"
    database_url: str = ""

    openai_api_key: str = ""
    anthropic_api_key: str = ""
    gemini_api_key: str = ""
    deepseek_api_key: str = ""
    # Moonshot Kimi (OpenAI-compatible chat completions); only the Strategy
    # Lab AI panel's review step uses it.
    kimi_api_key: str = ""
    kimi_api_base_url: str = "https://api.moonshot.ai/v1"

    ai_hourly_spend_limit_usd: Decimal = Decimal("0")
    ai_daily_spend_limit_usd: Decimal = Decimal("0")

    ai_deepseek_hourly_soft_limit_usd: Decimal = Decimal("0")
    ai_deepseek_hourly_hard_limit_usd: Decimal = Decimal("0")
    ai_deepseek_daily_soft_limit_usd: Decimal = Decimal("0")
    ai_deepseek_daily_hard_limit_usd: Decimal = Decimal("0")

    ai_anthropic_hourly_soft_limit_usd: Decimal = Decimal("0")
    ai_anthropic_hourly_hard_limit_usd: Decimal = Decimal("0")
    ai_anthropic_daily_soft_limit_usd: Decimal = Decimal("0")
    ai_anthropic_daily_hard_limit_usd: Decimal = Decimal("0")

    ai_openai_hourly_soft_limit_usd: Decimal = Decimal("0")
    ai_openai_hourly_hard_limit_usd: Decimal = Decimal("0")
    ai_openai_daily_soft_limit_usd: Decimal = Decimal("0")
    ai_openai_daily_hard_limit_usd: Decimal = Decimal("0")

    ai_gemini_hourly_soft_limit_usd: Decimal = Decimal("0")
    ai_gemini_hourly_hard_limit_usd: Decimal = Decimal("0")
    ai_gemini_daily_soft_limit_usd: Decimal = Decimal("0")
    ai_gemini_daily_hard_limit_usd: Decimal = Decimal("0")

    deepseek_quant_enabled: bool = True
    claude_macro_enabled: bool = True
    claude_critic_enabled: bool = True
    openai_synthesis_enabled: bool = True
    # Agent Strategy Advisor v2. Both default off: the deterministic report
    # never needs them, AI only explains it, and queueing hands a proposal
    # to the existing research validation chain (never to PAPER/LIVE).
    advisor_ai_enabled: bool = False
    advisor_validation_queue_enabled: bool = False
    # Research Hub "Explain with AI": one DeepSeek Flash call per click
    # (research_explain role), budget guarded, cached per experiment version.
    research_explain_ai_enabled: bool = True
    # Test-Robot: one DeepSeek Flash analysis per finished validation batch
    # (Research Validation v2: blocks 1-4, never the holdout; legacy step
    # entries: per rejected or no-trade test), research_proposal role. Each
    # proposed change runs only after operator approval. At most
    # RESEARCH_AI_PROPOSAL_MAX_ANALYSES_PER_DAY batch analyses per rolling
    # 24 hours and RESEARCH_AI_PROPOSAL_MAX_PER_ANALYSIS changes each.
    research_ai_proposal_enabled: bool = True
    research_ai_proposal_max_analyses_per_day: int = 12
    research_ai_proposal_max_per_analysis: int = 3
    # Liquidity stress scenarios of the research risk analysis
    # (app.services.research_risk_analysis): empty for the defaults, else a
    # JSON list of {"name", "extra_spread_bps", "slippage_multiplier",
    # "fee_multiplier", "volume_factor", "min_fill_fraction",
    # "unfilled_exit_penalty_bps"}. Research only; never a PAPER/LIVE cost.
    research_liquidity_stress_scenarios: str = ""
    # Capability Center (docs/capability-center.md). "Analysera med AI" is
    # one capability_diagnosis (DeepSeek Flash) call per click, reused for
    # every issue with the same evidence; at most this many calls per issue
    # per 24 hours. The automatic analysis in the research worker is off by
    # default and limited per day.
    capability_diagnosis_ai_enabled: bool = True
    capability_diagnosis_max_calls_per_issue_per_day: int = 3
    capability_auto_diagnosis_enabled: bool = False
    capability_auto_diagnosis_daily_limit: int = 5
    # The operator whose research sources the automatic analysis reads
    # (Supabase user id). Empty keeps the automatic analysis off.
    capability_auto_diagnosis_owner_user_id: str = ""
    # Operator-approved AI code repair. Off by default: it needs a GitHub
    # token (actions:write, pull_requests:read, contents:read on this one
    # repository) to dispatch the capability-repair-agent workflow, and the
    # workflow needs ANTHROPIC_API_KEY as a GitHub secret. The agent runs in
    # GitHub Actions, never on the VPS, and ends in a draft pull request.
    capability_repair_agent_enabled: bool = False
    capability_repair_github_token: str = ""
    # HMAC key that signs each approved repair manifest; the same value is
    # the CAPABILITY_REPAIR_SIGNING_KEY secret of the GitHub environment
    # "capability-repair". Without it no repair is approved or dispatched.
    capability_repair_signing_key: str = ""
    capability_repair_github_repo: str = "andre84o/tradingcenter"
    capability_repair_workflow: str = "capability-repair-agent.yml"
    # Audience of the GitHub OIDC token the workflow presents when it asks
    # the API to authorize its run (one run per dispatch, while the job is
    # still open). Must match the workflow's CAPABILITY_REPAIR_OIDC_AUDIENCE.
    capability_repair_oidc_audience: str = "tradingcenter-capability-repair"
    capability_repair_budget_usd: float = 5.0
    capability_repair_poll_seconds: int = 300
    # The Test-Robot queue the Research Hub reads and appends to (the API
    # never runs a test; the robot does, nightly).
    research_orchestrator_queue_path: str = (
        "/var/lib/tradingcenter/research-orchestrator/queue.json"
    )
    # Strategy Lab discovery (strategy_discovery role, DeepSeek Flash): the
    # Test-Robot proposes new research strategies at most once per interval,
    # inside its own daily cost cap and the global AI budget. Off by default;
    # turning it off stops discovery only. Building and testing always need
    # the operator (STRATEGY_LAB_APPROVER_EMAILS; empty = nobody may approve).
    strategy_lab_discovery_enabled: bool = False
    # Owner's decision 2026-10-28: discovery as an AI panel (Claude Opus
    # designs, DeepSeek and Kimi review, Claude revises and decides); off =
    # the single strategy_discovery call. Needs KIMI_API_KEY and a daily
    # cost limit that fits the panel's reservations.
    strategy_lab_panel_enabled: bool = False
    # Owner's decision 2026-10-28: discovery follows a written research
    # brief (app.services.strategy_lab_brief); empty = none.
    strategy_lab_research_brief: str = "slow-trend-v2"
    strategy_lab_discovery_interval_hours: int = 24
    strategy_lab_max_proposals_per_run: int = 2
    strategy_lab_max_ai_calls_per_run: int = 2
    strategy_lab_daily_cost_limit_usd: Decimal = Decimal("0.50")
    strategy_lab_max_open_proposals: int = 6
    strategy_lab_timeframes: str = "1,5,15,30,60,180,240,1440"
    strategy_lab_extra_symbols: str = ""
    strategy_lab_approver_emails: str = ""
    # Who may request a full candidate validation from the Research Hub and
    # promote its result to Challenger (operator decision 2026-10-24: only
    # the owner). Empty = nobody (app.services.full_candidate_validation).
    challenger_approver_emails: str = ""
    # Knowledge-driven research chain (docs/strategy-lab-ai-discovery.md).
    # Supabase user ids whose research sources (books, videos, images, text)
    # Strategy Lab may read; empty = none (sources of different users are
    # never mixed without this explicit permission).
    strategy_lab_knowledge_owner_ids: str = ""
    strategy_lab_knowledge_max_items: int = 30
    strategy_lab_focus_count: int = 2
    # Research-only autopilot: builds validated proposals and queues bounded
    # historical tests without operator clicks. Off = everything manual.
    strategy_lab_autopilot_enabled: bool = False
    strategy_lab_autopilot_max_builds_per_run: int = 2
    strategy_lab_autopilot_max_pending_tests: int = 4
    strategy_lab_autopilot_max_retries: int = 1
    # Research robustness reports (docs/research-robustness.md): Volatility
    # Intelligence and Monte Carlo stress reports of finished Test-Robot
    # tests, computed by the robot from stored results. Off = only the
    # operator CLI (scripts/run_research_robustness.py) creates them.
    research_robustness_reports_enabled: bool = False
    research_robustness_max_entries_per_run: int = 2
    research_monte_carlo_simulations: int = 2000
    # Phase 3 autonomous learning integration. Both default off. The
    # autonomous hand-off needs the operator queue flag (same path, same
    # safety checks) and runs in the learning worker at most once per
    # interval, queueing at most the daily limit; it never calls an AI
    # provider. Follow-up only derives a ledger from persisted chain state.
    advisor_auto_hypothesis_enabled: bool = False
    advisor_auto_hypothesis_interval_hours: int = 24
    advisor_auto_hypothesis_daily_limit: int = 1
    advisor_inactivity_window_days: int = 90
    advisor_followup_enabled: bool = False
    # Automatic daily AI synthesis of the advisor report in the learning
    # worker. Default off; requires ADVISOR_AI_ENABLED and LEARNING_ENABLED.
    # At most one advisor-role call per interval and only when the report's
    # semantic fingerprint has no stored synthesis.
    advisor_ai_auto_synthesis_enabled: bool = False
    advisor_ai_auto_synthesis_interval_hours: int = 24
    # The deterministic advisor report is expensive (tens of evidence
    # queries over 90 days of decisions). The API keeps the last built
    # report per window for this many seconds and serves concurrent
    # requests from one build; 0 disables the cache. Read-only.
    advisor_report_cache_seconds: int = 120
    # Strategy Advisor issue ledger (migration 101). The API observes issues
    # whenever it builds a fresh default-window report; the learning worker
    # additionally observes once per interval and follows linked fix pull
    # requests when this flag is on (default off). Read-only towards PAPER,
    # LIVE, Risk Guard and genomes.
    advisor_issue_sync_enabled: bool = False
    advisor_issue_sync_interval_minutes: int = 60
    # Who may approve, reject, link or reopen an advisor issue action.
    # Comma-separated e-mails; empty allows no one (fail closed).
    advisor_issue_approver_emails: str = ""
    # "Analyze with AI" per issue (advisor_issue role, DeepSeek Flash,
    # ADVISOR_AI_ENABLED):
    # calls per issue per 24 h, invalid answers included.
    advisor_issue_ai_max_calls_per_issue_per_day: int = 3

    bea_api_key: str = ""
    bls_api_key: str = ""
    fred_api_key: str = ""
    fred_macro_enabled: bool = False
    fred_macro_series: str = (
        "FEDFUNDS,DGS2,DGS10,T10Y2Y,CPIAUCSL,PCEPILFE,"
        "T10YIE,GDPC1,UNRATE,PAYEMS,M2SL,VIXCLS,DTWEXBGS"
    )
    alpha_vantage_api_key: str = ""
    alpha_vantage_news_enabled: bool = False
    gdelt_news_enabled: bool = False
    trading_economics_api_key: str = ""
    trading_economics_calendar_enabled: bool = False
    sec_user_agent: str = ""

    execution_mode: ExecutionMode = ExecutionMode.PAPER
    day_max_hold_minutes: int = 1080
    swing_max_hold_minutes: int = 4320

    exchange_provider: str = "paper"
    live_trading_enabled: bool = False
    live_trading_confirmation: str = ""

    market_data_provider: str = "kraken"
    # Explicit PAPER-only opt-in. Never enables LIVE or submits real orders.
    okx_paper_cutover_enabled: bool = False
    market_data_symbols: str = "BTC/USD,ETH/USD"
    market_data_poll_seconds: int = 60
    market_data_candle_interval_minutes: int = 1
    market_data_candle_write_limit: int = 5
    market_data_order_book_levels: int = 10
    kraken_api_url: str = "https://api.kraken.com/0"
    kraken_websocket_url: str = "wss://ws.kraken.com/v2"
    realtime_execution_enabled: bool = False
    realtime_price_persist_seconds: float = 1.0
    realtime_position_refresh_seconds: float = 1.0
    realtime_price_stale_seconds: int = 5
    entry_market_reference_max_age_seconds: int = 10
    # P2: oldest SPOT price the colony exposure guard may value a position at.
    spot_valuation_max_price_age_seconds: int = 120

    quant_poll_seconds: int = 60
    quant_history_candles: int = 120
    quant_min_candles: int = 40
    quant_timeframes: str = "1,5,15,60"
    macro_structure_timeframes: str = "240,1440"

    intelligence_poll_seconds: int = 900
    macro_analysis_cache_seconds: int = 10800
    python_chief_trader_enabled: bool = True
    # PAPER colony and PAPER Shadow only (never replay): drop unavailable and
    # zero-valued components from the weighted_signal_v1 denominator.
    # "legacy-retained-v1" restores the genome policy everywhere.
    paper_score_normalization_policy: str = "paper-nonzero-contributors-v3"
    critic_high_risk_size_multiplier: Decimal = Decimal("0.50")
    market_event_feeds_enabled: bool = False
    news_research_enabled: bool = False
    news_cache_ttl_seconds: int = 3600
    market_event_max_age_hours: int = 24
    market_intel_snapshot_enabled: bool = False
    market_intel_snapshot_poll_seconds: int = 900
    market_intel_snapshot_max_age_seconds: int = 1800

    colony_poll_seconds: int = 60
    # S2 (docs/self-improving-system-plan.md, "Stäng sidodörrarna"): when
    # true, an agent that reaches the reproduction threshold no longer
    # clones a mutated child that trades at once without validation (and
    # with mutated risk parameters). Strategy evolution then reaches PAPER
    # only through the validated path (candidate -> Challenger -> Shadow ->
    # Promotion Gate). Default off: behaviour unchanged until the owner
    # turns it on.
    lifecycle_gated_reproduction_enabled: bool = False
    agent_birth_capital_usd: Decimal = Decimal("1000")
    colony_max_daily_loss_pct: Decimal = Decimal("0")
    colony_max_total_exposure_pct: Decimal = Decimal("0")

    # Agent #1 Autonomous Trader v1 (docs/agent1-autonomous-trader.md).
    # One agent, identified by its persistent id AND agent_number; every
    # other agent, LIVE and Research Replay are unaffected. All default off.
    agent1_autonomous_trader_enabled: bool = False
    agent1_autonomous_trader_agent_id: str = ""
    agent1_autonomous_trader_agent_number: int = 1
    agent1_autonomous_learning_enabled: bool = False
    agent1_autonomous_validation_enabled: bool = False

    learning_enabled: bool = False
    learning_auto_paper_analysis_enabled: bool = False
    learning_auto_strategy_evolution_enabled: bool = False
    learning_auto_loss_research_enabled: bool = False
    learning_auto_historical_research_enabled: bool = False
    learning_auto_historical_candidate_precommit_enabled: bool = False
    learning_prospective_candle_capture_enabled: bool = False
    learning_poll_seconds: int = 300
    learning_horizons_minutes: str = "15,30,60,240,1440"
    learning_decision_batch_size: int = 200

    research_learning_enabled: bool = False
    research_data_dir: str = "/opt/tradingcenter/data/research"
    research_max_upload_bytes: int = 8589934592
    research_max_image_upload_bytes: int = 20971520
    research_max_document_upload_bytes: int = 20971520
    research_max_source_text_chars: int = 12000
    # Research documents: parsing and storage
    # (docs/research-document-books.md). A PDF/EPUB is one `document`
    # source with no character cap; it is split into sections of at most
    # RESEARCH_DOCUMENT_SECTION_MAX_CHARS. Figures below
    # RESEARCH_DOCUMENT_IMAGE_MIN_PIXELS (width*height) are decoration;
    # at most RESEARCH_DOCUMENT_MAX_IMAGES figures are stored per document.
    research_document_section_max_chars: int = 24000
    research_document_max_images: int = 200
    research_document_image_min_pixels: int = 40000
    research_worker_poll_seconds: int = 10
    research_isolated_runner_enabled: bool = False
    research_auto_parameter_evolution_enabled: bool = False
    research_auto_challenger_enabled: bool = False
    research_runner_poll_seconds: int = 10
    research_walk_forward_workers: int = 1
    research_worker_lease_minutes: int = 360
    research_failed_retention_hours: int = 24
    research_transcription_model: str = "whisper-1"
    research_audio_chunk_seconds: int = 900
    research_transcription_timeout_seconds: int = 900
    research_media_timeout_seconds: int = 21600
    research_scene_threshold: float = 0.35
    research_periodic_frame_seconds: int = 10
    research_max_scene_frames: int = 500
    research_max_periodic_frames: int = 1200
    research_max_trigger_frames: int = 200
    research_frame_width: int = 1280
    research_vision_max_frames: int = 60
    research_vision_max_trigger_frames: int = 30
    research_vision_max_scene_frames: int = 20
    research_vision_batch_size: int = 4
    research_vision_min_spacing_seconds: float = 2.0
    # Research vision provider: "deepseek" (default, deepseek-flash with
    # image_url data URLs) or "gemini". Never switched automatically; a
    # provider failure follows the normal retry path.
    research_vision_provider: str = "deepseek"
    research_rule_max_evidence_chars: int = 60000
    research_rule_max_candidates: int = 6
    research_rule_review_enabled: bool = True
    # Research documents: section analysis and budget
    # (docs/research-document-books.md). Every document AI call reserves its
    # conservative maximum cost first; the daily cap covers all document
    # sources per UTC day, the source cap one source over all days.
    research_document_daily_cost_limit_usd: Decimal = Decimal("1.00")
    research_document_max_source_cost_usd: Decimal = Decimal("3.00")
    research_document_max_candidates: int = 24
    research_max_reextraction_attempts: int = 3
    research_validation_start_date: str = "2019-01-01"
    research_validation_end_date: str = "2026-07-01"
    research_backtest_days: int = 180
    research_walk_forward_train_days: int = 365
    research_walk_forward_test_days: int = 90
    research_walk_forward_purge_minutes: int = 1440
    research_walk_forward_embargo_days: int = 7
    # "train" (default): test windows start train_days after the range
    # start. "test_start": test windows tile the range itself (Research
    # Validation v2 blocks; the Test-Robot sets it per block entry).
    research_walk_forward_anchor: str = "train"
    research_max_volume_participation_pct: Decimal = Decimal("0.10")
    # Operator-verified OKX SPOT taker fee (fraction of notional) for
    # research backtests on OKX SPOT history (P8b, app.services.backtest_fees).
    # None means unverified and refuses such a backtest; Kraken backtests
    # keep PAPER_FEE_BPS.
    research_okx_spot_taker_fee_rate: Decimal | None = None
    # Which market's fee research on Kraken SPOT history charges
    # (app.services.backtest_fees). "kraken:SPOT" = PAPER_FEE_BPS;
    # "okx:FUTURES" = PAPER_FUTURES_TAKER_FEE_RATE, the owner's decision of
    # 2026-10-25 (Kraken prices, OKX costs, LONG and SHORT); refuses when
    # that rate is unset. Part of the checkpoint identity through the fee.
    research_backtest_fee_market: str = "kraken:SPOT"
    # S2 (owner decision 2026-10-27, docs/self-improving-system-plan.md 6b):
    # "okx-fees-v1" = only OKX fees, Kraken a candle source only
    # (app.services.backtest_fees). "legacy" keeps PAPER_FEE_BPS and
    # RESEARCH_BACKTEST_FEE_MARKET as before.
    fee_model: str = "legacy"
    research_challenger_min_windows: int = 4
    research_challenger_min_trades: int = 10
    research_challenger_max_drawdown_pct: Decimal = Decimal("20")
    # challenger-eligibility-v2 adds a risk-adjusted path (every symbol's
    # annualized window Sharpe >= this) next to v1's raw benchmark path.
    research_challenger_min_sharpe: Decimal = Decimal("0.5")
    research_challenger_eligibility_version: str = (
        "challenger-eligibility-v2"
    )
    # "all" (default): one verdict over every symbol, as before.
    # "per_symbol": each symbol gets its own verdict; a symbol below the
    # minimum sample is insufficient_data and excluded; the candidate is
    # validated when at least one symbol validates.
    research_challenger_symbol_mode: str = "all"
    research_challenger_symbol_min_windows: int = 20
    research_challenger_symbol_min_trades: int = 50
    research_entry_backfill_min_family_coverage: Decimal = Decimal("0.80")

    paper_shadow_enabled: bool = False
    paper_shadow_poll_seconds: int = 60
    paper_shadow_forward_horizon_minutes: int = 240
    paper_shadow_min_observations: int = 192
    # S4 step A (migration 120, docs/architecture.md, "PAPER Shadow
    # ledger"): each Shadow run also keeps a virtual paper account per side
    # (Risk Guard, fills, fees, equity). Measurement only; no gate reads it.
    paper_shadow_ledger_enabled: bool = False
    # S4 step B (owner decision 2026-10-28, migration 121, docs/architecture.md,
    # "Strategy contract and the Shadow ledger gate"): a Shadow run completes
    # only on a ready ledger and the Promotion Gate judges the ledger.
    paper_shadow_ledger_gate_enabled: bool = False
    # S4 step C (owner decision 2026-10-28, docs/architecture.md, "PAPER
    # probation against the strategy contract"): a validated strategy that
    # breaks its contract over 90 days fails in PAPER like a risk class
    # breach. Requires PAPER_RISK_CLASSES_ENABLED.
    paper_strategy_probation_enabled: bool = False
    paper_promotion_gate_enabled: bool = False
    paper_champion_activation_enabled: bool = False
    paper_automatic_rollback_enabled: bool = False
    paper_champion_health_halt_enabled: bool = False
    paper_champion_execution_enabled: bool = False
    # Owner decision 2026-10-25: an agent with an active operator strategy
    # assignment (scripts/assign_agent_strategy.py) runs that research
    # strategy in PAPER without the Champion path. Off = such an agent holds.
    paper_operator_strategy_execution_enabled: bool = False
    # S2 (docs/self-improving-system-plan.md): a BUY is held unless the
    # agent's genome is exactly the strategy version it points at
    # (colony.strategy_version_binding_refusal). Exits are never held.
    paper_strategy_version_required: bool = False
    # S2 (owner decision 2026-10-27; app.services.risk_classes, migration
    # 117): the system gives every agent a risk class (LOW/NORMAL/HIGH) that
    # replaces the genome's risk per trade and largest position, retires an
    # agent past its class drawdown and derives the colony caps.
    paper_risk_classes_enabled: bool = False
    # Autonomous chain (owner decision 2026-10-27): the paper-shadow worker
    # promotes validated candidates to Challenger with a system decision
    # (operator_manual_challenger.promote_autonomously), at most this many
    # per cycle. Same refusals and gates as the operator path.
    autonomous_challenger_promotion_enabled: bool = False
    autonomous_challenger_max_per_cycle: int = 1
    # Autonomous replacement (owner decision 2026-10-27, migration 119): the
    # colony gives an agent the risk classes paused the next validated
    # strategy through the operator assignment path, starting in LOW
    # (app.services.autonomous_replacement). Trades only with
    # PAPER_OPERATOR_STRATEGY_EXECUTION_ENABLED, like every operator agent.
    paper_autonomous_replacement_enabled: bool = False
    # Owner decision 2026-10-26: PAPER runs a rule-spec genome's validated
    # research_exit_policy.partial_exit (scale-out at +trigger_r R) next to
    # the ATR trail (paper_research_exits). Needs migration 115. Off = the
    # activation check refuses such a genome, as before.
    paper_research_partial_exit_enabled: bool = False
    paper_experiment_runtime_enabled: bool = False

    cors_allowed_origins: str = "http://localhost:3000"

    paper_fee_bps: Decimal = Decimal("40")
    paper_slippage_bps: Decimal = Decimal("5")

    paper_venue_shadow_enabled: bool = False
    paper_venue_shadow_liquidity_mode: str = "taker"
    okx_shadow_maker_fee_bps: Decimal = Decimal("10")
    okx_shadow_taker_fee_bps: Decimal = Decimal("20")
    okx_shadow_slippage_bps: Decimal = Decimal("5")
    okx_shadow_profile_version: str = (
        "okx-eea-spot-regular-2026-09-25-v1"
    )
    okx_api_url: str = "https://eea.okx.com"
    okx_websocket_url: str = "wss://wseea.okx.com/ws/v5/public"
    okx_demo_websocket_url: str = (
        "wss://wseeapap.okx.com/ws/v5/public"
    )
    okx_venue_observer_enabled: bool = False
    okx_venue_observer_instruments: str = (
        "BTC-USDT,ETH-USDT"
    )
    okx_venue_observer_persist_seconds: float = 10.0

    # OKX EEA FUTURES / X-Perps (docs/okx-futures-long-short.md). All off.
    # OKX EEA answered 403 to Python-urllib and 200 to this explicit agent.
    okx_http_user_agent: str = "TradingCenter-ConnectivityCheck/1.0"
    okx_futures_market_data_enabled: bool = False
    okx_futures_account_read_enabled: bool = False
    okx_futures_symbols: str = "BTC/USD:XPERP,ETH/USD:XPERP"
    # Optional pins "BTC/USD:XPERP=BTC-USD_UM_XPERP-310404,..."; a pin must
    # still be a live instrument on OKX.
    okx_futures_instrument_pins: str = ""
    okx_futures_max_market_age_seconds: Decimal = Decimal("10")
    # Operator-verified contract terms. "unverified" blocks PAPER futures.
    okx_futures_funding_model: str = "unverified"
    # Settlement currencies verified for valuation in the USD PAPER ledger.
    okx_futures_verified_settle_currencies: str = ""
    okx_readonly_api_key: SecretStr = SecretStr("")
    okx_readonly_api_secret: SecretStr = SecretStr("")
    okx_readonly_api_passphrase: SecretStr = SecretStr("")
    # Futures PAPER execution (phase C, docs/okx-futures-long-short.md).
    # The flag gates only risk-increasing operations (OPEN/INCREASE);
    # REDUCE/CLOSE and liquidation of existing positions stay possible so a
    # position is never trapped. Requires simulated PAPER, the paper
    # exchange provider, LIVE off and OKX futures market data on.
    paper_futures_execution_enabled: bool = False
    # The futures maintenance worker (funding, stop-loss/take-profit,
    # liquidation; tradingcenter-futures-paper.service, P10). It refuses to
    # start without this flag, and the worker watchdog restarts it only
    # while it is set. Futures adds require it: no position may open
    # without the worker that monitors it.
    paper_futures_worker_enabled: bool = False
    # Operator-verified OKX fee rates (fractions of notional). None means
    # unverified and blocks futures adds (fee_schedule_unverified). A
    # negative maker rate is a rebate.
    paper_futures_maker_fee_rate: Decimal | None = None
    paper_futures_taker_fee_rate: Decimal | None = None
    paper_futures_slippage_bps: Decimal = Decimal("5")
    paper_futures_reduce_fallback_slippage_bps: Decimal = Decimal("25")
    paper_futures_reduce_fallback_max_age_seconds: Decimal = Decimal("120")
    paper_futures_fx_max_age_seconds: Decimal = Decimal("30")
    paper_futures_funding_mark_max_gap_seconds: Decimal = Decimal("300")
    paper_futures_liquidation_fee_rate: Decimal = Decimal("0")
    paper_futures_allow_top_of_book_fill: bool = True
    # Gross SPOT + FUTURES notional (at mark) <= net equity x this. It can
    # only tighten today's 100 %; leverage never enlarges exposure.
    paper_futures_max_combined_exposure_pct: Decimal = Decimal("1.0")
    # P4 market-risk caps on futures adds (owner's decision 2026-10-24); each
    # can only be tightened by the environment, never loosened.
    paper_futures_max_spread_bps: Decimal = Decimal("10")
    paper_futures_max_slippage_bps: Decimal = Decimal("20")
    paper_futures_max_paying_funding_rate: Decimal = Decimal("0.001")
    paper_futures_min_liquidation_distance_pct: Decimal = Decimal("0.15")

    def ai_provider_budget_limits(
        self,
        provider: str,
    ) -> dict[str, Decimal]:
        normalized = provider.strip().lower()
        if normalized not in {
            "deepseek",
            "anthropic",
            "openai",
            "gemini",
        }:
            return {
                "hourly_soft": Decimal("0"),
                "hourly_hard": Decimal("0"),
                "daily_soft": Decimal("0"),
                "daily_hard": Decimal("0"),
            }
        return {
            "hourly_soft": getattr(
                self,
                f"ai_{normalized}_hourly_soft_limit_usd",
            ),
            "hourly_hard": getattr(
                self,
                f"ai_{normalized}_hourly_hard_limit_usd",
            ),
            "daily_soft": getattr(
                self,
                f"ai_{normalized}_daily_soft_limit_usd",
            ),
            "daily_hard": getattr(
                self,
                f"ai_{normalized}_daily_hard_limit_usd",
            ),
        }

    def ai_role_enabled(self, role: str) -> bool:
        normalized = role.strip().lower()
        if normalized == "quant":
            return self.deepseek_quant_enabled
        if normalized == "macro":
            return self.claude_macro_enabled
        if normalized == "critic":
            return self.claude_critic_enabled
        if normalized == "synthesis":
            return self.openai_synthesis_enabled
        if normalized in {"advisor", "advisor_issue"}:
            return self.advisor_ai_enabled
        if normalized == "research_explain":
            return self.research_explain_ai_enabled
        if normalized == "research_proposal":
            return self.research_ai_proposal_enabled
        if normalized == "strategy_discovery":
            return self.strategy_lab_discovery_enabled
        if normalized.startswith("strategy_panel_"):
            return self.strategy_lab_discovery_enabled and self.strategy_lab_panel_enabled
        if normalized == "capability_diagnosis":
            return self.capability_diagnosis_ai_enabled
        return True

    @property
    def fred_macro_series_list(self) -> list[str]:
        values: list[str] = []
        seen: set[str] = set()
        for raw in self.fred_macro_series.split(","):
            series_id = raw.strip().upper()
            if series_id and series_id not in seen:
                values.append(series_id)
                seen.add(series_id)
        return values

    @property
    def advisor_issue_approver_email_list(self) -> list[str]:
        return [
            email.strip().lower()
            for email in self.advisor_issue_approver_emails.split(",")
            if email.strip()
        ]

    @property
    def challenger_approver_email_list(self) -> list[str]:
        return [
            email.strip().lower()
            for email in self.challenger_approver_emails.split(",")
            if email.strip()
        ]

    @property
    def strategy_lab_approver_email_list(self) -> list[str]:
        return [
            email.strip().lower()
            for email in self.strategy_lab_approver_emails.split(",")
            if email.strip()
        ]

    @property
    def strategy_lab_knowledge_owner_id_list(self) -> list[str]:
        return [
            owner.strip().lower()
            for owner in self.strategy_lab_knowledge_owner_ids.split(",")
            if owner.strip()
        ]

    @property
    def market_data_symbol_list(self) -> list[str]:
        return [
            symbol.strip().upper()
            for symbol in self.market_data_symbols.split(",")
            if symbol.strip()
        ]

    @staticmethod
    def _parse_timeframes(value: str) -> list[int]:
        values: list[int] = []
        for raw in value.split(","):
            raw = raw.strip()
            if not raw:
                continue
            values.append(int(raw))
        return values

    @property
    def okx_futures_symbol_list(self) -> list[str]:
        symbols = []
        for raw in self.okx_futures_symbols.split(","):
            symbol = raw.strip().upper()
            if symbol and symbol not in symbols:
                symbols.append(symbol)
        return symbols

    @property
    def okx_futures_instrument_pin_map(self) -> dict[str, str]:
        pins: dict[str, str] = {}
        for raw in self.okx_futures_instrument_pins.split(","):
            item = raw.strip()
            if not item:
                continue
            symbol, sep, instrument_id = item.partition("=")
            symbol = symbol.strip().upper()
            instrument_id = instrument_id.strip()
            if not sep or not symbol or not instrument_id or symbol in pins:
                raise ValueError(
                    "OKX_FUTURES_INSTRUMENT_PINS must be "
                    "SYMBOL=INSTRUMENT_ID pairs without duplicates"
                )
            pins[symbol] = instrument_id
        return pins

    @property
    def okx_futures_verified_settle_currency_set(self) -> frozenset[str]:
        return frozenset(
            item.strip().upper()
            for item in self.okx_futures_verified_settle_currencies.split(",")
            if item.strip()
        )

    @property
    def okx_venue_observer_instrument_list(self) -> list[str]:
        values: list[str] = []
        seen: set[str] = set()
        for raw in self.okx_venue_observer_instruments.split(","):
            instrument = raw.strip().upper()
            if instrument and instrument not in seen:
                values.append(instrument)
                seen.add(instrument)
        return values

    @property
    def quant_timeframe_list(self) -> list[int]:
        return self._parse_timeframes(
            self.quant_timeframes
        )

    @property
    def macro_structure_timeframe_list(self) -> list[int]:
        return self._parse_timeframes(
            self.macro_structure_timeframes
        )

    @property
    def learning_horizon_list(self) -> list[int]:
        return self._parse_timeframes(
            self.learning_horizons_minutes
        )

    @property
    def cors_allowed_origin_list(self) -> list[str]:
        return [
            value.strip()
            for value in self.cors_allowed_origins.split(",")
            if value.strip()
        ]

    @property
    def analysis_timeframe_list(self) -> list[int]:
        return list(
            dict.fromkeys(
                [
                    *self.quant_timeframe_list,
                    *self.macro_structure_timeframe_list,
                ]
            )
        )

    @model_validator(mode="after")
    def validate_settings(self) -> "Settings":
        backend = self.database_backend.strip().lower()
        if backend not in {"supabase", "postgres"}:
            raise ValueError(
                "DATABASE_BACKEND must be supabase or postgres"
            )
        self.database_backend = backend
        if backend == "postgres" and not self.database_url.strip():
            raise ValueError(
                "DATABASE_URL is required when DATABASE_BACKEND=postgres"
            )

        for name, value, low, high in (
            ("STRATEGY_LAB_DISCOVERY_INTERVAL_HOURS", self.strategy_lab_discovery_interval_hours, 1, 24 * 30),
            ("STRATEGY_LAB_MAX_PROPOSALS_PER_RUN", self.strategy_lab_max_proposals_per_run, 1, 5),
            ("STRATEGY_LAB_MAX_AI_CALLS_PER_RUN", self.strategy_lab_max_ai_calls_per_run, 1, 3),
            ("STRATEGY_LAB_MAX_OPEN_PROPOSALS", self.strategy_lab_max_open_proposals, 1, 50),
            ("STRATEGY_LAB_KNOWLEDGE_MAX_ITEMS", self.strategy_lab_knowledge_max_items, 5, 80),
            ("STRATEGY_LAB_FOCUS_COUNT", self.strategy_lab_focus_count, 1, 4),
            ("STRATEGY_LAB_AUTOPILOT_MAX_BUILDS_PER_RUN", self.strategy_lab_autopilot_max_builds_per_run, 1, 10),
            ("STRATEGY_LAB_AUTOPILOT_MAX_PENDING_TESTS", self.strategy_lab_autopilot_max_pending_tests, 1, 20),
            ("STRATEGY_LAB_AUTOPILOT_MAX_RETRIES", self.strategy_lab_autopilot_max_retries, 0, 3),
            ("RESEARCH_ROBUSTNESS_MAX_ENTRIES_PER_RUN", self.research_robustness_max_entries_per_run, 1, 10),
            ("RESEARCH_MONTE_CARLO_SIMULATIONS", self.research_monte_carlo_simulations, 100, 10_000),
        ):
            if not low <= value <= high:
                raise ValueError(f"{name} must be between {low} and {high}")
        if self.strategy_lab_daily_cost_limit_usd < Decimal("0"):
            raise ValueError("STRATEGY_LAB_DAILY_COST_LIMIT_USD cannot be negative")
        for owner in self.strategy_lab_knowledge_owner_id_list:
            try:
                UUID(owner)
            except ValueError as exc:
                raise ValueError(
                    "STRATEGY_LAB_KNOWLEDGE_OWNER_IDS must be Supabase user ids (UUIDs)"
                ) from exc

        if self.paper_venue_shadow_liquidity_mode.strip().lower() not in {
            "maker",
            "taker",
        }:
            raise ValueError(
                "PAPER_VENUE_SHADOW_LIQUIDITY_MODE must be maker or taker"
            )
        self.paper_venue_shadow_liquidity_mode = (
            self.paper_venue_shadow_liquidity_mode.strip().lower()
        )
        if min(
            self.okx_shadow_maker_fee_bps,
            self.okx_shadow_taker_fee_bps,
            self.okx_shadow_slippage_bps,
        ) < Decimal("0"):
            raise ValueError(
                "OKX shadow fee/slippage bps cannot be negative"
            )
        if max(
            self.okx_shadow_maker_fee_bps,
            self.okx_shadow_taker_fee_bps,
            self.okx_shadow_slippage_bps,
        ) > Decimal("1000"):
            raise ValueError(
                "OKX shadow fee/slippage bps cannot exceed 1000"
            )
        if self.paper_venue_shadow_enabled and backend != "postgres":
            raise ValueError(
                "PAPER_VENUE_SHADOW_ENABLED requires "
                "DATABASE_BACKEND=postgres"
            )
        default_okx_profile = (
            "okx-eea-spot-regular-2026-09-25-v1"
        )
        if (
            self.okx_shadow_profile_version == default_okx_profile
            and (
                self.okx_shadow_maker_fee_bps != Decimal("10")
                or self.okx_shadow_taker_fee_bps != Decimal("20")
                or self.okx_shadow_slippage_bps != Decimal("5")
            )
        ):
            raise ValueError(
                "Changing the frozen default OKX shadow economics "
                "requires a new OKX_SHADOW_PROFILE_VERSION"
            )

        if self.okx_venue_observer_persist_seconds <= 0:
            raise ValueError(
                "OKX_VENUE_OBSERVER_PERSIST_SECONDS must be positive"
            )
        if (
            self.okx_venue_observer_enabled
            and backend != "postgres"
        ):
            raise ValueError(
                "OKX_VENUE_OBSERVER_ENABLED requires "
                "DATABASE_BACKEND=postgres"
            )
        if self.okx_venue_observer_enabled:
            instruments = self.okx_venue_observer_instrument_list
            if not instruments:
                raise ValueError(
                    "OKX_VENUE_OBSERVER_INSTRUMENTS cannot be empty"
                )
            for instrument in instruments:
                parts = instrument.split("-")
                if (
                    len(parts) != 2
                    or not parts[0]
                    or not parts[1]
                ):
                    raise ValueError(
                        "OKX venue observer instruments must "
                        "use BASE-QUOTE"
                    )
            if not self.okx_websocket_url.startswith(
                ("ws://", "wss://")
            ):
                raise ValueError(
                    "OKX_WEBSOCKET_URL must be a WebSocket URL"
                )

        if min(
            self.paper_shadow_poll_seconds,
            self.paper_shadow_forward_horizon_minutes,
            self.paper_shadow_min_observations,
        ) <= 0:
            raise ValueError(
                "PAPER Shadow poll, horizon and observation minimum "
                "must be positive"
            )
        if (
            self.paper_champion_activation_enabled
            and backend != "postgres"
        ):
            raise ValueError(
                "PAPER_CHAMPION_ACTIVATION_ENABLED requires "
                "DATABASE_BACKEND=postgres"
            )
        if self.paper_shadow_enabled and backend != "postgres":
            raise ValueError(
                "PAPER_SHADOW_ENABLED requires DATABASE_BACKEND=postgres"
            )
        if (
            self.paper_promotion_gate_enabled
            and not self.paper_shadow_enabled
        ):
            raise ValueError(
                "PAPER_PROMOTION_GATE_ENABLED requires "
                "PAPER_SHADOW_ENABLED=true"
            )
        if (
            self.paper_strategy_probation_enabled
            and not self.paper_risk_classes_enabled
        ):
            raise ValueError(
                "PAPER_STRATEGY_PROBATION_ENABLED requires "
                "PAPER_RISK_CLASSES_ENABLED=true"
            )
        if self.paper_shadow_ledger_gate_enabled and not (
            self.paper_shadow_ledger_enabled
            and self.paper_promotion_gate_enabled
        ):
            raise ValueError(
                "PAPER_SHADOW_LEDGER_GATE_ENABLED requires "
                "PAPER_SHADOW_LEDGER_ENABLED=true and "
                "PAPER_PROMOTION_GATE_ENABLED=true"
            )
        if (
            self.paper_champion_activation_enabled
            and not self.paper_promotion_gate_enabled
        ):
            raise ValueError(
                "PAPER_CHAMPION_ACTIVATION_ENABLED requires "
                "PAPER_PROMOTION_GATE_ENABLED=true"
            )
        if (
            self.paper_automatic_rollback_enabled
            and not self.paper_champion_activation_enabled
        ):
            raise ValueError(
                "PAPER_AUTOMATIC_ROLLBACK_ENABLED requires "
                "PAPER_CHAMPION_ACTIVATION_ENABLED=true"
            )
        if (
            self.paper_champion_health_halt_enabled
            and not self.paper_automatic_rollback_enabled
        ):
            raise ValueError(
                "PAPER_CHAMPION_HEALTH_HALT_ENABLED requires "
                "PAPER_AUTOMATIC_ROLLBACK_ENABLED=true"
            )
        if (
            self.paper_champion_execution_enabled
            and not self.paper_champion_activation_enabled
        ):
            raise ValueError(
                "PAPER_CHAMPION_EXECUTION_ENABLED requires "
                "PAPER_CHAMPION_ACTIVATION_ENABLED=true"
            )
        if (
            self.paper_champion_execution_enabled
            and self.execution_mode != ExecutionMode.PAPER
        ):
            raise ValueError(
                "PAPER_CHAMPION_EXECUTION_ENABLED requires "
                "EXECUTION_MODE=paper"
            )

        if min(
            self.ai_hourly_spend_limit_usd,
            self.ai_daily_spend_limit_usd,
        ) < Decimal("0"):
            raise ValueError("AI spend limits cannot be negative")
        ai_budget_enabled = (
            self.ai_hourly_spend_limit_usd > Decimal("0")
            or self.ai_daily_spend_limit_usd > Decimal("0")
        )
        if ai_budget_enabled and backend != "postgres":
            raise ValueError(
                "AI spend limits require DATABASE_BACKEND=postgres"
            )
        if (
            self.ai_hourly_spend_limit_usd > Decimal("0")
            and self.ai_daily_spend_limit_usd > Decimal("0")
            and self.ai_hourly_spend_limit_usd
            > self.ai_daily_spend_limit_usd
        ):
            raise ValueError(
                "AI_HOURLY_SPEND_LIMIT_USD cannot exceed "
                "AI_DAILY_SPEND_LIMIT_USD"
            )

        provider_budget_enabled = False
        for provider in (
            "deepseek",
            "anthropic",
            "openai",
            "gemini",
        ):
            limits = self.ai_provider_budget_limits(provider)
            values = list(limits.values())
            if min(values) < Decimal("0"):
                raise ValueError(
                    "AI provider spend limits cannot be negative: "
                    f"{provider}"
                )
            if any(value > Decimal("0") for value in values):
                provider_budget_enabled = True
            for window in ("hourly", "daily"):
                soft = limits[f"{window}_soft"]
                hard = limits[f"{window}_hard"]
                if soft > Decimal("0") and hard <= Decimal("0"):
                    raise ValueError(
                        f"AI {provider} {window} soft limit requires "
                        "a hard limit"
                    )
                if (
                    soft > Decimal("0")
                    and hard > Decimal("0")
                    and soft > hard
                ):
                    raise ValueError(
                        f"AI {provider} {window} soft limit cannot "
                        "exceed hard limit"
                    )
            if (
                limits["hourly_hard"] > Decimal("0")
                and limits["daily_hard"] > Decimal("0")
                and limits["hourly_hard"] > limits["daily_hard"]
            ):
                raise ValueError(
                    f"AI {provider} hourly hard limit cannot exceed "
                    "daily hard limit"
                )
            if (
                limits["hourly_soft"] > Decimal("0")
                and limits["daily_soft"] > Decimal("0")
                and limits["hourly_soft"] > limits["daily_soft"]
            ):
                raise ValueError(
                    f"AI {provider} hourly soft limit cannot exceed "
                    "daily soft limit"
                )

        if provider_budget_enabled and backend != "postgres":
            raise ValueError(
                "AI provider spend limits require "
                "DATABASE_BACKEND=postgres"
            )

        if self.day_max_hold_minutes <= 0 or self.swing_max_hold_minutes <= 0:
            raise ValueError("Maximum holding time must be greater than zero")

        self.market_data_provider = (
            self.market_data_provider.strip().lower()
        )
        if not self.market_data_provider:
            raise ValueError("MARKET_DATA_PROVIDER cannot be empty")

        if self.okx_paper_cutover_enabled or (
            self.market_data_provider == "okx"
            and self.execution_mode == ExecutionMode.PAPER
        ):
            if self.market_data_provider != "okx":
                raise ValueError(
                    "OKX cutover requires MARKET_DATA_PROVIDER=okx"
                )
            if not self.okx_paper_cutover_enabled:
                raise ValueError(
                    "OKX PAPER is not approved: "
                    "OKX_PAPER_CUTOVER_ENABLED=false"
                )
            if (
                self.execution_mode != ExecutionMode.PAPER
                or self.live_trading_enabled
                or self.exchange_provider.lower() != "paper"
                or backend != "postgres"
            ):
                raise ValueError(
                    "OKX cutover requires simulated PAPER, PostgreSQL, "
                    "and LIVE_TRADING_ENABLED=false"
                )
            if set(self.market_data_symbol_list) != {
                "BTC/USDC", "ETH/USDC"
            } or len(self.market_data_symbol_list) != 2:
                raise ValueError(
                    "OKX PAPER requires exactly BTC/USDC,ETH/USDC"
                )
            if (
                self.paper_fee_bps != self.okx_shadow_taker_fee_bps
                or self.paper_slippage_bps != self.okx_shadow_slippage_bps
            ):
                raise ValueError(
                    "OKX PAPER costs must match reviewed shadow taker "
                    "fees/slippage; set PAPER_FEE_BPS and "
                    "PAPER_SLIPPAGE_BPS explicitly"
                )
            if not self.okx_websocket_url.startswith("wss://"):
                raise ValueError(
                    "OKX PAPER requires authenticated TLS WebSocket URL"
                )

        self._validate_okx_futures()

        if self.market_data_poll_seconds < 10:
            raise ValueError("MARKET_DATA_POLL_SECONDS must be at least 10")

        if self.realtime_price_persist_seconds <= 0:
            raise ValueError("REALTIME_PRICE_PERSIST_SECONDS must be positive")
        if self.realtime_position_refresh_seconds <= 0:
            raise ValueError("REALTIME_POSITION_REFRESH_SECONDS must be positive")
        if self.realtime_price_stale_seconds < 2:
            raise ValueError("REALTIME_PRICE_STALE_SECONDS must be at least 2")
        if not 2 <= self.entry_market_reference_max_age_seconds <= 300:
            raise ValueError(
                "ENTRY_MARKET_REFERENCE_MAX_AGE_SECONDS must be between 2 and 300"
            )
        if not 10 <= self.spot_valuation_max_price_age_seconds <= 3600:
            raise ValueError(
                "SPOT_VALUATION_MAX_PRICE_AGE_SECONDS must be between 10 and 3600"
            )
        if self.realtime_execution_enabled:
            if backend != "postgres":
                raise ValueError("REALTIME_EXECUTION_ENABLED requires DATABASE_BACKEND=postgres")
            if (
                self.market_data_provider == "kraken"
                and not self.kraken_websocket_url.startswith(
                    ("ws://", "wss://")
                )
            ):
                raise ValueError(
                    "KRAKEN_WEBSOCKET_URL must be a WebSocket URL"
                )

        if self.market_data_candle_interval_minutes not in MARKET_DATA_CANDLE_INTERVALS:
            raise ValueError("Unsupported market-data candle interval")

        if self.market_data_candle_write_limit <= 0:
            raise ValueError("MARKET_DATA_CANDLE_WRITE_LIMIT must be positive")

        if not 1 <= self.market_data_order_book_levels <= 500:
            raise ValueError(
                "MARKET_DATA_ORDER_BOOK_LEVELS must be between 1 and 500"
            )

        if not self.market_data_symbol_list:
            raise ValueError("MARKET_DATA_SYMBOLS cannot be empty")

        if self.quant_poll_seconds < 10:
            raise ValueError("QUANT_POLL_SECONDS must be at least 10")

        if self.quant_min_candles < 35:
            raise ValueError("QUANT_MIN_CANDLES must be at least 35")

        if self.quant_history_candles < self.quant_min_candles:
            raise ValueError(
                "QUANT_HISTORY_CANDLES must be >= QUANT_MIN_CANDLES"
            )

        supported_intervals = MARKET_DATA_CANDLE_INTERVALS
        if not self.quant_timeframe_list:
            raise ValueError("QUANT_TIMEFRAMES cannot be empty")
        if any(
            interval not in supported_intervals
            for interval in self.quant_timeframe_list
        ):
            raise ValueError("QUANT_TIMEFRAMES contains an unsupported interval")

        if not self.macro_structure_timeframe_list:
            raise ValueError(
                "MACRO_STRUCTURE_TIMEFRAMES cannot be empty"
            )
        if any(
            interval not in supported_intervals
            for interval in self.macro_structure_timeframe_list
        ):
            raise ValueError(
                "MACRO_STRUCTURE_TIMEFRAMES contains an unsupported interval"
            )

        if self.intelligence_poll_seconds < 60:
            raise ValueError("INTELLIGENCE_POLL_SECONDS must be at least 60")
        if self.macro_analysis_cache_seconds < 7200:
            raise ValueError(
                "MACRO_ANALYSIS_CACHE_SECONDS must be at least 7200"
            )
        if not (
            Decimal("0")
            < self.critic_high_risk_size_multiplier
            <= Decimal("1")
        ):
            raise ValueError(
                "CRITIC_HIGH_RISK_SIZE_MULTIPLIER must be > 0 and <= 1"
            )

        if self.news_cache_ttl_seconds < self.intelligence_poll_seconds:
            raise ValueError(
                "NEWS_CACHE_TTL_SECONDS must be >= INTELLIGENCE_POLL_SECONDS"
            )

        if not 1 <= self.market_event_max_age_hours <= 168:
            raise ValueError(
                "MARKET_EVENT_MAX_AGE_HOURS must be between 1 and 168"
            )
        if (
            self.trading_economics_calendar_enabled
            and not self.trading_economics_api_key.strip()
        ):
            raise ValueError(
                "TRADING_ECONOMICS_CALENDAR_ENABLED requires "
                "TRADING_ECONOMICS_API_KEY"
            )
        if self.market_intel_snapshot_poll_seconds < 60:
            raise ValueError(
                "MARKET_INTEL_SNAPSHOT_POLL_SECONDS must be at least 60"
            )
        if (
            self.market_intel_snapshot_max_age_seconds
            < self.market_intel_snapshot_poll_seconds
        ):
            raise ValueError(
                "MARKET_INTEL_SNAPSHOT_MAX_AGE_SECONDS must be >= "
                "MARKET_INTEL_SNAPSHOT_POLL_SECONDS"
            )
        if (
            self.market_intel_snapshot_enabled
            and backend != "postgres"
        ):
            raise ValueError(
                "MARKET_INTEL_SNAPSHOT_ENABLED requires "
                "DATABASE_BACKEND=postgres"
            )

        if self.colony_poll_seconds < 10:
            raise ValueError("COLONY_POLL_SECONDS must be at least 10")
        if not Decimal("0") <= self.colony_max_daily_loss_pct <= Decimal("1"):
            raise ValueError(
                "COLONY_MAX_DAILY_LOSS_PCT must be between 0 and 1"
            )
        if not (
            Decimal("0")
            <= self.colony_max_total_exposure_pct
            <= Decimal("1")
        ):
            raise ValueError(
                "COLONY_MAX_TOTAL_EXPOSURE_PCT must be between 0 and 1"
            )

        if self.learning_poll_seconds < 60:
            raise ValueError(
                "LEARNING_POLL_SECONDS must be at least 60"
            )
        horizons = self.learning_horizon_list
        if not horizons or any(
            horizon <= 0 for horizon in horizons
        ):
            raise ValueError(
                "LEARNING_HORIZONS_MINUTES must contain positive values"
            )
        if len(set(horizons)) != len(horizons):
            raise ValueError(
                "LEARNING_HORIZONS_MINUTES cannot contain duplicates"
            )
        if self.learning_decision_batch_size <= 0:
            raise ValueError(
                "LEARNING_DECISION_BATCH_SIZE must be positive"
            )
        if self.learning_enabled and backend != "postgres":
            raise ValueError(
                "LEARNING_ENABLED requires DATABASE_BACKEND=postgres"
            )
        if (
            self.learning_auto_paper_analysis_enabled
            and not self.learning_enabled
        ):
            raise ValueError(
                "LEARNING_AUTO_PAPER_ANALYSIS_ENABLED requires "
                "LEARNING_ENABLED=true"
            )
        if (
            self.learning_auto_strategy_evolution_enabled
            and not self.learning_auto_paper_analysis_enabled
        ):
            raise ValueError(
                "LEARNING_AUTO_STRATEGY_EVOLUTION_ENABLED requires "
                "LEARNING_AUTO_PAPER_ANALYSIS_ENABLED=true"
            )
        if (
            self.learning_auto_loss_research_enabled
            and not self.learning_auto_strategy_evolution_enabled
        ):
            raise ValueError(
                "LEARNING_AUTO_LOSS_RESEARCH_ENABLED requires "
                "LEARNING_AUTO_STRATEGY_EVOLUTION_ENABLED=true"
            )
        if (
            self.learning_auto_historical_research_enabled
            and not self.learning_enabled
        ):
            raise ValueError(
                "LEARNING_AUTO_HISTORICAL_RESEARCH_ENABLED requires "
                "LEARNING_ENABLED=true"
            )
        if (
            self.learning_auto_historical_research_enabled
            and backend != "postgres"
        ):
            raise ValueError(
                "LEARNING_AUTO_HISTORICAL_RESEARCH_ENABLED requires "
                "DATABASE_BACKEND=postgres"
            )
        if (
            self.learning_prospective_candle_capture_enabled
            and (
                not self.learning_enabled
                or not self.learning_auto_historical_research_enabled
                or not self.learning_auto_historical_candidate_precommit_enabled
                or backend != "postgres"
            )
        ):
            raise ValueError(
                "LEARNING_PROSPECTIVE_CANDLE_CAPTURE_ENABLED requires "
                "LEARNING_ENABLED, LEARNING_AUTO_HISTORICAL_RESEARCH_ENABLED, "
                "LEARNING_AUTO_HISTORICAL_CANDIDATE_PRECOMMIT_ENABLED "
                "and DATABASE_BACKEND=postgres"
            )
        if self.advisor_auto_hypothesis_enabled and not self.learning_enabled:
            raise ValueError(
                "ADVISOR_AUTO_HYPOTHESIS_ENABLED requires LEARNING_ENABLED=true"
            )
        if (
            self.advisor_auto_hypothesis_enabled
            and not self.advisor_validation_queue_enabled
        ):
            raise ValueError(
                "ADVISOR_AUTO_HYPOTHESIS_ENABLED requires "
                "ADVISOR_VALIDATION_QUEUE_ENABLED=true"
            )
        if (
            self.advisor_auto_hypothesis_enabled
            and not self.advisor_followup_enabled
        ):
            # Autonomous hypotheses must be followed up: without the ledger
            # a not-supported or inconclusive result is never learned from.
            raise ValueError(
                "ADVISOR_AUTO_HYPOTHESIS_ENABLED requires "
                "ADVISOR_FOLLOWUP_ENABLED=true"
            )
        if self.advisor_followup_enabled and not self.learning_enabled:
            raise ValueError(
                "ADVISOR_FOLLOWUP_ENABLED requires LEARNING_ENABLED=true"
            )
        if self.advisor_auto_hypothesis_interval_hours < 1:
            raise ValueError(
                "ADVISOR_AUTO_HYPOTHESIS_INTERVAL_HOURS must be at least 1"
            )
        if not 0 <= self.advisor_auto_hypothesis_daily_limit <= 5:
            raise ValueError(
                "ADVISOR_AUTO_HYPOTHESIS_DAILY_LIMIT must be between 0 and 5"
            )
        if not 14 <= self.advisor_inactivity_window_days <= 120:
            raise ValueError(
                "ADVISOR_INACTIVITY_WINDOW_DAYS must be between 14 and 120"
            )
        if self.advisor_ai_auto_synthesis_enabled and not self.advisor_ai_enabled:
            raise ValueError(
                "ADVISOR_AI_AUTO_SYNTHESIS_ENABLED requires ADVISOR_AI_ENABLED=true"
            )
        if self.advisor_ai_auto_synthesis_enabled and not self.learning_enabled:
            raise ValueError(
                "ADVISOR_AI_AUTO_SYNTHESIS_ENABLED requires LEARNING_ENABLED=true"
            )
        if not 1 <= self.advisor_ai_auto_synthesis_interval_hours <= 168:
            raise ValueError(
                "ADVISOR_AI_AUTO_SYNTHESIS_INTERVAL_HOURS must be between 1 and 168"
            )
        if not 0 <= self.advisor_report_cache_seconds <= 3600:
            raise ValueError(
                "ADVISOR_REPORT_CACHE_SECONDS must be between 0 and 3600"
            )
        if self.advisor_issue_sync_enabled and not self.learning_enabled:
            raise ValueError(
                "ADVISOR_ISSUE_SYNC_ENABLED requires LEARNING_ENABLED=true"
            )
        if not 5 <= self.advisor_issue_sync_interval_minutes <= 1440:
            raise ValueError(
                "ADVISOR_ISSUE_SYNC_INTERVAL_MINUTES must be between 5 and 1440"
            )
        if not 0 <= self.advisor_issue_ai_max_calls_per_issue_per_day <= 10:
            raise ValueError(
                "ADVISOR_ISSUE_AI_MAX_CALLS_PER_ISSUE_PER_DAY must be between 0 and 10"
            )
        if self.agent1_autonomous_trader_enabled:
            try:
                UUID(str(self.agent1_autonomous_trader_agent_id).strip())
            except ValueError as exc:
                raise ValueError(
                    "AGENT1_AUTONOMOUS_TRADER_ENABLED requires "
                    "AGENT1_AUTONOMOUS_TRADER_AGENT_ID to be the agent UUID"
                ) from exc
            if self.agent1_autonomous_trader_agent_number < 1:
                raise ValueError(
                    "AGENT1_AUTONOMOUS_TRADER_AGENT_NUMBER must be positive"
                )
            if self.execution_mode != ExecutionMode.PAPER:
                raise ValueError(
                    "AGENT1_AUTONOMOUS_TRADER_ENABLED is PAPER-only"
                )
        if (
            self.agent1_autonomous_learning_enabled
            and not (
                self.agent1_autonomous_trader_enabled
                and self.learning_enabled
            )
        ):
            raise ValueError(
                "AGENT1_AUTONOMOUS_LEARNING_ENABLED requires "
                "AGENT1_AUTONOMOUS_TRADER_ENABLED=true and LEARNING_ENABLED=true"
            )
        if (
            self.agent1_autonomous_validation_enabled
            and not (
                self.agent1_autonomous_trader_enabled
                and self.research_isolated_runner_enabled
            )
        ):
            raise ValueError(
                "AGENT1_AUTONOMOUS_VALIDATION_ENABLED requires "
                "AGENT1_AUTONOMOUS_TRADER_ENABLED=true and "
                "RESEARCH_ISOLATED_RUNNER_ENABLED=true"
            )
        if (
            self.research_auto_parameter_evolution_enabled
            and not self.research_isolated_runner_enabled
        ):
            raise ValueError(
                "RESEARCH_AUTO_PARAMETER_EVOLUTION_ENABLED requires "
                "RESEARCH_ISOLATED_RUNNER_ENABLED=true"
            )
        if (
            self.research_auto_challenger_enabled
            and not self.research_isolated_runner_enabled
        ):
            raise ValueError(
                "RESEARCH_AUTO_CHALLENGER_ENABLED requires "
                "RESEARCH_ISOLATED_RUNNER_ENABLED=true"
            )

        if (
            self.research_learning_enabled
            and not self.database_url.strip()
        ):
            raise ValueError(
                "DATABASE_URL is required when "
                "RESEARCH_LEARNING_ENABLED=true"
            )
        if self.research_max_upload_bytes <= 0:
            raise ValueError(
                "RESEARCH_MAX_UPLOAD_BYTES must be positive"
            )
        if self.research_max_image_upload_bytes <= 0:
            raise ValueError(
                "RESEARCH_MAX_IMAGE_UPLOAD_BYTES must be positive"
            )
        if self.research_max_document_upload_bytes <= 0:
            raise ValueError(
                "RESEARCH_MAX_DOCUMENT_UPLOAD_BYTES must be positive"
            )
        if self.research_max_source_text_chars < 1000:
            raise ValueError(
                "RESEARCH_MAX_SOURCE_TEXT_CHARS must be at least 1000"
            )
        # Research documents: parsing and storage
        if not 1000 <= self.research_document_section_max_chars <= 60000:
            raise ValueError(
                "RESEARCH_DOCUMENT_SECTION_MAX_CHARS must be between "
                "1000 and 60000"
            )
        if not 0 <= self.research_document_max_images <= 2000:
            raise ValueError(
                "RESEARCH_DOCUMENT_MAX_IMAGES must be between 0 and 2000"
            )
        if self.research_document_image_min_pixels < 0:
            raise ValueError(
                "RESEARCH_DOCUMENT_IMAGE_MIN_PIXELS must not be negative"
            )
        if self.research_worker_poll_seconds < 3:
            raise ValueError(
                "RESEARCH_WORKER_POLL_SECONDS must be at least 3"
            )
        if self.research_runner_poll_seconds < 3:
            raise ValueError(
                "RESEARCH_RUNNER_POLL_SECONDS must be at least 3"
            )
        if not 1 <= self.research_walk_forward_workers <= 3:
            raise ValueError(
                "RESEARCH_WALK_FORWARD_WORKERS must be between 1 and 3"
            )
        if self.research_worker_lease_minutes < 10:
            raise ValueError(
                "RESEARCH_WORKER_LEASE_MINUTES must be at least 10"
            )
        if self.research_failed_retention_hours < 1:
            raise ValueError(
                "RESEARCH_FAILED_RETENTION_HOURS must be at least 1"
            )
        if self.research_transcription_model != "whisper-1":
            raise ValueError(
                "RESEARCH_TRANSCRIPTION_MODEL currently must be whisper-1"
            )
        if not 60 <= self.research_audio_chunk_seconds <= 1800:
            raise ValueError(
                "RESEARCH_AUDIO_CHUNK_SECONDS must be between 60 and 1800"
            )
        if self.research_transcription_timeout_seconds < 60:
            raise ValueError(
                "RESEARCH_TRANSCRIPTION_TIMEOUT_SECONDS must be at least 60"
            )
        if self.research_media_timeout_seconds < 600:
            raise ValueError(
                "RESEARCH_MEDIA_TIMEOUT_SECONDS must be at least 600"
            )
        if not 0 < self.research_scene_threshold < 1:
            raise ValueError(
                "RESEARCH_SCENE_THRESHOLD must be between 0 and 1"
            )
        if self.research_periodic_frame_seconds < 2:
            raise ValueError(
                "RESEARCH_PERIODIC_FRAME_SECONDS must be at least 2"
            )
        if min(
            self.research_max_scene_frames,
            self.research_max_periodic_frames,
            self.research_max_trigger_frames,
        ) <= 0:
            raise ValueError(
                "Research frame limits must be positive"
            )
        if not 320 <= self.research_frame_width <= 1920:
            raise ValueError(
                "RESEARCH_FRAME_WIDTH must be between 320 and 1920"
            )
        if self.research_vision_max_frames <= 0:
            raise ValueError(
                "RESEARCH_VISION_MAX_FRAMES must be positive"
            )
        if min(
            self.research_vision_max_trigger_frames,
            self.research_vision_max_scene_frames,
        ) < 0:
            raise ValueError(
                "Research vision frame quotas cannot be negative"
            )
        if self.research_vision_batch_size not in {1, 2, 3, 4, 5, 6, 8}:
            raise ValueError(
                "RESEARCH_VISION_BATCH_SIZE must be 1-6 or 8"
            )
        if not 0 <= self.research_vision_min_spacing_seconds <= 30:
            raise ValueError(
                "RESEARCH_VISION_MIN_SPACING_SECONDS must be between 0 and 30"
            )
        # Research vision provider
        self.research_vision_provider = (
            str(self.research_vision_provider or "").strip().lower()
        )
        if self.research_vision_provider not in {"deepseek", "gemini"}:
            raise ValueError(
                "RESEARCH_VISION_PROVIDER must be deepseek or gemini"
            )
        if self.research_rule_max_evidence_chars < 10000:
            raise ValueError(
                "RESEARCH_RULE_MAX_EVIDENCE_CHARS must be at least 10000"
            )
        if not 1 <= self.research_rule_max_candidates <= 12:
            raise ValueError(
                "RESEARCH_RULE_MAX_CANDIDATES must be between 1 and 12"
            )
        # Research documents: section analysis and budget
        if self.research_document_daily_cost_limit_usd <= 0:
            raise ValueError(
                "RESEARCH_DOCUMENT_DAILY_COST_LIMIT_USD must be positive"
            )
        if self.research_document_max_source_cost_usd <= 0:
            raise ValueError(
                "RESEARCH_DOCUMENT_MAX_SOURCE_COST_USD must be positive"
            )
        if not 1 <= self.research_document_max_candidates <= 100:
            raise ValueError(
                "RESEARCH_DOCUMENT_MAX_CANDIDATES must be between 1 and 100"
            )
        try:
            from datetime import date
            validation_start = date.fromisoformat(
                self.research_validation_start_date
            )
            validation_end = date.fromisoformat(
                self.research_validation_end_date
            )
        except ValueError as exc:
            raise ValueError(
                "Research validation dates must use YYYY-MM-DD"
            ) from exc
        if validation_end <= validation_start:
            raise ValueError(
                "RESEARCH_VALIDATION_END_DATE must be after start date"
            )
        if self.research_backtest_days <= 0:
            raise ValueError(
                "RESEARCH_BACKTEST_DAYS must be positive"
            )
        if min(
            self.research_walk_forward_train_days,
            self.research_walk_forward_test_days,
            self.research_challenger_min_windows,
            self.research_challenger_min_trades,
        ) <= 0:
            raise ValueError(
                "Research validation window/trade limits must be positive"
            )
        violations = evidence_floor_violations({
            name: getattr(self, name)
            for name in (*EVIDENCE_MINIMUMS, *EVIDENCE_MAXIMUMS)
        })
        if violations:
            raise ValueError(
                f"Research gates may only be tightened ({EVIDENCE_FLOORS_VERSION}): "
                + "; ".join(violations)
            )
        if self.research_walk_forward_purge_minutes < 0:
            raise ValueError(
                "RESEARCH_WALK_FORWARD_PURGE_MINUTES cannot be negative"
            )
        if self.research_walk_forward_embargo_days < 0:
            raise ValueError(
                "RESEARCH_WALK_FORWARD_EMBARGO_DAYS cannot be negative"
            )
        if self.research_walk_forward_anchor not in {"train", "test_start"}:
            raise ValueError(
                "RESEARCH_WALK_FORWARD_ANCHOR must be train or test_start"
            )
        if not 1 <= self.research_ai_proposal_max_analyses_per_day <= 200:
            raise ValueError(
                "RESEARCH_AI_PROPOSAL_MAX_ANALYSES_PER_DAY must be between 1 and 200"
            )
        if not 1 <= self.research_ai_proposal_max_per_analysis <= 5:
            raise ValueError(
                "RESEARCH_AI_PROPOSAL_MAX_PER_ANALYSIS must be between 1 and 5"
            )
        from app.services.research_risk_analysis import (
            ResearchRiskAnalysisError,
            parse_stress_scenarios,
        )

        try:
            parse_stress_scenarios(self.research_liquidity_stress_scenarios)
        except ResearchRiskAnalysisError as exc:
            raise ValueError(
                f"RESEARCH_LIQUIDITY_STRESS_SCENARIOS is invalid: {exc}"
            ) from exc
        if not (
            Decimal("0")
            < self.research_challenger_max_drawdown_pct
            <= Decimal("100")
        ):
            raise ValueError(
                "RESEARCH_CHALLENGER_MAX_DRAWDOWN_PCT must be > 0 and <= 100"
            )
        if self.research_challenger_min_sharpe <= Decimal("0"):
            raise ValueError(
                "RESEARCH_CHALLENGER_MIN_SHARPE must be positive"
            )
        if self.research_challenger_eligibility_version not in {
            "challenger-eligibility-v1",
            "challenger-eligibility-v2",
        }:
            raise ValueError(
                "RESEARCH_CHALLENGER_ELIGIBILITY_VERSION must be "
                "challenger-eligibility-v1 or challenger-eligibility-v2"
            )
        if self.paper_score_normalization_policy not in {
            "legacy-retained-v1",
            "paper-nonzero-contributors-v3",
        }:
            raise ValueError(
                "PAPER_SCORE_NORMALIZATION_POLICY must be legacy-retained-v1 "
                "or paper-nonzero-contributors-v3"
            )
        if self.research_challenger_symbol_mode not in {"all", "per_symbol"}:
            raise ValueError(
                "RESEARCH_CHALLENGER_SYMBOL_MODE must be all or per_symbol"
            )
        if (
            self.research_challenger_symbol_min_windows < 1
            or self.research_challenger_symbol_min_trades < 1
        ):
            raise ValueError(
                "RESEARCH_CHALLENGER_SYMBOL_MIN_WINDOWS and "
                "RESEARCH_CHALLENGER_SYMBOL_MIN_TRADES must be >= 1"
            )

        if self.agent_birth_capital_usd <= 0:
            raise ValueError("AGENT_BIRTH_CAPITAL_USD must be positive")

        if (
            self.research_max_volume_participation_pct <= Decimal("0")
            or self.research_max_volume_participation_pct > Decimal("1")
        ):
            raise ValueError(
                "RESEARCH_MAX_VOLUME_PARTICIPATION_PCT must be > 0 and <= 1"
            )

        if not Decimal("0") <= self.paper_fee_bps <= Decimal("1000"):
            raise ValueError("PAPER_FEE_BPS must be between 0 and 1000")

        if not Decimal("0") <= self.paper_slippage_bps <= Decimal("1000"):
            raise ValueError("PAPER_SLIPPAGE_BPS must be between 0 and 1000")

        if self.execution_mode == ExecutionMode.LIVE:
            if not self.live_trading_enabled:
                raise ValueError(
                    "LIVE mode requires LIVE_TRADING_ENABLED=true"
                )
            if self.live_trading_confirmation != "ENABLE_REAL_MONEY":
                raise ValueError(
                    "LIVE mode requires LIVE_TRADING_CONFIRMATION=ENABLE_REAL_MONEY"
                )
            if self.exchange_provider.lower() == "paper":
                raise ValueError("LIVE mode cannot use the paper exchange provider")

        return self


    def _validate_okx_futures(self) -> None:
        from app.services.market_data.okx_futures import FUTURES_SYMBOLS

        if not self.okx_http_user_agent.strip():
            raise ValueError("OKX_HTTP_USER_AGENT cannot be empty")
        self._validate_paper_futures_execution()
        funding_model = self.okx_futures_funding_model.strip().lower()
        if funding_model not in {"unverified", "none", "periodic"}:
            raise ValueError(
                "OKX_FUTURES_FUNDING_MODEL must be unverified, none or periodic"
            )
        self.okx_futures_funding_model = funding_model
        if self.okx_futures_max_market_age_seconds <= Decimal("0"):
            raise ValueError(
                "OKX_FUTURES_MAX_MARKET_AGE_SECONDS must be positive"
            )
        unknown = [
            symbol
            for symbol in self.okx_futures_symbol_list
            if symbol not in FUTURES_SYMBOLS
        ]
        if unknown:
            raise ValueError(
                f"Unsupported OKX_FUTURES_SYMBOLS: {','.join(unknown)}"
            )
        pins = self.okx_futures_instrument_pin_map
        if set(pins) - set(self.okx_futures_symbol_list):
            raise ValueError(
                "OKX_FUTURES_INSTRUMENT_PINS names a symbol that is not in "
                "OKX_FUTURES_SYMBOLS"
            )
        futures_on = (
            self.okx_futures_market_data_enabled
            or self.okx_futures_account_read_enabled
        )
        if futures_on:
            if (
                self.live_trading_enabled
                or self.execution_mode != ExecutionMode.PAPER
                or self.exchange_provider.lower() != "paper"
            ):
                raise ValueError(
                    "OKX futures data requires simulated PAPER and "
                    "LIVE_TRADING_ENABLED=false"
                )
            if not self.okx_api_url.startswith("https://"):
                raise ValueError("OKX futures data requires an https OKX_API_URL")
        if self.okx_futures_account_read_enabled:
            if not self.okx_futures_market_data_enabled:
                raise ValueError(
                    "OKX_FUTURES_ACCOUNT_READ_ENABLED requires "
                    "OKX_FUTURES_MARKET_DATA_ENABLED=true"
                )
            if not all(
                secret.get_secret_value().strip()
                for secret in (
                    self.okx_readonly_api_key,
                    self.okx_readonly_api_secret,
                    self.okx_readonly_api_passphrase,
                )
            ):
                raise ValueError(
                    "OKX_FUTURES_ACCOUNT_READ_ENABLED requires "
                    "OKX_READONLY_API_KEY, OKX_READONLY_API_SECRET and "
                    "OKX_READONLY_API_PASSPHRASE"
                )

    def _validate_paper_futures_execution(self) -> None:
        maker = self.paper_futures_maker_fee_rate
        taker = self.paper_futures_taker_fee_rate
        if maker is not None and not (
            Decimal("-0.001") <= maker <= Decimal("0.01")
        ):
            raise ValueError(
                "PAPER_FUTURES_MAKER_FEE_RATE must be between -0.001 and 0.01"
            )
        if taker is not None and not (
            Decimal("0") <= taker <= Decimal("0.01")
        ):
            raise ValueError(
                "PAPER_FUTURES_TAKER_FEE_RATE must be between 0 and 0.01"
            )
        if self.fee_model not in {"legacy", "okx-fees-v1"}:
            raise ValueError("FEE_MODEL must be legacy or okx-fees-v1")
        if (
            self.fee_model == "okx-fees-v1"
            and self.research_okx_spot_taker_fee_rate is not None
            and self.research_okx_spot_taker_fee_rate * Decimal("10000")
            != self.okx_shadow_taker_fee_bps
        ):
            # One OKX SPOT fee: a second, different value refuses to load.
            raise ValueError(
                "FEE_MODEL=okx-fees-v1: RESEARCH_OKX_SPOT_TAKER_FEE_RATE must "
                "equal OKX_SHADOW_TAKER_FEE_BPS / 10000"
            )
        if self.research_backtest_fee_market not in {"kraken:SPOT", "okx:FUTURES"}:
            raise ValueError(
                "RESEARCH_BACKTEST_FEE_MARKET must be kraken:SPOT or okx:FUTURES"
            )
        spot = self.research_okx_spot_taker_fee_rate
        if spot is not None and not Decimal("0") <= spot <= Decimal("0.01"):
            raise ValueError(
                "RESEARCH_OKX_SPOT_TAKER_FEE_RATE must be between 0 and 0.01"
            )
        for name, value in (
            ("PAPER_FUTURES_SLIPPAGE_BPS", self.paper_futures_slippage_bps),
            (
                "PAPER_FUTURES_REDUCE_FALLBACK_SLIPPAGE_BPS",
                self.paper_futures_reduce_fallback_slippage_bps,
            ),
        ):
            if not Decimal("0") <= value <= Decimal("500"):
                raise ValueError(f"{name} must be between 0 and 500")
        for name, value in (
            (
                "PAPER_FUTURES_REDUCE_FALLBACK_MAX_AGE_SECONDS",
                self.paper_futures_reduce_fallback_max_age_seconds,
            ),
            (
                "PAPER_FUTURES_FX_MAX_AGE_SECONDS",
                self.paper_futures_fx_max_age_seconds,
            ),
            (
                "PAPER_FUTURES_FUNDING_MARK_MAX_GAP_SECONDS",
                self.paper_futures_funding_mark_max_gap_seconds,
            ),
        ):
            if not Decimal("0") < value <= Decimal("86400"):
                raise ValueError(f"{name} must be > 0 and <= 86400")
        if not (
            Decimal("0")
            <= self.paper_futures_liquidation_fee_rate
            <= Decimal("0.05")
        ):
            raise ValueError(
                "PAPER_FUTURES_LIQUIDATION_FEE_RATE must be between 0 and 0.05"
            )
        if not (
            Decimal("0")
            < self.paper_futures_max_combined_exposure_pct
            <= Decimal("1")
        ):
            raise ValueError(
                "PAPER_FUTURES_MAX_COMBINED_EXPOSURE_PCT must be > 0 and <= 1"
            )
        # P4 caps: the decided value is the loosest allowed.
        for name, low, high in (
            ("paper_futures_max_spread_bps", Decimal("0"), Decimal("10")),
            ("paper_futures_max_slippage_bps", Decimal("0"), Decimal("20")),
        ):
            if not low < getattr(self, name) <= high:
                raise ValueError(f"{name.upper()} must be > {low} and <= {high}")
        if not (
            Decimal("0")
            <= self.paper_futures_max_paying_funding_rate
            <= Decimal("0.001")
        ):
            raise ValueError(
                "PAPER_FUTURES_MAX_PAYING_FUNDING_RATE must be between 0 and 0.001"
            )
        if not (
            Decimal("0.15")
            <= self.paper_futures_min_liquidation_distance_pct
            < Decimal("1")
        ):
            raise ValueError(
                "PAPER_FUTURES_MIN_LIQUIDATION_DISTANCE_PCT must be >= 0.15 and < 1"
            )
        if self.paper_futures_execution_enabled:
            if (
                self.execution_mode != ExecutionMode.PAPER
                or self.exchange_provider.strip().lower() != "paper"
                or self.live_trading_enabled
            ):
                raise ValueError(
                    "PAPER_FUTURES_EXECUTION_ENABLED requires "
                    "EXECUTION_MODE=paper, EXCHANGE_PROVIDER=paper and "
                    "LIVE_TRADING_ENABLED=false"
                )
            if not self.okx_futures_market_data_enabled:
                raise ValueError(
                    "PAPER_FUTURES_EXECUTION_ENABLED requires "
                    "OKX_FUTURES_MARKET_DATA_ENABLED=true"
                )
            # Settlement currency and fee group are read from the account
            # view (the public list reports USD; this account settles USDC).
            if not self.okx_futures_account_read_enabled:
                raise ValueError(
                    "PAPER_FUTURES_EXECUTION_ENABLED requires "
                    "OKX_FUTURES_ACCOUNT_READ_ENABLED=true"
                )
            if not self.paper_futures_worker_enabled:
                raise ValueError(
                    "PAPER_FUTURES_EXECUTION_ENABLED requires "
                    "PAPER_FUTURES_WORKER_ENABLED=true"
                )
        if (
            self.paper_futures_worker_enabled
            and not self.okx_futures_market_data_enabled
        ):
            # Market data itself requires simulated PAPER and LIVE off.
            raise ValueError(
                "PAPER_FUTURES_WORKER_ENABLED requires "
                "OKX_FUTURES_MARKET_DATA_ENABLED=true"
            )


@lru_cache
def get_settings() -> Settings:
    return Settings()
