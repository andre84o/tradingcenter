begin;

-- Immutable/finalized candle provenance v1.
--
-- This migration does not change PAPER/LIVE execution behavior. It creates a
-- content-addressed, append-only history of finalized candle versions so a
-- later PAPER feature-history provider can reference exact immutable inputs.
--
-- market_candles remains the mutable ingestion table. Once a market candle is
-- closed, every distinct later correction is captured as another immutable
-- version instead of overwriting provenance.
--
-- historical_candles is intentionally not bulk-copied here. The historical
-- archive is large; future research/provider code can materialize only the
-- exact rows it actually uses through record_finalized_candle_version().

create table public.finalized_candle_versions (
  id bigserial primary key,
  provenance_schema_version text not null
    default 'finalized-candle-provenance-v1'
    check (
      provenance_schema_version =
        'finalized-candle-provenance-v1'
    ),
  source_table text not null
    check (
      source_table in (
        'market_candles',
        'historical_candles'
      )
    ),
  source_label text not null default '',
  exchange text not null check (btrim(exchange) <> ''),
  symbol text not null check (btrim(symbol) <> ''),
  interval_minutes integer not null
    check (interval_minutes > 0),
  open_time timestamptz not null,
  open numeric(30, 12) not null check (open > 0),
  high numeric(30, 12) not null check (high > 0),
  low numeric(30, 12) not null check (low > 0),
  close numeric(30, 12) not null check (close > 0),
  vwap numeric(30, 12)
    check (vwap is null or vwap > 0),
  volume_base numeric(30, 12) not null default 0
    check (volume_base >= 0),
  trade_count integer not null default 0
    check (trade_count >= 0),
  source_observed_at timestamptz not null,
  recorded_at timestamptz not null default clock_timestamp(),
  content_fingerprint text not null
    check (length(content_fingerprint) = 64),
  unique (
    source_table,
    exchange,
    symbol,
    interval_minutes,
    open_time,
    source_observed_at,
    content_fingerprint
  )
);

create index finalized_candle_versions_lookup_idx
  on public.finalized_candle_versions(
    source_table,
    exchange,
    symbol,
    interval_minutes,
    open_time,
    source_observed_at desc,
    id desc
  );

create index finalized_candle_versions_fingerprint_idx
  on public.finalized_candle_versions(content_fingerprint);

create or replace function public.finalized_candle_content_fingerprint(
  p_source_table text,
  p_source_label text,
  p_exchange text,
  p_symbol text,
  p_interval_minutes integer,
  p_open_time timestamptz,
  p_open numeric,
  p_high numeric,
  p_low numeric,
  p_close numeric,
  p_vwap numeric,
  p_volume_base numeric,
  p_trade_count integer
)
returns text
language sql
immutable
as $$
  select encode(
    digest(
      convert_to(
        jsonb_build_object(
          'provenance_schema_version',
            'finalized-candle-provenance-v1',
          'source_table', btrim(p_source_table),
          'source_label', btrim(coalesce(p_source_label, '')),
          'exchange', lower(btrim(p_exchange)),
          'symbol', upper(btrim(p_symbol)),
          'interval_minutes', p_interval_minutes,
          'open_time',
            to_char(
              p_open_time at time zone 'UTC',
              'YYYY-MM-DD"T"HH24:MI:SS.US"Z"'
            ),
          'open', p_open::text,
          'high', p_high::text,
          'low', p_low::text,
          'close', p_close::text,
          'vwap',
            case
              when p_vwap is null then null
              else to_jsonb(p_vwap::text)
            end,
          'volume_base', p_volume_base::text,
          'trade_count', p_trade_count
        )::text,
        'UTF8'
      ),
      'sha256'
    ),
    'hex'
  );
$$;

create or replace function public.record_finalized_candle_version(
  p_source_table text,
  p_source_label text,
  p_exchange text,
  p_symbol text,
  p_interval_minutes integer,
  p_open_time timestamptz,
  p_open numeric,
  p_high numeric,
  p_low numeric,
  p_close numeric,
  p_vwap numeric,
  p_volume_base numeric,
  p_trade_count integer,
  p_source_observed_at timestamptz
)
returns bigint
language plpgsql
as $$
declare
  normalized_source_table text := btrim(p_source_table);
  normalized_source_label text := btrim(coalesce(p_source_label, ''));
  normalized_exchange text := lower(btrim(p_exchange));
  normalized_symbol text := upper(btrim(p_symbol));
  fingerprint text;
  latest_version_id bigint;
  latest_fingerprint text;
  version_id bigint;
begin
  if normalized_source_table not in (
    'market_candles',
    'historical_candles'
  ) then
    raise exception
      'unsupported finalized candle source_table: %',
      p_source_table;
  end if;

  if normalized_exchange = '' or normalized_symbol = '' then
    raise exception
      'finalized candle exchange and symbol are required';
  end if;

  if p_interval_minutes <= 0 then
    raise exception
      'finalized candle interval_minutes must be positive';
  end if;

  if p_source_observed_at is null then
    raise exception
      'finalized candle source_observed_at is required';
  end if;

  if (
    normalized_source_table = 'market_candles'
    and p_open_time
      + make_interval(mins => p_interval_minutes)
      > p_source_observed_at
  ) then
    raise exception
      'market candle is not closed at provenance observation time';
  end if;

  fingerprint :=
    public.finalized_candle_content_fingerprint(
      normalized_source_table,
      normalized_source_label,
      normalized_exchange,
      normalized_symbol,
      p_interval_minutes,
      p_open_time,
      p_open,
      p_high,
      p_low,
      p_close,
      p_vwap,
      coalesce(p_volume_base, 0),
      coalesce(p_trade_count, 0)
    );

  -- Serialize provenance writes with one shared transaction lock. A single
  -- transaction may freeze hundreds or thousands of candles during baseline
  -- materialization or a batched market-data upsert. Using one advisory lock
  -- per logical candle would retain every distinct xact lock until commit and
  -- can exhaust PostgreSQL shared lock memory. Reusing one global lock keeps
  -- the write path deterministic without growing lock cardinality.
  perform pg_advisory_xact_lock(
    hashtextextended(
      'finalized-candle-provenance-v1-write',
      0
    )
  );

  select id, content_fingerprint
    into latest_version_id, latest_fingerprint
    from public.finalized_candle_versions
   where source_table = normalized_source_table
     and exchange = normalized_exchange
     and symbol = normalized_symbol
     and interval_minutes = p_interval_minutes
     and open_time = p_open_time
   order by source_observed_at desc, id desc
   limit 1;

  if latest_fingerprint = fingerprint then
    return latest_version_id;
  end if;

  insert into public.finalized_candle_versions (
    source_table,
    source_label,
    exchange,
    symbol,
    interval_minutes,
    open_time,
    open,
    high,
    low,
    close,
    vwap,
    volume_base,
    trade_count,
    source_observed_at,
    content_fingerprint
  )
  values (
    normalized_source_table,
    normalized_source_label,
    normalized_exchange,
    normalized_symbol,
    p_interval_minutes,
    p_open_time,
    p_open,
    p_high,
    p_low,
    p_close,
    p_vwap,
    coalesce(p_volume_base, 0),
    coalesce(p_trade_count, 0),
    p_source_observed_at,
    fingerprint
  )
  returning id into version_id;

  return version_id;
end;
$$;

create or replace function public.capture_market_candle_provenance()
returns trigger
language plpgsql
as $$
declare
  observed_at timestamptz;
begin
  -- DB observation time is used only to decide whether the ingestion row is
  -- already closed before freezing it. Future PAPER history cutoff remains
  -- anchored to quant_snapshot.source_candle_open_time.
  observed_at := clock_timestamp();

  if (
    new.open_time
      + make_interval(mins => new.interval_minutes)
      <= observed_at
  ) then
    perform public.record_finalized_candle_version(
      'market_candles',
      '',
      new.exchange,
      new.symbol,
      new.interval_minutes,
      new.open_time,
      new.open,
      new.high,
      new.low,
      new.close,
      new.vwap,
      new.volume_base,
      new.trade_count,
      observed_at
    );
  end if;

  return new;
end;
$$;

create trigger market_candles_capture_finalized_provenance
after insert or update on public.market_candles
for each row
execute function public.capture_market_candle_provenance();

-- Establish a bounded baseline for the existing live candle table. The live
-- table is small relative to the historical archive, and only already-closed
-- rows are materialized. We deliberately do not bulk-copy historical_candles.
do $$
declare
  baseline_observed_at timestamptz := clock_timestamp();
begin
  perform public.record_finalized_candle_version(
    'market_candles',
    '',
    candle.exchange,
    candle.symbol,
    candle.interval_minutes,
    candle.open_time,
    candle.open,
    candle.high,
    candle.low,
    candle.close,
    candle.vwap,
    candle.volume_base,
    candle.trade_count,
    baseline_observed_at
  )
  from public.market_candles candle
  where (
    candle.open_time
      + make_interval(mins => candle.interval_minutes)
      <= baseline_observed_at
  );
end;
$$;

create trigger finalized_candle_versions_append_only
before update or delete on public.finalized_candle_versions
for each row
execute function public.reject_strategy_history_mutation();

commit;
