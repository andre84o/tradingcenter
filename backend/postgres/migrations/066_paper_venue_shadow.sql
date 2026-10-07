begin;

create table if not exists public.paper_venue_shadow_outcomes (
    id uuid primary key default gen_random_uuid(),
    trade_learning_outcome_id uuid not null
      references public.trade_learning_outcomes(id) on delete cascade,
    venue text not null,
    profile_version text not null,
    liquidity_mode text not null
      check (liquidity_mode in ('maker', 'taker')),
    source_market_exchange text not null,
    fee_bps numeric(18, 8) not null
      check (fee_bps >= 0),
    slippage_bps numeric(18, 8) not null
      check (slippage_bps >= 0),
    market_entry_price_usd numeric(30, 12) not null
      check (market_entry_price_usd > 0),
    market_exit_price_usd numeric(30, 12) not null
      check (market_exit_price_usd > 0),
    entry_notional_usd numeric(20, 8) not null
      check (entry_notional_usd > 0),
    simulated_entry_fill_price_usd numeric(30, 12) not null
      check (simulated_entry_fill_price_usd > 0),
    simulated_exit_fill_price_usd numeric(30, 12) not null
      check (simulated_exit_fill_price_usd > 0),
    simulated_entry_cash_out_usd numeric(20, 8) not null
      check (simulated_entry_cash_out_usd > 0),
    simulated_exit_cash_in_usd numeric(20, 8) not null
      check (simulated_exit_cash_in_usd >= 0),
    simulated_net_pnl_usd numeric(20, 8) not null,
    simulated_net_return_pct numeric(20, 10) not null,
    entry_ai_cost_usd numeric(20, 8) not null
      check (entry_ai_cost_usd >= 0),
    simulated_economic_pnl_usd numeric(20, 8) not null,
    simulated_economic_return_pct numeric(20, 10) not null,
    market_reference_return_pct numeric(20, 10) not null,
    simulated_total_friction_pct numeric(20, 10) not null,
    actual_economic_return_pct numeric(20, 10) not null,
    improvement_vs_actual_economic_pct numeric(20, 10) not null,
    provenance jsonb not null default '{}'::jsonb,
    created_at timestamptz not null default now(),
    unique (
      trade_learning_outcome_id,
      venue,
      profile_version,
      liquidity_mode
    )
);

create index if not exists paper_venue_shadow_venue_idx
  on public.paper_venue_shadow_outcomes(
    venue,
    profile_version,
    created_at desc
  );

create index if not exists paper_venue_shadow_trade_idx
  on public.paper_venue_shadow_outcomes(
    trade_learning_outcome_id
  );

comment on table public.paper_venue_shadow_outcomes is
  'Descriptive, non-executing alternative-venue economics for closed PAPER episodes. No PAPER, Risk Guard, promotion or LIVE authority.';

comment on column public.paper_venue_shadow_outcomes.source_market_exchange is
  'Exchange whose persisted PAPER fills were used to reconstruct the pre-slippage market path. Alternative venue market microstructure is not implied.';

comment on column public.paper_venue_shadow_outcomes.improvement_vs_actual_economic_pct is
  'Percentage-point difference between simulated alternative-venue economic return and the actual PAPER episode economic return.';

create trigger paper_venue_shadow_outcomes_append_only
before update or delete on public.paper_venue_shadow_outcomes
for each row execute function public.reject_strategy_history_mutation();

commit;
