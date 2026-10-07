begin;

create table public.market_intelligence_snapshots (
  id uuid primary key default gen_random_uuid(),
  schema_version text not null
    check (btrim(schema_version) <> ''),
  observed_at timestamptz not null,
  available_at timestamptz not null,
  symbols text[] not null default '{}'::text[],
  source_manifest jsonb not null default '[]'::jsonb
    check (jsonb_typeof(source_manifest) = 'array'),
  news_context jsonb not null default '{}'::jsonb
    check (jsonb_typeof(news_context) = 'object'),
  macro_context jsonb not null default '{}'::jsonb
    check (jsonb_typeof(macro_context) = 'object'),
  snapshot_fingerprint text not null unique
    check (length(snapshot_fingerprint) = 64),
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
  created_at timestamptz not null default now(),
  check (available_at >= observed_at)
);

create index market_intelligence_snapshots_observed_idx
  on public.market_intelligence_snapshots(
    observed_at desc,
    created_at desc
  );

create trigger market_intelligence_snapshots_immutable
before update or delete on public.market_intelligence_snapshots
for each row execute function public.reject_strategy_history_mutation();

commit;
