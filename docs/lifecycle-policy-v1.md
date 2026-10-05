# Lifecycle Policy v1

Status: **SPECIFICATION FROZEN — IMPLEMENTATION AVAILABLE AS OPT-IN, NOT ACTIVATED**

Policy identifier: `lifecycle-policy-v1`

This document is the normative specification for TradingCenter Agent Lifecycle v2. It defines lifecycle semantics, evidence windows, deterministic metrics, transition precedence, policy versioning, reproduction interaction, audit requirements, and rollout constraints.

The default PAPER runtime still uses the legacy lifecycle assignment. The Lifecycle v2 implementation is opt-in through `lifecycle_policy_version`; existing agents remain `legacy-lifecycle-v0` and `legacy-risk-v0` until an explicit audited migration assigns the compatible `lifecycle-policy-v1` + `risk-guard-recovery-v1` pair.

---

## 1. Scope and authority boundaries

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

## 2. Lifecycle states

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

## 3. Existing operational status is not the lifecycle source of truth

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

## 4. Policy versioning

### 4.1 Assignment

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

### 4.2 Existing agents at Lifecycle v1 rollout

Agents that predate lifecycle policy versioning must **not** be silently enrolled into v1.

They must be treated as:

```text
legacy-lifecycle-v0
```

until an explicit operator migration is performed.

This prevents existing PAPER agents from suddenly being judged by new lifecycle rules merely because code was deployed.

### 4.3 Explicit migration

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

## 5. Lifecycle decision audit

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

## 6. Evaluation unit: completed PAPER episode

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

## 7. R normalization

Lifecycle comparisons use R so agents with different capital and position sizing can be compared on a common risk-normalized basis.

### 7.1 Episode planned risk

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

### 7.2 Episode lifecycle PnL

For v1, lifecycle PnL is based on the completed episode's economically adjusted PAPER result:

- realized execution PnL;
- exchange fees;
- realized slippage;
- entry-cycle AI cost already attributed by the Learning Engine.

The exact cost scope must be stored in the lifecycle snapshot. v1 must not falsely label entry-cycle-only AI attribution as full operating-cost attribution.

If later versions add reliably attributable data/funding/other costs per episode, that requires a new policy version or an explicitly compatible metric version.

### 7.3 Episode R

```text
episode_R =
  lifecycle_episode_pnl_usd
  / episode_planned_risk_usd
```

R is undefined if planned risk is missing, zero, or invalid.

### 7.4 No silent exclusion

Lifecycle evaluation windows are selected from the latest completed episodes first.

If any episode inside the selected window lacks the data required to calculate a trustworthy R value, the window is **blocked**. The implementation must not silently skip incomplete episodes and replace them with older complete episodes, because that would introduce selection bias.

A blocked statistical window cannot trigger:

- `ACTIVE -> PROBATION`;
- `PROBATION -> ACTIVE`;
- `PROBATION -> RETIRED`.

It may still be logged diagnostically.

---

## 8. Metric definitions

### 8.1 Expectancy in R

For an evaluation window containing `N` episode R values:

```text
expectancy_R =
  sum(episode_R) / N
```

### 8.2 Current peak drawdown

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

### 8.3 Material expectancy improvement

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

### 8.4 Probation path recovery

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

## 9. Lifecycle Policy v1 parameters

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

## 10. ACTIVE -> PROBATION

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

## 11. Post-probation evidence

A post-probation episode counts as new evidence only when:

```text
episode.opened_at >= probation_started_at
```

An episode opened before probation but closed after probation does not count toward the 20/40 new-trade requirements, because part of its risk exposure predates the probation baseline.

The implementation must track the number of post-probation completed episodes explicitly or derive it reproducibly from immutable outcomes.

---

## 12. Probation evidence status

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

## 13. PROBATION -> ACTIVE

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

## 14. PROBATION -> RETIRED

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

## 15. DEAD

DEAD is an absolute safety/capital state, not a statistical edge judgment.

### 15.1 Capital-floor death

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

### 15.2 Manual permanent death

The only other v1 death path is an explicit operator action:

```text
MANUAL_PERMANENT_KILL
```

A temporary operator pause/safety stop is not a death event.

### 15.3 Death reasons

v1 reasons:

```text
CAPITAL_FLOOR_BREACH
MANUAL_PERMANENT_KILL
```

Infrastructure failures and data-integrity failures are explicitly excluded from `death_reason`.

### 15.4 Death snapshot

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

## 16. Technical/data failures and execution halts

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

## 17. Transition precedence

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

## 18. Reproduction is separate from lifecycle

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
- genome mutation remains a separate strategy-evolution mechanism.

This prevents a high-capital but currently suspect `PROBATION` agent from spawning children merely because it remains above the 300% birth-capital threshold.

---

## 19. Challenger separation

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

## 20. Risk Guard dependency and activation blocker

Lifecycle v1 requires new post-probation trades to evaluate recovery or retirement.

The default legacy PAPER assignment still uses the per-genome hard `max_drawdown_pct` entry guard. The recovery-compatible `risk-guard-recovery-v1` implementation now exists as an opt-in policy, but existing agents remain on legacy semantics until explicitly migrated.

Therefore:

> **Lifecycle Policy v1 MUST NOT be activated unless the same agent is explicitly assigned the compatible `risk-guard-recovery-v1` policy.**

The paired migration is the activation boundary. Deploying the code/schema alone must not change an existing agent's lifecycle or Risk Guard semantics.

This specification does not modify Risk Guard, realtime execution, SL/TP, max-hold, or LIVE behavior.

---

## 21. Evidence reliability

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

## 22. Metrics that are diagnostic in v1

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

## 23. Policy migration invariants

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

## 24. Implementation and rollout status

Repository implementation is complete for the opt-in v1 path:

1. The frozen specification and recovery-compatible Risk Guard policy exist.
2. Database migrations add versioned lifecycle/risk assignment, audit state and clone inheritance without auto-migrating legacy agents.
3. Deterministic lifecycle evaluation, transition persistence, reproduction separation and explicit paired migration are implemented.
4. Focused lifecycle, repository, wiring and recovery-Risk-Guard tests cover the policy boundaries.

Operational activation is still separate:

5. Existing `legacy-lifecycle-v0` / `legacy-risk-v0` agents remain unchanged.
6. Explicitly migrate the compatible policy pair only after production PAPER observability is accepted.
7. Verify probation entry/recovery behavior on the VPS before broad activation.

No rollout step may silently recapitalize an agent, rewrite historical decisions, alter LIVE execution, or make Lifecycle responsible for Challenger promotion.

---

## 25. Required test matrix

The implementation PR must include focused tests covering at least:

- ACTIVE remains ACTIVE with fewer than 20 episodes;
- incomplete R data blocks a statistical transition rather than silently skipping episodes;
- ACTIVE -> PROBATION at the exact v1 boundaries;
- material improvement prevents probation;
- probation baseline captures exact episode window and equity state;
- pre-probation-opened episodes do not count as new probation evidence;
- PROBATION remains PROBATION with insufficient new evidence;
- STALLED triggers diagnostics only;
- PROBATION -> ACTIVE requires all edge/persistence/path requirements;
- high path recovery with insufficient expectancy cannot return ACTIVE;
- PROBATION -> RETIRED requires 40 new episodes;
- both non-overlapping 20-episode windows must independently be negative;
- recent material improvement prevents retirement;
- unreliable data prevents retirement;
- DEAD at exactly 25% of birth capital with reliable equity;
- a 75% peak drawdown that leaves net equity at 100% of birth capital does not cause DEAD;
- technical/data failure does not change lifecycle state;
- manual safety stop does not cause DEAD;
- explicit permanent kill causes DEAD;
- DEAD precedence is above RETIRED/ACTIVE;
- RETIRED precedence is above recovery when criteria could otherwise conflict;
- only ACTIVE agents may reproduce;
- child inherits parent lifecycle policy version;
- new seed gets current default policy;
- legacy agent does not auto-upgrade;
- explicit migration is audit-logged;
- migration during PROBATION is rejected/deferred;
- historical lifecycle decisions retain their original policy version.

---

## 26. Frozen v1 summary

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
