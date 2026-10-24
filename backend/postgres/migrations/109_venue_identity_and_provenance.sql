-- Venue identity and provenance (P2, docs/multi-venue-inventory.md).
--
-- Additive only. Nothing is backfilled: legacy rows keep NULL, which means
-- "recorded before venue identity existed", never an inferred venue.
--
-- * agent_decisions / risk_evaluations: venue, market type, venue
--   instrument and execution-protocol version of the market reference the
--   decision was made on (P1's ExecutionContext, until now only inside
--   agent_decisions.market_snapshot).
-- * execution_orders.risk_evaluation_id: the order points at the risk
--   evaluation that approved it.
-- * SPOT rows of positions, episodes, orders, fills and trades may carry a
--   venue (kraken | okx); P1/P2 do not write it yet, P11 will.
-- * market_snapshots gets the observation source and every spot
--   observation a receive time (when this process received it, as opposed
--   to the exchange's observed_at).
-- * fx_observations: every FX quote used to value a non-USD price, with its
--   source, observation and receive time, bid/ask and quality, so a
--   decision or fill can point at the exact quote it used.
--
-- Nothing here changes PAPER, Risk Guard limits, futures, permissions or
-- LIVE.
begin;

do $$
declare
  table_name text;
begin
  foreach table_name in array array['agent_decisions', 'risk_evaluations'] loop
    execute format(
      'alter table public.%1$I
         add column if not exists venue text,
         add column if not exists market_type text,
         add column if not exists instrument_id text,
         add column if not exists execution_protocol_version text',
      table_name
    );
    execute format(
      'alter table public.%1$I
         drop constraint if exists %1$s_venue_identity_check,
         add constraint %1$s_venue_identity_check
           check (
             (
               venue is null
               and market_type is null
               and instrument_id is null
               and execution_protocol_version is null
             )
             or (
               venue in (''kraken'', ''okx'')
               and market_type in (''SPOT'', ''FUTURES'')
               and (instrument_id is null or btrim(instrument_id) <> '''')
               and execution_protocol_version is not null
               and btrim(execution_protocol_version) <> ''''
             )
           )',
      table_name
    );
  end loop;
end;
$$;

create index if not exists agent_decisions_venue_idx
  on public.agent_decisions (venue, market_type, created_at desc)
  where venue is not null;

alter table public.execution_orders
  add column if not exists risk_evaluation_id bigint
    references public.risk_evaluations(id) on delete restrict;

create index if not exists execution_orders_risk_evaluation_idx
  on public.execution_orders (risk_evaluation_id)
  where risk_evaluation_id is not null;

-- SPOT rows may name their venue; everything else in the shape is unchanged.
alter table public.paper_positions
  drop constraint if exists paper_positions_spot_shape_check,
  add constraint paper_positions_spot_shape_check
    check (
      market_type <> 'SPOT'
      or (
        position_side = 'LONG'
        and strpos(symbol, ':') = 0
        and (venue is null or venue in ('kraken', 'okx'))
        and instrument_id is null
        and contract_quantity is null
        and contract_size is null
        and leverage is null
        and initial_margin_usd is null
        and maintenance_margin_usd is null
        and liquidation_price_usd is null
        and instrument_metadata_fingerprint is null
      )
    );

alter table public.position_episodes
  drop constraint if exists position_episodes_market_shape_check,
  add constraint position_episodes_market_shape_check
    check (
      (
        market_type = 'SPOT'
        and position_side = 'LONG'
        and strpos(symbol, ':') = 0
        and (venue is null or venue in ('kraken', 'okx'))
        and instrument_id is null
      )
      or (
        market_type = 'FUTURES'
        and position_side in ('LONG', 'SHORT')
        and strpos(symbol, ':') > 0
        and venue is not null
        and instrument_id is not null
      )
    );

do $$
declare
  table_name text;
begin
  foreach table_name in array array[
    'execution_orders', 'execution_fills', 'trades'
  ] loop
    execute format(
      'alter table public.%1$I
         drop constraint if exists %1$s_spot_shape_check,
         add constraint %1$s_spot_shape_check
           check (
             market_type <> ''SPOT''
             or (
               position_side = ''LONG''
               and reduce_only = false
               and strpos(symbol, '':'') = 0
               and (venue is null or venue in (''kraken'', ''okx''))
               and instrument_id is null
               and contract_quantity is null
             )
           )',
      table_name
    );
  end loop;
end;
$$;

-- Spot observation provenance -----------------------------------------------

alter table public.market_snapshots
  add column if not exists source text,
  add column if not exists received_at timestamptz;

alter table public.market_snapshots
  drop constraint if exists market_snapshots_source_check,
  add constraint market_snapshots_source_check
    check (source is null or btrim(source) <> '');

alter table public.realtime_market_observations
  add column if not exists received_at timestamptz;

-- FX observations -------------------------------------------------------------

create table if not exists public.fx_observations (
  id bigserial primary key,
  base_currency text not null check (btrim(base_currency) <> ''),
  quote_currency text not null check (btrim(quote_currency) <> ''),
  bid numeric(30, 12) not null check (bid > 0),
  ask numeric(30, 12) not null check (ask > 0),
  observed_at timestamptz not null,
  received_at timestamptz not null,
  source text not null check (btrim(source) <> ''),
  quality jsonb not null default '{}'::jsonb
    check (jsonb_typeof(quality) = 'object'),
  created_at timestamptz not null default now(),
  check (bid <= ask),
  check (base_currency <> quote_currency),
  unique (source, base_currency, quote_currency, observed_at)
);

create index if not exists fx_observations_pair_idx
  on public.fx_observations (base_currency, quote_currency, observed_at desc);

commit;
