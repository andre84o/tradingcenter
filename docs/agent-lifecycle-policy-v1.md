# Agent Lifecycle and Risk Guard Policy v1

Status: **SPECIFICATION FROZEN — IMPLEMENTED; ACTIVE FOR SELECTED PAPER AGENTS**

Update 2026-10-20: `lifecycle-policy-v1` is assigned to at least the
`momentum-day` agent in production (assigned on the VPS; there is no
repository script for the assignment). That agent went ACTIVE → PROBATION on
2026-10-09 (`NEGATIVE_EDGE_EVIDENCE`) and PROBATION → RETIRED on 2026-10-20
(`PERSISTENT_NEGATIVE_EDGE`, 40-episode expectancy −0.49 R), exactly as
section 2 specifies. Because RETIRED sets `status = 'paused'` and the seed
logic only reseeds a lineage whose agent is `dead`, a retired seed lineage
stays silent until a Champion activation targets it. Verified on the VPS on
2026-10-20: `balanced-day`, `conservative-day`, `macro-swing` and
`news-reactive-day` also run `lifecycle-policy-v1` with
`risk-guard-recovery-v1`, all with `lifecycle_state = 'ACTIVE'`. Other agents
remain on `legacy-lifecycle-v0` unless explicitly migrated.

Update 2026-10-20, operator pause (not a lifecycle transition):
`conservative-day` (`5ce75ba8-0b9b-48de-9d39-0261f6d24311`) and
`news-reactive-day` (`866be346-61c3-4a13-959b-d5479fa4cb9b`), both generation 0
on `lifecycle-policy-v1` with `lifecycle_state = 'ACTIVE'` (an earlier version
of this note said legacy; corrected after a database check), no children, no
open positions and not Champion, were set to `status = 'paused'` by the
operator between 18:16 and 18:17 CEST. `lifecycle_state` stays `ACTIVE`.
Reason: by construction they cannot BUY under the current inputs. With Macro
`neutral` (0) and News 0 the highest weighted score is 0.241 for
`news-reactive-day` (threshold 0.31) and requires Quant ≥ 0.96 plus a bullish
240m filter for `conservative-day` (threshold 0.48), which also needs News to
be available (`docs/architecture.md`, legacy-retained-v1 denominator).
RETIRED was not used: v1 sets it only from post-probation evidence, so
setting it by hand would record evidence that does not exist. `paused` has
the same runtime effect as RETIRED (lifecycle evaluation also runs only for
active agents) (the colony processes only `status = 'active'`, and seed
sync re-creates only `dead` lineages; `ensure_seed_agents` does not change
`status`). Verified on the VPS (release `d09157f`): the colony went from
`agents=4` to `agents=2` at 18:17:19 CEST with no errors. The update was
guarded to skip any agent with an open position, because protective exits
handle only active agents. Undo:
`update public.agents set status='active', updated_at=now() where lineage in ('conservative-day','news-reactive-day') and status='paused';`.
Update 2026-10-22: the pause was lifted for `conservative-day`
(`5ce75ba8-…`) only, by id, for the Agent #1 autonomous trader
(`docs/agent1-autonomous-trader.md`), which no longer needs News or Macro to
buy. `news-reactive-day` stays paused. Colony then ran `agents=3`.
The paused agents' equity still counts in the colony daily-loss sum, and each
Intelligence run's AI cost is now split over two agents instead of four. The
dashboard agent card shows `paused` when `status = 'paused'` and
`lifecycle_state` is not `RETIRED` (`agentState` in
`app/dashboard/sage-live-tiles.tsx`); before, it preferred
`lifecycle_state` and showed such an agent as `active`.

Policy identifiers: `lifecycle-policy-v1` · `risk-guard-recovery-v1`

Repository status: **implemented; operational migration remains opt-in.** Existing production PAPER agents are not changed merely by deploying this policy code.

These policies form a mandatory activation pair. `lifecycle-policy-v1` **must not** be activated for an agent unless that agent is also assigned `risk-guard-recovery-v1`. See [Part 2 — Risk Guard Recovery Policy v1](#part-2--risk-guard-recovery-policy-v1) for the compatible Risk Guard specification.

---

## Part 1 — Agent Lifecycle Policy v1

Policy identifier: `lifecycle-policy-v1`

This document is the normative specification for TradingCenter Agent Lifecycle v2. It defines lifecycle semantics, evidence windows, deterministic metrics, transition precedence, policy versioning, reproduction interaction, audit requirements, and rollout constraints.

The default PAPER runtime still uses the legacy lifecycle assignment. The Lifecycle v2 implementation is opt-in through `lifecycle_policy_version`; existing agents remain `legacy-lifecycle-v0` and `legacy-risk-v0` until an explicit audited migration assigns the compatible `lifecycle-policy-v1` + `risk-guard-recovery-v1` pair.

---

### 1. Scope and authority boundaries

Lifecycle answers one question:

> Does this agent still deserve to participate as an active strategy?

Lifecycle does **not** own:

- ordinary position sizing;
- per-trade risk sizing;
- stop loss / take profit / maximum-hold execution;
- realtime WebSocket execution;
- research candidate validation;
- Challenger promotion;
- infrastructure health;
- temporary operator safety stops.

The authority split is:

| Concern | Authority |
| --- | --- |
| How much may the agent risk? | Risk Guard |
| Does the strategy deserve to remain active? | Lifecycle |
| Has the agent hit an absolute capital catastrophe? | Lifecycle DEAD |
| Is execution safe/available? | Execution safety / runtime health |
| Should another strategy replace this one? | Challenger system |
| May the agent reproduce? | Reproduction eligibility |

`RETIRED` and `DEAD` are intentionally different:

- **RETIRED** = sufficient post-probation evidence shows persistent negative edge.
- **DEAD** = an absolute capital floor was breached, or an operator explicitly issued a permanent kill.

Infrastructure failure must never be interpreted as strategy failure.

---

### 2. Lifecycle states

Lifecycle v2 has exactly four states:

```text
ACTIVE
PROBATION
RETIRED
DEAD
```

Allowed transitions:

```text
ACTIVE
  ├─> PROBATION
  └─> DEAD

PROBATION
  ├─> ACTIVE
  ├─> RETIRED
  └─> DEAD

RETIRED  terminal
DEAD     terminal
```

There is no automatic transition from `RETIRED` or `DEAD` back to `ACTIVE`.

A Challenger status is not a lifecycle state. Challenger state remains owned by the Challenger subsystem.

---

### 3. Existing operational status is not the lifecycle source of truth

The current database has `public.agent_status` values including `active`, `reproduce`, `dead`, and `paused`.

Lifecycle v2 must add a distinct lifecycle source of truth, conceptually:

```text
agent.lifecycle_state
agent.lifecycle_policy_version
```

The legacy `status` column may remain for operational compatibility during migration, but it must not be overloaded to represent all Lifecycle v2 semantics.

In particular:

- `reproduce` is **not** a Lifecycle v2 state;
- `PROBATION` must not be represented as `paused`;
- `RETIRED` must be distinguishable from `DEAD`.

---

### 4. Policy versioning

#### 4.1 Assignment

Policy assignment is immutable unless explicitly migrated.

```text
new seed agent
  -> current default lifecycle policy

reproduced child
  -> inherits parent lifecycle_policy_version

existing agent
  -> keeps its assigned lifecycle_policy_version

automatic policy upgrade
  -> forbidden
```

A child inherits its parent's lifecycle policy so strategy evolution is not mixed with policy evolution.

#### 4.2 Existing agents at Lifecycle v1 rollout

Agents that predate lifecycle policy versioning must **not** be silently enrolled into v1.

They must be treated as:

```text
legacy-lifecycle-v0
```

until an explicit operator migration is performed.

This prevents existing PAPER agents from suddenly being judged by new lifecycle rules merely because code was deployed.

#### 4.3 Explicit migration

A policy migration must be audit-logged with at least:

```text
agent_id
from_policy_version
to_policy_version
migrated_at
migrated_by
reason
lifecycle_state_at_migration
```

Rules:

- migration never rewrites historical lifecycle decisions;
- historical decisions retain the policy version actually used;
- only future lifecycle decisions use the new policy;
- v1 migration of an agent currently in `PROBATION` is forbidden;
- v1 migration must wait until the agent leaves `PROBATION`;
- `RETIRED` and `DEAD` are terminal and are not migrated for the purpose of resuming trading.

---

### 5. Lifecycle decision audit

Every lifecycle transition must create an immutable decision record.

A lifecycle decision must persist at least:

```text
agent_id
from_state
to_state
decision
reason
policy_version
evaluation_window_start_outcome_id
evaluation_window_end_outcome_id
evaluation_window_start_at
evaluation_window_end_at
metrics_snapshot
evidence_quality
created_at
```

The policy version is stored on both:

- the agent, to identify the policy currently assigned;
- each lifecycle decision, to identify the policy that actually made that decision.

Historical decisions are immutable.

---

### 6. Evaluation unit: completed PAPER episode

A lifecycle "trade" means one completed long-only PAPER **position episode**, not one fill row.

The canonical evaluation unit is `public.trade_learning_outcomes`, because an episode can contain:

- staged BUYs;
- scale-ins;
- partial exits;
- multiple immutable fill rows.

Lifecycle windows must be ordered deterministically by:

```text
closed_at ASC, id ASC
```

Raw `public.trades` rows must not be counted as independent lifecycle trades.

---

### 7. R normalization

Lifecycle comparisons use R so agents with different capital and position sizing can be compared on a common risk-normalized basis.

#### 7.1 Episode planned risk

For a long-only entry tranche `i`:

```text
planned_risk_i_usd =
  quantity_i
  * max(entry_fill_price_i - stop_loss_price_i, 0)
```

For an episode with multiple entry tranches:

```text
episode_planned_risk_usd =
  sum(planned_risk_i_usd)
```

The stop used for each tranche must be the stop persisted by the Risk Guard for that entry decision. The execution fill price, not merely the decision reference price, is used.

#### 7.2 Episode lifecycle PnL

For v1, lifecycle PnL is based on the completed episode's economically adjusted PAPER result:

- realized execution PnL;
- exchange fees;
- realized slippage;
- entry-cycle AI cost already attributed by the Learning Engine.

The exact cost scope must be stored in the lifecycle snapshot. v1 must not falsely label entry-cycle-only AI attribution as full operating-cost attribution.

If later versions add reliably attributable data/funding/other costs per episode, that requires a new policy version or an explicitly compatible metric version.

#### 7.3 Episode R

```text
episode_R =
  lifecycle_episode_pnl_usd
  / episode_planned_risk_usd
```

R is undefined if planned risk is missing, zero, or invalid.

#### 7.4 No silent exclusion

Lifecycle evaluation windows are selected from the latest completed episodes first.

If any episode inside the selected window lacks the data required to calculate a trustworthy R value, the window is **blocked**. The implementation must not silently skip incomplete episodes and replace them with older complete episodes, because that would introduce selection bias.

A blocked statistical window cannot trigger:

- `ACTIVE -> PROBATION`;
- `PROBATION -> ACTIVE`;
- `PROBATION -> RETIRED`.

It may still be logged diagnostically.

---

### 8. Metric definitions

#### 8.1 Expectancy in R

For an evaluation window containing `N` episode R values:

```text
expectancy_R =
  sum(episode_R) / N
```

The dashboard (agent popup, "Expectancy", and `GET /v1/dashboard/overview`
fields `expectancy_usd`, `expectancy_usd_10/20/40`, added 2026-10-25) shows
beneath each R value the same episodes' mean `net_trade_pnl_usd` ("−0.31 USD
per affär"). It is display only: it is `None` exactly when the R value is
(fewer episodes than the window, or an unreliable episode), and the
lifecycle policy keeps deciding on R alone.

#### 8.2 Current peak drawdown

Path/risk drawdown is measured from the agent's recorded peak net equity:

```text
current_drawdown_pct =
  max(
    0,
    (peak_net_equity_usd - net_equity_usd)
    / peak_net_equity_usd
  )
```

This metric is for path/risk evaluation. It is **not** the DEAD capital rule.

#### 8.3 Material expectancy improvement

```text
material_improvement =
  recent_expectancy_R
  >= full_window_expectancy_R
     + minimum_expectancy_improvement_R
```

For v1:

```text
minimum_expectancy_improvement_R = 0.10
```

An improvement from `-1.00R` to `-0.95R` is therefore not material.

#### 8.4 Probation path recovery

At entry to probation, persist:

```text
probation_start_net_equity
probation_start_peak_equity
probation_start_drawdown_pct
```

Then calculate:

```text
raw_recovery_fraction =
  (current_net_equity - probation_start_net_equity)
  /
  (probation_start_peak_equity - probation_start_net_equity)
```

The decision metric is clamped:

```text
path_recovery_fraction =
  clamp(raw_recovery_fraction, 0, 1)
```

If the denominator is not positive, recovery evidence is invalid and the statistical transition is blocked.

---

### 9. Lifecycle Policy v1 parameters

```json
{
  "policy_version": "lifecycle-policy-v1",
  "active_to_probation": {
    "evaluation_window_trades": 20,
    "recent_window_trades": 10,
    "expectancy_threshold_r": 0.0,
    "drawdown_threshold_pct": 0.15,
    "minimum_expectancy_improvement_r": 0.10
  },
  "probation_to_active": {
    "min_new_trades": 20,
    "evaluation_window_trades": 20,
    "recent_window_trades": 10,
    "min_probation_days": 14,
    "expectancy_threshold_r": 0.10,
    "recent_expectancy_threshold_r": 0.0,
    "minimum_path_recovery_fraction": 0.33
  },
  "probation_to_retired": {
    "min_new_trades": 40,
    "evaluation_window_trades": 40,
    "replication_window_trades": 20,
    "recent_window_trades": 10,
    "expectancy_threshold_r": -0.10,
    "replication_expectancy_threshold_r": 0.0,
    "minimum_expectancy_improvement_r": 0.10,
    "maximum_path_recovery_fraction": 0.33
  },
  "stalled": {
    "days_without_new_closed_episode": 30
  },
  "death": {
    "capital_floor_pct_of_birth": 0.25
  },
  "reproduction": {
    "capital_multiplier_of_birth": 3.0
  }
}
```

These values belong to the policy definition. They must not be duplicated as unexplained literals across unrelated Python modules.

Any semantic threshold change requires a new policy version.

---

### 10. ACTIVE -> PROBATION

The latest 20 completed PAPER episodes form the evaluation window.

The transition occurs only when **all** conditions are true:

1. At least 20 completed episodes exist.
2. The 20-episode window is reliable and has complete R coverage.
3. Full-window expectancy is negative:
   ```text
   expectancy_R < 0
   ```
4. Current peak drawdown confirms a separate path/risk problem:
   ```text
   current_drawdown_pct >= 0.15
   ```
5. The latest 10 episodes do not show material improvement:
   ```text
   recent_10_expectancy_R
   < full_20_expectancy_R + 0.10R
   ```
6. No evidence-quality or runtime-integrity condition makes the statistical evaluation unreliable.

The transition reason is:

```text
NEGATIVE_EDGE_EVIDENCE
```

The detailed cause is stored in the metrics snapshot rather than fragmented into many reason codes.

At transition, persist at least:

```text
probation_started_at
probation_start_trade_count
probation_start_net_equity
probation_start_peak_equity
probation_start_drawdown_pct
probation_trigger_reason
probation_trigger_metrics
lifecycle_updated_at
```

The exact evaluation outcome IDs and timestamps must be persisted with the decision.

---

### 11. Post-probation evidence

A post-probation episode counts as new evidence only when:

```text
episode.opened_at >= probation_started_at
```

An episode opened before probation but closed after probation does not count toward the 20/40 new-trade requirements, because part of its risk exposure predates the probation baseline.

The implementation must track the number of post-probation completed episodes explicitly or derive it reproducibly from immutable outcomes.

---

### 12. Probation evidence status

`probation_evidence_status` is diagnostic and is not a fifth lifecycle state.

Allowed values:

```text
COLLECTING
SUFFICIENT
STALLED
```

Definitions:

- **COLLECTING**: fewer than 20 valid post-probation episodes and the stalled rule is not met.
- **SUFFICIENT**: at least 20 valid post-probation episodes are available. Retirement still independently requires at least 40.
- **STALLED**: the agent remains in probation, no lifecycle transition can currently be justified, and no new closed post-probation episode has appeared for at least 30 days.

`STALLED` triggers diagnostics, not a lifecycle judgment.

A stalled diagnostic should investigate at least:

- Risk Guard blocking;
- absence of strategy signals;
- market-regime opportunity scarcity;
- market-data health;
- runtime/execution health.

Research may be requested by the diagnostic workflow, but `STALLED` must never automatically produce `ACTIVE`, `RETIRED`, or `DEAD`.

No new evidence means no new statistical lifecycle judgment.

---

### 13. PROBATION -> ACTIVE

The transition uses the **latest 20 valid post-probation episodes**.

All conditions must be true:

1. At least 20 new post-probation episodes exist.
2. At least 14 calendar days have elapsed since `probation_started_at`.
   - This is an anti-flapping guard.
   - Calendar time is not counted as statistical evidence.
3. The 20-episode post-probation expectancy is:
   ```text
   expectancy_R >= +0.10R
   ```
4. The latest 10 episodes have positive expectancy:
   ```text
   recent_10_expectancy_R > 0R
   ```
5. Path recovery is material:
   ```text
   path_recovery_fraction >= 0.33
   ```
6. No DEAD condition is active.
7. The evaluation window is reliable and reproducible.

Edge has precedence over path. A high recovery fraction cannot return an agent to `ACTIVE` while expectancy remains below the recovery threshold.

On successful recovery:

- `lifecycle_state = ACTIVE`;
- the probation decision/history remains immutable;
- probation baseline fields remain available for historical analysis or are archived into the lifecycle decision record according to implementation design;
- they must not be silently rewritten as though probation never happened.

---

### 14. PROBATION -> RETIRED

Retirement is an evidence-based terminal strategy judgment.

The transition uses the **latest 40 valid post-probation episodes**, split into two non-overlapping consecutive 20-episode replication windows.

All conditions must be true:

1. At least 40 new post-probation episodes exist.
2. The 40-episode expectancy is:
   ```text
   expectancy_R <= -0.10R
   ```
3. Negative edge is replicated:
   ```text
   first_20_expectancy_R < 0R
   AND
   second_20_expectancy_R < 0R
   ```
4. The latest 10 episodes do not show material improvement:
   ```text
   recent_10_expectancy_R
   < full_40_expectancy_R + 0.10R
   ```
5. Path recovery remains insufficient:
   ```text
   path_recovery_fraction < 0.33
   ```
6. `probation_evidence_status = SUFFICIENT`.
7. The complete window has reliable data and runtime integrity.
8. Exact evaluation window IDs/timestamps, metrics, and policy version are persisted.

Regime data is stored as diagnostic evidence in v1 but is not a mandatory retirement gate. A future policy may add regime requirements only by versioning the policy.

A retired agent:

- may not open new positions;
- is terminal under the assigned lifecycle policy;
- keeps its complete genome, decisions, outcomes, and audit history;
- is not classified as DEAD.

Any open PAPER positions must be resolved through the normal controlled PAPER close path before retirement is finalized. Retirement must never be implemented as a raw database quantity deletion.

---

### 15. DEAD

DEAD is an absolute safety/capital state, not a statistical edge judgment.

#### 15.1 Capital-floor death

For a reliable equity snapshot:

```text
death_floor_usd =
  birth_capital_usd * 0.25
```

The agent becomes DEAD when:

```text
net_equity_usd <= death_floor_usd
```

This is deliberately based on immutable birth capital, not peak equity.

Example:

```text
birth capital: $100
peak equity:   $400
current net:   $100

peak drawdown: 75%
birth-capital loss: 0%

=> NOT DEAD
```

#### 15.2 Manual permanent death

The only other v1 death path is an explicit operator action:

```text
MANUAL_PERMANENT_KILL
```

A temporary operator pause/safety stop is not a death event.

#### 15.3 Death reasons

v1 reasons:

```text
CAPITAL_FLOOR_BREACH
MANUAL_PERMANENT_KILL
```

Infrastructure failures and data-integrity failures are explicitly excluded from `death_reason`.

#### 15.4 Death snapshot

A capital-floor death decision must snapshot at least:

```text
death_reason
birth_capital_usd
net_equity_usd
capital_floor_pct
calculated_death_floor_usd
policy_version
died_at
equity_reliability
```

`death_floor_usd` is derived at decision time. It must not be stored permanently as a competing agent-level source of truth.

A DEAD agent:

- opens no new trades;
- has open PAPER positions closed through the normal controlled close path;
- never returns to ACTIVE;
- preserves genome and full history.

---

### 16. Technical/data failures and execution halts

These conditions are not lifecycle judgments:

```text
TECHNICAL_FAILURE
DATA_INTEGRITY_FAILURE
MANUAL_SAFETY_STOP
```

They belong to an execution/evaluation halt mechanism, conceptually:

```text
execution_halted
execution_halt_reason
```

Effects:

- execution/evaluation is paused according to the safety subsystem;
- affected statistical evidence is marked unreliable;
- lifecycle state does not change merely because infrastructure failed.

If equity itself is unreliable because of a data-integrity failure, automatic `CAPITAL_FLOOR_BREACH` evaluation must not fire until a reliable equity state is restored.

---

### 17. Transition precedence

For an agent already in `PROBATION`, precedence is deterministic:

```text
1. reliable DEAD criterion satisfied
   -> DEAD

2. all RETIREMENT criteria satisfied
   -> RETIRED

3. all RECOVERY criteria satisfied
   -> ACTIVE

4. otherwise
   -> remain PROBATION
```

For an `ACTIVE` agent:

```text
1. reliable DEAD criterion satisfied
   -> DEAD

2. all ACTIVE -> PROBATION criteria satisfied
   -> PROBATION

3. otherwise
   -> remain ACTIVE
```

Path recovery never overrides insufficient edge recovery.

---

### 18. Reproduction is separate from lifecycle

The current reproduction threshold remains:

```text
net_equity_usd >= birth_capital_usd * 3.0
```

and the parent must still have enough free PAPER cash to fund the child according to the existing capital-transfer model.

Lifecycle v2 changes the semantics:

- `reproduce` is not a lifecycle state;
- reproduction is an eligibility/event decision;
- only `ACTIVE` agents may reproduce;
- `PROBATION`, `RETIRED`, and `DEAD` agents may not reproduce;
- an execution-halted agent may not reproduce while the halt is active;
- reproduction does not change the parent's lifecycle state;
- a child begins in `ACTIVE`;
- a child inherits the parent's `lifecycle_policy_version`;
- a child inherits the parent's birth-capital semantics through the existing clone model;
- genome mutation remains a separate strategy-evolution mechanism;
- a child inherits the parent's `last_name` (family) and draws a new
  `first_name`; names are presentation metadata only (see
  `docs/architecture.md`, "Human agent names").

This prevents a high-capital but currently suspect `PROBATION` agent from spawning children merely because it remains above the 300% birth-capital threshold.

**Gated reproduction (S2, 2026-10-27).** With
`LIFECYCLE_GATED_REPRODUCTION_ENABLED=true` an eligible agent does not
reproduce at all (result `reproduction_gated_awaiting_validation`, in the
legacy and the v1 path alike): a mutated child would trade at once without
validation and with mutated risk parameters. Default `false`, behaviour
unchanged; enabling it is the owner's decision (`docs/architecture.md`,
"Gated reproduction"). Status: on in production since 2026-10-27 15:30Z
(owner's decision).

**Pause by risk class (S2, 2026-10-27, v2).** With
`PAPER_RISK_CLASSES_ENABLED` an agent whose drawdown since its risk class
started reaches the class limit (LOW 15 %, NORMAL 25 %, HIGH 35 %) is closed
and paused by the colony (`status = 'paused'`, lifecycle state untouched, a
`lifecycle_decisions` row with `decision = pause` and no transition, policy
`risk-class-policy-v2`), and the strategy version it traded is marked
`failed_in_paper` for good (migration 118). The agent is not RETIRED: it can
trade again with a new validated strategy. See `docs/architecture.md`,
"Risk classes". With `PAPER_AUTONOMOUS_REPLACEMENT_ENABLED` (migration 119,
owner decision 2026-10-27) the colony gives it that strategy itself on a
later cycle (`status` back to `active`, a `lifecycle_decisions` row
`decision = resume`, no transition, start in LOW) or records that it waits
(`agent_strategy_replacements`); see "Autonomous replacement" there. A
RETIRED agent and an agent paused by the operator are never resumed by it.

---

### 19. Challenger separation

Lifecycle and Challenger remain separate systems.

An agent may be:

```text
lifecycle_state = PROBATION
challenger_status = PAPER_SHADOW
```

without either state overwriting the other.

Lifecycle may emit a research/challenger request as an auditable side effect, but:

- Lifecycle does not directly promote challengers;
- Challenger status is not duplicated into lifecycle state;
- Promotion Gate v2 owns Champion-registry promotion and remains separate from Lifecycle;
- a promoted Champion still has no automatic PAPER execution authority, and any incumbent retirement/activation must occur through an explicit, auditable policy path.

---

### 20. Risk Guard dependency and activation blocker

Lifecycle v1 requires new post-probation trades to evaluate recovery or retirement.

The default legacy PAPER assignment still uses the per-genome hard `max_drawdown_pct` entry guard. The recovery-compatible `risk-guard-recovery-v1` implementation now exists as an opt-in policy (see [Part 2](#part-2--risk-guard-recovery-policy-v1)), but existing agents remain on legacy semantics until explicitly migrated.

Therefore:

> **Lifecycle Policy v1 MUST NOT be activated unless the same agent is explicitly assigned the compatible `risk-guard-recovery-v1` policy.**

The paired migration is the activation boundary. Deploying the code/schema alone must not change an existing agent's lifecycle or Risk Guard semantics.

This specification does not modify Risk Guard, realtime execution, SL/TP, max-hold, or LIVE behavior.

---

### 21. Evidence reliability

Statistical lifecycle transitions require reliable evidence.

At minimum, an evaluation is blocked when required data is missing or known unreliable, including cases such as:

- missing/invalid entry risk plan needed for R;
- missing/invalid execution fills;
- inconsistent episode reconstruction;
- missing cost data required by the declared v1 cost scope;
- known market-data corruption affecting the evaluated episode;
- runtime faults known to have altered execution semantics.

The decision snapshot must record the reliability status and, when blocked, the reason.

A blocked evaluation preserves the existing lifecycle state.

DEAD via manual permanent kill does not require statistical evidence. Automatic capital-floor death requires reliable equity/accounting data.

---

### 22. Metrics that are diagnostic in v1

The following may be stored and displayed but are not independent voting criteria in v1:

- mean R beyond its use through expectancy;
- profit factor;
- win rate;
- regime consistency;
- MFE/MAE distributions;
- loss streak length;
- time-under-water diagnostics;
- symbol-level breakdown.

This prevents correlated PnL-derived metrics from being counted as if they were independent evidence.

Future use of these metrics as transition gates requires a new policy version.

---

### 23. Policy migration invariants

For an explicit `v1 -> v2` migration:

```text
agent.lifecycle_policy_version
  changes only after an explicit approved migration

old lifecycle decisions
  retain lifecycle-policy-v1

new lifecycle decisions
  use lifecycle-policy-v2

migration audit
  records from/to/operator/reason/time
```

For v1:

- migration while `PROBATION` is deferred;
- probation baseline fields are not reinterpreted under another policy;
- no evaluation window crosses policy versions;
- no historical decision is recalculated merely because a newer policy exists.

---

### 24. Implementation and rollout status

Repository implementation is complete for the opt-in v1 path:

- versioned lifecycle/risk assignment and append-only migration audit;
- deterministic lifecycle evaluation and transition persistence;
- reproduction separation and policy inheritance;
- compatible `risk-guard-recovery-v1` sizing/recovery behavior;
- per-entry audit persistence;
- focused lifecycle, repository, wiring and Risk Guard regression coverage.

Completed implementation work is not tracked as backlog here.

Operational rollout remains separate and intentionally pending:

1. explicit approval to migrate selected legacy PAPER agents;
2. paired `lifecycle-policy-v1` + `risk-guard-recovery-v1` migration on the production PAPER database;
3. bounded VPS canary proving PROBATION, recovery and reactivation behavior with real forward episodes;
4. accept recovery/reactivation observability before broader rollout.

No rollout step may silently recapitalize an agent, rewrite historical decisions, alter LIVE execution, or make Lifecycle responsible for Challenger promotion.

---

### 25. Regression coverage

The policy boundary is covered by focused tests in:

- `backend/tests/test_lifecycle_v2.py`
- `backend/tests/test_lifecycle_v2_repository.py`
- `backend/tests/test_lifecycle_v2_schema.py`
- `backend/tests/test_colony_lifecycle_wiring.py`
- `backend/tests/test_risk_recovery_policy.py`
- `backend/tests/test_risk_audit_persistence.py`

These tests are regression requirements, not unfinished implementation tasks. Semantic changes to lifecycle thresholds, precedence, recovery sizing or migration invariants require a new/versioned policy decision rather than silent edits to v1.

---

### 26. Frozen v1 summary

```text
ACTIVE -> PROBATION
  latest 20 completed episodes
  expectancy < 0R
  current peak drawdown >= 15%
  latest 10 do not improve by >= +0.10R
  reliable data

PROBATION -> ACTIVE
  latest 20 new post-probation episodes
  >= 14 days in probation
  expectancy >= +0.10R
  latest 10 expectancy > 0R
  path recovery >= 33%
  reliable data

PROBATION -> RETIRED
  latest 40 new post-probation episodes
  expectancy <= -0.10R
  first 20 < 0R
  second 20 < 0R
  latest 10 do not improve by >= +0.10R
  path recovery < 33%
  reliable data

STALLED
  no automatic lifecycle judgment
  diagnostics after 30 days without a new closed post-probation episode

DEAD
  reliable net equity <= 25% of immutable birth capital
  OR explicit MANUAL_PERMANENT_KILL

REPRODUCTION
  separate event
  ACTIVE only
  >= 300% of birth capital
  enough free paper cash
  child inherits parent's lifecycle policy

POLICY VERSION
  immutable unless explicit audited migration
  existing pre-v1 agents remain legacy-lifecycle-v0 until explicitly migrated
```

This document freezes the policy design. Any semantic change to these rules requires an explicit specification change and, once v1 is active, a new lifecycle policy version.

---

## Part 2 — Risk Guard Recovery Policy v1

Policy identifier: `risk-guard-recovery-v1`

This document is the normative specification for recovery-compatible PAPER entry sizing required by `lifecycle-policy-v1` (see [Part 1](#part-1--agent-lifecycle-policy-v1)).

The default PAPER runtime still uses the legacy hard genome-controlled `max_drawdown_pct` BUY rejection. The recovery-aware implementation is opt-in through `risk_policy_version`; existing agents remain on `legacy-risk-v0` until a later explicit compatible Lifecycle/Risk Guard migration activates `risk-guard-recovery-v1`.

---

### 1. Purpose

Lifecycle v2 requires agents in `PROBATION` to collect new completed PAPER episodes so they can produce evidence for either:

- `PROBATION -> ACTIVE`; or
- `PROBATION -> RETIRED`.

A Risk Guard that blocks all new BUY entries at moderate peak drawdown makes that impossible.

Risk Guard Recovery Policy v1 therefore establishes this principle:

> Drawdown reduces risk, but does not itself judge the strategy. PROBATION reduces risk while preserving the ability to collect evidence.

Lifecycle and Risk Guard remain separate authorities:

| Concern | Authority |
| --- | --- |
| Strategy quality | Lifecycle |
| Absolute capital catastrophe | Lifecycle DEAD |
| Entry sizing / per-trade risk | Risk Guard |
| Temporary execution safety | Execution halt / Risk Guard gates |
| Challenger promotion | Challenger system |

---

### 2. Scope

This policy changes only the sizing semantics associated with:

- lifecycle state;
- peak-to-current drawdown;
- reactivation ramp;
- Claude Critic high-risk sizing reduction.

It does **not** remove or weaken existing independent Risk Guard gates such as:

- `critic_block_entry`;
- event-risk rejection;
- confidence threshold;
- trade cooldown;
- colony daily-loss guard;
- colony total-exposure guard;
- available cash;
- maximum position capacity;
- stop-loss validity;
- minimum notional;
- no-equity / invalid-state protection.

Those gates may still reject an individual BUY.

The statement that PROBATION "may trade" means only that lifecycle/drawdown policy must not permanently deadlock the agent. It does not create a right to bypass ordinary Risk Guard safety checks.

---

### 3. Policy authority vs genome authority

The legacy genome field:

```text
max_drawdown_pct
```

must remain readable for backward compatibility and historical analysis, but under `risk-guard-recovery-v1` it is **not a safety authority**.

Reasons:

- it is strategy genome data;
- it is mutable by the evolutionary mutation engine;
- the current mutation range permits materially different drawdown tolerances;
- an evolving strategy must not be able to evolve away the platform's safety controls.

Under this policy:

```text
legacy max_drawdown_pct
  -> retained as historical/genome data
  -> ignored for recovery-policy sizing authority
  -> no longer causes max_drawdown_guard hard rejection

drawdown sizing thresholds
  -> owned by risk-guard-recovery-v1
  -> versioned policy parameters
  -> not mutated with the genome
```

Any future semantic change requires a new Risk Guard policy version.

---

### 4. Drawdown definition

Peak drawdown remains:

```text
peak_drawdown_pct =
  max(
    0,
    (peak_net_equity_usd - net_equity_usd)
    / peak_net_equity_usd
  )
```

This is a sizing input only.

It is **not** the DEAD rule.

A high peak drawdown can occur after large historical gains without loss of original birth capital.

Example:

```text
birth capital = $100
peak net      = $400
current net   = $100

peak drawdown = 75%
birth-capital loss = 0%

=> drawdown sizing cap applies
=> NOT DEAD
```

The DEAD rule remains owned by Lifecycle Policy v1:

```text
reliable net_equity_usd <= birth_capital_usd * 0.25
```

---

### 5. Drawdown sizing caps

Risk Guard Recovery Policy v1 owns these peak-drawdown caps:

| Peak drawdown | Drawdown cap |
| ---: | ---: |
| `< 10%` | `1.00x` |
| `>= 10% and < 15%` | `0.75x` |
| `>= 15% and < 25%` | `0.50x` |
| `>= 25%` | `0.25x` |

Peak drawdown alone never creates a `0.00x` cap.

The last band remains `0.25x` even at very high peak drawdown unless another independent authority blocks the entry or Lifecycle declares the agent DEAD.

This avoids the recovery deadlock where an agent is expected to produce new evidence but is forbidden from taking any new trades.

---

### 6. Lifecycle sizing caps

Lifecycle contributes a separate sizing cap:

| Lifecycle state | Lifecycle cap |
| --- | ---: |
| `ACTIVE` | `1.00x` |
| `PROBATION` | `0.25x` |
| `RETIRED` | `0.00x` |
| `DEAD` | `0.00x` |

Only `ACTIVE` and `PROBATION` are eligible for normal new BUY evaluation.

`RETIRED` and `DEAD` may still execute controlled risk-reducing exits according to their lifecycle close paths.

A transition `ACTIVE -> PROBATION` does not force-close existing positions. Existing SL/TP/max-hold semantics continue unchanged. New BUY and scale-in entries use the PROBATION cap.

---

### 7. Reactivation ramp

`REACTIVATED` is **not** a lifecycle state.

When Lifecycle transitions:

```text
PROBATION -> ACTIVE
```

the agent becomes lifecycle `ACTIVE` immediately, but Risk Guard starts a separate reactivation ramp.

Persist conceptually:

```text
reactivated_at
reactivation_start_completed_episode_count
reactivation_stage
```

Stages:

| New completed post-reactivation episodes | Reactivation cap |
| ---: | ---: |
| `0-9` | `0.50x` |
| `10-19` | `0.75x` |
| `>= 20` | `1.00x` |

A post-reactivation episode counts only when:

```text
episode.opened_at >= reactivated_at
```

This prevents an episode whose risk was initiated before reactivation from advancing the ramp.

After 20 qualifying completed episodes, the reactivation cap becomes `1.00x` and normal ACTIVE sizing applies.

Re-entry into PROBATION cancels any unfinished reactivation ramp. A later recovery begins a fresh ramp from stage 1.

---

### 8. Critic sizing cap

Existing Claude Critic semantics remain:

```text
critic risk level != high
  -> critic cap = 1.00x

critic risk level == high
  -> critic cap = configured high-risk multiplier
     default 0.50x
```

`critic_block_entry=true` remains an independent hard veto and is not converted into a sizing cap.

The configured Critic multiplier is clamped to `[0, 1]`.

---

### 9. Cap composition

Sizing reductions are **caps**, not multiplicative penalties.

The effective sizing multiplier is:

```text
effective_sizing_multiplier =
  min(
    lifecycle_cap,
    drawdown_cap,
    reactivation_cap,
    critic_cap
  )
```

Inactive dimensions contribute `1.00x`.

Example:

```text
lifecycle = PROBATION -> 0.25
drawdown  = 18%       -> 0.50
reactivation          -> 1.00
critic high           -> 0.50

effective = min(0.25, 0.50, 1.00, 0.50)
          = 0.25x
```

The caps must never be multiplied:

```text
WRONG:
0.25 * 0.50 * 0.50 = 0.0625x
```

The most restrictive applicable cap wins.

---

### 10. Base notional

The pre-policy base notional keeps the current Risk Guard semantics:

```text
remaining_position_capacity_usd =
  max_position_notional_usd
  - existing_position_notional_usd

risk_budget_usd =
  net_equity_usd
  * risk_per_trade_pct

risk_based_notional_usd =
  risk_budget_usd
  / stop_loss_pct

entry_cash_capacity_usd =
  fee-adjusted available cash
  * entry_cash_pct

base_notional_usd =
  min(
    remaining_position_capacity_usd,
    risk_based_notional_usd,
    entry_cash_capacity_usd
  )
```

Then:

```text
approved_notional_before_minimum_checks_usd =
  base_notional_usd
  * effective_sizing_multiplier
```

Existing minimum-notional and colony-exposure checks continue afterward unless the implementation review establishes a more precise ordering required to preserve legacy semantics. Any ordering change must be explicit and tested.

---

### 11. Base-notional bottleneck audit

Every approved or capacity-rejected entry evaluation must record the complete base-notional breakdown:

```text
remaining_position_capacity_usd
risk_based_notional_usd
entry_cash_capacity_usd
base_notional_usd
base_notional_bottleneck
```

Allowed bottleneck values:

```text
POSITION_CAPACITY
RISK_BASED_NOTIONAL
ENTRY_CASH_CAPACITY
MULTIPLE_EQUAL_LIMITS
NONE
```

Tie semantics are deterministic:

- if exactly one component equals the minimum, record its corresponding bottleneck;
- if two or more components are equal minima, record `MULTIPLE_EQUAL_LIMITS`;
- `NONE` is allowed only when a base notional was not meaningfully computed because an earlier independent hard gate rejected the entry.

This prevents future analysis from knowing only that `base_notional_usd = 80` while having no idea why.

---

### 12. Per-entry decision audit

The source of truth for recovery sizing is each Risk Guard entry evaluation, not the completed trade episode.

For every BUY/scale-in risk evaluation that reaches sizing calculation, persist in the Risk Guard snapshot at least:

```text
risk_policy_version
lifecycle_policy_version
lifecycle_state
reactivation_stage
peak_drawdown_pct

remaining_position_capacity_usd
risk_based_notional_usd
entry_cash_capacity_usd
base_notional_usd
base_notional_bottleneck

lifecycle_cap
drawdown_cap
reactivation_cap
critic_cap
effective_sizing_multiplier

approved_notional_usd
```

The snapshot must also preserve the existing relevant Risk Guard context needed to reproduce the decision.

Example:

```json
{
  "risk_policy_version": "risk-guard-recovery-v1",
  "lifecycle_policy_version": "lifecycle-policy-v1",
  "lifecycle_state": "PROBATION",
  "reactivation_stage": null,
  "peak_drawdown_pct": 0.18,
  "remaining_position_capacity_usd": 120,
  "risk_based_notional_usd": 80,
  "entry_cash_capacity_usd": 200,
  "base_notional_usd": 80,
  "base_notional_bottleneck": "RISK_BASED_NOTIONAL",
  "lifecycle_cap": 0.25,
  "drawdown_cap": 0.50,
  "reactivation_cap": 1.00,
  "critic_cap": 1.00,
  "effective_sizing_multiplier": 0.25,
  "approved_notional_usd": 20
}
```

---

### 13. Episode-level learning diagnostics

A completed `trade_learning_outcomes` episode can contain multiple BUY/scale-in entry decisions with different caps.

Therefore the episode row must not be treated as the source of truth for one single entry multiplier.

Lifecycle/Learning may persist or derive episode diagnostics such as:

```text
entry_lifecycle_states
min_entry_sizing_multiplier
max_entry_sizing_multiplier
notional_weighted_avg_entry_sizing_multiplier
entry_risk_policy_versions
```

If a singular convenience field such as `entry_lifecycle_state` is exposed, it must have documented semantics, for example the lifecycle state of the first entry. It must not obscure mixed-state or mixed-policy episodes.

The authoritative evidence remains the entry-decision Risk Guard snapshots.

---

### 14. Existing positions and transitions

#### ACTIVE -> PROBATION

- existing open positions are not force-closed merely because lifecycle enters PROBATION;
- existing stop loss, take profit, realtime protective execution, and maximum-hold behavior continue;
- new BUY and scale-in evaluations use the PROBATION cap.

#### PROBATION -> ACTIVE

- existing positions continue normally;
- new entries use the reactivation ramp cap;
- the ramp does not retroactively resize existing positions.

#### -> RETIRED / DEAD

- no new BUY/scale-in;
- open positions are resolved through the controlled lifecycle close path;
- Risk Guard must continue to allow required risk-reducing forced exits.

---

### 15. Persistent entry blocks vs per-entry vetoes

Under this policy, the following lifecycle conditions create persistent no-new-entry behavior:

```text
RETIRED
DEAD
execution_halted
```

Peak drawdown by itself does not.

However, existing independent Risk Guard checks may still veto individual entries, including:

```text
critic_block_entry
event_risk_guard
confidence_below_threshold
trade_cooldown
colony_daily_loss_guard
colony_total_exposure_guard
insufficient_risk_capacity
minimum-notional failure
invalid stop/risk plan
```

Exception: the Agent #1 autonomous trader (`docs/agent1-autonomous-trader.md`,
default off) is not vetoed by `critic_block_entry` or `event_risk_guard`
(shared AI/News inputs). She instead has the fixed
`agent1-autonomous-risk-policy-v1` vetoes `autonomous_policy_genome_violation`
and `autonomous_policy_drawdown_pause` (10 % from peak); every lifecycle and
recovery cap above still applies to her.

This distinction is essential:

> Recovery-compatible does not mean safety checks are bypassed.

---

### 16. Minimum-notional behavior

If the effective cap reduces an otherwise valid entry below `min_notional_usd`, that entry is rejected.

This is not considered a lifecycle deadlock by itself.

The audit snapshot must preserve:

```text
base_notional_usd
effective_sizing_multiplier
post_cap_notional_usd
min_notional_usd
rejection_reason
```

If a PROBATION agent is repeatedly unable to trade only because its 0.25x cap pushes valid entries below exchange/system minimum notional, that condition must surface through STALLED diagnostics. It must not silently cause RETIRED or DEAD.

A future policy may define a special minimum-evidence sizing floor only if justified by data. v1 does not.

---

### 17. Policy parameters

```json
{
  "policy_version": "risk-guard-recovery-v1",
  "drawdown_caps": [
    {"min_pct": 0.00, "max_pct_exclusive": 0.10, "cap": 1.00},
    {"min_pct": 0.10, "max_pct_exclusive": 0.15, "cap": 0.75},
    {"min_pct": 0.15, "max_pct_exclusive": 0.25, "cap": 0.50},
    {"min_pct": 0.25, "max_pct_exclusive": null, "cap": 0.25}
  ],
  "lifecycle_caps": {
    "ACTIVE": 1.00,
    "PROBATION": 0.25,
    "RETIRED": 0.00,
    "DEAD": 0.00
  },
  "reactivation": {
    "first_stage_completed_episodes": 10,
    "first_stage_cap": 0.50,
    "second_stage_completed_episodes": 10,
    "second_stage_cap": 0.75,
    "completed_cap": 1.00
  },
  "critic": {
    "high_risk_default_cap": 0.50
  },
  "composition": "minimum_cap_wins"
}
```

These are policy-owned values, not genome mutation targets.

---

### 18. Policy versioning

An agent evaluated under Lifecycle Policy v1 must have a Risk Guard policy assignment compatible with it before Lifecycle v1 can be activated.

Conceptually persist:

```text
risk_policy_version
```

Risk-policy changes must be explicit and auditable.

Historical Risk Guard snapshots keep the policy version actually used.

Deploying a new Risk Guard policy must not rewrite old risk evaluations.

Existing agents may continue legacy Risk Guard semantics until explicitly migrated/activated together with the compatible Lifecycle policy.

---

### 19. Interaction with Lifecycle Policy v1

`lifecycle-policy-v1` requires:

- 20 new post-probation completed episodes for recovery evaluation;
- 40 new post-probation completed episodes for retirement evaluation.

Therefore:

> Lifecycle Policy v1 MUST NOT be activated for an agent unless that agent is also using a recovery-compatible Risk Guard policy.

For the first rollout, the supported pairing is:

```text
lifecycle-policy-v1
+
risk-guard-recovery-v1
```

A legacy agent using the old hard genome `max_drawdown_pct` guard remains `legacy-lifecycle-v0` unless explicitly migrated.

---

### 20. Required implementation behavior

Implementation must preserve these invariants:

1. `max_drawdown_pct` no longer hard-rejects BUY under this policy.
2. Genome mutation cannot alter the policy drawdown caps.
3. Peak drawdown never yields a `0.00x` sizing cap by itself.
4. PROBATION contributes a `0.25x` cap but remains eligible for BUY evaluation.
5. Caps are composed with `min(...)`, never multiplied.
6. Existing Critic block semantics remain hard vetoes.
7. Risk-reducing SELL/CLOSE behavior remains available.
8. Existing positions are not retroactively resized.
9. RETIRED/DEAD cannot open new BUY positions.
10. Reactivation ramp is separate from lifecycle state.
11. Every entry sizing decision is auditable.
12. Base-notional bottleneck is explicit.

---

### 21. Regression coverage

Risk Guard Recovery v1 is implemented and covered by the same focused lifecycle/risk regression suite referenced in Part 1. Coverage includes drawdown caps, PROBATION sizing, reactivation stages, Critic composition, terminal-state blocking, base-notional bottlenecks, minimum-notional behavior, audit persistence and exit preservation.

This is verification coverage, not remaining build work.

---

### 22. Activation gate

Risk Guard Recovery Policy v1 and Lifecycle Policy v1 are implemented as an opt-in compatible pair. They must not silently alter existing legacy agents.

Repository-side prerequisites are complete:

- `risk-guard-recovery-v1` implementation;
- `lifecycle-policy-v1` implementation;
- explicit paired policy-assignment/migration path;
- focused lifecycle/Risk Guard tests;
- per-entry recovery audit snapshots;
- staged-entry/base-notional audit coverage;
- min-notional and Critic-high composition coverage;
- colony daily-loss and total-exposure guard coverage.

Only operational rollout remains:

1. explicit approval to migrate selected legacy agents;
2. paired lifecycle/risk migration on the production PAPER database;
3. VPS canary proving PROBATION can collect new episodes safely;
4. recovery/reactivation observability accepted before broader rollout.

No VPS service restart or agent migration is implied merely by this specification.

---

### 23. Frozen v1 summary

```text
GENOME max_drawdown_pct
  retained
  not safety authority under v1

PEAK DRAWDOWN CAPS
  <10%     -> 1.00x
  10-15%   -> 0.75x
  15-25%   -> 0.50x
  >=25%    -> 0.25x
  never 0x by itself

LIFECYCLE CAPS
  ACTIVE    -> 1.00x
  PROBATION -> 0.25x
  RETIRED   -> 0.00x
  DEAD      -> 0.00x

REACTIVATION RAMP
  ACTIVE after probation
  first 10 new completed episodes -> max 0.50x
  next 10                        -> max 0.75x
  thereafter                     -> 1.00x

CRITIC
  high risk -> default cap 0.50x
  block_entry remains hard veto

COMPOSITION
  effective cap = minimum applicable cap
  never multiply caps

BASE NOTIONAL
  min(position capacity, risk-based notional, entry-cash capacity)
  bottleneck recorded explicitly

AUDIT SOURCE OF TRUTH
  per Risk Guard entry decision

EPISODE DIAGNOSTICS
  derived from entry-decision audits

EXISTING POSITIONS
  not force-closed on ACTIVE -> PROBATION

ACTIVATION
  Lifecycle v1 requires recovery-compatible Risk Guard
```

This document freezes the Risk Guard Recovery Policy v1 design. Any semantic change after activation requires a new policy version.
