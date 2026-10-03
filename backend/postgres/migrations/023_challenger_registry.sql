begin;

create table public.strategy_versions (
  id uuid primary key default gen_random_uuid(),
  lineage text not null,
  version text not null,
  strategy_type text not null,
  parent_version_id uuid
    references public.strategy_versions(id) on delete restrict,
  source_candidate_id uuid
    references public.strategy_candidates(id) on delete restrict,
  source_learning_analysis_run_id uuid
    references public.learning_analysis_runs(id) on delete restrict,
  config_snapshot jsonb not null default '{}'::jsonb,
  provenance jsonb not null default '{}'::jsonb,
  created_at timestamptz not null default now(),
  unique (lineage, version)
);

create index strategy_versions_lineage_created_idx
  on public.strategy_versions(lineage, created_at desc);

create table public.challengers (
  id uuid primary key default gen_random_uuid(),
  strategy_version_id uuid not null unique
    references public.strategy_versions(id) on delete restrict,
  parent_champion_version_id uuid
    references public.strategy_versions(id) on delete restrict,
  source_kind text not null default 'manual'
    check (
      source_kind in (
        'manual',
        'strategy_candidate',
        'learning_analysis',
        'future_proposal'
      )
    ),
  source_candidate_id uuid
    references public.strategy_candidates(id) on delete restrict,
  source_learning_analysis_run_id uuid
    references public.learning_analysis_runs(id) on delete restrict,
  hypothesis jsonb not null default '{}'::jsonb,
  provenance jsonb not null default '{}'::jsonb,
  created_at timestamptz not null default now(),
  unique (id, strategy_version_id)
);

create index challengers_created_idx
  on public.challengers(created_at desc);

create index challengers_parent_champion_idx
  on public.challengers(parent_champion_version_id, created_at desc);

create table public.challenger_events (
  id bigserial primary key,
  challenger_id uuid not null
    references public.challengers(id) on delete restrict,
  event_type text not null
    check (
      event_type in (
        'created',
        'validation_started',
        'validation_passed',
        'marked_eligible',
        'shadow_started',
        'shadow_completed',
        'rejected',
        'promoted',
        'archived'
      )
    ),
  reason_code text
    check (
      reason_code is null
      or reason_code in (
        'insufficient_evidence',
        'historical_underperformance',
        'benchmark_underperformance',
        'excessive_drawdown',
        'regime_failure',
        'inconsistent_windows',
        'shadow_underperformance',
        'data_quality_failure',
        'manual_rejection',
        'other'
      )
    ),
  reason_details jsonb not null default '{}'::jsonb,
  source text not null default 'system'
    check (
      source in (
        'system',
        'manual',
        'research',
        'learning',
        'paper_shadow',
        'policy'
      )
    ),
  source_ref jsonb not null default '{}'::jsonb,
  created_at timestamptz not null default now(),
  check (
    event_type <> 'rejected'
    or reason_code is not null
  )
);

create index challenger_events_challenger_created_idx
  on public.challenger_events(challenger_id, created_at desc, id desc);

create table public.challenger_research_experiments (
  challenger_id uuid not null
    references public.challengers(id) on delete restrict,
  research_experiment_id uuid not null
    references public.research_experiments(id) on delete restrict,
  purpose text not null default 'historical_validation'
    check (
      purpose in (
        'discovery',
        'historical_validation',
        'benchmark',
        'regime_validation'
      )
    ),
  provenance jsonb not null default '{}'::jsonb,
  created_at timestamptz not null default now(),
  primary key (challenger_id, research_experiment_id, purpose)
);

create index challenger_research_experiment_idx
  on public.challenger_research_experiments(
    research_experiment_id,
    created_at desc
  );

create table public.paper_shadow_runs (
  id uuid primary key default gen_random_uuid(),
  challenger_id uuid not null
    references public.challengers(id) on delete restrict,
  champion_strategy_version_id uuid not null
    references public.strategy_versions(id) on delete restrict,
  challenger_strategy_version_id uuid not null
    references public.strategy_versions(id) on delete restrict,
  execution_authority boolean not null default false
    check (execution_authority = false),
  config_snapshot jsonb not null default '{}'::jsonb,
  provenance jsonb not null default '{}'::jsonb,
  created_at timestamptz not null default now(),
  foreign key (challenger_id, challenger_strategy_version_id)
    references public.challengers(id, strategy_version_id)
    on delete restrict,
  check (champion_strategy_version_id <> challenger_strategy_version_id)
);

create index paper_shadow_runs_challenger_created_idx
  on public.paper_shadow_runs(challenger_id, created_at desc);

create table public.paper_shadow_events (
  id bigserial primary key,
  paper_shadow_run_id uuid not null
    references public.paper_shadow_runs(id) on delete restrict,
  event_type text not null
    check (
      event_type in (
        'started',
        'completed',
        'failed',
        'cancelled'
      )
    ),
  reason_code text,
  details jsonb not null default '{}'::jsonb,
  created_at timestamptz not null default now()
);

create index paper_shadow_events_run_created_idx
  on public.paper_shadow_events(
    paper_shadow_run_id,
    created_at desc,
    id desc
  );

create table public.paper_shadow_observations (
  id bigserial primary key,
  paper_shadow_run_id uuid not null
    references public.paper_shadow_runs(id) on delete restrict,
  observed_at timestamptz not null,
  symbol text not null,
  market_regime jsonb not null default '{}'::jsonb,
  champion_decision jsonb not null default '{}'::jsonb,
  challenger_decision jsonb not null default '{}'::jsonb,
  realized_outcome jsonb not null default '{}'::jsonb,
  cost_snapshot jsonb not null default '{}'::jsonb,
  provenance jsonb not null default '{}'::jsonb,
  created_at timestamptz not null default now()
);

create index paper_shadow_observations_run_time_idx
  on public.paper_shadow_observations(
    paper_shadow_run_id,
    observed_at,
    id
  );

create table public.paper_shadow_results (
  id bigserial primary key,
  paper_shadow_run_id uuid not null
    references public.paper_shadow_runs(id) on delete restrict,
  evaluator_version text not null,
  observation_start timestamptz,
  observation_end timestamptz,
  champion_metrics jsonb not null default '{}'::jsonb,
  challenger_metrics jsonb not null default '{}'::jsonb,
  comparison_metrics jsonb not null default '{}'::jsonb,
  provenance jsonb not null default '{}'::jsonb,
  created_at timestamptz not null default now(),
  unique (paper_shadow_run_id, evaluator_version),
  check (
    observation_end is null
    or observation_start is null
    or observation_end >= observation_start
  )
);

create index paper_shadow_results_run_created_idx
  on public.paper_shadow_results(
    paper_shadow_run_id,
    created_at desc
  );

create table public.champion_history (
  id bigserial primary key,
  strategy_version_id uuid not null
    references public.strategy_versions(id) on delete restrict,
  previous_champion_version_id uuid
    references public.strategy_versions(id) on delete restrict,
  challenger_id uuid
    references public.challengers(id) on delete restrict,
  action text not null
    check (action in ('seeded', 'promoted', 'rollback')),
  reason_code text,
  reason_details jsonb not null default '{}'::jsonb,
  provenance jsonb not null default '{}'::jsonb,
  created_at timestamptz not null default now(),
  foreign key (challenger_id, strategy_version_id)
    references public.challengers(id, strategy_version_id)
    on delete restrict,
  check (
    action <> 'promoted'
    or challenger_id is not null
  ),
  check (
    previous_champion_version_id is null
    or previous_champion_version_id <> strategy_version_id
  )
);

create index champion_history_created_idx
  on public.champion_history(created_at desc, id desc);

create or replace function public.reject_strategy_history_mutation()
returns trigger
language plpgsql
as $$
begin
  raise exception '% is append-only and cannot be updated or deleted',
    tg_table_name;
end;
$$;

create trigger strategy_versions_immutable
before update or delete on public.strategy_versions
for each row execute function public.reject_strategy_history_mutation();

create trigger challengers_immutable
before update or delete on public.challengers
for each row execute function public.reject_strategy_history_mutation();

create trigger challenger_events_append_only
before update or delete on public.challenger_events
for each row execute function public.reject_strategy_history_mutation();

create trigger challenger_research_experiments_append_only
before update or delete on public.challenger_research_experiments
for each row execute function public.reject_strategy_history_mutation();

create trigger paper_shadow_runs_immutable
before update or delete on public.paper_shadow_runs
for each row execute function public.reject_strategy_history_mutation();

create trigger paper_shadow_events_append_only
before update or delete on public.paper_shadow_events
for each row execute function public.reject_strategy_history_mutation();

create trigger paper_shadow_observations_append_only
before update or delete on public.paper_shadow_observations
for each row execute function public.reject_strategy_history_mutation();

create trigger paper_shadow_results_append_only
before update or delete on public.paper_shadow_results
for each row execute function public.reject_strategy_history_mutation();

create trigger champion_history_append_only
before update or delete on public.champion_history
for each row execute function public.reject_strategy_history_mutation();

commit;
