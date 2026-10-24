-- OKX history for research (P7, docs/multi-venue-inventory.md).
--
-- Additive only, new tables. ``historical_candles`` (Kraken) is untouched:
-- its primary key, rows and readers stay exactly as they are, so every
-- Kraken backtest and research checkpoint is unchanged.
--
-- * venue_historical_candles: closed OKX candles per instrument, for SPOT
--   (trade prices) and FUTURES (trade, mark and index prices), in the
--   instrument's own price currency (USDC for OKX EEA spot, the contract's
--   price currency for futures). Never a Kraken row, never relabelled USD.
-- * venue_funding_history: published OKX funding rates per instrument and
--   funding time.
--
-- Rows are written only by backend/scripts/import_okx_history.py and are
-- research evidence only: nothing here prices a PAPER order, grants a
-- permission or changes PAPER, Risk Guard or LIVE.
begin;

create table if not exists public.venue_historical_candles (
  venue text not null check (venue in ('okx')),
  market_type text not null check (market_type in ('SPOT', 'FUTURES')),
  instrument_id text not null check (btrim(instrument_id) <> ''),
  internal_symbol text not null check (btrim(internal_symbol) <> ''),
  price_kind text not null check (price_kind in ('trade', 'mark', 'index')),
  price_currency text not null check (btrim(price_currency) <> ''),
  interval_minutes integer not null check (interval_minutes > 0),
  open_time timestamptz not null,
  open numeric(30, 12) not null check (open > 0),
  high numeric(30, 12) not null check (high > 0),
  low numeric(30, 12) not null check (low > 0),
  close numeric(30, 12) not null check (close > 0),
  -- Trade candles only; mark and index candles carry no volume.
  volume_base numeric(30, 12) check (volume_base is null or volume_base >= 0),
  volume_quote numeric(30, 12) check (volume_quote is null or volume_quote >= 0),
  volume_contracts numeric(30, 12)
    check (volume_contracts is null or volume_contracts >= 0),
  source text not null check (btrim(source) <> ''),
  imported_at timestamptz not null default now(),
  primary key (venue, instrument_id, price_kind, interval_minutes, open_time),
  check (high >= greatest(open, close) and low <= least(open, close)),
  check (
    (
      market_type = 'SPOT'
      and price_kind = 'trade'
      and strpos(internal_symbol, ':') = 0
      and volume_contracts is null
    )
    or (
      market_type = 'FUTURES'
      and strpos(internal_symbol, ':') > 0
    )
  ),
  check (
    (price_kind = 'trade' and volume_base is not null)
    or (
      price_kind in ('mark', 'index')
      and volume_base is null
      and volume_quote is null
      and volume_contracts is null
    )
  )
);

create index if not exists venue_historical_candles_symbol_idx
  on public.venue_historical_candles (
    venue, internal_symbol, price_kind, interval_minutes, open_time desc
  );

create table if not exists public.venue_funding_history (
  venue text not null check (venue in ('okx')),
  instrument_id text not null check (btrim(instrument_id) <> ''),
  internal_symbol text not null
    check (btrim(internal_symbol) <> '' and strpos(internal_symbol, ':') > 0),
  funding_time timestamptz not null,
  funding_rate numeric(20, 12) not null,
  realized_rate numeric(20, 12),
  method text,
  source text not null check (btrim(source) <> ''),
  imported_at timestamptz not null default now(),
  primary key (venue, instrument_id, funding_time)
);

create index if not exists venue_funding_history_symbol_idx
  on public.venue_funding_history (venue, internal_symbol, funding_time desc);

commit;
