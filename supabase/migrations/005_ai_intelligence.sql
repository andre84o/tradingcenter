create table public.intelligence_runs (
  id uuid primary key default gen_random_uuid(),
  exchange text not null,
  symbols text[] not null,
  quant_snapshot_ids bigint[] not null default '{}'::bigint[],
  status text not null default 'running'
    check (status in ('running', 'completed', 'failed')),
  final_decisions jsonb,
  total_ai_cost_usd numeric(20, 8) not null default 0
    check (total_ai_cost_usd >= 0),
  error text,
  started_at timestamptz not null default now(),
  completed_at timestamptz
);

create index intelligence_runs_started_idx
  on public.intelligence_runs(started_at desc);

create table public.intelligence_outputs (
  id bigserial primary key,
  run_id uuid not null references public.intelligence_runs(id) on delete cascade,
  role text not null
    check (role in ('news', 'quant', 'macro', 'critic', 'chief_trader')),
  provider text not null,
  model text not null,
  output jsonb not null,
  raw_text text not null,
  source_urls jsonb not null default '[]'::jsonb,
  input_tokens bigint not null default 0 check (input_tokens >= 0),
  output_tokens bigint not null default 0 check (output_tokens >= 0),
  cached_tokens bigint not null default 0 check (cached_tokens >= 0),
  search_queries integer not null default 0 check (search_queries >= 0),
  estimated_cost_usd numeric(20, 8) not null default 0
    check (estimated_cost_usd >= 0),
  created_at timestamptz not null default now(),
  unique (run_id, role)
);

create index intelligence_outputs_run_idx
  on public.intelligence_outputs(run_id, created_at);

alter table public.ai_usage
  add column intelligence_run_id uuid
    references public.intelligence_runs(id) on delete set null;

create index ai_usage_intelligence_run_idx
  on public.ai_usage(intelligence_run_id, created_at desc);

alter table public.intelligence_runs enable row level security;
alter table public.intelligence_outputs enable row level security;
