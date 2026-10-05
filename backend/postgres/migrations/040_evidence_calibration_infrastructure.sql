begin;

create table public.research_data_usage (
  id bigserial primary key,
  experiment_id uuid not null
    references public.research_experiments(id) on delete restrict,
  strategy_version_id uuid
    references public.strategy_versions(id) on delete restrict,
  symbol text not null check (btrim(symbol) <> ''),
  data_source text not null check (btrim(data_source) <> ''),
  period_start timestamptz not null,
  period_end timestamptz not null,
  usage_role text not null
    check (
      usage_role in (
        'DISCOVERY',
        'CALIBRATION',
        'REPLICATION',
        'POLICY_VALIDATION',
        'FORWARD_SHADOW'
      )
    ),
  provenance jsonb not null default '{}'::jsonb
    check (jsonb_typeof(provenance) = 'object'),
  created_at timestamptz not null default now(),
  check (period_end > period_start),
  unique (
    experiment_id,
    symbol,
    data_source,
    period_start,
    period_end,
    usage_role
  )
);

create index research_data_usage_symbol_period_idx
  on public.research_data_usage(
    symbol,
    period_start,
    period_end
  );

create index research_data_usage_experiment_role_idx
  on public.research_data_usage(
    experiment_id,
    usage_role,
    created_at desc
  );

create trigger research_data_usage_append_only
before update or delete on public.research_data_usage
for each row execute function public.reject_strategy_history_mutation();

create table public.data_independence_evaluations (
  id bigserial primary key,
  subject_data_usage_id bigint not null
    references public.research_data_usage(id) on delete restrict,
  reference_data_usage_id bigint not null
    references public.research_data_usage(id) on delete restrict,
  canonical_pair_key text not null,
  evaluation_sequence_number integer not null,
  previous_evaluation_id bigint
    references public.data_independence_evaluations(id)
    on delete restrict,
  validator_version text not null
    check (btrim(validator_version) <> ''),
  relation text not null
    check (
      relation in (
        'INDEPENDENT',
        'OVERLAPS',
        'CONTAINS',
        'CONTAINED_BY',
        'IDENTICAL_PERIOD'
      )
    ),
  overlap_start timestamptz,
  overlap_end timestamptz,
  overlap_duration_seconds bigint not null
    check (overlap_duration_seconds >= 0),
  overlap_pct numeric(9, 6) not null
    check (overlap_pct >= 0 and overlap_pct <= 100),
  independence_result text not null
    check (
      independence_result in (
        'INDEPENDENT',
        'NOT_INDEPENDENT',
        'NOT_UNTOUCHED',
        'NOT_APPLICABLE'
      )
    ),
  reason_code text not null
    check (btrim(reason_code) <> ''),
  reason_details jsonb not null default '{}'::jsonb
    check (jsonb_typeof(reason_details) = 'object'),
  created_at timestamptz not null default now(),
  check (subject_data_usage_id < reference_data_usage_id),
  check (
    canonical_pair_key =
      subject_data_usage_id::text || ':' ||
      reference_data_usage_id::text
  ),
  check (evaluation_sequence_number >= 1),
  check (
    (
      relation = 'INDEPENDENT'
      and overlap_start is null
      and overlap_end is null
      and overlap_duration_seconds = 0
      and overlap_pct = 0
    )
    or
    (
      relation <> 'INDEPENDENT'
      and overlap_start is not null
      and overlap_end is not null
      and overlap_end > overlap_start
      and overlap_duration_seconds > 0
      and overlap_pct > 0
    )
  ),
  check (
    (evaluation_sequence_number = 1 and previous_evaluation_id is null)
    or
    (evaluation_sequence_number > 1 and previous_evaluation_id is not null)
  ),
  unique (canonical_pair_key, evaluation_sequence_number),
  unique (canonical_pair_key, validator_version)
);

create index data_independence_pair_created_idx
  on public.data_independence_evaluations(
    canonical_pair_key,
    created_at desc,
    id desc
  );

create or replace function public.prepare_data_independence_evaluation()
returns trigger
language plpgsql
as $$
declare
  latest_id bigint;
  latest_sequence integer;
begin
  if new.subject_data_usage_id >= new.reference_data_usage_id then
    raise exception
      'data independence pair must use canonical id order: % >= %',
      new.subject_data_usage_id,
      new.reference_data_usage_id;
  end if;

  new.canonical_pair_key :=
    new.subject_data_usage_id::text || ':' ||
    new.reference_data_usage_id::text;

  perform pg_advisory_xact_lock(
    hashtextextended(new.canonical_pair_key, 0)
  );

  select id, evaluation_sequence_number
    into latest_id, latest_sequence
    from public.data_independence_evaluations
   where canonical_pair_key = new.canonical_pair_key
   order by evaluation_sequence_number desc, id desc
   limit 1;

  if latest_id is null then
    new.evaluation_sequence_number := 1;
    new.previous_evaluation_id := null;
  else
    new.evaluation_sequence_number := latest_sequence + 1;
    new.previous_evaluation_id := latest_id;
  end if;

  return new;
end;
$$;

create trigger data_independence_prepare
before insert on public.data_independence_evaluations
for each row execute function public.prepare_data_independence_evaluation();

create trigger data_independence_evaluations_append_only
before update or delete on public.data_independence_evaluations
for each row execute function public.reject_strategy_history_mutation();

create table public.evidence_sets (
  id uuid primary key default gen_random_uuid(),
  purpose text not null
    check (purpose in ('CALIBRATION', 'POLICY_VALIDATION')),
  policy_version text not null check (btrim(policy_version) <> ''),
  strategy_version text not null check (btrim(strategy_version) <> ''),
  evidence_set_fingerprint text not null
    check (length(evidence_set_fingerprint) = 64),
  status text not null default 'FROZEN'
    check (status = 'FROZEN'),
  member_count integer not null check (member_count >= 0),
  independence_evaluation_count integer not null
    check (independence_evaluation_count >= 0),
  manifest jsonb not null
    check (jsonb_typeof(manifest) = 'object'),
  created_at timestamptz not null default now(),
  unique (evidence_set_fingerprint),
  unique (id, evidence_set_fingerprint)
);

create table public.evidence_set_members (
  evidence_set_id uuid not null
    references public.evidence_sets(id)
    on delete restrict
    deferrable initially deferred,
  data_usage_id bigint not null
    references public.research_data_usage(id) on delete restrict,
  inclusion_status text not null
    check (inclusion_status in ('INCLUDED', 'EXCLUDED')),
  exclusion_reason text,
  created_at timestamptz not null default now(),
  primary key (evidence_set_id, data_usage_id),
  check (
    (inclusion_status = 'INCLUDED' and exclusion_reason is null)
    or
    (
      inclusion_status = 'EXCLUDED'
      and exclusion_reason is not null
      and btrim(exclusion_reason) <> ''
    )
  )
);

create table public.evidence_set_independence_evaluations (
  evidence_set_id uuid not null
    references public.evidence_sets(id)
    on delete restrict
    deferrable initially deferred,
  independence_evaluation_id bigint not null
    references public.data_independence_evaluations(id)
    on delete restrict,
  created_at timestamptz not null default now(),
  primary key (
    evidence_set_id,
    independence_evaluation_id
  )
);

create or replace function public.reject_frozen_evidence_set_child_insert()
returns trigger
language plpgsql
as $$
begin
  if exists (
    select 1
      from public.evidence_sets
     where id = new.evidence_set_id
  ) then
    raise exception
      'evidence set % is frozen; members/evaluations are immutable',
      new.evidence_set_id;
  end if;
  return new;
end;
$$;

create trigger evidence_set_members_freeze_insert
before insert on public.evidence_set_members
for each row execute function public.reject_frozen_evidence_set_child_insert();

create trigger evidence_set_independence_freeze_insert
before insert on public.evidence_set_independence_evaluations
for each row execute function public.reject_frozen_evidence_set_child_insert();

create or replace function public.validate_frozen_evidence_set()
returns trigger
language plpgsql
as $$
declare
  actual_member_count integer;
  actual_evaluation_count integer;
  invalid_evaluation_count integer;
begin
  select count(*)::integer
    into actual_member_count
    from public.evidence_set_members
   where evidence_set_id = new.id;

  select count(*)::integer
    into actual_evaluation_count
    from public.evidence_set_independence_evaluations
   where evidence_set_id = new.id;

  if actual_member_count <> new.member_count then
    raise exception
      'evidence set member count mismatch: expected %, found %',
      new.member_count,
      actual_member_count;
  end if;

  if actual_evaluation_count <> new.independence_evaluation_count then
    raise exception
      'evidence set independence evaluation count mismatch: expected %, found %',
      new.independence_evaluation_count,
      actual_evaluation_count;
  end if;

  select count(*)::integer
    into invalid_evaluation_count
    from public.evidence_set_independence_evaluations sei
    join public.data_independence_evaluations die
      on die.id = sei.independence_evaluation_id
   where sei.evidence_set_id = new.id
     and (
       not exists (
         select 1
           from public.evidence_set_members esm
          where esm.evidence_set_id = new.id
            and esm.data_usage_id = die.subject_data_usage_id
       )
       or not exists (
         select 1
           from public.evidence_set_members esm
          where esm.evidence_set_id = new.id
            and esm.data_usage_id = die.reference_data_usage_id
       )
     );

  if invalid_evaluation_count > 0 then
    raise exception
      'evidence set references independence evaluations outside its member set';
  end if;

  return new;
end;
$$;

create trigger evidence_sets_validate_before_freeze
before insert on public.evidence_sets
for each row execute function public.validate_frozen_evidence_set();

create trigger evidence_sets_append_only
before update or delete on public.evidence_sets
for each row execute function public.reject_strategy_history_mutation();

create trigger evidence_set_members_append_only
before update or delete on public.evidence_set_members
for each row execute function public.reject_strategy_history_mutation();

create trigger evidence_set_independence_append_only
before update or delete on public.evidence_set_independence_evaluations
for each row execute function public.reject_strategy_history_mutation();

create table public.calibration_runs (
  id uuid primary key default gen_random_uuid(),
  evidence_set_id uuid not null,
  evidence_set_fingerprint text not null
    check (length(evidence_set_fingerprint) = 64),
  calibration_version text not null
    check (btrim(calibration_version) <> ''),
  status text not null
    check (
      status in (
        'INSUFFICIENT_EVIDENCE',
        'CANDIDATE_THRESHOLDS',
        'UNSTABLE_THRESHOLDS',
        'CALIBRATION_READY'
      )
    ),
  evidence_sufficient boolean not null,
  stability_assessed boolean not null default false,
  thresholds_stable boolean,
  candidate_thresholds jsonb not null default '{}'::jsonb
    check (jsonb_typeof(candidate_thresholds) = 'object'),
  stability_metrics jsonb not null default '{}'::jsonb
    check (jsonb_typeof(stability_metrics) = 'object'),
  result_snapshot jsonb not null default '{}'::jsonb
    check (jsonb_typeof(result_snapshot) = 'object'),
  policy_mutation_authority boolean not null default false
    check (policy_mutation_authority = false),
  promotion_policy_mutation_authority boolean not null default false
    check (promotion_policy_mutation_authority = false),
  paper_mutation_authority boolean not null default false
    check (paper_mutation_authority = false),
  risk_guard_mutation_authority boolean not null default false
    check (risk_guard_mutation_authority = false),
  genome_mutation_authority boolean not null default false
    check (genome_mutation_authority = false),
  live_execution_authority boolean not null default false
    check (live_execution_authority = false),
  created_at timestamptz not null default now(),
  foreign key (evidence_set_id, evidence_set_fingerprint)
    references public.evidence_sets(
      id,
      evidence_set_fingerprint
    )
    on delete restrict,
  unique (
    evidence_set_id,
    calibration_version,
    evidence_set_fingerprint
  ),
  check (
    (
      status = 'INSUFFICIENT_EVIDENCE'
      and evidence_sufficient = false
      and stability_assessed = false
      and thresholds_stable is null
      and candidate_thresholds = '{}'::jsonb
    )
    or
    (
      status = 'CANDIDATE_THRESHOLDS'
      and evidence_sufficient = true
      and stability_assessed = false
      and thresholds_stable is null
      and candidate_thresholds <> '{}'::jsonb
    )
    or
    (
      status = 'UNSTABLE_THRESHOLDS'
      and evidence_sufficient = true
      and stability_assessed = true
      and thresholds_stable = false
      and candidate_thresholds <> '{}'::jsonb
    )
    or
    (
      status = 'CALIBRATION_READY'
      and evidence_sufficient = true
      and stability_assessed = true
      and thresholds_stable = true
      and candidate_thresholds <> '{}'::jsonb
    )
  )
);

create index calibration_runs_evidence_set_created_idx
  on public.calibration_runs(
    evidence_set_id,
    created_at desc
  );

create trigger calibration_runs_append_only
before update or delete on public.calibration_runs
for each row execute function public.reject_strategy_history_mutation();

commit;
