begin;

alter table public.trade_learning_outcomes
  add column if not exists raw_return_pct numeric(20, 10),
  add column if not exists benchmark_return_pct numeric(20, 10),
  add column if not exists excess_return_pct numeric(20, 10),
  add column if not exists benchmark_start_price_usd numeric(30, 12),
  add column if not exists benchmark_end_price_usd numeric(30, 12),
  add column if not exists benchmark_start_at timestamptz,
  add column if not exists benchmark_end_at timestamptz,
  add column if not exists return_attribution_available boolean
    not null default false,
  add column if not exists return_attribution_version text;

comment on column public.trade_learning_outcomes.raw_return_pct is
  'Gross long trade return from weighted execution entry to weighted execution exit, before explicit exchange fees.';

comment on column public.trade_learning_outcomes.benchmark_return_pct is
  'Passive underlying-market return over the observable 1m candle path inside the same holding episode.';

comment on column public.trade_learning_outcomes.excess_return_pct is
  'Net trade return minus passive underlying-market benchmark return for the same episode.';

comment on column public.trade_learning_outcomes.return_attribution_available is
  'True only when a benchmark can be computed from at least two valid point-in-time market observations.';

comment on column public.trade_learning_outcomes.return_attribution_version is
  'Versioned deterministic return-attribution contract used to compute raw, benchmark and excess return.';

commit;
