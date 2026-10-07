begin;

create table public.paper_experiments (
  id uuid primary key default gen_random_uuid(),
  experiment_key text not null unique
    check (btrim(experiment_key) <> ''),
  name text not null
    check (btrim(name) <> ''),
  hypothesis text not null
    check (btrim(hypothesis) <> ''),
  policy_version text not null
    check (btrim(policy_version) <> ''),
  assignment_salt text not null
    check (btrim(assignment_salt) <> ''),
  enrollment_policy text not null default 'fixed_pre_start_v1'
    check (enrollment_policy = 'fixed_pre_start_v1'),
  variants jsonb not null
    check (
      jsonb_typeof(variants) = 'array'
      and jsonb_array_length(variants) >= 2
    ),
  metrics_contract jsonb not null default '{}'::jsonb
    check (jsonb_typeof(metrics_contract) = 'object'),
  definition_fingerprint text not null unique
    check (length(definition_fingerprint) = 64),
  execution_authority boolean not null default false
    check (execution_authority = false),
  paper_mutation_authority boolean not null default false
    check (paper_mutation_authority = false),
  risk_guard_mutation_authority boolean not null default false
    check (risk_guard_mutation_authority = false),
  promotion_authority boolean not null default false
    check (promotion_authority = false),
  live_execution_authority boolean not null default false
    check (live_execution_authority = false),
  created_at timestamptz not null default now()
);

create table public.paper_experiment_events (
  id bigserial primary key,
  experiment_id uuid not null
    references public.paper_experiments(id) on delete restrict,
  event_type text not null
    check (
      event_type in (
        'created',
        'started',
        'completed',
        'stopped',
        'failed'
      )
    ),
  details jsonb not null default '{}'::jsonb
    check (jsonb_typeof(details) = 'object'),
  created_at timestamptz not null default now()
);

create index paper_experiment_events_experiment_created_idx
  on public.paper_experiment_events(
    experiment_id,
    created_at desc,
    id desc
  );

create table public.paper_experiment_assignments (
  id uuid primary key default gen_random_uuid(),
  experiment_id uuid not null
    references public.paper_experiments(id) on delete restrict,
  agent_id uuid not null
    references public.agents(id) on delete restrict,
  variant_key text not null
    check (btrim(variant_key) <> ''),
  assignment_fingerprint text not null
    check (length(assignment_fingerprint) = 64),
  assigned_at timestamptz not null default now(),
  unique (experiment_id, agent_id),
  unique (experiment_id, assignment_fingerprint),
  unique (id, experiment_id, agent_id, variant_key)
);

create index paper_experiment_assignments_agent_idx
  on public.paper_experiment_assignments(
    agent_id,
    assigned_at desc
  );

create or replace function public.validate_paper_experiment_assignment_variant()
returns trigger
language plpgsql
as $$
declare
  variant_exists boolean;
begin
  select exists (
    select 1
    from public.paper_experiments e
    cross join lateral jsonb_array_elements(e.variants) v
    where e.id = new.experiment_id
      and v->>'key' = new.variant_key
  )
  into variant_exists;

  if not variant_exists then
    raise exception
      'variant % is not defined for PAPER experiment %',
      new.variant_key,
      new.experiment_id;
  end if;

  return new;
end;
$$;

create trigger paper_experiment_assignment_variant_guard
before insert on public.paper_experiment_assignments
for each row execute function
  public.validate_paper_experiment_assignment_variant();

create table public.paper_experiment_exposures (
  id bigserial primary key,
  experiment_id uuid not null
    references public.paper_experiments(id) on delete restrict,
  assignment_id uuid not null,
  agent_id uuid not null
    references public.agents(id) on delete restrict,
  decision_id uuid not null
    references public.agent_decisions(id) on delete restrict,
  intelligence_run_id uuid
    references public.intelligence_runs(id) on delete restrict,
  variant_key text not null
    check (btrim(variant_key) <> ''),
  context_snapshot jsonb not null default '{}'::jsonb
    check (jsonb_typeof(context_snapshot) = 'object'),
  exposed_at timestamptz not null default now(),
  foreign key (
    assignment_id,
    experiment_id,
    agent_id,
    variant_key
  )
    references public.paper_experiment_assignments(
      id,
      experiment_id,
      agent_id,
      variant_key
    )
    on delete restrict,
  unique (experiment_id, decision_id)
);

create index paper_experiment_exposures_assignment_idx
  on public.paper_experiment_exposures(
    assignment_id,
    exposed_at desc
  );

create index paper_experiment_exposures_decision_idx
  on public.paper_experiment_exposures(decision_id);

create trigger paper_experiments_immutable
before update or delete on public.paper_experiments
for each row execute function public.reject_strategy_history_mutation();

create trigger paper_experiment_events_append_only
before update or delete on public.paper_experiment_events
for each row execute function public.reject_strategy_history_mutation();

create trigger paper_experiment_assignments_immutable
before update or delete on public.paper_experiment_assignments
for each row execute function public.reject_strategy_history_mutation();

create trigger paper_experiment_exposures_append_only
before update or delete on public.paper_experiment_exposures
for each row execute function public.reject_strategy_history_mutation();

commit;
