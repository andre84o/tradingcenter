begin;

-- Finalized candle provenance canonicalization v1.
--
-- IMPORTANT:
-- - The two existing 045 migrations are immutable production history.
-- - public.finalized_candle_versions is the canonical runtime provenance ledger.
-- - public.finalized_feature_history_candles remains read-only legacy history.
-- - public.paper_feature_history_audits is never rewritten by this migration.
--
-- Legacy feature-history candles did not persist VWAP. Backfill therefore
-- preserves the exact known legacy payload with vwap = NULL rather than
-- reconstructing a value from mutable source tables.

do $$
begin
  if to_regclass('public.finalized_candle_versions') is null then
    raise exception
      '046 requires public.finalized_candle_versions';
  end if;

  if to_regclass('public.finalized_feature_history_candles') is null then
    raise exception
      '046 requires public.finalized_feature_history_candles';
  end if;

  if to_regclass('public.paper_feature_history_audits') is null then
    raise exception
      '046 requires public.paper_feature_history_audits';
  end if;
end;
$$;

create table public.legacy_feature_history_candle_mappings (
  legacy_candle_fingerprint text primary key
    check (length(legacy_candle_fingerprint) = 64),
  mapping_schema_version text not null
    default 'feature-history-provenance-canonicalization-v1'
    check (
      mapping_schema_version =
        'feature-history-provenance-canonicalization-v1'
    ),
  finalized_candle_version_id bigint not null
    references public.finalized_candle_versions(id)
    on delete restrict,
  canonical_content_fingerprint text not null
    check (length(canonical_content_fingerprint) = 64),
  legacy_source_kind text not null
    check (
      legacy_source_kind in (
        'market_candles',
        'historical_candles'
      )
    ),
  legacy_source_version text not null
    check (btrim(legacy_source_version) <> ''),
  mapped_at timestamptz not null default clock_timestamp()
);

create index legacy_feature_history_candle_mappings_version_idx
  on public.legacy_feature_history_candle_mappings(
    finalized_candle_version_id
  );

create trigger legacy_feature_history_candle_mappings_append_only
before update or delete
on public.legacy_feature_history_candle_mappings
for each row
execute function public.reject_strategy_history_mutation();

do $$
declare
  legacy_row record;
  version_id bigint;
  expected_fingerprint text;
  actual_fingerprint text;
  legacy_source_label_value text;
  missing_legacy_mappings bigint;
  invalid_legacy_audit_shapes bigint;
  empty_legacy_audits bigint;
  unmapped_legacy_audit_fingerprints bigint;
begin
  for legacy_row in
    select
      candle_fingerprint,
      exchange,
      symbol,
      interval_minutes,
      open_time,
      open,
      high,
      low,
      close,
      volume_base,
      trade_count,
      source_kind,
      source_version,
      finalized_at
    from public.finalized_feature_history_candles
    order by finalized_at, candle_fingerprint
  loop
    if exists (
      select 1
      from public.legacy_feature_history_candle_mappings mapping
      where mapping.legacy_candle_fingerprint =
        legacy_row.candle_fingerprint
    ) then
      continue;
    end if;

    if (
      legacy_row.open_time
        + make_interval(mins => legacy_row.interval_minutes)
        > legacy_row.finalized_at
    ) then
      raise exception
        'legacy finalized candle % predates candle close',
        legacy_row.candle_fingerprint;
    end if;

    legacy_source_label_value :=
      'legacy-feature-history:' || btrim(legacy_row.source_version);

    expected_fingerprint :=
      public.finalized_candle_content_fingerprint(
        legacy_row.source_kind,
        legacy_source_label_value,
        legacy_row.exchange,
        legacy_row.symbol,
        legacy_row.interval_minutes,
        legacy_row.open_time,
        legacy_row.open,
        legacy_row.high,
        legacy_row.low,
        legacy_row.close,
        null,
        legacy_row.volume_base,
        legacy_row.trade_count
      );

    select canonical.id
      into version_id
      from public.finalized_candle_versions canonical
     where canonical.source_table = btrim(legacy_row.source_kind)
       and canonical.source_label = legacy_source_label_value
       and canonical.exchange = lower(btrim(legacy_row.exchange))
       and canonical.symbol = upper(btrim(legacy_row.symbol))
       and canonical.interval_minutes = legacy_row.interval_minutes
       and canonical.open_time = legacy_row.open_time
       and canonical.source_observed_at = legacy_row.finalized_at
       and canonical.content_fingerprint = expected_fingerprint
     order by canonical.id
     limit 1;

    if version_id is null then
      version_id :=
        public.record_finalized_candle_version(
          legacy_row.source_kind,
          legacy_source_label_value,
          legacy_row.exchange,
          legacy_row.symbol,
          legacy_row.interval_minutes,
          legacy_row.open_time,
          legacy_row.open,
          legacy_row.high,
          legacy_row.low,
          legacy_row.close,
          null,
          legacy_row.volume_base,
          legacy_row.trade_count,
          legacy_row.finalized_at
        );
    end if;

    select canonical.content_fingerprint
      into actual_fingerprint
      from public.finalized_candle_versions canonical
     where canonical.id = version_id;

    if actual_fingerprint is distinct from expected_fingerprint then
      raise exception
        'canonical fingerprint mismatch for legacy candle %',
        legacy_row.candle_fingerprint;
    end if;

    insert into public.legacy_feature_history_candle_mappings (
      legacy_candle_fingerprint,
      finalized_candle_version_id,
      canonical_content_fingerprint,
      legacy_source_kind,
      legacy_source_version
    )
    values (
      legacy_row.candle_fingerprint,
      version_id,
      expected_fingerprint,
      legacy_row.source_kind,
      legacy_row.source_version
    );
  end loop;

  select count(*)
    into missing_legacy_mappings
    from public.finalized_feature_history_candles legacy_candle
    left join public.legacy_feature_history_candle_mappings mapping
      on mapping.legacy_candle_fingerprint =
        legacy_candle.candle_fingerprint
   where mapping.legacy_candle_fingerprint is null;

  if missing_legacy_mappings <> 0 then
    raise exception
      '046 left % legacy candle(s) unmapped',
      missing_legacy_mappings;
  end if;

  select count(*)
    into invalid_legacy_audit_shapes
    from public.paper_feature_history_audits audit
    cross join lateral jsonb_each(audit.timeframes) timeframe
   where audit.feature_history_source =
       'public.finalized_feature_history_candles'
     and jsonb_typeof(
       timeframe.value -> 'finalized_candle_fingerprints'
     ) is distinct from 'array';

  if invalid_legacy_audit_shapes <> 0 then
    raise exception
      '046 found % legacy audit timeframe(s) without fingerprint arrays',
      invalid_legacy_audit_shapes;
  end if;

  select count(*)
    into empty_legacy_audits
    from public.paper_feature_history_audits audit
   where audit.feature_history_source =
       'public.finalized_feature_history_candles'
     and not exists (
       select 1
       from jsonb_each(audit.timeframes) timeframe
       cross join lateral jsonb_array_elements_text(
         timeframe.value -> 'finalized_candle_fingerprints'
       ) fingerprint
     );

  if empty_legacy_audits <> 0 then
    raise exception
      '046 found % legacy audit(s) without candle fingerprints',
      empty_legacy_audits;
  end if;

  select count(*)
    into unmapped_legacy_audit_fingerprints
    from public.paper_feature_history_audits audit
    cross join lateral jsonb_each(audit.timeframes) timeframe
    cross join lateral jsonb_array_elements_text(
      timeframe.value -> 'finalized_candle_fingerprints'
    ) fingerprint
    left join public.legacy_feature_history_candle_mappings mapping
      on mapping.legacy_candle_fingerprint = fingerprint.value
   where audit.feature_history_source =
       'public.finalized_feature_history_candles'
     and mapping.legacy_candle_fingerprint is null;

  if unmapped_legacy_audit_fingerprints <> 0 then
    raise exception
      '046 found % unmapped legacy audit fingerprint(s)',
      unmapped_legacy_audit_fingerprints;
  end if;
end;
$$;

comment on table public.legacy_feature_history_candle_mappings is
  'Append-only bridge from legacy finalized feature-history candle fingerprints to canonical finalized_candle_versions rows.';

commit;
