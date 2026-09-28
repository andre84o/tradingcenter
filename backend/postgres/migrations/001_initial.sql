begin;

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
create type public.execution_mode as enum ('backtest', 'paper', 'live');
create type public.trading_style as enum ('day', 'swing');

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
  updated_at timestamptz not null default now(),
  execution_mode public.execution_mode not null default 'paper',
  trading_style public.trading_style not null default 'day',
  max_holding_minutes integer not null default 1080
    check (max_holding_minutes > 0),
  reproduction_count integer not null default 0
    check (reproduction_count >= 0),
  last_reproduction_at timestamptz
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
  created_at timestamptz not null default now(),
  intelligence_run_id uuid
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
  created_at timestamptz not null default now(),
  intelligence_run_id uuid,
  strategy_score numeric(12, 10),
  strategy_snapshot jsonb not null default '{}'::jsonb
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
  created_at timestamptz not null default now(),
  execution_mode public.execution_mode not null default 'paper',
  simulated boolean not null default true,
  gross_notional_usd numeric(20, 8) not null default 0
);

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
  stop_loss_price_usd numeric(30, 12)
    check (stop_loss_price_usd is null or stop_loss_price_usd > 0),
  take_profit_price_usd numeric(30, 12)
    check (take_profit_price_usd is null or take_profit_price_usd > 0),
  primary key (agent_id, symbol)
);
create index paper_positions_max_exit_idx
  on public.paper_positions(max_exit_at)
  where quantity > 0;

create table public.market_snapshots (
  id bigserial primary key,
  exchange text not null,
  symbol text not null,
  observed_at timestamptz not null default now(),
  last_price numeric(30, 12) not null check (last_price > 0),
  bid_price numeric(30, 12) not null check (bid_price > 0),
  ask_price numeric(30, 12) not null check (ask_price > 0),
  volume_24h_base numeric(30, 12) not null default 0 check (volume_24h_base >= 0),
  vwap_24h numeric(30, 12) not null check (vwap_24h > 0),
  low_24h numeric(30, 12) not null check (low_24h > 0),
  high_24h numeric(30, 12) not null check (high_24h > 0),
  open_24h numeric(30, 12) not null check (open_24h > 0)
);
create index market_snapshots_symbol_observed_idx
  on public.market_snapshots(exchange, symbol, observed_at desc);

create table public.market_candles (
  exchange text not null,
  symbol text not null,
  interval_minutes integer not null check (interval_minutes > 0),
  open_time timestamptz not null,
  open numeric(30, 12) not null check (open > 0),
  high numeric(30, 12) not null check (high > 0),
  low numeric(30, 12) not null check (low > 0),
  close numeric(30, 12) not null check (close > 0),
  vwap numeric(30, 12) not null check (vwap > 0),
  volume_base numeric(30, 12) not null default 0 check (volume_base >= 0),
  trade_count integer not null default 0 check (trade_count >= 0),
  updated_at timestamptz not null default now(),
  primary key (exchange, symbol, interval_minutes, open_time)
);
create index market_candles_symbol_time_idx
  on public.market_candles(exchange, symbol, interval_minutes, open_time desc);

create table public.market_order_book_snapshots (
  id bigserial primary key,
  exchange text not null,
  symbol text not null,
  observed_at timestamptz not null default now(),
  best_bid numeric(30, 12) not null check (best_bid > 0),
  best_ask numeric(30, 12) not null check (best_ask > 0),
  spread_usd numeric(30, 12) not null check (spread_usd >= 0),
  bid_depth_usd numeric(30, 8) not null default 0 check (bid_depth_usd >= 0),
  ask_depth_usd numeric(30, 8) not null default 0 check (ask_depth_usd >= 0),
  imbalance numeric(12, 10) not null default 0 check (imbalance between -1 and 1),
  levels integer not null check (levels > 0),
  bids jsonb not null default '[]'::jsonb,
  asks jsonb not null default '[]'::jsonb
);
create index market_order_book_symbol_observed_idx
  on public.market_order_book_snapshots(exchange, symbol, observed_at desc);

create table public.quant_snapshots (
  id bigserial primary key,
  exchange text not null,
  symbol text not null,
  interval_minutes integer not null check (interval_minutes > 0),
  calculated_at timestamptz not null default now(),
  source_candle_open_time timestamptz not null,
  input_candle_count integer not null check (input_candle_count > 0),
  close_price numeric(30, 12) not null check (close_price > 0),
  rsi_14 numeric(12, 8) not null check (rsi_14 between 0 and 100),
  macd numeric(30, 12) not null,
  macd_signal numeric(30, 12) not null,
  macd_histogram numeric(30, 12) not null,
  atr_14 numeric(30, 12) not null check (atr_14 >= 0),
  vwap_20 numeric(30, 12) not null check (vwap_20 > 0),
  momentum_10_pct numeric(18, 10) not null,
  volatility_20_pct numeric(18, 10) not null check (volatility_20_pct >= 0),
  support_20 numeric(30, 12) not null check (support_20 > 0),
  resistance_20 numeric(30, 12) not null check (resistance_20 > 0),
  order_book_imbalance numeric(12, 10) not null check (order_book_imbalance between -1 and 1),
  score numeric(12, 10) not null check (score between -1 and 1),
  bias text not null check (bias in ('bullish', 'neutral', 'bearish')),
  market_structure_version text not null default 'pivot-cluster-v1',
  support_levels jsonb not null default '[]'::jsonb,
  resistance_levels jsonb not null default '[]'::jsonb,
  nearest_support numeric(30, 12)
    check (nearest_support is null or nearest_support > 0),
  nearest_support_strength numeric(8, 4)
    check (nearest_support_strength is null or nearest_support_strength between 0 and 100),
  nearest_support_distance_pct numeric(18, 10)
    check (nearest_support_distance_pct is null or nearest_support_distance_pct >= 0),
  nearest_resistance numeric(30, 12)
    check (nearest_resistance is null or nearest_resistance > 0),
  nearest_resistance_strength numeric(8, 4)
    check (nearest_resistance_strength is null or nearest_resistance_strength between 0 and 100),
  nearest_resistance_distance_pct numeric(18, 10)
    check (nearest_resistance_distance_pct is null or nearest_resistance_distance_pct >= 0)
);
create index quant_snapshots_symbol_calculated_idx
  on public.quant_snapshots(exchange, symbol, interval_minutes, calculated_at desc);
create unique index quant_snapshots_source_unique
  on public.quant_snapshots(
    exchange, symbol, interval_minutes, source_candle_open_time
  );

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
  completed_at timestamptz,
  quant_context jsonb not null default '{}'::jsonb
);
create index intelligence_runs_started_idx
  on public.intelligence_runs(started_at desc);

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
  reused_cache boolean not null default false,
  news_cache_id uuid references public.news_intelligence_cache(id) on delete set null,
  unique (run_id, role)
);
create index intelligence_outputs_run_idx
  on public.intelligence_outputs(run_id, created_at);

alter table public.ai_usage
  add constraint ai_usage_intelligence_run_fk
  foreign key (intelligence_run_id)
  references public.intelligence_runs(id) on delete set null;
create index ai_usage_intelligence_run_idx
  on public.ai_usage(intelligence_run_id, created_at desc);

alter table public.agent_decisions
  add constraint agent_decisions_intelligence_run_fk
  foreign key (intelligence_run_id)
  references public.intelligence_runs(id) on delete set null;
create unique index agent_decisions_run_symbol_unique
  on public.agent_decisions(agent_id, symbol, intelligence_run_id)
  where intelligence_run_id is not null;
create unique index trades_decision_unique
  on public.trades(decision_id)
  where decision_id is not null;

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

create table public.historical_candles (
  exchange text not null,
  symbol text not null,
  interval_minutes integer not null check (interval_minutes > 0),
  open_time timestamptz not null,
  open numeric(30, 12) not null check (open > 0),
  high numeric(30, 12) not null check (high > 0),
  low numeric(30, 12) not null check (low > 0),
  close numeric(30, 12) not null check (close > 0),
  volume_base numeric(30, 12) not null default 0
    check (volume_base >= 0),
  trade_count integer not null default 0
    check (trade_count >= 0),
  source text not null default 'kraken_ohlcvt_csv',
  imported_at timestamptz not null default now(),
  primary key (exchange, symbol, interval_minutes, open_time)
);
create index historical_candles_lookup_idx
  on public.historical_candles(
    exchange, symbol, interval_minutes, open_time desc
  );

create table public.historical_market_structure (
  exchange text not null,
  symbol text not null,
  interval_minutes integer not null check (interval_minutes > 0),
  source_candle_open_time timestamptz not null,
  reference_close_price numeric(30, 12) not null
    check (reference_close_price > 0),
  atr_14 numeric(30, 12) not null check (atr_14 >= 0),
  market_structure_version text not null,
  history_candles integer not null check (history_candles >= 40),
  input_candle_count integer not null check (input_candle_count >= 40),
  levels jsonb not null default '[]'::jsonb
    check (jsonb_typeof(levels) = 'array'),
  level_count integer not null default 0 check (level_count >= 0),
  source text not null default 'kraken_ohlcvt_precomputed',
  generated_at timestamptz not null default now(),
  primary key (
    exchange, symbol, interval_minutes, source_candle_open_time,
    market_structure_version, history_candles
  )
);
create index historical_market_structure_lookup_idx
  on public.historical_market_structure(
    exchange, symbol, interval_minutes, source_candle_open_time desc
  );
create index historical_market_structure_version_idx
  on public.historical_market_structure(
    market_structure_version, history_candles,
    source_candle_open_time desc
  );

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
    parent_id, generation, lineage, model_provider, model_name,
    birth_capital_usd, gross_equity_usd, net_equity_usd,
    peak_net_equity_usd, status, genome, execution_mode,
    trading_style, max_holding_minutes
  )
  values (
    parent_row.id, parent_row.generation + 1, parent_row.lineage,
    parent_row.model_provider, parent_row.model_name, child_capital,
    child_capital, child_capital, child_capital, 'active',
    p_child_genome, parent_row.execution_mode,
    parent_row.trading_style, parent_row.max_holding_minutes
  )
  returning id into child_id;

  insert into public.paper_accounts (
    agent_id, cash_balance_usd
  )
  values (child_id, child_capital);

  update public.agents
     set reproduction_count = reproduction_count + 1,
         reproduced_at = now(),
         last_reproduction_at = now(),
         updated_at = now()
   where id = p_parent_id;

  insert into public.agent_ledger (
    agent_id, category, amount_usd, reference_id, metadata
  )
  values
  (
    p_parent_id, 'capital_allocation', -child_capital,
    child_id::text,
    jsonb_build_object(
      'event', 'reproduction',
      'direction', 'parent_to_child'
    )
  ),
  (
    child_id, 'capital_allocation', child_capital,
    p_parent_id::text,
    jsonb_build_object(
      'event', 'birth',
      'direction', 'parent_to_child'
    )
  );

  return child_id;
end;
$$;

commit;
