-- PAPER Shadow as a paper account (S4 step A, docs/self-improving-system-plan.md,
-- "S4. Framåtriktad bevisning i PAPER"; docs/architecture.md, "PAPER Shadow
-- ledger").
--
-- Additive: two new tables and their triggers. No existing table, row,
-- PAPER behaviour, Risk Guard limit, Promotion Gate rule or LIVE setting
-- changes.
--
-- Each Shadow run keeps two virtual paper accounts (champion side and
-- challenger side) that trade the run's frozen strategy versions on the
-- same Intelligence runs through the same Risk Guard and fill function as
-- PAPER, with PAPER's fee and slippage (app.services.paper_shadow_ledger).
-- One step per side per Intelligence run records the side's state after
-- the step; its fills, stop moves and risk class events are the step's
-- events. Both tables are append-only (UPDATE, DELETE and TRUNCATE
-- refused): a Shadow result can never be rewritten after the fact.
-- Nothing here has execution authority; the rows are measurement only.
begin;

create table if not exists public.paper_shadow_ledger_steps (
  id bigserial primary key,
  paper_shadow_run_id uuid not null
    references public.paper_shadow_runs(id) on delete restrict,
  side text not null check (side in ('champion', 'challenger')),
  strategy_version_id uuid not null
    references public.strategy_versions(id) on delete restrict,
  intelligence_run_id uuid not null,
  stepped_at timestamptz not null,
  ledger_version text not null check (btrim(ledger_version) <> ''),
  birth_capital_usd numeric(20, 8) not null check (birth_capital_usd > 0),
  cash_balance_usd numeric(20, 8) not null check (cash_balance_usd >= 0),
  positions_value_usd numeric(20, 8) not null check (positions_value_usd >= 0),
  net_equity_usd numeric(20, 8) not null,
  peak_net_equity_usd numeric(20, 8) not null,
  realized_pnl_usd numeric(20, 8) not null,
  cumulative_exchange_fee_usd numeric(20, 8) not null check (cumulative_exchange_fee_usd >= 0),
  cumulative_slippage_cost_usd numeric(20, 8) not null,
  open_positions integer not null check (open_positions >= 0),
  closed_trades integer not null check (closed_trades >= 0),
  risk_class text,
  failed boolean not null default false,
  execution_authority boolean not null default false
    check (execution_authority = false),
  prices jsonb not null default '{}'::jsonb,
  state jsonb not null,
  created_at timestamptz not null default now(),
  unique (paper_shadow_run_id, side, intelligence_run_id)
);

create index if not exists paper_shadow_ledger_steps_run_side_idx
  on public.paper_shadow_ledger_steps (paper_shadow_run_id, side, id desc);

create table if not exists public.paper_shadow_ledger_events (
  id bigserial primary key,
  step_id bigint not null
    references public.paper_shadow_ledger_steps(id) on delete restrict,
  paper_shadow_run_id uuid not null
    references public.paper_shadow_runs(id) on delete restrict,
  side text not null check (side in ('champion', 'challenger')),
  event_kind text not null
    check (event_kind in ('fill', 'stop_update', 'risk_class', 'failed')),
  symbol text,
  action text check (action is null or action in ('BUY', 'SELL', 'CLOSE')),
  reason text,
  quantity numeric(30, 12),
  market_price_usd numeric(30, 12),
  fill_price_usd numeric(30, 12),
  gross_notional_usd numeric(20, 8),
  exchange_fee_usd numeric(20, 8),
  fee_bps numeric(12, 4),
  fee_source text,
  slippage_cost_usd numeric(20, 8),
  realized_pnl_usd numeric(20, 8),
  cash_balance_after_usd numeric(20, 8),
  details jsonb not null default '{}'::jsonb,
  occurred_at timestamptz not null,
  created_at timestamptz not null default now(),
  check (
    event_kind <> 'fill'
    or (
      symbol is not null
      and action is not null
      and quantity > 0
      and fill_price_usd > 0
      and exchange_fee_usd >= 0
    )
  )
);

create index if not exists paper_shadow_ledger_events_run_side_idx
  on public.paper_shadow_ledger_events (paper_shadow_run_id, side, id);

create or replace function public.paper_shadow_ledger_append_only()
returns trigger
language plpgsql
as $$
begin
  raise exception '% is append-only (% refused)', tg_table_name, tg_op;
end
$$;

drop trigger if exists paper_shadow_ledger_steps_no_update_delete
  on public.paper_shadow_ledger_steps;
create trigger paper_shadow_ledger_steps_no_update_delete
  before update or delete on public.paper_shadow_ledger_steps
  for each row execute function public.paper_shadow_ledger_append_only();

drop trigger if exists paper_shadow_ledger_steps_no_truncate
  on public.paper_shadow_ledger_steps;
create trigger paper_shadow_ledger_steps_no_truncate
  before truncate on public.paper_shadow_ledger_steps
  for each statement execute function public.paper_shadow_ledger_append_only();

drop trigger if exists paper_shadow_ledger_events_no_update_delete
  on public.paper_shadow_ledger_events;
create trigger paper_shadow_ledger_events_no_update_delete
  before update or delete on public.paper_shadow_ledger_events
  for each row execute function public.paper_shadow_ledger_append_only();

drop trigger if exists paper_shadow_ledger_events_no_truncate
  on public.paper_shadow_ledger_events;
create trigger paper_shadow_ledger_events_no_truncate
  before truncate on public.paper_shadow_ledger_events
  for each statement execute function public.paper_shadow_ledger_append_only();

commit;
