begin;

create table public.confidence_calibration_observations (
  id bigserial primary key,
  calibration_version text not null,
  trade_learning_outcome_id uuid not null
    references public.trade_learning_outcomes(id) on delete cascade,
  position_episode_id uuid
    references public.position_episodes(id) on delete restrict,
  entry_decision_id uuid not null
    references public.agent_decisions(id) on delete restrict,
  agent_id uuid not null
    references public.agents(id) on delete restrict,
  lineage text not null,
  symbol text not null,
  strategy_version_id uuid
    references public.strategy_versions(id) on delete restrict,
  primary_regime text not null,
  confidence numeric(12, 10) not null
    check (confidence >= 0 and confidence <= 1),
  success boolean not null,
  economic_pnl_usd numeric(20, 8) not null,
  brier_component numeric(20, 12) not null
    check (brier_component >= 0 and brier_component <= 1),
  closed_at timestamptz not null,
  created_at timestamptz not null default now(),
  unique (calibration_version, trade_learning_outcome_id)
);

create index confidence_calibration_agent_idx
  on public.confidence_calibration_observations(
    calibration_version, agent_id, closed_at
  );

create index confidence_calibration_strategy_idx
  on public.confidence_calibration_observations(
    calibration_version, strategy_version_id, closed_at
  )
  where strategy_version_id is not null;

create index confidence_calibration_symbol_regime_idx
  on public.confidence_calibration_observations(
    calibration_version, symbol, primary_regime, closed_at
  );

create table public.confidence_calibration_runs (
  id uuid primary key default gen_random_uuid(),
  calibration_version text not null,
  observation_count integer not null
    check (observation_count >= 0),
  minimum_scope_samples integer not null
    check (minimum_scope_samples > 0),
  trained_through_closed_at timestamptz,
  summary jsonb not null,
  summary_fingerprint text not null unique,
  execution_authority boolean not null default false
    check (execution_authority = false),
  created_at timestamptz not null default now()
);

create index confidence_calibration_runs_created_idx
  on public.confidence_calibration_runs(
    calibration_version, created_at desc
  );

commit;
