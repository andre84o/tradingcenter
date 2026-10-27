-- PAPER verdicts on strategy versions (risk classes v2, owner decision
-- 2026-10-27; docs/architecture.md, "Risk classes").
--
-- Additive: one new table and its triggers. No existing table, row, PAPER
-- behaviour, Risk Guard limit or LIVE setting changes.
--
-- When an agent's drawdown reaches its risk class limit, the colony pauses
-- the agent and writes the strategy version it traded a verdict
-- 'failed_in_paper'. The verdict is append-only (UPDATE, DELETE and
-- TRUNCATE refused): a strategy that failed in PAPER can never be assigned
-- to an agent again, by the operator or by the system, and the failure can
-- never be hidden. strategy_versions itself stays immutable (migration 023).
begin;

create table if not exists public.strategy_paper_verdicts (
  id bigserial primary key,
  strategy_version_id uuid not null
    references public.strategy_versions(id) on delete restrict,
  candidate_id uuid references public.strategy_candidates(id) on delete restrict,
  agent_id uuid not null references public.agents(id) on delete restrict,
  verdict text not null check (verdict in ('failed_in_paper')),
  policy_version text not null check (btrim(policy_version) <> ''),
  evidence jsonb not null default '{}'::jsonb,
  created_at timestamptz not null default now()
);

create index if not exists strategy_paper_verdicts_version_idx
  on public.strategy_paper_verdicts (strategy_version_id, id desc);
create index if not exists strategy_paper_verdicts_candidate_idx
  on public.strategy_paper_verdicts (candidate_id)
  where candidate_id is not null;

create or replace function public.strategy_paper_verdicts_append_only()
returns trigger
language plpgsql
as $$
begin
  raise exception 'strategy_paper_verdicts is append-only (% refused)', tg_op;
end
$$;

drop trigger if exists strategy_paper_verdicts_no_update_delete
  on public.strategy_paper_verdicts;
create trigger strategy_paper_verdicts_no_update_delete
  before update or delete on public.strategy_paper_verdicts
  for each row execute function public.strategy_paper_verdicts_append_only();

drop trigger if exists strategy_paper_verdicts_no_truncate
  on public.strategy_paper_verdicts;
create trigger strategy_paper_verdicts_no_truncate
  before truncate on public.strategy_paper_verdicts
  for each statement execute function public.strategy_paper_verdicts_append_only();

commit;
