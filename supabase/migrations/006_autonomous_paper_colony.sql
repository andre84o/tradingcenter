create table public.news_intelligence_cache (
  id uuid primary key default gen_random_uuid(),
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
  expires_at timestamptz not null
);

create index news_intelligence_cache_expires_idx
  on public.news_intelligence_cache(expires_at desc);

alter table public.intelligence_outputs
  add column reused_cache boolean not null default false,
  add column news_cache_id uuid
    references public.news_intelligence_cache(id) on delete set null;

alter table public.agent_decisions
  add column intelligence_run_id uuid
    references public.intelligence_runs(id) on delete set null,
  add column strategy_score numeric(12, 10),
  add column strategy_snapshot jsonb not null default '{}'::jsonb;

create unique index agent_decisions_run_symbol_unique
  on public.agent_decisions(agent_id, symbol, intelligence_run_id)
  where intelligence_run_id is not null;

create unique index trades_decision_unique
  on public.trades(decision_id)
  where decision_id is not null;

alter table public.paper_positions
  add column stop_loss_price_usd numeric(30, 12)
    check (stop_loss_price_usd is null or stop_loss_price_usd > 0),
  add column take_profit_price_usd numeric(30, 12)
    check (take_profit_price_usd is null or take_profit_price_usd > 0);

create table public.risk_evaluations (
  id bigserial primary key,
  decision_id uuid not null
    references public.agent_decisions(id) on delete cascade,
  agent_id uuid not null
    references public.agents(id) on delete cascade,
  symbol text not null,
  requested_action public.trade_action not null,
  approved_action public.trade_action,
  approved boolean not null,
  reason text not null,
  confidence numeric(12, 10) not null,
  drawdown_pct numeric(12, 10) not null default 0,
  requested_notional_usd numeric(20, 8) not null default 0,
  approved_notional_usd numeric(20, 8) not null default 0,
  stop_loss_price_usd numeric(30, 12),
  take_profit_price_usd numeric(30, 12),
  snapshot jsonb not null default '{}'::jsonb,
  created_at timestamptz not null default now(),
  unique (decision_id)
);

create index risk_evaluations_agent_created_idx
  on public.risk_evaluations(agent_id, created_at desc);

create table public.agent_cycles (
  id bigserial primary key,
  agent_id uuid not null
    references public.agents(id) on delete cascade,
  intelligence_run_id uuid not null
    references public.intelligence_runs(id) on delete cascade,
  status text not null default 'processing'
    check (status in ('processing', 'completed', 'failed')),
  allocated_ai_cost_usd numeric(20, 8) not null default 0
    check (allocated_ai_cost_usd >= 0),
  error text,
  started_at timestamptz not null default now(),
  completed_at timestamptz,
  unique (agent_id, intelligence_run_id)
);

create index agent_cycles_run_idx
  on public.agent_cycles(intelligence_run_id, status);

alter table public.news_intelligence_cache enable row level security;
alter table public.risk_evaluations enable row level security;
alter table public.agent_cycles enable row level security;
