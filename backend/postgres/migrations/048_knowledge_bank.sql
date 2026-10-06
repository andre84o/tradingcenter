begin;

create table public.knowledge_projection_runs (
  id uuid primary key default gen_random_uuid(),
  run_key text not null unique
    check (length(run_key) = 64),
  projector_name text not null
    check (btrim(projector_name) <> ''),
  projector_version text not null
    check (btrim(projector_version) <> ''),
  source_kind text not null
    check (btrim(source_kind) <> ''),
  source_id text not null
    check (btrim(source_id) <> ''),
  source_fingerprint text not null
    check (length(source_fingerprint) = 64),
  status text not null default 'running'
    check (status in ('running', 'completed', 'failed')),
  item_count integer not null default 0
    check (item_count >= 0),
  error text,
  started_at timestamptz not null default now(),
  completed_at timestamptz,
  updated_at timestamptz not null default now(),
  check (
    (status = 'completed' and completed_at is not null and error is null)
    or (status = 'failed' and error is not null)
    or (status = 'running' and completed_at is null)
  )
);

create index knowledge_projection_runs_status_idx
  on public.knowledge_projection_runs(status, updated_at);

create index knowledge_projection_runs_source_idx
  on public.knowledge_projection_runs(
    source_kind,
    source_id,
    updated_at desc
  );

create table public.knowledge_items (
  id uuid primary key default gen_random_uuid(),
  projection_run_id uuid not null
    references public.knowledge_projection_runs(id)
    on delete restrict,
  knowledge_type text not null
    check (btrim(knowledge_type) <> ''),
  subject_key text not null
    check (btrim(subject_key) <> ''),
  subject jsonb not null
    check (jsonb_typeof(subject) = 'object'),
  claim jsonb not null
    check (jsonb_typeof(claim) = 'object'),
  scope jsonb not null default '{}'::jsonb
    check (jsonb_typeof(scope) = 'object'),
  symbol_scope text[] not null default '{}'::text[],
  timeframe_scope text[] not null default '{}'::text[],
  regime_scope text[] not null default '{}'::text[],
  lineage text,
  strategy_version text,
  strategy_version_id uuid
    references public.strategy_versions(id)
    on delete restrict,
  evidence_state text not null
    check (
      evidence_state in (
        'OBSERVED',
        'ASSOCIATION_ONLY',
        'TESTED_SUPPORTED',
        'TESTED_NOT_SUPPORTED',
        'INSUFFICIENT'
      )
    ),
  evidence_type text not null
    check (
      evidence_type in (
        'observation',
        'association',
        'counterfactual',
        'historical_validation',
        'paper_forward',
        'shadow_forward'
      )
    ),
  effect_direction text not null
    check (
      effect_direction in (
        'positive',
        'negative',
        'neutral',
        'mixed',
        'unknown'
      )
    ),
  evidence_quality text not null default 'unknown'
    check (
      evidence_quality in (
        'insufficient',
        'weak',
        'medium',
        'strong',
        'unknown'
      )
    ),
  sample_size integer not null default 0
    check (sample_size >= 0),
  metrics jsonb not null default '{}'::jsonb
    check (jsonb_typeof(metrics) = 'object'),
  evidence_period_start timestamptz,
  evidence_period_end timestamptz,
  source_kind text not null
    check (btrim(source_kind) <> ''),
  source_id text not null
    check (btrim(source_id) <> ''),
  source_fingerprint text not null
    check (length(source_fingerprint) = 64),
  claim_fingerprint text not null
    check (length(claim_fingerprint) = 64),
  projector_name text not null
    check (btrim(projector_name) <> ''),
  projector_version text not null
    check (btrim(projector_version) <> ''),
  provenance jsonb not null default '{}'::jsonb
    check (jsonb_typeof(provenance) = 'object'),
  created_at timestamptz not null default now(),
  check (
    evidence_period_start is null
    or evidence_period_end is null
    or evidence_period_end >= evidence_period_start
  ),
  unique (
    projector_name,
    projector_version,
    source_kind,
    source_id,
    source_fingerprint,
    claim_fingerprint
  )
);

create index knowledge_items_subject_created_idx
  on public.knowledge_items(subject_key, created_at desc);

create index knowledge_items_state_created_idx
  on public.knowledge_items(evidence_state, created_at desc);

create index knowledge_items_source_idx
  on public.knowledge_items(source_kind, source_id, created_at desc);

create index knowledge_items_strategy_version_idx
  on public.knowledge_items(strategy_version_id, created_at desc)
  where strategy_version_id is not null;

create index knowledge_items_claim_fingerprint_idx
  on public.knowledge_items(claim_fingerprint, created_at desc);

create index knowledge_items_symbol_scope_gin_idx
  on public.knowledge_items using gin(symbol_scope);

create index knowledge_items_timeframe_scope_gin_idx
  on public.knowledge_items using gin(timeframe_scope);

create index knowledge_items_regime_scope_gin_idx
  on public.knowledge_items using gin(regime_scope);

create table public.knowledge_relations (
  id bigserial primary key,
  source_knowledge_id uuid not null
    references public.knowledge_items(id)
    on delete restrict,
  target_knowledge_id uuid not null
    references public.knowledge_items(id)
    on delete restrict,
  relation_type text not null
    check (
      relation_type in (
        'SUPPORTS',
        'CONTRADICTS',
        'REPLICATES',
        'REFINES',
        'SUPERSEDES'
      )
    ),
  relation_fingerprint text not null unique
    check (length(relation_fingerprint) = 64),
  basis jsonb not null default '{}'::jsonb
    check (jsonb_typeof(basis) = 'object'),
  created_at timestamptz not null default now(),
  check (source_knowledge_id <> target_knowledge_id)
);

create index knowledge_relations_source_idx
  on public.knowledge_relations(
    source_knowledge_id,
    relation_type,
    created_at desc
  );

create index knowledge_relations_target_idx
  on public.knowledge_relations(
    target_knowledge_id,
    relation_type,
    created_at desc
  );

create or replace function public.reject_knowledge_history_mutation()
returns trigger
language plpgsql
as $$
begin
  raise exception
    'knowledge history is append-only: %.% mutation rejected',
    tg_table_schema,
    tg_table_name;
end;
$$;

create trigger knowledge_items_append_only
before update or delete on public.knowledge_items
for each row execute function public.reject_knowledge_history_mutation();

create trigger knowledge_relations_append_only
before update or delete on public.knowledge_relations
for each row execute function public.reject_knowledge_history_mutation();

commit;
