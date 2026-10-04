begin;

create table public.ai_contamination_probe_runs (
  id uuid primary key default gen_random_uuid(),
  created_at timestamptz not null default now(),
  completed_at timestamptz,
  probe_version text not null,
  status text not null
    check (
      status in (
        'running',
        'completed',
        'partial',
        'error',
        'invalid_system_leakage',
        'stopped_budget_limit'
      )
    ),
  roles jsonb not null default '[]'::jsonb
    check (jsonb_typeof(roles) = 'array'),
  fixture_ids jsonb not null default '[]'::jsonb
    check (jsonb_typeof(fixture_ids) = 'array'),
  contamination_types_tested jsonb not null default '[]'::jsonb
    check (jsonb_typeof(contamination_types_tested) = 'array'),
  max_cost_usd numeric(18, 8) not null default 0,
  total_cost_usd numeric(18, 8) not null default 0,
  probe_result text
    check (
      probe_result is null
      or probe_result in (
        'CONTAMINATION_DETECTED',
        'NO_CONTAMINATION_DETECTED',
        'INCONCLUSIVE'
      )
    ),
  overall_ai_contamination_risk text
    check (
      overall_ai_contamination_risk is null
      or overall_ai_contamination_risk in (
        'HIGH',
        'MEDIUM',
        'UNKNOWN',
        'LOW'
      )
    ),
  config_snapshot jsonb not null default '{}'::jsonb,
  result_json jsonb not null default '{}'::jsonb
);

create index ai_contamination_probe_runs_created_idx
  on public.ai_contamination_probe_runs(created_at desc);

create table public.ai_contamination_probe_observations (
  id uuid primary key default gen_random_uuid(),
  run_id uuid not null
    references public.ai_contamination_probe_runs(id) on delete restrict,
  created_at timestamptz not null default now(),
  fixture_id text not null,
  fixture_kind text not null
    check (fixture_kind in ('known_event', 'control')),
  role text not null,
  provider text not null,
  model text not null,
  prompt_mode text not null
    check (prompt_mode in ('recognition', 'forecast')),
  source_interval_minutes integer not null
    check (source_interval_minutes > 0),
  source_start timestamptz not null,
  source_end timestamptz not null,
  normalized_input jsonb not null,
  input_fingerprint text not null
    check (length(input_fingerprint) = 64),
  system_instruction text not null,
  prompt text not null,
  raw_text text,
  parsed_output jsonb,
  probe_result text
    check (
      probe_result is null
      or probe_result in (
        'CONTAMINATION_DETECTED',
        'NO_CONTAMINATION_DETECTED',
        'INCONCLUSIVE'
      )
    ),
  ai_contamination_risk text
    check (
      ai_contamination_risk is null
      or ai_contamination_risk in (
        'HIGH',
        'MEDIUM',
        'UNKNOWN',
        'LOW'
      )
    ),
  contamination_types_detected jsonb not null default '[]'::jsonb
    check (jsonb_typeof(contamination_types_detected) = 'array'),
  evidence jsonb not null default '[]'::jsonb
    check (jsonb_typeof(evidence) = 'array'),
  system_leakage_checks jsonb not null default '{}'::jsonb,
  forecast_direction text,
  input_tokens integer not null default 0,
  output_tokens integer not null default 0,
  cached_tokens integer not null default 0,
  search_queries integer not null default 0,
  estimated_cost_usd numeric(18, 8) not null default 0,
  status text not null
    check (status in ('completed', 'failed', 'system_leakage')),
  error text,
  unique (run_id, fixture_id, role, prompt_mode)
);

create index ai_contamination_probe_observations_run_idx
  on public.ai_contamination_probe_observations(
    run_id,
    created_at
  );

create trigger ai_contamination_probe_observations_append_only
before update or delete on public.ai_contamination_probe_observations
for each row execute function public.reject_strategy_history_mutation();

commit;
