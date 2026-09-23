create extension if not exists pgcrypto;

create type public.agent_status as enum ('active', 'reproduce', 'dead', 'paused');
create type public.trade_action as enum ('buy', 'sell', 'hold', 'close', 'reduce', 'increase');
create type public.ledger_category as enum (
  'trading_pnl',
  'ai_cost',
  'exchange_fee',
  'funding_fee',
  'slippage_cost',
  'data_cost',
  'capital_allocation'
);

create table public.agents (
  id uuid primary key default gen_random_uuid(),
  parent_id uuid references public.agents(id),
  generation integer not null default 0 check (generation >= 0),
  lineage text not null,
  model_provider text not null,
  model_name text not null,
  birth_capital_usd numeric(20, 8) not null check (birth_capital_usd > 0),
  gross_equity_usd numeric(20, 8) not null,
  net_equity_usd numeric(20, 8) not null,
  peak_net_equity_usd numeric(20, 8) not null,
  status public.agent_status not null default 'active',
  genome jsonb not null default '{}'::jsonb,
  born_at timestamptz not null default now(),
  died_at timestamptz,
  reproduced_at timestamptz,
  created_at timestamptz not null default now(),
  updated_at timestamptz not null default now()
);

create index agents_parent_id_idx on public.agents(parent_id);
create index agents_status_idx on public.agents(status);

create table public.agent_ledger (
  id bigserial primary key,
  agent_id uuid not null references public.agents(id) on delete cascade,
  category public.ledger_category not null,
  amount_usd numeric(20, 8) not null,
  reference_id text,
  metadata jsonb not null default '{}'::jsonb,
  created_at timestamptz not null default now()
);

create index agent_ledger_agent_created_idx
  on public.agent_ledger(agent_id, created_at desc);

create table public.ai_usage (
  id bigserial primary key,
  agent_id uuid references public.agents(id) on delete set null,
  decision_id uuid,
  provider text not null,
  model text not null,
  input_tokens bigint not null default 0 check (input_tokens >= 0),
  output_tokens bigint not null default 0 check (output_tokens >= 0),
  cached_tokens bigint not null default 0 check (cached_tokens >= 0),
  cost_usd numeric(20, 8) not null check (cost_usd >= 0),
  purpose text not null,
  created_at timestamptz not null default now()
);

create index ai_usage_agent_created_idx
  on public.ai_usage(agent_id, created_at desc);

create table public.agent_decisions (
  id uuid primary key default gen_random_uuid(),
  agent_id uuid not null references public.agents(id) on delete cascade,
  symbol text not null,
  action public.trade_action not null,
  confidence numeric(6, 5),
  rationale_summary text,
  market_snapshot jsonb not null default '{}'::jsonb,
  created_at timestamptz not null default now()
);

create table public.trades (
  id uuid primary key default gen_random_uuid(),
  agent_id uuid not null references public.agents(id) on delete cascade,
  decision_id uuid references public.agent_decisions(id),
  exchange text not null,
  exchange_order_id text,
  symbol text not null,
  side text not null check (side in ('buy', 'sell')),
  quantity numeric(30, 12) not null check (quantity > 0),
  average_price numeric(30, 12),
  realized_pnl_usd numeric(20, 8) not null default 0,
  exchange_fee_usd numeric(20, 8) not null default 0,
  funding_fee_usd numeric(20, 8) not null default 0,
  slippage_cost_usd numeric(20, 8) not null default 0,
  opened_at timestamptz not null default now(),
  closed_at timestamptz,
  created_at timestamptz not null default now()
);
