begin;

create table public.learning_analysis_runs (
  id uuid primary key default gen_random_uuid(),
  created_at timestamptz not null default now(),
  analyzer_version text not null,
  analysis_policy_version text not null,
  feature_registry_version text not null,
  strategy_version text not null,
  data_source text not null
    check (
      data_source in (
        'historical_discovery',
        'historical_validation',
        'paper'
      )
    ),
  lineage text,
  symbol text,
  observation_start timestamptz,
  observation_end timestamptz,
  sample_size integer not null default 0
    check (sample_size >= 0),
  features_tested integer not null default 0
    check (features_tested >= 0),
  comparisons_performed integer not null default 0
    check (comparisons_performed >= 0),
  multiple_comparisons_method text not null default 'none_v1',
  evidence_quality text not null
    check (
      evidence_quality in (
        'insufficient',
        'weak',
        'medium',
        'strong'
      )
    ),
  config_snapshot jsonb not null default '{}'::jsonb,
  result_json jsonb not null default '{}'::jsonb
);

create index learning_analysis_runs_lineage_idx
  on public.learning_analysis_runs(
    lineage, created_at desc
  );

create index learning_analysis_runs_symbol_idx
  on public.learning_analysis_runs(
    symbol, created_at desc
  );

create index learning_analysis_runs_source_idx
  on public.learning_analysis_runs(
    data_source, created_at desc
  );

create table public.learning_analysis_findings (
  id bigserial primary key,
  run_id uuid not null
    references public.learning_analysis_runs(id)
    on delete cascade,
  feature_name text not null,
  status text not null
    check (
      status in (
        'no_data',
        'unscored',
        'signal',
        'no_signal'
      )
    ),
  winner_samples integer not null default 0
    check (winner_samples >= 0),
  loser_samples integer not null default 0
    check (loser_samples >= 0),
  winner_mean numeric(30, 12),
  loser_mean numeric(30, 12),
  effect_size numeric(30, 12),
  direction text,
  direction_consistency numeric(20, 10)
    check (
      direction_consistency is null
      or (
        direction_consistency >= 0
        and direction_consistency <= 1
      )
    ),
  partitions_observed integer not null default 0
    check (partitions_observed >= 0),
  result_json jsonb not null default '{}'::jsonb,
  unique (run_id, feature_name)
);

create index learning_analysis_findings_feature_idx
  on public.learning_analysis_findings(
    feature_name, run_id
  );

commit;
