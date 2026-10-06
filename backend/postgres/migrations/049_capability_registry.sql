begin;

create table if not exists public.research_capability_registry (
  capability_key text not null,
  capability_version text not null,
  capability_type text not null
    check (
      capability_type in (
        'feature',
        'timeframe',
        'data_field',
        'data_source',
        'execution',
        'analysis'
      )
    ),
  lifecycle text not null
    check (
      lifecycle in (
        'proposed',
        'implemented',
        'verified',
        'deprecated'
      )
    ),
  definition jsonb not null default '{}'::jsonb,
  availability jsonb not null default '{}'::jsonb,
  provenance jsonb not null default '{}'::jsonb,
  verification jsonb not null default '{}'::jsonb,
  definition_fingerprint text not null,
  availability_fingerprint text not null,
  fingerprint text not null,
  first_seen_at timestamptz not null default now(),
  last_seen_at timestamptz not null default now(),
  last_seen_registry_fingerprint text not null,
  primary key (capability_key, capability_version)
);

create index if not exists
  research_capability_registry_type_idx
on public.research_capability_registry (
  capability_type,
  lifecycle,
  capability_key
);

create index if not exists
  research_capability_registry_last_seen_idx
on public.research_capability_registry (
  last_seen_registry_fingerprint,
  capability_key
);

create table if not exists
  public.research_capability_registry_snapshots (
    registry_fingerprint text primary key,
    registry_version text not null,
    schema_version text not null,
    capability_count integer not null
      check (capability_count >= 0),
    capability_fingerprints jsonb not null default '{}'::jsonb,
    authority jsonb not null default '{}'::jsonb,
    freshness jsonb not null default '{}'::jsonb,
    created_at timestamptz not null default now()
  );

commit;
