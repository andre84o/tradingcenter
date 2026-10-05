begin;

alter table public.research_source_reextractions
  drop constraint if exists research_source_reextractions_reason_check;

alter table public.research_source_reextractions
  add constraint research_source_reextractions_reason_check
  check (
    reason in (
      'legacy_schema_detected',
      'schema_upgrade',
      'feature_builder_reextract',
      'manual_trigger'
    )
  );

do $$
declare
  constraint_name text;
begin
  select conname
    into constraint_name
    from pg_constraint
   where conrelid =
         'public.research_source_reextractions'::regclass
     and contype = 'u'
     and pg_get_constraintdef(oid) =
         'UNIQUE (research_source_id, target_extraction_schema_version, attempt_number)'
   limit 1;

  if constraint_name is not null then
    execute format(
      'alter table public.research_source_reextractions drop constraint %I',
      constraint_name
    );
  end if;
end
$$;

alter table public.research_source_reextractions
  drop constraint if exists
    research_reextract_source_target_reason_attempt_uniq;

alter table public.research_source_reextractions
  add constraint research_reextract_source_target_reason_attempt_uniq
  unique (
    research_source_id,
    target_extraction_schema_version,
    reason,
    attempt_number
  );

drop index if exists
  research_source_reextractions_lookup_idx;

create index research_source_reextractions_lookup_idx
  on public.research_source_reextractions(
    research_source_id,
    target_extraction_schema_version,
    reason,
    status,
    created_at desc
  );

commit;
