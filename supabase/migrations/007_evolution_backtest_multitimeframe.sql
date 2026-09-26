-- Multi-timeframe quant, lifecycle automation and backtest persistence.

delete from public.quant_snapshots q
using (
  select id,
         row_number() over (
           partition by exchange, symbol, interval_minutes, source_candle_open_time
           order by calculated_at desc, id desc
         ) as rn
  from public.quant_snapshots
) d
where q.id = d.id
  and d.rn > 1;

create unique index quant_snapshots_source_unique
  on public.quant_snapshots(
    exchange,
    symbol,
    interval_minutes,
    source_candle_open_time
  );

alter table public.intelligence_runs
  add column quant_context jsonb not null default '{}'::jsonb;

alter table public.agents
  add column reproduction_count integer not null default 0
    check (reproduction_count >= 0),
  add column last_reproduction_at timestamptz;

create table public.backtest_runs (
  id uuid primary key default gen_random_uuid(),
  agent_id uuid references public.agents(id) on delete set null,
  lineage text not null,
  symbol text not null,
  interval_minutes integer not null check (interval_minutes > 0),
  signal_source text not null default 'historical_quant_only',
  candle_count integer not null check (candle_count > 0),
  initial_capital_usd numeric(20, 8) not null check (initial_capital_usd > 0),
  ending_net_equity_usd numeric(20, 8) not null,
  return_pct numeric(18, 10) not null,
  max_drawdown_pct numeric(18, 10) not null
    check (max_drawdown_pct >= 0),
  trade_count integer not null default 0 check (trade_count >= 0),
  wins integer not null default 0 check (wins >= 0),
  losses integer not null default 0 check (losses >= 0),
  exchange_fee_usd numeric(20, 8) not null default 0,
  slippage_cost_usd numeric(20, 8) not null default 0,
  ai_cost_usd numeric(20, 8) not null default 0,
  result jsonb not null default '{}'::jsonb,
  created_at timestamptz not null default now()
);

create index backtest_runs_created_idx
  on public.backtest_runs(created_at desc);

alter table public.backtest_runs enable row level security;

create or replace function public.clone_paper_agent(
  p_parent_id uuid,
  p_child_genome jsonb
)
returns uuid
language plpgsql
as $$
declare
  parent_row public.agents%rowtype;
  account_row public.paper_accounts%rowtype;
  child_id uuid;
  child_capital numeric(20, 8);
begin
  select *
    into parent_row
    from public.agents
   where id = p_parent_id
   for update;

  if parent_row.id is null then
    raise exception 'parent agent not found';
  end if;

  if parent_row.status <> 'active' then
    return null;
  end if;

  child_capital := parent_row.birth_capital_usd;

  if parent_row.net_equity_usd < child_capital * 3 then
    return null;
  end if;

  select *
    into account_row
    from public.paper_accounts
   where agent_id = p_parent_id
   for update;

  if account_row.agent_id is null
     or account_row.cash_balance_usd < child_capital then
    return null;
  end if;

  update public.paper_accounts
     set cash_balance_usd = cash_balance_usd - child_capital,
         updated_at = now()
   where agent_id = p_parent_id;

  insert into public.agents (
    parent_id,
    generation,
    lineage,
    model_provider,
    model_name,
    birth_capital_usd,
    gross_equity_usd,
    net_equity_usd,
    peak_net_equity_usd,
    status,
    genome,
    execution_mode,
    trading_style,
    max_holding_minutes
  )
  values (
    parent_row.id,
    parent_row.generation + 1,
    parent_row.lineage,
    parent_row.model_provider,
    parent_row.model_name,
    child_capital,
    child_capital,
    child_capital,
    child_capital,
    'active',
    p_child_genome,
    parent_row.execution_mode,
    parent_row.trading_style,
    parent_row.max_holding_minutes
  )
  returning id into child_id;

  insert into public.paper_accounts (
    agent_id,
    cash_balance_usd
  )
  values (
    child_id,
    child_capital
  );

  update public.agents
     set reproduction_count = reproduction_count + 1,
         reproduced_at = now(),
         last_reproduction_at = now(),
         updated_at = now()
   where id = p_parent_id;

  insert into public.agent_ledger (
    agent_id,
    category,
    amount_usd,
    reference_id,
    metadata
  )
  values
  (
    p_parent_id,
    'capital_allocation',
    -child_capital,
    child_id::text,
    jsonb_build_object(
      'event', 'reproduction',
      'direction', 'parent_to_child'
    )
  ),
  (
    child_id,
    'capital_allocation',
    child_capital,
    p_parent_id::text,
    jsonb_build_object(
      'event', 'birth',
      'direction', 'parent_to_child'
    )
  );

  return child_id;
end;
$$;

revoke all on function public.clone_paper_agent(uuid, jsonb)
  from public, anon, authenticated;
grant execute on function public.clone_paper_agent(uuid, jsonb)
  to service_role;
