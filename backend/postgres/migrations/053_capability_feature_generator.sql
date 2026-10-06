begin;

create table if not exists public.research_capability_feature_generations (
  id bigserial primary key,
  generation_fingerprint text not null unique
    check (length(generation_fingerprint) = 64),
  generator_version text not null,
  artifact_version text not null,
  request_fingerprint text not null unique
    references public.research_capability_approval_requests(
      request_fingerprint
    ) on delete restrict,
  decision_fingerprint text not null,
  candidate_id uuid not null,
  research_source_id uuid,
  feature_key text not null,
  feature_version text not null,
  feature_kind text not null
    check (feature_kind = 'derived'),
  status text not null
    check (status = 'GENERATED_VERIFIED'),
  source_registry_fingerprint text not null,
  generated_registry_fingerprint text not null
    check (length(generated_registry_fingerprint) = 64),
  implementation_spec jsonb not null,
  verification jsonb not null,
  provenance jsonb not null,
  authority jsonb not null,
  research_only boolean not null default true
    check (research_only = true),
  execution_authority boolean not null default false
    check (execution_authority = false),
  created_at timestamptz not null default now()
);

create index if not exists
  research_capability_feature_generations_feature_idx
on public.research_capability_feature_generations (
  feature_key,
  feature_version,
  created_at desc
);

create index if not exists
  research_capability_feature_generations_candidate_idx
on public.research_capability_feature_generations (
  candidate_id,
  created_at desc
);

create or replace function
  public.reject_capability_feature_generation_mutation()
returns trigger
language plpgsql
as $b3$
begin
  raise exception
    'research_capability_feature_generations is append-only';
end;
$b3$;

drop trigger if exists
  research_capability_feature_generations_immutable
on public.research_capability_feature_generations;

create trigger
  research_capability_feature_generations_immutable
before update or delete
on public.research_capability_feature_generations
for each row
execute function
  public.reject_capability_feature_generation_mutation();

commit;
