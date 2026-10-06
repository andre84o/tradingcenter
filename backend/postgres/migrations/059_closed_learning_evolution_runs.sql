begin;

create table if not exists public.closed_learning_evolution_runs (
  id uuid primary key default gen_random_uuid(),
  trigger_id bigint not null unique
    references public.knowledge_reevaluation_triggers(id)
    on delete restrict,
  trigger_fingerprint text not null unique
    check (length(trigger_fingerprint) = 64),
  synthesis_fingerprint text not null
    check (length(synthesis_fingerprint) = 64),
  hypothesis_identity_fingerprint text not null
    check (length(hypothesis_identity_fingerprint) = 64),
  status text not null default 'queued'
    check (
      status in (
        'queued',
        'running',
        'completed',
        'blocked',
        'failed'
      )
    ),
  stage text not null default 'queued'
    check (btrim(stage) <> ''),
  attempt_count integer not null default 0
    check (attempt_count >= 0),
  worker_id text,
  claimed_at timestamptz,
  lease_until timestamptz,
  artifacts jsonb not null default '{}'::jsonb
    check (jsonb_typeof(artifacts) = 'object'),
  result_knowledge_projection_run_id uuid
    references public.knowledge_projection_runs(id)
    on delete restrict,
  error_metadata jsonb not null default '{}'::jsonb
    check (jsonb_typeof(error_metadata) = 'object'),
  created_at timestamptz not null default now(),
  updated_at timestamptz not null default now()
);

create index if not exists closed_learning_evolution_status_idx
  on public.closed_learning_evolution_runs(
    status,
    created_at,
    id
  );

create index if not exists closed_learning_evolution_worker_idx
  on public.closed_learning_evolution_runs(
    worker_id,
    status,
    updated_at
  )
  where worker_id is not null;

commit;
