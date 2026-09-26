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

alter table public.market_snapshots enable row level security;
alter table public.market_candles enable row level security;
alter table public.market_order_book_snapshots enable row level security;
