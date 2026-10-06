# TradingCenter architecture and roadmap

## Design principle

Target architecture: AI analyzes evidence; deterministic Python decides what action is requested, what is mathematically true, what is permitted and what reaches execution. Python-chief is now the default with `PYTHON_CHIEF_TRADER_ENABLED=true`; the legacy OpenAI-chief path remains only for compatibility.

TradingCenter is intentionally split into three concerns:

1. **Research and intelligence** produce structured opinions, macro context and risk warnings. AI output cannot create an executable trade.
2. **Deterministic trading code** combines configured evidence into BUY/SELL/HOLD, calculates position sizing/accounting and applies risk limits.
3. **Execution** is isolated behind an exchange adapter and can never bypass the deterministic Risk Guard.

## Runtime architecture

~~~text
                    Public market/news sources
                              |
                              v
                    Deterministic Python
               ingestion / Quant / event risk
                              |
                              v
                        AI ANALYSTS
             DeepSeek Quant every 15 minutes
             Claude Sonnet 5 Macro cached for 3 hours
             Claude Sonnet 5 Critic only on disagreement
             OpenAI synthesis only on conflict/risk
             OpenAI decision weight = 0
             role kill switches -> local neutral/deterministic fallback
                              |
                              v
                   Python Decision Engine
             agent genome + deterministic score
                              |
                     BUY / SELL / HOLD
                              |
                              v
                    Python Risk Guard
          event risk + critic veto/risk sizing
                              |
                    +---------+---------+
                    |                   |
                    v                   v
                PAPER fill         LIVE adapter
                simulator          (future Kraken)
~~~

## Application layers

### Next.js / Vercel

The web application is the authenticated control and observability layer.

Responsibilities:

- Supabase Auth session handling;
- live colony dashboard;
- agent state, genealogy and lifecycle visibility;
- PnL and AI-cost reporting;
- quant/intelligence visibility;
- persisted backtest results.

The browser never receives Supabase service credentials or exchange secrets.

### Python / VPS

The VPS is the trusted trading runtime.

Responsibilities:

- Kraken market-data ingestion;
- deterministic Quant Engine;
- shared AI Intelligence worker;
- autonomous PAPER colony;
- deterministic Risk Guard;
- paper execution;
- lifecycle/reproduction;
- backtest engine;
- future live exchange adapter and reconciliation.

### Data persistence and Supabase Auth

Supabase Auth remains the identity/session layer. TradingCenter application data uses a selectable persistence backend: Supabase REST is the rollout-safe default, while a dedicated PostgreSQL 17 database on the VPS is supported for local storage. The two concerns are deliberately separated so moving application data does not simultaneously replace authentication.

Important tables include:

~~~text
agents
paper_accounts
paper_positions
trades
agent_decisions
agent_ledger
market_snapshots
market_candles
market_order_book_snapshots
historical_candles
historical_market_structure
quant_snapshots
intelligence_runs
intelligence_outputs
ai_usage
backtest_runs
~~~

RLS is enabled on trading tables. Trusted backend services use server-side credentials.

## Market data

The initial market-data provider is Kraken Spot.

Current research and PAPER symbols:

~~~text
BTC/USD
ETH/USD
~~~

Live workers maintain:

- ticker and 24-hour statistics;
- 1m / 5m / 15m / 60m trading OHLC state;
- 4h / 1d OHLC state for macro market structure;
- order-book snapshots;
- spread and depth;
- deterministic order-book imbalance.

The Quant Engine calculates:

- RSI 14;
- MACD 12/26/9;
- ATR 14;
- rolling VWAP;
- momentum;
- volatility;
- support/resistance;
- order-book imbalance;
- a normalized score from -1 to 1.

Each genome applies its own trading weights to 1m/5m/15m/60m. The 4h/1d snapshots are kept outside those direct weights and provide broader support/resistance and breakout/breakdown context to shared Intelligence.

## Deterministic market structure

The Quant layer now derives reproducible support/resistance zones from closed OHLCV candles before AI analysis.

For each configured timeframe the engine:

- confirms local pivot highs/lows without using future candles beyond the current snapshot;
- clusters nearby pivots with an ATR-aware price tolerance;
- scores zone strength from repeated touches, post-touch reaction in ATR units, relative volume, recency and role reversal;
- exposes strong/moderate/weak labels plus nearest-level distance;
- stores structured support/resistance zones in `quant_snapshots`.

The legacy 20-candle extrema remain available, but they are no longer the only market-structure representation. Live analysis now calculates the same deterministic zone model on 4h and 1d candles, giving roughly 20 days and 120 days of structural context with the default 120-candle history. Those macro snapshots are advisory context and are not direct genome timeframe weights; structure-aware trading rules still require historical and out-of-sample validation.

Historical structure is also persisted separately in `public.historical_market_structure`. The cache stores absolute zone prices/widths, strength, touches, reaction/volume metadata and the structure algorithm version, but not `distance_pct`. Distances and support/resistance side must be rebased against the actual decision price when consumed. This keeps historical structure reusable and prevents stale timeframe-close distances from being treated as entry-price distances.


## Research Results persistence

Research experiment history is persisted in PostgreSQL as an observability-only subsystem:

- `public.research_experiments` stores run identity, immutable configuration snapshots, lifecycle status and aggregate summaries.
- `public.research_experiment_windows` stores one row per test window, benchmark deltas, retrospective regime metadata, historical-structure cache statistics and the full audit result.
- `(experiment_id, window_index)` is unique, so checkpoint resume can safely upsert already-known windows instead of duplicating them.
- `run_walk_forward_benchmark.py` keeps its JSON output/checkpoint behavior and makes zero AI provider calls. PostgreSQL persistence is best-effort and is not part of the strategy calculation path.
- Walk-forward execution itself lives in `app/services/walk_forward_runner.py`; the CLI and the post-trade experiment orchestrator call the same execution core. Post-trade runs use a frozen genome, frozen execution protocol, strict persistence and a dedicated PostgreSQL session-level advisory lease. Existing `running` rows found without an active owner are logged as recovery states and are never restarted automatically.
- `scripts/run_post_trade_experiment.py` is a manual research-only entrypoint. It materializes deterministic experiment variants from a `post_trade` candidate and stops after `completed` / `failed` / `interrupted`; it does not start Historical Validation, Evidence Policy, Strategy Version creation, Challenger creation, PAPER Shadow or PAPER/LIVE mutation.
- Protected `GET /v1/research/experiments*` endpoints expose stable read-only schemas to the Next.js Research dashboard.
- Challenger History is infrastructure/observation only. It does not perform promotion, PAPER activation, regime routing or production mutation.

The Research dashboard separates Walk-forward Runs, Strategy Experiments, Challenger History and the existing Research Learning source pipeline. Walk-forward details provide Overview, Windows, Regimes and Benchmarks without presenting research controls as execution controls.

Walk-forward execution supports process-based `--workers N` parallelism. Completed windows are returned to one parent process, sorted by window index, checkpointed atomically and persisted into the same Research Experiment. On the current 4-vCPU / 8-GB VPS, `--workers 3` is the verified operational default for heavy runs: the three child processes each consume roughly one CPU core while the parent remains lightweight, leaving one vCPU available for PostgreSQL/API/other services. The current ETH validation observed roughly 450–470 MB RSS per worker. A low CPU percentage on the parent PID is expected and is not evidence that the run is idle.

Completed Research Results can be passed directly into Learning Analyzer through the Historical Validation Adapter:

~~~bash
/opt/tradingcenter/app/backend/.venv/bin/python \
  scripts/run_learning_analyzer.py \
  --source historical_validation \
  --research-experiment-id <experiment-uuid> \
  --output /tmp/historical-validation-analysis.json
~~~

The authority boundary remains explicit:

~~~text
RESEARCH != PAPER != LIVE
~~~

Research persistence cannot place orders, alter strategy thresholds/genomes, change Risk Guard or Python Chief behavior, activate a PAPER strategy, or promote a challenger.

## Research candidate validation

Research-video hypotheses cannot move directly into PAPER. After rule extraction and deterministic feature normalization, every `research_rule_spec_v1` candidate follows a provider-free validation path:

~~~text
draft candidate
    |
    v
logical consistency gate
    |
    +--> contradictory / unsupported / non-long -> rejected
    |
    v
180-day historical preflight
    |
    v
chronological walk-forward
2019-01-01 -> 2026-07-01 by default
(clamped to common data coverage)
    |
    +--> fee/slippage-aware buy-and-hold
    +--> lookahead-free 4h SMA trend benchmark
    |
    v
challenger eligibility
    |
    +--> validated
    +--> rejected
~~~

The contradiction gate is deterministic Python. It detects impossible ALL-entry combinations such as mutually exclusive pivot states, structure-direction conflicts, conflicting equalities and numeric constraints with an empty intersection.

Default walk-forward policy uses 365 training days, 90 test days, a 1-day purge and a 7-day embargo. A candidate is challenger-eligible only if the configured minimum evidence gate passes: at least four walk-forward windows, at least ten completed trades, positive mean out-of-sample return, positive mean delta versus both benchmarks and worst maximum drawdown no greater than 20%.

A `validated` candidate remains `research_only=true`. The Research worker may now materialize that exact validated snapshot as an immutable `strategy_versions` row and an eligible Challenger. The bridge freezes the genome, validation summary and source evidence behind a SHA-256 evidence fingerprint, then moves the mutable candidate status to `challenger`. It still does not permit PAPER or LIVE promotion.

Promotion hardening remains locked to this order:

~~~text
purged walk-forward
→ regime analysis
→ regime-aware safety gate
→ consistency/evidence gates
→ PAPER shadow
→ Champion
→ later regime-controlled activation
~~~

Regime analysis is derived from the completed test-window/trade results and remains observational until its later safety-gate stage. This order prevents promotion thresholds from being tuned around incomplete regime samples.

## Evidence Policy v1

The first post-walk-forward evidence layer is implemented as an immutable, read-only replication gate. It consumes persisted `historical_validation` Learning Analysis runs and never mutates their findings.

`evidence-policy-v1` returns one of:

~~~text
NOT_ENOUGH_EVIDENCE
EVIDENCE_SUPPORTED
DATA_QUALITY_BLOCKED
~~~

The v1 support path is deliberately structural rather than tuned around the first BTC result. Compatible evidence must use the same lineage, strategy version, analyzer version, descriptive analysis policy and feature registry, while coming from distinct Research Experiments. A finding is only structurally supported when its direction is reproduced in at least one independent same-symbol analysis whose Research Experiment evaluation period does **not overlap** the primary period, and confirmed in a compatible analysis for another symbol. Re-running the same BTC history under a new experiment ID therefore cannot manufacture replication.

Sample size, independent windows, effect size, direction consistency, feature coverage, regime coverage and multiple-comparison metadata are persisted in the evaluation snapshot but **not assigned invented numeric cutoffs in v1**. These dimensions can receive explicit thresholds only in a later version after more real validation data exists.

Each evaluation stores a SHA-256 fingerprint of the complete Learning Analysis evidence set. Re-running against an unchanged evidence set is idempotent; adding a new replication creates a new append-only evaluation instead of overwriting the prior reference point.

The policy has no Strategy Proposal, Challenger creation, PAPER, Risk Guard, Champion, promotion or LIVE authority. `EVIDENCE_SUPPORTED` means only that the v1 replication structure is satisfied.

Protected observability:

~~~text
GET /v1/learning/analyses/{run_id}/evidence-policy
~~~

Run an immutable evaluation with:

~~~bash
python scripts/run_evidence_policy.py \
  --learning-analysis-run-id <learning-analysis-run-uuid> \
  --output /tmp/evidence-policy.json
~~~

## Challenger Registry, PAPER Shadow and Promotion Gate v2

The persistence layer for future champion/challenger evolution is implemented independently from the evidence policy. Existing `strategy_candidates` remain research hypotheses; a Challenger instead references an immutable `strategy_versions` snapshot.

~~~text
strategy_versions (immutable)
        |
        v
challengers (immutable definition)
        |
        +--> challenger_events (append-only lifecycle + rejection reasons)
        +--> challenger_research_experiments (exact validation provenance)
        |
        v
paper_shadow_runs (execution_authority=false)
        |
        +--> paper_shadow_events
        +--> paper_shadow_observations
        +--> paper_shadow_results
        |
        v
champion_history (append-only transition / rollback provenance)
~~~

The dashboard and protected API remain read-only. A narrow Strategy Proposal bridge runs inside the Research worker for `research_source` candidates that are already `validated`, have `challenger_eligibility.eligible=true`, and have a matching immutable Evidence Policy evaluation with `status=EVIDENCE_SUPPORTED`. The bridge itself does not manufacture evidence support: it fails closed until that evidence exists. When allowed, it creates exactly one immutable Strategy Version and Challenger per source candidate, records `created`, `validation_passed` and `marked_eligible` events, and freezes the exact candidate validation plus Evidence Policy snapshot behind a SHA-256 fingerprint.

PAPER Shadow v1 is a separate non-executing worker. It bootstraps the first incumbent Champion from an active, unhalted PAPER agent, preferring agents with reliable Lifecycle evidence and then normalized net equity. Once `champion_history` exists, that append-only history is the source of the incumbent snapshot. A Challenger may now receive multiple immutable `paper_shadow_runs` records across its lifecycle, all with `execution_authority=false`. The first run starts from eligibility; a DEFERRED decision caused by thin Shadow evidence starts a larger follow-up sample, while an INVALIDATED stale-Champion comparison starts a fresh run against the current Champion. The worker reuses already-completed shared Intelligence runs, evaluates Champion and Challenger on the same market snapshot, persists at most one observation per run/symbol, and makes zero additional AI provider calls.

Shadow v1 evaluates forward signal quality after a frozen horizon (default 240 minutes) and completes after a frozen observation minimum (default 192 observations). The result is descriptive only: it records BUY/SELL/HOLD counts, action-quality statistics, disagreement rate and Challenger-minus-Champion deltas. It cannot place orders, create PAPER positions, mutate an agent, change Risk Guard or grant trading authority.

Promotion Gate v2 is the only component allowed to convert the frozen promotion evidence package into a Champion-registry decision. Each immutable `PromotionEvidenceSnapshot v1` identifies the exact Shadow run, Shadow evidence fingerprint, frozen Champion baseline/config/metrics, historical economic and window-consistency evidence, retrospective regime evidence and Evidence Policy snapshot. Decisions are append-only and lifecycle-linked with `evaluation_sequence_number` and `previous_evaluation_id`; identical policy/evidence fingerprints are idempotent. `PROMOTED` means the complete evidence package passed. `REJECTED` means sufficient evidence exists and the Challenger failed. `DEFERRED` means more evidence is required and records an explicit `next_evaluation_condition`. `INVALIDATED` means the comparison itself is no longer valid, for example because the Champion changed. A stale baseline is therefore never treated as Challenger failure. PROMOTED appends a new `champion_history` row with `previous_champion_version_id` preserved for rollback provenance. Promotion changes no PAPER agent, Risk Guard, order flow or LIVE authority; `execution_authority=false` remains explicit.

Promotion evaluations preserve `primary_reason_code`, the complete `reason_codes[]`, structured `reason_details`, and any `next_evaluation_condition`. Challenger current status remains derived from the latest append-only event. Lifecycle aggregates such as first/latest evaluation time and evaluation counts are derived from append-only decisions rather than duplicated as mutable Challenger columns.

## Champion PAPER Activation v1

Champion registry status and PAPER execution authority remain separate concerns.

~~~text
champion_history
      |
      v
paper_strategy_activations (immutable)
      |
      +--> paper_strategy_activation_events (append-only)
      |      PENDING -> ACTIVE
      |      ACTIVE -> DRAINING / SUSPENDED / REVOKED
      |      SUSPENDED -> ACTIVE / REVOKED
      |      DRAINING -> REVOKED
      |
      +--> current_paper_strategy_activations (read-only view)
      |
      +--> paper_strategy_activation_agents
             |
             v
        canonical Champion PAPER agent
             |
             v
       Activation Authority Gate
             |
             v
          Risk Guard
             |
             v
         PAPER execution
~~~

Every promoted Champion first becomes an immutable `PENDING` activation. The activation copies the exact Promotion Gate `evidence_fingerprint`; it never recomputes it. Each authority event stores `state_machine_version=activation-state-machine-v1`, actor, reason and evidence. Activation status is derived from the latest append-only event rather than stored as mutable truth.

The canonical Champion agent is provisioned only when a valid transition to `ACTIVE` is attempted. It is bound to the exact immutable `strategy_version.config_snapshot`, uses `execution_role=champion`, and is excluded from colony genome mutation/reproduction. Research-only strategy types remain globally blocked in ordinary PAPER agents; the exact activated Champion strategy version is the only path that can receive PAPER execution permission.

The Activation Authority Gate runs before the existing deterministic Risk Guard. `ACTIVE` may request entries and exits. `DRAINING` and `SUSPENDED` block new entries while preserving exits and protective execution. `REVOKED` is terminal and may only be applied after the canonical Champion agent is flat.

Two separate kill switches preserve rollout safety:

~~~text
PAPER_CHAMPION_ACTIVATION_ENABLED=false
PAPER_CHAMPION_EXECUTION_ENABLED=false
~~~

Activation registration may be enabled independently so promoted Champions can be recorded as `PENDING`. `PENDING -> ACTIVE` fails closed while Champion execution is disabled and additionally requires explicit `no_lookahead_approved=true` plus `operator_approved=true`. No MANUAL_OVERRIDE activation reason exists in v1; only `PROMOTION_GATE_PROMOTED` and `ROLLBACK` are valid.

Regime-controlled activation remains a later, separately versioned policy. v1 does not invent regime thresholds inside the activation service.

Promotion Gate v2 is functionally frozen after hardening. Historical promotion evidence fails closed unless net PnL, execution-cost evidence, drawdown evidence, window consistency and retrospective regime evidence are present; bad economics, excessive drawdown or poor window consistency cannot promote. The current Shadow floors of 192 matured observations and 24 actionable signals per side are explicitly provisional and uncalibrated. They may only change through the separate Evidence Calibration process after genuinely independent forward evidence exists.

## Shared AI Intelligence

AI research is shared by the colony so agents do not pay to rediscover the same market state independently.

Current roles:

~~~text
Gemini
  optional event/news classification and interpretation
  Google Search discovery currently disabled

DeepSeek
  quantitative interpretation of deterministic measurements

Claude Sonnet 5 — Macro Agent
  macro and cross-asset interpretation only
  separate persisted role/output/cost/shadow metrics

Claude Sonnet 5 — Critic Agent
  independent adversarial risk review
  emits risk_level / block_entry warnings only
  separate persisted role/output/cost/shadow metrics

Kimi
  no longer the PAPER Macro Agent
  retained for optional Research Learning review and historical shadow comparison

OpenAI
  synthesis / explanation only
  cannot create or alter BUY / SELL / HOLD
~~~

The deterministic Quant worker runs every 60 seconds. DeepSeek Quant interpretation follows the 15-minute Intelligence cadence. Claude Sonnet 5 Macro is refreshed every 3 hours by default (`MACRO_ANALYSIS_CACHE_SECONDS=10800`), and only cache produced by the active Claude Macro provider/model may be reused. Python calls the separate Claude Sonnet 5 Critic only when DeepSeek direction and Claude Macro regime disagree. OpenAI synthesis is conditional on that conflict/risk path and has no decision authority.

Gemini Google Search discovery is currently disabled with NEWS_RESEARCH_ENABLED=false. When local market-event feeds are enabled, deterministic Python ingestion supplies the news/event context instead of giving an LLM open-ended discovery control.

In Python-chief mode, AI output is advisory. Claude Macro provides the configured macro interpretation; DeepSeek remains primarily analytical/shadow because the numeric Quant component comes from deterministic Python. Claude Critic is a separate agent role and may only reduce risk through structured flags. OpenAI is not part of the trade score and its synthesis call is fail-soft. Final trade actions are produced by deterministic Python and then passed through deterministic Risk Guard. With the feature flag disabled, the legacy OpenAI chief-decision path remains available for compatibility.

## Agent strategy

The initial colony contains five generation-0 lineages:

~~~text
momentum-day
balanced-day
news-reactive-day
conservative-day
macro-swing
~~~

Each genome controls:

- component weights for Quant / News / Macro, plus the legacy OpenAI-chief weight retained as a neutral normalization reserve in Python-chief mode;
- timeframe weights;
- entry and exit thresholds;
- minimum confidence;
- risk per trade;
- maximum position allocation;
- stop loss;
- take-profit risk/reward;
- maximum drawdown;
- cooldown;
- maximum event-risk threshold;
- trading style.

Agents consume the same shared Intelligence run but can reach different decisions because deterministic Python applies each genome's own component/timeframe weights and thresholds. OpenAI synthesis is explicitly excluded from this calculation. Claude is not converted into trade direction: `block_entry=true` deterministically changes a candidate Python BUY to HOLD and remains a second hard check in Risk Guard. `risk_level=high` reduces approved BUY notional by the configured multiplier (default 0.50); exits are never blocked by the critic.

## Risk and execution

Trade intent does not equal permission to trade.

The deterministic Risk Guard verifies:

- agent lifecycle status;
- net equity;
- confidence;
- drawdown;
- cooldown;
- risk budget;
- available cash;
- current position;
- maximum position size;
- deterministic event-risk threshold;
- Claude critic `block_entry` flag for new exposure;
- stop-loss and take-profit constraints.

Risk-reducing exits can bypass entry restrictions that should not prevent a position from being closed.

Maximum holding time is deterministic:

~~~text
day   = 18 hours
swing = 72 hours
~~~

The current PAPER broker models long spot positions only:

- BUY opens or increases a long position;
- SELL reduces an existing long position;
- CLOSE closes the full long position;
- HOLD performs no trade.

Short selling, leverage, futures and derivatives must be implemented as explicit exchange capabilities rather than being faked into the current spot model.

## PAPER cost control

Shared Intelligence and caching reduce duplicate AI cost. A deterministic global AI spend guard is backed by `public.ai_usage`:

- configurable hourly and daily USD limits;
- a pre-call budget check for provider requests;
- automatic refusal of new provider calls after a configured cap is reached;
- fail-closed behavior when an enabled budget cannot be verified.

Provider-specific spend guards add a second layer:

- DeepSeek, Anthropic/Claude, OpenAI, Gemini and Kimi have independent hourly/daily soft and hard limits;
- Anthropic spend combines Claude Macro + Claude Critic because they share the same provider;
- soft-limit crossings are warnings/observability only and do not alter provider priority, role selection, BUY/SELL/HOLD, Risk Guard or execution;
- hard-limit crossings reject only new calls to the affected provider;
- PAPER Intelligence persists an auditable local `python/budget-guard-v1` fallback for blocked calls while optional synthesis is skipped and legacy AI-chief mode falls back to HOLD.

Role-scoped provider kill switches:

~~~env
DEEPSEEK_QUANT_ENABLED=true
CLAUDE_MACRO_ENABLED=true
CLAUDE_CRITIC_ENABLED=true
OPENAI_SYNTHESIS_ENABLED=true
~~~

A disabled paid role is replaced by an auditable local `python/kill-switch-v1` output with zero provider cost. DeepSeek Quant falls back to deterministic Quant snapshots. Disabled Macro is neutral. Disabled Critic is low-risk/non-vetoing. OpenAI synthesis is simply omitted as it has no decision authority. Existing deterministic protective exits remain independent of all AI provider calls.

## Accounting

An agent's lifecycle is based on net equity, not gross trading performance.

~~~text
net_equity =
  gross_equity
  - AI costs
  - exchange fees
  - funding fees
  - slippage costs
  - direct data costs
~~~

Lifecycle thresholds:

~~~text
death        <= 25% of birth capital
reproduction >= 300% of birth capital
~~~

These lifecycle thresholds remain global across agent lineages for the current evaluation phase. Strategy diversity belongs in the genome (weights, thresholds, risk, sizing, exits and timeframe use); family-specific death/reproduction thresholds would introduce different selection pressure and make lineage comparisons harder to interpret before there is evidence to justify that change.

A child is funded from the parent's available paper capital. Reproduction does not create artificial money.

Child genomes inherit the parent strategy with bounded deterministic mutation.

## Backtesting architecture

Backtesting uses the same deterministic Quant, Risk Guard and paper execution logic as the PAPER colony wherever historical inputs exist.

Historical candles are aligned by close time. A higher-timeframe candle is never visible before it has closed.

### FAITHFUL mode

"faithful" keeps the same Quant component weight used by the live genome.

Unavailable historical components remain neutral:

~~~text
News                 = 0
Macro                = 0
Legacy chief/reserve = 0
~~~

This mode answers:

> What would this genome do if only the historically reconstructable Quant evidence were available?

It must not be treated as a full replay of the live AI strategy.

### RESEARCH mode

"research" normalizes the multi-timeframe Quant signal to study the deterministic Quant/timeframe genome independently.

This mode is for:

- threshold research;
- timeframe-weight research;
- trade-frequency analysis;
- risk-setting experiments;
- rejecting weak deterministic variants before PAPER testing.

It must not be presented as the performance of the full live strategy.

### Diagnostics

Backtest output includes:

- min/max/mean Quant score;
- min/max/mean strategy score;
- entry/exit threshold;
- entry/exit signal counts;
- closest gap to entry/exit threshold;
- fees;
- slippage;
- assumed AI cost;
- drawdown;
- wins/losses;
- evaluated steps.

This is deliberately more useful than merely reporting "0 trades" and then changing thresholds blindly.

## Historical research dataset

A separate `public.historical_candles` table keeps research archives isolated from live market data.

Current Kraken coverage:

~~~text
BTC/USD
  1m:   2019-01-01 → 2026-06-30   3,832,190 rows
  5m:   2019-01-01 → 2026-06-30   787,108 rows
  15m:  2019-01-01 → 2026-06-30   262,576 rows
  60m:  2019-01-01 → 2026-06-30    65,681 rows
  240m: 2019-01-01 → 2026-06-30    16,426 rows
  1d:   2019-01-01 → 2026-06-30     2,738 rows

ETH/USD
  1m:   2019-01-01 → 2026-06-30   3,519,254 rows
  5m:   2019-01-01 → 2026-06-30   783,552 rows
  15m:  2019-01-01 → 2026-06-30   262,536 rows
  60m:  2019-01-01 → 2026-06-30    65,679 rows
  240m: 2019-01-01 → 2026-06-30    16,425 rows
  1d:   2019-01-01 → 2026-06-30     2,738 rows
~~~

The 2019-2026 archive now includes 1m/5m/15m/60m/4h/1d for BTC/USD and ETH/USD. The 1m series is Kraken-sparse rather than a synthetic every-minute grid and is used for short-horizon confirmation, protective-exit replay and path diagnostics. A consistency query confirmed that every stored 5m candle has at least one corresponding 1m candle within its five-minute interval.

A separate `public.historical_market_structure` cache stores deterministic absolute support/resistance zones. The default precompute scope is 15m/60m/4h/1d with 120 closed candles of point-in-time context. The cache is resume-safe and versioned by algorithm/history length. It deliberately does not persist `distance_pct`; support/resistance side and distance are recalculated against the actual decision price.

Kraken OHLCVT archives do not contain historical order books or VWAP. Historical research therefore:

- uses order-book imbalance = 0 when historical order-book state is unavailable;
- uses the marked OHLC-derived VWAP proxy;
- does not reconstruct old News/Macro/Chief outputs;
- uses the imported 1m history for short-horizon confirmation and protective-exit/path replay; no synthetic candles are inserted for Kraken intervals with no recorded 1m candle;
- never pretends unavailable historical AI context existed.

## Current status

### Completed foundation

The current repository contains the full separation between deterministic trading authority and research/learning infrastructure:

- authenticated Next.js/Vercel observability and protected FastAPI APIs;
- selectable Supabase REST / PostgreSQL application-data backend with Supabase Auth kept separate;
- BTC/USD and ETH/USD market ingestion, deterministic Quant, support/resistance and Market Regime v2;
- Python-chief decision authority, deterministic Risk Guard, PAPER broker, lifecycle and cost accounting;
- Post-Trade Learning + Forward Outcome labeling and AI shadow evaluation;
- historical BTC/ETH 1m/5m/15m/60m/4h/1d research data, prepared Quant caching and persistent market-structure cache;
- purged/embargoed walk-forward evaluation, Research Results persistence, Historical Validation Adapter, Evidence Policy v1, immutable Challenger/PAPER Shadow persistence and Promotion Gate v2;
- Loss/Path Failure Analyzer, Entry Failure Analyzer v1.1, Fixed-Entry Counterfactual Replay, Entry Counterfactual Research, Entry Baseline Exclusion Audit and Learning Decision Layer v1;
- AI Contamination Probe v1 for historical behavioral-replay diagnostics;
- Agent Replay Trading Chart with actual ENTRY/SL/TP, decision markers and point-in-time structure;
- read-only blocked scale-in research, staged-only versus staged-plus-scale-in attribution and whole-population staged-entry sizing research;
- Profit Protection Research v1 plus the frozen Profit Protection Historical Adapter v1;
- multimodal Research Learning for video/YouTube, image + notes and text-only sources, all converging on the same deterministic validation chain.

Backend behavior is covered by focused regression tests plus the repository GitHub Actions suite. Fixed historical test-count snapshots are not used as architecture status because they become stale as the system grows.

### Controlled learning boundary

The original entry/exit learning loop has reached its explicit STOP/review boundary:

~~~text
PAPER outcome
    |
    +--> Loss/Path Failure Analyzer
    |       |
    |       +--> Fixed-Entry Counterfactual Replay
    |
    +--> Entry Failure Analyzer v1.1
            |
            +--> Entry Counterfactual Research
            |
            +--> Entry Baseline Exclusion Audit
                    |
                    v
            Learning Decision Layer v1
                    |
                    v
                STOP / REVIEW
~~~

The current entry evidence remains insufficient for production rule selection because the comparable Entry Counterfactual cohort contains no winners. The baseline audit explains the excluded episodes as historical `missing_entry_genome` persistence gaps rather than hidden winners.

Post-review work is intentionally separated from that loop:

~~~text
Sizing research
  blocked scale-in
  -> staged-only vs staged+scale-in
  -> whole-population 8% / 10% initial sizing

Exit research
  Profit Protection Research v1
  -> frozen +1.0% activation / 0.5% trail
  -> BTC/USD + ETH/USD historical baseline comparison

Separate parked branch
  replay-derived take-profit historical adapter
~~~

These remain research branches rather than automatic production mutations. PAPER seed genomes now use explicit staged `entry_cash_pct` sizing through the deterministic Risk Guard, while legacy genomes without the field keep prior sizing. The research trailing-stop rule remains inactive and LIVE exchange execution is still not implemented.

### Research Learning source model

Research Learning now accepts video uploads, public YouTube URLs, images with optional strategy notes and text-only sources. Video uses Whisper + selected frames + Gemini vision; image sources skip Whisper/FFmpeg and use Gemini vision directly; text-only sources skip media/vision work. All paths converge on DeepSeek rule extraction and the existing deterministic adapter/preflight/walk-forward chain.

Kimi research-rule review is enabled by the current repository/VPS defaults when credentials are available, but remains advisory. It cannot override deterministic feature completeness, contradiction checks, broker capability or promotion boundaries.

The authority boundary remains:

~~~text
RESEARCH != PAPER != LIVE
~~~

### Current learning/research sequence

1. Keep completed BTC/ETH experiments immutable and keep Evidence Policy at `NOT_ENOUGH_EVIDENCE` until genuinely independent evidence exists.
2. Preserve Loss/Path, Fixed-Entry Replay, Entry Failure Analyzer v1.1, Entry Counterfactual Research and Entry Baseline Exclusion Audit as frozen diagnostic evidence.
3. Treat Learning Decision Layer v1 as the end of that controlled diagnostic loop, not as permission to change PAPER.
4. Keep blocked scale-in and staged-entry research read-only. Whole-population staged-entry replay tests 8%/10% remaining-cash initial sizing while freezing actual exits and excluding multi-BUY episodes from the primary comparison.
5. Keep the current bounded `entry_cash_pct` PAPER sizing semantics for new seed genomes unchanged; legacy genomes without the field retain legacy sizing. Further staged-entry/scale-in changes stay research-only until separately validated.
6. Profit Protection Research v1 plus the frozen `+1.0% activation / 0.5% trail` BTC/USD + ETH/USD historical comparison are complete. The result is `RULE_TESTED_NOT_BENEFICIAL`; no PAPER exit change follows and the same hypothesis is closed rather than retuned.
7. PAPER `feature_history` runtime support for exact activated `research_rule_spec_v1` Champions is implemented with finalized provenance, deterministic audit, provider verification and a focused stateful Champion PAPER E2E. Continue collecting independent forward PAPER evidence without changing Risk Guard or LIVE authority.
8. Keep the replay-derived take-profit historical branch parked unless explicitly selected for the next research cycle.
9. Keep LLM outputs in observation/advisory roles and delay ML/meta-labeling until materially more forward labeled evidence exists.
10. LIVE remains blocked until PAPER strategy/risk behavior, exchange reconciliation, emergency controls and small-capital rollout procedures are production-ready.

#### Deferred research backlog

- Add a separate point-in-time signal replay for `LATE_ENTRY`, using only closed candles plus frozen historical strategy/genome inputs and failing closed when signal history cannot be reproduced.
- Only in a later research cycle, rerank the remaining entry-failure families and design one new frozen single-rule counterfactual. Do not automatically reopen the rejected global `resistance_room_gate` hypothesis.
- Keep Replay Take-Profit Historical Adapter v1 parked unless explicitly selected as the next frozen hypothesis.
- Keep additional staged-entry/scale-in behavior changes research-only and separately versioned from the current bounded `entry_cash_pct` PAPER sizing policy.
- Keep regime-controlled Champion activation for a later separately versioned policy.
- Delay local ML/meta-labeling until materially more forward labeled data exists.

No deferred item grants PAPER, Challenger, Champion, promotion or LIVE authority.

## Roadmap

### Phase 1: validate the deterministic strategy layer

Current work: targeted validation of frozen post-review hypotheses without changing PAPER authority.

Completed in this phase:

1. 30-day BTC/USD momentum-day validation runs execute on an exact 2,880-step 15-minute cadence.
2. Quant snapshot preparation is cached and reused so long historical runs no longer recompute every timeframe on every 1-minute candle.
3. Per-trade audit data exposes entry/exit timestamps, strategy/Quant/timeframe scores, exit reason, holding time, fees, slippage and PnL.
4. AI-cost assumptions can be isolated from trading performance. Historical research scripts make zero provider calls.
5. Execution-cost scenarios show that trading friction materially worsens the current momentum strategy, but frictionless performance is still negative.
6. Signal-exit delay analysis shows that a 15-minute delay is mildly helpful in the June sample, while 60/120-minute delays are not.
7. Entry-quality diagnostics show weak post-entry price behavior, making entry timing the current research focus.
8. Research-only entry gates have been implemented without changing the production genome.
9. A strong-support-near filter survived the February/March Q1 check as a loss-reduction filter, although the surviving sample remained too small and still negative overall.
10. Q2 confirmation discovery found that only positive 15m MACD histogram changed the strong-support results; it improved loss/drawdown modestly but did not create a profitable edge.
11. Live/PAPER now maintains separate 4h/1d market-structure snapshots for major support/resistance context without adding those timeframes to the current trading-score weights.

Latest June BTC/USD momentum-day FAITHFUL result:

~~~text
baseline PAPER costs       -9.1824%   27 trades   2 wins / 25 losses
frictionless               -3.5000%   27 trades   7 wins / 20 losses
80 bps fee stress          -13.9631%  27 trades   1 win  / 26 losses
60m run-up <= 1% gate      -4.8408%   18 trades   2 wins / 16 losses
~~~

The rising-score, fresh-signal-30m and 15m-confirmation gates rejected zero entries in that sample. The 60m run-up guard rejected 18 candidate entry evaluations and removed nine completed losing trades without removing either winner, so it is the only current entry hypothesis worth broader validation.

Latest six-window sweep result:

~~~text
120m / 0.25%   mean -1.3783%   positive 1/6   mean DD 1.7121%   42 trades
90m  / 0.25%   mean -1.6087%   positive 1/6   mean DD 1.9116%   47 trades
60m  / 0.25%   mean -2.8318%   positive 0/6   mean DD 2.9795%   63 trades
30m  / 0.25%   mean -3.4755%   positive 0/6   mean DD 3.8468%   91 trades
~~~

The 120m / 0.25% gate is the strongest current damage-control hypothesis, but it is not profitable across the validation matrix and must not be promoted to PAPER as-is.

Q2 gated-entry profile:

~~~text
42 trades total
5 winners
37 losers

Strongest exploratory separators included:
- lower 5m and 15m range position for winners;
- more remaining distance to resistance on 5m/15m;
- stronger immediate 1m RSI/Quant state;
- less overheated 60m RSI/MACD/momentum.
~~~

These findings are discovery-only because they were measured on the same Q2 windows used to inspect the gate.

Immediate next work:

The frozen Profit Protection Historical Adapter comparison is complete. The `+1.0% activation / 0.5% trail` hypothesis is `RULE_TESTED_NOT_BENEFICIAL`, remains research-only and is closed for this research cycle. No PAPER exit-policy change follows.

1. Complete verification for the no-lookahead-safe PAPER `feature_history` runtime. Shared building, finalized candle provenance, the PAPER provider, exact ACTIVE Champion binding and append-only decision audit are implemented, while history/stateful activation still fails closed with `paper_feature_history_unavailable`.
2. Prove the runtime with the focused provider verification matrix and source-derived stateful Champion PAPER E2E before permitting such a strategy to become ACTIVE.
3. Accumulate independent forward PAPER/PAPER-Shadow evidence. Keep the 192-observation / 24-actionable-per-side Shadow floors provisional until a separately versioned recalibration is supported by data.
4. Preserve Evidence Policy at `NOT_ENOUGH_EVIDENCE` until genuinely independent, non-overlapping same-symbol replication plus cross-symbol confirmation exists.
5. Complete the remaining pre-LIVE production hardening: authentication/rate limiting, database/RLS review, exchange reconciliation/startup recovery, emergency stop, duplicate-order/idempotency controls, persistent exchange-order/fill reconciliation and operational alerts.
6. Keep Replay Take-Profit, LATE_ENTRY replay, richer hypothesis ranking, further staged-entry/scale-in policy changes, regime-controlled activation and local ML/meta-labeling deferred unless explicitly selected.
7. Do not begin Kraken LIVE execution until PAPER strategy/risk behavior, reconciliation and emergency controls are stable.

The previously planned self-learning/activation chain through Champion PAPER Activation and final Risk Guard/PAPER E2E is implemented and verified; it is no longer backlog work.

Operationally, `--workers 3` is the verified heavy-run setting on the current 4-vCPU / 8-GB host. Three spawned child processes carry the CPU load; the orchestration parent remains low-CPU and owns persistence/checkpointing.

The February/March 2026 ROOM_0.05pct validator is retained only for reproducibility:

~~~bash
nice -n 10 python scripts/validate_room_005_q1_oos.py
~~~

That run is complete. It must not be retuned or treated as validation of the intended entry-price-relative distance rule, because it exposed that the old market-structure distance fields were tied to timeframe snapshot closes. New structure research must consume absolute cached zones and rebase them against the actual decision price.

Research guardrails:

- PAPER remains unchanged until an independently validated deterministic rule exists.
- Exit/ATR tuning remains frozen while entry-family research is unresolved.
- Gemini Google Search/news discovery remains disabled during deterministic strategy research.
- Historical backtests remain provider-free.
- The current 18 completed Q2 trades are sufficient for diagnosis/hypothesis generation, not for ML training or proof of edge.

FAITHFUL-mode interpretation warning:

~~~text
momentum-day can cross its current entry threshold from Quant alone.
balanced-day, news-reactive-day, conservative-day and macro-swing cannot.
~~~

This follows from the current component weights and thresholds. In FAITHFUL mode News/Macro and the legacy chief/reserve slot stay neutral rather than renormalizing Quant. Therefore a zero-trade FAITHFUL run for those four lineages is expected by construction and is not a meaningful verdict on their full PAPER strategy.

After the entry hypothesis has been validated, run the broader comparison matrix with this caveat explicitly reflected in reporting.

No genome thresholds should be changed solely because one short backtest looks bad.

### Research strategy family: trend-pullback

`trend-pullback-v1` is implemented as a separate registered strategy, not a renamed or mutated `momentum-day` genome. It is marked `research_only=true`, so the PAPER colony returns HOLD if a research-only genome is ever supplied accidentally.

Deterministic hierarchy:

~~~text
4h / 1d
  both must grant higher-timeframe trend permission
        ↓
15m / 60m
  at least one strong support close to decision price
        ↓
5m / 15m
  both must have sufficient room to nearest resistance
        ↓
1m / 5m
  bounce confirmation on both short timeframes
        ↓
candidate BUY
~~~

The v1 registry configuration starts with intentionally round, untuned research parameters:

~~~text
higher-timeframe minimum score       +0.05
higher-timeframe exit invalidation   both <= -0.10
strong support minimum strength      70 / 100
maximum support distance             1.00%
minimum 5m + 15m resistance room     1.00%
bounce confirmation                  >=2 on 1m, >=1 on 5m, >=3 total
~~~

The bounce checks are positive momentum and MACD histogram on 1m/5m plus a 1m close above VWAP. These values are hypotheses to validate, not claims of edge.

The evaluator combines the absolute level sets, reclassifies each zone as support or resistance against the actual decision price, and recalculates distance there. It does not trust the old timeframe-relative side or `distance_pct`.

Historical research now has a direct `historical_market_structure` cache adapter. It overlays persisted zones only when the cache row matches the prepared snapshot's exact source candle open time, expected algorithm version and history length. The adapter checks that the source candle was fully closed before the decision timestamp. In `prefer` mode a miss leaves the existing candle-computed point-in-time structure untouched; in `require` mode a miss aborts the run. This prevents a nearby older cache row from silently becoming future/stale evidence.

The registry separates **scoring timeframes** from **required context timeframes**. Trend-pullback keeps 1m/5m/15m/60m as weighted diagnostic timeframes while 4h/1d are required strategy context. Historical backtests therefore prepare all six timeframes without silently adding 4h/1d to the legacy weighted Quant score.

Because the first execution scope is long spot only, v1 emits BUY only after every entry gate passes, HOLD otherwise, and a SELL/close signal only when both 4h and 1d are materially bearish. Fixed deterministic Risk Guard, stop loss, take profit and maximum holding time remain downstream. No AI output is required for this research strategy.

### Phase 2: backtest quality and research tooling

- persist run-up sweep experiment results in Supabase after the cross-window output format is validated;
- prepared Quant data is reusable across monthly windows and persisted to a fingerprinted local disk cache; the entry-failure and structure-risk diagnostics both reuse it; walk-forward windows may run concurrently in separate processes via `--workers N`, while the parent alone owns checkpoint/research persistence; `--workers 3` is verified on the current 4-vCPU / 8-GB host and the low-CPU parent PID is expected because spawned children perform the CPU-bound work; extend the same cache pattern only where future research scripts still recompute Quant unnecessarily;
- use the imported 2019-2026 BTC/USD + ETH/USD history to evaluate materially different bull, bear, range and volatility regimes;
- walk-forward evaluation now has chronological rolling partitions, explicit purge/embargo gaps, fee/slippage-aware buy-and-hold and a lookahead-free SMA-trend baseline;
- keep v1 strategy parameters frozen on test partitions; use training partitions for parameter/candidate selection only when that selector is implemented;
- keep correlated symbols/regimes from being counted as independent evidence;
- add richer aggregate trade-audit comparison views and experiment persistence;
- forward-return labels for persisted PAPER decisions and LLM shadow outputs are implemented in the local learning engine; accumulate enough DeepSeek/Claude-Macro/Claude-Critic samples before giving LLMs more trading authority, using historical Kimi Macro as a before/after comparator;
- add actual AI-cost reporting from ai_usage beside trading-equity results;
- add funding/open-interest/basis/liquidation history only after the deterministic trend-pullback baseline is measurable;
- later add triple-barrier/meta-label datasets for LightGBM/XGBoost only when sample size is adequate;
- separate trading-equity performance from operating-cost-adjusted economic performance in reports;
- keep PAPER, FAITHFUL and RESEARCH metrics clearly separated.

### Walk-forward evaluation contract

The deterministic walk-forward layer is intentionally separated from strategy logic.

~~~text
rolling training partition
        |
      purge
        |
        v
frozen out-of-sample test
        |
   strategy result
   buy-and-hold
   SMA trend baseline
        |
      embargo
        |
        v
next chronological partition
~~~

The current v1 does not fit or mutate strategy parameters on the training partition. That partition is reserved for future candidate selection. This means current results are fixed-strategy rolling out-of-sample measurements, not an optimized walk-forward training claim.

Benchmark rules are fixed before results are inspected:

- buy-and-hold enters at the first test bar open and liquidates at the last closed test bar;
- round-trip fee and slippage assumptions are applied;
- the SMA baseline is long/flat;
- its decision for a bar is based only on closes from earlier bars;
- any transition executes at the current bar open;
- regime labels are retrospective reporting metadata and never become strategy inputs;
- high-volatility labels require at least four test windows and use the top quartile of observed test-window volatility.

The framework reports per-window results, compound/mean returns, positive-window counts, worst drawdown, trade totals, strategy-minus-benchmark paired deltas and regime-grouped summaries. Correlated windows and symbols must still not be treated as statistically independent evidence.

### Phase 3: PAPER validation

Run the autonomous colony continuously on live data only after the deterministic strategy experiments are understood.

Before unattended PAPER operation, enforce global and provider-specific AI spend budgets. Global hourly/daily hard caps remain the final aggregate stop. Provider hourly/daily soft limits warn only; provider hard limits isolate new calls to that provider and PAPER Intelligence falls back locally without changing deterministic exits. Backtests remain provider-free.

Measure:

- net equity;
- realized and unrealized PnL;
- trade count;
- win/loss distribution;
- drawdown;
- exchange fees;
- simulated slippage;
- AI cost per agent;
- cost per trade;
- cost per profitable trade;
- lifecycle/reproduction behavior.

PAPER behavior must be compared with deterministic backtest expectations, but differences caused by live News/Macro and, in legacy mode, OpenAI-chief inputs must remain visible rather than being hidden.

### Phase 4: production hardening

Before real-money trading:

- PAPER dashboard data-freshness monitoring plus read-only systemd health for Quant/Intelligence/Learning/Colony is implemented;
- core worker crash recovery is layered: each unit uses `Restart=always`, and the optional root-run watchdog timer retries workers left failed/inactive/degraded without granting restart privileges to the API;
- stale Intelligence-run recovery;
- failed agent-cycle retry;
- provider retry/resume policy;
- stronger login/rate-limit protection;
- database/RLS review;
- exchange reconciliation;
- emergency stop;
- role-scoped AI provider kill switches are implemented; provider-specific hourly/daily soft+hard spend guards are also implemented. Soft limits are observability-only and must not alter role priority or trading behavior; hard limits isolate/block only the affected provider call with fail-soft PAPER behavior. Any future adaptive prioritization must be a separate versioned policy;
- PAPER colony-wide maximum daily loss and total-exposure guards are implemented; the future LIVE adapter must enforce equivalent real-exchange limits;
- duplicate-order protection;
- idempotent execution;
- persistent exchange-order IDs and fill reconciliation;
- operational alerts.

### Phase 5: Kraken LIVE adapter

Kraken Spot is the first planned live execution provider because TradingCenter already consumes Kraken market data.

LIVE implementation must add:

- private Kraken authentication;
- order submission;
- order status;
- private order/fill streaming where appropriate;
- balances;
- persistent exchange order IDs;
- idempotent submission and duplicate-order protection;
- reconciliation against exchange balances/orders/fills;
- startup recovery;
- emergency stop;
- maximum daily loss and total-exposure enforcement;
- strict permission checks;
- credentials without withdrawal permission.

The first live scope is:

~~~text
BTC/USD
ETH/USD
spot only
no leverage
no futures
~~~

LIVE remains disabled until PAPER validation and production hardening are complete.

### Phase 6: controlled live rollout

Real-money activation starts with deliberately small capital.

The rollout should increase exposure only after execution, reconciliation, risk controls and accounting have been proven under real fills.

The colony architecture should not assume that a profitable backtest implies safe live operation.

### Phase 7: future expansion

Only after the first exchange and strategy loop are stable:

- additional spot symbols;
- multi-exchange market data;
- optional second execution venue;
- exchange-specific fee/liquidity models;
- additional agent lineages;
- improved evolutionary selection;
- historical news/macro archives if reliable sources are available;
- richer portfolio-level risk allocation.

Multi-exchange complexity should not be added merely because another API exists.

## Security

- AI providers never receive exchange secrets.
- Frontend never receives exchange secrets.
- Exchange credentials live only in the VPS backend environment.
- Withdrawal permissions must be disabled.
- LIVE cannot be enabled from the dashboard.
- LIVE requires explicit backend configuration.
- Real orders must always pass the deterministic Risk Guard.
- Backtest/PAPER/LIVE data must remain distinguishable in storage and reporting.


## Isolated Research Runner v1

Heavy Research Learning validation is separated from the ingestion/orchestration worker when `RESEARCH_ISOLATED_RUNNER_ENABLED=true`.

- `tradingcenter-research.service` continues ingestion, transcription, frame/vision analysis, rule extraction, Feature Builder backlog processing, Challenger proposal and cleanup, but does not claim candidate-validation jobs while isolation is enabled.
- `tradingcenter-research-runner.service` currently owns the `candidate-validation` task through an explicit task registry. The registry is designed to add future heavy research task types without changing PAPER/LIVE execution paths.
- Candidate validation still uses the same `validate_strategy_candidate`, PostgreSQL data, validation fingerprints, checkpoint table, Evidence/Challenger rules and fail-closed behavior.
- Native-timeframe walk-forward windows use the shared `walk_forward_runner.execute_walk_forward` process pool. `RESEARCH_WALK_FORWARD_WORKERS` is hard-capped at 3, which is a global maximum because symbols are validated sequentially.
- Existing completed validation windows are passed into the shared runner as initial checkpoint results. Newly completed windows are persisted to `research_validation_checkpoints` before validation continues, so an interrupted isolated runner resumes instead of duplicating completed windows.
- Any strategy requiring a synthesized timeframe such as 30m-from-15m automatically uses one validation worker until the shared process runner has equivalent synthesis semantics.
- The systemd unit applies `CPUQuota=200%`, `MemoryMax=3G`, `Nice=10` and low `IOWeight`. Child process-pool workers inherit the same cgroup budget.
- The isolated runner has zero order authority. It cannot activate Champions, bypass Risk Guard, mutate PAPER, or enable LIVE.

- Validation checkpoint identity is based on execution semantics, not Feature Builder/registry metadata versions. A builder-only version bump must preserve checkpoints; changes to rules, feature adapters, history specs, Feature Engine version, market inputs or validation/execution settings must invalidate them.
- On service startup the isolated runner releases orphaned leases owned by its stable host worker id before claiming new validation work. This mirrors the main research worker restart-recovery behavior and prevents a crashed runner from parking a backtest behind the long lease timeout.