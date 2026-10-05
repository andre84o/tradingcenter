begin;

alter table public.strategy_candidates
  add column if not exists extraction_schema_version text;

update public.strategy_candidates sc
   set extraction_schema_version = nullif(
         rs.metadata #>> '{rule_extraction_deepseek,feature_schema_version}',
         ''
       )
  from public.research_sources rs
 where sc.research_source_id = rs.id
   and sc.origin_type = 'research_source'
   and sc.extraction_schema_version is null;

create index if not exists
  strategy_candidates_extraction_schema_idx
  on public.strategy_candidates(
    status,
    extraction_schema_version,
    updated_at
  )
  where origin_type = 'research_source';

create table if not exists public.research_source_reextractions (
  id bigserial primary key,
  research_source_id uuid not null
    references public.research_sources(id) on delete cascade,
  trigger_candidate_id uuid not null,
  original_extraction_schema_version text,
  target_extraction_schema_version text not null
    check (btrim(target_extraction_schema_version) <> ''),
  reason text not null
    check (
      reason in (
        'legacy_schema_detected',
        'schema_upgrade',
        'manual_trigger'
      )
    ),
  attempt_number integer not null
    check (attempt_number >= 1),
  status text not null default 'queued'
    check (
      status in (
        'queued',
        'completed',
        'failed'
      )
    ),
  provenance jsonb not null default '{}'::jsonb
    check (jsonb_typeof(provenance) = 'object'),
  error text,
  created_at timestamptz not null default now(),
  completed_at timestamptz,
  unique (
    research_source_id,
    target_extraction_schema_version,
    attempt_number
  )
);

create index if not exists
  research_source_reextractions_lookup_idx
  on public.research_source_reextractions(
    research_source_id,
    target_extraction_schema_version,
    status,
    created_at desc
  );

commit;
