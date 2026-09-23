create type public.execution_mode as enum ('backtest', 'paper', 'live');
create type public.trading_style as enum ('day', 'swing');

alter table public.agents
  add column execution_mode public.execution_mode not null default 'paper',
  add column trading_style public.trading_style not null default 'day',
  add column max_holding_minutes integer not null default 1080
    check (max_holding_minutes > 0);

alter table public.trades
  add column execution_mode public.execution_mode not null default 'paper',
  add column simulated boolean not null default true,
  add column gross_notional_usd numeric(20, 8) not null default 0;

create table public.paper_accounts (
  agent_id uuid primary key references public.agents(id) on delete cascade,
  cash_balance_usd numeric(20, 8) not null check (cash_balance_usd >= 0),
  realized_pnl_usd numeric(20, 8) not null default 0,
  cumulative_ai_cost_usd numeric(20, 8) not null default 0,
  cumulative_exchange_fee_usd numeric(20, 8) not null default 0,
  cumulative_funding_fee_usd numeric(20, 8) not null default 0,
  cumulative_slippage_cost_usd numeric(20, 8) not null default 0,
  cumulative_data_cost_usd numeric(20, 8) not null default 0,
  updated_at timestamptz not null default now()
);

create table public.paper_positions (
  agent_id uuid not null references public.agents(id) on delete cascade,
  symbol text not null,
  quantity numeric(30, 12) not null check (quantity >= 0),
  average_entry_price_usd numeric(30, 12) not null default 0
    check (average_entry_price_usd >= 0),
  opened_at timestamptz not null default now(),
  max_exit_at timestamptz not null,
  updated_at timestamptz not null default now(),
  primary key (agent_id, symbol)
);

create index paper_positions_max_exit_idx
  on public.paper_positions(max_exit_at)
  where quantity > 0;
