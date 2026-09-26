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
  bias text not null check (bias in ('bullish', 'neutral', 'bearish'))
);

create index quant_snapshots_symbol_calculated_idx
  on public.quant_snapshots(exchange, symbol, interval_minutes, calculated_at desc);

alter table public.quant_snapshots enable row level security;
