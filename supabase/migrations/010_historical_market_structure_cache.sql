create table if not exists public.historical_market_structure (
  exchange text not null,
  symbol text not null,
  interval_minutes integer not null
    check (interval_minutes > 0),
  source_candle_open_time timestamptz not null,
  reference_close_price numeric(30, 12) not null
    check (reference_close_price > 0),
  atr_14 numeric(30, 12) not null
    check (atr_14 >= 0),
  market_structure_version text not null,
  history_candles integer not null
    check (history_candles >= 40),
  input_candle_count integer not null
    check (input_candle_count >= 40),
  levels jsonb not null default '[]'::jsonb
    check (jsonb_typeof(levels) = 'array'),
  level_count integer not null default 0
    check (level_count >= 0),
  source text not null default 'kraken_ohlcvt_precomputed',
  generated_at timestamptz not null default now(),
  primary key (
    exchange,
    symbol,
    interval_minutes,
    source_candle_open_time,
    market_structure_version,
    history_candles
  )
);

create index if not exists historical_market_structure_lookup_idx
  on public.historical_market_structure(
    exchange,
    symbol,
    interval_minutes,
    source_candle_open_time desc
  );

create index if not exists historical_market_structure_version_idx
  on public.historical_market_structure(
    market_structure_version,
    history_candles,
    source_candle_open_time desc
  );

alter table public.historical_market_structure
  enable row level security;
