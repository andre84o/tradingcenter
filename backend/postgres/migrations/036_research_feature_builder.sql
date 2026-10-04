begin;

create table if not exists public.research_feature_registry (
  feature_key text not null,
  feature_version text not null,
  feature_kind text not null
    check (
      feature_kind in (
        'native',
        'alias',
        'derived',
        'proposed',
        'informational'
      )
    ),
  status text not null
    check (status in ('verified', 'proposed', 'blocked')),
  spec jsonb not null default '{}'::jsonb,
  verification jsonb not null default '{}'::jsonb,
  fingerprint text not null,
  created_at timestamptz not null default now(),
  verified_at timestamptz,
  updated_at timestamptz not null default now(),
  primary key (feature_key, feature_version)
);

create index if not exists
  research_feature_registry_status_idx
on public.research_feature_registry (
  status,
  feature_kind,
  feature_key
);

create table if not exists public.research_feature_gaps (
  candidate_id uuid not null
    references public.strategy_candidates(id) on delete cascade,
  research_source_id uuid
    references public.research_sources(id) on delete cascade,
  feature_key text not null,
  normalized_feature_key text not null,
  status text not null
    check (
      status in (
        'pending',
        'resolved_existing',
        'resolved_derived',
        'informational',
        'spec_ready',
        'reextract_required',
        'blocked'
      )
    ),
  resolver_version text not null,
  registry_version text not null,
  resolution jsonb not null default '{}'::jsonb,
  source_evidence jsonb not null default '[]'::jsonb,
  first_seen_at timestamptz not null default now(),
  last_seen_at timestamptz not null default now(),
  resolved_at timestamptz,
  primary key (
    candidate_id,
    normalized_feature_key
  )
);

create index if not exists
  research_feature_gaps_status_idx
on public.research_feature_gaps (
  status,
  last_seen_at
);

commit;
