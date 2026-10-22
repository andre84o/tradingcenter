-- Operator deletions (docs/deletion.md): one append-only row per item an
-- operator deleted from the dashboard, written in the same transaction as
-- the deletion. It keeps what was removed traceable after the rows and
-- files are gone. Deletion is only offered for items the backend marks as
-- safe (never a running job, a Challenger, a promoted/Champion strategy or
-- the source of one); no PAPER/LIVE, Risk Guard or execution table is
-- touched by any deletion.
begin;

create table if not exists public.operator_deletions (
  id bigserial primary key,
  resource_type text not null
    check (resource_type in (
      'research_source',
      'research_hub_test',
      'strategy_candidate',
      'strategy_lab_proposal'
    )),
  resource_id text not null,
  deleted_by uuid,
  summary jsonb not null default '{}'::jsonb,
  deleted_at timestamptz not null default now()
);

create index if not exists operator_deletions_resource_idx
  on public.operator_deletions (resource_type, resource_id);

create index if not exists operator_deletions_deleted_at_idx
  on public.operator_deletions (deleted_at desc);

commit;
