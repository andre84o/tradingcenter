begin;

-- Promotion Gate v2 turns a Challenger from a one-shot experiment into an
-- append-only evaluation lifecycle. Existing history remains immutable.

drop index if exists public.paper_shadow_runs_one_per_challenger_idx;

alter table public.promotion_gate_decisions
  drop constraint if exists promotion_gate_decisions_challenger_id_key;

alter table public.promotion_gate_decisions
  drop constraint if exists promotion_gate_decisions_paper_shadow_run_id_policy_version_key;

alter table public.promotion_gate_decisions
  drop constraint if exists promotion_gate_decisions_decision_check;

create table public.promotion_evidence_snapshots (
  id bigserial primary key,
  challenger_id uuid not null
    references public.challengers(id) on delete restrict,
  paper_shadow_run_id uuid not null
    references public.paper_shadow_runs(id) on delete restrict,
  shadow_result_id bigint not null
    references public.paper_shadow_results(id) on delete restrict,
  snapshot_version text not null,
  champion_strategy_version_id uuid not null
    references public.strategy_versions(id) on delete restrict,
  champion_history_id bigint
    references public.champion_history(id) on delete restrict,
  snapshot_fingerprint text not null
    check (length(snapshot_fingerprint) = 64),
  snapshot jsonb not null default '{}'::jsonb
    check (jsonb_typeof(snapshot) = 'object'),
  created_at timestamptz not null default now(),
  unique (challenger_id, snapshot_fingerprint)
);

create index promotion_evidence_snapshots_run_idx
  on public.promotion_evidence_snapshots(
    paper_shadow_run_id,
    created_at desc,
    id desc
  );

create trigger promotion_evidence_snapshots_append_only
before update or delete on public.promotion_evidence_snapshots
for each row execute function public.reject_strategy_history_mutation();

alter table public.promotion_gate_decisions
  add column if not exists promotion_evidence_snapshot_id bigint
    references public.promotion_evidence_snapshots(id) on delete restrict,
  add column if not exists evaluation_sequence_number integer,
  add column if not exists previous_evaluation_id bigint,
  add column if not exists primary_reason_code text,
  add column if not exists reason_codes jsonb not null default '[]'::jsonb,
  add column if not exists reason_details jsonb not null default '{}'::jsonb,
  add column if not exists next_evaluation_condition jsonb not null default '{}'::jsonb;

update public.promotion_gate_decisions
   set evaluation_sequence_number = coalesce(evaluation_sequence_number, 1),
       primary_reason_code = coalesce(primary_reason_code, reason_code),
       reason_codes = case
         when reason_codes = '[]'::jsonb
         then jsonb_build_array(reason_code)
         else reason_codes
       end
 where evaluation_sequence_number is null
    or primary_reason_code is null
    or reason_codes = '[]'::jsonb;

alter table public.promotion_gate_decisions
  alter column evaluation_sequence_number set not null,
  alter column primary_reason_code set not null;

alter table public.promotion_gate_decisions
  add constraint promotion_gate_decisions_previous_evaluation_fk
  foreign key (previous_evaluation_id)
  references public.promotion_gate_decisions(id)
  on delete restrict;

alter table public.promotion_gate_decisions
  add constraint promotion_gate_decisions_sequence_positive
  check (evaluation_sequence_number >= 1);

alter table public.promotion_gate_decisions
  add constraint promotion_gate_decisions_decision_check
  check (
    decision in (
      'PROMOTED',
      'REJECTED',
      'DEFERRED',
      'INVALIDATED'
    )
  );

alter table public.promotion_gate_decisions
  add constraint promotion_gate_decisions_reason_codes_array
  check (jsonb_typeof(reason_codes) = 'array');

alter table public.promotion_gate_decisions
  add constraint promotion_gate_decisions_reason_details_object
  check (jsonb_typeof(reason_details) = 'object');

alter table public.promotion_gate_decisions
  add constraint promotion_gate_decisions_next_condition_object
  check (jsonb_typeof(next_evaluation_condition) = 'object');

alter table public.promotion_gate_decisions
  add constraint promotion_gate_decisions_v2_snapshot_required
  check (
    policy_version <> 'paper-promotion-gate-v2'
    or promotion_evidence_snapshot_id is not null
  );

create unique index promotion_gate_decisions_challenger_sequence_idx
  on public.promotion_gate_decisions(
    challenger_id,
    evaluation_sequence_number
  );

create unique index promotion_gate_decisions_policy_evidence_idx
  on public.promotion_gate_decisions(
    challenger_id,
    policy_fingerprint,
    evidence_fingerprint
  );

create index promotion_gate_decisions_previous_evaluation_idx
  on public.promotion_gate_decisions(previous_evaluation_id);

alter table public.challenger_events
  drop constraint if exists challenger_events_event_type_check;

alter table public.challenger_events
  add constraint challenger_events_event_type_check
  check (
    event_type in (
      'created',
      'validation_started',
      'validation_passed',
      'marked_eligible',
      'shadow_started',
      'shadow_completed',
      'promotion_deferred',
      'promotion_invalidated',
      'rejected',
      'promoted',
      'archived'
    )
  );

create or replace view public.challenger_promotion_lifecycle as
with aggregates as (
  select
    challenger_id,
    min(created_at) as first_evaluation_at,
    max(created_at) as latest_evaluation_at,
    count(*)::integer as total_evaluation_count,
    count(*) filter (
      where decision = 'DEFERRED'
    )::integer as deferred_count,
    count(*) filter (
      where decision = 'INVALIDATED'
    )::integer as invalidated_count
  from public.promotion_gate_decisions
  group by challenger_id
),
latest as (
  select distinct on (challenger_id)
    challenger_id,
    id as latest_evaluation_id,
    evaluation_sequence_number as latest_evaluation_sequence_number,
    decision as latest_decision,
    primary_reason_code as latest_primary_reason_code
  from public.promotion_gate_decisions
  order by
    challenger_id,
    evaluation_sequence_number desc,
    id desc
)
select
  c.id as challenger_id,
  c.created_at as challenger_created_at,
  a.first_evaluation_at,
  a.latest_evaluation_at,
  coalesce(a.total_evaluation_count, 0) as total_evaluation_count,
  coalesce(a.deferred_count, 0) as deferred_count,
  coalesce(a.invalidated_count, 0) as invalidated_count,
  l.latest_evaluation_id,
  l.latest_evaluation_sequence_number,
  l.latest_decision,
  l.latest_primary_reason_code
from public.challengers c
left join aggregates a
  on a.challenger_id = c.id
left join latest l
  on l.challenger_id = c.id;

commit;
