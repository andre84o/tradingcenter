# TradingCenter

TradingCenter is an autonomous crypto-trading research platform with two separate layers:

- **Next.js / Vercel**: authenticated dashboard, observability, agent genealogy, PnL and AI-cost reporting.
- **Python / VPS**: market ingestion, AI analysis, risk controls, colony lifecycle and exchange execution.

## Project status

Current phase: **the controlled self-learning loop has reached its explicit STOP/review point; improve observability and then resume only targeted historical validation of frozen hypotheses before any PAPER strategy change or LIVE implementation**.

### Done

- Supabase-authenticated Next.js dashboard and protected FastAPI API.
- PAPER monitoring dashboard with same-baseline daily PnL/risk telemetry, colony exposure, global plus provider-specific hourly/daily AI-budget usage, provider soft/hard budget status, current Quant/Macro/Critic provider state, AI-shadow baseline edge and database-activity freshness indicators.
- Agent Replay Trading Chart v1: authenticated Live/Replay candlestick view backed by persisted PostgreSQL candles, PAPER positions, agent decisions and Risk Guard records. Live chart windows blend `public.historical_candles` with `public.market_candles`, preferring live rows on overlapping timestamps, and expose 4h/24h/7d/30d range controls with a 12k-candle density guard. It overlays BUY/SELL, actual entry/SL/TP, point-in-time support/resistance and a clearly research-only `take_profit:t1.50` target while exposing score, confidence, regime, rationale, event risk and critic state. The chart is read-only and has no trading authority.
- AI Contamination Probe v1: diagnostic-only masked historical probes for the active DeepSeek/Claude roles before any Historical Behavioral Replay is treated as useful. It separates model contamination from system leakage, stores exact masked inputs/prompts/raw outputs/tokens/cost/evidence, treats system leakage as a hard invalidation, and deliberately maps a clean-looking probe to `INCONCLUSIVE` rather than proof of cleanliness. Probe results are `NOT_ELIGIBLE` for Evidence Policy, Learning Decision Layer, Challenger/Champion promotion or PAPER mutation. See `docs/ai-contamination-probe.md`.
- Core PAPER worker health from systemd for Quant, Intelligence, Learning and Colony, plus an opt-in root-run watchdog timer that retries workers left failed/inactive after normal `Restart=always` recovery.
- Selectable TradingCenter data backend: the repository default remains Supabase REST, while VPS services can use local PostgreSQL 17 with `DATABASE_BACKEND=postgres` after schema/data verification. Supabase Auth remains separate from the application-data backend.
- Kraken public market-data ingestion for BTC/USD and ETH/USD.
- Deterministic 1m / 5m / 15m / 60m trading Quant Engine plus separate 4h / 1d macro market-structure snapshots.
- Point-in-time Market Regime Engine v2 that labels direction (trend up/down, range, transition) plus normalized volatility state (compressed/normal/expanded) from already-closed snapshots. The regime is metadata-only for PAPER decisions and backtests; it does not change scores or entry permissions.
- Post-Trade Learning Engine + Forward Outcome Labeler v1 for local PostgreSQL. It labels BUY/SELL/HOLD decisions at 15m/30m/1h/4h/24h, records MFE/MAE and barrier-first-hit outcomes, reconstructs completed long-only PAPER position episodes from immutable fills, stores net trade outcomes with entry regime/genome context, and shadow-scores DeepSeek Quant, Claude Sonnet 5 Macro and actually-called Claude Sonnet 5 Critic outputs against later market returns. Historical Kimi Macro rows remain available for before/after comparison. It is disabled by default and cannot alter strategy behavior.
- Loss/Path Failure Analyzer v1 reconstructs completed losing PAPER trades from 1m candles, computes paper-friction-aware break-even, cost-adjusted MFE, giveback and timing/path metrics, and classifies primary failure plus diagnostic tags. It is observation-only: it can propose hypothesis families for later fixed-entry counterfactual replay, but it cannot create candidates, start experiments, mutate PAPER, or promote strategies.
- Entry Failure Analyzer v1.1 consumes a frozen Loss/Path run and analyzes only complete `NO_OPPORTUNITY_LOSS` trades. It now computes per-trade failure-family testability before diagnosing: `ENTRY_FEATURES_COMPLETE/PARTIAL/INSUFFICIENT` is coverage metadata, while `INSUFFICIENT_ENTRY_FEATURES` is used only when no failure is detected and at least one supported family cannot be tested. Every trade records `testable_failure_families`, `untestable_failure_families`, required/missing features and explicit missing reasons. Deterministic regime metadata may be reconstructed only from the exact persisted entry `quant_context` after point-in-time validation; current AI/model outputs and current strategy defaults are never replayed into old trades. `NO_CLEAR_ENTRY_FAILURE` is therefore reserved for trades where all supported families were testable and none fired. The analyzer remains observation-only: it creates no candidate or experiment, starts no historical walk-forward, and cannot mutate PAPER or promote strategies.
- Fixed-Entry Counterfactual Replay v1 consumes one frozen Loss/Path run, re-validates each 1m path, freezes fee/slippage/provider provenance, and evaluates deterministic friction-relative breakeven, profit-lock, trailing-stop and take-profit grids with conservative intrabar ambiguity handling. Its rankings are explicitly loss-only recovery rankings for hypothesis selection, never strategy-selection authority; full historical walk-forward remains mandatory before any later evidence stage.
- Profit Protection Research v1 replays deterministic trailing-stop variants over reconstructed closed PAPER position episodes whose actual final exit was `approved_exit`. It uses prior closed 1m candles only for activation/high-water marks, applies gap-aware stop fills plus configured fee/slippage without double-counting entry slippage, reports symbol/lineage/regime/temporal splits, and fails closed when winner/loser cohorts or replication are missing. Multiple-BUY or multiple-SELL episodes are excluded from v1 comparability. The runner is read-only, makes zero AI calls, writes no database rows, has `promotion_evidence=false`, and cannot mutate PAPER, Risk Guard, strategy versions, Challenger/Champion state or LIVE authority.
- Profit Protection Historical Adapter v1 freezes the selected `+1.0% activation / 0.5% trail` hypothesis and compares it with the unchanged `momentum-day` seed baseline across full BTC/USD and ETH/USD walk-forward history. The historical engine uses prior closed 1m highs only, conservative gap-through fills, the source research fee/slippage snapshot, resumable persisted windows and shared prepared-Quant caches. The exit policy is passed only as an explicit research parameter; default backtests and PAPER remain unchanged. The adapter creates no candidate, Evidence Policy evaluation, strategy version, Challenger/Champion transition, PAPER mutation or LIVE authority.
- Replay Take-Profit Historical Adapter v1 converts the clean `take_profit:t1.50` replay hypothesis from entry-fill semantics into the existing market-price `take_profit_rr` semantics using frozen replay slippage and records full formula/provenance. The adapter is ready, but its large baseline/derived walk-forward is intentionally parked until the self-learning loop is structurally complete. It has no automatic downstream evidence, strategy version, promotion or PAPER mutation authority.
- Research Learning video pipeline for direct uploads and public YouTube sources: VPS-local source storage, queued jobs, retry/lease recovery, timestamped transcription, scene-change/periodic/transcript-triggered keyframes, deterministic frame selection/deduplication, Gemini vision analysis, transcript-linked visual summaries, DeepSeek concept/rule extraction, optional Kimi evidence review, deterministic rule validation, draft `strategy_candidates`, provenance and AI-cost attribution. The deterministic `price-action-v1` feature layer, `research_rule_spec_v1` adapter, logical-contradiction gate, automatic historical preflight, 2019-2026 walk-forward evaluation, buy-and-hold/SMA benchmarks and challenger-eligibility gate are implemented. Candidates remain research-only and cannot enter PAPER automatically.
- Shared AI Intelligence pipeline with provider retries, JSON validation, token/cost accounting and one-hour news cache.
- Role-scoped PAPER AI kill switches for DeepSeek Quant, Claude Macro, Claude Critic and OpenAI advisory synthesis, plus provider-specific soft/hard spend guards for DeepSeek, Anthropic/Claude, OpenAI, Gemini and Kimi. Soft limits warn only. Hard provider limits fail soft through auditable local `python/budget-guard-v1` outputs without changing deterministic Risk Guard or exit authority.
- Python-chief trading authority is the default (`PYTHON_CHIEF_TRADER_ENABLED=true`). Python Quant runs every minute, DeepSeek Quant interpretation follows the 15-minute Intelligence cadence, Claude Sonnet 5 Macro is reused for 3 hours by default, the separate Claude Sonnet 5 Critic is called only when DeepSeek Quant and Claude Macro disagree, and OpenAI synthesis is called only on that conflict/risk path. OpenAI has zero decision weight. Claude `block_entry=true` vetoes a Python BUY to HOLD before execution and is rechecked by Risk Guard; Claude `risk_level=high` deterministically halves entry notional by default.
- Deterministic market-event ingestion for Alpha Vantage, GDELT, Federal Reserve, SEC, BLS and BEA, with fail-soft source handling, deduplication, source-quality scoring, geopolitics taxonomy and deterministic event-risk normalization. The feature is merged but remains disabled by default until controlled VPS deployment.
- Five generation-0 PAPER agents with distinct genomes.
- Deterministic Risk Guard, paper fills, fees, slippage, stop loss, take profit and maximum-hold exits.
- Shared AI cost allocation across active agents.
- Agent death/reproduction lifecycle with deterministic genome mutation.
- Multi-timeframe historical backtesting with FAITHFUL and RESEARCH modes.
- Kraken BTC/USD + ETH/USD historical store: 1m/5m/15m/60m/4h/1d from 2019-01-01 through 2026-06-30. The 1m archive is sparse by design because Kraken OHLCVT omits empty no-trade intervals; database consistency has been checked against stored 5m candles.
- Exact historical evaluation windows, prepared Quant caching and progress output.
- Per-trade audit records with entry/exit scores, prices, fees, slippage, reasons and PnL.
- Historical protective-exit replay on every available 1m high/low, with conservative stop-first handling when stop and target are touched in the same candle.
- Trade-path diagnostics with MFE/MAE in price, percent and R, plus 15m/60m/240m post-exit movement.
- Point-in-time market-regime audit metadata derived only from already-closed Quant snapshots.
- Prepared Quant disk cache keyed by historical candles/config and reusable across monthly research windows.
- Persistent historical market-structure cache keyed by algorithm version/history length; absolute zones are stored without stale distance percentages.
- Direct historical market-structure cache adapter with exact source-candle matching, version/history validation, decision-price rebasing, lookahead protection, cache hit/miss reporting and `off` / `prefer` / `require` modes.
- Separate research-only `trend-pullback-v1` strategy registry entry with 4h/1d trend permission, 15m/60m pullback-to-support, 5m/15m resistance-room checks and 1m/5m bounce confirmation. PAPER is hard-blocked from using it.
- Provider-free chronological walk-forward framework with train/test partitions, purge/embargo gaps, fee/slippage-aware buy-and-hold, a lookahead-free SMA trend baseline, regime breakdowns, win rate and profit-factor reporting.
- Shared walk-forward execution core for both the manual CLI and post-trade research experiments. Post-trade variants run with frozen genomes plus fingerprinted execution settings, strict PostgreSQL persistence, and a session-level execution lease; the manual CLI keeps best-effort persistence and checkpoint/resume behavior. The post-trade runner is manual/research-only and stops after Research Experiment completion: it does not invoke Historical Validation, Evidence Policy, Strategy Version, Challenger, PAPER Shadow or trading authority.
- Research Results persistence and dashboard for PostgreSQL-backed experiment history: walk-forward runs and individual windows are stored independently from temporary JSON/checkpoint files, exposed through protected read-only API endpoints, and viewable as Overview / Windows / Regimes / Benchmarks. Challenger History is observation-only.
- Challenger Registry + PAPER Shadow scaffolding: immutable versioned strategy/Challenger definitions, append-only Challenger events with structured rejection reasons, exact Research Experiment links, PAPER Shadow runs/observations/results with database-enforced `execution_authority=false`, append-only Champion transition history for rollback provenance, protected read-only API endpoints and a read-only Challenger History dashboard. No component creates proposals, starts shadow execution, promotes a Challenger, changes PAPER authority or performs rollback automatically.
- Adapter Preflight v1 read-only quality gate: `NOT_READY`, `READY_WITH_WARNINGS` and `READY` separate structural blockers from non-blocking feature-coverage warnings before Historical Validation. No arbitrary coverage threshold is used in v1, and the preflight cannot mutate strategy, PAPER, Risk Guard, proposals, challengers or promotion state.
- Learning Analysis Results v1 read-only observability: protected `GET /v1/learning/analyses`, `GET /v1/learning/analyses/{run_id}` and `GET /v1/learning/analyses/{run_id}/findings` expose immutable analyzer runs with evidence/source/symbol/lineage filtering, provenance, winner/loser/window counts, feature comparisons, decision-time regime summaries, failure modes and analyzer/policy/feature-registry versions. The dashboard displays these results without Proposal, Challenger, mutation, promotion, Risk Guard or PAPER authority.
- Evidence Policy v1 immutable replication gate: `NOT_ENOUGH_EVIDENCE`, `EVIDENCE_SUPPORTED` and `DATA_QUALITY_BLOCKED` are evaluated from version-compatible Historical Validation analyses. v1 requires a same-symbol replication from a **non-overlapping Research Experiment evaluation period**, cross-symbol confirmation and matching feature direction before support; a second experiment over the same BTC history does not count as independent evidence. Numeric sample/window/effect/consistency/coverage thresholds are intentionally unset and recorded rather than invented from the first BTC sample. Evaluations are fingerprinted by their complete Learning Analysis evidence set, append-only, exposed read-only at `GET /v1/learning/analyses/{run_id}/evidence-policy`, and have no Proposal, Challenger, PAPER, Risk Guard, Champion, promotion or LIVE authority.
- Entry-failure diagnostics that separate all qualifying signals from actual executed entries.
- Exact support/resistance snapshots per executed entry, including nearest price, strength and distance per available timeframe, all discovered zones in JSON, and explicit 15m/60m support-gate qualification.
- Frozen Q2 room-to-resistance and ROOM_BOUNCE entry-filter discovery set.
- Deterministic execution-cost, signal-exit and entry-quality analysis.
- Pre-entry trajectory analysis and isolated entry-gate experiments.
- GitHub Actions runs the backend pytest suite for backend changes. The latest merged research/cache work passed the full suite; the remaining known pytest warning is an upstream Starlette/httpx deprecation warning.

### Current self-learning status

The active work is the **self-learning architecture**, not another large historical run. Historical validation remains available, but large walk-forward jobs are intentionally parked until entry and exit learning are joined by a deterministic Learning Decision Layer.

Current PAPER learning split for `momentum-day`:

~~~text
24 analyzed losing PAPER episodes
├── 22 complete price paths
│   ├── 8 PROFIT_GIVEBACK_LOSS
│   └── 14 NO_OPPORTUNITY_LOSS
└── 2 incomplete paths
~~~

Exit learning is implemented through Loss/Path Failure Analyzer v1 -> Fixed-Entry Counterfactual Replay v1. The clean `take_profit:t1.50` hypothesis remains research-only; the Replay Take-Profit Historical Adapter supports resumable full historical walk-forward execution with parent-owned locking and configurable parallel windows (`--workers`, currently using 3 on the VPS validation run).

Entry learning is implemented through Entry Failure Analyzer v1.1. The latest run over the same 14 complete `NO_OPPORTUNITY_LOSS` episodes produced:

~~~text
feature coverage
  complete   3
  partial   11

primary diagnosis
  POOR_RESISTANCE_ROOM          6
  LATE_ENTRY                    1
  INSUFFICIENT_ENTRY_FEATURES   7
  NO_CLEAR_ENTRY_FAILURE        0
~~~

The important semantic contract is now explicit:

~~~text
TESTABLE + FAILURE FOUND
TESTABLE + NO FAILURE FOUND
NOT TESTABLE
~~~

`NO_CLEAR_ENTRY_FAILURE` is allowed only when every supported failure family is testable and none fires. Missing context is not treated as evidence that a problem was absent.

The strongest current entry hypothesis is `resistance_room_filter`. It is **diagnostic, not predictive**: all six `NO_OPPORTUNITY_LOSS` episodes where resistance-room was testable had insufficient room relative to the frozen break-even requirement, but those episodes were selected because they were already losses. This finding justifies a controlled rule test; it does not prove that resistance-room predicts losing trades.

`MOMENTUM_EXHAUSTION` was testable on all 14 entry-loss episodes and fired zero times. `LATE_ENTRY` was testable on all 14 and fired once. They are not current research priorities.

### Entry Counterfactual Research v1 result and current audit

Entry Counterfactual Research v1 is implemented and has been run against the current comparable `momentum-day` PAPER universe. The run contained 24 completed episodes with known outcomes, but 13 were excluded as `BASELINE_UNVERIFIABLE`; 11 remained eligible and all 11 were losers. Resistance context coverage was 100% inside that eligible subset.

All 30 frozen resistance variants completed with passing monotonicity checks and were classified `RULE_CANNOT_BE_RELIABLY_EVALUATED` because the eligible sample contained no winners. Strength-aware resistance remains diagnostically interesting, but no production threshold, candidate, PAPER mutation, Risk Guard change or historical validation authority follows from this result.

Entry Baseline Exclusion Audit v1 is complete. All 24 completed momentum-day PAPER episodes are losses: 11 baseline-match and 13 baseline-unverifiable. Every unverifiable episode is explained by missing persisted entry_genome, all are concentrated before the late-September instrumentation cutover, and symbol exclusion rates are nearly identical. Repository history confirms that Market Regime v2 metadata was added on 2026-09-28 and full agent_genome persistence in ordinary PAPER decision snapshots was added with the Post-Trade Learning Engine on 2026-09-29. This is therefore treated as a historical persistence/instrumentation gap rather than hidden winner-selection bias.

### Learning order

The order is intentionally fixed:

1. **Exit failure diagnosis:** complete.
2. **Exit counterfactual replay:** complete.
3. **Exit historical adapter:** implemented and parked.
4. **Entry Failure Analyzer v1.1:** complete.
5. **Entry Counterfactual Research v1:** complete; current PAPER evidence is insufficient because the eligible sample has no winners.
6. **Entry Baseline Exclusion Audit v1:** complete; the 13 exclusions are historical persistence gaps (`missing_entry_genome`), not hidden winners.
7. **Learning Decision Layer v1:** implemented; run the four frozen entry/exit evidence sources through the deterministic 3x3 matrix next. Zero-winner entry evidence and loss-only exit replay remain `INSUFFICIENT` rather than being forced into a failure label.
8. **STOP and review the complete learning loop after the decision-layer run.**
9. Only then resume selected large historical walk-forward validation.

No learning stage may silently create trading authority.

### Archived historical validation checkpoints

Historical work remains valid evidence, but it is not the active next step.

- BTC/USD `trend-pullback-v1` Research Experiment `349a9748-d71e-4cfb-b2a8-453af68e6763` completed 24 OOS windows over 2019-2026. Strategy compound return was -1.24103035%, versus +446.57994702% buy-and-hold and -99.26681130% SMA.
- BTC Historical Validation / Learning Analysis `68e03ba3-41df-40c6-a708-9c1440ec2bc9` contains 32 completed observations: 13 winners, 19 losers across 17 observed windows.
- ETH/USD cross-symbol Research Experiment `c45decbc-8798-4dce-a48b-4e1e47d5f741` completed its 24 OOS windows. Its later Historical Validation analysis remained weak evidence rather than promotion authority.
- Evidence Policy remains `NOT_ENOUGH_EVIDENCE`: cross-symbol evidence exists, but there is still no independent non-overlapping same-symbol BTC replication and no supported feature may be promoted automatically.
- A repeated/overlapping BTC 2019-2026 experiment does not count as replication. Future same-symbol evidence must come from a genuinely non-overlapping evaluation period.

These checkpoints are frozen references, not tuning targets.

### Challenger Registry + PAPER Shadow boundary

The structural registry is implemented before evidence-policy thresholds are chosen. It deliberately separates existing `strategy_candidates` (raw research hypotheses) from immutable, versioned Challenger strategy snapshots.

The persisted chain is:

~~~text
strategy_versions
    -> challengers
    -> challenger_events
    -> challenger_research_experiments
    -> paper_shadow_runs
    -> paper_shadow_observations
    -> paper_shadow_results
    -> champion_history
~~~

`challenger_events` is append-only. A rejection requires a structured `reason_code` plus optional JSON details, so future learning can distinguish insufficient evidence, historical/benchmark underperformance, drawdown, regime failures, inconsistent windows, shadow underperformance, data-quality failures and manual rejection.

PAPER Shadow rows are observational only. The database enforces `execution_authority=false`; the current implementation contains no worker that starts a shadow run, no order path for a Challenger, no automatic promotion, no automatic rollback and no strategy mutation.

Protected read-only observability endpoints:

~~~text
GET /v1/research/challengers
GET /v1/research/challengers/{challenger_id}
GET /v1/research/champion-history
~~~

The dashboard consumes those endpoints under Research -> Challenger History. Write primitives exist only as backend repository infrastructure for later versioned policy/workers; nothing currently invokes them automatically.

### Self-learning agent loop

The controlled learning loop is now structurally implemented through Learning Decision Layer v1. The decision layer only joins frozen evidence and can return `ENTRY_PROBLEM`, `EXIT_PROBLEM`, `BOTH`, `NO_CLEAR_FAILURE` or `INSUFFICIENT_DATA`; it cannot create candidates, select production thresholds, mutate PAPER/Risk Guard, start historical validation, promote a strategy or enable LIVE. The current frozen evidence still needs to be run through this final join before the explicit STOP/review point.

The intended model is **free exploration, strict promotion**:

1. Every agent starts from a versioned baseline strategy that remains available as the current champion.
2. Every PAPER trade stores the decision context, market regime, signals, entry/exit path, fees, slippage, AI/API cost and final outcome.
3. Post-trade analysis identifies recurring failure/success patterns and may propose changes to entry logic, exits, signal weights, timeframe use, risk settings or other registered deterministic strategy components.
4. A proposed change creates a separate **challenger** strategy/version. The active champion is never rewritten directly because of one trade or one short losing streak.
5. Challengers may experiment broadly with PAPER capital and current live market data, subject to bounded risk and compute/API budgets. Exploration should not be artificially narrow merely to protect the champion.
6. Challengers must also be tested against historical replay and walk-forward windows so that improvement on today's regime alone is not enough.
7. Promotion requires evidence that the challenger improves risk-adjusted **net** performance after exchange costs and AI/API costs across enough observations/regimes. Failed challengers are archived or discarded.
8. Promoted challengers become the new champion while the previous champion remains versioned for rollback and comparison.
9. A replay dataset of prior trades/failure cases should remain available so agents do not repeatedly relearn the same mistakes or forget older market regimes.
10. Each agent receives explicit hourly/daily AI budgets, experiment limits and PAPER risk limits. Learning quality is measured together with the cost of learning, not only gross PnL.

This design separates **learning**, **testing** and **deployment**. Agents are allowed to discover and test new ideas, but no single experiment may silently replace a strategy that has already earned promotion.

### Promotion hardening roadmap

The current challenger gate is already implemented and requires minimum walk-forward windows/trades, positive mean return, outperformance versus buy-and-hold and SMA trend benchmarks, and bounded drawdown. Walk-forward already uses purge and embargo. Automatic PAPER promotion remains disabled.

Before any challenger may replace a champion, strengthen promotion in this order:

1. **Complete the purged/embargoed walk-forward first:** finish the out-of-sample evaluation before tuning the promotion rules around partial results. Walk-forward already collects regime information from the same run; no second market replay is required for regime analysis.
2. **Check evidence per regime:** aggregate the completed walk-forward results by trend, range, transition and volatility regime and verify that each important regime has enough observations/trades to support a meaningful gate. Do not invent regime thresholds from tiny samples.
3. **Regime-aware safety gate:** once the samples are sufficient, reject a challenger that hides unacceptable risk or losses in an important regime behind a good aggregate result.
4. **Walk-forward consistency:** require acceptable performance across a defined share of test windows, not only positive mean performance.
5. **Larger evidence threshold:** raise the technical v1 minimum-trade requirement only after enough observations exist to calibrate a defensible threshold.
6. **Risk-adjusted validation:** add Sharpe/Sortino or equivalent risk-adjusted metrics once the sample is large enough for them to be meaningful.
7. **PAPER shadow stage:** run historically accepted challengers alongside the champion without execution authority and compare forward results, regime behavior and full costs.
8. **Champion promotion:** only after historical gates and PAPER shadow both pass may a challenger become champion. Keep the previous champion versioned for rollback.
9. **Regime-controlled activation comes later:** only after a strategy has earned champion status should the system consider activating it selectively by market regime. This must not be used as an early optimization layer.
10. **Require regime-specific evidence for routing:** before regime-controlled activation, require enough trades per regime, positive out-of-sample edge, acceptable drawdown and consistency across multiple walk-forward windows.
11. **Keep regime classification deterministic:** Market Regime Engine v2 in Python remains the authority for regime state. LLM outputs may comment on regime context but must not define or switch the active regime.
12. **Add anti-whipsaw switching protection:** require regime confirmation across a minimum number of closed bars before changing the active strategy, then apply hysteresis with separate enter/exit thresholds so the system does not repeatedly switch near one boundary.
13. **Version and audit every switch:** persist the detected regime, confirmation state, hysteresis state, previous strategy, new strategy and switch reason so regime routing can be replayed and evaluated independently.

Target flow:

~~~text
challenger
    -> historical replay
    -> complete purged/embargoed walk-forward
    -> regime breakdown from the same walk-forward results
    -> verify sample size per regime
    -> regime-aware safety gate
    -> consistency + larger evidence gate
    -> risk-adjusted validation
    -> PAPER shadow
    -> champion promotion
    -> later: regime-controlled activation
    -> confirmation/debounce + hysteresis
~~~

Important distinction:

~~~text
confirmation/debounce:
  require the new regime to remain stable for N closed bars

hysteresis:
  use different thresholds for entering and leaving a regime
  example: enter trend above 0.70, leave trend below 0.55
~~~

### Future local-ML preparation

TradingCenter should prepare for a later transition from selected external AI roles to VPS-hosted local ML models, but it should **not** train or deploy those models before enough clean labeled data exists and the current deterministic strategy foundation is measurable.

Build this in the following order:

1. **Preserve point-in-time features:** every decision used for future ML must retain the exact deterministic feature state available at decision time, including Quant values, market structure, regime metadata and relevant strategy context. Never reconstruct training features from future-adjusted data when an immutable decision-time snapshot is available.
2. **Version feature semantics:** persist a feature/schema version for ML-relevant snapshots so future training can distinguish changes in indicator formulas, market-structure logic, regime classification or feature normalization.
3. **Use market outcomes as ground truth:** continue labeling decisions with real forward outcomes, MFE/MAE, barrier-first-hit results, trade outcomes and costs. External AI outputs may be used as comparison signals or optional teacher features, but they are not the training truth.
4. **Measure whether an AI role has edge first:** use `ai_shadow_outcomes` to determine whether DeepSeek Quant, Claude Macro or Claude Critic contributes measurable value after cost. If a role shows no durable edge, prefer removing it instead of training a local model to imitate it.
5. **Create an ML dataset builder later:** construct reproducible training rows from immutable point-in-time features joined to forward outcome labels, with symbol, timestamp, horizon, regime, feature version and strategy/genome context preserved.
6. **Keep chronological validation:** ML training/evaluation must use time-ordered train/validation/test or walk-forward splits with purge/embargo where labels or feature windows can overlap. Random train/test shuffling is not acceptable for market evaluation.
7. **Add a Model Registry before deployment:** store model family, model version, feature-schema version, training range, symbols, horizons, hyperparameters, dataset hash/reference, validation metrics and artifact location.
8. **Run every local model in shadow mode first:** local models must generate predictions without trade authority and be compared against deterministic Python, the external AI role being considered for replacement, and realized market outcomes.
9. **Promote only after evidence:** replace an external AI role only if the VPS-hosted local model matches or improves its out-of-sample value while also improving cost, latency, stability or operational independence.
10. **Keep external AI for roles where it remains useful:** structured numeric trading inference is the most natural early candidate for local ML. Unstructured research, novel news and unusual macro/geopolitical interpretation may remain external longer.

Target migration flow:

~~~text
collect immutable decision-time features
    -> version feature semantics
    -> accumulate real forward outcomes
    -> measure external AI shadow edge
    -> remove role if no useful edge
       OR
    -> build reproducible ML dataset
    -> train VPS-hosted local model
    -> chronological/purged validation
    -> local-model shadow evaluation
    -> compare edge + cost + latency + stability
    -> replace external AI role only if evidence supports it
~~~

The long-term target is **deterministic Python + VPS-hosted local ML for repeatable numeric trading tasks**, with external LLM APIs reserved for research or genuinely unstructured information where they still demonstrate value.

### Learning engine v1

The first self-learning layer is deliberately **observation-only**. It creates training/evaluation data but cannot mutate a genome, promote a challenger, change an entry threshold, or place an order.

Two local PostgreSQL tables back the learning dataset:

~~~text
decision_forward_outcomes
trade_learning_outcomes
~~~

`decision_forward_outcomes` labels every persisted agent decision after configurable future horizons. The default horizons are 15m, 30m, 60m, 240m and 1440m. Labels include future close return, action-aligned return, MFE/MAE, future direction, candle coverage and first-hit outcomes for symmetric 0.5% / 1% / 2% barriers. Same-candle up/down barrier hits are marked ambiguous instead of inventing an intrabar order.

`trade_learning_outcomes` reconstructs completed long-only PAPER position episodes from the immutable `trades` fill ledger, including scale-ins/partial exits. It stores cash-flow-derived net PnL after exchange fees and realized slippage, trade-path MFE/MAE, entry Market Regime, immutable entry genome when available, exit reason, and entry-cycle AI cost. The AI-cost field is explicitly scoped to entry cycles only; it is not presented as full per-trade operating cost.

`ai_shadow_outcomes` is the observation-only AI evaluation layer. For every completed Intelligence run it evaluates DeepSeek Quant, the active Claude Sonnet 5 Macro Agent (including reused macro context), historical Kimi Macro outputs, and actually-called Claude Sonnet 5 Critic outputs at the same configured 15m/30m/1h/4h/24h horizons. DeepSeek, Claude Macro and historical Kimi Macro are scored directionally with a fixed ±0.10% neutral band. Claude is scored as a risk critic: `avoid_long` is successful when the later return is negative, `clear` is successful when it is non-negative, and medium-risk `caution` remains unscored. Python agreement-gate critic rows are excluded because they are not Claude predictions. Each row keeps model/provider, cost, cache reuse, MFE/MAE and the prediction snapshot. This layer cannot change strategy weights, genomes, Risk Guard decisions or execution.

The protected endpoint `GET /v1/learning/ai-shadow` exposes per-model/per-horizon sample count, scored accuracy, mean forward return, cache reuse and evaluated call cost for dashboard/reporting use.

The protected `GET /v1/dashboard/overview` response also includes a PAPER monitoring snapshot. Daily loss and exposure reuse the colony guard's persisted daily baseline/current-equity semantics; AI spend uses the same hourly/daily budget ledger. Data-freshness badges remain database-derived, while `worker_health` is read directly from systemd using read-only `systemctl show` calls.

Core worker units already use `Restart=always`. For a second recovery layer, install the watchdog timer after deployment:

~~~bash
bash deploy/setup-worker-watchdog.sh
~~~

The timer runs every 60 seconds as root, leaves systemd `activating/auto-restart` states alone, and only attempts recovery for the four core PAPER workers when they are left failed/inactive/degraded. The dashboard API itself never receives restart privileges.


PAPER AI roles can be disabled individually without editing application code:

~~~env
DEEPSEEK_QUANT_ENABLED=true
CLAUDE_MACRO_ENABLED=true
CLAUDE_CRITIC_ENABLED=true
OPENAI_SYNTHESIS_ENABLED=true
~~~

Operational helper:

~~~bash
bash deploy/set-ai-kill-switch.sh quant off
bash deploy/set-ai-kill-switch.sh macro off
bash deploy/set-ai-kill-switch.sh critic off
bash deploy/set-ai-kill-switch.sh synthesis off
~~~

Use `on` instead of `off` to re-enable a role. The helper updates `/etc/tradingcenter/.env` and restarts Intelligence plus the API so the change is immediately visible. When DeepSeek Quant is off, deterministic Python Quant snapshots still drive the strategy; disabled Macro/Critic use neutral, non-vetoing local outputs. Kill-switch placeholders are stored as `provider=python, model=kill-switch-v1`, so the reason is auditable and excluded from provider shadow scoring.

The PAPER colony now embeds the full current agent genome inside each ordinary decision's JSON strategy snapshot so future learning remains reproducible even after the agent mutates.

Learning is guarded by:

~~~env
LEARNING_ENABLED=false
LEARNING_POLL_SECONDS=300
LEARNING_HORIZONS_MINUTES=15,30,60,240,1440
LEARNING_DECISION_BATCH_SIZE=200
~~~

`LEARNING_ENABLED=true` is accepted only with `DATABASE_BACKEND=postgres`. Apply the local schema through `backend/postgres/migrations/002_learning_engine.sql` or later before enabling `tradingcenter-learning.service`.

### Research Learning video pipeline

Research Learning extends the existing learning/test/promotion architecture; it is not a second self-learning system. Video/course material is treated as a research source that may produce strategy candidates, but raw source claims cannot change PAPER or LIVE behavior directly.

Current implemented flow:

~~~text
Upload or public YouTube URL
        |
        v
temporary VPS source storage
        |
        v
timestamped transcription
        |
        +--> research_segments
        |
        v
scene-change frames
+ periodic frames
+ transcript-triggered trading frames
        |
        +--> research_frames
        |
        v
deterministic frame selection + dedupe
        |
        v
Gemini vision analysis
        |
        +--> research_frames.metadata.vision
        +--> research_segments.visual_summary
        |
        v
DeepSeek concept/rule extraction
        |
        +--> research_segments.concepts
        |
        v
Python rule/testability validation
        |
        +--> draft strategy_candidates
        |
        v
deterministic contradiction / adapter gate
        |
        v
historical preflight backtest
        |
        v
chronological walk-forward
+ buy-and-hold benchmark
+ SMA-trend benchmark
        |
        v
validated or rejected
        |
        +--> challenger_eligibility metadata
             (no automatic PAPER promotion)

Parallel advisory path:
strategy_candidates
        |
        v
separate Kimi review worker
        |
        +--> strategy_candidates.evidence.review
~~~

The deterministic rule adapter is now implemented:

~~~text
price-action feature schema (price-action-v1)
→ research_rule_spec_v1
→ existing provider-free multitimeframe backtest engine
~~~

The adapter evaluates closed-candle rules with deterministic Python only. Entry rules use ALL semantics, exit rules use ANY semantics, and rule timeframes are derived from the candidate itself. The current execution/backtest broker is long spot only, so short/both video candidates remain blocked instead of being silently simulated as long trades.

Candidate orchestration is now automatic inside `tradingcenter-research.service`. Entry rules are first checked for deterministic impossibilities such as mutually exclusive pivot states, incompatible structure direction, conflicting equalities or empty numeric intersections. Blocked candidates are rejected before historical data is loaded.

Eligible long-only candidates receive a provider-free historical preflight and chronological walk-forward validation over the configured history range (default 2019-01-01 through 2026-07-01, clamped to the common candle coverage required by that candidate). Walk-forward defaults are 365 training days, 90 test days, a 1-day purge and a 7-day embargo. Every test window is compared with fee/slippage-aware buy-and-hold and a lookahead-free 4h SMA-trend benchmark.

A candidate is marked `validated` only when the configured challenger gate passes. The default gate requires at least 4 walk-forward windows, at least 10 completed strategy trades, positive mean out-of-sample return, positive mean delta versus both benchmarks and worst maximum drawdown no greater than 20%. `validated` means challenger-eligible evidence only: `research_only=true` remains in the genome and automatic PAPER promotion is explicitly disabled.

Repository defaults keep Research Learning disabled so a code pull cannot silently start media/API work:

~~~env
RESEARCH_LEARNING_ENABLED=false
RESEARCH_DATA_DIR=/opt/tradingcenter/data/research
RESEARCH_MAX_UPLOAD_BYTES=8589934592
RESEARCH_WORKER_POLL_SECONDS=10
RESEARCH_WORKER_LEASE_MINUTES=360
RESEARCH_FAILED_RETENTION_HOURS=24
RESEARCH_TRANSCRIPTION_MODEL=whisper-1
RESEARCH_AUDIO_CHUNK_SECONDS=900
RESEARCH_TRANSCRIPTION_TIMEOUT_SECONDS=900
RESEARCH_MEDIA_TIMEOUT_SECONDS=21600
RESEARCH_SCENE_THRESHOLD=0.35
RESEARCH_PERIODIC_FRAME_SECONDS=10
RESEARCH_MAX_SCENE_FRAMES=500
RESEARCH_MAX_PERIODIC_FRAMES=1200
RESEARCH_MAX_TRIGGER_FRAMES=200
RESEARCH_FRAME_WIDTH=1280
RESEARCH_VISION_MAX_FRAMES=60
RESEARCH_VISION_MAX_TRIGGER_FRAMES=30
RESEARCH_VISION_MAX_SCENE_FRAMES=20
RESEARCH_VISION_BATCH_SIZE=4
RESEARCH_VISION_MIN_SPACING_SECONDS=2
RESEARCH_RULE_MAX_EVIDENCE_CHARS=60000
RESEARCH_RULE_MAX_CANDIDATES=6
RESEARCH_VALIDATION_START_DATE=2019-01-01
RESEARCH_VALIDATION_END_DATE=2026-07-01
RESEARCH_BACKTEST_DAYS=180
RESEARCH_WALK_FORWARD_TRAIN_DAYS=365
RESEARCH_WALK_FORWARD_TEST_DAYS=90
RESEARCH_WALK_FORWARD_PURGE_MINUTES=1440
RESEARCH_WALK_FORWARD_EMBARGO_DAYS=7
RESEARCH_CHALLENGER_MIN_WINDOWS=4
RESEARCH_CHALLENGER_MIN_TRADES=10
RESEARCH_CHALLENGER_MAX_DRAWDOWN_PCT=20
CORS_ALLOWED_ORIGINS=http://localhost:3000
~~~

The VPS setup is idempotent:

~~~bash
cd /opt/tradingcenter/app
git pull --ff-only origin main
sudo bash deploy/setup-research-learning.sh
~~~

The setup script installs/updates backend dependencies, ensures FFmpeg is available, applies missing Research migrations, creates the media directories, writes the Research environment settings, installs/restarts `tradingcenter-research.service`, restarts the API and waits for `/health`.

Local PostgreSQL schema is split deliberately:

- `003_research_learning.sql`: `research_sources`, `research_jobs`, `research_segments`, `strategy_candidates` and `ai_usage.research_job_id`.
- `004_research_media.sql`: `research_frames` plus indexes for source-time lookup and unanalyzed frames.

The authenticated/owner-scoped Research API is:

~~~text
GET  /v1/research/jobs
GET  /v1/research/jobs/{job_id}
POST /v1/research/sources/upload
POST /v1/research/sources/url
~~~

Uploads are streamed directly to VPS disk rather than buffered into application memory. The initial URL implementation accepts public HTTPS YouTube hosts only and uses `yt-dlp`; it does not bypass authentication, DRM or access controls.

The main Research worker is separate from the Post-Trade Learning Engine because media/vision/reasoning work is long-running and should not block trade-outcome labeling. It handles URL ingestion, transcription, frame extraction, deterministic vision-frame selection, Gemini vision batches, DeepSeek rule extraction, retry/lease recovery and cleanup. Kimi review runs in a second systemd worker, `tradingcenter-research-review.service`, so a slow Kimi request cannot stall ingestion, transcription, vision or candidate creation.

Transcription currently uses `whisper-1` because the implemented file-transcription path requires segment timestamps. The dependency is isolated in `research_media.py` so it can be replaced without changing the Research job/database state machine before the announced February 26, 2027 model shutdown.

FFmpeg extracts mono 16 kHz audio in bounded chunks. Timestamped transcript segments are persisted in `research_segments`. Keyframe preparation combines three sources instead of relying on scene changes alone:

- scene-change frames;
- periodic frames, default every 10 seconds;
- transcript-triggered frames around trading terms such as entry, stop loss, support/resistance, liquidity, sweep, breakout, retest, RSI, MACD and VWAP.

Frame metadata is stored in `research_frames`. Before vision calls, the worker deterministically prioritizes transcript-triggered frames, then scene-change frames, then periodic coverage; exact duplicate files and frames too close to a higher-priority timestamp are skipped. Defaults cap vision at 60 frames per source, with at most 30 transcript-triggered and 20 scene frames before periodic frames fill remaining coverage.

Selected frames are sent to Gemini 3.8 Flash in small structured-output batches with nearby transcript context. Google Search is not enabled for Research vision. The model records visible chart state, labels, indicators, annotations, concepts, confidence and cautions without treating pixel-read prices as authoritative market data. Each successful batch is persisted immediately, so a retry only pays for still-pending selected frames. Gemini token cost is recorded in `ai_usage` with `purpose=research_vision`.

Per-frame results are stored under `research_frames.metadata.vision`. Relevant nearby frame summaries are deterministically attached to `research_segments.visual_summary` with their source frame IDs. After all selected frames are complete, the worker advances the job to `status=ready_for_analysis`, `stage=extract_rules`, `progress_pct=70`.

Rule extraction builds one bounded evidence bundle from timestamped transcript plus visual summaries. DeepSeek extracts source concepts and at most the configured number of candidate hypotheses. Python then normalizes rules against an explicit whitelist of already available closed-candle Quant/market-structure/price-action fields, supported timeframes and comparison operators. The `price-action-v1` schema adds candle geometry/direction, consecutive-candle state, confirmed swing relationships (HH/HL/LH/LL/equal highs/lows), structure direction and ATR contraction/expansion. Swing relationships reuse the exact confirmed-pivot detector behind `pivot-cluster-v1`; no second swing algorithm is maintained. Unsupported concepts such as a liquidity sweep or retest are preserved under `required_features` instead of being silently translated into invented indicators or thresholds. Cached DeepSeek/Kimi rule payloads are schema-versioned so a feature-schema change forces fresh extraction/review rather than reusing stale normalized rules.

When `KIMI_API_KEY` is configured, Kimi independently reviews each extracted candidate for source support, contradictions, missing evidence and overclaim risk. This review is **advisory only**: deterministic feature completeness controls rule-adapter eligibility, so Kimi latency or disagreement cannot block `stage=backtest_candidates`. Candidates are first persisted with `review.status=pending`; the separate review worker later writes the completed Kimi review into candidate evidence. A cached Kimi review is accepted only when it contains exactly one usable review for every extracted candidate; incomplete/empty review payloads retry independently and do not roll back the main Research job.

DeepSeek output is persisted before candidate creation, while Kimi output is persisted by the independent review worker. Their costs are recorded separately in `ai_usage` as `research_rule_extraction` and `research_rule_review`. Both workers reuse completed provider output on retries so a restart does not deliberately pay for the same successful call twice.

Candidates use deterministic UUIDs per source/hypothesis and are initially upserted into `strategy_candidates` as `status=draft`, `strategy_type=research_rule_spec_v1`. Their genome contains a research-only declarative `rule_spec`; evidence stores source segments, concepts, advisory review state, deterministic-testability metadata and any logical contradictions found by Python. Adapter eligibility depends on deterministic feature completeness, logical consistency and current broker capability, not Kimi. When the source reaches `stage=backtest_candidates`, the Research worker claims the job, moves unfinished candidates through `queued_backtest` / `backtesting`, runs historical preflight plus walk-forward/benchmarks and ends each candidate as `validated` or `rejected`. Kimi may still review in parallel because its source-evidence review remains advisory only.

Temporary files live under `RESEARCH_DATA_DIR` in `uploads/`, `downloads/`, `audio/`, `frames/` and `tmp/`. Audio chunks are removed after transcription. Failed jobs retain source material for the configured retry window before cleanup. The default source policy deletes raw media only after the full future Research pipeline reaches `completed`; `keep_24h` and `keep_source` remain available schema policies.

Transcription cost is written to the existing `ai_usage` ledger through `research_job_id`; Research Learning does not maintain a second cost-accounting system.

### Guardrails

- PAPER entry/exit behavior remains unchanged until a deterministic rule survives independent historical validation.
- Gemini Google Search/news discovery stays disabled during this deterministic strategy work.
- Historical research scripts remain provider-free.
- ATR/target-exit tuning stays frozen unless entry quality improves enough to justify reopening exit design.
- Do not tune `ROOM_0.05pct` on Q1 after viewing its result.
- Do not introduce ML because the current 18-trade sample is too small; first expand the labeled dataset.
- Keep global plus provider-specific AI spend limits active during unattended PAPER evaluation. Provider soft limits are warning-only; provider hard limits isolate the affected provider while role kill switches remain the explicit manual ON/OFF control.

### Python-chief deployment status

Python-chief is now the repository default with `PYTHON_CHIEF_TRADER_ENABLED=true`. VPS environments created before this change must set the variable explicitly because a pre-existing external `.env` overrides repository defaults.

Current rollout state:

- Python alone produces BUY/SELL/HOLD, confidence and the requested trading signal.
- DeepSeek Quant runs on the 15-minute Intelligence cadence.
- Claude Sonnet 5 Macro Agent refreshes every 3 hours by default and is reused only when the cached provider/model still matches the active Macro Agent.
- The separate Claude Sonnet 5 Critic Agent runs only when the deterministic DeepSeek/Claude-Macro agreement gate detects a directional disagreement.
- Claude `block_entry=true` vetoes a Python BUY to HOLD before Risk Guard; Risk Guard retains the same block as defense in depth. Claude high risk halves entry notional by default and never blocks exits.
- OpenAI is conditional synthesis/explanation only on the conflict/risk path and cannot affect BUY/SELL/HOLD, confidence or position sizing.
- The legacy OpenAI chief weight is retained only as a neutral normalization reserve so existing strategy-score thresholds are not silently amplified.
- Repository default is `PYTHON_CHIEF_TRADER_ENABLED=true`. Existing VPS installations must still set it explicitly in their external `/etc/tradingcenter/.env`, because that file overrides repository defaults.

### Verified VPS AI runtime (2026-09-29)

The production PAPER VPS has been explicitly configured and restarted with:

~~~env
QUANT_POLL_SECONDS=60
INTELLIGENCE_POLL_SECONDS=900
MACRO_ANALYSIS_CACHE_SECONDS=10800
PYTHON_CHIEF_TRADER_ENABLED=true
CRITIC_HIGH_RISK_SIZE_MULTIPLIER=0.50
AI_HOURLY_SPEND_LIMIT_USD=1.00
AI_DAILY_SPEND_LIMIT_USD=5.00
~~~

The hourly/daily limits are global AI-spend guards backed by `public.ai_usage`; they are not OpenAI-only limits.

Provider-specific spend guards are a second isolation layer and use the same `ai_usage` ledger. Each provider can have separate hourly/daily **soft** and **hard** limits. Anthropic is one provider budget shared by Claude Macro + Claude Critic.

~~~env
AI_DEEPSEEK_HOURLY_SOFT_LIMIT_USD=0
AI_DEEPSEEK_HOURLY_HARD_LIMIT_USD=0
AI_DEEPSEEK_DAILY_SOFT_LIMIT_USD=0
AI_DEEPSEEK_DAILY_HARD_LIMIT_USD=0

AI_ANTHROPIC_HOURLY_SOFT_LIMIT_USD=0
AI_ANTHROPIC_HOURLY_HARD_LIMIT_USD=0
AI_ANTHROPIC_DAILY_SOFT_LIMIT_USD=0
AI_ANTHROPIC_DAILY_HARD_LIMIT_USD=0

AI_OPENAI_HOURLY_SOFT_LIMIT_USD=0
AI_OPENAI_HOURLY_HARD_LIMIT_USD=0
AI_OPENAI_DAILY_SOFT_LIMIT_USD=0
AI_OPENAI_DAILY_HARD_LIMIT_USD=0
~~~

Gemini and Kimi expose the same four provider-budget variables for Research/news calls. Zero disables that provider's budget.

**Design lock for future work:** provider soft limits are **observability-only in v1**. Crossing a soft limit records/shows a warning but must not skip a role, lower role priority, alter BUY/SELL/HOLD, change Risk Guard behavior, or throttle provider calls. Any future adaptive provider/role prioritization must be implemented as a separate, explicitly versioned policy rather than silently changing soft-limit semantics. Provider **hard** limits block only new calls to that provider and PAPER Intelligence uses auditable `python/budget-guard-v1` fail-soft outputs; the existing global hard budget still pauses new AI-driven exposure as before.

After this change is deployed, a healthy no-conflict Intelligence cycle should show the separate roles explicitly:

~~~text
decision_engine=python_agent_strategy_v2
reused macro cache provider=anthropic model=claude-sonnet-5 age_window_seconds=10800
disagreements=[]
critic_called=False
openai_called=False
~~~

In that path, the cycle uses fresh DeepSeek Quant, reuses only a matching Claude Sonnet 5 Macro cache, skips the separate Claude Critic when DeepSeek/Claude Macro agree, skips OpenAI synthesis, and leaves BUY/SELL/HOLD authority with deterministic Python. Provider/JSON failures no longer switch the worker into one-minute retries; failed Intelligence cycles wait the normal configured Intelligence cadence before trying again.

### Market-event/news deployment status

The deterministic external-news layer is implemented in the repository and merged to `main`.

Current source set:

- **Alpha Vantage**: broad financial-market news and sentiment.
- **GDELT**: geopolitical events, war, sanctions and other world-risk events.
- **Federal Reserve**: primary-source monetary-policy announcements.
- **SEC**: filtered U.S. regulatory/enforcement announcements.
- **BLS**: CPI, unemployment and nonfarm-payroll observations.
- **BEA**: GDP and PCE-price-index observations.

Current deployment state:

- `BEA_API_KEY`, `BLS_API_KEY` and `ALPHA_VANTAGE_API_KEY` have been prepared in the VPS environment.
- `SEC_USER_AGENT` still needs to be configured before SEC ingestion is enabled.
- `MARKET_EVENT_FEEDS_ENABLED=false` remains the default.
- `NEWS_RESEARCH_ENABLED=false` remains the default, so Gemini Google Search is still disabled.
- A repository pull does not enable the feeds; activation requires an explicit `MARKET_EVENT_FEEDS_ENABLED=true` change after backend verification.

The local-feed path uses the existing one-hour news cache. Source failures are isolated so one unavailable provider does not abort the whole Intelligence cycle. BLS/BEA releases are currently stored as macro observations with `event_risk=0` until release-time expectations/forecast-surprise data is implemented; no surprise value is fabricated.

### Historical research commands

To populate or resume the persistent historical market-structure cache:

~~~bash
cd /opt/tradingcenter/app/backend
source .venv/bin/activate
set -a
source /etc/tradingcenter/.env
set +a

nice -n 10 python scripts/precompute_historical_market_structure.py
~~~

Default scope:

~~~text
BTC/USD + ETH/USD
15m / 60m / 240m / 1440m
2019-01-01 through 2026-06-30
history window = 120 candles
~~~

The script is resume-safe, makes zero AI provider calls and does not alter PAPER. `distance_pct` is intentionally absent from persisted levels; distance is recalculated against the actual decision price.

The isolated trend-pullback smoke backtest makes no AI provider calls. Run it after the required historical candle and market-structure cache coverage has been verified:

~~~bash
python scripts/run_historical_backtest.py \
  --symbol BTC/USD \
  --lineage trend-pullback-v1 \
  --days 30 \
  --modes research \
  --structure-cache-mode require
~~~

The initial `trend-pullback-v1` parameters are deliberately simple research hypotheses, not production thresholds. Entry hierarchy is mandatory: both 4h/1d must grant trend permission; at least one strong 15m/60m support must be close to the decision price; both 5m/15m need sufficient resistance room; and the 1m/5m bounce requires confirmations on both short timeframes. Every absolute level is reclassified as support or resistance against the actual decision price and its distance is recalculated there; stale timeframe-side labels and stored `distance_pct` are never trusted. The strategy remains hard-blocked from PAPER.

Historical and walk-forward runners can now consume `public.historical_market_structure` directly. Cached rows are matched **exactly** to each prepared Quant snapshot's `source_candle_open_time`, validated against the expected market-structure version/history length, then rebased to the actual decision price. `--structure-cache-mode prefer` uses cache hits and falls back to the already point-in-time candle-computed structure on misses; `require` fails on any eligible cache miss; `off` disables the overlay. The walk-forward CLI supports `--workers N`; CPU-bound windows run in separate processes while one lightweight parent process owns checkpointing and Research Experiment persistence. Worker count is operational only and does not change windows, strategy logic or evidence semantics. The current 4-vCPU / 8-GB VPS has been verified with `--workers 3`: three child workers each saturate roughly one CPU core while the parent remains near idle, leaving one vCPU available for PostgreSQL/API work. During the ETH run, worker RSS was roughly 450-470 MB each, so memory remained comfortably below host capacity. Interleaved log lines such as `window=1`, `window=2`, `window=3` indicate the three windows currently being processed; when one completes, that worker advances to the next pending window. This adapter does not alter Quant scores and never uses a prior stale cache row as a substitute for the exact source candle.

### Point-in-time market regime metadata

`backend/app/services/market_regime.py` classifies each decision context from already-closed Quant snapshots. It keeps the existing directional `regime` field for historical diagnostics and adds a six-state `primary_regime` for learning/research:

~~~text
trend_up
trend_down
range
volatile
low_volatility
transition
~~~

Direction uses local consensus across 60m/15m/5m/1m and macro consensus across 4h/1d. Volatility is a separate axis: 5m/15m/60m volatility is square-root-of-time normalized and compared with the 4h/1d baseline, yielding `compressed`, `normal`, `expanded` or `unknown`. These thresholds are descriptive metadata, not calibrated trading thresholds.

The classifier is attached to PAPER strategy snapshots, historical trade-entry audit records and the compact DeepSeek Quant context. This creates stable labels for later champion/challenger and post-trade learning without silently changing current strategy behavior. Walk-forward window-level regime summaries remain retrospective reporting metadata and are a separate concept.

### Walk-forward and deterministic benchmarks

`backend/app/services/walk_forward.py` now provides a provider-free chronological evaluation layer:

- rolling train/test partitions;
- configurable purge gap between training and test;
- configurable embargo before the next test partition;
- frozen strategy evaluation on test partitions only;
- fee/slippage-aware buy-and-hold;
- a long/flat SMA trend baseline whose signal uses only prior closed bars and executes at the next bar open;
- retrospective bull/bear/range regime labels;
- high-volatility labeling from the top quartile of observed test-window volatility when at least four windows exist;
- compounded and mean test returns, drawdown/trade aggregates, paired benchmark deltas and regime breakdowns.

The v1 train partition is deliberately **not** used to optimize parameters yet. It exists as a clean historical partition for future champion/challenger or parameter-selection logic. This prevents the framework from quietly becoming an automated curve-fitting machine, humanity having already produced enough of those.

After VPS data work is complete, an example run is:

~~~bash
python scripts/run_walk_forward_benchmark.py \
  --symbol BTC/USD \
  --lineage trend-pullback-v1 \
  --start 2019-01-01 \
  --end 2026-07-01 \
  --train-days 365 \
  --test-days 90 \
  --purge-minutes 1440 \
  --embargo-days 7 \
  --benchmark-interval 240 \
  --benchmark-sma-lookback 20 \
  --structure-cache-mode require \
  --output /tmp/trend-pullback-btc-walk-forward.json \
  --resume
~~~

The runner fetches each test window with only the historical warm-up required for deterministic features, instead of loading the entire 1m dataset into memory at once. It also fetches only matching persistent structure rows for cache-eligible timeframes and reports eligible snapshots, hits, misses, fallbacks, invalid rows and per-timeframe hit rates. For `trend-pullback-v1`, the historical runner now uses a lean Quant precompute profile: unused price-action enrichment is skipped, 1m market-structure work is skipped, and in strict `require` mode the 15m/60m/4h/1d structure calculation is not duplicated because those snapshots are overlaid from the already validated persistent cache. Core Quant scores, ATR, volatility, RSI, MACD, momentum and VWAP calculations are unchanged.

Prepared Quant windows are cached under `/tmp/tradingcenter-prepared-cache` by candle fingerprint plus feature profile, so identical reruns can reuse the expensive precompute. Progress is printed for both `quant_precompute` and `strategy_replay`. When `--output` is supplied, each completed window is checkpointed to `<output>.checkpoint`; `--resume` restores those completed windows after an interrupted run, and the checkpoint is removed only after the final report is written successfully. It makes zero AI provider calls. Broad `--structure-cache-mode require` runs should be used only after the required cache coverage has been verified.

When `DATABASE_BACKEND=postgres`, the same runner also persists a `research_experiments` row plus one idempotent `research_experiment_windows` row per completed test window. The checkpoint carries the `research_experiment_id`, so `--resume` continues the same experiment when possible; window identity is `(experiment_id, window_index)`, preventing duplicate rows. Persistence is best-effort and cannot change strategy evaluation output. A database persistence failure is logged and the deterministic walk-forward continues.

Protected read-only dashboard endpoints:

~~~text
GET /v1/research/experiments
GET /v1/research/experiments/{experiment_id}
GET /v1/research/experiments/{experiment_id}/windows
~~~

The dashboard Research section reads those records without granting trading authority. `RESEARCH != PAPER != LIVE`: stored research results cannot place orders, mutate genomes or thresholds, activate PAPER strategies, modify Risk Guard/Python Chief behavior, or promote challengers. The promotion sequence remains:

~~~text
purged walk-forward
→ regime analysis
→ regime-aware safety gate
→ consistency/evidence gates
→ PAPER shadow
→ Champion
→ later regime-controlled activation
~~~

The old Q2/Q1 diagnostics remain available for reproducibility:

~~~bash
nice -n 10 python scripts/analyze_entry_failure_modes.py
nice -n 10 python scripts/validate_room_005_q1_oos.py
~~~

Do not use the Q1 validator to retune ROOM_0.05pct. Its result is archived and its old distance semantics are known to be unsuitable for promotion.

### Important cost-control status

Backtest and research scripts do **not** call Gemini, DeepSeek, Kimi, Claude or OpenAI. Their `--ai-cost` value is simulated accounting only.

The live PAPER Intelligence pipeline does make real provider calls and records estimated usage cost. A deterministic global hourly/daily AI budget is implemented and blocks new provider calls when either configured cap is reached. The production PAPER VPS currently enables those caps. A separate provider-specific kill switch remains a production-hardening item.

## Authentication

The public home page is the sign-in screen. The dashboard and all non-public application routes are protected with Supabase Auth and cookie-based SSR sessions.

Users can sign in with either:

- their Supabase Auth email address; or
- a username.

Username resolution runs only on the trusted VPS backend. A user's custom username is read from Supabase Auth `user_metadata.username`. If no custom username exists, the part of the email address before `@` is accepted as a fallback username.

The application intentionally does not expose a sign-up form. Authorized users should be created in Supabase Auth.

### Backend API protection

The FastAPI backend is public on the network but protected at the application layer:

- `/health` is public for service monitoring.
- `/v1/auth/login` is public because it exchanges valid login credentials for a Supabase session.
- Every other `/v1/*` endpoint requires a valid Supabase access token in `Authorization: Bearer <token>`.
- The backend verifies access tokens against Supabase Auth before executing protected handlers.
- `SUPABASE_SECRET_KEY` remains VPS-only and is never exposed to the browser or Vercel client bundle.

Required Vercel variables:

```env
NEXT_PUBLIC_SUPABASE_URL=
NEXT_PUBLIC_SUPABASE_PUBLISHABLE_KEY=
TRADING_API_URL=https://api.tradingcenter.intenzze.com
```

## TradingCenter data backend

Application data and authentication are intentionally separable. Supabase Auth continues to protect the web/API login flow, while TradingCenter application data can use either Supabase REST or the VPS-local PostgreSQL 17 database.

~~~env
DATABASE_BACKEND=supabase
DATABASE_URL=
~~~

`DATABASE_BACKEND=supabase` remains the default so a repository pull cannot silently switch storage. For local PostgreSQL, set `DATABASE_BACKEND=postgres` only after the local schema and migrated data have been verified. `DATABASE_URL` is VPS-only and must point to the dedicated `tradingcenter` database on localhost.

The local schema is versioned under `backend/postgres/migrations/`: `001_initial.sql` creates the migrated TradingCenter application schema, `002_learning_engine.sql` adds the post-trade learning dataset, `003_research_learning.sql` adds Research sources/jobs/segments/strategy candidates plus Research AI-cost attribution, and `004_research_media.sql` adds video keyframe metadata. These migrations intentionally omit Supabase RLS/runtime-role assumptions. The migration tool `backend/scripts/migrate_supabase_to_postgres.py` copies public TradingCenter tables through the existing Supabase REST API, upserts into local PostgreSQL, validates per-table row counts, refuses to target a database not named `tradingcenter`, and supports `--verify-only` plus table subsets for staged cutover.

Do not delete Supabase application data merely because a local migration has completed. Keep it as the rollback source until the PostgreSQL-backed workers/API and row-count verification have been accepted for the intended production cutover. Supabase Auth remains separate and is not replaced by this migration.

## Market data

Market Data v1 uses Kraken Spot public REST endpoints as the first provider. No Kraken account or Kraken API key is required for these public market-data requests.

Default symbols:

- `BTC/USD`
- `ETH/USD`

Every 60 seconds the VPS worker stores:

- ticker/price and 24-hour market statistics;
- recent 1-minute OHLC candles;
- top 10 order-book levels;
- spread, USD depth and deterministic order-book imbalance.

The worker writes to:

- `public.market_snapshots`
- `public.market_candles`
- `public.market_order_book_snapshots`

All three tables have RLS enabled and are intended to be read through the authenticated backend rather than directly from anonymous clients.

Worker configuration:

```env
MARKET_DATA_PROVIDER=kraken
MARKET_DATA_SYMBOLS=BTC/USD,ETH/USD
MARKET_DATA_POLL_SECONDS=60
MARKET_DATA_CANDLE_INTERVAL_MINUTES=1
MARKET_DATA_CANDLE_WRITE_LIMIT=5
MARKET_DATA_ORDER_BOOK_LEVELS=10
KRAKEN_API_URL=https://api.kraken.com/0
```

Systemd service template:

```text
deploy/systemd/tradingcenter-market-data.service
```

## Quant engine

Quant Engine reads shared market data from the configured TradingCenter data backend and calculates deterministic indicators before any AI model sees the market state. Trading calculations use 1m, 5m, 15m and 60m. Separate 4h and 1d snapshots provide higher-timeframe market-structure context.

Indicators:

- RSI 14 using Wilder-style smoothing;
- MACD 12/26 with 9-period signal;
- ATR 14;
- rolling volume-weighted VWAP over 20 candles;
- 10-candle momentum;
- 20-candle log-return volatility;
- 20-candle support and resistance;
- latest order-book imbalance.

The engine combines normalized indicator components into a deterministic score from `-1` to `1` and a simple `bullish`, `neutral` or `bearish` bias. This is input for later AI reasoning, not an execution instruction.

Quant snapshots are stored in:

```text
public.quant_snapshots
```

The worker requires at least 40 closed candles. On first start, when stored history is insufficient, it bootstraps recent Kraken candles once and then returns to consuming the configured shared data store.

Configuration:

```env
QUANT_POLL_SECONDS=60
QUANT_HISTORY_CANDLES=120
QUANT_MIN_CANDLES=40
QUANT_TIMEFRAMES=1,5,15,60
MACRO_STRUCTURE_TIMEFRAMES=240,1440
```

Each agent genome keeps its existing trading weights on 1m/5m/15m/60m. Separate 4h (240m) and 1d (1440m) snapshots are now maintained as macro market-structure context for major support/resistance zones and broader breakout/breakdown location. They do not directly change the genome's short-horizon Quant score because the seed genomes have no 240m/1440m trading weights. Quant snapshots are idempotent per source candle, so repeated worker cycles do not create duplicate snapshots for the same symbol/timeframe/candle.

Systemd service template:

```text
deploy/systemd/tradingcenter-quant.service
```

Latest quant state is exposed through the protected endpoint:

```text
GET /v1/quant/latest?symbol=BTC/USD&interval_minutes=15
```

## Deterministic support/resistance engine

TradingCenter now derives support/resistance zones directly from the same closed OHLCV candles used by Quant instead of treating the lowest/highest value from the last 20 candles as the only market structure.

The first deterministic level engine:

- finds confirmed pivot highs and pivot lows using only candles already closed at the evaluation time;
- clusters nearby pivots into price zones using ATR-aware tolerance;
- scores every zone from 0 to 100 using repeated touches, reaction size in ATR units, relative volume, recency and support/resistance role reversal;
- labels zones as `weak`, `moderate` or `strong`;
- exposes the nearest support/resistance price, strength and distance in percent;
- keeps up to five support and resistance zones per timeframe;
- preserves the old `support_20` and `resistance_20` fields for compatibility;
- does **not** change the current Quant score or production entry threshold yet.

Because the engine runs inside `compute_quant_snapshot`, the same closed-candle/no-lookahead logic is available to live/PAPER snapshots on 1m/5m/15m/60m plus the new 4h/1d macro snapshots. Historical 240m/1440m candles are now imported for BTC/USD and ETH/USD across Q1 + Q2 2026: 1,086 four-hour candles and 181 daily candles per symbol. This makes historical macro-structure research valid for those periods. The Intelligence layer receives the structured levels and is explicitly told to consider repeated touches, role reversals, distance, cross-timeframe agreement and the 4h/1d structural backdrop.

This is market context, not a guarantee that price will respect a level. Structure-based entry/exit rules must be validated separately before they are allowed to change PAPER behavior.

## Planned strategy and signal expansion

This is a later research phase, not part of the current Q1/Q2 validation block. The goal is to let different agents use genuinely different deterministic trading signals and strategy families instead of only weighting the same Quant inputs differently.

Planned signal families:

- **Candlestick patterns:** bullish/bearish engulfing, hammer, shooting star, doji, morning/evening star, inside bar and pin-bar style rejection.
- **Fibonacci context:** 23.6%, 38.2%, 50%, 61.8% and 78.6% retracement zones plus extensions. Fibonacci levels must be anchored to deterministic swing-high/swing-low or pivot logic, never drawn subjectively after the fact.
- **Market structure:** higher highs/lows, lower highs/lows, breakouts, retests, support/resistance reactions and trend/pullback state.
- **Trend signals:** EMA relationships/crosses, price-vs-EMA state and trend-strength measurements.
- **Volume signals:** relative-volume spikes, volume-confirmed breakouts and volume confirmation/rejection.
- **Divergence:** deterministic price-vs-RSI or similar momentum divergence where the definition can be reproduced exactly in backtests.

Signals should be stored as measurable values where possible, for example distance to a Fibonacci level, distance to resistance, candle-body/wick ratios, relative volume and breakout strength, instead of reducing everything to a vague boolean.

Planned agent strategy families include:

- momentum;
- mean reversion;
- breakout;
- trend pullback;
- support/resistance reaction;
- volatility breakout.

A strategy registry is now implemented in `backend/app/services/strategy_registry.py`. Genomes can identify a `strategy_type`, and each registered strategy declares its required timeframes plus whether it is research-only. The existing PAPER lineages continue to fall back to `weighted_signal_v1`; `trend_pullback_v1` is the first separate registered research strategy. Evolution may later mutate bounded parameters or combine compatible filters, but new strategy logic must still be deterministic, backtestable and validated out-of-sample before reaching PAPER.

## Shared AI intelligence

The shared intelligence worker runs once for the entire BTC/ETH market context instead of making every future colony agent pay to rediscover the same information.

Central model configuration lives in `backend/app/ai/catalog.py`:

- **Gemini 3.8 Flash**: optional news/event classification and interpretation. Google Search discovery is currently disabled.
- **DeepSeek V4.1 Flash**: interpretation of deterministic quant measurements.
- **Claude Sonnet 5 Macro Agent**: macro and cross-asset synthesis over the shared research.
- **Claude Sonnet 5 Critic Agent**: separate independent critic and risk review.
- **Kimi K3**: retained for the optional Research Learning evidence-review path and historical Macro shadow comparison; it is no longer the PAPER Macro Agent.
- **GPT-5.6 Terra**: legacy chief-trader synthesis while `PYTHON_CHIEF_TRADER_ENABLED=false`; synthesis/explanation only when Python-chief mode is enabled.

The chain is selectively gated. Gemini or local event ingestion supplies news context; deterministic Quant is interpreted by DeepSeek every Intelligence cycle. Claude Macro assesses macro context at most once per `MACRO_ANALYSIS_CACHE_SECONDS` (default 10800 / 3 hours), with only a cache produced by the active Claude Macro provider/model eligible for reuse. Python compares DeepSeek direction with Claude Macro regime deterministically. The separate Claude Critic runs only on disagreement. OpenAI synthesis runs only when that conflict path is active or Claude raises risk/contradiction flags, and never feeds back into the trading score.

The worker defaults to one shared run every 15 minutes. Gemini Google Search discovery is currently hard-disabled with `NEWS_RESEARCH_ENABLED=false`; when disabled, the worker skips both the Gemini news call and the cached-news path. DeepSeek Quant, Claude Macro, Claude Critic and OpenAI can continue to evaluate the shared deterministic context.

### News taxonomy and deterministic event risk

News is not treated as equally important. The Intelligence layer now defines five explicit categories before downstream models consume news:

- **Macro:** Fed/FOMC decisions, CPI, PCE, NFP, unemployment and other major macro releases. Highest trend-level importance.
- **Regulation:** material laws, enforcement, taxation, ETF/regulatory decisions and major policy changes affecting crypto markets.
- **Infrastructure:** exchange hacks, blockchain outages, bridge exploits, stablecoin depegs and other failures that can create immediate market stress.
- **Market/Industry:** institutional flows, large corporate/ETF developments and other relevant industry events with lower default severity.
- **Low Signal:** forum opinions, influencer commentary, generic price predictions and other weak evidence. These should be ignored or heavily discounted.

Each retained event is normalized to structured fields including `category`, `severity`, `impact`, `confidence`, `source_quality`, `event_time`, `symbols` and `surprise`. Surprise matters because a fully expected central-bank decision is not equivalent to an unexpected one.

Python computes the final event-risk score deterministically using category, severity, source quality, confidence and surprise. The current method is `max_weighted_event_v1`, which uses the highest weighted event as the aggregate event risk. In Python-chief mode the score is carried into Risk Guard and can block new exposure at the configured/default threshold; risk-reducing exits still bypass that entry restriction. With Python-chief mode disabled, event risk remains observational for compatibility with current PAPER behavior.

The enabled Python-chief lifecycle is:

`Market Data -> Python Quant/Event Risk -> DeepSeek Quant (15m) -> Claude Sonnet 5 Macro (3h cache) -> deterministic agreement gate -> separate Claude Sonnet 5 Critic only on disagreement -> OpenAI synthesis only on conflict/risk -> Python Decision Engine -> Python Risk Guard -> PAPER`.

OpenAI remains explanation-only and is excluded from score, confidence and position sizing. Claude Critic is an adversarial risk authority rather than a directional trader: `block_entry=true` vetoes new BUY entries, while `risk_level=high` reduces approved entry notional using `CRITIC_HIGH_RISK_SIZE_MULTIPLIER` (default 0.50).

### Planned free news/data ingestion sources

Gemini Google Search remains **disabled**. The planned production direction is to let Python ingest a small set of fixed free/public sources, deduplicate and classify the raw events locally, and only send the highest-signal events into the AI chain when AI interpretation is useful.

Priority order:

1. **Primary macro data:** official central-bank/statistical sources for Fed/FOMC decisions, CPI, PCE, NFP, unemployment and similar releases. Python should calculate structured surprise from actual vs forecast/consensus when those fields are available.
2. **GDELT:** broad geopolitical and world-news monitoring for conflict, policy shocks and global risk-off events.
3. **cryptocurrency.cv:** crypto-specific headlines for exchange hacks, blockchain outages, stablecoin problems and other Infrastructure/Market events.
4. **SEC / EDGAR feeds:** primary-source U.S. regulatory filings, ETF/regulatory milestones and enforcement-related developments.
5. **CoinGecko Demo, optional later:** supplemental market/stablecoin information only where Kraken or the other feeds do not already provide the needed signal.

The goal is deliberately **not** to maximize source count. Four primary ingestion families are enough for the first version; CoinGecko is optional. Python should first perform source allow-listing, timestamp normalization, deduplication, category mapping and low-signal rejection. Only then may selected events be passed to AI.

Market-event ingestion is now implemented behind `MARKET_EVENT_FEEDS_ENABLED=false` by default. The first deterministic source set is:

- **Alpha Vantage** for broad market/news sentiment, using `ALPHA_VANTAGE_API_KEY`.
- **GDELT** for geopolitical/world-event discovery; no API key is required.
- **Federal Reserve monetary-policy RSS** for primary-source U.S. central-bank announcements; no API key is required.
- **SEC press-release RSS** for U.S. regulatory/enforcement announcements; no API key is required. `SEC_USER_AGENT` should identify TradingCenter and provide a contact address for SEC fair-access compliance.
- **BLS Public Data API v2** for CPI, unemployment and nonfarm-payroll macro observations, using `BLS_API_KEY`.
- **BEA NIPA API** for GDP and PCE-price-index macro observations, using `BEA_API_KEY`.

The implemented flow is:

`public/API feeds -> Python ingestion -> fail-soft source status -> dedupe -> deterministic taxonomy -> severity/source quality/direction -> deterministic event_risk -> Claude Macro analysis -> Claude Critic when gated -> Python Decision Engine -> Python Risk Guard`, with OpenAI explanation kept outside the decision path.

The taxonomy now includes `geopolitics` in addition to macro, regulation, infrastructure, market/industry and low-signal events. Every source failure is isolated so one unavailable feed does not abort the Intelligence cycle. External event data is cached through the existing news cache, so the default one-hour TTL also protects the Alpha Vantage free quota. BLS/BEA values are treated as macro observations with `event_risk=0` until release-time timestamps and expectation/forecast surprise data are added; the system does not invent a surprise value.

When `MARKET_EVENT_FEEDS_ENABLED=true`, local feeds take precedence over Gemini news discovery. `NEWS_RESEARCH_ENABLED` remains false by default, so Gemini Google Search stays off unless it is explicitly re-enabled later. This keeps the preferred **local push instead of AI pull** architecture.


DeepSeek empty-content responses are treated as a recorded provider result rather than immediately aborting the entire Intelligence cycle. The shared Intelligence retry path records the first attempt's usage/cost and makes one bounded retry with a stricter compact-JSON instruction. Provider diagnostics log finish reason and token counts when DeepSeek returns empty content. The persisted Intelligence audit context still keeps the broader deterministic Quant snapshot, while DeepSeek now receives a dedicated smaller analysis context: IDs/timestamps and legacy duplicate fields are omitted, live order-book imbalance is sent once per symbol instead of repeated on every timeframe, 1m/5m keep nearest-level context only, and 15m/60m/4h/1d include at most the two strongest support/resistance zones per side. The Quant analyst output is also explicitly bounded to short timeframe notes and small signal/risk arrays. This reduces provider token pressure without changing deterministic indicators, agent genomes, Risk Guard rules or PAPER execution behavior. DeepSeek Quant keeps low reasoning enabled but now has a 4096-token output ceiling instead of 2400 so the provider has room to finish its JSON after reasoning; the ceiling is only a maximum and does not alter the downstream trading logic. If that first Quant attempt is truncated or invalid, the single bounded retry disables DeepSeek thinking with `reasoning_effort=none`, caps generation at 2048 tokens and asks only for compact JSON. The first attempt therefore keeps analytical reasoning, while the fallback prioritizes completing a usable structured response instead of repeating an expensive reasoning pass.

```env
INTELLIGENCE_POLL_SECONDS=900
PYTHON_CHIEF_TRADER_ENABLED=false
MARKET_EVENT_FEEDS_ENABLED=false
NEWS_RESEARCH_ENABLED=false
NEWS_CACHE_TTL_SECONDS=3600
```

It stores:

- `public.intelligence_runs`
- `public.intelligence_outputs`
- token and estimated cost entries in `public.ai_usage`

AI output cannot execute an order. The colony already routes requested actions through deterministic Risk Guard before the execution layer can act. In Python-chief mode, OpenAI is additionally removed from trade-direction scoring and Claude can only supply risk-reducing flags.

Latest completed shared intelligence is available through the protected endpoint:

```text
GET /v1/intelligence/latest
```

## Autonomous paper colony

The first autonomous colony loop runs only in PAPER mode. On startup it ensures five generation-0 seed agents exist, each with a different genome:

- momentum day trader;
- balanced day trader;
- news-reactive day trader;
- conservative day trader;
- macro swing trader.

Every agent consumes the same shared intelligence run. In legacy mode, deterministic genome weights still combine quant, news, macro and the OpenAI chief intent. In Python-chief mode, OpenAI is removed from the numerator and its old weight is retained only as a neutral normalization reserve so existing thresholds are not silently amplified. Python then converts Quant/News/Macro into each agent's BUY / SELL / HOLD request.

Before a paper order is allowed, the deterministic Risk Guard checks:

- agent status and net equity;
- confidence threshold;
- peak-to-current drawdown;
- trade cooldown;
- risk budget per trade;
- maximum position size;
- available paper cash;
- stop-loss and take-profit levels;
- in Python-chief mode, deterministic event risk and Claude's structured `block_entry` risk flag.

Historical research now supports **structure-aware stop/target placement** through a backtest-only risk-plan hook. The frozen first hypothesis places the stop 0.25% below the nearest strong support (strength >= 70), places the target 0.10% below the nearest meaningful resistance (strength >= 45), searches 15m/60m/4h/1d structure, and optionally rejects entries below 2:1 reward-to-risk. Position sizing is recalculated from the structure-derived stop distance. The hook defaults to disabled and is not used by the PAPER colony or live Risk Guard.

Risk-reducing exits are never blocked by entry cooldown or drawdown rules. Open paper positions are also monitored every colony poll for stop-loss, take-profit and maximum-holding-time exits.

Shared AI cost is allocated equally across active agents once per intelligence run. Exchange fees and simulated slippage are tracked separately. Agent net equity subtracts external AI/data/funding costs while avoiding a second subtraction of exchange fees and slippage already reflected in paper cash and mark-to-market equity.

Defaults:

```env
COLONY_POLL_SECONDS=60
AGENT_BIRTH_CAPITAL_USD=100
PAPER_FEE_BPS=40
PAPER_SLIPPAGE_BPS=5
```

Systemd service:

```text
deploy/systemd/tradingcenter-colony.service
```

## Evolution lifecycle

Lifecycle rules are enforced by the colony worker after every newly processed intelligence run:

- an agent dies when net equity is at or below 50% of birth capital;
- open positions are force-closed before a dead agent is retired;
- an agent may reproduce when net equity reaches at least 300% of birth capital and enough free paper cash exists to fund a child;
- the child's birth capital is transferred from the parent instead of being created from nothing;
- child agents inherit the parent genome with deterministic 5% mutations and generation/parent lineage links;
- parents remain active after reproduction and must rebuild their capital before another child can be funded.

## Backtesting

TradingCenter includes a protected deterministic historical backtest endpoint:

```text
POST /v1/backtest/run
```

The current backtest replays historical OHLC data through the same 1m/5m/15m/60m quant calculations, per-genome timeframe weights, deterministic Risk Guard and paper fill/fee/slippage engine used by the paper colony. Candle series are aligned by close time, so a higher-timeframe candle is never used before it has actually closed. Strategy evaluation follows the live Intelligence cadence (15 minutes by default), and the quant-only score keeps the historical component normalization with unavailable News/Macro and the legacy chief/reserve slot treated as neutral rather than silently renormalizing Quant upward. It also supports an assumed per-agent AI cost for each Intelligence evaluation.

Backtests expose two explicit modes:

- `faithful` (default): keeps Quant at the same component weight and legacy normalization used by the live genome while unavailable News/Macro/OpenAI context remains neutral.
- `research`: normalizes the deterministic multi-timeframe Quant signal so the Quant/timeframe genome can be studied independently. Research output must not be interpreted as a replay of the full live strategy.

Runs include score diagnostics such as strategy/quant score ranges, entry/exit signal counts and the remaining gap to each threshold. Old Gemini news, historical order-book state and historical Kimi/Claude/OpenAI outputs are not reconstructed when they are unavailable.

For longer research windows, TradingCenter has a separate `public.historical_candles` store. Kraken's downloadable OHLCVT files can be imported without mixing research archives into the live candle table. The Kraken CSV format does not include VWAP, so historical backtests derive an explicit typical-price VWAP proxy `(high + low + close) / 3` and mark `historical_vwap_estimated=true` in the result.

### Full BTC/ETH structure-history import

Kraken's official full OHLCVT archive currently covers each market from its first Kraken trade through 2026-06-30. TradingCenter has a selective importer for that archive:

~~~bash
cd /opt/tradingcenter/app/backend
source .venv/bin/activate
set -a
source /etc/tradingcenter/.env
set +a

nice -n 10 python scripts/import_kraken_full_history.py --download
~~~

The downloader is resumable between Kraken's five official multipart files, verifies the assembled archive against Kraken's published SHA-256, and streams only the requested BTC/USD + ETH/USD CSV members into `public.historical_candles`. Re-running the import is safe because the historical table upserts on its existing primary key.

The structure-first defaults are deliberately:

~~~text
window:      2019-01-01 through 2026-06-30
symbols:     BTC/USD, ETH/USD
timeframes:  5m, 15m, 60m, 240m, 1440m
1m:          excluded by default
~~~


After candle import, historical market structure is precomputed once into `public.historical_market_structure`:

~~~bash
nice -n 10 python scripts/precompute_historical_market_structure.py
~~~

The persistent cache defaults to 15m/60m/4h/1d for BTC/USD + ETH/USD from 2019-01-01 through 2026-06-30. It is resume-safe and keyed by symbol, timeframe, source candle, market-structure version and history length. To avoid repeating the reference-price bug found during ROOM validation, the cache stores **absolute zones only**; `distance_pct` is deliberately not persisted. Support/resistance side and distance are recalculated against the actual decision price when the cache is consumed.

5m structure can be persisted later with:

~~~bash
nice -n 10 python scripts/precompute_historical_market_structure.py \
  --intervals 5,15,60,240,1440
~~~

The persistent market-structure cache intentionally remains 15m/60m/4h/1d by default; 1m does not need its own persisted structure cache. Full 1m BTC/USD + ETH/USD history for 2019-01-01 through 2026-06-30 has now been imported for short-horizon confirmation, protective-exit replay and path diagnostics. Kraken OHLCVT is sparse, so absent wall-clock minutes are not automatically missing data. A database consistency check confirmed that no stored 5m candle lacks all corresponding 1m candles inside its five-minute interval.

The archive is large (roughly five 2 GB parts), so the downloader refuses to start unless at least 12 GiB is free in the archive directory. It stores its resume state beside the archive and supports `--restart-download` if a corrupted/abandoned download must be discarded.

After extracting a Kraken OHLCVT archive, import each required symbol/timeframe file with:

```bash
cd backend
source .venv/bin/activate
set -a
source /etc/tradingcenter/.env
set +a

python scripts/import_kraken_ohlcvt.py \
  --file /path/to/PAIR_1.csv \
  --symbol BTC/USD \
  --interval 1
```

Repeat for the configured 1m, 5m, 15m and 60m files for BTC/USD and ETH/USD. A backtest request can then set `history_days` (up to 30) to use the historical store instead of Kraken's short REST OHLC window.

For the exact April 2026 research window, use the dedicated warm-up importer. It downloads Kraken's Q1 2026 OHLCVT archive if it is not already present, reads only XBT/USD and ETH/USD at 1m/5m/15m/60m, filters to 2026-03-15 through 2026-03-31, and upserts only that slice:

~~~bash
cd /opt/tradingcenter/app/backend
source .venv/bin/activate
set -a
source /etc/tradingcenter/.env
set +a

python scripts/import_kraken_q1_warmup.py
python scripts/run_runup_sweep.py
~~~

The import is idempotent and makes zero AI provider calls.

After the six-window run-up sweep, profile the surviving entries with:

~~~bash
python scripts/analyze_gated_entries.py
~~~

The deterministic market-structure entry experiment tests whether the new support/resistance engine improves the already-selected 120m / 0.25% run-up research gate. It does **not** change PAPER trading. The default variants compare the run-up baseline with: strong support within 1% on 15m or 60m; blocking strong resistance within 0.75%; support strength greater than resistance strength; strong nearby support confirmed on both 15m and 60m; and a combined structure-confluence rule. A strong level keeps the engine's existing 70/100 threshold. All variants reuse the same prepared historical Quant snapshots and make zero AI provider calls.

~~~bash
python scripts/analyze_market_structure_entries.py
~~~

Results are written to `/tmp/tradingcenter-market-structure-entry-test.json` and include per-window return, max drawdown, trades, wins/losses, gate rejections plus aggregate win rate and average net PnL per trade. Thresholds are explicit CLI arguments so later validation can reuse frozen values instead of silently tuning them in code.

After Q2 discovery, validate only the unchanged run-up baseline and the frozen strong-support-near hypothesis on February/March Q1. This keeps the Q2-selected structure thresholds fixed and avoids wasting time replaying rejected variants:

~~~bash
python scripts/analyze_market_structure_entries.py \\
  --months 2026-02,2026-03 \\
  --variants A_runup_baseline,B_strong_support_near \\
  --lookback 120 \\
  --max-runup 0.25 \\
  --structure-timeframes 15,60 \\
  --strong-min 70 \\
  --max-support-distance 1 \\
  --max-resistance-distance 0.75 \\
  --output /tmp/tradingcenter-q1-market-structure-validation.json
~~~

The runner now reports Quant precompute progress for each symbol/month so a long deterministic replay does not appear stalled. It still makes zero AI provider calls.


The frozen strong-support-near rule also reduced Q1 February/March mean return loss from roughly -1.03% to -0.21%, reduced mean drawdown from roughly 1.14% to 0.27%, and cut 13 trades to 4 while keeping the only winner. That is evidence that the level filter can reject weak entries, but it is not yet a profitable edge: none of the four Q1 symbol/month windows finished positive and the surviving sample is small.

The next discovery-only block keeps that support filter unchanged and tests simple zero-threshold entry confirmations instead of tuning numeric cutoffs: positive 1m/5m momentum, positive 15m Quant state, 1m price above VWAP, positive 15m MACD histogram, a fast 1m momentum+VWAP bounce, and 1m+5m momentum agreement. It does not change PAPER behavior and makes zero AI calls:

~~~bash
python scripts/analyze_support_entry_confirmations.py
~~~

Any confirmation that looks useful on Q2 must be frozen before it is checked on Q1. Breakout/retest and relative-volume confirmation are intentionally left for a later deterministic signal block rather than approximated from fields that do not yet represent those concepts directly.


The next research block isolates exit/risk design while keeping the strongest current entry hypothesis fixed: 120m/0.25% run-up guard + strong support within 1% on 15m/60m + positive 15m MACD histogram. It compares the existing genome stop/target with structure-derived stop/target and then the same structure plan with a frozen minimum 2:1 R/R gate:

~~~bash
python scripts/analyze_structure_risk_reward.py
~~~

Variants:

- **A_fixed_genome_risk:** current fixed genome stop-loss / take-profit logic.
- **B_structure_stop_target:** stop below nearest strong support and target below nearest meaningful resistance; no minimum R/R filter.
- **C_structure_stop_target_rr2:** same structure levels, but candidate entries below 2:1 reward/risk are rejected.

The corrected research replay now evaluates protective exits on every available base 1m candle using high/low rather than waiting for the 15-minute decision close. If both stop and take-profit fall inside the same 1m candle range, the backtest assumes the stop was hit first. This is deliberately conservative because OHLC alone cannot reveal intraminute order.

Every closed trade now records MFE, MAE, MFE/MAE in R, time-to-excursion, 15/60/240-minute post-exit movement and a point-in-time regime label based only on closed 60m/240m Quant snapshots. Regime labels are audit metadata only and do not alter entry or PAPER behavior.

The structure-risk runner compares the fixed-genome baseline, structure stop/target, the frozen 2:1 structure gate, and two controlled follow-up families. Fixed-genome-stop targets are tested at exactly 0.5R, 0.75R, 1.0R and 1.5R because current MFE is often below 1R. ATR structure stops are tested at 0.5x, 0.75x, 1.0x and 1.25x ATR both without a minimum R/R gate and with the existing 2:1 gate. The ATR comes from the same timeframe as the selected support. The script is deterministic, makes zero AI calls, writes /tmp/tradingcenter-structure-risk-reward.json, and does **not** change PAPER behavior.

The runner also records the structure-derived reward/risk available at every qualifying entry-signal evaluation point, independently of whether a trade is later opened. Results are bucketed as <0.5R, 0.5-1R, 1-1.5R, 1.5-2R, 2-3R and >=3R, grouped by symbol and point-in-time market regime. Missing support/resistance remains visible as unavailable rather than being silently discarded.

The dedicated entry-failure diagnostic reuses the same prepared Quant cache and does only one baseline strategy replay per symbol/month:

~~~bash
python scripts/analyze_entry_failure_modes.py
~~~

It measures, for every qualifying entry candidate, whether +0.25R/+0.5R/+0.75R/+1R is reached before the full -1R stop reference, with adverse-first handling when both sides are touched inside the same 1m candle. It also reports structure-plan failure reasons and aggregates the existing scale-aware winner/loser entry features across 1m/5m/15m/60m/4h/1d. Here `1R` is defined diagnostically as `entry_price * genome.stop_loss_pct`; this does not change PAPER execution.

The same diagnostic now also separates first-hit behavior for **actual executed baseline entries**, using each trade's exact initial stop distance as 1R. Q2 discovery compares three room-to-resistance thresholds (0.05%, 0.10%, 0.15%) using the closest available 5m/15m resistance, plus one frozen composite `ROOM_BOUNCE` rule: local resistance room >=0.10%, 15m range position <=90%, 1m MACD >=0.05% of price and 1m momentum >=0.15%. These are research-only gates; none alter PAPER.

To avoid repeating the expensive Quant stage, the structure-risk runner now loads the full requested period once per symbol, precomputes Quant once, and slices the prepared evaluation points into the requested monthly windows. The prepared Quant points are also cached on local disk under `/tmp/tradingcenter-quant-cache-<uid>/`, keyed by a SHA-256 fingerprint of the actual historical candles and relevant Quant settings. A later run with unchanged data prints `quant_cache=hit` and skips Quant precomputation. Use `--rebuild-cache` only when intentionally forcing a fresh precompute.

The default analysis replays the 120m / 0.25% gate with configured PAPER fee/slippage and zero AI cost across BTC/USD and ETH/USD for April, May and June. It compares winner and loser entry state on each timeframe using scale-aware metrics such as MACD as a percentage of price, ATR%, VWAP distance%, support/resistance distance, and 20-candle range position. Full samples and aggregate feature statistics are written to `/tmp/tradingcenter-gated-entry-analysis.json`.

For independent out-of-sample validation, import all of Q1 from the already-downloaded Kraken archive, then score February and March. January is deliberately used as warm-up because an exact January test would require late-December 2025 candles:

~~~bash
python scripts/import_kraken_q1_warmup.py \
  --start 2026-01-01T00:00:00Z \
  --end 2026-04-01T00:00:00Z

python scripts/analyze_gated_entries.py \
  --months 2026-02,2026-03 \
  --validate-q2-hypotheses \
  --output /tmp/tradingcenter-q1-oos-entry-validation.json
~~~

The directional check compares the Q1 winner/loser means with the Q2-discovered directions only. It does not tune new thresholds, and correlated indicators are not treated as independent statistical tests.

### Current historical research dataset

Kraken historical OHLCVT is stored in `public.historical_candles`. Current coverage is:

| Symbol | Timeframe | Rows | Coverage |
| --- | ---: | ---: | --- |
| BTC/USD | 1m | 3,832,190 | 2019-01-01 → 2026-06-30 |
| BTC/USD | 5m | 787,108 | 2019-01-01 → 2026-06-30 |
| BTC/USD | 15m | 262,576 | 2019-01-01 → 2026-06-30 |
| BTC/USD | 60m | 65,681 | 2019-01-01 → 2026-06-30 |
| BTC/USD | 240m | 16,426 | 2019-01-01 → 2026-06-30 |
| BTC/USD | 1440m | 2,738 | 2019-01-01 → 2026-06-30 |
| ETH/USD | 1m | 3,519,254 | 2019-01-01 → 2026-06-30 |
| ETH/USD | 5m | 783,552 | 2019-01-01 → 2026-06-30 |
| ETH/USD | 15m | 262,536 | 2019-01-01 → 2026-06-30 |
| ETH/USD | 60m | 65,679 | 2019-01-01 → 2026-06-30 |
| ETH/USD | 240m | 16,425 | 2019-01-01 → 2026-06-30 |
| ETH/USD | 1440m | 2,738 | 2019-01-01 → 2026-06-30 |

The full Kraken archive import is idempotent. The large source ZIP is not needed after successful import and may be removed from the VPS.

Historical support/resistance is persisted separately in `public.historical_market_structure`. Population is performed by `scripts/precompute_historical_market_structure.py`; the table is designed to be resume-safe and versioned by `market_structure_version` plus history length. Persisted records contain absolute zones and strength/touch metadata, not reference-bound distance percentages.

The current validation target is a 30-day comparison of `faithful` and `research` modes before running the full five-lineage × two-symbol matrix. Warm-up candles are used only to calculate indicators; the scored evaluation window is explicitly bounded to the requested historical period. With complete 1-minute data, 30 days at the 15-minute Intelligence cadence produces exactly 2,880 evaluation steps.

Long historical runs precompute Quant snapshots only at actual Intelligence evaluation times instead of recalculating every timeframe on every base candle. Higher-timeframe snapshots are cached by closed-candle index, and the same prepared Quant dataset can be reused across FAITHFUL and RESEARCH runs. This keeps strategy semantics unchanged while removing the dominant redundant Pandas work.

For an optimized 30-day validation with progress output and persisted results:

~~~bash
cd /opt/tradingcenter/app/backend
source .venv/bin/activate
set -a
source /etc/tradingcenter/.env
set +a

python scripts/run_historical_backtest.py \
  --symbol BTC/USD \
  --lineage momentum-day \
  --days 30
~~~

Progress is reported separately for `quant_precompute` and `strategy_replay`. The historical runner defaults to `--ai-cost 0`; that value is accounting simulation only and this runner never calls Gemini, DeepSeek, Kimi, Claude or OpenAI.

Every closed trade now includes an audit record with entry/exit timestamps and prices, strategy and Quant scores, timeframe scores, exit reason, holding time, fees, slippage, gross PnL and net PnL. Results also summarize exit reasons and average holding time.

A deterministic analysis runner reuses the same prepared Quant data to compare execution-cost assumptions without making new AI calls. It also measures whether delaying `signal_exit` by 15/30/60/120 minutes would have improved the gross exit price, and measures post-entry returns over the same horizons to expose weak entry timing.

~~~bash
python scripts/analyze_historical_backtest.py \
  --symbol BTC/USD \
  --lineage momentum-day \
  --days 30 \
  --mode faithful
~~~

The default cost scenarios are frictionless execution, the configured PAPER fee/slippage values, and an 80 bps fee stress case. These are research scenarios, not claims about a future live venue fee schedule.

The same runner now analyzes pre-entry score/price trajectories at -60/-30/-15/0 minutes and runs isolated entry-gate experiments without changing the production genome:

- A: current baseline;
- B: strategy score must still be rising at entry;
- C: the entry signal must be no older than 30 minutes;
- D: the 15-minute Quant score must confirm the entry with a positive score;
- E: the prior 60-minute price run-up must not exceed 1%.

In the latest June BTC/USD momentum-day run, B/C/D rejected zero entries while E reduced the run from 27 trades to 18 and improved the PAPER-cost result from -9.18% to -4.84%. E is therefore a hypothesis worth testing, not a production rule.

The full run-up sweep is now implemented in:

~~~bash
python scripts/run_runup_sweep.py
~~~

It evaluates 24 run-up gates per window (4 lookbacks × 6 thresholds), each under frictionless and configured PAPER costs, for BTC/USD and ETH/USD across April/May/June. It writes the detailed result set to `/tmp/tradingcenter-runup-sweep.json` and makes zero AI provider calls. The historical store now contains the required pre-window warm-up data; the old Q2-only archive limitation no longer applies.

One FAITHFUL-mode caveat matters when interpreting the planned five-lineage matrix: unavailable News/Macro components stay neutral and the Quant component keeps its live weight. With the current seed genomes, only `momentum-day` can theoretically cross its entry threshold from Quant alone. Zero-trade FAITHFUL results for the other seed lineages are therefore expected by construction and must not be misread as proof that those full AI-assisted strategies are bad.

Backtest results are persisted in:

```text
public.backtest_runs
```


### Blocked scale-in research

The read-only blocked scale-in diagnostic analyzes PAPER BUY decisions that were emitted while the same agent/symbol position episode was already open and then rejected by either `insufficient_risk_capacity` or `trade_cooldown`.

It deliberately keeps scale-in research separate from entry-quality and exit-quality research. Layer A reconstructs the historical saved state and persisted Risk Guard reason. Layer B runs staged sizing counterfactuals at 5%, 8% and 10% of remaining paper cash while preserving the genome cooldown, risk-based notional ceiling, per-symbol `max_position_pct` cap and colony exposure guard. The actual episode exit is frozen so this experiment isolates position sizing rather than silently turning into another exit experiment.

Evidence is counted primarily by unique position episodes, not raw blocked-signal count. Multiple blocked BUY decisions inside one open position are therefore not treated as independent observations.

No migration or database writes are required. The runner reads existing immutable trades, agent decisions, risk snapshots and `decision_forward_outcomes`, makes zero AI-provider calls and does not change PAPER behavior.

~~~bash
python scripts/analyze_blocked_scale_in_opportunities.py \
  --tranches 0.05,0.08,0.10 \
  --output /tmp/tradingcenter-blocked-scale-in-opportunities.json
~~~

Optional `--since`, `--until` and `--symbols` filters limit which blocked decisions define the research sample. `--fee-bps` and `--slippage-bps` can freeze explicit cost assumptions; otherwise the runner records the current runtime PAPER settings and marks that historical fee/slippage settings were not separately snapshotted.


## Dashboard

The authenticated Next.js dashboard now reads live backend state instead of placeholder module data. It displays:

- active/dead agents, generation and reproduction count;
- colony net equity and allocated AI cost;
- open position count;
- latest 1m/5m/15m/60m trading Quant plus 4h/1d macro-structure state;
- recent agent decisions;
- latest intelligence status;
- recent persisted backtests.

The dashboard consumes the protected backend endpoint:

```text
GET /v1/dashboard/overview
```

## Execution modes

TradingCenter has three explicit modes:

- **BACKTEST**: historical data, simulated capital and accelerated evaluation.
- **PAPER**: live market/news/signals with simulated capital and simulated fills.
- **LIVE**: real market data and real exchange orders. Live execution is not implemented yet and is hard-gated by backend environment configuration.

Paper mode is the default.

## Trading horizon

The project is for short-horizon trading, not month-long investing.

- **Day trading**: default maximum hold is 18 hours.
- **Swing trading**: default maximum hold is 72 hours.
- Every position must have an exit thesis and a maximum holding time.

## Colony rules

Each agent starts with a defined birth capital.

- **Death:** net equity <= 50% of birth capital.
- **Reproduction:** net equity >= 300% of birth capital, with child capital funded from parent paper cash.
- **Mutation:** child genomes receive deterministic 5% mutations within bounded risk parameters.
- **Net equity** includes AI/API costs, exchange fees, funding, slippage and direct data costs.
- **Lifecycle thresholds stay global across lineages for now:** death/reproduction rules must remain comparable while strategy variation lives in the genome. Do not introduce family-specific selection pressure until data justifies it.
- Exchange withdrawals are never permitted for agent credentials.

## AI roles

The Python-chief architecture is implemented behind `PYTHON_CHIEF_TRADER_ENABLED`. The repository default is `true`; existing VPS environments still control the effective value through `/etc/tradingcenter/.env`. Enabling it is a separate operational change and should follow backend verification; Research Learning jobs do not control this feature flag.

When Python-chief mode is enabled:

- **Gemini**: optional interpretation/classification of pre-filtered news events; Google Search grounding remains separately controlled and is currently disabled.
- **DeepSeek**: quantitative interpretation over deterministic market metrics. The deterministic Quant score remains the primary numeric input; DeepSeek output is retained for analysis/shadow evaluation.
- **Claude Sonnet 5 Macro Agent**: macroeconomic and cross-asset interpretation. It is persisted as `role=macro`, has its own prompt/cost/shadow metrics, and never emits critic vetoes.
- **Claude Sonnet 5 Critic Agent**: a separate `role=critic` agent using the same model family with an adversarial risk-review prompt. It returns structured risk warnings and may set `block_entry=true`; it can only reduce risk and cannot create a trade.
- **Kimi**: no longer participates in the PAPER Intelligence chain; it remains available for the separate Research Learning evidence-review worker and as historical Macro shadow data.
- **OpenAI**: optional synthesis/explanation only. It summarizes agreement, disagreement, evidence quality and uncertainty, is excluded from BUY/SELL/HOLD scoring, and a failed synthesis call does not fail the Python-chief Intelligence run.
- **Python**: the actual Chief Trader. It combines each agent genome's deterministic Quant/News/Macro inputs into BUY/SELL/HOLD, preserves the legacy score scale with a neutral reserve for the removed OpenAI chief component, and passes every requested action through deterministic Risk Guard.

Enabled decision path:

~~~text
market data + event/news feeds
          |
          v
 deterministic Python features
          |
   +------+------+------+
   |             |      |
DeepSeek      Claude Sonnet 5   Claude Sonnet 5
 Quant         Macro Agent        Critic Agent
   +-------------+------+
          |
          v
 Python Decision Engine
   BUY / SELL / HOLD
          |
          v
 Python Risk Guard
 event risk + critic block
          |
          v
        PAPER

OpenAI receives the shared analysis for synthesis/explanation only.
Its output cannot change the Python decision.
~~~

With `PYTHON_CHIEF_TRADER_ENABLED=false`, the existing legacy OpenAI chief-decision path remains active for compatibility. For database compatibility, synthesis output is still persisted with the legacy `chief_trader` role until that storage constraint is migrated.

## Structure

```text
app/                       Next.js control panel
lib/supabase/              Supabase SSR auth clients
proxy.ts                   Next.js 16 auth/session proxy
backend/app/               FastAPI trading backend
backend/app/dependencies/  FastAPI authentication dependencies
backend/app/services/      Trading and colony services
backend/app/workers/       Long-running VPS workers, including post-trade learning and Research media processing
backend/tests/             Python tests
deploy/systemd/            VPS service templates
supabase/migrations/       Supabase schema history
backend/postgres/           Local PostgreSQL schema
docs/                      Architecture
```

## Web

```bash
npm install
npm run dev
```

## Backend

```bash
cd backend
python -m venv .venv
source .venv/bin/activate
pip install -e ".[dev]"
uvicorn app.main:app --reload --port 8100
pytest
```

Backend verification must be rerun after decision-architecture changes before any VPS activation. The remaining known test-suite warning is an upstream Starlette/httpx deprecation warning and does not represent a failing TradingCenter test.

## Safety and remaining production gaps

Already enforced:

- AI providers never receive exchange secrets.
- The frontend never receives exchange secrets.
- The autonomous colony worker requires PAPER mode.
- LIVE cannot be enabled from the dashboard.
- LIVE configuration is hard-gated by backend settings.
- Risk-reducing exits can bypass entry restrictions so a position is not trapped by cooldown/drawdown checks.

Still missing before real-money use:

- provider-specific AI spend kill switches in addition to the existing global hourly/daily budget guard;
- Kraken private authentication and order adapter;
- exchange WebSocket/private order and fill tracking;
- startup and continuous exchange reconciliation;
- persistent exchange order IDs and idempotent order submission;
- emergency kill switch;
- operational alerting;
- controlled canary rollout with deliberately small real capital.

Colony-wide maximum daily loss and total-exposure guards are already implemented for PAPER and configured on the production VPS.

The repository currently exposes `live_execution_implemented=false`. LIVE trading is not implemented.
