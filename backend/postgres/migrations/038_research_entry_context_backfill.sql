begin;

create table if not exists public.research_entry_backfill_runs (
  id uuid primary key default gen_random_uuid(),
  candidate_id uuid not null
    references public.strategy_candidates(id) on delete cascade,
  validation_fingerprint text not null,
  backfill_version text not null,
  analyzer_version text not null,
  feature_engine_version text not null,
  market_structure_version text not null,
  source text not null default 'historical_candles',
  request_fingerprint text not null,
  input_fingerprint text not null,
  status text not null default 'completed'
    check (status in ('completed', 'failed')),
  minimum_family_coverage numeric(12, 8) not null
    check (
      minimum_family_coverage >= 0
      and minimum_family_coverage <= 1
    ),
  coverage_policy_version text not null,
  summary jsonb not null default '{}'::jsonb,
  created_at timestamptz not null default now(),
  updated_at timestamptz not null default now(),
  unique (
    candidate_id,
    validation_fingerprint,
    backfill_version,
    input_fingerprint
  )
);

create index if not exists research_entry_backfill_runs_candidate_idx
  on public.research_entry_backfill_runs(
    candidate_id,
    updated_at desc
  );

create table if not exists public.research_entry_trade_contexts (
  id uuid primary key default gen_random_uuid(),
  backfill_run_id uuid not null
    references public.research_entry_backfill_runs(id)
    on delete cascade,
  trade_key text not null,
  symbol text not null,
  window_index integer not null check (window_index >= 0),
  entry_at timestamptz not null,
  source_start_at timestamptz,
  source_cutoff_at timestamptz not null,
  context_fingerprint text not null,
  point_in_time_verified boolean not null default false,
  lookahead_check_passed boolean not null default false,
  reconstruction_status text not null
    check (
      reconstruction_status in (
        'reconstructed',
        'unavailable',
        'invalid'
      )
    ),
  context jsonb not null default '{}'::jsonb,
  created_at timestamptz not null default now(),
  updated_at timestamptz not null default now(),
  unique (backfill_run_id, trade_key)
);

create index if not exists research_entry_trade_contexts_run_idx
  on public.research_entry_trade_contexts(
    backfill_run_id,
    symbol,
    window_index,
    entry_at
  );

create table if not exists public.research_entry_feature_reconstructions (
  id uuid primary key default gen_random_uuid(),
  trade_context_id uuid not null
    references public.research_entry_trade_contexts(id)
    on delete cascade,
  feature_name text not null,
  value jsonb,
  source text not null default 'historical_candles',
  algorithm_version text not null,
  point_in_time_verified boolean not null default false,
  lookahead_check_passed boolean not null default false,
  reconstruction_status text not null
    check (
      reconstruction_status in (
        'reconstructed',
        'unavailable',
        'invalid',
        'unsupported'
      )
    ),
  unavailable_reason text,
  created_at timestamptz not null default now(),
  unique (trade_context_id, feature_name)
);

create index if not exists research_entry_features_context_idx
  on public.research_entry_feature_reconstructions(
    trade_context_id,
    reconstruction_status
  );

create table if not exists public.research_entry_failure_family_coverage (
  backfill_run_id uuid not null
    references public.research_entry_backfill_runs(id)
    on delete cascade,
  failure_family text not null,
  eligible_trades integer not null check (eligible_trades >= 0),
  covered_trades integer not null check (covered_trades >= 0),
  tagged_trades integer not null check (tagged_trades >= 0),
  coverage_rate numeric(12, 8) not null
    check (coverage_rate >= 0 and coverage_rate <= 1),
  coverage_gate_passed boolean not null default false,
  hypothesis_eligible boolean not null default false,
  policy_version text not null,
  created_at timestamptz not null default now(),
  primary key (backfill_run_id, failure_family),
  check (covered_trades <= eligible_trades),
  check (tagged_trades <= covered_trades)
);

commit;
