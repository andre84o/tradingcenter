# AGENTS.md

## Read this first

Before changing TradingCenter, read `README.md` and `docs/architecture.md` and inspect the current implementation on `main`. Do not create duplicate systems for behavior that already exists.

## Research Learning isolation mode

TradingCenter supports isolated heavy Research Learning validation.

When:

```text
RESEARCH_ISOLATED_RUNNER_ENABLED=true
```

service ownership is split deliberately:

- `tradingcenter-research.service` owns the normal Research Learning pipeline: ingestion, transcription, media/vision analysis, rule extraction, Feature Builder/re-extraction work, orchestration and other non-isolated research stages.
- `tradingcenter-research-runner.service` owns heavy candidate validation through the `candidate-validation` task. When that queue is idle, the same isolated runner may claim one persisted `closed_learning_evolution_runs` job and execute the bounded D4 → E1–E4 research-only chain. Candidate validation always has priority.

When isolation is enabled, the normal research worker MUST NOT claim candidate-validation jobs or heavy closed-learning evolution jobs. Do not move validation/evolution back into the normal research worker and do not start a second manual process for the same job.

## Runtime PAPER learning ownership

`tradingcenter-learning.service` owns runtime PAPER outcome production and the
default-off automatic descriptive PAPER Learning Analyzer path. Do not move
automatic PAPER analysis into `tradingcenter-research.service` or
`tradingcenter-research-runner.service`. Automatic PAPER analysis may persist
Learning Analyzer runs/findings when the dataset fingerprint changes, but it
must not create post-trade candidates, start historical validation, mutate
Risk Guard/PAPER behavior, promote a Champion or grant LIVE authority.

## Walk-forward execution

- `RESEARCH_WALK_FORWARD_WORKERS` is hard-capped at 3.
- Native and approved synthesized-timeframe walk-forward windows may run in parallel through the shared process-pool runner.
- The cap is global for one candidate validation because symbols are processed sequentially.
- Research timeframe synthesis is explicit and allow-listed in `app.services.research_timeframe_synthesis`; v1 supports 30m-from-15m and 180m-from-60m using complete UTC-aligned closed-candle buckets only.
- Normal candidate validation and the shared process-pool runner MUST use the same synthesis loader/aggregation semantics. Do not reintroduce a separate synthetic-candle implementation.
- Synthetic research candles are in-memory only and do not grant or imply PAPER/LIVE runtime support.
- BTC/USD and ETH/USD validation is sequential at the symbol level. Do not assume 3 workers per symbol simultaneously.

## Checkpoints and resume

Completed validation work is persisted in PostgreSQL in `research_validation_checkpoints`.

- Completed preflight and completed walk-forward windows must be reused after interruption.
- Newly completed windows are checkpointed before validation continues.
- A VPS/service restart may rerun only the in-progress, not-yet-checkpointed unit.
- Checkpoint identity is based on execution semantics.
- Pure Feature Builder/registry metadata version bumps must not invalidate checkpoints.
- Real changes to entry/exit rules, feature adapters, history specs, Feature Engine version, market inputs, or validation/execution settings must invalidate incompatible checkpoints.

Do not delete or reset checkpoints merely to make a job run again unless the incompatibility has been verified.

## Restart and lease recovery

The isolated runner uses a stable host worker id such as:

```text
<brave-phoenix>-research-runner
```

On runner startup it releases orphaned leases owned by that runner before claiming new validation work.

Do not manually reset an active validation job. First verify that no runner process owns it and that the job is actually orphaned.

## Execution authority

The isolated research runner has zero PAPER/LIVE execution authority.

Research-runner changes must not:

- activate Champions;
- bypass Activation Authority Gate or Risk Guard;
- mutate PAPER execution behavior;
- enable LIVE;
- change trading/risk thresholds as a side effect.

Any PAPER/LIVE/Risk Guard behavior change requires a separate explicit decision.

## Operational rules

- Backend/data/research first; UI later unless the task is explicitly UI work.
- Avoid unnecessary long walk-forward/backtest runs.
- Keep AI/API cost down.
- Verify current `main` before editing because this repository changes frequently.
- Prefer the existing shared validation, feature-history, checkpoint, and walk-forward infrastructure over parallel implementations.
- Preserve fail-closed behavior when required evidence, history, provenance, or execution context is missing.
