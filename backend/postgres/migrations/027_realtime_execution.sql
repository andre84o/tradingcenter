create table if not exists public.realtime_market_prices (
    exchange text not null,
    symbol text not null,
    observed_at timestamptz not null,
    last_price numeric(30, 12) not null check (last_price > 0),
    bid_price numeric(30, 12) not null check (bid_price > 0),
    ask_price numeric(30, 12) not null check (ask_price > 0),
    source text not null default 'kraken_ws_v2',
    primary key (exchange, symbol),
    check (ask_price >= bid_price)
);

create index if not exists realtime_market_prices_observed_idx
    on public.realtime_market_prices(exchange, observed_at desc);

alter table public.realtime_market_prices enable row level security;
