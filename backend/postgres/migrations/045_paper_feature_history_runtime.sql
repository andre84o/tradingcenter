begin;

-- PAPER Feature History Runtime v1.
-- Source candle tables stay operational/mutable. This append-only ledger
-- preserves the exact finalized candle content used by PAPER history.
create table public.finalized_feature_history_candles (
  candle_fingerprint text primary key
    check (length(candle_fingerprint) = 64),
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
  source_kind text not null
    check (source_kind in ('market_candles', 'historical_candles')),
  source_version text not null
    check (btrim(source_version) <> ''),
  finalized_at timestamptz not null default now()
);

create index finalized_feature_history_lookup_idx
  on public.finalized_feature_history_candles(
    exchange,
    symbol,
    interval_minutes,
    open_time,
    finalized_at desc
  );

create trigger finalized_feature_history_candles_append_only
before update or delete on public.finalized_feature_history_candles
for each row execute function public.reject_strategy_history_mutation();

-- One append-only audit row per PAPER decision that actually evaluated a
-- history/stateful Strategy Version.
create table public.paper_feature_history_audits (
  id bigserial primary key,
  decision_id uuid not null unique
    references public.agent_decisions(id) on delete restrict,
  activation_id bigint not null,
  strategy_version_id uuid not null,
  runtime_contract_version text not null
    check (btrim(runtime_contract_version) <> ''),
  feature_engine_version text not null
    check (btrim(feature_engine_version) <> ''),
  feature_history_schema_version text not null
    check (btrim(feature_history_schema_version) <> ''),
  history_requirement_fingerprint text not null
    check (length(history_requirement_fingerprint) = 64),
  feature_history_fingerprint text not null
    check (length(feature_history_fingerprint) = 64),
  feature_history_source text not null
    check (btrim(feature_history_source) <> ''),
  feature_history_build_duration_ms numeric(20, 6) not null
    check (feature_history_build_duration_ms >= 0),
  timeframes jsonb not null
    check (jsonb_typeof(timeframes) = 'object'),
  created_at timestamptz not null default now(),
  foreign key (activation_id, strategy_version_id)
    references public.paper_strategy_activations(
      id,
      strategy_version_id
    )
    on delete restrict
);

create index paper_feature_history_audits_strategy_idx
  on public.paper_feature_history_audits(
    strategy_version_id,
    created_at desc
  );

create trigger paper_feature_history_audits_append_only
before update or delete on public.paper_feature_history_audits
for each row execute function public.reject_strategy_history_mutation();

commit;
