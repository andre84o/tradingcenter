begin;

create table public.decision_forward_outcomes (
  id bigserial primary key,
  decision_id uuid not null
    references public.agent_decisions(id) on delete cascade,
  agent_id uuid not null
    references public.agents(id) on delete cascade,
  symbol text not null,
  horizon_minutes integer not null
    check (horizon_minutes > 0),
  decision_at timestamptz not null,
  reference_price_usd numeric(30, 12) not null
    check (reference_price_usd > 0),
  horizon_at timestamptz not null,
  horizon_close_time timestamptz not null,
  horizon_close_price_usd numeric(30, 12) not null
    check (horizon_close_price_usd > 0),
  forward_return_pct numeric(20, 10) not null,
  action_aligned_return_pct numeric(20, 10),
  action_alignment_semantics text not null,
  mfe_pct numeric(20, 10) not null
    check (mfe_pct >= 0),
  mae_pct numeric(20, 10) not null
    check (mae_pct >= 0),
  future_direction text not null
    check (future_direction in ('up', 'down', 'flat')),
  candle_samples integer not null default 0
    check (candle_samples >= 0),
  barrier_outcomes jsonb not null default '{}'::jsonb,
  market_regime jsonb not null default '{}'::jsonb,
  strategy_snapshot jsonb not null default '{}'::jsonb,
  labeled_at timestamptz not null default now(),
  unique (decision_id, horizon_minutes)
);

create index decision_forward_outcomes_agent_idx
  on public.decision_forward_outcomes(
    agent_id, horizon_minutes, decision_at desc
  );

create index decision_forward_outcomes_symbol_idx
  on public.decision_forward_outcomes(
    symbol, horizon_minutes, decision_at desc
  );

create table public.trade_learning_outcomes (
  id uuid primary key default gen_random_uuid(),
  closing_trade_id uuid not null unique
    references public.trades(id) on delete cascade,
  agent_id uuid not null
    references public.agents(id) on delete cascade,
  symbol text not null,
  entry_trade_ids uuid[] not null default '{}'::uuid[],
  exit_trade_ids uuid[] not null default '{}'::uuid[],
  entry_decision_ids uuid[] not null default '{}'::uuid[],
  exit_decision_ids uuid[] not null default '{}'::uuid[],
  opened_at timestamptz not null,
  closed_at timestamptz not null,
  holding_minutes integer not null
    check (holding_minutes >= 0),
  quantity_bought numeric(30, 12) not null
    check (quantity_bought > 0),
  quantity_sold numeric(30, 12) not null
    check (quantity_sold > 0),
  average_entry_price_usd numeric(30, 12) not null
    check (average_entry_price_usd > 0),
  average_exit_price_usd numeric(30, 12) not null
    check (average_exit_price_usd > 0),
  entry_cash_out_usd numeric(20, 8) not null
    check (entry_cash_out_usd > 0),
  exit_cash_in_usd numeric(20, 8) not null
    check (exit_cash_in_usd >= 0),
  net_trade_pnl_usd numeric(20, 8) not null,
  net_return_pct numeric(20, 10) not null,
  exchange_fee_usd numeric(20, 8) not null
    check (exchange_fee_usd >= 0),
  slippage_cost_usd numeric(20, 8) not null
    check (slippage_cost_usd >= 0),
  mfe_pct numeric(20, 10) not null
    check (mfe_pct >= 0),
  mae_pct numeric(20, 10) not null
    check (mae_pct >= 0),
  path_data_available boolean not null default false,
  outcome text not null
    check (outcome in ('win', 'loss', 'flat')),
  entry_market_regime jsonb not null default '{}'::jsonb,
  entry_strategy_snapshot jsonb not null default '{}'::jsonb,
  entry_genome jsonb not null default '{}'::jsonb,
  exit_reason text not null,
  entry_ai_cost_usd numeric(20, 8) not null default 0
    check (entry_ai_cost_usd >= 0),
  ai_cost_scope text not null default 'entry_cycles_only',
  economic_pnl_after_entry_ai_cost_usd numeric(20, 8) not null,
  created_at timestamptz not null default now(),
  updated_at timestamptz not null default now()
);

create index trade_learning_outcomes_agent_idx
  on public.trade_learning_outcomes(
    agent_id, closed_at desc
  );

create index trade_learning_outcomes_symbol_idx
  on public.trade_learning_outcomes(
    symbol, closed_at desc
  );

commit;
