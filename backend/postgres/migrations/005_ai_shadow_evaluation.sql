begin;

create table if not exists public.ai_shadow_outcomes (
  id bigserial primary key,
  intelligence_run_id uuid not null
    references public.intelligence_runs(id) on delete cascade,
  intelligence_output_id bigint not null
    references public.intelligence_outputs(id) on delete cascade,
  role text not null
    check (role in ('quant', 'macro', 'critic')),
  provider text not null,
  model text not null,
  symbol text not null,
  horizon_minutes integer not null
    check (horizon_minutes > 0),
  prediction_at timestamptz not null,
  prediction_kind text not null
    check (prediction_kind in ('directional', 'risk')),
  predicted_direction text
    check (
      predicted_direction is null
      or predicted_direction in ('up', 'flat', 'down')
    ),
  risk_signal text
    check (
      risk_signal is null
      or risk_signal in ('avoid_long', 'caution', 'clear')
    ),
  prediction_confidence numeric(12, 10)
    check (
      prediction_confidence is null
      or prediction_confidence between 0 and 1
    ),
  reference_price_usd numeric(30, 12) not null
    check (reference_price_usd > 0),
  horizon_at timestamptz not null,
  horizon_close_time timestamptz not null,
  horizon_close_price_usd numeric(30, 12) not null
    check (horizon_close_price_usd > 0),
  forward_return_pct numeric(18, 10) not null,
  mfe_pct numeric(18, 10) not null
    check (mfe_pct >= 0),
  mae_pct numeric(18, 10) not null
    check (mae_pct >= 0),
  future_direction text not null
    check (future_direction in ('up', 'flat', 'down')),
  correct boolean,
  scoring_rule text not null,
  estimated_cost_usd numeric(20, 8) not null default 0
    check (estimated_cost_usd >= 0),
  reused_cache boolean not null default false,
  prediction_snapshot jsonb not null default '{}'::jsonb,
  labeled_at timestamptz not null default now(),
  unique (
    intelligence_output_id,
    symbol,
    horizon_minutes
  )
);

create index if not exists ai_shadow_outcomes_role_horizon_idx
  on public.ai_shadow_outcomes(
    role,
    horizon_minutes,
    labeled_at desc
  );

create index if not exists ai_shadow_outcomes_run_idx
  on public.ai_shadow_outcomes(
    intelligence_run_id,
    symbol,
    horizon_minutes
  );

commit;
