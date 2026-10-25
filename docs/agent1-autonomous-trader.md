# Agent #1 Autonomous Trader v1

**Owner decision 2026-10-25: the experiment ends.** She never traded after
activation (every BUY was below the 5 USD minimum notional) and G1 failed
validation. The three `AGENT1_AUTONOMOUS_*` flags are set to `false` (the
kill switch below) and she gets the validated research strategy #368
(`multi-factor-trend-a-4h-stop`) through the operator strategy assignment
(`backend/scripts/assign_agent_strategy.py … --include-agent1`,
`docs/architecture.md`, "Operator strategy assignment"). Her generations,
memory and validation runs stay in the database. To resume the experiment,
first `revert` her assignment, then turn the flags on again; the assignment
script refuses her while the main flag is on.

Status before that decision: **active in production since 2026-10-22 13:10 CEST**. Every flag
below is `false` by default; with the flags off the colony, learning worker,
research runner, Risk Guard and the Champion flow behave exactly as before.

Current (2026-10-25), verified by the read-only GitHub "Deploy VPS"
`inventory` run 40142603807 (#90, 2026-10-24 23:24Z, `INVENTORY_OK`; details
in `docs/multi-venue-inventory.md`):

- `AGENT1_AUTONOMOUS_TRADER_ENABLED=true` (agent number 1),
  `AGENT1_AUTONOMOUS_LEARNING_ENABLED=true` and
  `AGENT1_AUTONOMOUS_VALIDATION_ENABLED=true`. When learning and validation
  were switched on is not recorded (UNKNOWN); the 2026-10-22 13:10 CEST
  record below shows both unset, and the inventory run 39838169618
  (2026-10-22 19:13Z, `docs/multi-venue-inventory.md`) already listed both
  as `true`.
- agent `5ce75ba8-…`, `status = active`, active generation 0 (G0), last
  activation event `ACTIVATED` 2026-10-22, 2 genome versions;
  `validation_runs`: one `failed` (the single validation of G1 failed and was
  not re-run). G0 stays active; no generation has been activated since.
- the colony, learning and research-runner workers run release `f75a2cc7`
  (since 2026-10-25 ~13:04Z; before that `4ed60348` and `c5e6802f`).

Historical: production record 2026-10-22 (release `dd6b6f1`):

- migration `105_agent1_autonomous_trader.sql` applied through the GitHub
  "Deploy VPS" `migrate` mode (`MIGRATE_OK`); API switched to `dd6b6f1`
  (`DEPLOY_API_OK`, rollback `e7c6c6e`);
- colony (from `b4e7a8c`), learning (from `824d55a`) and research-runner
  (from `b0e8308`) moved to `dd6b6f1` with
  `docs/worker-release-operations.md`, each `active`, `NRestarts=0`;
- `/etc/tradingcenter/.env`: `AGENT1_AUTONOMOUS_TRADER_ENABLED=true`,
  `AGENT1_AUTONOMOUS_TRADER_AGENT_ID=5ce75ba8-0b9b-48de-9d39-0261f6d24311`,
  `AGENT1_AUTONOMOUS_TRADER_AGENT_NUMBER=1` (backup `.env.bak-agent1`);
  `AGENT1_AUTONOMOUS_LEARNING_ENABLED` and
  `AGENT1_AUTONOMOUS_VALIDATION_ENABLED` not set (off) at that time (both
  `true` per inventory #90, 2026-10-24, see above);
- the operator pause of 2026-10-20 (`docs/agent-lifecycle-policy-v1.md`) was
  lifted for this agent only (`status = 'active'`, guarded by id, flat,
  not halted, `lifecycle_state = 'ACTIVE'`); `news-reactive-day` stays paused;
- verified: colony `agents=3` without errors; G0 `CREATED` + `ACTIVATED` by
  `system:bootstrap` at 13:10:05; her decisions carry
  `autonomous_trader.status = active`, `generation = 0` and her own score
  (first cycles HOLD/SELL on a bearish market, SELL without a position
  rejected `no_open_position`).

With 100 USD equity and G0's 5 % entry cash share, an entry is about 5 USD,
at the 5 USD minimum notional, so Risk Guard may reject entries with
`risk_policy_below_min_notional` until a validated generation raises
`entry_cash_pct`.

Observed 2026-10-24 (read-only database check on the VPS): she has not
traded at all since activation. Her BUY attempts were rejected 150 times
with `risk_policy_below_min_notional` (last 2026-10-23 16:14 CEST), and
her latest decisions are HOLD below her own `entry_threshold` 0.48 (BTC
0.341, ETH 0.028). Raising her size is a separate decision on the fixed
policy or a validated generation, not something to change in Risk Guard
to make her trade.

Agent #1 (`conservative-day`, G0) is the first PAPER agent that decides,
learns and develops her own strategy. It is a bounded experiment with one
agent; agents #2–#5, LIVE and Research Replay of the seed lineages are
unchanged.

## Identity and flags

| Flag | Default | Read by | Effect |
| --- | --- | --- | --- |
| `AGENT1_AUTONOMOUS_TRADER_ENABLED` | `false` | colony, learning, research-runner, `scripts/run_paper_champion_activation.py` | Her own decision chain and fixed risk policy; requires the two identity values below and `EXECUTION_MODE=paper`. Also makes the global Champion upgrade refuse her as target. |
| `AGENT1_AUTONOMOUS_TRADER_AGENT_ID` | empty | same, plus `scripts/autonomous_trader_generation.py` | Her `agents.id` (UUID). Required when enabled. |
| `AGENT1_AUTONOMOUS_TRADER_AGENT_NUMBER` | `1` | same | Must equal her `agents.agent_number`; a mismatch disables autonomy for that agent (logged). |
| `AGENT1_AUTONOMOUS_LEARNING_ENABLED` | `false` | learning | Her learning step (memory, hypotheses, queued validation). Requires the main flag and `LEARNING_ENABLED=true`. |
| `AGENT1_AUTONOMOUS_VALIDATION_ENABLED` | `false` | research-runner | Validates her queued children. Requires the main flag and `RESEARCH_ISOLATED_RUNNER_ENABLED=true`. |

Identity is the persistent `agents.id` **and** `agent_number`
(`resolve_autonomous_trader_identity`), never the lineage: her children
(reproduction), any other `conservative-day` agent and every other agent
never match. Turning the main flag off is the kill switch: she then trades
her untouched `agents.genome` (the seed genome) through the old chain.

## What she no longer depends on

For her, and only her (`backend/app/services/autonomous_trader.py`,
`risk.py`, `colony.py`):

- **News Intelligence / news event risk**: not a score input, no News entry
  filter, and Risk Guard's `event_risk_guard` is skipped.
- **Macro Intelligence**: not a score input.
- **Chief Trader / AI chief decisions**: not an input.
- **AI Critic**: `critic_block_entry` no longer blocks and `critic_risk_level=high`
  no longer halves her size.
- **Required-component gate** (`required-component-gate-v2`): her strategy type
  has no Quant/News/Macro components, so the gate and the seed contract do
  not apply.
- **Shared AI budget pause** (`ai_budget_paused`): pauses shared AI calls, not
  her entries.
- **Intelligence outputs and completed Intelligence runs**: neither is needed.
  Her independent `agent_cycles` row uses a Quant-input fingerprint and a
  NULL Intelligence FK (migration 106), with Quant provenance on the decision.
  Other agents still require a completed Intelligence run.
- **Extra signal-confidence gate**: Risk Guard skips the separate
  `confidence_below_threshold` check for her only; her own score and
  `entry_threshold` still determine entries.

Still required: her own closed-candle Quant inputs (missing data HOLDs for
the affected symbol, not the whole colony), a fresh market reference for entries (`market_data_stale` /
`market_data_freshness_unknown`), Bid/Ask fills, cash, positions, equity,
lifecycle state, `execution_halted`, the colony limits when enabled, the
`paper_entry_pause` barrier, protective stops/targets/max hold and full audit.

## Her strategy: `autonomous_trader_v1`

Registered in `strategy_registry.py` (not research-only, so FAITHFUL replay
and walk-forward can validate it). Any agent other than the verified Agent #1
holding such a genome HOLDs (`autonomous_trader_authorized`).

Per timeframe she computes a weighted mean of the indicators she selected
from stored closed-candle Quant fields: `rsi`, `macd`, `momentum`, `vwap`,
`ema_200_trend`, `ema_50_trend`, `bollinger`. Order-book imbalance is not
offered because replay cannot reconstruct it. The score is the
timeframe-weighted mean over `timeframe_weights` (1/5/15/60m). BUY needs
`score ≥ entry_threshold` and her filters: the primary/confirmation-timeframe
filter and the optional higher-timeframe bias filter (60/240/1440m), both the
existing filter functions fed with **her** per-timeframe score, plus an
optional `min_volume_ratio`. SELL when `score ≤ −exit_threshold` and
`exit_on_signal=true`. A missing weighted timeframe or invalid genome HOLDs.

G0 is bootstrapped once by the colony from her current seed genome
(`bootstrap_genome_from_seed`): same thresholds, timeframes, primary/confirmation
filters, stop, target and cooldown, but not the inherited 4h bullish filter.
Already-persisted G0 rows ignore the old 4h gate unless that rule has
`enabled=true`; future validated genomes can opt in. Shared-AI keys dropped; rsi/macd/momentum/vwap at
equal weight; risk values clamped down to the policy.

### Parameters she may change (bounds in `NUMERIC_BOUNDS`)

| Parameter | Range |
| --- | --- |
| `entry_threshold`, `exit_threshold`, `min_confidence` (retained for G0 compatibility, no entry veto) | 0.10–0.90, 0.05–0.90, 0.05–0.90 |
| `indicator_weights.*` (selection = weight > 0) | 0–3 |
| `timeframe_weights.{1,5,15,60}` | 0–1 |
| `primary_timeframe`, `confirmation_timeframes`, `higher_timeframe_entry_filter`, `min_volume_ratio` | allowed timeframes; 0.5–3.0 |
| `risk_per_trade_pct` | 0.1 %–1 % |
| `entry_cash_pct`, `max_position_pct` | 1 %–15 % |
| `stop_loss_pct` | 0.5 %–4 % |
| `take_profit_rr`, `exit_on_signal` | 1.0–5.0; true/false |
| `cooldown_minutes` | 5–1440 |
| `max_drawdown_pct` | 2 %–10 % |
| `risk_adaptation.*` | see below |

Unknown keys and shared-AI keys (`weights`, `news_entry_filter`,
`max_event_risk`, `required_components`, `score_normalization_policy`) make
the genome invalid.

## Fixed external risk policy

`backend/app/services/autonomous_trader_risk_policy.py`,
`agent1-autonomous-risk-policy-v1`. A frozen code constant outside the
genome; no genome, hypothesis, validation or AI answer can change it.

| Limit | Value |
| --- | --- |
| Planned loss at the stop, incl. fees and slippage | ≤ 1 % of current net equity |
| Notional of one new BUY | ≤ 15 % of available cash |
| Total position | ≤ 15 % of her net equity |
| Stop distance | 0.5 %–4 % |
| Drawdown from peak net equity | 10 % → new entries paused (exits continue) |
| LIVE | forbidden (`live_trading_allowed=False`, PAPER-only identity check) |

Sizing: `min(risk budget, remaining position capacity, entry cash capacity)`
where the risk budget is `equity × min(risk_per_trade_pct × multiplier, 1 %)
/ (stop + 2·fee + 2·slippage)`; slippage is the configured PAPER slippage or
the 10 bps/side floor, whichever is higher. That linear sum bounds the exact
round-trip loss at the stop from above. A genome above any limit is
**rejected** (`autonomous_policy_genome_violation`), never clamped. Existing
stricter rules still apply on top: recovery-policy lifecycle/drawdown/
reactivation caps, minimum notional, colony limits and freshness. The policy
applies to every `autonomous_trader_v1` genome, also in replay, so it cannot
be opted out of. Each approval stores `audit_snapshot.autonomous_risk_policy`
with every limit, the bottleneck and the planned stop-loss cost.

The drawdown pause has no automatic resume: entries resume only when
drawdown falls below the limit again (an open position recovering) or by a
separate operator decision. If she is already ≥ 10 % below her peak when the
flag is turned on, she starts paused.

### Runtime risk adaptation

`risk_adaptation` (`autonomous-risk-adaptation-v1`, part of her genome, so
itself versioned and validated) turns her own closed outcomes on the active
genome into a size multiplier each cycle: after `loss_streak_reduce_after`
consecutive losses × `loss_streak_multiplier` (squared after twice as many),
at ≥ 5 % drawdown at most × 0.5, and only with ≥ `evidence_min_outcomes`
outcomes, profit factor ≥ `evidence_min_profit_factor` and positive mean
return up to × `max_scale_up` (≤ 2). The result is always capped at the 1 %
policy limit. It changes size only, never entries.

## Knowledge and memory

`autonomous_trader_memory` (append-only, unique per `(memory_kind,
source_kind, source_ref)`) holds references, not copies: outcome digests
(her `trade_learning_outcomes` ids on one genome), HOLD reviews (near-miss
HOLD decision ids within 0.10 below her entry threshold, with the 1m forward
move 60 minutes later), hypotheses, experiments, lessons and knowledge
references (Knowledge Bank `STRATEGY_HISTORICAL_VALIDATION` items — the
validated Research Hub and document results —, the latest PAPER Learning
Analyzer run per symbol of her lineage, her open Strategy Advisor issues).
The same evidence is never stored or counted twice, and no new Knowledge Bank
item type is created.

Her decisions record her active genome as `agent_genome` and in
`strategy_identity`, so `trade_learning_outcomes.entry_genome_fingerprint`
attributes every outcome to her generation. Because her outcomes no longer
match the frozen `conservative-day` seed genome, the existing
`parameter_genome` track fails closed for that lineage instead of mixing her
evidence into seed research.

## Strategy development and generations

1. **Learning worker** (`autonomous_trader_learning.py`,
   `AGENT1_AUTONOMOUS_LEARNING_ENABLED`): digest → memory → deterministic
   hypotheses (`diagnose`: losing streak, stop-loss-dominated losses, profit
   giveback, max-hold exits, missed opportunities, proven edge → more risk,
   Knowledge Bank exit reference). At most one open validation run and one
   new run per 24 h; a hypothesis already tested on the same parent is never
   re-queued. Each hypothesis becomes ≤ 4 single-parameter in-bounds
   children (`autonomous_trader_genome_versions`, generation = parent + 1).
   No backtest, no AI call.
2. **Research runner** (`autonomous_trader_validation.py`,
   `AGENT1_AUTONOMOUS_VALIDATION_ENABLED`, lowest priority after candidate
   validation and closed-learning evolution): the parameter-genome machinery
   unchanged — FAITHFUL purged walk-forward on the discovery half, the
   challenger eligibility gate and paired-window/risk-adjusted comparison
   against her **active** genome, holdout re-run of parent and winner only,
   Evidence Policy v1. Experiments use lineage `agent1-autonomous-trader`
   and are reused by fingerprint. A child is `VALIDATED` only with holdout
   `SUCCESS` and `EVIDENCE_SUPPORTED`; the others are `REJECTED`. The result
   is written to memory as an experiment and a lesson. A run interrupted on an
   in-progress experiment fails closed (status `failed`) instead of being
   retried automatically.
3. **Activation — operator only**:
   `backend/scripts/autonomous_trader_generation.py activate <version_id>
   --operator-approved --reason "..."`. Requires `VALIDATED`, validated
   against exactly the currently active genome, a valid genome, a flat agent
   and no execution halt. Writes `SUPERSEDED` + `ACTIVATED` events; the next
   colony cycle uses it.
4. **Rollback**: `... rollback --operator-approved --reason "..."` restores
   the previously active genome (also with an open position: the position
   keeps the stop and target from its entry).
5. `status`, `diff <version_id>` and `memory` are read-only.

Versions and events are append-only; the active genome is the target of the
latest `ACTIVATED`/`ROLLED_BACK` event. Identity, capital, account,
lifecycle, `agent_number` and history stay the same across G0, G1, G2 …;
`agents.genome` and `agents.generation` (reproduction generation) are never
written.

### Remaining manual gates

- **Automatic activation is not implemented.** A per-agent PAPER Shadow
  does not exist; the global PAPER Shadow → Promotion Gate → Champion chain
  resolves its upgrade target from Champion provenance and is not a
  per-agent path. Until a per-agent shadow and automatic rollback exist,
  generation upgrades stay an operator command.
- The global Champion upgrade (`paper_activation.py`) refuses her as target
  while the main flag is on, so a global Champion can never overwrite her
  genome, and her children are never registered as global Challengers.
- AI may be used later for hypothesis wording/research within the existing AI
  budget; v1 makes no AI call and no AI answer can change her genome.
- Her share of the shared intelligence AI cost is still allocated to her like
  every agent (unchanged accounting), although she uses none of its outputs.

## Deployment

1. Done 2026-10-22: `105_agent1_autonomous_trader.sql` applied with the
   explicit ledger procedure (GitHub "Deploy VPS" `migrate` mode).
2. Apply `106_autonomous_trader_independent_cycles.sql` BEFORE switching
   the Colony worker to this release. It makes the cycle Intelligence FK
   nullable while preserving the foreign key for other agents.
3. Release colony, learning, research-runner and API from a pinned release
   (`docs/staged-backend-release.md`).
4. Look up her id: `select id, agent_number, lineage, generation from
   public.agents where agent_number = 1;` and confirm it is
   `conservative-day` G0.
5. In `/etc/tradingcenter/.env`: `AGENT1_AUTONOMOUS_TRADER_ENABLED=true`,
   `AGENT1_AUTONOMOUS_TRADER_AGENT_ID=<uuid>`, optionally
   `AGENT1_AUTONOMOUS_LEARNING_ENABLED=true` and
   `AGENT1_AUTONOMOUS_VALIDATION_ENABLED=true`; restart the services that
   read them (colony, learning, research-runner). The Champion activation
   script reads the same env file, so the guard applies to it as well.
6. Verify: `strategy_snapshot->'autonomous_trader'` on her decisions,
   `audit_snapshot->'autonomous_risk_policy'` on her risk evaluations, and
   `scripts/autonomous_trader_generation.py status`.

Rollback of the whole experiment: set `AGENT1_AUTONOMOUS_TRADER_ENABLED=false`
and restart colony; her stored generations and memory stay for later.

## Tests

`backend/tests/test_agent1_autonomous_trader.py` (signals without
News/Macro/Chief/Critic, missing AI values do not block, real risk data still
required, bounds and fixed caps, sizing with fees/slippage, drawdown pause,
risk adaptation, identity by id+number, Champion guard, diagnosis, a full
colony cycle where only Agent #1 trades and Agent #2 keeps the old chain,
FAITHFUL replay of her genome, validation never activates) and
`backend/tests/test_agent1_autonomous_trader_postgres.py` (G0 bootstrap,
dedupe, leases, VALIDATED/REJECTED, activation preconditions, rollback,
append-only triggers, memory uniqueness).
