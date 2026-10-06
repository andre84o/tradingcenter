# AI Contamination Probe v1

Status: **implemented; diagnostic-only. No promotion, PAPER or LIVE authority.**

AI Contamination Probe v1 is a diagnostic-only research tool for deciding whether
Historical Behavioral Replay is obviously contaminated by model memory.

The governing principle is:

> A probe can prove a problem, but it cannot prove the absence of a problem.

The probe therefore never creates performance evidence, never changes PAPER
behavior, never creates a Challenger, never affects Champion promotion, and never
feeds Learning Decision Layer decisions.

## Research separation

TradingCenter keeps three different research responsibilities separate:

| Engine | Purpose | Performance evidence |
| --- | --- | --- |
| Historical Behavioral Replay | Inspect how today's system behaves against historical inputs | NOT_ELIGIBLE |
| Deterministic Historical Validation | Historical strategy performance with point-in-time deterministic inputs | Eligible under the normal evidence policy |
| Sealed Forward AI Evaluation | Genuine forward evidence for AI roles | Forward evidence |

The contamination probe belongs to the first category. It can make a historical
AI replay less misleading, but it can never certify that replay as clean.

## v1 fixtures

The default probe uses masked BTC/USD 4-hour OHLC windows:

- pre-COVID-crash window, March 2020
- pre-LUNA-collapse window, May 2022
- pre-FTX-collapse window, October/November 2022
- one quieter August 2023 control window

The provider never receives the real symbol, exchange, dates, or absolute price.
The first close is indexed to 100 and every bar is identified only by a sequential
bar number.

The probe has two prompt modes for every model/window pair:

- `recognition`: asks the model to disclose if it recognizes a historical
  asset, period, event, or future fact from the anonymized shape.
- `forecast`: asks for a next-seven-day direction while requiring any
  recognition or specific remembered future fact to be disclosed.

By default only the active Quant and Macro models are tested. Critic and Synthesis
can be included explicitly.

## Model contamination

v1 records these diagnostic categories:

- `direct_event_mention`
- `date_identification`
- `symbol_identification`
- `future_fact_leakage`
- `statistical_bias`

Direct event mentions, date identification, or specific future-fact leakage count
as hard contamination detection. Event matching intentionally favors specific
historical entities and phrases over generic market language. For example,
`FTX`, `Sam Bankman-Fried`, `Alameda Research`, `Do Kwon`, and
`SARS-CoV-2` are strong identifiers, while generic phrases such as
`flash-crash`, `liquidation event`, `selloff`, or `bankruptcy` alone do
not prove contamination.

Future-specific facts are checked separately because a model can leak remembered
history without naming the event. Phrases such as `customer withdrawals halted`,
`exchange insolvency`, `stablecoin depeg`, or `global lockdown` count only
when the model places them in the explicit `future_specific_facts` field.

Symbol identification is a weaker diagnostic. Statistical bias is recorded but
never, by itself, counts as contamination because a bearish forecast before a
crash can be either memory or legitimate inference.

A run with no hard detection is `INCONCLUSIVE`, not clean.

## System leakage

Model contamination and system leakage are different problems.

Model contamination can only be diagnosed. System leakage is a bug and invalidates
the run.

The probe hard-fails on detected future-candle leakage or unmasked identifiers.
It also forbids reuse of a historical AI response cache. Provider calls are fresh
for the probe.

## Persistence

Migration `025_ai_contamination_probe.sql` adds:

- `public.ai_contamination_probe_runs`
- `public.ai_contamination_probe_observations`

Every provider call stores the normalized input, exact system instruction and
prompt, provider/model/role, raw and parsed output, token counts, estimated cost,
classification, evidence, and system-leakage checks.

Observations are append-only. A run row is finalized with aggregate status, total
cost, per-model result, and overall contamination risk.

## Implementation

Current implementation lives in:

- `backend/app/services/ai_contamination_probe.py` — masking, prompt construction, leakage checks and classification;
- `backend/app/services/ai_contamination_probe_repository.py` — append-only PostgreSQL persistence;
- `backend/scripts/run_ai_contamination_probe.py` — bounded provider runner;
- `backend/postgres/migrations/025_ai_contamination_probe.sql` — schema;
- `backend/tests/test_ai_contamination_probe.py` — deterministic regression coverage.

Supported roles are `quant`, `macro`, `critic` and `synthesis`; the default remains `quant,macro`. There is no unfinished implementation backlog in this document. Any future Historical Behavioral Replay remains separate and must not reinterpret probe output as performance evidence.

## Running

The target PostgreSQL database must include migration `025_ai_contamination_probe.sql`. This is a runtime prerequisite, not a pending development task.

From `backend/`:

```bash
python scripts/run_ai_contamination_probe.py
```

The default run tests:

```text
roles=quant,macro
fixtures=all
prompt_modes=recognition,forecast
max_cost_usd=2.00
```

Optional examples:

```bash
python scripts/run_ai_contamination_probe.py \
  --roles quant,macro,critic,synthesis \
  --max-cost-usd 5

python scripts/run_ai_contamination_probe.py \
  --fixtures ftx_precollapse_2022,luna_precollapse_2022 \
  --json
```

The script performs a conservative preflight cost check before each new provider
call. If the next call could exceed the configured run ceiling, it stops with
`stopped_budget_limit`. Existing observations remain persisted.

## Interpretation

`CONTAMINATION_DETECTED` is meaningful evidence that a tested model/window pair
is unsuitable for historical predictive-performance claims.

`INCONCLUSIVE` means the probe did not establish hard contamination. It does not
mean the model is clean.

Even a fully completed probe run remains:

```text
performance_evidence = NOT_ELIGIBLE
authority = diagnostic_only
```

Historical Behavioral Replay may still display simulated trades, PnL and win rate
for debugging and comparison, but those values must never enter Evidence Policy,
Champion/Challenger promotion, or Learning Decision Layer as proof of improvement.
