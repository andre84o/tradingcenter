begin;

create table public.research_experiments (
  id uuid primary key default gen_random_uuid(),
  candidate_id uuid
    references public.strategy_candidates(id) on delete set null,
  name text not null,
  experiment_type text not null
    check (
      experiment_type in (
        'walk_forward',
        'historical_backtest',
        'strategy_experiment'
      )
    ),
  status text not null default 'running'
    check (
      status in (
        'running',
        'completed',
        'failed',
        'interrupted'
      )
    ),
  symbol text not null,
  lineage text not null,
  strategy_type text not null,
  mode text not null,
  evaluation_start timestamptz not null,
  evaluation_end timestamptz not null,
  train_days integer
    check (train_days is null or train_days > 0),
  test_days integer
    check (test_days is null or test_days > 0),
  purge_minutes integer
    check (purge_minutes is null or purge_minutes >= 0),
  embargo_days integer
    check (embargo_days is null or embargo_days >= 0),
  benchmark_interval_minutes integer
    check (
      benchmark_interval_minutes is null
      or benchmark_interval_minutes > 0
    ),
  benchmark_sma_lookback integer
    check (
      benchmark_sma_lookback is null
      or benchmark_sma_lookback > 0
    ),
  structure_cache_mode text
    check (
      structure_cache_mode is null
      or structure_cache_mode in ('off', 'prefer', 'require')
    ),
  strategy_version text,
  config_snapshot jsonb not null default '{}'::jsonb,
  summary jsonb not null default '{}'::jsonb,
  error_metadata jsonb not null default '{}'::jsonb,
  started_at timestamptz not null default now(),
  completed_at timestamptz,
  created_at timestamptz not null default now(),
  updated_at timestamptz not null default now(),
  check (evaluation_end > evaluation_start)
);

create index research_experiments_created_idx
  on public.research_experiments(created_at desc);

create index research_experiments_lineage_created_idx
  on public.research_experiments(lineage, created_at desc);

create index research_experiments_symbol_created_idx
  on public.research_experiments(symbol, created_at desc);

create index research_experiments_type_status_idx
  on public.research_experiments(
    experiment_type,
    status,
    created_at desc
  );

create table public.research_experiment_windows (
  id bigserial primary key,
  experiment_id uuid not null
    references public.research_experiments(id) on delete cascade,
  window_index integer not null
    check (window_index > 0),
  train_start timestamptz not null,
  train_end timestamptz not null,
  test_start timestamptz not null,
  test_end timestamptz not null,
  embargo_end timestamptz not null,
  strategy_return_pct numeric(18, 10),
  max_drawdown_pct numeric(18, 10),
  trade_count integer not null default 0
    check (trade_count >= 0),
  wins integer not null default 0
    check (wins >= 0),
  losses integer not null default 0
    check (losses >= 0),
  win_rate_pct numeric(18, 10),
  profit_factor numeric(24, 10),
  buy_hold_return_pct numeric(18, 10),
  buy_hold_max_drawdown_pct numeric(18, 10),
  sma_return_pct numeric(18, 10),
  sma_max_drawdown_pct numeric(18, 10),
  strategy_minus_buy_hold_pct numeric(18, 10),
  strategy_minus_sma_pct numeric(18, 10),
  trend_regime text,
  volatility_regime text,
  realized_bar_volatility_pct numeric(18, 10),
  historical_structure_cache jsonb not null default '{}'::jsonb,
  regime_metadata jsonb not null default '{}'::jsonb,
  result jsonb not null default '{}'::jsonb,
  created_at timestamptz not null default now(),
  updated_at timestamptz not null default now(),
  unique (experiment_id, window_index),
  check (train_end >= train_start),
  check (test_end > test_start),
  check (embargo_end >= test_end)
);

create index research_experiment_windows_experiment_idx
  on public.research_experiment_windows(
    experiment_id,
    window_index
  );

create index research_experiment_windows_regime_idx
  on public.research_experiment_windows(
    experiment_id,
    trend_regime,
    volatility_regime
  );

commit;
