begin;

alter table public.research_feature_gaps
  add column if not exists gap_domain text,
  add column if not exists gap_code text,
  add column if not exists capability_ir jsonb,
  add column if not exists capability_registry_fingerprint text,
  add column if not exists capability_classifier_version text,
  add column if not exists capability_observation_fingerprint text;

do $$
begin
  if not exists (
    select 1
    from pg_constraint
    where conrelid = 'public.research_feature_gaps'::regclass
      and conname = 'research_feature_gaps_gap_domain_check'
  ) then
    alter table public.research_feature_gaps
      add constraint research_feature_gaps_gap_domain_check
      check (
        gap_domain is null
        or gap_domain in (
          'external_gap',
          'internal_defect',
          'resolved'
        )
      );
  end if;
end
$$;

create index if not exists
  research_feature_gaps_capability_class_idx
on public.research_feature_gaps (
  gap_domain,
  gap_code,
  last_seen_at
);

create table if not exists public.research_capability_gap_events (
  id bigserial primary key,
  event_fingerprint text not null unique,
  candidate_id uuid not null
    references public.strategy_candidates(id) on delete cascade,
  research_source_id uuid
    references public.research_sources(id) on delete cascade,
  normalized_feature_key text not null,
  event_type text not null
    check (
      event_type in (
        'observed',
        'internal_defect',
        'resolved',
        'reclassified'
      )
    ),
  gap_domain text not null
    check (
      gap_domain in (
        'external_gap',
        'internal_defect',
        'resolved'
      )
    ),
  gap_code text not null,
  capability_ir jsonb not null default '{}'::jsonb,
  registry_fingerprint text not null,
  resolver_version text not null,
  classifier_version text not null,
  provenance jsonb not null default '{}'::jsonb,
  created_at timestamptz not null default now()
);

create index if not exists
  research_capability_gap_events_candidate_idx
on public.research_capability_gap_events (
  candidate_id,
  normalized_feature_key,
  created_at
);

create index if not exists
  research_capability_gap_events_class_idx
on public.research_capability_gap_events (
  gap_domain,
  gap_code,
  created_at
);

commit;
