# Risk Guard Recovery Policy v1

Status: **SPECIFICATION FROZEN — IMPLEMENTATION AVAILABLE AS OPT-IN, NOT ACTIVATED**

Policy identifier: `risk-guard-recovery-v1`

This document is the normative specification for recovery-compatible PAPER entry sizing required by `lifecycle-policy-v1`.

The default PAPER runtime still uses the legacy hard genome-controlled `max_drawdown_pct` BUY rejection. The recovery-aware implementation is opt-in through `risk_policy_version`; existing agents remain on `legacy-risk-v0` until a later explicit compatible Lifecycle/Risk Guard migration activates `risk-guard-recovery-v1`.

---

## 1. Purpose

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

## 2. Scope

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

## 3. Policy authority vs genome authority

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

## 4. Drawdown definition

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

## 5. Drawdown sizing caps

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

## 6. Lifecycle sizing caps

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

## 7. Reactivation ramp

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

## 8. Critic sizing cap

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

## 9. Cap composition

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

## 10. Base notional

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

## 11. Base-notional bottleneck audit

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

## 12. Per-entry decision audit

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

## 13. Episode-level learning diagnostics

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

## 14. Existing positions and transitions

### ACTIVE -> PROBATION

- existing open positions are not force-closed merely because lifecycle enters PROBATION;
- existing stop loss, take profit, realtime protective execution, and maximum-hold behavior continue;
- new BUY and scale-in evaluations use the PROBATION cap.

### PROBATION -> ACTIVE

- existing positions continue normally;
- new entries use the reactivation ramp cap;
- the ramp does not retroactively resize existing positions.

### -> RETIRED / DEAD

- no new BUY/scale-in;
- open positions are resolved through the controlled lifecycle close path;
- Risk Guard must continue to allow required risk-reducing forced exits.

---

## 15. Persistent entry blocks vs per-entry vetoes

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

This distinction is essential:

> Recovery-compatible does not mean safety checks are bypassed.

---

## 16. Minimum-notional behavior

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

## 17. Policy parameters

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

## 18. Policy versioning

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

## 19. Interaction with Lifecycle Policy v1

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

## 20. Required implementation behavior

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

## 21. Required test matrix before activation

Implementation tests must cover at least:

- ACTIVE drawdown below 10% -> `1.00x`;
- exact 10% drawdown -> `0.75x`;
- exact 15% drawdown -> `0.50x`;
- exact 25% drawdown -> `0.25x`;
- extreme peak drawdown still yields `0.25x`, not automatic block, when not DEAD;
- PROBATION + low drawdown -> `0.25x`;
- PROBATION + 18% drawdown -> `0.25x`;
- PROBATION + Critic high -> `0.25x`, not `0.125x`;
- ACTIVE + Critic high + 18% drawdown -> `0.50x`;
- `critic_block_entry=true` still rejects;
- event-risk rejection still rejects;
- confidence rejection still rejects;
- cooldown still rejects;
- colony daily-loss guard still rejects;
- colony total-exposure guard still rejects;
- staged entry / scale-in uses current per-entry caps independently;
- existing position is not force-closed by ACTIVE -> PROBATION;
- RETIRED rejects new BUY but controlled close remains allowed;
- DEAD rejects new BUY but controlled close remains allowed;
- reactivation episodes 0-9 -> `0.50x` maximum;
- reactivation episodes 10-19 -> `0.75x` maximum;
- reactivation episode 20+ -> no reactivation reduction;
- re-entry into PROBATION resets/cancels the reactivation ramp;
- `max_drawdown_pct` genome mutation does not alter policy caps;
- base-notional bottleneck reports POSITION_CAPACITY correctly;
- base-notional bottleneck reports RISK_BASED_NOTIONAL correctly;
- base-notional bottleneck reports ENTRY_CASH_CAPACITY correctly;
- equal minimum components report MULTIPLE_EQUAL_LIMITS;
- effective cap below min notional rejects with complete audit snapshot;
- Risk Guard snapshot records all cap inputs and the winning effective cap;
- high drawdown with birth capital intact does not invoke DEAD behavior;
- a real PROBATION context can complete an approved BUY when all independent gates pass.

The final integration test is an activation gate, not a substitute for this specification.

---

## 22. Activation gate

Risk Guard Recovery Policy v1 and Lifecycle Policy v1 are implemented as an opt-in compatible pair. They must not silently alter existing legacy agents.

Repository-side activation prerequisites are now present:

```text
[x] risk-guard-recovery-v1 implementation
[x] lifecycle-policy-v1 implementation
[x] explicit compatible policy-assignment/migration path
[x] focused Risk Guard/lifecycle tests
[x] per-entry recovery audit snapshot
[x] staged-entry/base-notional audit coverage
[x] min-notional and Critic-high composition coverage
[x] colony daily-loss/total-exposure guard coverage
```

Operational activation remains intentionally pending:

```text
[ ] explicit approval to migrate existing legacy agents
[ ] paired lifecycle/risk migration on the production PAPER database
[ ] VPS canary verifies PROBATION can collect new episodes safely
[ ] recovery/reactivation observability is accepted before broader rollout
```

No VPS service restart or agent migration is implied merely by this specification.

---

## 23. Frozen v1 summary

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
