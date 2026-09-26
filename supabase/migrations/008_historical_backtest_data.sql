create table public.historical_candles (
  exchange text not null,
  symbol text not null,
  interval_minutes integer not null
    check (interval_minutes > 0),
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
  primary key (
    exchange,
    symbol,
    interval_minutes,
    open_time
  )
);

create index historical_candles_lookup_idx
  on public.historical_candles(
    exchange,
    symbol,
    interval_minutes,
    open_time desc
  );

alter table public.historical_candles enable row level security;
