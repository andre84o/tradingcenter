begin;

create table if not exists public.venue_market_observations (
    id bigserial primary key,
    venue text not null,
    instrument_id text not null,
    base_asset text not null,
    quote_asset text not null,
    observed_at timestamptz not null,
    bbo_observed_at timestamptz not null,
    book_observed_at timestamptz not null,
    best_bid numeric(30, 12) not null check (best_bid > 0),
    best_ask numeric(30, 12) not null check (best_ask > 0),
    mid_price numeric(30, 12) not null check (mid_price > 0),
    spread_quote numeric(30, 12) not null check (spread_quote >= 0),
    spread_bps numeric(20, 10) not null check (spread_bps >= 0),
    bid_size_base numeric(30, 12) not null check (bid_size_base >= 0),
    ask_size_base numeric(30, 12) not null check (ask_size_base >= 0),
    bid_depth_quote numeric(30, 8) not null check (bid_depth_quote >= 0),
    ask_depth_quote numeric(30, 8) not null check (ask_depth_quote >= 0),
    depth_levels integer not null check (depth_levels > 0),
    bids jsonb not null default '[]'::jsonb,
    asks jsonb not null default '[]'::jsonb,
    source text not null,
    provenance jsonb not null default '{}'::jsonb,
    created_at timestamptz not null default now()
);

create index if not exists venue_market_observations_lookup_idx
  on public.venue_market_observations(
    venue,
    instrument_id,
    observed_at desc
  );

create index if not exists venue_market_observations_recent_idx
  on public.venue_market_observations(observed_at desc);

comment on table public.venue_market_observations is
  'Read-only alternative-venue BBO/depth observations. Descriptive only; no PAPER, Risk Guard, promotion or LIVE authority.';

comment on column public.venue_market_observations.bid_depth_quote is
  'Sum(price * base-size) over captured bid levels in the instrument quote asset.';

comment on column public.venue_market_observations.ask_depth_quote is
  'Sum(price * base-size) over captured ask levels in the instrument quote asset.';

comment on column public.venue_market_observations.bids is
  'Captured depth levels as [[price, base_size], ...] for deterministic later impact/slippage analysis.';

comment on column public.venue_market_observations.asks is
  'Captured depth levels as [[price, base_size], ...] for deterministic later impact/slippage analysis.';

commit;
