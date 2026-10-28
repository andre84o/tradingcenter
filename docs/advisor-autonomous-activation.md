# Strategy Advisor: autonomous self-learning activation plan

This document is the verified plan for turning on autonomous learning for the
five PAPER agents. It changes no environment by itself.

**Current state (verified 2026-10-27, inventory #115,
`docs/multi-venue-inventory.md`):** every flag in the table below is `true`
on the VPS (`LEARNING_ENABLED`, `ADVISOR_FOLLOWUP_ENABLED`,
`ADVISOR_VALIDATION_QUEUE_ENABLED`, `ADVISOR_AUTO_HYPOTHESIS_ENABLED`,
`ADVISOR_AI_AUTO_SYNTHESIS_ENABLED`, `ADVISOR_ISSUE_SYNC_ENABLED` and the
`LEARNING_AUTO_*` tracks). Every flag below
defaults to `false`; enable them one step at a time on the VPS, in the order
given, and check the listed signal before the next step.

## The chain and who runs it

| Step | Code | Service | Flag |
| --- | --- | --- | --- |
| Agent decisions, Risk Guard | colony | `tradingcenter-colony` | (running) |
| Closed outcomes | `workers/learning.py` | `tradingcenter-learning` | `LEARNING_ENABLED` |
| 24h root cause, multi-period inactivity, evidence gaps | `agent_advisor.py`, `agent_inactivity_learning.py` | API (report) and learning (autonomy) | none (read-only) |
| Inactive agent → hypothesis → queue | `agent_advisor_autonomy.py` | `tradingcenter-learning` | `ADVISOR_AUTO_HYPOTHESIS_ENABLED` (+ queue, follow-up) |
| Trading/losing agent → hypothesis → queue | `paper_learning_analysis.py`, `autonomous_strategy_evolution.py` | `tradingcenter-learning` | `LEARNING_AUTO_PAPER_ANALYSIS_ENABLED` + `LEARNING_AUTO_STRATEGY_EVOLUTION_ENABLED` |
| Historical validation (discovery/holdout walk-forward) | `autonomous_parameter_evolution.py` | `tradingcenter-research-runner` | `RESEARCH_ISOLATED_RUNNER_ENABLED` + `RESEARCH_AUTO_PARAMETER_EVOLUTION_ENABLED` |
| Evidence Policy → challenger | `autonomous_challenger_bridge.py` | `tradingcenter-research-runner` | `RESEARCH_AUTO_CHALLENGER_ENABLED` |
| PAPER Shadow → Promotion Gate → PENDING activation | `workers/paper_shadow.py` | `tradingcenter-paper-shadow` | `PAPER_SHADOW_ENABLED`, `PAPER_PROMOTION_GATE_ENABLED`, `PAPER_CHAMPION_ACTIVATION_ENABLED` (+ `PAPER_SHADOW_LEDGER_ENABLED`: the Shadow sides' virtual paper accounts, `docs/architecture.md`, "PAPER Shadow ledger"; + `PAPER_SHADOW_LEDGER_GATE_ENABLED`: the gate judges that ledger, 90 days and the strategy contract, "Strategy contract and the Shadow ledger gate") |
| Follow-up ledger (both tracks) | `agent_advisor_followup.py` | `tradingcenter-learning` | `ADVISOR_FOLLOWUP_ENABLED` |
| Daily AI explanation of the report (one Opus call per day at most, only when the diagnosis changed) | `agent_advisor_auto_synthesis.py` | `tradingcenter-learning` | `ADVISOR_AI_AUTO_SYNTHESIS_ENABLED` (+ `ADVISOR_AI_ENABLED`) |
| Persistent issue ledger: observe issues, verify resolutions, follow linked fix PRs (no AI call, no execution) | `agent_advisor_issue_sync.py` | API (every fresh default-window report) and `tradingcenter-learning` | `ADVISOR_ISSUE_SYNC_ENABLED` (learning worker only; API observation needs migration 101). Enabled on the VPS on 2026-10-22, learning worker on `824d55a` |

All services read `/etc/tradingcenter/.env`, so one file controls every flag.

The issue ledger, "Analyze with AI", "Generate Prompt" and "Approve Fix" on
the advisor's issue cards are described in `docs/architecture.md`, "Strategy
Advisor issue lifecycle". Approving a research action there uses the same
`queue_recommendation_validation` path as the queue button (it needs
`ADVISOR_VALIDATION_QUEUE_ENABLED=true` and an approver in
`ADVISOR_ISSUE_APPROVER_EMAILS`); it adds no autonomy.

## Prerequisites

1. Migrations `079`, `080` and `081` are applied (on the legacy VPS ledger via
   `deploy/apply-postgres-migrations.sh --apply-explicit … --acknowledge-legacy-ledger`,
   see `docs/migration-ledger-legacy.md`). `081` adds the autonomy run log;
   without it the report shows the `autonomy_runs` evidence section as
   unavailable and the job falls back to its older interval guard.
2. The Strategy Advisor report loads with `LEARNING_ENABLED=true` and shows a
   process strip for each of the five agents.

## Activation order

| # | Set in `/etc/tradingcenter/.env` | Restart | Verify before continuing |
| --- | --- | --- | --- |
| 1 | `ADVISOR_FOLLOWUP_ENABLED=true` | learning | Log line `advisor_followup_rows=…`, no `advisor_followup_errors`. Read-only derivation; safe on its own. |
| 2 | `ADVISOR_VALIDATION_QUEUE_ENABLED=true` | api, learning | The dashboard queue button appears on queueable recommendations. Nothing is queued automatically yet. |
| 3 | `ADVISOR_AUTO_HYPOTHESIS_ENABLED=true` (requires 1 and 2; defaults `ADVISOR_AUTO_HYPOTHESIS_DAILY_LIMIT=1`, `…_INTERVAL_HOURS=24`) | learning | Log line `[learning] advisor_autonomy status=ran …` within one poll; Strategy Advisor → "Autonomous learning" shows the latest cycle and every agent with its classification and hand-off. At most one run is queued and it stays `queued` (research runner still off). |
| 4 | `RESEARCH_ISOLATED_RUNNER_ENABLED=true`, `RESEARCH_AUTO_PARAMETER_EVOLUTION_ENABLED=true` | research-runner, research | The queued run is claimed when candidate validation is idle (`[research-runner] parameter_evolution … status=completed`). The process strip moves to `historical_validation`. |
| 5 | `LEARNING_AUTO_PAPER_ANALYSIS_ENABLED=true`, `LEARNING_AUTO_STRATEGY_EVOLUTION_ENABLED=true` | learning | Trading agents' process strip shows the Learning Analyzer track waiting on its evidence floors (30 closed outcomes, 10 winners, 10 losers) or a linked run. |
| 6 | `RESEARCH_AUTO_CHALLENGER_ENABLED=true` | research-runner | Validated runs leave `research_auto_challenger_disabled`; the bridge records READY / WAITING / BLOCKED. |
| 7 | `PAPER_SHADOW_ENABLED`, `PAPER_PROMOTION_GATE_ENABLED`, `PAPER_CHAMPION_ACTIVATION_ENABLED` (the existing `deploy/setup-paper-shadow.sh` path) | paper-shadow | Challengers start shadows; the gate records decisions. Activation stays PENDING until an operator approves it. |

Keep `PAPER_CHAMPION_EXECUTION_ENABLED`, `PAPER_AUTOMATIC_ROLLBACK_ENABLED` and
LIVE unchanged; they are outside this plan and require a separate decision.

## What the system does once enabled

* Every 24 hours (configurable) the learning worker analyses all PAPER agents
  independently over 90 days of decisions, classifies each one as trading,
  legitimate waiting, miscalibrated threshold, structural, technical fault or
  insufficient evidence, and persists the analysis per dataset fingerprint.
  A changed dataset is re-analysed on the next cycle; an unchanged one only
  refreshes its hand-off.
* Each cycle writes a heartbeat (`agent_advisor_autonomy_runs`) whatever its
  outcome. A blocked cycle (missing evidence source, failure) is retried after
  one hour, not on every 5-minute poll, and is shown as a finding.
* An eligible hypothesis is queued through the same queue the operator uses,
  with all checks: replay-faithful parent (seed or verified legacy runtime
  parent), registry sweep, evidence above observation tier, no prior
  `not_supported` outcome, no duplicate identity, the persisted UTC daily
  limit, and at most one advisor run waiting for the research runner.
* Insufficient evidence is recorded as `waiting_for_evidence` with the missing
  floors and an estimated time to reach them. Technical faults and structural
  problems are recorded as `blocked` with their cause.
* Cold-signal normalization research is now also automatic:
  `agent_advisor_counterfactual.py` scans persisted legacy HOLD decisions
  whose point-in-time scores would cross the unchanged threshold under
  `active-contributors-v2`. It excludes missing required contributions,
  critic blocks and failed higher-timeframe gates, and joins only matured
  `decision_forward_outcomes` (240/1440 minutes). One candidate per
  symbol/day/horizon is considered, with non-overlapping trade horizons.
  At least 12 independent labeled samples, three ISO weeks, two known
  regimes, non-observation statistical support and positive cost-adjusted
  value overall and for every sampled symbol are required before the
  existing bounded research-validation queue may receive a normalization
  hypothesis. This bypasses the *near-miss discovery* prerequisite only,
  never the historical replay, walk-forward, follow-up, Evidence Policy or
  promotion gates. Sparse or unprofitable evidence remains waiting or
  abstaining; no agent's active settings are changed by this feature.
  The autonomy heartbeat exposes `cold_research_status`, sample count,
  qualified weeks and regime diversity. Every entry retains its original
  strategy fingerprint: old-genome outcomes are not pooled with the current
  one.
* Inconclusive validations are retried only with a genuinely new historical
  window (`agent_advisor_retry.py`); refuted hypotheses are never requeued.
* The follow-up ledger covers advisor and Learning Analyzer hypotheses, so a
  failure on either track is learned once.

## Economic objective

Autonomy serves long-term risk-adjusted net profit, not activity. Before
anything is queued the hypothesis must carry an economic purpose
(`economic_rationale`): an inactive agent only gets a "lower threshold"
hypothesis when the trades it passed on are shown profitable after costs
(forward outcomes, conservative stop/target valuation); when they would have
lost money, not trading is recorded as the correct decision. Losing agents get
changes that target an established loss cause, never more trades. A
validated child must beat its parent on drawdown-adjusted return and on the
share of losing windows, not only on mean return. See
`docs/architecture.md` → "Strategy Advisor economic objective".

The forward outcomes come from `decision_forward_outcomes`, which the learning
worker labels when `LEARNING_ENABLED=true` (horizons include 240 and 1440
minutes by default via `LEARNING_HORIZONS_MINUTES`). If those horizons are
removed, inactive agents stay `waiting_for_evidence`.

## Unified per-agent diagnosis (step 1)

Advisor now composes existing current-strategy root cause, Risk Guard BUY
rejections, multi-period inactivity, lineage-level Learning Analyzer summaries,
and lifecycle/health facts into `agents[].self_diagnosis` in
`GET /v1/advisor/report`. The daily autonomous Advisor run persists the same
snapshot in `agent_advisor_autonomy_runs.agents[].self_diagnosis`. No
additional database migration, expensive historical replay or extra AI call is
required.

Each diagnosis includes `state`, `primary_cause`, `next_step`,
`health`, `signals`, `risk_guard`, `learning`, `sources` and
`authority`. It prioritizes execution halts and unresolved PROBATION minimum
order-size rejection ahead of weak signals. An approval newer than the last
minimum-size rejection clears the *unresolved* blocker. Incomplete critical
evidence is `incomplete`, never an invented zero. Weak signals below the
entry threshold remain observational and do not authorize changing it.

The learning summaries fetched by Advisor are lineage/symbol level, not
faithful proof about the active genome. They are explicitly labelled as such;
missing historical entry-genome provenance remains subject to the existing
fail-closed recovery mechanism. The diagnosis describes the next safe
investigation but has **no automatic repair, genome/Risk Guard/PAPER/LIVE
mutation, promotion or execution authority**. Repair policies, agent-wide
health controls, per-agent PAPER activation and rollback are later steps.

## PROBATION automatic recovery audit (step 2)

`probation-auto-recovery-v1` extends the shared self-diagnosis without
creating a second trading loop. Advisor now reads the latest current-strategy
`risk_policy_below_min_notional` BUY evaluation and its existing sizing
audit plus current open PAPER positions. The same classification is persisted
in the automatic Advisor heartbeat as
`agents[].self_diagnosis.risk_guard.recovery_plan`.

- **Open, unexpired position:** `auto_recovering` while existing
  realtime/colony protective-exit workers enforce stop, take-profit and
  maximum holding time. After they release capacity, the next **fresh**
  colony BUY decision is evaluated by the unchanged Risk Guard; no old
  order is replayed.
- **Position now flat after an evidenced capacity limitation:**
  `auto_recovering` until the next new Risk Guard decision rechecks sizing.
  This is not a claim that an entry has been approved or executed.
- **Position past maximum hold:** `blocked` with
  `protective_exit_overdue`, because the automatic exit path itself
  needs investigation. A research worker must never force a stale-priced
  close or duplicate the realtime worker.
- **Flat account whose equity × maximum position percentage × lifecycle
  cap is below exchange minimum:** `blocked` as a mathematical
  `flat_policy_min_notional_unreachable`. Other already-flat sizing
  failures also remain blocked for review, not marked recovered.
- **Absent position or sizing evidence:** `incomplete`; no optimistic
  repair or inferred capacity.

The autonomous hand-off recognizes `auto_recovering` and counts it
separately from blocked research proposals. A later approved BUY must match
the denied symbol; an approval for a different symbol cannot clear the
blocker. Every plan is read-only and bound to the recorded active strategy
identity. It cannot edit Risk Guard, bypass PROBATION or the $5 minimum,
increase capital, close positions, create orders, or alter PAPER/LIVE
authority. Genuine flat-account deadlocks require a separately validated
successor or an explicit operator-approved policy decision; this step
does **not** silently invent a riskier automatic repair.

## Historical parent provenance census (step 3, first increment)

`paper-parent-evidence-census-v1` is an operator-readable, **read-only**
inventory of historical PAPER episodes and the immutable prospective entry
epoch. It extends the existing original-entry-decision read-through and
prospective parent-epoch recovery; it does not create a competing parent
resolver or second analysis queue.

Run on a VPS with the existing backend environment and `DATABASE_URL`:

```bash
python -m scripts.audit_paper_parent_provenance \
  --lineage momentum-day --symbol BTC/USD
```

Repeat with `ETH/USD` as appropriate. It reads the registered epoch rather
than calling `get_or_create_paper_parent_epoch`, so **an audit cannot start
or advance the eligibility clock**. The output includes every closed outcome
ID, original linked entry-decision IDs, evidence status, source-level blocking
reason, old/new epoch scope, full cohort counts, a deterministic evidence
fingerprint and independent coverage counts. The census deliberately omits
win/loss and PnL from the evidence ledger; changing returns cannot change its
fingerprint. Outcomes with a saved `entry_genome` are labelled
`recorded_outcome_genome` rather than falsely certified as verified by
original decisions. A missing genome is labelled verified only when the
existing strict original-decision recovery succeeds.

When the regular Learning Worker attempts parent mismatch recovery, its
blocked log now identifies the first 20 unattributable episode IDs and the
exact total; the full ledger is available from the read-only audit. If a
faithful research-only cohort is recovered, its existing Learning analysis run
retains the full historical gap ledger in `config_snapshot` for subsequent
inspection. Older unattributable outcomes are retained in the source history,
not altered or silently relabelled.

At last verified production inspection, the original 7 BTC and 6 ETH
missing-genome episodes had **no trustworthy original entry genome**.
The census cannot manufacture evidence that was never persisted. The
existing immutable `paper_learning_parent_epochs` policy is the route
forward for newly proven decisions, once all ordinary sample, replay,
purged walk-forward, economic and promotion gates pass. This increment
does not change the existing epoch admission policy, learning minimums,
historical rows, capital, Risk Guard, PAPER, LIVE, or execution authority.

## PAPER self-repair: what exists and what is missing

The research and proof half of the loop exists. Putting a proven strategy into
PAPER trading and taking it back out automatically does not.

| Step | Exists today | Missing |
| --- | --- | --- |
| 1. Detect a weak strategy | Advisor root cause, multi-period inactivity, profitability tiers per agent; Champion Health for the Champion agent. | No health/halt signal for the five evolution agents; Champion Health covers only the Champion. |
| 2. Research an improvement | Advisor and Learning Analyzer hypotheses, bounded parameter sweeps, legacy runtime parents. | Nothing structural once the flags above are on. |
| 3. Prove it | Purged walk-forward discovery/holdout, Evidence Policy, challenger bridge, PAPER Shadow, Promotion Gate. | PAPER Shadow measures forward signal quality only (no fills, PnL, costs or drawdown); it compares against the single global Champion, not the weak parent agent; gate thresholds are marked provisional/uncalibrated. |
| 4. Activate in PAPER | Promotion writes `champion_history` and a PENDING activation; the operator CLI moves it to ACTIVE, which overwrites one existing agent's genome and records `previous_genome`. | Only one global Champion slot, seeded from the agent with the best equity; the target agent is not matched to the child's lineage; ACTIVE requires `operator_approved` and `no_lookahead_approved` plus `PAPER_CHAMPION_EXECUTION_ENABLED`; the agent must be flat. |
| 5. Roll back automatically | `PAPER_AUTOMATIC_ROLLBACK_ENABLED` records a rollback and stages a PENDING rollback activation when the Champion agent is halted by Champion Health. | Rollback only triggers on a halt, only stages provenance, and restoring still needs the operator transition, revocation while flat and clearing the halt; nothing covers the evolution agents. |

A later, separately approved step would need: per-lineage (or per-agent)
champion slots so a proven child replaces its own parent agent; forward PAPER
economic evidence (fills, costs, PnL, drawdown) in shadow; health and halt for
each evolution agent; and a reviewed policy for which approvals may be
automated. None of this is implemented here.

## Zero-winner losing-agent research (issue #284, initial safe path)

The existing PAPER Learning Analyzer compares winners with losers and intentionally
requires 30 closed outcomes, including 10 winners and 10 losers. **Do not
reduce those floors.** Without winners it cannot establish a feature direction.

A separate cost-aware loss-only *research trigger* now evaluates closed PAPER
outcomes **per lineage and symbol**, not pooled across BTC and ETH. At least
15 closed losses with zero winners, 80% complete intratrade path and cost
attribution (including entry AI cost), 70% losses whose MFE did not clear
friction, varying entry scores and a matching persisted entry genome are
required. A zero-opportunity-dominated loss sample proposes a bounded
`entry_threshold=increase` sweep. If the no-opportunity case is not supported,
a separate giveback hypothesis can propose `take_profit_rr=decrease`, but
only when at least 70% of recorded losers reached the minimum plausible
reduced take-profit target under the canonical sweep policy, had MFE above
friction, and did not already exit via take profit. **MFE alone does not
establish event ordering or fillability**: a faithful candle replay must
confirm the exit counterfactual. Neither mechanism claims to have found a
profitable strategy or mutates any running genome.
Missing inputs are reported in Learning logs as `loss_only_reasons`.
Other failure families, including explicit market-regime veto policies, still
require their own validated research mechanism.

The normal positive-outcome feature pathway remains unchanged. A PAPER analysis
that was saved while evolution was off is offered once per learning worker
lifetime **only after explicitly setting**
`LEARNING_AUTO_LOSS_RESEARCH_ENABLED=true`, using the **same immutable run ID**.
Both the candidate and the evolution-run repositories preserve the durable
parent + parameter + direction deduplication, including previously rejected
research; merely growing the old dataset cannot rerun an identical historical
hypothesis.

**Resource safety:** `LEARNING_AUTO_LOSS_RESEARCH_ENABLED` defaults to
`false`, even if general strategy evolution is on. The ordinary research
window remains 2019-01-01 through 2026-07-01 and retains its own worker
settings. With the new loss-only feature explicitly enabled, only loss-only
parameter plans use a **separate fixed, auditable budget**: one numeric
variant in the observed direction, one walk-forward worker, and a trailing
bounded date range ending at `RESEARCH_VALIDATION_END_DATE`. Each of its
two independent halves still includes the original 365-day training span,
four 90-day tests and additional embargo/boundary margin (derived from the
configured evidence floors). The normal two-symbol comparison is retained
so the originating BTC or ETH symbol cannot be cherry-picked. If the
configured data range is too short, the plan fails closed rather than
reducing minimum windows. Unrelated research experiments are not changed.

**Activation caution:** The minimum untouched discovery+holdout evidence still
needs roughly four years of history even with this resource budget. Turning
on the flag can enqueue long-running historical experiments. First verify
historical data coverage, active runner backlog, disk/CPU and the expected
job cost. The existing experiment fingerprints prevent re-running an identical
completed protocol, but a changed protocol is new research rather than
automatically reused evidence. The flag does not bypass Evidence Policy,
purged discovery/holdout, per-symbol regime checks, minimum trade counts
or Promotion Gate.
For this loss-only trigger, the holdout additionally requires positive
net average return for **every** symbol versus no trade (0%) instead of
accepting a child merely because it loses less than its parent.

`PAPER_CHAMPION_EXECUTION_ENABLED` stays off and LIVE stays locked. PAPER
Shadow still does not calculate full after-cost realized PnL; real economic
shadow calibration and automated regime/exit-rule research remain separate
work. Until those capabilities exist, no claim of proven automatic profit
or per-agent autonomous promotion is justified.


### Automatic 1m/5m historical data preflight

Before a `loss-only` research runner launches any discovery/holdout
experiment, it now executes a **read-only, fail-closed candle-integrity audit**
across the frozen validation dates and both BTC/USD and ETH/USD. For every
recorded Kraken 5m bucket it aggregates actual persisted 1m `trade_count`
and `volume_base`, checks that the corresponding 5m values match (volume
tolerance `1e-8`), and ensures no 1m bucket exists without a 5m counterpart.
**Missing 1m rows by themselves are not errors:** Kraken OHLCVT data omits
minutes with no trades. This deliberately checks volume/trade conservation
rather than requiring exactly 1440 rows per UTC day.

The audit has a 120-second PostgreSQL statement timeout per symbol; timeout,
read failures, absent data, or any reconciliation mismatch block the research
job **before** any replay and are persisted under the
`p1_historical_integrity` evolution artifact for investigation. Regular
research experiments are unchanged. This preflight is not a claim that OHLC
prices, structure-cache coverage, or per-window results are automatically
correct. Those remain governed by the existing replay integrity/structure
checks. There is no data repair or interpolation.


### Persisted loss-only research admission budget

The Learning worker does not queue unrestricted loss research after opt-in.
A dedicated, PostgreSQL-transactional advisory lock serializes admission
across workers and restarts. A new loss-only entry/exit hypothesis is admitted
only when there is **no queued/running parameter-genome research** and
**fewer than one loss-only parameter-genome runs created in the last 24 hours**.
This is a sliding UTC-independent 24-hour interval, not a worker-local timer.
Only the two allow-listed loss-only trigger identities use this quota;
standard parameter hypotheses and rule-knowledge tracks retain their
existing behavior. Reusing an identical previously enqueued hypothesis is
not a new admission. The check runs inside the same transaction as inserting
the evolution run.

When a quota is exhausted, the candidate remains an immutable, deduplicated
`draft`, the reason is logged as `quota_blocked`, and an existing-paper
analysis may retry admission in later Learning cycles. It does **not**
re-run backtests or create extra candidates. The default activation flag
remains OFF.

**Capacity limitation:** One admitted run can still entail discovery and
holdout experiments across BTC and ETH, and historical data integrity checks.
This is a queue/admission cap, **not** a guarantee of short wall time, small
storage, or zero computational cost. Check worker capacity and bounded
data coverage before enabling the loss-only flag. No risk limits, PAPER
execution privileges or LIVE permissions change.


### Autonomous PAPER parent-cohort self-diagnosis and safe recovery

When a running Learning Worker sees `paper_genome_parent_mismatch` for
loss-only research, it now inventories every persisted `entry_genome` in
the target lineage/symbol and groups observations using the **full frozen
genome fingerprint**. It logs each cohort's sample count, parent relation
and mismatching strategy keys without needing an operator to extract rows
by hand.

Only a unique cohort that (a) faithfully resolves to the seed or the
versioned legacy runtime parent and (b) has the unchanged minimum number
of samples may be automatically recovered. If successful, the **entire**
matching cohort, without selection by performance, is reanalyzed, saved
under its own immutable analysis run and dataset fingerprint, and passed to
the **existing** bounded research queue/evidence gates. The full mixed
descriptive analysis remains untouched.

If there are missing stored entry genomes, multiple independently eligible
parents, an unsupported mutated parent, or fewer than the existing 15
observations in each valid cohort, the system fails closed and logs a
structured reason. It never fills missing evidence, changes an agent genome,
relaxes a loss/research/economic floor, edits application code, or grants
PAPER/LIVE execution authority. A newly closed trade naturally changes the
dataset fingerprint and triggers another Learning analysis; quota-deferred
cohort admissions are retried without re-running full historical replay.


### Verified historical entry-genome read-through

When mixed PAPER research is blocked because some completed episodes have
`entry_genome={}`, Learning now reads the original `entry_decision_ids`
from those outcomes, then verifies each linked historical
`agent_decisions.strategy_snapshot.agent_genome`. Every linked entry decision
must exist, belong to the same agent and symbol, represent a BUY before the
close, and agree on the **full canonical genome fingerprint**. Previously
recorded outcome and decision fingerprints, when available, must also agree.

Only when **all** required identities agree does Learning insert a copied
genome into its *in-memory research observation*. It does **not** write
`trade_learning_outcomes`, `agent_decisions`, or `agents`, and never
reconstructs from the current agent, an approximate seed, a later decision,
or win/loss labels. Missing or conflicting original snapshots fail closed.

The parent-cohort gate remains unchanged except that a fully verified
historical read-through can reanalyze an entire now-consistent cohort. A
distinct immutable Learning dataset fingerprint/run records the recovered
research evidence; the normal 15-trade minimum and all downstream research
budget, holdout and economic constraints remain unchanged. This feature
does not guarantee that older lost provenance can be reconstructed.
