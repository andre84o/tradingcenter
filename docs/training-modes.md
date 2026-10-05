# Training and execution modes

TradingCenter has three execution modes plus two historical backtest semantics. The distinction matters because the project deliberately refuses to pretend that unavailable historical AI context existed.

## BACKTEST

BACKTEST replays historical market data through deterministic Quant, Risk Guard and paper execution logic.

Historical research scripts:

- read stored candle history;
- calculate Quant snapshots locally;
- reuse prepared snapshots across experiments;
- simulate fees, slippage and optional AI accounting cost;
- **do not call Gemini, DeepSeek, Claude Macro, Claude Critic, Kimi Research Review or OpenAI**.

The CLI historical runner defaults simulated AI cost to zero. The protected API still accepts `assumed_ai_cost_per_15m_usd`; that field changes accounting behavior only and does not trigger provider calls.

Backtest results are not proof of future profitability.

### FAITHFUL

FAITHFUL keeps the live genome's component weights while unavailable historical components remain neutral:

~~~text
News  = 0
Macro = 0
Chief = 0
~~~

This answers:

> What would this genome do if only historically reconstructable Quant evidence were available while preserving its live component weighting?

It is not a replay of the full PAPER strategy.

With the current seed genomes, only `momentum-day` can theoretically reach its entry threshold from Quant alone. The other four seed lineages can therefore produce zero-entry FAITHFUL runs by construction.

### RESEARCH

RESEARCH normalizes the multi-timeframe Quant signal and is intended for deterministic strategy experiments:

- timeframe weighting;
- entry/exit research;
- execution-cost sensitivity;
- trade-frequency analysis;
- entry-gate experiments;
- parameter sweeps;
- walk-forward validation.

RESEARCH results must not be described as full AI-agent performance.

### RESEARCH result persistence

PostgreSQL-backed Research Results persist experiment metadata and individual walk-forward windows so dashboard analysis no longer depends on old `/tmp/*.json` files. Walk-forward checkpoint/resume keeps the same experiment identifier when available and upserts windows by `(experiment_id, window_index)`. The walk-forward CLI supports process-based `--workers N` parallelism; completed windows are returned to one parent process, sorted by window index, checkpointed atomically and persisted into the same Research Experiment. On the current 4-vCPU / 8-GB VPS, `--workers 3` is the verified operational default for heavy runs: the three child processes each consume roughly one CPU core while the parent remains lightweight, leaving one vCPU available for PostgreSQL/API/other services. The current ETH validation observed roughly 450-470 MB RSS per worker. A low CPU percentage on the parent PID is therefore expected and is not evidence that the run is idle. Logs are intentionally interleaved; `window=N` identifies which OOS window produced each progress line.

This persistence is observation-only. It does not change strategy parameters, Market Regime definitions, Risk Guard, Python Chief, PAPER execution, agent scoring, challenger promotion or LIVE authority. The runner remains provider-free with zero AI API calls.

Completed Research Results can be passed directly into Learning Analyzer through the Historical Validation Adapter. The adapter reads `research_experiment_windows.result.strategy.trade_audit`, normalizes each trade into the same observation schema used by Learning Analyzer, and writes an immutable `historical_validation` analysis linked back to its source experiment.

The adapter has deliberately strict boundaries:

- only `completed` research experiments are accepted;
- `historical_validation` runs must carry a `research_experiment_id`;
- one analysis is allowed per research experiment + analyzer version + policy version + feature-registry version;
- rerunning the same identity returns the existing run instead of overwriting it;
- retrospective window regimes stay diagnostic metadata and are never substituted for decision-time entry regimes;
- no strategy mutation, challenger creation, promotion, PAPER activation or AI provider call occurs.

Run a completed experiment through the adapter with the project virtualenv interpreter on the VPS:

~~~bash
/opt/tradingcenter/app/backend/.venv/bin/python \
  scripts/run_learning_analyzer.py \
  --source historical_validation \
  --research-experiment-id <experiment-uuid> \
  --output /tmp/historical-validation-analysis.json
~~~

The research/promotion order remains:

~~~text
purged walk-forward
→ regime analysis
→ regime-aware safety gate
→ consistency/evidence gates
→ PAPER shadow
→ Champion
→ later regime-controlled activation
~~~

### Evidence Policy v1

Evidence Policy is a separate layer after descriptive Learning Analysis. It does not rewrite `descriptive-v1`, and it does not treat one large effect size as sufficient evidence.

The current v1 policy requires:

- Historical Validation provenance tied to a Research Experiment;
- a distinct same-symbol Learning Analysis replication whose Research Experiment evaluation period does not overlap the primary period;
- a compatible cross-symbol Learning Analysis confirmation;
- the same comparable feature direction to appear in both contexts.

The policy records, but does not numerically score, sample size, independent windows, effect size, direction consistency, feature coverage, regime coverage and multiple-comparison metadata. Those numeric thresholds are intentionally `null` in v1 so the first 32-trade BTC result cannot silently become the calibration target.

Statuses:

~~~text
NOT_ENOUGH_EVIDENCE
EVIDENCE_SUPPORTED
DATA_QUALITY_BLOCKED
~~~

Run an immutable evaluation with:

~~~bash
python scripts/run_evidence_policy.py \
  --learning-analysis-run-id <learning-analysis-run-uuid> \
  --output /tmp/evidence-policy.json
~~~

The evidence-set fingerprint includes the primary run plus every compatible peer run. An unchanged set returns the existing evaluation; later replication data creates a new append-only evaluation. A new experiment ID over the same or overlapping same-symbol historical period is retained as provenance but rejected as an independent same-symbol replication in v1.

`EVIDENCE_SUPPORTED` remains an immutable evidence fact with no mutation, PAPER, Risk Guard, Champion, promotion or LIVE authority of its own. The automatic Strategy Proposal bridge now consumes that fact as a fail-closed prerequisite: a validated Research candidate is not materialized as a Challenger until a matching `EVIDENCE_SUPPORTED` evaluation exists.

### Challenger Registry / PAPER Shadow / Promotion Gate v2

The non-executing promotion lifecycle is implemented:

- strategy versions and Challenger definitions are immutable;
- Challenger lifecycle is append-only through `challenger_events`;
- `rejected` events require a structured reason code and may store detailed JSON evidence;
- historical Research Experiments are linked by ID rather than copied into mutable status blobs;
- PAPER Shadow run definitions are immutable and database-constrained to `execution_authority=false`;
- shadow observations and evaluator results are append-only facts;
- Champion transitions are append-only and retain the previous Champion for rollback provenance;
- Promotion Gate v2 freezes an immutable multi-evidence snapshot and records `PROMOTED`, `REJECTED`, `DEFERRED` or `INVALIDATED` lifecycle decisions;
- a Challenger may receive multiple immutable Shadow runs/evaluations when new evidence arrives or a stale Champion comparison must be restarted;
- protected API/dashboard access is read-only.

Evidence Policy evaluation does **not** itself start PAPER Shadow, mutate genomes, place orders, promote a Challenger or perform rollback. Strategy Proposal may only consume an immutable supported evaluation; Promotion Gate v2 consumes that frozen Evidence Policy snapshot together with historical and forward Shadow evidence. A PROMOTED decision changes only Champion registry provenance and still grants no PAPER/LIVE execution authority.

### Champion PAPER Activation v1

A PROMOTED Champion can be registered into the PAPER simulation activation subsystem, but registration creates only `PENDING` authority. The activation inherits the exact Promotion Gate evidence fingerprint, and its current state is derived from append-only events under `activation-state-machine-v1`.

The canonical Champion simulation agent is provisioned only during a valid `PENDING -> ACTIVE` transition. That transition fails closed unless the activation still references the current Champion, `PAPER_CHAMPION_EXECUTION_ENABLED=true`, the no-lookahead check is explicitly approved, the operator explicitly approves the transition, and the frozen strategy has a supported runtime evaluator.

The exact activated strategy version may evaluate a research-only strategy inside PAPER simulation; ordinary research-only genomes remain blocked. The Activation Authority Gate runs before the unchanged Risk Guard. `DRAINING` and `SUSPENDED` prohibit new simulated entries while preserving exit/protective behavior. Canonical Champion agents never participate in genome reproduction or mutation.

v1 supports only `PROMOTION_GATE_PROMOTED` and `ROLLBACK` activation reasons. Operator approval confirms an existing promotion and cannot create one. Regime-controlled activation remains a separate future policy.

~~~text
build + test activation infrastructure
→ keep PENDING / simulation execution disabled
→ complete no-lookahead verification
→ explicit operator approval
→ controlled ACTIVE PAPER rollout
~~~

### Current historical limitations

The research store now contains BTC/USD and ETH/USD from 2019-01-01 through 2026-06-30 on 1m/5m/15m/60m/4h/1d. The 1m archive preserves Kraken's sparse OHLCVT semantics rather than filling no-trade wall-clock minutes synthetically. A consistency check confirmed that every stored 5m candle has at least one corresponding 1m candle inside its five-minute interval.

`public.historical_market_structure` persists absolute support/resistance zones for reusable point-in-time research. Distances are intentionally not stored because a distance calculated from a timeframe candle close can become stale relative to the actual decision price. The historical/cache adapter now matches the exact snapshot source candle, validates structure version/history length, checks close-time availability and rebases levels against the actual decision price. `prefer` mode falls back to candle-computed point-in-time structure; `require` mode fails on any eligible cache miss; `off` disables the overlay.

Historical Kraken OHLCVT still does not provide the live order-book snapshots or historical AI outputs used by PAPER. Historical research therefore:

- uses order-book imbalance = 0 when historical order-book state is unavailable;
- uses the marked OHLC-derived VWAP proxy;
- does not reconstruct old News/Macro/Chief outputs;
- uses the imported 1m history for short-horizon confirmation and protective-exit/path replay; no synthetic candles are inserted for Kraken intervals with no recorded 1m candle.

## PAPER

PAPER is the default operational mode.

Agents receive live market data, live Quant state and the latest shared AI Intelligence run. Orders are simulated using the current paper fee/slippage configuration.

Current PAPER implementation includes:

- five seed lineages;
- shared Intelligence rather than per-agent duplicate AI research;
- provider retry handling and JSON validation;
- Gemini news caching;
- AI token/cost recording;
- equal allocation of shared Intelligence cost across active agents per run;
- deterministic Risk Guard;
- long-spot paper positions;
- stop-loss, take-profit and maximum-holding exits;
- agent death/reproduction lifecycle;
- persisted decisions, risk evaluations, fills, accounts and positions.

AI API usage in PAPER is a real external cost even though the orders are simulated.

### PAPER cost control

Shared Intelligence and caching reduce duplicate cost. The repository now also contains a deterministic global AI spend guard backed by `public.ai_usage`:

- configurable hourly and daily USD limits;
- a pre-call budget check for provider requests;
- automatic refusal of new provider calls after a configured cap is reached;
- fail-closed behavior when an enabled budget cannot be verified;
- explicit Intelligence logging when the budget pauses AI work.

Provider-specific spend guards add a second layer above the same `public.ai_usage` ledger:

- DeepSeek, Anthropic/Claude, OpenAI, Gemini and Kimi have independent hourly/daily soft and hard limits;
- Anthropic spend combines Claude Macro + Claude Critic because they share the same provider;
- soft-limit crossings are warnings/observability only and do not alter provider priority, role selection, BUY/SELL/HOLD, Risk Guard or execution;
- hard-limit crossings reject only new calls to the affected provider;
- PAPER Intelligence persists an auditable local `python/budget-guard-v1` fallback for blocked Quant/Macro/Critic calls, while optional synthesis is skipped and legacy AI-chief mode falls back to HOLD;
- the existing global hard budget remains separate and can still pause new AI-driven exposure;
- future adaptive role/provider prioritization must be implemented as a separate versioned policy instead of changing soft-limit semantics.

PAPER now also has role-scoped provider kill switches:

~~~env
DEEPSEEK_QUANT_ENABLED=true
CLAUDE_MACRO_ENABLED=true
CLAUDE_CRITIC_ENABLED=true
OPENAI_SYNTHESIS_ENABLED=true
~~~

A disabled paid role is replaced by an auditable local `python/kill-switch-v1` output with zero provider cost. DeepSeek Quant falls back to the deterministic Quant snapshots already used by Python strategy scoring. Disabled Macro is neutral. Disabled Critic is low-risk/non-vetoing. OpenAI synthesis is simply omitted because it has no decision authority. Existing deterministic protective exits remain independent of all new AI provider calls.

## LIVE

LIVE is not implemented.

The backend reports:

~~~text
live_execution_implemented = false
~~~

Configuration already prevents accidental LIVE startup unless explicit backend flags are set, but there is no real exchange-order adapter yet.

LIVE must not be enabled until the project has:

- private Kraken authentication;
- real order submission/status/fill handling;
- persistent exchange IDs;
- idempotent order submission;
- balance/order/fill reconciliation;
- startup recovery;
- emergency stop;
- maximum daily loss;
- maximum colony exposure;
- operational alerts;
- credentials with withdrawals disabled;
- controlled small-capital rollout.

The first planned LIVE scope remains:

~~~text
BTC/USD
ETH/USD
spot only
no leverage
no futures
~~~

## Position duration

The system is designed for day and short swing trading.

Default limits:

- day: 1,080 minutes / 18 hours;
- swing: 4,320 minutes / 72 hours.

A time exit is deterministic and independent of the AI's opinion. Once the maximum holding time is reached, the position becomes eligible for forced closure by the risk/execution layer.

## Current broker limitations

The paper broker models long spot positions only:

- BUY opens or increases a long position;
- SELL reduces an existing long position;
- CLOSE closes the full long position;
- HOLD performs no trade.

Short selling, leverage, futures and derivatives must be implemented as explicit exchange capabilities later rather than being faked into the current spot model.

## Promotion rule

A research rule should move toward PAPER only after it survives multiple independent historical windows and both initial symbols without relying on one tuned month.

Current evidence:

- the 120m / 0.25% run-up rule reduced losses but remained negative;
- momentum-day has not established a durable profitable edge;
- the February/March Q1 ROOM_0.05pct run reduced measured mean loss/drawdown from -0.0915% / 0.1461% to -0.0390% / 0.0917%, but only one losing trade survived;
- that Q1 run also exposed a market-structure reference-price flaw: stored timeframe-relative distances were not equivalent to distance from the actual decision/entry price;
- full 2019-2026 BTC/USD + ETH/USD 1m+ history is now available for broader regime and execution-path testing;
- historical structure caching now stores absolute levels so future distance rules can be rebased correctly.
- blocked scale-in and staged-entry **research** remain read-only diagnostics; bounded `entry_cash_pct` is now current PAPER sizing policy for new seed genomes, while Profit Protection remains research-only.
- the frozen Profit Protection historical hypothesis `+1.0% activation / 0.5% trail` completed BTC/USD + ETH/USD historical comparison as `RULE_TESTED_NOT_BENEFICIAL`; it remains research-only, does not change PAPER and is closed for this research cycle rather than retuned.

None of those findings is sufficient to promote a production entry or exit rule. ROOM_0.05pct is archived and must not be retuned on Q1; because its old distance semantics used timeframe snapshot closes, it is not considered validation of the intended entry-price-relative rule.

### Current learning/research sequence

The original controlled entry/exit learning loop has reached its explicit STOP/review boundary. The old ROOM_0.05pct discovery and BTC/ETH `trend-pullback-v1` work remain frozen historical checkpoints.

Current order:

1. Keep completed BTC/ETH experiments immutable and keep Evidence Policy at `NOT_ENOUGH_EVIDENCE` until genuinely independent evidence exists.
2. Preserve Loss/Path, Fixed-Entry Replay, Entry Failure Analyzer v1.1, Entry Counterfactual Research and Entry Baseline Exclusion Audit as frozen diagnostic evidence.
3. Treat Learning Decision Layer v1 as the end of that controlled diagnostic loop, not as permission to change PAPER.
4. Keep blocked scale-in and staged-entry research read-only. Whole-population staged-entry replay tests 8%/10% remaining-cash initial sizing while freezing actual exits and excluding multi-BUY episodes from the primary comparison.
5. Keep the current bounded `entry_cash_pct` PAPER sizing semantics for new seed genomes unchanged; legacy genomes without the field retain legacy sizing. Further staged-entry/scale-in changes stay research-only until separately validated.
6. Profit Protection Research v1 plus the frozen `+1.0% activation / 0.5% trail` BTC/USD + ETH/USD historical comparison are complete. The result is `RULE_TESTED_NOT_BENEFICIAL`; no PAPER exit change follows and the same hypothesis is closed rather than retuned.
7. Implement no-lookahead-safe PAPER `feature_history` runtime support for exact activated `research_rule_spec_v1` Champions before attempting stateful Champion PAPER execution.
8. Keep the replay-derived take-profit historical branch parked unless explicitly selected for the next research cycle.
9. Keep LLM outputs in observation/advisory roles and delay ML/meta-labeling until materially more forward labeled evidence exists.
10. LIVE remains blocked until PAPER strategy/risk behavior, exchange reconciliation, emergency controls and small-capital rollout procedures are production-ready.


Entry Failure Hypothesis Ranking stability diagnostics v1.1 are implemented as descriptive-only evidence metadata. They do not alter ranking order, add pass/fail thresholds or grant PAPER/LIVE authority.

#### Deferred research backlog (not current execution order)

The active next work is safe PAPER `feature_history` runtime support. The frozen Profit Protection historical comparison is complete and closed as `RULE_TESTED_NOT_BENEFICIAL`. The items below stay parked until explicitly selected:

- Add a separate point-in-time signal replay for `LATE_ENTRY`, using only closed candles plus frozen historical strategy/genome inputs and failing closed when signal history cannot be reproduced.
- Only in a later research cycle, rerank the remaining entry-failure families and design one new frozen single-rule counterfactual. Do not automatically reopen the rejected global `resistance_room_gate` hypothesis.
- Keep Replay Take-Profit Historical Adapter v1 parked unless explicitly selected as the next frozen hypothesis.
- Keep additional staged-entry/scale-in behavior changes research-only and separately versioned from the current bounded `entry_cash_pct` PAPER sizing policy.
- Keep regime-controlled Champion activation for a later separately versioned policy.
- Delay local ML/meta-labeling until materially more forward labeled data exists.

No deferred item grants PAPER, Challenger, Champion, promotion or LIVE authority.

